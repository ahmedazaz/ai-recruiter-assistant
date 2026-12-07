# ADR 0010: Ablation, a stricter prompt, and the final test results

- **Status:** Accepted
- **Date:** 2026-12-07
- **Phase:** 11
- **Changes:** `eval/rankers.py`, `eval/ablation.py`, `eval/evaluate.py --ranker dense|hybrid`, brief Q5

## Context

Phase 10 reached NDCG@10 0.998 on dev (ADR 0009), which is at the ceiling. Two questions remained:
1. Which parts of the pipeline add value?
2. Does the result hold on unseen data?

The test split (30 CVs × 3 jobs) had not been touched. It is scored **once**, with a frozen
config, and nothing changes afterwards (brief §6).

## What was compared

**Rankers** (`eval/evaluate.py --ranker ...`):

| Ranker | How it ranks | LLM |
|---|---|---|
| `bm25` | Full job text against the CV text (ADR 0005) | No |
| `dense` | For each analysed requirement, the best cosine between it and any CV chunk (bge-m3). Then a weighted mean, required 3 / preferred 1 | No |
| `hybrid` | Candidate-level RRF (k = 60) of the BM25 and dense rankings | No |
| `matcher` | Three-state verdicts with verified quotes, scored in code (ADR 0009) | Yes |

**Offline ablations** (`eval/ablation.py --run-id N`). No LLM call is made: each variant changes
the stored verdicts or the scoring, then ranks again. The rule a verdict went through is read from
the rationale prefix written by the matcher.
- **full:** the run as stored. It reproduces the stored metrics exactly, as a check.
- **no_listed_only:** required items that were only listed in a skills list or the headline count
  as met again.
- **no_equivalence:** education items met through equivalent experience (RUBRIC §3.8) are unknown
  again.
- **equal_weights:** required and preferred items weigh 1 and 1.
- **by_upper:** rank by score_upper first.
- **core_gate:** candidates with every core item met (RUBRIC quick reference) rank first. The core
  items come from the same rubric as the labels, so this variant is optimistic.

The script also breaks verdict agreement and ranking inversions down by hard case, using
`eval/gold/assignment.csv`. Only evaluation code reads it.

## A stricter prompt (`match-v2`) was tried and rejected

The prompt was made stricter on the three leniency patterns of ADR 0009:
- inference instead of evidence;
- a "related field" read too widely;
- adjacent roles counted toward an experience requirement.

The rule was set **before** the run: adopt v2 only if kappa rises and the ranking does not get
worse.

| Dev metric | match-v1 (run 3) | match-v2 (run 4) |
|---|---|---|
| NDCG@10 | **0.998** | 0.923 |
| ndcg_in_domain@10 | **1.000** | 0.942 |
| Kappa | **0.739** | 0.714 |
| Met precision / recall | 0.784 / **0.887** | **0.794** / 0.837 |
| label unknown → matcher met | 54 | 48 |

v2 removed only a little leniency. It also rejected correct evidence: label met → matcher unknown
rose from about 24 to 32. Good candidates lost met items, and the ranking got worse. The small 4B
model does not make the finer distinction: a stricter prompt rejects good and bad evidence alike.
**Decision:** keep `match-v1`. The v2 examples came from dev errors, so even its dev result was
optimistic.

## Frozen config for test

`match-v1`, `score-v1` (required 3, preferred 1), k = 5, ranking by score then score_upper, no core
gate. These are the same as Phase 10. All ablation variants on dev were equal or worse than full
(table below).

## Results

### Ranking (mean over the 3 jobs)

| Ranker | Dev NDCG@10 | **Test NDCG@10** | Test NDCG@5 | Test in-domain NDCG@10 | Test stuffers@5 |
|---|---|---|---|---|---|
| BM25 | 0.914 | 0.862 | 0.812 | 0.905 | 0.667 |
| Dense | 0.930 | 0.793 | 0.725 | 0.883 | 0.333 |
| Hybrid (no LLM) | 0.926 | 0.864 | 0.812 | 0.906 | 0.333 |
| **Matcher** | **0.998** | **0.915** | **0.926** | **0.921** | **0** |

