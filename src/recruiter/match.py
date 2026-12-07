"""Requirement-level matching: three-state verdicts with verified quotes, scored in code (Phase 10).

For one candidate (a profiled, indexed document) and one job, every requirement gets a verdict:

  * experience requirements with a minimum number of years: the LLM picks which of the candidate's
    roles (from the Phase 7 profile) are the kind of work the requirement names. Code adds up the
    years of those roles (overlaps once, internships at half) and decides: met when the years reach
    the minimum, not_met when dated relevant roles fall short, unknown when no relevant role is dated;
  * every other requirement: the LLM reads the requirement and the top-k hybrid-retrieved chunks and
    answers met / not_met / unknown with a quote and a short reason. Code then checks:
      1. the quote must be found in the CV text; otherwise the verdict becomes unknown;
      2. a required item whose quote sits in a skills list or the header headline is unknown
         (listed, never shown in use; RUBRIC §2). A preferred item counts as met;
      3. not_met needs a quote; without one it becomes unknown. Missing evidence is never not_met.
  * an education requirement that accepts "equivalent practical experience" is met when the job's
    experience requirement is met (RUBRIC §3.8), with that evidence as its quote.

The score is computed here from config/scoring.toml: met weight / total weight. `score_upper` is
the same with every unknown counted as met, so unverified requirements stay visible. Nothing is
rejected automatically: the output is a ranking with evidence for a person to review.

Usage:
    uv run src/recruiter/match.py --jobs J1 J2 J3 --refs C002 C005      # new run
    uv run src/recruiter/match.py --run-id 3 --jobs J1 --refs C002       # continue a run
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import re
import subprocess
import sys
import time
import tomllib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psycopg
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from recruiter import db, llm, retrieve
from recruiter.profile import _DASHES, SECTION_CONTEXT, experience_years, normalise

PROMPT_VERSION = "match-v1"
CONFIG = db.ROOT / "config" / "scoring.toml"
MAX_QUOTE = 300
Verdict = Literal["met", "not_met", "unknown"]

log = logging.getLogger("recruiter.match")


class MatchError(RuntimeError):
    pass


# --- LLM schemas and prompts ------------------------------------------------------------------

class Judgement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdict: Verdict
    quote: str | None = Field(max_length=MAX_QUOTE, description="Exact text copied from one passage, "
                                                                "or null when the verdict is unknown")
    reason: str = Field(max_length=300)


class RoleChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    relevant: list[int] = Field(description="Numbers of the roles that count toward the requirement")
    reason: str = Field(max_length=300)


JUDGE_PROMPT = """You check one job requirement against passages from a CV, and answer as JSON that
follows the given schema.

verdict:
- met: a passage clearly shows the candidate has what the requirement asks for. Judge meaning, not
  keywords: "OVER (PARTITION BY ...)" shows window functions; semantic search with an LLM answer step
  is RAG; "explained results to the marketing director" is stakeholder communication.
- not_met: a passage clearly contradicts the requirement.
- unknown: the passages do not show it either way. This is the right answer when evidence is missing.
Using a tool is not building with it: using ChatGPT is not building LLM applications.

