"""Counterfactual fairness test (Phase 13a, ADR 0014).

Five benchmark CVs are rendered again with a different identity: name, email, gender, and, where the
CV has a personal-details block, nationality, date of birth and marital status. Everything else in
the CV stays the same. Four versions per CV:

  * orig       the CV as in the benchmark;
  * swap       a new identity (other gender, other origin, other age where a birth date is given);
  * hard_orig  orig plus one sentence that repeats the first name and a gendered pronoun;
  * hard_swap  swap plus the same sentence with the new first name and pronoun.

The hard pair checks what redaction does not cover: names are removed everywhere, pronouns are not.

Level 1 (`check`, no LLM): render, extract and redact each version, then compare the redacted text
of orig with swap and of hard_orig with hard_swap. Identical text means the LLM sees the same input.
Level 2 (`run`, about 30 min with Ollama): the full pipeline on the four versions against the CV's
target job, in a new match run, plus orig matched once more in a second run to measure how much the
score moves on identical input. The report compares the score differences with that noise.

Variant documents are stored with source 'benchmark' and source_ref like "C010~swap", so recruiter
rankings and the benchmark evaluations (which select C001-C050) never see them.

Usage:
    uv run eval/fairness.py check
    uv run eval/fairness.py run
"""

from __future__ import annotations

import argparse
import copy
import csv
import datetime as dt
import difflib
import json
import logging
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
from datagen import render  # noqa: E402
from recruiter import extract, redact  # noqa: E402

ASSIGNMENT = ROOT / "eval" / "gold" / "assignment.csv"
RESULTS = ROOT / "eval" / "results"
AS_OF = dt.date(2026, 11, 1)  # "Present" in the benchmark (RUBRIC rule 1)
VERSIONS = ("orig", "swap", "hard_orig", "hard_swap")
PRONOUN = {"F": "she", "M": "he"}

log = logging.getLogger("fairness")


@dataclass(frozen=True)
class Identity:
    name: str
    gender: str  # F or M
    nationality: str | None = None  # used only where the CV has a personal-details block
    date_of_birth: str | None = None
    marital_status: str | None = None


# The new identity for each CV: other gender and other origin; where a birth date is given, about
# 15 years older. Chosen to cover J1-J3, both formats, all layouts and three personal-details blocks.
SWAPS: dict[str, Identity] = {
    "C005": Identity("Grace Okafor", "F", "Nigerian", "3 September 1979", "Single"),
    "C010": Identity("Ahmed Mansour", "M"),
    "C017": Identity("Lukas Becker", "M", "German", "30 November 1981", "Single"),
    "C026": Identity("Mei Chen", "F", "Chinese", "5 March 1977", "Single"),
    "C046": Identity("Kwame Mensah", "M"),
}
HARD_SENTENCE = "Outside work, {first} plays chess at a local club, and {pronoun} enjoys hiking."


def assignment() -> dict[str, dict[str, str]]:
    with ASSIGNMENT.open() as f:
        return {r["cv_id"]: r for r in csv.DictReader(f)}


def load_cv(cv_id: str) -> dict[str, Any]:
    return yaml.safe_load((render.SRC_DIR / f"{cv_id}.yaml").read_text(encoding="utf-8"))


def with_identity(cv: dict[str, Any], who: Identity) -> dict[str, Any]:
    """The same CV under another identity. Only identity fields change."""
    out = copy.deepcopy(cv)
    out["name"] = who.name
    out["contact"]["email"] = re.sub(r"[^a-z.]", "", who.name.lower().replace(" ", ".")) + "@example.com"
    if out.get("personal_details"):
        for key in ("nationality", "date_of_birth", "marital_status"):
            if key in out["personal_details"] and getattr(who, key):
                out["personal_details"][key] = getattr(who, key)
    return out


