"""Chunking (pure code) and hybrid retrieval with fake embeddings on the real database."""

from __future__ import annotations

import psycopg

from recruiter import chunks, retrieve

CV = """[NAME]
Data Analyst
Contact
[EMAIL]
[PHONE]
Summary
Analyst who explains findings to managers.
Experience
Data Analyst — Acme Health
• Wrote SQL with window functions
  in Postgres for weekly reports.
• Built Tableau dashboards.
Skills
Python, Excel
"""


def test_chunks_follow_sections_and_keep_exact_spans() -> None:
    cs = chunks.chunk_text(CV, max_chars=60)
    assert [c.section for c in cs] == ["header", "summary", "experience", "experience", "experience", "skills"]
    assert all(CV[c.char_start:c.char_end] == c.text for c in cs)
    assert "[EMAIL]" not in " ".join(c.text for c in cs), "contact section is skipped"
    assert "window functions\n  in Postgres" in cs[3].text, "a wrapped bullet is never split"
    assert cs[5].embedding_input() == "skills: Python, Excel"
    assert len(chunks.chunk_text(CV)) == 4, "at the default size the experience entry is one chunk"


def test_chunks_report_their_page() -> None:
    text = "Summary\nFirst page text.\nExperience\nSecond page text."
    cs = chunks.chunk_text(text, page_offsets=[0, text.index("Experience")])
    assert [c.page for c in cs] == [1, 2]


def fake_embed(texts: list[str], model: str | None = None) -> list[list[float]]:
    """Axis 0 for text about dashboards, axis 1 otherwise."""
    return [[1.0, 0.0] + [0.0] * 1022 if "dashboard" in t.lower() else [0.0, 1.0] + [0.0] * 1022 for t in texts]


def test_hybrid_fuses_dense_and_sparse(migrated: psycopg.Connection) -> None:
    doc = _document(migrated)
    assert chunks.index_document(migrated, doc, CV, [0], "fake", embed=fake_embed, max_chars=60) == 6
    dashboards = "[" + ",".join(["1"] + ["0"] * 1023) + "]"

    dense = retrieve.retrieve(migrated, doc, "Reporting tools", [], dashboards, k=1, mode="dense")
    assert "Tableau" in dense[0].text and dense[0].sparse_rank is None

    sparse = retrieve.retrieve(migrated, doc, "SQL and Postgres", ["SQL"], dashboards, k=4, mode="sparse")
    assert "window functions" in sparse[0].text and len(sparse) == 1, "only chunks with a matching word"

    hybrid = retrieve.retrieve(migrated, doc, "SQL dashboards", [], dashboards, k=6)
    assert {h.chunk_id for h in hybrid[:2]} == {dense[0].chunk_id, sparse[0].chunk_id}
    assert hybrid[0].score > hybrid[-1].score


def _document(conn: psycopg.Connection) -> int:
    return conn.execute("INSERT INTO documents (sha256, filename, mime_type, storage_path, source, status, redacted_text) "
                        "VALUES (repeat('a', 64), 'x.pdf', 'application/pdf', 'x', 'manual', 'extracted', %s) "
                        "RETURNING id", (CV,)).fetchone()[0]
