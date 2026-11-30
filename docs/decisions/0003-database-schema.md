# ADR 0003: Database schema and migrations

- **Status:** Accepted
- **Date:** 2026-11-30
- **Phase:** 4
- **Changes:** brief §7 (adds `match_runs`, removes the weight column)

## Decisions

### 1. Plain SQL migrations with a small runner
Migrations are numbered SQL files in `db/migrations/`. `src/recruiter/db.py` (about 150 lines)
applies them in order, each in its own transaction, under a Postgres advisory lock. It records each
file in `schema_migrations` with a SHA-256 checksum and refuses to run if an applied file was
edited, if an applied file is missing, or if a new file is numbered below the latest applied one.
*Alternatives:* Alembic + SQLAlchemy (the standard, but it brings an ORM we do not use and needs a
plugin for pgvector); dbmate or yoyo (another tool for the same small job).
The only new dependency is `psycopg[binary]`, which the service needs anyway.

### 2. The database enforces the project rules where it can
- `requirement_verdicts.verdict` is limited to `met` / `not_met` / `unknown`, and a `met` verdict
  without a non-empty quote is rejected.
- `documents.sha256` is unique, so ingestion is idempotent.
- A `failed` document must carry an error, and an `extracted` or `profiled` one must have text.
- CHECK constraints are used instead of Postgres `ENUM` types, because they are easier to change
  in a later migration.

### 3. Only redacted CV text is stored
`documents.redacted_text` is the text after protected attributes are stripped. It is what the LLM
sees and what quotes are verified against. The original file stays on disk for the human
reviewer. `candidates` holds no name or email in v1.
*Alternative:* also store the raw text. That puts more personal data in the database for no
current use.

### 4. Weights are not stored per requirement
The brief's §7 listed a weight column on `job_requirements`. Weights live in config (brief §5), so
the column was dropped. Instead, `match_runs` records the full config, its version, the model
names and the git SHA for each scoring run, so any result can be reproduced.

### 5. Other choices
- `bigint` identity keys. *Alternative:* UUIDs, which hide row counts; worth it once IDs appear in
  links sent outside.
- `cv_chunks.embedding` is `vector(1024)`, which fits both candidate embedding models (brief Q7),
  with an HNSW cosine index. `tsv` is a generated `tsvector` (English) with a GIN index, for the
  full-text half of hybrid retrieval.

## Verification
`tests/test_db.py` runs against the real database, each test in a throwaway schema that is
dropped afterwards. It is skipped when Postgres is not reachable. It covers: apply once and no-op on
re-run, edited migration detection, rollback of a failed migration, bad file names, duplicate
hashes, document status rules, the verdict rules, a vector query, a full-text query with stemming
and delete cascades.

First run (2026-11-30): 16 database tests passed. They caught a bug before the migration was
applied: `CHECK (verdict <> 'met' OR length(btrim(quote)) > 0)` accepted `met` with a NULL quote,
because a CHECK that evaluates to NULL passes. Fixed with an explicit `quote IS NOT NULL`.

## Consequences
- Every schema change is a new numbered file. Applied files are never edited.
- Changing the embedding dimension needs a migration and re-embedding.
- `uv run src/recruiter/db.py migrate` must run before the service starts. It will be wired into
  the API container start-up when the API exists.
