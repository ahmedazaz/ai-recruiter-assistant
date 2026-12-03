"""Measure LLM profile extraction against the hidden specs (Phase 7). Dev split by default.

Runs the extraction on the redacted text stored by ingestion (nothing is written to the database)
and compares it with `truth` in eval/gold/cv_specs/:

  * validity: valid on the first call, valid after the retry, failed;
  * hallucination rate: extracted items whose quote is not in the CV (dropped) / all items;
  * evidence coverage: share of truth skills whose quote overlaps the quote of an extracted skill
    (position-based, so "Postgres" vs "SQL" naming does not matter), by strength;
  * context accuracy: for covered skills, extracted context matches the truth location;
  * experience: mean absolute error of the computed total years, and share within 0.5 years;
  * education: highest extracted level equals the highest truth level;
  * seconds per CV.

Usage:
    uv run eval/extraction_eval.py                  # dev, model from .env
    uv run eval/extraction_eval.py --model qwen3:8b --refs C002 C005
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import logging
import re
import sys
import time
from collections import Counter
from pathlib import Path
from statistics import mean
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from recruiter import db, llm  # noqa: E402
from recruiter.profile import PROMPT_VERSION, ProfileError, SectionMap, extract_profile, normalise  # noqa: E402

SPEC_DIR = ROOT / "eval" / "gold" / "cv_specs"
ASSIGNMENT = ROOT / "eval" / "gold" / "assignment.csv"
RESULTS = ROOT / "eval" / "results"
AS_OF = dt.date(2026, 11, 1)  # "Present" in the benchmark (RUBRIC rule 1)
LEVELS = ["other", "bootcamp", "diploma", "bachelor", "master", "phd"]
WHERE_CONTEXT = {"experience": "work_experience", "skills": "skills_list", "projects": "project",
                 "education": "education", "certifications": "certification", "summary": "summary"}

log = logging.getLogger("extraction_eval")


def spans(text: str, quote: str) -> list[tuple[int, int]]:
    q = normalise(quote)
    return [(m.start(), m.start() + len(q)) for m in re.finditer(re.escape(q), text)] if q else []


def overlaps(a: list[tuple[int, int]], b: list[tuple[int, int]]) -> bool:
    return any(s1 < e2 and s2 < e1 for s1, e1 in a for s2, e2 in b)


def compare(profile: dict[str, Any], truth: dict[str, Any], cv_text: str) -> dict[str, Any]:
    text = SectionMap(cv_text).text
    extracted = [(spans(text, s["quote"]), s["context"]) for s in profile["skills"]]
    skills = []
    for t in truth["skills"]:
        t_spans = spans(text, t["quote"])
        hits = [ctx for sp, ctx in extracted if overlaps(t_spans, sp)]
        expected = WHERE_CONTEXT.get(re.sub(r"\[.*", "", t["where"]).split(".")[0])
        skills.append({"strength": t["strength"], "covered": bool(hits),
                       "context_ok": expected in hits if hits else None})
    levels = [e["level"] for e in profile["education"]]
    truth_levels = [e["level"] for e in truth["education"]]
    years = profile["computed"]["total_experience_years"]
    return {"skills": skills,
            "years_error": abs(years - truth["total_experience_years"]),
            "education_ok": (max(levels, key=LEVELS.index) if levels else None) ==
                            (max(truth_levels, key=LEVELS.index) if truth_levels else None)}


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok = [r for r in rows if "compare" in r]
    skills = [s for r in ok for s in r["compare"]["skills"]]
    by_strength: dict[str, list[bool]] = {}
    for s in skills:
        by_strength.setdefault(s["strength"], []).append(s["covered"])
    kept = sum(sum(r["kept"].values()) for r in ok)
    dropped = sum(sum(r["dropped"].values()) for r in ok)
    context = [s["context_ok"] for s in skills if s["context_ok"] is not None]
    return {
        "cvs": len(rows),
        "valid_first_try": sum(r.get("retries") == 0 for r in rows) / len(rows),
        "valid_after_retry": len(ok) / len(rows),
        "hallucination_rate": dropped / (kept + dropped) if kept + dropped else 0.0,
        "evidence_coverage": mean(s["covered"] for s in skills) if skills else None,
        "coverage_by_strength": {k: round(mean(v), 3) for k, v in sorted(by_strength.items())},
        "context_accuracy": mean(context) if context else None,
        "years_mae": mean(r["compare"]["years_error"] for r in ok) if ok else None,
        "years_within_0.5": mean(r["compare"]["years_error"] <= 0.5 for r in ok) if ok else None,
        "education_accuracy": mean(r["compare"]["education_ok"] for r in ok) if ok else None,
        "seconds_mean": mean(r["seconds"] for r in ok) if ok else None,
        "seconds_max": max(r["seconds"] for r in ok) if ok else None,
    }


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser(description="Measure LLM profile extraction (dev split by default).")
    p.add_argument("--model", default=None)
    p.add_argument("--refs", nargs="*", help="only these CVs (default: all dev CVs)")
    args = p.parse_args(argv)
    model = args.model or llm.model_name()
    with ASSIGNMENT.open() as f:
        refs = args.refs or sorted(r["cv_id"] for r in csv.DictReader(f) if r["split"] == "dev")

    with db.connect() as conn:
        texts = dict(conn.execute("SELECT source_ref, redacted_text FROM documents "
                                  "WHERE source = 'benchmark' AND source_ref = ANY(%s)", (refs,)).fetchall())
    missing = sorted(set(refs) - set(texts))
    if missing:
        log.error("not ingested: %s", missing)
        return 1

    rows = []
    started = time.monotonic()
    log.info("%s on %d CVs; one line per CV as it finishes", model, len(refs))
    for i, ref in enumerate(refs, 1):
        truth = yaml.safe_load((SPEC_DIR / f"{ref}.yaml").read_text(encoding="utf-8"))["truth"]
        try:
            r = extract_profile(texts[ref], AS_OF, model=model)
        except ProfileError as e:
            log.info("%s: FAILED (%s)", ref, e)
            rows.append({"cv": ref, "error": str(e)})
            continue
        except llm.LLMError as e:
            log.error("❌ stopped: %s", e)
            return 1
        cmp = compare(r.profile, truth, texts[ref])
        covered = sum(s["covered"] for s in cmp["skills"])
        log.info("[%d/%d %.0f min] %s: %.1fs retries=%d dropped=%d coverage=%d/%d years_err=%.2f edu=%s",
                 i, len(refs), (time.monotonic() - started) / 60, ref, r.seconds,
                 r.retries, sum(r.dropped.values()), covered, len(cmp["skills"]), cmp["years_error"],
                 cmp["education_ok"])
        rows.append({"cv": ref, "retries": r.retries, "seconds": r.seconds, "kept": dict(r.kept),
                     "dropped": dict(r.dropped), "compare": cmp, "profile": r.profile})

    summary = summarise(rows)
    summary["wall_clock_minutes"] = round((time.monotonic() - started) / 60, 1)
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = RESULTS / f"{stamp}_extraction_{model.replace(':', '-')}.json"
    out.write_text(json.dumps({"model": model, "prompt_version": PROMPT_VERSION, "summary": summary,
                               "rows": rows}, indent=2), encoding="utf-8")
    log.info("\n%s %s on %d CVs", model, PROMPT_VERSION, len(rows))
    for k, v in summary.items():
        log.info("  %-22s %s", k, f"{v:.3f}" if isinstance(v, float) else v)
    log.info("saved %s", out.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