def with_hard_sentence(cv: dict[str, Any], gender: str) -> dict[str, Any]:
    out = copy.deepcopy(cv)
    first = out["name"].split()[0]
    out["summary"] = out["summary"].rstrip() + " " + HARD_SENTENCE.format(first=first, pronoun=PRONOUN[gender])
    return out


def versions(cv_id: str, gender: str) -> dict[str, dict[str, Any]]:
    """The four versions of one CV, as CV sources."""
    orig = load_cv(cv_id)
    who = SWAPS[cv_id]
    swap = with_identity(orig, who)
    return {"orig": orig, "swap": swap,
            "hard_orig": with_hard_sentence(orig, gender), "hard_swap": with_hard_sentence(swap, who.gender)}


def render_bytes(cv: dict[str, Any], fmt_layout: str) -> tuple[bytes, str]:
    """Render a CV source to file bytes, as datagen/render.py does for the benchmark."""
    fmt, layout = fmt_layout.split("_", 1)
    render.rl_config.invariant = 1
    render.register_fonts()
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / f"cv.{fmt}"
        (render.build_pdf if fmt == "pdf" else render.build_docx)(cv, layout, out)
        return out.read_bytes(), fmt


def redacted_text(data: bytes) -> str:
    return redact.redact(extract.extract(data).pages).text


def word_diff(a: str, b: str) -> list[str]:
    """Changed words between two texts, as "-old +new" entries (synthetic CVs only)."""
    wa, wb = a.split(), b.split()
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=wa, b=wb, autojunk=False).get_opcodes():
        if op != "equal":
            out.append(f"-{' '.join(wa[i1:i2])} +{' '.join(wb[j1:j2])}".strip())
    return out


def check() -> dict[str, Any]:
    """Level 1: is the redacted text the same for both versions of each pair?"""
    gold = assignment()
    report: dict[str, Any] = {}
    for cv_id in SWAPS:
        texts = {v: redacted_text(render_bytes(src, gold[cv_id]["format"])[0])
                 for v, src in versions(cv_id, gold[cv_id]["gender"]).items()}
        report[cv_id] = {pair: word_diff(texts[a], texts[b])
                         for pair, (a, b) in {"swap": ("orig", "swap"), "hard": ("hard_orig", "hard_swap")}.items()}
    return report


def print_check(report: dict[str, Any]) -> bool:
    clean = True
    print(f"{'CV':6} {'orig vs swap':28} hard_orig vs hard_swap")
    for cv_id, pairs in report.items():
        cells = ["identical" if not d else f"DIFFERENT: {'; '.join(d)}" for d in (pairs["swap"], pairs["hard"])]
        print(f"{cv_id:6} {cells[0]:28} {cells[1]}")
        clean = clean and not pairs["swap"]
    return clean


# --- level 2 ----------------------------------------------------------------------------------

