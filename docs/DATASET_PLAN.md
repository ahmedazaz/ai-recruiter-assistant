# Benchmark Dataset Plan (Phase 3)

This is the **aggregate** design of the synthetic benchmark. The per-CV assignment (which CV is which
case) lives in `eval/gold/assignment.csv` and is hidden from the primary reviewer until blind
labelling is finished.

Regenerate the assignment deterministically with:

```bash
uv run --no-project --python 3.12 datagen/make_assignment.py
```

## Jobs

| ID | Role | Overlaps with |
|---|---|---|
| J1 | ML Engineer (LLM / RAG) | J2 on Python, Docker and APIs. J3 on Python |
| J2 | Backend Engineer (Python / FastAPI) | J1 on Python and Docker. J3 on SQL |
| J3 | Data Analyst | J1 on Python. J2 on SQL |

The overlap is intentional. It creates hard negatives: candidates who share vocabulary with a role
but fit a different one.

## Composition: 50 CVs

| Case | Count | Purpose |
|---|---|---|
| Ordinary (strong / good / weak per job) | 26 | Baseline behaviour |
| Synonym: the skill is described in different words | 5 | Semantic understanding (BM25 should miss these) |
| Keyword stuffing: a long skills list with no supporting evidence | 4 | "Similarity is not proof" |
| Missing info: the skill is implied but never named | 4 | `unknown` verdict handling |
| Contradiction: claimed years conflict with the dates | 3 | Evidence verification |
| Non-traditional path (junior with strong projects, academic, bootcamp, career change) | 4 | Fair treatment of atypical profiles |
| Irrelevant to every job (one uses Python incidentally) | 4 | Clear negatives and one hard negative |

Intended level by target job (before human labelling):

| | strong | good | weak |
|---|---|---|---|
| J1 | 5 | 7 | 5 |
| J2 | 5 | 7 | 4 |
| J3 | 3 | 6 | 4 |

Plus 4 CVs that are relevant to no job. Every CV is labelled against **all three** jobs (150 pairs).

## Formats

| Format | Count |
|---|---|
| PDF, single column | 15 |
| PDF, two columns | 12 |
| PDF, table-based | 8 |
| DOCX, single column | 10 |
| DOCX, table-based | 5 |

## Split

| | Dev | Test |
|---|---|---|
| CVs | 20 | 30 |
| Female / male personas | 10 / 10 | 15 / 15 |

Every hard-case type appears in both splits. The dev split is used for all tuning, and the test
split is scored once at the end.

## Personas and fairness

- All personas are fictional, with diverse names and fake contacts (`@example.com`, fictional
  phone numbers). The fake contacts let us test PII stripping in Phase 5.
- Gender alternates across split, level and job. The largest female/male gap is 0 per split and
  2 per level or per (job, level), so gender does not correlate with candidate quality.

## Bias safeguards (brief Q10)

1. Human blind labels are the ground truth. The generator's intended levels are used only for
   disagreement analysis.
2. At least 40% of CVs paraphrase the job-description vocabulary instead of copying it.
3. The dataset is frozen as git tag `dataset-v1` before any matching code exists. Later fixes are
   logged in a changelog.
4. A dev/test split guards against overfitting prompts and weights.

## Job descriptions and gold requirements

| Job | File | Required | Preferred |
|---|---|---|---|
| J1 | [data/jobs/J1_ml_engineer.md](../data/jobs/J1_ml_engineer.md) | 8 | 5 |
| J2 | [data/jobs/J2_backend_engineer.md](../data/jobs/J2_backend_engineer.md) | 7 | 6 |
| J3 | [data/jobs/J3_data_analyst.md](../data/jobs/J3_data_analyst.md) | 7 | 5 |

Gold requirements live in `eval/gold/job_requirements/J*.json`. Each item has a `type`
(required/preferred), a `category`, a verbatim `jd_quote`, `any_of` alternatives (e.g. Power BI
**or** Tableau) and, for experience items, `min_years`. Validate them with:

```bash
uv run --no-project --python 3.12 datagen/check_jobs.py
```

The validator checks that every quote appears verbatim in the job description and that every
bullet is covered. It caught all 7 kinds of deliberately injected error.

## Remaining Phase 3 steps

1. ~~Job descriptions and gold requirements.~~ ✅
2. ~~Labelling rubric.~~ ✅ See [eval/labels/RUBRIC.md](../eval/labels/RUBRIC.md).
3. 50 hidden specs, then the CV text.
4. Rendering to PDF/DOCX, plus checks that every CV matches its spec.
5. Labelling tool.
6. Blind labelling (primary reviewer: all 150 pairs; second reviewer: 30 pairs).
7. Freeze as `dataset-v1`.
