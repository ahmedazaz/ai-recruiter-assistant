"""Shared database fixtures.

Each test that uses `schema` or `migrated` runs in its own throwaway schema
(search_path = test_xxx, public), dropped afterwards, so real data is never touched.
They are skipped when the recruiter database is not reachable, unless REQUIRE_DB=1 (CI), where
a missing database fails the run instead of hiding the tests.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import psycopg
import pytest

from recruiter import db


@pytest.fixture(scope="module")
def conn() -> Iterator[psycopg.Connection]:
    try:
        c = db.connect()
    except (psycopg.OperationalError, RuntimeError) as e:
        if os.environ.get("REQUIRE_DB") == "1":
            pytest.fail(f"recruiter database not reachable and REQUIRE_DB=1: {e}")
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
