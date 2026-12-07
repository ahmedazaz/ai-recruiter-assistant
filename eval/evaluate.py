"""Evaluate a ranker on the benchmark (brief §6): NDCG@5/10, Precision@5/10, Recall@5/10 per job and mean.

For each job, the ranker orders every CV of the chosen split; the metrics compare that order with
eval/labels/labels_claude.csv. Two hard-case metrics (ADR 0005) sit beside them:

  * ndcg_in_domain@10: NDCG@10 over only the candidates with label >= 1 for the job, kept in the
    ranker's order. It asks whether the ranker tells strong from weak inside the field, not just
    an analyst from a mechanical engineer.
  * stuffers@5: keyword-stuffing CVs (hard case from the dataset plan) that are not a good fit
    (label < 2) but appear in the top 5. Target: 0.
 CV text is the redacted text stored by ingestion (run
`uv run src/recruiter/ingest.py data/cvs --source benchmark` first); job text is data/jobs/.

The test split is scored once, at the end (brief §6), so it needs --final. Results go to
eval/results/<time>_<ranker>_<split>.json and to the eval_runs table.

Usage:
    uv run eval/evaluate.py --ranker bm25                    # dev split
    uv run eval/evaluate.py --ranker dense                   # or hybrid (BM25 + dense, RRF)
    uv run eval/evaluate.py --ranker matcher --run-id 3
    uv run eval/evaluate.py --ranker bm25 --split test --final
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import logging
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from statistics import mean
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "eval"))
import metrics  # noqa: E402
import rankers  # noqa: E402
from recruiter import bm25, db  # noqa: E402

LABELS = ROOT / "eval" / "labels" / "labels_claude.csv"
ASSIGNMENT = ROOT / "eval" / "gold" / "assignment.csv"  # split only; the system never reads eval/gold
JOBS_DIR = ROOT / "data" / "jobs"
RESULTS = ROOT / "eval" / "results"
DATASET_TAG = "dataset-v1"

# A ranker gets the job text and {cv_id: cv_text} and returns [(cv_id, score)], best first.
Ranker = Callable[[str, Mapping[str, str]], list[tuple[str, float]]]
RANKERS: dict[str, tuple[Ranker, dict[str, Any]]] = {
    "bm25": (lambda job, cvs: bm25.BM25(cvs).rank(job), {"k1": bm25.K1, "b": bm25.B, "query": "full JD text"}),
}
DB_RANKERS = ("dense", "hybrid")  # need the stored chunk embeddings (eval/rankers.py)
MATCHER = "matcher"  # reads a stored match run (src/recruiter/match.py) instead of ranking here

log = logging.getLogger("evaluate")


class EvalError(RuntimeError):
    pass


def load_labels() -> dict[tuple[str, str], int]:
    with LABELS.open() as f:
        return {(r["cv_id"], r["job_id"]): int(r["label"]) for r in csv.DictReader(f)}


def load_split(split: str) -> list[str]:
    with ASSIGNMENT.open() as f:
        return sorted(r["cv_id"] for r in csv.DictReader(f) if r["split"] == split)


def load_stuffers() -> set[str]:
    with ASSIGNMENT.open() as f:
        return {r["cv_id"] for r in csv.DictReader(f) if r["hard_case"] == "keyword_stuffing"}


def load_jobs() -> dict[str, str]:
    return {p.name.split("_", 1)[0]: p.read_text(encoding="utf-8") for p in sorted(JOBS_DIR.glob("J*.md"))}


def load_cvs(conn: Any, cv_ids: list[str]) -> dict[str, str]:
    rows = conn.execute("SELECT source_ref, redacted_text FROM documents "
                        "WHERE source = 'benchmark' AND status IN ('extracted', 'profiled') AND source_ref = ANY(%s)",
                        (cv_ids,)).fetchall()
    cvs = dict(rows)
    missing = sorted(set(cv_ids) - set(cvs))
    if missing:
        raise EvalError(f"{len(missing)} CVs not ingested (e.g. {missing[0]}); "
                        "run: uv run src/recruiter/ingest.py data/cvs --source benchmark")
    return cvs


def matcher_rankings(conn: Any, run_id: int | None, jobs: list[str],
                     cv_ids: list[str]) -> tuple[int, dict[str, Any], dict[str, list[tuple[str, float]]]]:
    """Order by score, then score_upper, then CV id, from one match run (default: the latest)."""
    run = conn.execute("SELECT id, config, llm_model, embed_model, git_sha FROM match_runs "
                       + ("WHERE id = %s" if run_id else "ORDER BY id DESC LIMIT 1"),
                       (run_id,) if run_id else ()).fetchone()
    if not run:
        raise EvalError("no match run found; run: uv run src/recruiter/match.py ...")
    rankings = {}
    for job in jobs:
        rows = conn.execute(
            "SELECT d.source_ref, m.score, m.score_upper FROM match_results m "
            "JOIN jobs j ON j.id = m.job_id JOIN documents d ON d.candidate_id = m.candidate_id "
            "WHERE m.run_id = %s AND j.external_ref = %s AND d.source_ref = ANY(%s) "
            "ORDER BY m.score DESC, m.score_upper DESC, d.source_ref", (run[0], job, cv_ids)).fetchall()
        missing = sorted(set(cv_ids) - {r[0] for r in rows})
        if missing:
            raise EvalError(f"run {run[0]} has no {job} result for {len(missing)} CVs (e.g. {missing[0]})")
        rankings[job] = [(cv, s) for cv, s, _ in rows]
    config = {"run_id": run[0], "config": run[1], "llm_model": run[2], "embed_model": run[3], "git_sha": run[4]}
    return run[0], config, rankings


def score_rankings(rankings: Mapping[str, list[str]], labels: Mapping[tuple[str, str], int],
                   stuffers: set[str] = frozenset()) -> dict[str, Any]:
    """Metrics per job and their mean over jobs. Each ranking must cover the job's whole pool."""
    per_job = {}
    for job, order in rankings.items():
        ranked = [labels[(cv, job)] for cv in order]
        row = metrics.all_metrics(ranked)
        in_domain = [rel for rel in ranked if rel >= 1]
        row["ndcg_in_domain@10"] = metrics.ndcg(in_domain, in_domain, 10)
        row["stuffers@5"] = sum(cv in stuffers and labels[(cv, job)] < metrics.RELEVANT for cv in order[:5])
        per_job[job] = row
    names = next(iter(per_job.values())).keys()
    mean_row = {}
    for name in names:
        values = [m[name] for m in per_job.values() if m[name] is not None]
        mean_row[name] = mean(values) if values else None
    return {"per_job": per_job, "mean": mean_row}


