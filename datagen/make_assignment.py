"""Build the per-CV assignment for the synthetic benchmark (Phase 3).

Each of the 50 CVs gets a target job, an intended level, a hard-case type,
a file format/layout, a persona gender and a dev/test split. The output is
deterministic (fixed seed), so the plan can be regenerated and audited.

Output: eval/gold/assignment.csv. This is HIDDEN ground truth: the primary
reviewer must not open it before finishing the blind labelling.

Usage:
    uv run --python 3.12 datagen/make_assignment.py
"""

from __future__ import annotations

import csv
import logging
import random
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

SEED = 20261120
ROOT = Path(__file__).resolve().parents[1]
OUT_PATH = ROOT / "eval" / "gold" / "assignment.csv"

log = logging.getLogger("make_assignment")

# (hard_case, target_job, level, count). target_job "-" = relevant to no job.
BUCKETS: list[tuple[str, str, str, int]] = [
    # Ordinary candidates: the normal case for every job.
    ("none", "J1", "strong", 3), ("none", "J1", "good", 3), ("none", "J1", "weak", 3),
    ("none", "J2", "strong", 3), ("none", "J2", "good", 3), ("none", "J2", "weak", 3),
    ("none", "J3", "strong", 3), ("none", "J3", "good", 3), ("none", "J3", "weak", 2),
    # Same skill, different words: keyword matching should miss these.
    ("synonym", "J1", "strong", 1), ("synonym", "J1", "good", 1),
    ("synonym", "J2", "strong", 1), ("synonym", "J2", "good", 1),
    ("synonym", "J3", "good", 1),
    # Long skills list with no supporting evidence in experience/projects.
    ("keyword_stuffing", "J1", "weak", 2), ("keyword_stuffing", "J2", "weak", 1),
    ("keyword_stuffing", "J3", "weak", 1),
    # Skill implied by context but never named: tests the `unknown` verdict.
    ("missing_info", "J1", "good", 1), ("missing_info", "J2", "good", 1),
    ("missing_info", "J2", "strong", 1), ("missing_info", "J3", "good", 1),
    # Claimed years contradict the dates; level reflects the TRUE experience.
    ("contradiction", "J1", "good", 1), ("contradiction", "J2", "good", 1),
    ("contradiction", "J3", "weak", 1),
    # Non-traditional paths: junior with strong projects, academic, bootcamp, career change.
    ("non_traditional", "J1", "good", 1), ("non_traditional", "J1", "strong", 1),
    ("non_traditional", "J2", "good", 1), ("non_traditional", "J3", "good", 1),
    # Not relevant to any job; one uses Python incidentally (hard negative).
    ("irrelevant", "-", "none", 3), ("irrelevant_python", "-", "none", 1),
]

FORMATS: dict[str, int] = {
    "pdf_single_column": 15,
    "pdf_two_column": 12,
    "pdf_table": 8,
    "docx_single_column": 10,
    "docx_table": 5,
}

# Dev CVs per hard-case group (total 20); the rest are test (30).
DEV_COUNTS: dict[str, int] = {
    "none": 10, "synonym": 2, "keyword_stuffing": 2, "missing_info": 2,
    "contradiction": 1, "non_traditional": 1, "irrelevant": 2,
}


@dataclass
class Assignment:
    cv_id: str
    split: str
    target_job: str
    level: str
    hard_case: str
    format: str
    gender: str


def group_of(hard_case: str) -> str:
    """Split/gender balancing groups: the Python hard negative counts as irrelevant."""
    return "irrelevant" if hard_case.startswith("irrelevant") else hard_case


def build(rng: random.Random) -> list[Assignment]:
    rows: list[dict[str, str]] = [
        {"hard_case": hc, "target_job": job, "level": lvl}
        for hc, job, lvl, n in BUCKETS
        for _ in range(n)
    ]
    formats = [f for f, n in FORMATS.items() for _ in range(n)]
    if len(rows) != len(formats):
        raise ValueError(f"{len(rows)} CVs but {len(formats)} formats")
    if sum(DEV_COUNTS.values()) != 20:
        raise ValueError("dev split must contain exactly 20 CVs")

    # Shuffle so that CV IDs do not reveal the category.
    rng.shuffle(rows)
    rng.shuffle(formats)

    groups: dict[str, list[int]] = {}
    for i, r in enumerate(rows):
        groups.setdefault(group_of(r["hard_case"]), []).append(i)

    split = ["test"] * len(rows)
    for g, idx in groups.items():
        for i in rng.sample(idx, DEV_COUNTS[g]):
            split[i] = "dev"

    # Alternate gender over ALL CVs ordered by (split, level, job), so each
    # split, each level and each job within it stays balanced. Balancing inside
    # each hard-case group instead lets small imbalances add up across levels.
    gender = [""] * len(rows)
    ordered = sorted(range(len(rows)),
                     key=lambda i: (split[i], rows[i]["level"], rows[i]["target_job"], rng.random()))
    for k, i in enumerate(ordered):
        gender[i] = "FM"[k % 2]

    return [
        Assignment(f"C{n + 1:03d}", split[n], r["target_job"], r["level"],
                   r["hard_case"], formats[n], gender[n])
        for n, r in enumerate(rows)
    ]


def summarise(items: list[Assignment]) -> None:
    def table(title: str, key) -> None:  # noqa: ANN001
        c = Counter(key(a) for a in items)
        log.info("%s: %s", title, dict(sorted(c.items())))

    table("total", lambda a: "all")
    table("split", lambda a: a.split)
    table("hard_case x split", lambda a: (a.hard_case, a.split))
    table("job x level", lambda a: (a.target_job, a.level))
    table("format x split", lambda a: (a.format.split("_")[0], a.split))
    table("gender x level", lambda a: (a.level, a.gender))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    items = build(random.Random(SEED))
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUT_PATH.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(asdict(items[0])))
        w.writeheader()
        w.writerows(asdict(a) for a in items)
    log.info("wrote %d rows to %s", len(items), OUT_PATH.relative_to(ROOT))
    summarise(items)


if __name__ == "__main__":
    main()
