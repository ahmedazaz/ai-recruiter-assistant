# ADR 0015: Continuous integration

- **Status:** Accepted
- **Date:** 2026-12-10
- **Phase:** 13b

## Context

The 158 tests ran only on the owner's machine. Nothing stopped a push that broke them. Tests that
need the database skip themselves when it is missing, which is right on a laptop but would let a CI
run pass without running them.

## Decisions

### 1. GitHub Actions, one job
`.github/workflows/ci.yml` runs on every push and pull request on `ubuntu-24.04`:

1. Postgres 16 with pgvector as a service container, with the pgvector extension created by `psql`.
2. `uv sync --locked --all-groups`: the lock file must be current.
3. `uv run pytest -q`.
4. `uv run eval/fairness.py check`, the level-1 counterfactual check (ADR 0014). It exits 1 if an
   identity swap changes the redacted text.
5. `node n8n/tests/check_code_nodes.js`.

There is no Ollama in CI. The tests replace LLM and embedding calls with fakes, so a run takes
about a minute and costs nothing. The LLM evaluations (`eval/*.py run`) stay manual.
*Alternatives:* GitLab CI or a self-hosted runner (the code is on GitHub already); running Ollama
in CI (minutes of model download per run, and results that depend on the runner's CPU).

### 2. `REQUIRE_DB=1` turns a skip into a failure
`tests/conftest.py` fails instead of skipping when the database is not reachable and `REQUIRE_DB=1`.
CI sets it. Locally nothing changes.

### 3. A Linux font for rendering
The benchmark CVs are rendered with Arial from macOS. `datagen/render.py` now falls back to
Liberation Sans, which has the same metrics as Arial. On Linux the line breaks and the extracted text
match, but the bytes do not. The benchmark files in `data/cvs` are still rendered on macOS and do
not change. Nothing in CI compares bytes.

### 4. One test made independent of where it runs
`test_docker_host_is_swapped_on_the_host` read `/.dockerenv`, so it failed inside a container. It
now fixes that check in the test.

## Verification

The CI steps were run locally in `ghcr.io/astral-sh/uv:python3.12-bookworm` against a fresh
`pgvector/pgvector:pg16` container with only the extension created, as in CI:
158 passed, fairness check clean, 9 n8n checks ok. With `REQUIRE_DB=1` and no database, the
database tests error out instead of being skipped. On GitHub (PR #10) the job passed in about
1 minute with 158 tests, after the actions were moved to releases that run on Node 24
(`setup-uv` publishes no major-version tag, so it is pinned to a full version).
