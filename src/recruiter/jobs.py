"""Job description analysis: requirement bullets split in code, classified by the LLM (Phase 8).

Steps:
  1. Code splits the job description (Markdown) by its `##` headings. Bullets under a "required"
     heading (Requirements, Qualifications, ...) become `required`; bullets under a "preferred"
     heading (Nice to have, Preferred, ...) become `preferred`. Responsibilities and the rest are not
     requirements. Each bullet is one requirement and its text is kept verbatim, so it is its own
     quote. Whether a requirement is required is never left to the model.
  2. The LLM classifies each bullet in a small call: category, minimum years, and the terms it names.
  3. Code verifies the answer: `min_years` must be a number written in the bullet, and every term must
     appear in the bullet. Anything else is dropped and counted. Synonyms are not invented here;
     matching related wording is the retriever's and matcher's job (Phases 9 and 10).

A description without a recognised requirements heading raises JobError: a person has to look at it.

Usage:
    uv run src/recruiter/jobs.py data/jobs                  # analyse and store every job file
    uv run src/recruiter/jobs.py data/jobs/J1_ml_engineer.md --reprocess
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psycopg
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from recruiter import db, llm

PROMPT_VERSION = "jd-v1"

REQUIRED_HEADINGS = {"requirements", "required", "required qualifications", "qualifications", "must have",
                     "must-have", "what you bring", "what we are looking for", "what we're looking for"}
PREFERRED_HEADINGS = {"nice to have", "nice-to-have", "preferred", "preferred qualifications", "bonus",
                      "bonus points", "good to have"}

Category = Literal["skill", "experience", "education", "certification", "language", "domain", "soft_skill"]

log = logging.getLogger("recruiter.jobs")


class JobError(RuntimeError):
    """The description cannot be analysed safely; a person has to look at it."""


class RequirementInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: Category
    min_years: int | None = Field(description="Minimum years of experience written in the requirement, or null")
    terms: list[str] = Field(description="Tools, technologies, fields or qualifications named in the "
                                         "requirement, each copied exactly from it")


PROMPT = """You classify one requirement from a job description, as JSON that follows the given schema.

category:
- experience: an amount of professional experience ("3+ years building ML systems").
- skill: a technical skill, tool, language or method.
- education: a degree or field of study.
- certification: a named certificate.
- language: a spoken language.
- domain: experience in an industry or business area (payments, retail).
- soft_skill: communication, teamwork, stakeholder work.

