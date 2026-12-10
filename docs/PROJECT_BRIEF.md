# Project Brief: AI Recruiter Assistant

Intelligent CV screening and candidate matching. Explainable, evidence-based, human-in-the-loop.

> This brief is the source of truth for scope and decisions. It is a revised version of the original
> master prompt: the phase order was changed, a baseline was added, and terms that were ambiguous
> are now defined. See [Revision notes](#12-revision-notes).

---

## 1. Problem

Recruiters receive many CVs (PDF/DOCX) per role. Manual screening is slow and inconsistent.
Keyword-based ATS filters miss qualified candidates who describe the same skill with different words.

The system automates document processing, structured extraction and requirement-level matching.
It produces **evidence-based** reports. **The final hiring decision always stays with a human recruiter.**
The system never auto-rejects a candidate.

## 2. Objectives

1. Receive CV documents automatically.
2. Extract text from PDF and DOCX.
3. Identify skills, experience, education, certifications and projects.
4. Convert unstructured CV content into validated structured JSON.
5. Analyse job descriptions into required and preferred qualifications.
6. Match candidates against each requirement.
7. Rank candidates with transparent, configurable scoring.
8. Explain why each requirement is met, not met, or unverified.
9. Back every important claim with evidence quoted from the original CV.
10. Send reports to recruiters via Telegram or Slack.

## 3. Tech stack

| Layer | Choice | Why | Alternatives considered |
|---|---|---|---|
| Language | Python 3.11+ | AI/ML ecosystem | — |
| API | FastAPI | Typed, async, auto OpenAPI docs | Flask (less typing support) |
| Automation | n8n (self-hosted) | Email/Drive triggers and messaging without glue code | Custom cron + scripts |
| LLM | qwen3:4b-instruct via Ollama | Local inference keeps CV data private. Already installed, fits 16 GB RAM comfortably, and has no thinking mode, so output is fast and clean | qwen3:8b (deferred in Phase 7, ADR 0006), hosted APIs (cost, privacy) |
| Embeddings | bge-m3 via Ollama (1024-d) | Proven in RAG, multilingual, already installed, no query-instruction prefix needed | qwen3-embedding:0.6b (deferred in Phase 9, ADR 0008), nomic-embed-text |
| Database | PostgreSQL + pgvector | One store for relational, vector **and** full-text (hybrid) search | Qdrant (an extra service) |
| Infra | Docker Compose | One-command, reproducible setup | Kubernetes (overkill) |

Notes:
- Ollama runs **on the host** (macOS). Docker on Mac has no GPU access, so containers reach it at `host.docker.internal:11434`.
- `qwen3:4b-instruct` is a non-thinking variant. If a thinking-capable model (e.g. `qwen3:8b`) is used, **thinking mode must be disabled** for extraction calls (speed + clean JSON).
- Exact Ollama model tags are verified at install time.
- No extra frameworks unless an experiment proves they add value (e.g. a reranker is added only if the ablation shows a gain).

## 4. Modules

1. **Ingestion**: receives CVs (one source in v1), validates the format, deduplicates by content hash, and tracks processing status.
2. **Document processing**: extracts and cleans text, keeps page references and stores the original file reference.
3. **Candidate extraction**: the LLM produces schema-validated JSON. Every field carries evidence, and anything missing is `unknown`, never invented.
4. **JD analysis**: required vs preferred skills, experience, education, competencies and responsibilities.
5. **Matching engine**: works per requirement and gives each one a three-state verdict (see §5). The score is computed **in code** from configurable weights.
6. **Ranking & explanation**: per-candidate report with score, strengths, unmet and unverified requirements, and evidence.
7. **Database**: see §7.
8. **Notification**: n8n posts rankings, scores, strengths, missing evidence and CV links.

## 5. Matching rules (non-negotiable)

- Each requirement gets one of three verdicts:
  - **met**: explicit evidence in the CV
  - **not_met**: the CV contains evidence that contradicts the requirement
  - **unknown**: no evidence either way
- `unknown` is reported separately and is **not** silently treated as `not_met`.
- Semantic similarity is used only to **retrieve candidate evidence**. It is never proof of qualification.
- Protected and irrelevant attributes (name, gender, age, nationality, photo, marital status, religion) are stripped **before** any LLM sees the CV. They never enter scoring.
- Every claim in an explanation must quote CV text. Quotes are verified programmatically against the source text (exact or fuzzy substring match).
- The final score is computed in code, never by the LLM.
- Scoring weights live in config, not in code.

## 6. Evaluation

**Dataset:** about 50 synthetic English CVs and 3 job descriptions. Every (CV, job) pair gets a graded label:

| Label | Meaning |
|---|---|
| 0 | Not relevant |
| 1 | Weak fit |
| 2 | Good fit |
| 3 | Strong fit |

**Split:** 20 dev CVs are used for every tuning decision. 30 test CVs are scored once, at the end, and those are the metrics we report. The split is stratified by hard-case type.

**Baseline (required):** BM25 keyword ranking. It represents a traditional ATS. Every result is reported against it.

| Area | Metrics |
|---|---|
| Ranking | NDCG@5, NDCG@10, Precision@K, Recall@K, in-domain NDCG@10, stuffers@5 (ADR 0005) |
| Ranking consistency | Run the pipeline 3× (temperature 0) and report Kendall's tau between runs |
| Extraction | Skill precision/recall against labelled profiles, JSON validity rate |
| Grounding | Evidence accuracy (quote found in source), hallucination rate |
| Performance | Latency per CV and per ranking request |
| Fairness | Counterfactual test: swap name/gender on the same CV and report the score delta |

**Ablation:** BM25 vs dense-only vs hybrid vs the full pipeline. Done in Phase 11 (ADR 0010): `eval/evaluate.py --ranker bm25|dense|hybrid|matcher` and the offline rule ablations in `eval/ablation.py`.

**Limitations to document:** synthetic data, labels by the same model family that generated the CVs with no independent human agreement score (ADR 0002), and LLM non-determinism.

## 7. Database

Implemented in Phase 4: `db/migrations/0001_init.sql`, see ADR 0003.

| Table | Purpose |
|---|---|
| `documents` | File hash, source, path, MIME type, status, error, timestamps |
| `candidates` | Anonymised candidate ID, linked documents |
| `candidate_profiles` | Validated extraction JSON, model version, created_at |
| `cv_chunks` | Section-aware chunks (≤ 200 chars, exact char span), page reference, `embedding vector`, `tsvector` (ADR 0008) |
| `jobs` | Raw job description, title, status |
| `job_requirements` | Requirement text (the verbatim bullet), type (required/preferred), category, min years, named terms, model and prompt version (ADR 0007; weights live in config, not here) |
| `match_runs` | Config, config version, model names, git SHA for one scoring run |
| `match_results` | (run, job, candidate) score, score_upper (unknowns counted as met) and met / not_met / unknown counts (ADR 0009) |
| `requirement_verdicts` | (match, requirement) verdict, evidence quote and span, chunk reference, evidence section, verified flag, rationale |
| `eval_runs` | Config, metrics JSON, timestamp |

## 8. Engineering requirements

- Modular package layout, type hints, logging, explicit exception handling.
- All LLM output is validated with Pydantic. On failure: retry, then mark the item failed. Never pass bad data on.
- Secrets live in `.env` only. `.env.example` is committed, `.env` never is.
- Unit tests per module, plus integration tests for the pipeline.
- Technical decisions are recorded in `docs/decisions/` (short ADRs).
- **v1 security scope:** API key on the endpoints, no CV content in logs, and a documented retention policy (delete CV files after N days). Full RBAC is out of scope.

## 9. Scope

| In v1 | Deferred to v2 |
|---|---|
| Text-based PDF and DOCX | Scanned PDFs (OCR) |
| One ingestion source | Multiple sources |
| Telegram **or** Slack | Both |
| API-key auth | Role-based access control |
| Simple Streamlit demo | Full recruiter UI |

## 10. Development phases (revised order)

Evaluation and the database come early. The API grows module by module. Each phase needs explicit approval before it starts.

| # | Phase | Done when |
|---|---|---|
| 0 | Project setup | Repo, structure and first commit ✅ |
| 1 | Requirements & architecture sign-off | This brief approved and open questions answered ✅ |
| 2 | Infrastructure (Docker Compose) | n8n + Postgres/pgvector up, Ollama reachable from containers ✅ |
| 3 | Benchmark dataset + labels | CVs, job descriptions and graded `labels.csv` |
| 4 | Database schema + migrations | Tables created and tested |
| 5 | Ingestion + text extraction | Files parsed, deduplicated, status tracked, PII stripped |
| 6 | BM25 baseline + evaluation harness | First row of the results table |
| 7 | LLM candidate extraction | Valid JSON with evidence; extraction metrics reported |
| 8 | Job description analysis | Structured requirements per job |
| 9 | Embeddings + hybrid retrieval | Chunks indexed; retrieval metrics reported |
| 10 | Matching, verdicts, scoring | Full pipeline evaluated against the baseline |
| 11 | Ablation + error analysis | Comparison table and failure analysis |
| 12 | n8n ingestion + notifications | End-to-end: CV in (n8n form or API), Telegram report out. *Changed from "email in" (ADR 0013): the Gmail workflow is built but its end-to-end test is deferred.* |
| 13 | Fairness, testing, security review | Counterfactual results (5 CVs: redacted-text identity, then full-pipeline score deltas); tests pass in CI (GitHub Actions); security checklist and CV retention policy. *An evaluation regression gate was considered and left out to keep the phase small.* |
| 14 | Demo + documentation | README with results, diagram and demo GIF; `GET /stats` for basic monitoring (processing time, failure rate, verdict mix) |

## 11. Decisions

| # | Question | Decision |
|---|---|---|
| Q1 | CV language | **English only** in v1. Arabic deferred to v2 (the embedding model is multilingual, so the path stays open). |
| Q2 | Second reviewer for labels | **Changed in Phase 3 (ADR 0002): no second reviewer.** Claude labels all pairs with per-requirement verdicts and verified quotes; the rubric computes the label. Agreement with the generator's intended labels (QWK 0.971) is reported as self-consistency only, not correctness. If a person later labels a sample, their agreement is reported as the main quality signal. *Original plan:* a friend labels 20–30 pairs, target kappa > 0.6. |
| Q3 | Ingestion source for v1 | **Gmail** (attachments). Google Drive deferred. Phase 12b reads Gmail over **IMAP** with an App Password instead of OAuth (ADR 0011). Its end-to-end test is deferred; the tested intake is an n8n upload form (ADR 0013). |
| Q4 | Notification channel | **Telegram.** Slack deferred. Phase 12c: an n8n workflow (Webhook with a shared secret → Code → Telegram) sends the worker's summary, with no CV text (ADR 0012). |
| Q5 | Success target | **Changed in Phase 6 (ADR 0005).** BM25 alone reached NDCG@10 = 0.914 on dev, so a fixed 0.75 measured nothing. New target: NDCG@10 **above BM25** on the same split, **stuffers@5 = 0** (no non-fitting keyword-stuffing CV in any top 5), and report in-domain NDCG@10. Phase 10 on dev: NDCG@10 0.998, stuffers@5 0 (ADR 0009). **Final test (Phase 11, scored once, ADR 0010): NDCG@10 0.915 against BM25 0.862, stuffers@5 0; both targets met.** |
| Q6 | Jobs in the benchmark | **3** job descriptions. |
| Q7 | Embedding model | **bge-m3** (changed from qwen3-embedding:0.6b in Phase 2). Both output 1024 dimensions, so switching later only means re-embedding, with no schema change. The model name lives in `.env`. Phase 9 kept bge-m3: hybrid retrieval reached Recall@5 0.964 on dev, so the qwen3-embedding:0.6b comparison was deferred (ADR 0008). |
| Q8 | LLM | **qwen3:4b-instruct** (changed from qwen3:8b in Phase 2). Already installed, needs about half the RAM of 8B (16 GB machine), and has no thinking mode. The model name lives in `.env`. Phase 7 kept 4b: extraction reached 1.00 valid output and 0.984 evidence coverage on dev, and every hallucinated item was caught by quote verification, so the qwen3:8b comparison was deferred (ADR 0006). |
| Q9 | Benchmark jobs | **J1 ML Engineer (LLM/RAG), J2 Backend Engineer (Python/FastAPI), J3 Data Analyst.** They overlap on purpose (Python, SQL, Docker) to create hard negatives. |
| Q10 | Who writes the CVs | **Claude**, from hidden per-candidate specs, with bias safeguards: the ground truth is a separate labelling pass over the rendered CVs (by Claude since ADR 0002; originally a blind human reviewer), and the generator's intended labels are used only for disagreement analysis, at least 40% of CVs paraphrase the JD vocabulary, the dataset is frozen as `dataset-v1` before any matching code exists, and a dev/test split is used. The primary reviewer never sees the per-CV plan before labelling. |
| Q11 | Labelling and split | **All 150 pairs** (50 CVs × 3 jobs) are labelled, in `eval/labels/labels_claude.csv` (ADR 0002). **Dev: 20 CVs** (prompt and weight tuning). **Test: 30 CVs** (evaluated once, at the end). No real CVs in v1. |

## 12. Revision notes

Changes from the original master prompt:
1. **Phase order:** evaluation moved early (evaluation-driven development). The database now comes before ingestion, because ingestion needs status tracking. FastAPI grows with each module instead of being a late phase.
2. **Baseline added:** BM25. Without it, metric values cannot be interpreted.
3. **Definitions added:** the three-state verdict, ranking consistency (Kendall's tau over repeated runs) and the evidence verification method.
4. **Scope trimmed for v1:** OCR, multi-source ingestion and RBAC deferred.
5. **Stack:** pgvector kept over Qdrant (one fewer service). Hybrid search uses Postgres full-text search.
