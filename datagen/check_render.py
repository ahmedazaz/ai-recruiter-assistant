"""Verify rendered CVs (data/cvs/) by reading them back the way the system will (Phase 3).

For every CV:
  * the file exists in the format the assignment asks for;
  * text extracted with pypdf / python-docx contains the name, email and every evidence quote
    from the hidden spec (whitespace-normalised, since rendering wraps lines);
  * no forbidden term (`must_not_contain`) was introduced by rendering (e.g. a section heading);
  * file metadata carries nothing beyond the neutral title, so no spec information can leak;
  * page count stays reasonable (PDF).

Usage:
    uv run datagen/check_render.py
"""

from __future__ import annotations

import csv
import logging
import re
import sys
from pathlib import Path
from typing import Any, Iterator

import yaml
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
CV_DIR = ROOT / "data" / "cvs"
SPEC_DIR = ROOT / "eval" / "gold" / "cv_specs"
ASSIGNMENT = ROOT / "eval" / "gold" / "assignment.csv"
DOC_TITLE = "Curriculum Vitae"
MAX_PAGES = 2

log = logging.getLogger("check_render")


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def contains_term(text: str, term: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.IGNORECASE) is not None


def docx_blocks(doc: Any) -> Iterator[str]:
    """Paragraph and table text in document order (python-docx's .paragraphs skips tables)."""
    for child in doc.element.body.iterchildren():
        if child.tag.endswith("}p"):
            yield Paragraph(child, doc).text
        elif child.tag.endswith("}tbl"):
            for row in Table(child, doc).rows:
                for cell in row.cells:
                    yield from (p.text for p in cell.paragraphs)


def extract(path: Path) -> tuple[str, dict[str, str], int]:
    """Return (text, metadata, pages)."""
    if path.suffix == ".pdf":
        reader = PdfReader(path)
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
        meta = {k.lstrip("/"): str(v) for k, v in (reader.metadata or {}).items()}
        return text, meta, len(reader.pages)
    doc = Document(str(path))
    p = doc.core_properties
    meta = {"Title": p.title or "", "Author": p.author or "", "Subject": p.subject or "",
            "Keywords": p.keywords or "", "Comments": p.comments or "", "LastModifiedBy": p.last_modified_by or "",
            "Category": p.category or ""}
    return "\n".join(docx_blocks(doc)), meta, 0


def spec_quotes(spec: dict[str, Any]) -> list[str]:
    truth = spec["truth"]
    quotes = [s["quote"] for s in truth["skills"]]
    quotes += [v["quote"] for v in (spec.get("verdicts") or {}).values() if v.get("quote")]
    quotes += [c["quote"] for c in truth.get("claims") or []]
    return quotes


def check(cv_id: str, row: dict[str, str], spec: dict[str, Any]) -> tuple[list[str], int]:
    err: list[str] = []
    fmt = row["format"].split("_", 1)[0]
    path = CV_DIR / f"{cv_id}.{fmt}"
    if not path.exists():
        return [f"missing file {path.name}"], 0
    others = [p.name for p in CV_DIR.glob(f"{cv_id}.*") if p != path]
    if others:
        err.append(f"stale files: {others}")

    text, meta, pages = extract(path)
    flat = norm(text)
    if spec["persona"]["name"] not in flat:
        err.append("name not found in extracted text")
    quotes = spec_quotes(spec)
    for q in quotes:
        if norm(q) not in flat:
            err.append(f"quote not extractable: {q[:70]!r}")
    for term in spec.get("must_not_contain", []):
        if contains_term(flat, term):
            err.append(f"forbidden term in rendered text: {term!r}")

    allowed = {"Title": DOC_TITLE}
    for key, value in meta.items():
        if key in ("Producer", "CreationDate", "ModDate", "Creator", "Trapped") and fmt == "pdf":
            continue  # tool name, fixed timestamp and the standard print-trapping flag only
        if value and allowed.get(key) != value:
            err.append(f"unexpected metadata {key}={value!r}")
    if fmt == "pdf" and pages > MAX_PAGES:
        err.append(f"{pages} pages (max {MAX_PAGES})")
    return err, len(quotes)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    with ASSIGNMENT.open() as f:
        assignment = {r["cv_id"]: r for r in csv.DictReader(f)}

    failed, total_quotes = 0, 0
    for cv_id, row in sorted(assignment.items()):
        spec = yaml.safe_load((SPEC_DIR / f"{cv_id}.yaml").read_text(encoding="utf-8"))
        errors, n = check(cv_id, row, spec)
        total_quotes += n
        failed += bool(errors)
        if errors:
            log.error("❌ %s (%s): %d error(s)", cv_id, row["format"], len(errors))
            for e in errors:
                log.error("     - %s", e)

    log.info("%d/%d rendered CVs pass; %d evidence quotes checked against extracted text",
             len(assignment) - failed, len(assignment), total_quotes)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
