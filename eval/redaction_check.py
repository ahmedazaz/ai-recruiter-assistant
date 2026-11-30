"""Measure redaction on the 50 benchmark CVs (Phase 5).

Ground truth comes from the CV sources (datagen/cv_src/Cxxx.yaml), not from the redactor's own
patterns: name, email, phone, links, location and personal details as written into each CV.

For every CV:
  * leak: any of those values still present in the redacted text (case-insensitive). A
    nationality adjective is allowed only as a language with a level, e.g. "German (fluent)",
    because languages are kept as skills; any remaining "(native)" marker counts as a leak;
  * broken evidence: any evidence quote from the hidden spec no longer present.

Prints counts and the CV id + field kind of each problem, never the values themselves.

Usage:
    uv run eval/redaction_check.py
"""

from __future__ import annotations

import logging
import re
import sys
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "datagen"))
from check_render import spec_quotes  # noqa: E402
from recruiter.extract import extract  # noqa: E402
from recruiter.redact import redact  # noqa: E402

SRC_DIR = ROOT / "datagen" / "cv_src"
SPEC_DIR = ROOT / "eval" / "gold" / "cv_specs"
CV_DIR = ROOT / "data" / "cvs"

log = logging.getLogger("redaction_check")


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def sensitive(cv: dict) -> list[tuple[str, str]]:
    c = cv["contact"]
    items = [("name", cv["name"]), ("email", c["email"]), ("phone", c["phone"]), ("location", c["location"])]
    items += [("name_part", p) for p in cv["name"].split() if len(p) >= 3]
    items += [("location_city", c["location"].split(",")[0].strip())]
    items += [("link", link) for link in c.get("links") or []]
    items += [(k, str(v)) for k, v in (cv.get("personal_details") or {}).items()]
    return items


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    leaks: Counter[str] = Counter()
    broken = checked_quotes = 0
    removed: Counter[str] = Counter()
    problems = []
    files = sorted(p for p in CV_DIR.iterdir() if p.suffix in (".pdf", ".docx"))
    for path in files:
        cv_id = path.stem
        cv = yaml.safe_load((SRC_DIR / f"{cv_id}.yaml").read_text(encoding="utf-8"))
        spec = yaml.safe_load((SPEC_DIR / f"{cv_id}.yaml").read_text(encoding="utf-8"))
        result = redact(extract(path.read_bytes()).pages)
        removed += result.counts
        text = norm(result.text)
        low = text.lower()

        if re.search(r"\(native", low):
            leaks["native_marker"] += 1
            problems.append(f"{cv_id}: leak of native_marker")
        for kind, value in sensitive(cv):
            language = r"(?! \()" if kind == "nationality" else ""
            if re.search(rf"(?<!\w){re.escape(norm(value).lower())}(?!\w){language}", low):
                leaks[kind] += 1
                problems.append(f"{cv_id}: leak of {kind}")
        for i, quote in enumerate(spec_quotes(spec)):
            checked_quotes += 1
            if norm(quote) not in text:
                broken += 1
                problems.append(f"{cv_id}: evidence quote #{i + 1} broken")

    for p in problems:
        log.info("  %s", p)
    log.info("CVs: %d | leaks: %d %s | evidence quotes broken: %d / %d",
             len(files), sum(leaks.values()), dict(leaks), broken, checked_quotes)
    log.info("removed: %s", dict(removed))
    return 1 if leaks or broken else 0


if __name__ == "__main__":
    sys.exit(main())
