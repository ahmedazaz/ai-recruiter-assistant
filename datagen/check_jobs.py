"""Validate gold job requirements against the job-description text (Phase 3).

For every job, checks that:
  * the JSON has the expected structure (unique IDs, valid types and categories);
  * every `jd_quote` appears verbatim in the job description;
  * coverage is complete: each bullet under "## Requirements" maps to exactly one
    `required` item, each bullet under "## Nice to have" maps to exactly one
    `preferred` item, and the responsibilities match the "## Responsibilities" bullets.

Usage:
    uv run --no-project --python 3.12 datagen/check_jobs.py
Exits with status 1 if any check fails.
"""

from __future__ import annotations

import json
import logging
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
GOLD_DIR = ROOT / "eval" / "gold" / "job_requirements"

TYPES = {"required", "preferred"}
CATEGORIES = {"experience", "skill", "education", "soft_skill", "domain"}
SECTION_TYPE = {"Requirements": "required", "Nice to have": "preferred"}

log = logging.getLogger("check_jobs")


def section_bullets(md: str) -> dict[str, list[str]]:
    """Map each '## Heading' to the '- ' bullet lines beneath it."""
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in md.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            sections[current] = []
        elif current and line.startswith("- "):
            sections[current].append(line[2:].strip())
    return sections


def validate(job: dict[str, Any], jd_text: str) -> list[str]:
    """Return a list of error messages (empty if the job is valid)."""
    errors: list[str] = []
    jid = job.get("job_id", "?")
    reqs: list[dict[str, Any]] = job.get("requirements", [])

    ids = [r.get("id") for r in reqs]
    for dup, n in Counter(ids).items():
        if n > 1:
            errors.append(f"{jid}: duplicate id {dup}")

    for r in reqs:
        rid = r.get("id", "?")
        if not str(rid).startswith(f"{jid}-"):
            errors.append(f"{rid}: id must start with '{jid}-'")
        if r.get("type") not in TYPES:
            errors.append(f"{rid}: bad type {r.get('type')!r}")
        if r.get("category") not in CATEGORIES:
            errors.append(f"{rid}: bad category {r.get('category')!r}")
        if not r.get("text"):
            errors.append(f"{rid}: empty text")
        if r.get("jd_quote", "") not in jd_text or not r.get("jd_quote"):
            errors.append(f"{rid}: jd_quote not found verbatim in job description")
        if (r.get("category") == "experience") != ("min_years" in r):
            errors.append(f"{rid}: min_years must be set on experience items only")
        if r.get("category") != "experience" and not r.get("any_of"):
            errors.append(f"{rid}: non-experience item needs a non-empty any_of")

    bullets = section_bullets(jd_text)
    for section, rtype in SECTION_TYPE.items():
        expected = Counter(bullets.get(section, []))
        actual = Counter(r.get("jd_quote") for r in reqs if r.get("type") == rtype)
        for q in expected - actual:
            errors.append(f"{jid}: '{section}' bullet not covered as {rtype}: {q[:60]}...")
        for q in actual - expected:
            errors.append(f"{jid}: {rtype} item not a '{section}' bullet: {str(q)[:60]}...")

    if Counter(job.get("responsibilities", [])) != Counter(bullets.get("Responsibilities", [])):
        errors.append(f"{jid}: responsibilities do not match the '## Responsibilities' bullets")

    return errors


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    files = sorted(GOLD_DIR.glob("*.json"))
    if not files:
        log.error("no gold files in %s", GOLD_DIR)
        return 1

    all_errors: list[str] = []
    for path in files:
        job = json.loads(path.read_text())
        jd_text = (ROOT / job["source_file"]).read_text()
        errors = validate(job, jd_text)
        all_errors += errors
        types = Counter(r["type"] for r in job["requirements"])
        log.info("%s %s: %d required, %d preferred, %d responsibilities -> %s",
                 "✅" if not errors else "❌", job["job_id"], types["required"],
                 types["preferred"], len(job["responsibilities"]),
                 "ok" if not errors else f"{len(errors)} error(s)")

    for e in all_errors:
        log.error("   %s", e)
    return 1 if all_errors else 0


if __name__ == "__main__":
    sys.exit(main())
