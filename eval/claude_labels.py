"""Build Claude's labels from per-requirement verdict files, verifying every quote.

Claude labels each (CV, job) pair the way a human reviewer does in label_tool.py: one verdict per
requirement, then the rubric decides the label. Here the verdicts live in one YAML file per CV
(eval/labels/claude/Cxxx.yaml), and this script:

  * checks every required item has a verdict (met / not_met / unknown);
  * checks every `met` item quotes the CV, and that each quote is really in the CV text
    (extracted from the PDF/DOCX the same way the system will read it, whitespace-normalised);
  * computes the allowed label range with label_tool.suggest_label (RUBRIC.md §1);
  * accepts a label outside that range only with a note, like the labelling tool;
  * writes eval/labels/labels_claude.csv in the same format as the human label files.

Verdict file format:

    cv_id: C001
    J1:
      required:
        R1: {verdict: met, quote: "Nov 2021 – Present", note: "4.0 years by the dates"}
        R2: {verdict: unknown}
        ...
      preferred:            # only items that are met
        P2: {verdict: met, quote: "pgvector"}
      label: 1              # needed when the rubric allows 0 or 1, or to override (with note)
      note: "..."
      unsure: false

Usage:
    uv run eval/claude_labels.py            # validate all verdict files and write the CSV
    uv run eval/claude_labels.py C001 C002  # validate only these (CSV is not written)

No CV text is logged: errors name the CV, job and item only.
"""

from __future__ import annotations

import csv
import datetime as dt
import logging
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "eval"))
sys.path.insert(0, str(ROOT / "datagen"))
import label_tool  # noqa: E402
from check_render import extract, norm  # noqa: E402

VERDICT_DIR = ROOT / "eval" / "labels" / "claude"
OUT = ROOT / "eval" / "labels" / "labels_claude.csv"
REVIEWER = "claude"
VERDICTS = {"met", "not_met", "unknown"}

log = logging.getLogger("claude_labels")


class VerdictError(ValueError):
    """A verdict file breaks a rule; the message names the CV, job and item, never CV text."""


def quotes_of(item: dict[str, Any]) -> list[str]:
    q = item.get("quote")
    if q is None:
        return []
    return [q] if isinstance(q, str) else list(q)


def check_item(where: str, item: Any, cv_text: str) -> bool:
    """Validate one verdict and return True if it is `met`."""
    if not isinstance(item, dict) or item.get("verdict") not in VERDICTS:
        raise VerdictError(f"{where}: verdict must be one of {sorted(VERDICTS)}")
    quotes = quotes_of(item)
    if item["verdict"] == "met":
        if not quotes:
            raise VerdictError(f"{where}: a met item needs a quote")
        for i, q in enumerate(quotes):
            if not isinstance(q, str) or not norm(q) or norm(q) not in cv_text:
                raise VerdictError(f"{where}: quote #{i + 1} is not in the CV text")
    return item["verdict"] == "met"


def label_pair(cv_id: str, job_id: str, pair: Any, cv_text: str) -> dict[str, str]:
    """Validate one (CV, job) block and return its CSV row."""
    where = f"{cv_id}×{job_id}"
    if not isinstance(pair, dict):
        raise VerdictError(f"{where}: missing")
    checklist = label_tool.job_checklist(job_id)
    n_req, n_pref = len(checklist["required"]), len(checklist["preferred"])

    req = pair.get("required") or {}
    expected = {f"R{i + 1}" for i in range(n_req)}
    if set(req) != expected:
        raise VerdictError(f"{where}: required items must be exactly R1-R{n_req}")
    req_met = [check_item(f"{where} R{i + 1}", req[f"R{i + 1}"], cv_text) for i in range(n_req)]

    pref = pair.get("preferred") or {}
    unknown_pref = set(pref) - {f"P{i + 1}" for i in range(n_pref)}
    if unknown_pref:
        raise VerdictError(f"{where}: unknown preferred items {sorted(unknown_pref)}")
    pref_met = [f"P{i + 1}" in pref and check_item(f"{where} P{i + 1}", pref[f"P{i + 1}"], cv_text)
                for i in range(n_pref)]

    lo, hi = label_tool.suggest_label(job_id, req_met, pref_met)
    note = str(pair.get("note") or "").replace("\n", " ").strip()
    label = pair.get("label", lo if lo == hi else None)
    if not (isinstance(label, int) and not isinstance(label, bool) and 0 <= label <= 3):
        raise VerdictError(f"{where}: rubric allows {lo}-{hi}; give a label")
    if not lo <= label <= hi and not note:
        raise VerdictError(f"{where}: label {label} is outside the rubric ({lo}-{hi}) and needs a note")

    checks = "R=" + "".join("1" if m else "0" for m in req_met) + ";P=" + "".join("1" if m else "0" for m in pref_met)
    return {"cv_id": cv_id, "job_id": job_id, "label": str(label),
            "unsure": str(bool(pair.get("unsure", False))).lower(), "note": note[: label_tool.MAX_NOTE],
            "reviewer": REVIEWER, "labelled_at": "", "seconds": "0", "checks": checks}


def label_cv(cv_id: str, manifest: dict[str, dict[str, str]], verdict_dir: Path) -> list[dict[str, str]]:
    path = verdict_dir / f"{cv_id}.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("cv_id") != cv_id:
        raise VerdictError(f"{cv_id}: file must start with cv_id: {cv_id}")
    cv_text = norm(extract(label_tool.DATA / manifest[cv_id]["file"])[0])
    return [label_pair(cv_id, job_id, data.get(job_id), cv_text) for job_id in label_tool.JOB_IDS]


def main(argv: list[str], verdict_dir: Path = VERDICT_DIR, out: Path = OUT) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    manifest = label_tool.load_manifest()
    wanted = argv or sorted(manifest)
    unknown = [c for c in wanted if c not in manifest]
    if unknown:
        log.error("unknown CV ids: %s", unknown)
        return 2

    rows: list[dict[str, str]] = []
    errors = missing = 0
    for cv_id in wanted:
        if not (verdict_dir / f"{cv_id}.yaml").exists():
            missing += 1
            continue
        try:
            rows += label_cv(cv_id, manifest, verdict_dir)
        except (VerdictError, yaml.YAMLError) as e:
            log.error("❌ %s", e)
            errors += 1

    log.info("%d CVs valid, %d with errors, %d without a verdict file", len(rows) // 3, errors, missing)
    if errors:
        return 1
    if argv:  # partial check: do not write an incomplete labels file
        return 0
    stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=label_tool.FIELDS)
        w.writeheader()
        w.writerows({**r, "labelled_at": stamp} for r in rows)
    log.info("wrote %d labels to %s", len(rows), out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