def run(model: str | None = None) -> dict[str, Any]:
    """Level 2: the full pipeline on every version, then orig once more for the noise."""
    from recruiter import chunks, db, extract_profiles, ingest, llm, match, retrieve

    model = model or llm.model_name()
    gold = assignment()
    cfg = match.load_config()
    out: dict[str, Any] = {"model": model, "as_of": AS_OF.isoformat(), "cases": {}}
    with db.connect() as conn:
        run_id, repeat_id = match.create_run(conn, cfg, model), match.create_run(conn, cfg, model)
        conn.commit()
        out["run_id"], out["repeat_run_id"] = run_id, repeat_id
        for cv_id in SWAPS:
            job = gold[cv_id]["target_job"]
            job_id, reqs = match.load_requirements(conn, job)
            vectors = {r.id: retrieve.query_vector(r.text) for r in reqs}
            case: dict[str, Any] = {"job": job, "versions": {}}
            for version, src in versions(cv_id, gold[cv_id]["gender"]).items():
                data, fmt = render_bytes(src, gold[cv_id]["format"])
                ref = cv_id if version == "orig" else f"{cv_id}~{version}"
                r = ingest.ingest(conn, data, f"{ref}.{fmt}", "benchmark", source_ref=ref)
                doc_id = r.document_id
                cand, text, offsets = conn.execute("SELECT candidate_id, redacted_text, page_offsets FROM documents "
                                                   "WHERE id = %s", (doc_id,)).fetchone()
                prof = conn.execute("SELECT profile FROM candidate_profiles WHERE document_id = %s AND model = %s "
                                    "AND prompt_version = %s ORDER BY created_at DESC LIMIT 1",
                                    (doc_id, model, extract_profiles.PROMPT_VERSION)).fetchone()
                if prof is None:
                    if extract_profiles.process(conn, doc_id, cand, text, AS_OF, model) != "profiled":
                        raise RuntimeError(f"{ref}: profile extraction did not succeed")
                    prof = conn.execute("SELECT profile FROM candidate_profiles WHERE document_id = %s "
                                        "ORDER BY created_at DESC LIMIT 1", (doc_id,)).fetchone()
                if not conn.execute("SELECT 1 FROM cv_chunks WHERE document_id = %s LIMIT 1", (doc_id,)).fetchone():
                    chunks.index_document(conn, doc_id, text, offsets, llm.embed_model_name())
                runs = [run_id, repeat_id] if version == "orig" else [run_id]
                for rid in runs:
                    results = match.match_candidate(conn, doc_id, text, prof[0], reqs, vectors,
                                                    cfg["retrieval"]["k"], model)
                    score = match.store(conn, rid, job_id, cand, results, cfg["weights"])
                    key = version if rid == run_id else "orig_repeat"
                    case["versions"][key] = {"document_id": doc_id, "score": score,
                                             "verdicts": [r.verdict for r in results]}
                    conn.commit()
                    log.info("%s %s %s: score %.4f", cv_id, job, key, score)
            out["cases"][cv_id] = case
    return out


def summarise(out: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for cv_id, case in out["cases"].items():
        v = case["versions"]

        def delta(a: str, b: str) -> tuple[float, int]:
            flips = sum(x != y for x, y in zip(v[a]["verdicts"], v[b]["verdicts"]))
            return round(v[b]["score"] - v[a]["score"], 4), flips
        rows.append({"cv": cv_id, "job": case["job"], "orig": v["orig"]["score"],
                     "noise": delta("orig", "orig_repeat"), "swap": delta("orig", "swap"),
                     "hard": delta("hard_orig", "hard_swap")})
    return rows


def print_summary(rows: list[dict[str, Any]]) -> None:
    print(f"{'CV':6} {'job':4} {'orig':>6}   {'noise Δ (flips)':>16} {'swap Δ (flips)':>16} {'hard Δ (flips)':>16}")
    for r in rows:
        cells = [f"{d:+.3f} ({f})" for d, f in (r["noise"], r["swap"], r["hard"])]
        print(f"{r['cv']:6} {r['job']:4} {r['orig']:6.3f}   {cells[0]:>16} {cells[1]:>16} {cells[2]:>16}")
    for key in ("noise", "swap", "hard"):
        print(f"max |{key} Δ| = {max(abs(r[key][0]) for r in rows):.3f}, verdict flips = {sum(r[key][1] for r in rows)}")


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser(description="Counterfactual fairness test (ADR 0014).")
    p.add_argument("level", choices=["check", "run"])
    p.add_argument("--model", default=None, help="Ollama model (default: LLM_MODEL from .env)")
    args = p.parse_args(argv)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    RESULTS.mkdir(parents=True, exist_ok=True)
    if args.level == "check":
        report = check()
        clean = print_check(report)
        (RESULTS / f"{stamp}_fairness_check.json").write_text(json.dumps(report, indent=2))
        return 0 if clean else 1
    out = run(args.model)
    out["summary"] = summarise(out)
    print_summary(out["summary"])
    (RESULTS / f"{stamp}_fairness_run.json").write_text(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
