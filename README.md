# AI Recruiter Assistant

[![CI](https://github.com/ahmedazaz/ai-recruiter-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/ahmedazaz/ai-recruiter-assistant/actions/workflows/ci.yml)

A self-hosted CV screening system that **explains every score**. For each job requirement it gives
a verdict (`met`, `not_met` or `unknown`) and a quote from the CV that supports it, then computes
the score in code. It runs on one machine with a local LLM. A recruiter makes every decision, and
nothing is rejected automatically.

Built with **FastAPI, PostgreSQL + pgvector, Ollama, n8n and Docker Compose**, and evaluated
against a labelled benchmark of 50 synthetic CVs and 3 jobs.

## Demo

A CV is uploaded through an n8n form and processed in about a minute, and the recruiter gets a
summary on Telegram. The recruiter page lists the best-matching candidates and, for each one, the proof
from the CV: green when the CV shows a requirement, yellow when it does not mention it (ask in the
interview), red when it is not met.

![Demo: upload form, then the candidate shortlist and the evidence for one candidate](docs/demo.gif)

## How it works

```mermaid
flowchart LR
    F["n8n form · API<br/>(Gmail: built, untested)"] --> A["FastAPI<br/>POST /cvs"]
    A --> I["extract + redact<br/>protected attributes removed"]
    I --> P["LLM profile<br/>(Pydantic-validated)"]
    I --> C["chunks + bge-m3<br/>embeddings"]
    J["job description"] --> R["LLM requirements"]
    C --> H["hybrid retrieval<br/>BM25 + dense"]
    R --> H
    H --> V["verdict per requirement<br/>met · not_met · unknown<br/>with a CV quote"]
    P --> V
    V --> Q{"quote found<br/>in the CV?"}
    Q -- no --> U["unknown"]
    Q -- yes --> S["score in code<br/>from config weights"]
    U --> S
    S --> T["Telegram summary<br/>(via n8n)"]
    S --> D["Streamlit demo<br/>ranking + report"]
```

Rules the code enforces:

- **Three-state verdicts.** Missing evidence is `unknown`, never `not_met`. Each candidate also
  gets an *upper bound* score, the score if every unknown were met.
- **Similarity finds evidence; it is never proof.** Retrieval chooses which passages the LLM reads.
  A `met` verdict needs a quote, and the quote is checked against the CV text.
- **Protected attributes never reach the LLM.** Name, contact details, date of birth,
  nationality, gender and marital status are removed before any model call.
- **Scores come from code**, using weights in [`config/scoring.toml`](config/scoring.toml).

## Results

Test split: 30 CVs the system was never tuned on × 3 jobs, scored once.
[ADR 0010](docs/decisions/0010-ablation-and-test-results.md) has the details.

| Ranker | NDCG@10 | NDCG@5 | Keyword stuffers in top 5 (mean per job) |
|---|---|---|---|
| BM25 | 0.862 | 0.812 | 0.667 |
| Dense similarity | 0.793 | 0.725 | 0.333 |
| Hybrid (BM25 + dense, no LLM) | 0.864 | 0.812 | 0.333 |
| **Matcher (verdicts + verified quotes)** | **0.915** | **0.926** | **0** |

- Requirement verdicts against the labels: agreement 0.888, Cohen's kappa 0.747.
- Every `met` quote is found in the CV text.
- The labels were made by Claude with verified quotes and a fixed rubric
  ([ADR 0002](docs/decisions/0002-claude-as-labeller.md)). They have not been checked against a
  human reviewer.

### Fairness

The same 5 CVs were run again under another name, gender, nationality, age and marital status
([ADR 0014](docs/decisions/0014-counterfactual-fairness.md)):

- The text the LLM reads is **identical** for every identity swap. CI checks this on every push.
- Through the full pipeline the score changed by **0.000**, and 0 of 63 verdicts flipped.
- Known limit: a gendered pronoun in free text ("she", "he") is not removed. It changed no verdict
  in the test.

## Quick start

Needs Docker and [Ollama](https://ollama.com) running on the host.

```bash
ollama pull qwen3:4b-instruct && ollama pull bge-m3
cp .env.example .env              # replace every "change-me" (openssl rand -hex 24)
docker compose up -d              # Postgres + pgvector, n8n, the API (migrations run on start)
./scripts/check_infra.sh          # smoke tests: database, pgvector, isolation, n8n, Ollama

uv sync
uv run src/recruiter/jobs.py data/jobs                          # analyse the 3 jobs
```

To rank the 50 benchmark CVs as well, load and match them. This takes about 2 hours with the local LLM:

```bash
uv run src/recruiter/ingest.py data/cvs --source benchmark
uv run src/recruiter/extract_profiles.py --as-of 2026-11 && uv run src/recruiter/chunks.py
uv run src/recruiter/match.py --jobs J1 J2 J3
```

Then submit a CV and open the demo:

```bash
export $(grep '^API_KEY=' .env)
curl -X POST localhost:8000/cvs -H "X-API-Key: $API_KEY" -F file=@data/cvs/C010.pdf -F "jobs=[J1]"
uv run --group demo streamlit run demo/app.py                    # http://localhost:8501
```

For the upload form and Telegram, import the workflows in `n8n/workflows/`. The steps are in
[n8n/README.md](n8n/README.md).

| Service | URL |
|---|---|
| API | http://localhost:8000 (every endpoint except `/health` needs `X-API-Key`) |
| Demo | http://localhost:8501 |
| n8n | http://localhost:5679 |
| PostgreSQL | `localhost:5433`, database `recruiter` |

All ports are bound to 127.0.0.1.

### API

| Endpoint | What it returns |
|---|---|
| `POST /cvs` | Accepts a PDF or DOCX (and optionally the job refs), answers 202 and queues it |
| `GET /submissions/{id}` | Processing status |
| `GET /jobs` | Open, analysed jobs |
| `GET /jobs/{ref}/ranking` | Latest result per candidate, best first |
| `GET /reports/{doc}?job=J1` | Every requirement with its verdict, quote and reason |
| `GET /cvs/{doc}/file` | The original file |
| `GET /stats?days=30` | Monitoring: statuses, failure rate, time to finish, verdict mix |

## Tests

```bash
uv run --all-groups pytest -q             # 162 tests; database tests need `docker compose up -d`
uv run eval/fairness.py check             # redaction counterfactual check, no LLM
node n8n/tests/check_code_nodes.js        # n8n Code nodes
```

CI runs all three on every push, with Postgres + pgvector and no LLM
([ADR 0015](docs/decisions/0015-continuous-integration.md)). The LLM evaluations in `eval/` run
locally against Ollama.

## Limitations

- English CVs only, as PDF or DOCX with a text layer. There is no OCR.
- The benchmark is synthetic and small (50 CVs, 3 jobs), and its labels were made by an LLM.
- One local 4B model. A full match takes about 50 s per CV and job on a 16 GB laptop.
- Gmail intake over IMAP is built but has not been tested end to end
  ([ADR 0013](docs/decisions/0013-cv-upload-form.md)).
- The CV retention policy is documented but not implemented, because all data is synthetic
  ([SECURITY.md](docs/SECURITY.md)).

## Project structure

```
api/            FastAPI service and its Dockerfile
src/recruiter/  Pipeline: ingestion, redaction, profile, jobs, chunks, retrieval, matching
config/         Scoring weights and matching settings
db/migrations/  SQL migrations
demo/           Streamlit recruiter demo
n8n/            Workflows (upload form, Gmail intake, Telegram) and their checks
eval/           Evaluation scripts, labels and the fairness test
datagen/        Synthetic CV sources and the renderer
data/           Benchmark CVs and job descriptions
tests/          pytest suite
docs/           Project brief, security review and decision records (ADR 0001-0015)
```

## Documentation

- [Project brief](docs/PROJECT_BRIEF.md): scope, rules and phases
- [Security and data protection](docs/SECURITY.md): data-flow diagram, review checklist, retention policy
- [Architecture decision records](docs/decisions/): one per design decision, with the alternatives considered

## Roadmap

- [x] Phase 0–1: Setup, requirements and architecture
- [x] Phase 2: Infrastructure (Docker Compose: n8n, Postgres + pgvector; Ollama on the host)
- [x] Phase 3: Benchmark dataset and graded labels (frozen as `dataset-v1`)
- [x] Phase 4–5: Database schema, ingestion, text extraction, dedup, PII stripping
- [x] Phase 6: BM25 baseline and evaluation harness
- [x] Phase 7–8: LLM candidate extraction and job description analysis
- [x] Phase 9: Embeddings and hybrid retrieval
- [x] Phase 10–11: Matching, three-state verdicts, scoring, ablation
- [x] Phase 12: API, n8n intake and Telegram notifications
- [x] Phase 13: Fairness test, CI, security review
- [x] Phase 14: Demo, monitoring (`GET /stats`) and documentation

## License

[MIT](LICENSE). The CVs and job descriptions in `data/` are synthetic.

**Stack:** Python · FastAPI · Streamlit · n8n · Ollama (qwen3:4b-instruct, bge-m3) · PostgreSQL + pgvector · Docker Compose
