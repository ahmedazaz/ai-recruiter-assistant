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

- [x] Step 0: Project setup
- [ ] Step 1: Docker Compose infrastructure (n8n, Postgres, Qdrant, Ollama on host)
- [ ] Step 2: Synthetic dataset + ground-truth labels
- [ ] Step 3: FastAPI skeleton + database schema
- [ ] Step 4: Parsing, deduplication, PII stripping
- [ ] Step 5: BM25 baseline + evaluation harness
- [ ] Step 6: Structured extraction (LLM → validated JSON)
- [ ] Step 7: Section-aware chunking + hybrid index in Qdrant
- [ ] Step 8: Job-description requirement decomposition
- [ ] Step 9: Matching, reranking, cited scoring
- [ ] Step 10: Ablation study
- [ ] Step 11: n8n workflows (ingestion + notifications)
- [ ] Step 12: Fairness test
- [ ] Step 13: Demo + final docs
