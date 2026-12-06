"""Offline ablations and error analysis over a stored match run (Phase 11, ADR 0010).

No LLM call is made. Each variant changes the stored verdicts or the scoring, ranks the candidates
again and scores the ranking with the same metrics as eval/evaluate.py:

  * full: the run as stored (score, then score_upper);
  * no_listed_only: a required item that code turned to unknown because the quote sat only in a
    skills list or the headline (RUBRIC §2) counts as met again;
  * no_equivalence: an education item met through equivalent experience (RUBRIC §3.8) is unknown
    again (its verdict before the rule is not stored; unknown is the honest default);
  * equal_weights: required and preferred items weigh the same;
  * by_upper: rank by score_upper first, so unknown items count as met;
  * core_gate: candidates with every core item met (RUBRIC quick reference) rank above the others.
    The core items come from the same rubric as the labels, so this variant is optimistic.

The rule each variant undoes is read from the stored rationale prefix written by
src/recruiter/match.py.

The error analysis groups the CVs by hard case (eval/gold/assignment.csv, evaluation code only):
verdict agreement with the labels, and ranking inversions (pairs ordered against their labels).

Usage:
    uv run eval/ablation.py --run-id 3
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import logging
import sys
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "eval"))
import evaluate  # noqa: E402
import verdict_eval  # noqa: E402
from recruiter import db, match  # noqa: E402

LISTED = "only listed in a skills section"
EQUIVALENT = "equivalent practical experience"
# Positions (0-based, among the job's required items) of the core items in the RUBRIC quick reference.
CORE = {"J1": {1, 2, 3}, "J2": {1, 2, 3}, "J3": {1, 2, 4}}

log = logging.getLogger("ablation")


@dataclass(frozen=True)
class V:
    cv: str
    job: str
    kind: str
    pos: int  # position among the job's items of this kind
    category: str | None
    verdict: str
    rationale: str


def load_verdicts(conn: Any, run_id: int, cv_ids: list[str]) -> list[V]:
    rows = conn.execute(
        "SELECT d.source_ref, j.external_ref, r.kind, "
        "row_number() OVER (PARTITION BY m.id, r.kind ORDER BY r.ord) - 1, r.category, v.verdict, v.rationale "
        "FROM requirement_verdicts v JOIN match_results m ON m.id = v.match_result_id "
        "JOIN job_requirements r ON r.id = v.requirement_id JOIN jobs j ON j.id = m.job_id "
        "JOIN documents d ON d.candidate_id = m.candidate_id WHERE m.run_id = %s AND d.source_ref = ANY(%s)",
        (run_id, cv_ids)).fetchall()
    return [V(*r) for r in rows]


def undo_listed(v: V) -> V:
    return replace(v, verdict="met") if v.rationale.startswith(LISTED) else v


def undo_equivalence(v: V) -> V:
    return replace(v, verdict="unknown") if v.rationale.startswith(EQUIVALENT) else v


def rank(verdicts: list[V], weights: dict[str, float], key: str = "score") -> dict[str, list[str]]:
    by_pair: dict[tuple[str, str], list[V]] = defaultdict(list)
    for v in verdicts:
        by_pair[(v.job, v.cv)].append(v)
    rows: dict[str, list[tuple[tuple[Any, ...], str]]] = defaultdict(list)
    for (job, cv), vs in by_pair.items():
        s, upper = match.score([(v.kind, v.verdict) for v in vs], weights)
        core = all(v.verdict == "met" for v in vs if v.kind == "required" and v.pos in CORE[job])
        sort_key = {"score": (s, upper), "upper": (upper, s), "core": (core, s, upper)}[key]
        rows[job].append((sort_key, cv))
    return {job: [cv for k, cv in sorted(r, key=lambda x: (tuple(-float(y) for y in x[0]), x[1]))]
            for job, r in rows.items()}


def inversions(order: list[str], labels: dict[tuple[str, str], int], job: str) -> Counter[str]:
    """For each CV, the pairs it is part of where a lower label ranks above a higher one."""
    out: Counter[str] = Counter()
    for i, a in enumerate(order):
        for b in order[i + 1:]:
            if labels[(a, job)] < labels[(b, job)]:
                out[a] += 1
                out[b] += 1
    return out


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser(description="Offline ablations over a stored match run.")
    p.add_argument("--run-id", type=int, required=True)
    p.add_argument("--split", choices=("dev", "test"), default="dev")
    p.add_argument("--final", action="store_true", help="required for the test split")
    args = p.parse_args(argv)
    if args.split == "test" and not args.final:
        log.error("the test split is scored once, at the end; pass --final if this is that run")
        return 2

    labels, cv_ids, stuffers = evaluate.load_labels(), evaluate.load_split(args.split), evaluate.load_stuffers()
    weights = match.load_config()["weights"]
    with db.connect() as conn:
        verdicts = load_verdicts(conn, args.run_id, cv_ids)
    if not verdicts:
        log.error("run %d has no verdicts for the %s split", args.run_id, args.split)
        return 1

    variants: dict[str, Callable[[], dict[str, list[str]]]] = {
        "full": lambda: rank(verdicts, weights),
        "no_listed_only": lambda: rank([undo_listed(v) for v in verdicts], weights),
        "no_equivalence": lambda: rank([undo_equivalence(v) for v in verdicts], weights),
        "equal_weights": lambda: rank(verdicts, {"required": 1.0, "preferred": 1.0}),
        "by_upper": lambda: rank(verdicts, weights, "upper"),
        "core_gate": lambda: rank(verdicts, weights, "core"),
    }
    cols = ("ndcg@5", "ndcg@10", "ndcg_in_domain@10", "stuffers@5")
    results: dict[str, Any] = {}
    log.info("%-16s %s", "variant", " ".join(f"{c:>18}" for c in cols))
    for name, fn in variants.items():
        order = fn()
        r = evaluate.score_rankings(order, labels, stuffers)
        results[name] = {"mean": r["mean"], "per_job": r["per_job"], "rankings": order}
        log.info("%-16s %s", name, " ".join(f"{r['mean'][c]:>18.3f}" for c in cols))
    changed = {"listed_only": sum(v.rationale.startswith(LISTED) for v in verdicts),
               "equivalence": sum(v.rationale.startswith(EQUIVALENT) for v in verdicts)}
    log.info("verdicts changed by each rule: %s", changed)

    # Error analysis by hard case.
    with evaluate.ASSIGNMENT.open() as f:
        hard = {r["cv_id"]: r["hard_case"] for r in csv.DictReader(f)}
    truth = {cv: verdict_eval.label_verdicts(cv) for cv in {v.cv for v in verdicts}}
    agree: dict[str, list[bool]] = defaultdict(list)
    for v in verdicts:
        agree[hard[v.cv]].append(truth[v.cv].get((v.job, v.kind, v.pos), "unknown") == v.verdict)
    inv: Counter[str] = Counter()
    for job, order in results["full"]["rankings"].items():
        inv.update(inversions(order, labels, job))
    by_case = {}
    for case in sorted(agree):
        cvs = sorted(cv for cv in truth if hard[cv] == case)
        by_case[case] = {"cvs": len(cvs), "verdict_agreement": round(sum(agree[case]) / len(agree[case]), 3),
                         "inversions": sum(inv[cv] for cv in cvs)}
    log.info("%-18s %5s %18s %11s", "hard_case", "cvs", "verdict_agreement", "inversions")
    for case, row in by_case.items():
        log.info("%-18s %5d %18.3f %11d", case, row["cvs"], row["verdict_agreement"], row["inversions"])
    log.info("CVs in ranking inversions: %s", dict(inv.most_common(6)))

    out = {"run_id": args.run_id, "split": args.split, "weights": weights, "core": {j: sorted(c) for j, c in CORE.items()},
           "variants": results, "rule_changes": changed, "by_hard_case": by_case,
           "inversions_by_cv": dict(inv.most_common())}
    evaluate.RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = evaluate.RESULTS / f"{stamp}_ablation_run{args.run_id}_{args.split}.json"
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    log.info("saved %s", path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
