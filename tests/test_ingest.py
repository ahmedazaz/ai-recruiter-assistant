"""Tests for the ingestion pipeline, against the real database (throwaway schema, see conftest.py)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import psycopg
import pytest

from recruiter import ingest as ing
from recruiter.extract import ExtractionError

CV = Path(__file__).resolve().parents[1] / "data" / "cvs" / "C002.pdf"
NAME = "Elena Petrova"  # the name on C002 (synthetic)


def doc_row(conn: psycopg.Connection, doc_id: int) -> dict:
    cur = conn.execute("SELECT * FROM documents WHERE id = %s", (doc_id,))
    cols = [c.name for c in cur.description]
    return dict(zip(cols, cur.fetchone()))


def test_ingest_stores_redacted_text_and_links_a_candidate(migrated: psycopg.Connection, tmp_path: Path) -> None:
    data = CV.read_bytes()
    r = ing.ingest(migrated, data, "Elena_Petrova_CV.pdf", "benchmark", "C002", root=tmp_path)
    assert r.status == "extracted" and not r.duplicate and r.error is None

    row = doc_row(migrated, r.document_id)
    assert row["candidate_id"] is not None and row["mime_type"] == "application/pdf"
    assert "[NAME]" in row["redacted_text"] and NAME not in row["redacted_text"]
    assert "@example.com" not in row["redacted_text"]
    assert row["page_offsets"][0] == 0 and len(row["page_offsets"]) >= 1

    sha = hashlib.sha256(data).hexdigest()
    stored = Path(row["storage_path"])
    assert stored == tmp_path / sha[:2] / f"{sha}.pdf", "stored by hash, never by the candidate's name"
    assert stored.read_bytes() == data


def test_same_file_twice_is_a_duplicate(migrated: psycopg.Connection, tmp_path: Path) -> None:
    data = CV.read_bytes()
    first = ing.ingest(migrated, data, "a.pdf", "manual", root=tmp_path)
    second = ing.ingest(migrated, data, "renamed.pdf", "manual", root=tmp_path)
    assert second.duplicate and second.document_id == first.document_id
    assert migrated.execute("SELECT count(*) FROM documents").fetchone() == (1,)
    assert migrated.execute("SELECT count(*) FROM candidates").fetchone() == (1,)


def test_bad_file_is_recorded_as_failed(migrated: psycopg.Connection, tmp_path: Path) -> None:
    r = ing.ingest(migrated, b"not a cv at all", "x.txt", "manual", root=tmp_path)
    assert r.status == "failed" and "unsupported file type" in (r.error or "")
    row = doc_row(migrated, r.document_id)
    assert row["candidate_id"] is None and row["redacted_text"] is None
    assert row["mime_type"] == "application/octet-stream"


def test_failed_document_is_retried_and_updated(migrated: psycopg.Connection, tmp_path: Path,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    data = CV.read_bytes()
    real_extract = ing.extract

    def broken(_: bytes) -> None:
        raise ExtractionError("simulated failure")
    monkeypatch.setattr(ing, "extract", broken)
    first = ing.ingest(migrated, data, "a.pdf", "manual", root=tmp_path)
    assert first.status == "failed"

    monkeypatch.setattr(ing, "extract", real_extract)
    second = ing.ingest(migrated, data, "a.pdf", "manual", root=tmp_path)
    assert second.status == "extracted" and not second.duplicate and second.document_id == first.document_id
    row = doc_row(migrated, first.document_id)
    assert row["error"] is None and row["candidate_id"] is not None


def test_too_large_or_unknown_source_is_refused_before_storing(migrated: psycopg.Connection, tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ing, "MAX_BYTES", 10)
    with pytest.raises(ing.IngestRejected):
        ing.ingest(migrated, b"x" * 11, "big.pdf", "manual", root=tmp_path)
    with pytest.raises(ValueError, match="unknown source"):
        ing.ingest(migrated, b"x", "a.pdf", "dropbox", root=tmp_path)
    assert not any(tmp_path.iterdir())
    assert migrated.execute("SELECT count(*) FROM documents").fetchone() == (0,)
