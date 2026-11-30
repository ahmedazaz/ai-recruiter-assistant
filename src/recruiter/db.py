"""Database connection and a minimal SQL migration runner.

Migrations are plain SQL files in db/migrations/, named NNNN_description.sql and applied in order.
Each file runs in its own transaction and is recorded in `schema_migrations` with a SHA-256
checksum. Editing a file after it was applied is an error: add a new migration instead.

Usage:
    uv run src/recruiter/db.py migrate   # apply pending migrations
    uv run src/recruiter/db.py status    # list applied and pending migrations

Connection settings come from the environment, falling back to the project's .env file:
RECRUITER_DB_NAME, RECRUITER_DB_USER, RECRUITER_DB_PASSWORD, POSTGRES_PORT and DB_HOST
(default 127.0.0.1; containers set it to the compose service name).
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = ROOT / "db" / "migrations"
ENV_FILE = ROOT / ".env"
MIGRATION_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
LOCK_ID = 7_340_001  # arbitrary constant for pg_advisory_xact_lock: one migrator at a time

log = logging.getLogger("recruiter.db")


class MigrationError(RuntimeError):
    """The migrations on disk and in the database disagree, or a file is badly named."""


@dataclass(frozen=True)
class Migration:
    version: str
    name: str
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode("utf-8")).hexdigest()


def load_env_file(path: Path = ENV_FILE) -> None:
    """Read KEY=VALUE lines into os.environ without overriding variables that are already set."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def connect(**overrides: object) -> psycopg.Connection:
    """Open an autocommit connection to the recruiter database. Callers manage transactions."""
    load_env_file()
    try:
        params: dict[str, object] = {
            "host": os.environ.get("DB_HOST", "127.0.0.1"),
            "port": int(os.environ.get("POSTGRES_PORT", "5432")),
            "dbname": os.environ["RECRUITER_DB_NAME"],
            "user": os.environ["RECRUITER_DB_USER"],
            "password": os.environ["RECRUITER_DB_PASSWORD"],
            "connect_timeout": 5,
        }
    except KeyError as e:
        raise RuntimeError(f"missing database setting {e.args[0]} (see .env.example)") from None
    params.update(overrides)
    return psycopg.connect(autocommit=True, **params)


def discover(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    migrations = []
    for path in sorted(directory.glob("*.sql")):
        match = MIGRATION_NAME.match(path.name)
        if not match:
            raise MigrationError(f"bad migration file name: {path.name} (expected NNNN_name.sql)")
        migrations.append(Migration(match.group(1), path.name, path.read_text(encoding="utf-8")))
    versions = [m.version for m in migrations]
    if len(set(versions)) != len(versions):
        raise MigrationError("two migration files share a version number")
    return migrations


def _ensure_table(conn: psycopg.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS schema_migrations (
               version     text PRIMARY KEY,
               name        text NOT NULL,
               checksum    text NOT NULL,
               applied_at  timestamptz NOT NULL DEFAULT now()
           )"""
    )


def applied(conn: psycopg.Connection) -> dict[str, tuple[str, str]]:
    """version -> (name, checksum) of every applied migration."""
    _ensure_table(conn)
    rows = conn.execute("SELECT version, name, checksum FROM schema_migrations").fetchall()
    return {v: (n, c) for v, n, c in rows}


def check(conn: psycopg.Connection, migrations: list[Migration]) -> list[Migration]:
    """Verify applied migrations are unchanged and return the pending ones, in order."""
    done = applied(conn)
    on_disk = {m.version: m for m in migrations}
    missing = sorted(set(done) - set(on_disk))
    if missing:
        raise MigrationError(f"applied migrations missing on disk: {missing}")
    for version, (name, checksum) in done.items():
        if on_disk[version].checksum != checksum:
            raise MigrationError(f"{name} was edited after it was applied; add a new migration instead")
    pending = [m for m in migrations if m.version not in done]
    if pending and done and pending[0].version < max(done):
        raise MigrationError(f"{pending[0].name} is older than the latest applied migration")
    return pending


def migrate(conn: psycopg.Connection, directory: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply pending migrations, each in its own transaction. Returns the names applied."""
    migrations = discover(directory)
    names = []
    while True:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_ID,))
            pending = check(conn, migrations)  # re-checked under the lock
            if not pending:
                return names
            m = pending[0]
            conn.execute(m.sql.encode("utf-8"))  # bytes: run as-is, no parameter parsing
            conn.execute(
                "INSERT INTO schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                (m.version, m.name, m.checksum),
            )
        log.info("applied %s", m.name)
        names.append(m.name)


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if argv not in (["migrate"], ["status"]):
        log.error("usage: db.py migrate|status")
        return 2
    try:
        with connect() as conn:
            if argv == ["migrate"]:
                names = migrate(conn)
                log.info("%d migration(s) applied", len(names)) if names else log.info("up to date")
            else:
                done = applied(conn)
                for m in discover():
                    log.info("%s  %s", "applied" if m.version in done else "pending", m.name)
    except (MigrationError, RuntimeError, psycopg.Error) as e:
        log.error("❌ %s", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
