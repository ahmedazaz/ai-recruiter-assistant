# ADR 0008: Section-aware chunks and hybrid evidence retrieval

- **Status:** Accepted
- **Date:** 2026-12-04
- **Phase:** 9
- **Changes:** brief Q7

## Context

The matcher (Phase 10) judges each requirement against a few passages of the CV, not the whole
text. Retrieval finds those passages, including ones that use other words than the job description,
for example "OVER (PARTITION BY …)" for "window functions". Retrieval returns evidence to read. It
never decides whether a requirement is met (brief §5).

## Decisions

### 1. Section-aware chunks
`src/recruiter/chunks.py` splits the redacted text with code only:
- A known section heading starts a section. It uses the same list as Phase 7.
- Inside a section, a bullet line or a line after a blank line starts a unit. Wrapped lines
  continue the unit, and a unit is never split.
- Units are packed into chunks of up to **200 characters**. A chunk never crosses a section.
- Contact and Personal details are skipped, because after redaction they hold only placeholders.
- Each chunk stores its exact character span and its page, so a quote taken from it can be located
  and verified.

*Alternatives:*
- **Fixed windows with overlap:** they cut sentences and bullets.
- **One chunk per section:** too coarse to point at the evidence.
- **400 characters:** measured below, and slightly worse.

### 2. Embeddings
- **Model:** bge-m3 through Ollama `/api/embed`, a new stdlib function `llm.embed`.
- **Chunk input:** `"<section>: <text>"`, so a bare skills line keeps its context. The stored text
  is the verbatim span.
- **Storage:** vectors go in the existing `cv_chunks` table (no migration).
- **Requirements:** embedded at query time. There are only 38.
- **Speed:** indexing all 50 CVs (451 chunks) takes about 16 s.

### 3. Hybrid retrieval inside one CV
`src/recruiter/retrieve.py` ranks one document's chunks for one requirement in two ways:
- **Dense:** cosine distance with pgvector.
- **Sparse:** Postgres full text on the requirement text plus its terms. The words are joined by
  OR and ranked with `ts_rank_cd`. Chunks that match no word are not ranked.

The two rankings are fused with **Reciprocal Rank Fusion** (k = 60).

*Alternatives:*
- **Weighted sum of scores:** the two scales differ, so it needs normalising and a tuned weight.
- **Cross-encoder reranker:** added only if the Phase 11 ablation shows a gain (brief §3).

### 4. Evaluation
`eval/retrieval_eval.py` uses the dev split. The test split needs `--final`. It writes nothing to
the database.
- **Ground truth:** each (CV, requirement) labelled `met` in `eval/labels/claude/`, together with
  its quote.
- **Hit:** a retrieved chunk overlaps the position of the quote in the CV text.
- **Floor:** the recall a random pick of k chunks would get.

## Results

Dev split: 20 CVs, 221 requirements labelled met, all quotes located.

| Chunk size 200 (chosen), 9.5 chunks per CV | Recall@1 | Recall@3 | Recall@5 | MRR |
|---|---|---|---|---|
| Random floor | 0.116 | 0.348 | 0.581 | — |
| Dense (bge-m3) | 0.348 | 0.765 | 0.932 | 0.575 |
| Sparse (full text) | **0.543** | 0.792 | 0.842 | 0.673 |
| **Hybrid (RRF)** | 0.484 | **0.914** | **0.964** | **0.693** |

The 400-character chunks gave 7.5 chunks per CV. With them, hybrid Recall@3 was 0.905 and MRR
0.681. These are slightly lower, even though each chunk is larger and easier to hit by chance.

Hybrid Recall@3 by category, at 200 characters:

| Category | Targets | Recall@3 |
|---|---|---|
| skill | 147 | 0.946 |
| education | 44 | 0.932 |
| experience | 14 | 0.786 |
| domain | 10 | 0.800 |
| soft_skill | 6 | 0.500 |

**What the numbers show:**
- **Hybrid wins at 3 and 5:** it is the best mode at Recall@3 and Recall@5, which is where the
  matcher reads.
- **Sparse wins at 1:** it is better at Recall@1, because many requirements name an exact tool.
- **Dense and sparse fail differently:** dense finds paraphrases (education, domain, soft skills),
  and sparse finds named tools. That is the case for fusing them.
- **Weak categories:** soft skills and experience are weakest. Soft skills are paraphrased, for
  example "explain findings to clinic managers". Experience evidence is a role header, which shares
  few words with "3+ years of …".

## Decisions for Phase 10 that follow

- **Read the top 5:** the matcher reads the top **5** chunks per requirement. Hybrid Recall@5 is
  0.964.
- **Experience comes from the profile:** experience requirements also use the computed years from
  the Phase 7 profile, not retrieval alone.

## qwen3-embedding:0.6b is deferred

Brief Q7 planned a comparison with qwen3-embedding:0.6b. It was not run.
- With bge-m3, hybrid already reaches 0.964 at the depth the matcher reads.
- Most of the remaining misses are soft skills and experience, which a different embedding is
  unlikely to fix.

The model name lives in `.env`. Switching only needs re-indexing, because both models produce 1024
dimensions. The same harness can compare the two models if Phase 11 shows retrieval misses that
cost ranking quality.

## Limitations

- The data is synthetic, and dev is small (221 targets; only 6 for soft skills).
- The chunk size was chosen on dev, between two values only.
- A hit means the passage was retrieved, not that the requirement is met. Verdicts are Phase 10.
- The labels are Claude's (ADR 0002). A label quote shows one place of evidence. Other passages may
  also be valid, so recall is a lower bound.
