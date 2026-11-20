"""Select the CVs the second reviewer labels (Phase 3, brief Q2/Q11).

Picks 10 CVs (30 pairs): one strong, one good and one weak CV per job, plus one CV relevant to no
job. Within each bucket, hard cases are preferred, since they are where reviewers are most likely
to disagree. Selection is seeded and reproducible.

The output holds CV ids only, sorted, so it reveals nothing about levels:
    eval/labels/queues/queue_reviewer2.csv

Usage:
    uv run datagen/make_review_queue.py
"""

from __future__ import annotations

import csv
import logging
import random
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSIGNMENT = ROOT / "eval" / "gold" / "assignment.csv"
OUT = ROOT / "eval" / "labels" / "queues" / "queue_reviewer2.csv"
SEED = 20261121

log = logging.getLogger("make_review_queue")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    rng = random.Random(SEED)
    with ASSIGNMENT.open() as f:
        rows = list(csv.DictReader(f))

    buckets = [(job, level) for job in ("J1", "J2", "J3") for level in ("strong", "good", "weak")]
    buckets.append(("-", "none"))
    picked: list[dict[str, str]] = []
    for job, level in buckets:
        pool = [r for r in rows if r["target_job"] == job and r["level"] == level]
        genders = Counter(r["gender"] for r in picked)
        # Hard cases first; then the gender picked less so far; then random.
        pool.sort(key=lambda r: (r["hard_case"] == "none", genders[r["gender"]], rng.random()))
        picked.append(pool[0])

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cv_id"])
        w.writerows([r["cv_id"]] for r in sorted(picked, key=lambda r: r["cv_id"]))

    log.info("wrote %d CVs (%d pairs) to %s", len(picked), 3 * len(picked), OUT.relative_to(ROOT))
    log.info("hard cases: %s", dict(Counter(r["hard_case"] for r in picked)))
    log.info("split: %s | gender: %s", dict(Counter(r["split"] for r in picked)),
             dict(Counter(r["gender"] for r in picked)))


if __name__ == "__main__":
    main()