min_years: the number of years written in the requirement, otherwise null.
terms: every tool, technology, method, field or qualification the requirement names, copied exactly
as written in it (e.g. "FastAPI", "Django", "Flask", "REST APIs"). Do not add synonyms or anything
that is not written in the requirement. Use an empty list if it names none.
"""


@dataclass
class Requirement:
    ord: int
    kind: Literal["required", "preferred"]
    text: str
    category: str | None = None
    min_years: int | None = None
    terms: list[str] = field(default_factory=list)


@dataclass
class JobAnalysis:
    title: str
    description: str
    requirements: list[Requirement]
    retries: int = 0
    seconds: float = 0.0
    dropped: Counter[str] = field(default_factory=Counter)


def _heading_kind(heading: str) -> str | None:
    h = re.sub(r"[^a-z' -]", "", heading.lower()).strip()
    if h in REQUIRED_HEADINGS:
        return "required"
    if h in PREFERRED_HEADINGS:
        return "preferred"
    return None


def split_requirements(markdown: str) -> tuple[str, list[Requirement]]:
    """Title (first `#` heading) and the requirement bullets with their kind. Pure code, no LLM."""
    title, kind, reqs = "", None, []
    for line in markdown.splitlines():
        if m := re.match(r"#\s+(.+)", line):
            title = title or m.group(1).strip()
        elif m := re.match(r"#{2,}\s+(.+)", line):
            kind = _heading_kind(m.group(1))
        elif kind and (m := re.match(r"\s*[-*•]\s+(.+)", line)):
            reqs.append(Requirement(len(reqs), kind, m.group(1).strip()))  # type: ignore[arg-type]
        elif kind and reqs and line.startswith((" ", "\t")) and line.strip():
            reqs[-1].text += " " + line.strip()                            # wrapped bullet
    if not title:
        raise JobError("no '# Title' heading found")
    if not any(r.kind == "required" for r in reqs):
        raise JobError("no requirement bullets under a recognised heading (e.g. '## Requirements')")
    return title, reqs


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("’", "'").replace("–", "-").replace("—", "-")).strip().lower()


def verify(info: RequirementInfo, text: str) -> tuple[int | None, list[str], Counter[str]]:
    """Keep only a year count and terms that are written in the requirement text."""
    dropped: Counter[str] = Counter()
    years = info.min_years
    if years is not None and not re.search(rf"(?<!\d){years}(?!\d)", text):
        years, dropped["min_years"] = None, 1
    terms, seen, norm_text = [], set(), _norm(text)
    for t in info.terms:
        key = _norm(t)
        if not key or key in seen:
            continue
        if key in norm_text:
            seen.add(key)
            terms.append(t.strip())
        else:
            dropped["terms"] += 1
    return years, terms, dropped


def _classify(text: str, title: str, model: str | None,
              chat: Callable[..., llm.ChatResult]) -> tuple[RequirementInfo, int, float]:
    messages = [{"role": "system", "content": PROMPT},
                {"role": "user", "content": f"Job: {title}\nRequirement: {text}"}]
    seconds, last_error = 0.0, ""
    for retries in (0, 1):
        result = chat(messages, RequirementInfo.model_json_schema(), model=model)
        seconds += result.seconds
        try:
            return RequirementInfo.model_validate_json(result.content), retries, seconds
        except (ValidationError, json.JSONDecodeError) as e:
            last_error = (f"invalid JSON at character {e.pos}" if isinstance(e, json.JSONDecodeError) else
                          "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}"
                                    for x in e.errors(include_input=False)[:10]))
            messages += [{"role": "assistant", "content": result.content},
                         {"role": "user", "content": f"That output was invalid: {last_error}. "
                                                     "Return the corrected JSON only."}]
    raise JobError(f"requirement could not be classified after 2 attempts ({last_error[:300]})")


def analyse(markdown: str, model: str | None = None, chat: Callable[..., llm.ChatResult] = llm.chat) -> JobAnalysis:
    title, reqs = split_requirements(markdown)
    result = JobAnalysis(title, markdown, reqs)
    for r in reqs:
        info, retries, seconds = _classify(r.text, title, model, chat)
        r.category = info.category
        r.min_years, r.terms, dropped = verify(info, r.text)
        result.retries += retries
        result.seconds += seconds
        result.dropped += dropped
    return result


# --- storage ---------------------------------------------------------------------------------

def store(conn: psycopg.Connection, ref: str, job: JobAnalysis, model: str, reprocess: bool = False) -> int:
    """Insert or replace the job and its requirements. Refuses to replace requirements that have
    matching results, because deleting them would delete those verdicts too."""
    with conn.transaction():
        row = conn.execute("SELECT id FROM jobs WHERE external_ref = %s", (ref,)).fetchone()
        if row:
            job_id = row[0]
            if not reprocess:
                raise JobError(f"{ref} is already analysed (use --reprocess to replace it)")
            if conn.execute("SELECT 1 FROM match_results WHERE job_id = %s LIMIT 1", (job_id,)).fetchone():
                raise JobError(f"{ref} has match results; its requirements cannot be replaced")
            conn.execute("UPDATE jobs SET title = %s, description = %s WHERE id = %s",
                         (job.title, job.description, job_id))
            conn.execute("DELETE FROM job_requirements WHERE job_id = %s", (job_id,))
        else:
            job_id = conn.execute("INSERT INTO jobs (external_ref, title, description) VALUES (%s, %s, %s) "
                                  "RETURNING id", (ref, job.title, job.description)).fetchone()[0]
        for r in job.requirements:
            conn.execute("INSERT INTO job_requirements (job_id, ord, kind, category, text, min_years, terms, "
                         "model, prompt_version) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                         (job_id, r.ord, r.kind, r.category, r.text, r.min_years, r.terms, model, PROMPT_VERSION))
    return job_id


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser(description="Analyse job descriptions into structured requirements.")
    p.add_argument("paths", nargs="+", type=Path, help="job Markdown files or folders")
    p.add_argument("--model", default=None, help="Ollama model (default: LLM_MODEL from .env)")
    p.add_argument("--reprocess", action="store_true", help="replace jobs that are already analysed")
    args = p.parse_args(argv)
    model = args.model or llm.model_name()
    files = sorted(f for path in args.paths for f in (path.glob("*.md") if path.is_dir() else [path]))

    failed = 0
    try:
        with db.connect() as conn:
            for f in files:
                ref = f.stem.split("_")[0]  # J1_ml_engineer.md -> J1
                try:
                    job = analyse(f.read_text(encoding="utf-8"), model=model)
                    store(conn, ref, job, model, args.reprocess)
                except JobError as e:
                    log.error("%s: %s", ref, e)
                    failed += 1
                    continue
                kinds = Counter(r.kind for r in job.requirements)
                log.info("%s: %d required, %d preferred in %.1fs (retries %d, dropped %s)", ref,
                         kinds["required"], kinds["preferred"], job.seconds, job.retries, dict(job.dropped))
    except llm.LLMError as e:
        log.error("❌ stopped: %s", e)
        return 1
    except psycopg.Error as e:
        log.error("❌ %s", e)
        return 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