**Both Q5 targets are met on test:**
- NDCG@10 is above BM25 (0.915 against 0.862).
- No keyword-stuffing CV that is not a good fit appears in any top 5.

The test score is lower than dev. The dev score sat at the ceiling, so dev overestimated quality.
The dense ranker shows this most: it beat BM25 on dev but fell well below it on test. Similarity
alone is not a reliable ranker.

### Verdicts (test, run 5: 90 pairs, 1,140 verdicts, 67 min)

| Metric | Dev (run 3) | **Test (run 5)** |
|---|---|---|
| Agreement | 0.886 | 0.888 |
| Cohen's kappa | 0.739 | 0.747 |
| Met precision / recall | 0.784 / 0.887 | 0.800 / 0.896 |
| Met quotes verified in the CV | 1.000 | 1.000 |

The verdict quality holds on unseen CVs. The main error is still leniency: label unknown → matcher
met, 73 times (50 of them on required items).

### Evidence retrieval (test, ADR 0008)

| Mode | R@1 | R@3 | R@5 | MRR |
|---|---|---|---|---|
| Dense | 0.388 | 0.834 | 0.951 | 0.623 |
| Sparse | 0.594 | 0.837 | 0.880 | 0.718 |
| **Hybrid** | 0.560 | **0.935** | **0.982** | **0.744** |

Hybrid R@5 = 0.982 on test (dev 0.964), so the judge almost always sees the evidence.

### Ablation (NDCG@10 / stuffers@5)

| Variant | Dev (run 3) | Test (run 5) | Verdicts changed (dev / test) |
|---|---|---|---|
| full | 0.998 / 0 | 0.915 / 0 | |
| no_listed_only | 0.986 / **0.333** | 0.914 / **0.333** | 20 / 17 |
| no_equivalence | 0.998 / 0 | 0.920 / 0 | 1 / 5 |
| equal_weights | 0.988 / 0 | 0.907 / **0.333** | |
| by_upper | 0.984 / 0 | 0.800 / 0 | |
| core_gate | 0.997 / 0 | 0.921 / 0 | |

- **The listed-only rule matters.** Without it, a keyword stuffer returns to a top 5 on both splits.
  It is the rule that stops keyword stuffing.
- **The 3/1 weights matter.** With equal weights, a stuffer returns to a top 5 on test.
- **Ranking by score_upper is clearly worse** (0.800 on test). Unknown must not be treated as met
  for ranking. It stays visible as the upper bound only.
- **no_equivalence and core_gate are slightly better on test** (+0.005 and +0.006). These
  differences are small, one or two swaps, and they were not visible on dev. Following the protocol,
  nothing changes after test. They are noted as candidates for a future dataset with more CVs.

### Error analysis on test

By hard case (verdict agreement / ranking inversions):
- **contradiction:** 0.724 / 6. This is the lowest agreement. The matcher reads dates as evidence
  (`not_met`) where the labels left `unknown` (15 required items).
- **non_traditional:** 0.851 / 20. This has the most inversions. For example, C025 is a strong data
  analyst (label 3, J3) with a non-traditional path. It is ranked 4th because two required items
  are unknown (stakeholder communication, degree): the evidence was not recognised.
- **keyword_stuffing:** 0.934 / 0. The stuffers are handled.
- **synonym:** 0.868 / 6.

The pattern behind most ranking errors is **met → unknown on a strong candidate**: a quote not found
in the CV, or a required item judged listed-only. This lowers the score of a good fit. Leniency
(unknown → met) mostly falls on weak candidates, so it changes the explanations more than the
ranking.

## Limitations

- **Small dataset.** 20 dev and 30 test CVs, 3 jobs. One swap changes NDCG@10 by about 0.01, so
  small differences between variants are noise.
- **Labels.** The labels are Claude's, following the rubric (ADR 0002). Agreement measures
  consistency with them, not correctness.
- **Determinism.** Ollama is not fully deterministic. A rerun can change a few verdicts.
- **Test reuse.** Test is now used. Any further change needs new held-out data to be measured
  honestly.

## Consequences

- The pipeline stays as in ADR 0009 (`match-v1`, `score-v1`).
- No reranker or extra framework is added. Nothing in the ablation called for one (brief §3).
- Phase 12 (n8n) uses this frozen matcher.
