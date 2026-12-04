"""Measure job description analysis against eval/gold/job_requirements (Phase 8).

Runs the analysis on data/jobs/*.md (nothing is written to the database) and compares it with the
gold requirements, matched by quote (the gold `jd_quote` is the bullet text):

  * requirements found / gold, and matched by quote;
  * kind accuracy (required / preferred), category accuracy, min_years accuracy;
  * term recall: gold `any_of` terms that are written in the bullet and were extracted. Gold terms
    not written in the bullet (synonyms such as "GitHub Actions" for "CI/CD") are out of scope by
    design and reported separately.

Usage:
    uv run eval/jd_eval.py
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import sys
from pathlib import Path
from statistics import mean
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from recruiter import jobs, llm  # noqa: E402

GOLD = ROOT / "eval" / "gold" / "job_requirements"
RESULTS = ROOT / "eval" / "results"

log = logging.getLogger("jd_eval")


def norm(text: str) -> str:
    return re.sub(r"[\s.]+", " ", text.replace("’", "'")).strip().lower()


def term_found(gold_term: str, terms: list[str]) -> bool:
    g = norm(gold_term)
    return any(g in norm(t) or norm(t) in g for t in terms)


def compare(job: jobs.JobAnalysis, gold: dict[str, Any]) -> dict[str, Any]:
    ours = {norm(r.text): r for r in job.requirements}
    rows = []
    for g in gold["requirements"]:
        r = ours.get(norm(g["jd_quote"]))
        if r is None:
            rows.append({"id": g["id"], "matched": False})
            continue
        in_text = [t for t in g.get("any_of", []) if norm(t) in norm(g["jd_quote"])]
        rows.append({
            "id": g["id"], "matched": True,
            "kind_ok": r.kind == g["type"],
            "category_ok": r.category == g["category"], "category": r.category, "gold_category": g["category"],
            "years_ok": r.min_years == g.get("min_years"),
            "terms": r.terms, "gold_terms_in_text": in_text,
            "terms_found": sum(term_found(t, r.terms) for t in in_text),
            "gold_terms_not_in_text": len(g.get("any_of", [])) - len(in_text),
        })
    return {"found": len(job.requirements), "gold": len(gold["requirements"]), "rows": rows}


def summarise(per_job: dict[str, dict[str, Any]], seconds: float, retries: int) -> dict[str, Any]:
    rows = [r for j in per_job.values() for r in j["rows"]]
    m = [r for r in rows if r["matched"]]
    in_text = sum(len(r["gold_terms_in_text"]) for r in m)
    return {
        "requirements_found": sum(j["found"] for j in per_job.values()),
        "requirements_gold": len(rows),
        "matched_by_quote": len(m) / len(rows),
        "kind_accuracy": mean(r["kind_ok"] for r in m),
        "category_accuracy": mean(r["category_ok"] for r in m),
        "min_years_accuracy": mean(r["years_ok"] for r in m),
        "term_recall_in_text": sum(r["terms_found"] for r in m) / in_text if in_text else None,
        "gold_terms_not_in_text": sum(r["gold_terms_not_in_text"] for r in m),
        "retries": retries,
        "seconds_total": round(seconds, 1),
    }


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    model = argv[0] if argv else llm.model_name()
    per_job, seconds, retries, dropped = {}, 0.0, 0, {}
    for f in sorted((ROOT / "data" / "jobs").glob("*.md")):
        ref = f.stem.split("_")[0]
        gold = json.loads((GOLD / f"{ref}.json").read_text(encoding="utf-8"))
        try:
            job = jobs.analyse(f.read_text(encoding="utf-8"), model=model)
        except llm.LLMError as e:
            log.error("❌ stopped: %s", e)
            return 1
        per_job[ref] = compare(job, gold)
        seconds, retries = seconds + job.seconds, retries + job.retries
        dropped[ref] = dict(job.dropped)
        for r in per_job[ref]["rows"]:
            if r["matched"] and not (r["category_ok"] and r["years_ok"]
                                     and r["terms_found"] == len(r["gold_terms_in_text"])):
                log.info("  %s: category %s (gold %s), terms %s, gold terms in text %s", r["id"], r["category"],
                         r["gold_category"], r["terms"], r["gold_terms_in_text"])
        log.info("%s: %d/%d requirements, %.1fs, dropped %s", ref, per_job[ref]["found"], per_job[ref]["gold"],
                 job.seconds, dict(job.dropped))

    summary = summarise(per_job, seconds, retries)
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = RESULTS / f"{stamp}_jd_{model.replace(':', '-')}.json"
    out.write_text(json.dumps({"model": model, "prompt_version": jobs.PROMPT_VERSION, "summary": summary,
                               "dropped": dropped, "jobs": per_job}, indent=2), encoding="utf-8")
    log.info("\n%s %s", model, jobs.PROMPT_VERSION)
    for k, v in summary.items():
        log.info("  %-24s %s", k, f"{v:.3f}" if isinstance(v, float) else v)
    log.info("saved %s", out.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
