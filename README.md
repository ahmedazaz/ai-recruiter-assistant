# AI Recruiter Assistant

A self-hosted, explainable CV-ranking system built with **RAG + n8n + Docker**.

It ingests CVs automatically (email / Google Drive), ranks candidates against a job description,
and explains every score with citations from the CV. It is evaluated against a labelled benchmark
(labels by Claude with verified quotes, see [ADR 0002](docs/decisions/0002-claude-as-labeller.md)).

> 🚧 Work in progress.

## Quick start

Prerequisites: Docker, and [Ollama](https://ollama.com) running on the host.

```bash
ollama pull qwen3:4b-instruct && ollama pull bge-m3
cp .env.example .env          # then replace every "change-me" (openssl rand -hex 24)
docker compose up -d
./scripts/check_infra.sh      # smoke tests: DB, pgvector, isolation, n8n, Ollama
```

| Service | URL |
|---|---|
| n8n | http://localhost:5679 |
| PostgreSQL (pgvector) | `localhost:5433`, database `recruiter` |
| Ollama (host) | http://localhost:11434 |

Infrastructure decisions: [docs/decisions/0001-infrastructure.md](docs/decisions/0001-infrastructure.md).

## Project structure

```
api/            FastAPI service: parsing, extraction, retrieval, scoring
data/cvs/       Synthetic CVs (PDF / DOCX)
data/jobs/      Job descriptions
eval/           Evaluation scripts and labels (NDCG@10, Precision@5, faithfulness)
n8n/workflows/  Exported n8n workflows (ingestion, notifications)
infra/          Postgres init scripts
scripts/        Operational scripts (infra smoke tests)
docs/           Project brief and architecture decision records
```

## Roadmap

Full scope, rules and decisions: [docs/PROJECT_BRIEF.md](docs/PROJECT_BRIEF.md).

- [x] Phase 0: Project setup
- [x] Phase 1: Requirements & architecture sign-off
- [x] Phase 2: Infrastructure (Docker Compose: n8n, Postgres + pgvector; Ollama on host)
- [x] Phase 3: Benchmark dataset + graded labels (frozen as `dataset-v1`)
- [x] Phase 4: Database schema + migrations
- [x] Phase 5: Ingestion, text extraction, dedup, PII stripping
- [x] Phase 6: BM25 baseline + evaluation harness
- [x] Phase 7: LLM candidate extraction (validated JSON + evidence)
- [x] Phase 8: Job description analysis
- [ ] Phase 9: Embeddings + hybrid retrieval (pgvector + full-text)
- [ ] Phase 10: Matching, three-state verdicts, scoring
- [ ] Phase 11: Ablation + error analysis
- [ ] Phase 12: n8n ingestion + notifications
- [ ] Phase 13: Fairness test, testing, security review
- [ ] Phase 14: Demo + documentation

**Stack:** Python · FastAPI · n8n · Ollama (qwen3:4b-instruct, bge-m3) · PostgreSQL + pgvector · Docker Compose
