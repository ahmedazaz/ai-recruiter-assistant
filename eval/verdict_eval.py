"""Compare the matcher's per-requirement verdicts with Claude's labels (Phase 10).

Ground truth: eval/labels/claude/<CV>.yaml gives met / not_met / unknown for every (CV, job,
requirement). Requirements are matched by job, kind and position (R3 = the third required bullet).

Reported: a confusion matrix (label × matcher), agreement, Cohen's kappa, met precision and recall,
and the share of the matcher's quotes that were verified in the CV text.

Usage:
    uv run eval/verdict_eval.py                 # latest match run
    uv run eval/verdict_eval.py --run-id 2
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from recruiter import db  # noqa: E402

LABELS = ROOT / "eval" / "labels" / "claude"
RESULTS = ROOT / "eval" / "results"
V = ("met", "not_met", "unknown")

log = logging.getLogger("verdict_eval")


def label_verdicts(cv: str) -> dict[tuple[str, str, int], str]:
    """Every required item is labelled; preferred items are listed only when met or not_met, so a
    preferred item that is not listed is unknown (no evidence either way)."""
    data = yaml.safe_load((LABELS / f"{cv}.yaml").read_text(encoding="utf-8"))
    return {(job, kind, int(rid[1:]) - 1): v["verdict"]
            for job in ("J1", "J2", "J3") for kind in ("required", "preferred")
            for rid, v in (data.get(job, {}).get(kind) or {}).items()}


def kappa(pairs: list[tuple[str, str]]) -> float:
    n = len(pairs)
    observed = sum(a == b for a, b in pairs) / n
    la, lb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    expected = sum(la[v] * lb[v] for v in V) / n ** 2
    return (observed - expected) / (1 - expected) if expected < 1 else 1.0


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser(description="Compare matcher verdicts with Claude's labels.")
    p.add_argument("--run-id", type=int)
    args = p.parse_args(argv)
    with db.connect() as conn:
        run_id = args.run_id or conn.execute("SELECT max(id) FROM match_runs").fetchone()[0]
        rows = conn.execute(
            "SELECT d.source_ref, j.external_ref, r.kind, "
            "row_number() OVER (PARTITION BY m.id, r.kind ORDER BY r.ord) - 1, r.category, v.verdict, v.verified "
            "FROM requirement_verdicts v JOIN match_results m ON m.id = v.match_result_id "
            "JOIN job_requirements r ON r.id = v.requirement_id JOIN jobs j ON j.id = m.job_id "
            "JOIN documents d ON d.candidate_id = m.candidate_id WHERE m.run_id = %s", (run_id,)).fetchall()
    if not rows:
        log.error("run %s has no verdicts", run_id)
        return 1

    labels: dict[str, dict[tuple[str, str, int], str]] = {}
    pairs, by_cat, disagreements = [], Counter(), Counter()
    cat_total = Counter()
    for cv, job, kind, i, cat, verdict, verified in rows:
        labels.setdefault(cv, label_verdicts(cv))
        key = (job, kind, i)
        if kind == "required" and key not in labels[cv]:
            raise KeyError(f"{cv} {job} R{i + 1} has no label")
        truth = labels[cv].get(key, "unknown")
        pairs.append((truth, verdict))
        cat_total[cat] += 1
        by_cat[cat] += truth == verdict
        if truth != verdict:
            disagreements[(truth, verdict, kind)] += 1
    matrix = {t: {m: sum(1 for a, b in pairs if a == t and b == m) for m in V} for t in V}
    met_pred = sum(b == "met" for _, b in pairs)
    met_true = sum(a == "met" for a, _ in pairs)
    both = matrix["met"]["met"]
    summary: dict[str, Any] = {
        "run_id": run_id, "verdicts": len(pairs), "cvs": len(labels),
        "agreement": round(sum(a == b for a, b in pairs) / len(pairs), 3),
        "kappa": round(kappa(pairs), 3),
        "met_precision": round(both / met_pred, 3) if met_pred else None,
        "met_recall": round(both / met_true, 3) if met_true else None,
        "met_verified": round(sum(v for *_, verdict, v in rows if verdict == "met") / met_pred, 3) if met_pred else None,
        "agreement_by_category": {c: round(by_cat[c] / n, 3) for c, n in sorted(cat_total.items())},
        "confusion_label_x_matcher": matrix,
        "top_disagreements": {f"{t}->{m} ({k})": n for (t, m, k), n in disagreements.most_common(6)},
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = RESULTS / f"{stamp}_verdicts_run{run_id}.json"
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    log.info(json.dumps(summary, indent=2))
    log.info("saved %s", out.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
