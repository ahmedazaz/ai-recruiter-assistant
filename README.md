# AI Recruiter Assistant

A self-hosted, explainable CV-ranking system built with **RAG + n8n + Docker**.

It ingests CVs automatically (email / Google Drive), ranks candidates against a job description,
and explains every score with citations from the CV, evaluated against human-labelled ground truth.

> 🚧 Work in progress.

## Project structure

```
api/            FastAPI service: parsing, extraction, retrieval, scoring
data/cvs/       Synthetic CVs (PDF / DOCX)
data/jobs/      Job descriptions
eval/           Evaluation scripts and labels (NDCG@10, Precision@5, faithfulness)
n8n/workflows/  Exported n8n workflows (ingestion, notifications)
docs/           Architecture notes and diagrams
```

## Roadmap

Full scope, rules and decisions: [docs/PROJECT_BRIEF.md](docs/PROJECT_BRIEF.md).

- [x] Phase 0: Project setup
- [x] Phase 1: Requirements & architecture sign-off
- [ ] Phase 2: Infrastructure (Docker Compose: n8n, Postgres + pgvector; Ollama on host)
- [ ] Phase 3: Benchmark dataset + graded labels
- [ ] Phase 4: Database schema + migrations
- [ ] Phase 5: Ingestion, text extraction, dedup, PII stripping
- [ ] Phase 6: BM25 baseline + evaluation harness
- [ ] Phase 7: LLM candidate extraction (validated JSON + evidence)
- [ ] Phase 8: Job description analysis
- [ ] Phase 9: Embeddings + hybrid retrieval (pgvector + full-text)
- [ ] Phase 10: Matching, three-state verdicts, scoring
- [ ] Phase 11: Ablation + error analysis
- [ ] Phase 12: n8n ingestion + notifications
- [ ] Phase 13: Fairness test, testing, security review
- [ ] Phase 14: Demo + documentation

**Stack:** Python · FastAPI · n8n · Ollama (Qwen3 8B, Qwen3 Embedding 0.6B) · PostgreSQL + pgvector · Docker Compose
