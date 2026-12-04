# ADR 0009: Requirement-level matching, three-state verdicts and scoring in code

- **Status:** Accepted
- **Date:** 2026-12-04
- **Phase:** 10
- **Changes:** migration `0003_match_details.sql`, `config/scoring.toml`, brief §7

## Context

For each candidate and each job, every requirement needs a verdict: met, not_met or unknown. A met
verdict needs a quote that is checked against the CV. The score is computed in code from config
(brief §5). The ranking must beat BM25 on NDCG@10 and keep keyword-stuffing CVs out of the top 5
(ADR 0005).

## Decisions

### 1. Two ways of judging, by requirement type
`src/recruiter/match.py` (prompt `match-v1`):

- **Experience with a minimum number of years.**
  - The LLM sees the candidate's roles from the Phase 7 profile and the retrieved passages. It picks
    the roles whose work is the kind the requirement names.
  - **Code** adds up the years of those roles: overlaps count once and internships count half,
    the same rule as Phase 7.
  - The verdict:
    - `met` when the years reach the minimum;
    - `not_met` when dated relevant roles fall short, because the dates are the evidence;
    - `unknown` when no relevant role is dated.
- **Every other requirement.**
  - The LLM reads the requirement and the top 5 hybrid-retrieved chunks (ADR 0008).
  - It answers with a verdict, a quote and a one-sentence reason.

*Alternative:* one call per CV and job for all requirements. It needs fewer calls, but it is hard
for a 4B model, and one bad answer would spoil the whole job.

### 2. Rules applied in code after the LLM
1. **The quote must be found in the CV.** Whitespace, dash and quote-mark differences are ignored.
   If the quote is not found, the verdict becomes `unknown`. Every stored quote keeps its exact
   character span and chunk.
2. **Listed-only evidence (RUBRIC §2).** A **required** item whose quote sits only in a skills list,
   or in the header headline ("Engineer | Python | FastAPI"), becomes `unknown`. A **preferred**
   item counts as met. The section comes from the chunk, not from the model.
   - The header rule was added after a smoke test. In it, the keyword-stuffing CV C048 had Python
     met from its headline.
3. **`not_met` needs a quote.** Without one, the verdict is `unknown`. Missing evidence is never
   `not_met`.
4. **Equivalent experience (RUBRIC §3.8).** An education requirement that accepts "equivalent
   practical experience" is met when the job's experience requirement is met.
5. **Invalid LLM output.** After one retry, an answer that is still invalid makes that requirement
   `unknown`, with the reason recorded. It does not stop the run.

### 3. Score in code
`config/scoring.toml` (`score-v1`) sets the weights: required 3, preferred 1. The judge reads the
top k = 5 chunks.
- **score:** met weight divided by total weight.
- **score_upper:** the same, with every `unknown` counted as met. It is stored (migration 0003) and
  shown, so unverified requirements stay visible. They are not quietly treated as not met.
- **Ranking:** by score, then by score_upper.

Core items from the rubric are **not** used (decision of 2026-12-04). They come from the same rubric
that produced the labels. They are a candidate for the Phase 11 ablation. Nothing is rejected
automatically: the output is a ranking with evidence for a person to review.

### 4. Storage and runs
- **`match_runs`** keeps:
  - the config, with the prompt version;
  - the LLM model and the embedding model;
  - the git SHA.
- **`match_results`** keeps the score, score_upper and the verdict counts.
- **`requirement_verdicts`** keeps:
  - the verdict, quote and span;
  - the chunk and the evidence section;
  - the verified flag and the rationale.
- **Continuing a run:** `--run-id` continues an interrupted run and skips pairs already matched.

### 5. Evaluation
- **Ranking:** `eval/evaluate.py --ranker matcher [--run-id N]` scores a stored run with the same
  metrics as BM25.
- **Verdicts:** `eval/verdict_eval.py` compares the verdicts with Claude's per-requirement labels.
  In the labels, a preferred item that is not listed counts as unknown.

## Results

Dev split: 20 CVs × 3 jobs = 60 pairs, 760 verdicts, run 3. It took 49 minutes, about 49 s per
pair.

**Ranking**

| Metric (mean over jobs) | BM25 | Matcher |
|---|---|---|
| NDCG@10 | 0.914 | **0.998** |
| ndcg_in_domain@10 | 0.954 | **1.000** |
| NDCG@5 | 0.853 | **1.000** |
| stuffers@5 | 0.667 | **0** |

Both Q5 targets are met on dev. C048, the keyword stuffer, is no longer in any job's top 5.

**Verdicts compared with the labels**

| Metric | Value |
|---|---|
| Agreement | 0.886 |
| Cohen's kappa | 0.739 |
| Met precision / recall | 0.784 / 0.887 |
| Met quotes verified in the CV | 1.000 |

Agreement by category:

| Category | Agreement |
|---|---|
| skill | 0.916 |
| soft_skill | 0.950 |
| education | 0.787 |
| experience | 0.783 |
| domain | 0.775 |

The main error is leniency: label `unknown` but matcher `met`, 54 times. There are three patterns:
1. **A "related field" read too widely**, for example nursing or civil engineering for Computer
   Science.
2. **Roles counted toward an experience requirement that names other work**, for example a data
   analyst role toward "building ML systems".
3. **Inference instead of evidence**, for example "Python services implies REST APIs".

These errors fall on weak candidates, so they do not change the ranking, but they make some
explanations wrong. A stricter prompt was deferred to Phase 11, to avoid tuning on a small dev set.
The other direction, label `met` but matcher `unknown`, happens 24 times. These are mostly
retrieval misses or a quote that was not found.

There are 7 cases of label `unknown` but matcher `not_met`. Most are experience requirements where
the dated relevant roles fall short. This system treats dates as evidence against the requirement.
The labels left those cases unknown.

## Limitations

- On dev, the ranking is at its ceiling (NDCG@10 0.998). The 20 dev CVs cannot separate further
  improvements. The test split, scored once in Phase 11, is the real check.
- The labels are Claude's (ADR 0002). Verdict agreement measures consistency with them, not
  correctness.
- Ollama is not fully deterministic, so a rerun can change a few verdicts.
- Cost: about 13 LLM calls per pair, about 49 s per pair, so about 2 hours for all 150 pairs.

## Consequences

- Phase 11 runs the ablation:
  - BM25, dense, hybrid and the full matcher;
  - core items;
  - a stricter prompt.
  It then scores the test split once.
- The weights and k live in `config/scoring.toml`. A change gets a new `version`.