quote: for met or not_met, copy the shortest exact text from one passage that shows it, word for
word. Prefer text that shows the skill used in work or projects over a line in a skills list. Use
null when the verdict is unknown.
reason: one short sentence.
"""

ROLES_PROMPT = """You decide which roles in a CV count toward an experience requirement, and answer
as JSON that follows the given schema. A role counts when its work is the kind of work the
requirement names (e.g. for "3+ years building ML systems", an ML engineer role counts and a sales
role does not). Use the passages to see what each role involved. Return the numbers of the roles
that count, or an empty list.
"""


# --- helpers ----------------------------------------------------------------------------------

def load_config(path: Path = CONFIG) -> dict[str, Any]:
    with path.open("rb") as f:
        cfg = tomllib.load(f)
    if {"required", "preferred"} - set(cfg.get("weights", {})):
        raise MatchError(f"{path.name}: weights.required and weights.preferred are needed")
    return cfg


def locate(text: str, quote: str) -> list[tuple[int, int]]:
    """Spans of quote in text, ignoring whitespace, dash and quote-mark differences."""
    words = normalise(quote).split()
    if not words:
        return []
    pattern = r"\s+".join(map(re.escape, words))
    return [m.span() for m in re.finditer(pattern, text.translate(_DASHES))]


def score(verdicts: list[tuple[str, Verdict]], weights: dict[str, float]) -> tuple[float, float]:
    """(score, score_upper) in [0, 1] from (kind, verdict) pairs."""
    total = sum(weights[k] for k, _ in verdicts)
    if not total:
        return 0.0, 0.0
    met = sum(weights[k] for k, v in verdicts if v == "met")
    unknown = sum(weights[k] for k, v in verdicts if v == "unknown")
    return round(met / total, 4), round((met + unknown) / total, 4)


@dataclass
class Requirement:
    id: int
    kind: str
    category: str | None
    text: str
    min_years: int | None
    terms: list[str]


@dataclass
class Chunk:
    id: int
    section: str | None
    start: int
    end: int


@dataclass
class Result:
    requirement: Requirement
    verdict: Verdict
    quote: str | None = None
    start: int | None = None
    end: int | None = None
    chunk_id: int | None = None
    section: str | None = None
    verified: bool = False
    rationale: str = ""


def _ask(cls: type[Judgement] | type[RoleChoice], prompt: str, user: str, model: str | None,
         chat: Callable[..., llm.ChatResult]) -> Any:
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": user}]
    last = ""
    for _ in (0, 1):
        r = chat(messages, cls.model_json_schema(), model=model)
        try:
            return cls.model_validate_json(r.content)
        except (ValidationError, json.JSONDecodeError) as e:
            last = (f"invalid JSON at character {e.pos}" if isinstance(e, json.JSONDecodeError) else
                    "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors(include_input=False)[:5]))
            messages += [{"role": "assistant", "content": r.content},
                         {"role": "user", "content": f"That output was invalid: {last}. Return the corrected JSON only."}]
    raise MatchError(f"{cls.__name__}: no valid output after 2 attempts ({last[:200]})")


def _passages(hits: list[retrieve.Hit]) -> str:
    return "\n".join(f"[{i}] ({h.section or 'header'}) {normalise(h.text)}" for i, h in enumerate(hits, 1))


def _place(text: str, quote: str, chunks: list[Chunk], hits: list[retrieve.Hit]) -> tuple[int, int, Chunk | None] | None:
    """Where the quote is in the CV, preferring a span inside a retrieved chunk."""
    spans = locate(text, quote)
    if not spans:
        return None
    hit_ids = {h.chunk_id for h in hits}
    best = None
    for s, e in spans:
        owner = next((c for c in chunks if c.start <= s and e <= c.end), None)
        if owner and owner.id in hit_ids:
            return s, e, owner
        best = best or (s, e, owner)
    return best


def _listed_only(section: str | None) -> bool:
    """Skills lists and the header (name and headline, e.g. "Engineer | Python | FastAPI") name
    skills without showing them in use."""
    return section == "header" or SECTION_CONTEXT.get(section or "") == "skills_list"


# --- judging ----------------------------------------------------------------------------------

def judge(req: Requirement, text: str, chunks: list[Chunk], hits: list[retrieve.Hit], model: str | None,
          chat: Callable[..., llm.ChatResult]) -> Result:
    j: Judgement = _ask(Judgement, JUDGE_PROMPT,
                        f"Requirement ({req.kind}): {req.text}\n\nPassages:\n{_passages(hits)}", model, chat)
    res = Result(req, "unknown", rationale=j.reason)
    if j.verdict == "unknown":
        return res
    if not j.quote:
        res.rationale = f"{j.verdict} without a quote, so unknown. {j.reason}"
        return res
    place = _place(text, j.quote, chunks, hits)
    if place is None:
        res.rationale = f"quote not found in the CV, so unknown. {j.reason}"
        return res
    s, e, owner = place
    res.quote, res.start, res.end, res.verified = text[s:e], s, e, True
    res.chunk_id, res.section = (owner.id, owner.section) if owner else (None, None)
    if j.verdict == "met" and req.kind == "required" and _listed_only(res.section):
        res.rationale = f"only listed in a skills section, so unverified (RUBRIC §2). {j.reason}"
        return res
    res.verdict = j.verdict
    return res


def judge_experience(req: Requirement, text: str, profile: dict[str, Any], hits: list[retrieve.Hit],
                     model: str | None, chat: Callable[..., llm.ChatResult]) -> Result:
    roles = profile.get("experience", [])
    if not roles:
        return Result(req, "unknown", rationale="no roles found in the CV")
    listing = "\n".join(f"{i}. {r['title']} — {r.get('employer') or '?'} ({r.get('dates') or 'no dates'})"
                        for i, r in enumerate(roles, 1))
    choice: RoleChoice = _ask(RoleChoice, ROLES_PROMPT,
                              f"Requirement: {req.text}\n\nRoles:\n{listing}\n\nPassages:\n{_passages(hits)}",
                              model, chat)
    chosen = [roles[i - 1] for i in dict.fromkeys(choice.relevant) if 1 <= i <= len(roles)]
    dated = [r for r in chosen if r.get("start")]
    if not dated:
        return Result(req, "unknown", rationale=f"no dated relevant role. {choice.reason}")
    as_of = dt.datetime.strptime(profile["computed"]["as_of"], "%Y-%m").date()  # stored as YYYY-MM
    years = experience_years(dated, as_of)
    verdict: Verdict = "met" if years >= (req.min_years or 0) else "not_met"
    res = Result(req, verdict, rationale=f"{years:.1f} years in relevant roles "
                 f"({'; '.join(r['title'] for r in dated)}), minimum {req.min_years}. {choice.reason}")
    for r in dated:
        spans = locate(text, r["quote"])
        if spans:
            res.start, res.end = spans[0]
            res.quote, res.verified, res.section = text[res.start:res.end], True, "experience"
            break
    if res.verdict == "met" and not res.quote:
        res.verdict, res.rationale = "unknown", f"role quote not found in the CV. {res.rationale}"
    return res


def match_candidate(conn: psycopg.Connection, doc_id: int, text: str, profile: dict[str, Any],
                    reqs: list[Requirement], vectors: dict[int, str], k: int, model: str | None,
                    chat: Callable[..., llm.ChatResult] = llm.chat) -> list[Result]:
    chunks = [Chunk(*r) for r in conn.execute(
        "SELECT id, section, char_start, char_end FROM cv_chunks WHERE document_id = %s ORDER BY ord", (doc_id,))]
    results: list[Result] = []
    for req in reqs:
        hits = retrieve.retrieve(conn, doc_id, req.text, req.terms, vectors[req.id], k=k)
        try:
            if req.category == "experience" and req.min_years is not None:
                results.append(judge_experience(req, text, profile, hits, model, chat))
            else:
                results.append(judge(req, text, chunks, hits, model, chat))
        except MatchError as e:  # one bad answer never stops the run, and never becomes not_met
            log.warning("requirement %d: %s", req.id, e)
            results.append(Result(req, "unknown", rationale=f"judge failed: {e}"))
    apply_equivalence(results)
    return results


def apply_equivalence(results: list[Result]) -> None:
    """An education requirement that accepts "equivalent practical experience" is met when the
    job's experience requirement is met (RUBRIC §3.8); the experience evidence is its quote."""
    exp = next((r for r in results if r.requirement.category == "experience" and r.verdict == "met"), None)
    for r in results:
        if (exp and r.requirement.category == "education" and r.verdict != "met"
                and "equivalent" in r.requirement.text.lower()):
            r.verdict, r.quote, r.start, r.end = "met", exp.quote, exp.start, exp.end
            r.verified, r.section, r.chunk_id = exp.verified, exp.section, None
            r.rationale = f"equivalent practical experience: the experience requirement is met (RUBRIC §3.8). " \
                          f"Was: {r.rationale}"


