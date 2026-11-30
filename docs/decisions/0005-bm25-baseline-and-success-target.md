# ADR 0005: BM25 baseline, evaluation harness and a revised success target

- **Status:** Accepted
- **Date:** 2026-11-30
- **Phase:** 6
- **Changes:** brief Q5 and §6

## Context

Every result has to be compared with a traditional keyword ATS (brief §6). Q5 set the target as
NDCG@10 ≥ 0.75 and a clear gain over BM25.

## Decisions

### 1. BM25 implemented in the project
`src/recruiter/bm25.py` is Okapi BM25 (k1 = 1.5, b = 0.75, Lucene's non-negative IDF), in about 40
lines. Tokens are literal: lowercase, no stemming, a short stopword list, and `node.js`, `c++` and
`c#` are kept whole. Redaction placeholders are dropped. Each query term counts once.
*Alternatives:* `rank_bm25` (an extra dependency for a small formula); Postgres `ts_rank` (not BM25,
because it has no IDF, so the comparison would be unfair); Elasticsearch or ParadeDB (too heavy for
50 CVs).

### 2. Inputs
- **CVs:** the redacted text from `documents`, the same text the system reads.
- **Query:** the full job description from `data/jobs/`, as a simple ATS would use it. The gold
  requirement lists are not used, because they were written by hand and would give BM25
  unrealistic help.

### 3. Harness
`eval/evaluate.py --ranker <name>`:
- It reports NDCG@5/10 (gain 2^label − 1), Precision@5/10 and Recall@5/10, where a candidate counts
  as relevant when label ≥ 2.
- Metrics are given per job, plus their mean over jobs. A metric that is undefined for a job, for
  example when the job has no relevant candidate, is left out of the mean.
- Results are written to `eval/results/` and to `eval_runs`.
- The **test split needs `--final`**, so it is scored once, at the end (brief §6).

### 4. The success target changes
BM25 on dev (20 CVs):

| Metric | J1 | J2 | J3 | Mean |
|---|---|---|---|---|
| NDCG@10 | 0.962 | 0.784 | 0.998 | **0.914** |
| ndcg_in_domain@10 | 0.974 | 0.887 | 1.000 | 0.954 |
| stuffers@5 | 1 | 1 | 0 | 0.667 |

The plain keyword baseline already passes the old target (0.75), so that target measured nothing.
Most non-relevant CVs come from another field (mechanical, sales, frontend), and separating fields
by vocabulary is easy. BM25 fails where the hard cases were designed to catch it: the
keyword-stuffing CV C048 (label 0) is ranked 2nd for J2, and C019 (label 0) is ranked above a
strong candidate for J1.

**New Q5 target:**
1. NDCG@10 **above BM25** on the same split (dev for tuning, test once at the end).
2. **stuffers@5 = 0**: no keyword-stuffing CV that is not a good fit in any job's top 5.
3. Report **ndcg_in_domain@10**: NDCG over only the candidates with label ≥ 1 for the job. It shows
   whether the ranker orders candidates correctly inside the field.

*Alternative:* keep a fixed number and raise it (for example ≥ 0.95). It is simpler, but it still
cannot see the hard cases.

## Limitations

- **Dev is small.** Each job has 4 or 5 relevant candidates and 5 to 8 in-domain candidates. With
  so few, NDCG is close to its ceiling, so ndcg_in_domain@10 discriminates weakly on dev, and BM25
  leaves only 0.086 of NDCG@10 headroom. Differences of a few hundredths are within noise.
- Precision@10 cannot exceed 0.4 or 0.5 on dev, because there are only 4 or 5 relevant candidates.
- The labels are Claude's (ADR 0002).
- The stuffers list comes from the dataset plan (`eval/gold/assignment.csv`). Only evaluation code
  reads it.

## Consequences
- Every later phase reports its numbers next to BM25 on the same split.
- The final comparison on test (Phase 11) runs all rankers once with `--final`.
