"""Ingest CV files: dedup by content hash, store the original, extract, redact, record status.

    file → size check → sha256 (already ingested? return it) → copy to storage
         → extract text → redact → documents row (status extracted, or failed + reason)

A failed document can be re-ingested: the same file is processed again and its row updated.
Only the redacted text is stored in the database. Logs carry ids, hash prefixes and counts,
never CV text.

Usage:
    uv run src/recruiter/ingest.py data/cvs --source benchmark   # a folder or files
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path

if __package__ in (None, ""):  # run as a script: make `recruiter` importable
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psycopg

from recruiter import db
from recruiter.extract import DOCX, MAX_BYTES, PDF, ExtractionError, extract, sniff
from recruiter.redact import redact

SOURCES = ("gmail", "benchmark", "manual")
EXTENSIONS = {PDF: ".pdf", DOCX: ".docx"}

log = logging.getLogger("recruiter.ingest")


class IngestRejected(ValueError):
    """The file is refused before anything is stored (e.g. too large)."""


@dataclass(frozen=True)
class IngestResult:
    document_id: int
    status: str        # extracted | failed
    duplicate: bool    # True if this exact file was already ingested
    error: str | None = None


def storage_dir() -> Path:
    db.load_env_file()
    return Path(os.environ.get("STORAGE_DIR", db.ROOT / "storage")) / "cvs"


def _store(data: bytes, sha: str, mime: str | None, root: Path) -> Path:
    """Write the original file once, named by its hash (never by the candidate's name)."""
    path = root / sha[:2] / f"{sha}{EXTENSIONS.get(mime or '', '.bin')}"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
    return path


def _page_offsets(pages: list[str]) -> list[int]:
    offsets, pos = [], 0
    for page in pages:
        offsets.append(pos)
        pos += len(page) + 1  # pages are joined with "\n"
    return offsets


def ingest(conn: psycopg.Connection, data: bytes, filename: str, source: str,
           source_ref: str | None = None, root: Path | None = None) -> IngestResult:
    if source not in SOURCES:
        raise ValueError(f"unknown source {source!r}")
    if len(data) > MAX_BYTES:
        raise IngestRejected(f"file is larger than {MAX_BYTES // (1024 * 1024)} MB")
    sha = hashlib.sha256(data).hexdigest()

    row = conn.execute("SELECT id, status, error FROM documents WHERE sha256 = %s", (sha,)).fetchone()
    if row and row[1] != "failed":
        return IngestResult(row[0], row[1], duplicate=True, error=row[2])

    try:
        mime: str | None = sniff(data)
    except ExtractionError:
        mime = None
    path = _store(data, sha, mime, root or storage_dir())

    text = offsets = error = None
    counts = {}
    try:
        extracted = extract(data)
        redacted = redact(extracted.pages)
        text, offsets, counts = redacted.text, _page_offsets(redacted.pages), dict(redacted.counts)
        status = "extracted"
    except ExtractionError as e:
        status, error = "failed", str(e)

    fields = (source, source_ref, filename, mime or "application/octet-stream", str(path),
              status, error, text, offsets)
    with conn.transaction():
        if row:  # retry of a failed document
            doc_id = row[0]
            conn.execute(
                """UPDATE documents SET source = %s, source_ref = %s, filename = %s, mime_type = %s,
                          storage_path = %s, status = %s, error = %s, redacted_text = %s,
                          page_offsets = %s, updated_at = now()
                   WHERE id = %s""", (*fields, doc_id))
        else:
            inserted = conn.execute(
                """INSERT INTO documents (source, source_ref, filename, mime_type, storage_path, status,
                                          error, redacted_text, page_offsets, sha256)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (sha256) DO NOTHING RETURNING id""", (*fields, sha)).fetchone()
            if inserted is None:  # a concurrent ingest of the same file won the race
                doc_id, status, error = conn.execute(
                    "SELECT id, status, error FROM documents WHERE sha256 = %s", (sha,)).fetchone()
                return IngestResult(doc_id, status, duplicate=True, error=error)
            doc_id = inserted[0]
        if status == "extracted":
            cand = conn.execute("INSERT INTO candidates DEFAULT VALUES RETURNING id").fetchone()[0]
            conn.execute("UPDATE documents SET candidate_id = %s WHERE id = %s", (cand, doc_id))

    if counts.get("name_not_found"):
        log.warning("document %d: candidate name not found in the header; redaction may be incomplete", doc_id)
    log.info("document %d (%s…): %s %s", doc_id, sha[:12], status, error or counts)
    return IngestResult(doc_id, status, duplicate=False, error=error)


def _files(paths: list[Path]) -> list[Path]:
    out: list[Path] = []
    for p in paths:
        out += sorted(f for f in p.iterdir() if f.suffix.lower() in (".pdf", ".docx")) if p.is_dir() else [p]
    return out


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description="Ingest CV files (PDF/DOCX).")
    parser.add_argument("paths", nargs="+", type=Path, help="files or folders")
    parser.add_argument("--source", choices=SOURCES, default="manual")
    args = parser.parse_args(argv)

    totals = {"extracted": 0, "failed": 0, "duplicate": 0, "rejected": 0}
    try:
        with db.connect() as conn:
            for i, f in enumerate(_files(args.paths), 1):
                ref = f.stem if args.source == "benchmark" else None
                try:
                    r = ingest(conn, f.read_bytes(), f.name, args.source, ref)
                except IngestRejected as e:
                    log.error("rejected file %d (by position; the name can identify a candidate): %s", i, e)
                    totals["rejected"] += 1
                    continue
                totals["duplicate" if r.duplicate else r.status] += 1
    except (OSError, RuntimeError, psycopg.Error) as e:
        log.error("❌ %s", e)
        return 1
    log.info("done: %s", totals)
    return 1 if totals["failed"] or totals["rejected"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
