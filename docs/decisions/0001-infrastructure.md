# ADR 0001: Local infrastructure

- **Status:** Accepted
- **Date:** 2026-11-19
- **Phase:** 2

## Context

The system needs workflow automation (n8n), a relational and vector store, and local LLM and
embedding inference. CVs contain personal data, so everything runs locally. The development
machine is an Apple M4 with 16 GB RAM, and another local stack (n8n on 5678) already runs on it.

## Decisions

### 1. Ollama runs on the host, not in Docker
Docker on macOS has no GPU access. In a container, Ollama would run CPU-only and be several times
slower. Containers reach the host through `http://host.docker.internal:11434`. `extra_hosts:
host-gateway` is also set, so the same compose file works on Linux.
*Alternative:* an Ollama container. It is portable but much slower on Mac. It is a reasonable
choice for a Linux deployment with an NVIDIA GPU.

### 2. One Postgres server, two isolated databases
`n8n` (n8n state) and `recruiter` (application data) each belong to their own login role, and
`CONNECT` is revoked from `PUBLIC`. n8n cannot read candidate data, and the app cannot touch
n8n's state. pgvector is installed in `recruiter` only.
*Alternative:* two Postgres containers. Isolation is stronger, but they use more RAM, which is not
justified at this scale.

### 3. Postgres + pgvector instead of a dedicated vector DB
One service holds relational data, vectors and (later) full-text indexes for hybrid search.
*Alternative:* Qdrant. It is a capable vector engine, but it is an extra service and an extra
consistency problem at this data size (hundreds to thousands of CVs).

### 4. Non-default ports, bound to localhost
n8n uses `127.0.0.1:5679` and Postgres uses `127.0.0.1:5433`. These ports avoid a clash with the
existing stack, and binding to 127.0.0.1 keeps the database off the local network.

### 5. Pinned images, health-gated startup
`n8nio/n8n:2.47.7` and `pgvector/pgvector:pg16` are pinned for reproducibility. n8n starts only
after Postgres reports healthy. The n8n healthcheck uses Node's `fetch`, because the image may not
ship curl or wget.

### 6. Models (see brief Q7/Q8)
- LLM: `qwen3:4b-instruct`, already installed, comfortable on 16 GB, no thinking mode.
  It is compared with `qwen3:8b` in Phase 7.
- Embeddings: `bge-m3` (1024-d). It is compared with `qwen3-embedding:0.6b` in Phase 9.
- Both models are set in `.env`. Changing the embedding model requires re-embedding but no schema
  change, because both candidates output 1024 dimensions.

### 7. Secrets
All credentials live in `.env` (git-ignored, mode 600). `.env.example` documents every variable.

## Verification
`./scripts/check_infra.sh` checks container health, pgvector, a vector query, database isolation
in both directions, n8n reachability, container→host Ollama access, model availability, the
embedding dimension and a JSON-mode LLM call.

First run (2026-11-19): all checks passed. pgvector 0.8.7, embedding dimension 1024, and a short
JSON extraction with qwen3:4b-instruct took 3.3 s, including model load.

## Consequences
- Ollama has to be running on the host. It is outside compose and is not health-gated.
- The init script runs only on an empty volume. Changing DB users or passwords later requires
  `docker compose down -v`, which **deletes the data**, or a manual migration.
