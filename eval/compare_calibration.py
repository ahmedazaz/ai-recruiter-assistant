"""Compare practice labels between reviewers and the calibration key (Phase 3).

Run after both reviewers finished `label_tool.py --practice`. Prints every practice pair with each
reviewer's label and the reference label, and marks the pairs worth discussing.

Usage:
    uv run eval/compare_calibration.py primary reviewer2
"""

from __future__ import annotations

import csv
import logging
import sys
from pathlib import Path

CAL_DIR = Path(__file__).resolve().parent / "labels" / "calibration"
log = logging.getLogger("compare_calibration")


def read(path: Path) -> dict[tuple[str, str], dict[str, str]]:
    if not path.exists():
        return {}
    with path.open() as f:
        return {(r["cv_id"], r["job_id"]): r for r in csv.DictReader(f)}


def main(reviewers: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if not reviewers:
        log.error("usage: compare_calibration.py <reviewer> [<reviewer> ...]")
        return 2
    key = read(CAL_DIR / "key.csv")
    labels = {r: read(CAL_DIR / f"labels_{r}.csv") for r in reviewers}
    for r, rows in labels.items():
        if len(rows) < len(key):
            log.warning("⚠️  %s has labelled %d of %d practice pairs", r, len(rows), len(key))

    header = f"{'pair':<10}" + "".join(f"{r:>12}" for r in reviewers) + f"{'key':>6}   discuss?"
    log.info(header)
    log.info("-" * len(header))
    discuss = 0
    for pair in sorted(key):
        given = [labels[r].get(pair, {}).get("label", "–") for r in reviewers]
        ref = key[pair]["label"]
        reasons = []
        if len({g for g in given if g != "–"}) > 1:
            reasons.append("reviewers differ")
        if any(g not in ("–", ref) for g in given):
            reasons.append("differs from key")
        if any(labels[r].get(pair, {}).get("unsure") == "true" for r in reviewers):
            reasons.append("unsure")
        discuss += bool(reasons)
        log.info(f"{pair[0]}×{pair[1]:<5}" + "".join(f"{g:>12}" for g in given) + f"{ref:>6}   {', '.join(reasons)}")
    log.info("\n%d of %d pairs to discuss. Reasons are in KEY.md.", discuss, len(key))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
