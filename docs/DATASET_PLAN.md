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

## CV files

| File | Visible to | Content |
|---|---|---|
| `datagen/cv_src/Cxxx.yaml` | Generator only | Structured CV content (sections, dated roles with `employment_type`). It is rendered to PDF/DOCX |
| `data/cvs/Cxxx.pdf` / `.docx` | System, reviewers | The rendered CV, the only thing the system reads |
| `eval/gold/cv_specs/Cxxx.yaml` | Evaluation only | Hidden truth: assignment, true experience years, skills with evidence strength (`explicit` / `paraphrased` / `listed_only`) and a verbatim quote at an exact path, per-requirement verdicts for the target job, intended labels, forbidden terms |

Extraction gold for a CV = every item in its skills section ∪ the skills in `truth.skills`.
Evidence strengths: `explicit`, `paraphrased`, `listed_only` (skills list only) and `coursework`
(education details only).

Validate every CV against its spec with:

```bash
uv run datagen/check_cvs.py
```

The checker verifies the quotes and paths, recomputes the years from the dates (internships count
at half), checks forbidden terms, enforces hard-case invariants, and confirms that each intended
label agrees with the rubric applied to the verdicts. It caught all 12 kinds of deliberately
injected error.

A full run (no arguments) also runs **dataset-level checks**: every planned CV has a spec and a
source, names, emails and phones are unique, and the paraphrase share meets the brief Q10 target.

**Paraphrase share (measured, not claimed):** a CV counts if at least one *skill* requirement of its
target job is evidenced by a quote that contains none of that requirement's gold `any_of` terms.
Degrees and company names are excluded because they are ordinary wording. Result: **30/50 CVs (60%)**,
against a target of ≥ 40%. All five synonym CVs carry 2–6 such paraphrased requirements each.

### Final composition (generator's intended labels)

These are used only for disagreement analysis. Human labels are the ground truth.

| | 0 | 1 | 2 | 3 |
|---|---|---|---|---|
| J1 | 33 | 5 | 7 | 5 |
| J2 | 25 | 13 | 7 | 5 |
| J3 | 33 | 8 | 6 | 3 |

## Rendering

```bash
uv run datagen/render.py         # YAML -> data/cvs/Cxxx.pdf|docx + data/MANIFEST.csv
uv run datagen/check_render.py   # read the files back and verify them
```

| Layout | Library | Notes |
|---|---|---|
| `pdf_single_column` | reportlab | Plain top-to-bottom CV |
| `pdf_two_column` | reportlab | Sidebar (contact, education, skills, personal details) next to the main column. Deliberately harder for text extraction |
| `pdf_table` | reportlab | Dates, roles and skills in table cells |
| `docx_single_column` | python-docx | Headings and bullet lists |
| `docx_table` | python-docx | One table: section label · content |

- **Deterministic output:** PDF invariant mode plus fixed DOCX zip timestamps. Re-rendering
  unchanged sources gives byte-identical files.
- **No leakage through metadata:** the title is always "Curriculum Vitae" and the author and
  subject are empty. The checker rejects any other metadata.
- **Font:** Arial TTF from macOS (`/System/Library/Fonts/Supplemental`). It covers every character
  used (e.g. ı, ğ in Turkish names). This makes rendering macOS-only, but the committed files work
  everywhere.
- **Verification (`check_render.py`):** extracts text with pypdf / python-docx, the way the system
  will. It finds the name and all **694** evidence quotes in all 50 files, confirms that rendering
  added no forbidden terms (such as a section heading), and checks the metadata and page count. All
  35 PDFs are one page. A deliberately tampered CV failed the check as expected.

## Remaining Phase 3 steps

1. ~~Job descriptions and gold requirements.~~ ✅
2. ~~Labelling rubric.~~ ✅ See [eval/labels/RUBRIC.md](../eval/labels/RUBRIC.md).
3. ~~50 hidden specs, then the CV text.~~ ✅ All 50 pass `check_cvs.py`, including the dataset checks.
4. ~~Rendering to PDF/DOCX, plus checks that every CV matches its spec.~~ ✅ See [Rendering](#rendering).
5. ~~Labelling tool.~~ ✅ `eval/label_tool.py`, a local stdlib web server. It saves every label
   atomically, resumes where you left off, uses a per-reviewer shuffled order and is blind to
   `eval/gold/`. Covered by `tests/test_label_tool.py` (14 tests, including a blindness test that
   was verified to fail on a simulated leak). The second reviewer's 10 CVs (30 pairs) come from
   `datagen/make_review_queue.py`, which picks one strong, good and weak CV per job plus one
   irrelevant CV, prefers hard cases, and is gender-balanced at 5/5.
6. Calibration round first: 3 practice CVs (P001–P003, 9 pairs) in `eval/labels/calibration/`.
   They are kept outside `data/`, never counted, and labelled with `label_tool.py --practice`. Compare
   with `eval/compare_calibration.py`, then open `KEY.md`, which gives the reference label and the
   deciding rubric rule for each pair. Every quote in the key was checked against the rendered CVs.

   **Round 1 (primary reviewer): 0/9 agreement with the key, labels about 2 points too high on
   average** (kept as `labels_primary_round1.csv`). Diagnosis: the labels were not tied to the
   active job. The tool auto-advanced between job tabs, did not make the active job obvious, and let
   a key press overwrite a saved label. Changes made in response: a coloured "Labelling: CV → job"
   banner, no auto-advance, keyboard limited to unlabelled pairs, and a per-requirement checklist
   with the rubric's suggested label (the same logic as `check_cvs.py`, verified on 46/46 CVs), with
   a note required to deviate from it. Round 2 measures whether this fixed it.
7. Blind labelling (primary reviewer: all 150 pairs; second reviewer: 30 pairs).
8. Freeze as `dataset-v1`.