def print_table(result: dict[str, Any]) -> None:
    cols = list(result["mean"])
    width = max(len(c) for c in cols) + 1
    log.info("%-6s %s", "job", " ".join(f"{c:>{width}}" for c in cols))
    for job, row in [*result["per_job"].items(), ("mean", result["mean"])]:
        log.info("%-6s %s", job, " ".join(f"{'-' if row[c] is None else f'{row[c]:.3f}':>{width}}" for c in cols))


def git_sha() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--ranker", choices=sorted([*RANKERS, *DB_RANKERS, MATCHER]), required=True)
    p.add_argument("--run-id", type=int, help="matcher: the match run to score (default: latest)")
    p.add_argument("--split", choices=("dev", "test"), default="dev")
    p.add_argument("--final", action="store_true", help="required for the test split (score it once)")
    p.add_argument("--no-db", action="store_true", help="do not record the run in eval_runs")
    args = p.parse_args(argv)
    if args.split == "test" and not args.final:
        log.error("the test split is scored once, at the end; pass --final if this is that run")
        return 2

    labels, jobs, cv_ids = load_labels(), load_jobs(), load_split(args.split)
    try:
        with db.connect() as conn:
            if args.ranker == MATCHER:
                _, config, rankings = matcher_rankings(conn, args.run_id, list(jobs), cv_ids)
            elif args.ranker in DB_RANKERS:
                config, rankings = rankers.rank_all(conn, args.ranker, jobs, load_cvs(conn, cv_ids))
            else:
                ranker, config = RANKERS[args.ranker]
                cvs = load_cvs(conn, cv_ids)
                rankings = {job: ranker(text, cvs) for job, text in jobs.items()}
            result = score_rankings({j: [cv for cv, _ in r] for j, r in rankings.items()}, labels,
                                    load_stuffers())
            record = {"ranker": args.ranker, "config": config, "split": args.split, "n_cvs": len(cv_ids),
                      "dataset_tag": DATASET_TAG, "git_sha": git_sha(), "labels": LABELS.name, **result,
                      "rankings": {j: [[cv, round(s, 4)] for cv, s in r] for j, r in rankings.items()}}
            if not args.no_db:
                conn.execute("INSERT INTO eval_runs (dataset_tag, split, metrics, notes) VALUES (%s, %s, %s, %s)",
                             (DATASET_TAG, args.split, json.dumps(record), f"ranker={args.ranker}"))
    except (EvalError, RuntimeError) as e:
        log.error("❌ %s", e)
        return 1

    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = RESULTS / f"{stamp}_{args.ranker}_{args.split}.json"
    out.write_text(json.dumps(record, indent=2), encoding="utf-8")
    log.info("%s on %s (%d CVs × %d jobs)", args.ranker, args.split, len(cv_ids), len(jobs))
    print_table(result)
    log.info("saved %s", out.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
