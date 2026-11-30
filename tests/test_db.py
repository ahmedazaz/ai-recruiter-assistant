"""Tests for the schema and the migration runner, against the real recruiter Postgres.

Each test runs in its own throwaway schema (search_path = test_xxx, public), dropped afterwards,
so real data is never touched. Skipped when the database is not reachable.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import errors

from recruiter import db


@pytest.fixture(scope="module")
def conn() -> Iterator[psycopg.Connection]:
    try:
        c = db.connect()
    except (psycopg.OperationalError, RuntimeError) as e:
        pytest.skip(f"recruiter database not reachable ({type(e).__name__}); run `docker compose up -d`")
    with c:
        yield c


@pytest.fixture
def schema(conn: psycopg.Connection) -> Iterator[str]:
    name = f"test_{uuid.uuid4().hex[:12]}"
    conn.execute(f'CREATE SCHEMA "{name}"')
    conn.execute(f'SET search_path TO "{name}", public')
    try:
        yield name
    finally:
        conn.execute("SET search_path TO DEFAULT")
        conn.execute(f'DROP SCHEMA "{name}" CASCADE')


@pytest.fixture
def migrated(conn: psycopg.Connection, schema: str) -> psycopg.Connection:
    db.migrate(conn)
    return conn


def write(directory: Path, files: dict[str, str]) -> Path:
    directory.mkdir(exist_ok=True)
    for name, sql in files.items():
        (directory / name).write_text(sql, encoding="utf-8")
    return directory


# --- migration runner -------------------------------------------------------------------------

def test_real_migrations_apply_once(conn: psycopg.Connection, schema: str) -> None:
    assert db.migrate(conn) == ["0001_init.sql"]
    assert db.migrate(conn) == [], "a second run must do nothing"
    tables = {r[0] for r in conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = %s", (schema,))}
    assert {"documents", "candidates", "cv_chunks", "requirement_verdicts", "eval_runs",
            "schema_migrations"} <= tables


def test_edited_migration_is_detected(conn: psycopg.Connection, schema: str, tmp_path: Path) -> None:
    d = write(tmp_path / "m", {"0001_a.sql": "CREATE TABLE a (id int);"})
    assert db.migrate(conn, d) == ["0001_a.sql"]
    write(d, {"0001_a.sql": "CREATE TABLE a (id bigint);"})
    with pytest.raises(db.MigrationError, match="edited after it was applied"):
        db.migrate(conn, d)


def test_failed_migration_rolls_back_and_later_ones_wait(conn: psycopg.Connection, schema: str,
                                                         tmp_path: Path) -> None:
    d = write(tmp_path / "m", {"0001_a.sql": "CREATE TABLE a (id int);",
                               "0002_b.sql": "CREATE TABLE b (id int); SELECT no_such_function();",
                               "0003_c.sql": "CREATE TABLE c (id int);"})
    with pytest.raises(psycopg.Error):
        db.migrate(conn, d)
    assert set(db.applied(conn)) == {"0001"}
    tables = {r[0] for r in conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = %s", (schema,))}
    assert "b" not in tables and "c" not in tables


@pytest.mark.parametrize("files, message", [
    ({"1_a.sql": "SELECT 1;"}, "bad migration file name"),
    ({"0001_a.sql": "SELECT 1;", "0001_b.sql": "SELECT 1;"}, "share a version"),
])
def test_bad_migration_files_are_rejected(tmp_path: Path, files: dict[str, str], message: str) -> None:
    with pytest.raises(db.MigrationError, match=message):
        db.discover(write(tmp_path / "m", files))


def test_missing_settings_give_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db, "load_env_file", lambda: None)
    monkeypatch.delenv("RECRUITER_DB_NAME", raising=False)
    with pytest.raises(RuntimeError, match="RECRUITER_DB_NAME"):
        db.connect()


# --- schema rules -----------------------------------------------------------------------------

def add_document(conn: psycopg.Connection, sha: str = "a" * 64, candidate_id: int | None = None) -> int:
    return conn.execute(
        """INSERT INTO documents (candidate_id, sha256, source, source_ref, filename, mime_type,
                                  storage_path, status, redacted_text)
           VALUES (%s, %s, 'benchmark', 'C001', 'C001.pdf', 'application/pdf', 'data/cvs/C001.pdf',
                   'extracted', 'Built FastAPI services on Postgres.')
           RETURNING id""", (candidate_id, sha)).fetchone()[0]


def add_match(conn: psycopg.Connection) -> tuple[int, int]:
    """Create the rows a verdict hangs off; return (match_result_id, requirement_id)."""
    cand = conn.execute("INSERT INTO candidates DEFAULT VALUES RETURNING id").fetchone()[0]
    job = conn.execute("INSERT INTO jobs (external_ref, title, description) "
                       "VALUES ('J2', 'Backend', '...') RETURNING id").fetchone()[0]
    req = conn.execute("INSERT INTO job_requirements (job_id, ord, kind, text) "
                       "VALUES (%s, 0, 'required', 'FastAPI') RETURNING id", (job,)).fetchone()[0]
    run = conn.execute("INSERT INTO match_runs (config, config_version) "
                       "VALUES ('{}', 'v0') RETURNING id").fetchone()[0]
    res = conn.execute("INSERT INTO match_results (run_id, job_id, candidate_id, score, n_met, n_not_met, "
                       "n_unknown) VALUES (%s, %s, %s, 0.5, 1, 0, 0) RETURNING id",
                       (run, job, cand)).fetchone()[0]
    return res, req


def add_verdict(conn: psycopg.Connection, res: int, req: int, verdict: str, quote: str | None) -> None:
    conn.execute("INSERT INTO requirement_verdicts (match_result_id, requirement_id, verdict, quote) "
                 "VALUES (%s, %s, %s, %s)", (res, req, verdict, quote))


def test_duplicate_file_is_rejected(migrated: psycopg.Connection) -> None:
    add_document(migrated)
    with pytest.raises(errors.UniqueViolation), migrated.transaction():
        add_document(migrated)


def test_bad_document_rows_are_rejected(migrated: psycopg.Connection) -> None:
    with pytest.raises(errors.CheckViolation), migrated.transaction():
        add_document(migrated, sha="not-a-hash")
    with pytest.raises(errors.CheckViolation), migrated.transaction():
        migrated.execute("""INSERT INTO documents (sha256, source, filename, mime_type, storage_path, status)
                            VALUES (%s, 'gmail', 'x.pdf', 'application/pdf', 'x', 'failed')""", ("b" * 64,))


@pytest.mark.parametrize("verdict, quote, ok", [
    ("met", "Built FastAPI services", True),
    ("met", None, False),          # met must quote the CV
    ("met", "   ", False),
    ("unknown", None, True),       # unknown needs no evidence
    ("not_met", None, True),
    ("maybe", None, False),        # only three states
])
def test_verdict_rules(migrated: psycopg.Connection, verdict: str, quote: str | None, ok: bool) -> None:
    res, req = add_match(migrated)
    if ok:
        add_verdict(migrated, res, req, verdict, quote)
    else:
        with pytest.raises(errors.CheckViolation), migrated.transaction():
            add_verdict(migrated, res, req, verdict, quote)


def one_hot(i: int) -> str:
    v = ["0"] * 1024
    v[i] = "1"
    return "[" + ",".join(v) + "]"


def test_vector_and_full_text_search(migrated: psycopg.Connection) -> None:
    doc = add_document(migrated)
    texts = ["Built FastAPI services on Postgres.", "Led a team of five analysts.", "Trained PyTorch models."]
    for i, text in enumerate(texts):
        migrated.execute("""INSERT INTO cv_chunks (document_id, ord, char_start, char_end, text,
                                                   embedding, embedding_model)
                            VALUES (%s, %s, 0, %s, %s, %s::vector, 'test')""",
                         (doc, i, len(text), text, one_hot(i)))

    nearest = migrated.execute("SELECT ord FROM cv_chunks ORDER BY embedding <=> %s::vector LIMIT 1",
                               (one_hot(2),)).fetchone()[0]
    assert nearest == 2

    hits = migrated.execute("SELECT ord FROM cv_chunks WHERE tsv @@ plainto_tsquery('english', %s)",
                            ("analyst team",)).fetchall()
    assert hits == [(1,)], "stemming should match analysts -> analyst"


def test_deletes_cascade(migrated: psycopg.Connection) -> None:
    cand = migrated.execute("INSERT INTO candidates DEFAULT VALUES RETURNING id").fetchone()[0]
    doc = add_document(migrated, candidate_id=cand)
    migrated.execute("INSERT INTO cv_chunks (document_id, ord, char_start, char_end, text) "
                     "VALUES (%s, 0, 0, 5, 'hello')", (doc,))

    migrated.execute("DELETE FROM candidates WHERE id = %s", (cand,))
    assert migrated.execute("SELECT candidate_id FROM documents WHERE id = %s", (doc,)).fetchone() == (None,)

    migrated.execute("DELETE FROM documents WHERE id = %s", (doc,))
    assert migrated.execute("SELECT count(*) FROM cv_chunks").fetchone() == (0,)