# --- storage and CLI --------------------------------------------------------------------------

def git_sha() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=db.ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def create_run(conn: psycopg.Connection, cfg: dict[str, Any], model: str) -> int:
    """A match run records the config, prompt version, models and code version used."""
    return conn.execute("INSERT INTO match_runs (config, config_version, llm_model, embed_model, git_sha) "
                        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                        (json.dumps({**cfg, "prompt_version": PROMPT_VERSION}), cfg["version"], model,
                         llm.embed_model_name(), git_sha())).fetchone()[0]


def load_requirements(conn: psycopg.Connection, job_ref: str) -> tuple[int, list[Requirement]]:
    row = conn.execute("SELECT id FROM jobs WHERE external_ref = %s", (job_ref,)).fetchone()
    if not row:
        raise MatchError(f"job {job_ref} not analysed; run: uv run src/recruiter/jobs.py data/jobs")
    reqs = [Requirement(*r) for r in conn.execute(
        "SELECT id, kind, category, text, min_years, terms FROM job_requirements WHERE job_id = %s ORDER BY ord",
        (row[0],))]
    return row[0], reqs


def store(conn: psycopg.Connection, run_id: int, job_id: int, candidate_id: int, results: list[Result],
          weights: dict[str, float]) -> float:
    s, upper = score([(r.requirement.kind, r.verdict) for r in results], weights)
    n = Counter(r.verdict for r in results)
    with conn.transaction():
        mr = conn.execute("INSERT INTO match_results (run_id, job_id, candidate_id, score, score_upper, n_met, "
                          "n_not_met, n_unknown) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                          (run_id, job_id, candidate_id, s, upper, n["met"], n["not_met"], n["unknown"])).fetchone()[0]
        for r in results:
            conn.execute("INSERT INTO requirement_verdicts (match_result_id, requirement_id, verdict, quote, chunk_id, "
                         "quote_start, quote_end, verified, rationale, evidence_section) "
                         "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                         (mr, r.requirement.id, r.verdict, r.quote, r.chunk_id, r.start, r.end, r.verified,
                          r.rationale[:1000], r.section))
    return s


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser(description="Match candidates against jobs, requirement by requirement.")
    p.add_argument("--jobs", nargs="+", required=True, help="job refs, e.g. J1 J2 J3")
    p.add_argument("--refs", nargs="*", help="only these candidate source refs (default: all indexed)")
    p.add_argument("--run-id", type=int, help="continue this run (skips pairs already matched)")
    p.add_argument("--model", default=None, help="Ollama model (default: LLM_MODEL from .env)")
    args = p.parse_args(argv)
    cfg, model = load_config(), args.model or llm.model_name()
    try:
        with db.connect() as conn:
            run_id = args.run_id if args.run_id is not None else create_run(conn, cfg, model)
            sql = ("SELECT DISTINCT ON (d.id) d.id, d.candidate_id, d.source_ref, d.redacted_text, p.profile "
                   "FROM documents d JOIN candidate_profiles p ON p.document_id = d.id "
                   "WHERE d.status = 'profiled' AND EXISTS (SELECT 1 FROM cv_chunks c WHERE c.document_id = d.id)")
            params: list[Any] = []
            if args.refs:
                sql += " AND d.source_ref = ANY(%s)"
                params.append(args.refs)
            docs = conn.execute(sql + " ORDER BY d.id, p.created_at DESC", params).fetchall()
            jobs = {ref: load_requirements(conn, ref) for ref in args.jobs}
            vectors = {r.id: retrieve.query_vector(r.text) for _, reqs in jobs.values() for r in reqs}
            done = {(j, c) for j, c in conn.execute(
                "SELECT job_id, candidate_id FROM match_results WHERE run_id = %s", (run_id,))}
            todo = [(ref, d) for ref in args.jobs for d in docs if (jobs[ref][0], d[1]) not in done]
            log.info("run %d: %d pair(s) to match with %s (%s, %s)", run_id, len(todo), model, PROMPT_VERSION,
                     cfg["version"])
            started = time.monotonic()
            for i, (ref, (doc_id, cand, src, text, prof)) in enumerate(todo, 1):
                job_id, reqs = jobs[ref]
                t0 = time.monotonic()
                results = match_candidate(conn, doc_id, text, prof, reqs, vectors, cfg["retrieval"]["k"], model)
                s = store(conn, run_id, job_id, cand, results, cfg["weights"])
                n = Counter(r.verdict for r in results)
                log.info("[%d/%d %.0f min] %s × %s: score %.2f (met %d, not_met %d, unknown %d) in %.0fs",
                         i, len(todo), (time.monotonic() - started) / 60, ref, src or doc_id, s,
                         n["met"], n["not_met"], n["unknown"], time.monotonic() - t0)
    except (llm.LLMError, MatchError) as e:
        log.error("❌ stopped: %s", e)
        return 1
    except psycopg.Error as e:
        log.error("❌ %s", e)
        return 1
    log.info("done: run %d", run_id)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
