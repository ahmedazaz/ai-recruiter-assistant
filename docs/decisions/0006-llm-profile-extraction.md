# ADR 0006: LLM profile extraction with verified quotes

- **Status:** Accepted
- **Date:** 2026-12-04
- **Phase:** 7
- **Changes:** brief Q8

## Context

Matching (Phase 10) needs a structured profile per CV: roles, education, certifications, languages
and skills. Every item must point to CV text, so that it can be checked and explained (brief §5). The
model is local (qwen3:4b-instruct on Ollama, brief Q8) and only ever sees redacted text (ADR 0004).

## Decisions

### 1. Client
`src/recruiter/llm.py` calls Ollama's `/api/chat` with the standard library only. The output is
constrained with a JSON-schema `format`.
- Settings: temperature 0, seed 42, `think: false`, `num_ctx` 8192.
- `num_predict` 2048 caps the output, so a model that loops cannot fill the context. A capped answer
  is flagged as `truncated`.
- When the code runs on the host, `host.docker.internal` from `.env` is swapped for `127.0.0.1`.

*Alternatives:*
- The `ollama` Python package: an extra dependency for one HTTP call.
- LangChain or Instructor: heavy, and they hide the prompt and the retry.

### 2. Two kinds of call
- **Facts:** one call on the whole CV. It returns experience, education, certifications and
  languages.
- **Skills:** one call per CV section. Sections are found from the headings.

Asking for all skills of a long CV in one call failed. On two-column layouts the model stopped at
the skills list and missed skills that appear only in experience bullets.

### 3. Pydantic schemas with every field required
`extra="forbid"`, and every field is required. When fields were optional, the constrained decoder
often skipped whole sections, such as education or languages. A missing value is an empty list or
`null`, never an invented value.

### 4. The code decides, the LLM only copies
Each item carries a `quote` of at most 600 characters. The code then checks and derives:
- **Quote verification:** the quote is checked against the CV text after normalising dashes, quotes,
  bullets and whitespace. An item whose quote is not in the CV is **dropped** and counted. A quote
  cut at the length limit is accepted when the cut part still matches.
- **Dates:** the model copies the date text of a role. The code parses it (month names, `MM/YYYY`,
  `YYYY-MM`, `YYYY`, present). Date text that is not in the CV gives unknown dates.
- **Education year:** taken from the quote. The model wrote wrong years.
- **Skill context:** for example work experience, skills list or project, taken from the section
  heading where the quote sits. The model's own label was unreliable.
- **Total experience:** computed in code. Months are counted inclusively, overlapping roles count
  once, and internships count at half. The reference date is `--as-of`, and the benchmark uses
  2026-11.

### 5. Retry and failure
An invalid answer gets **one** retry. The retry message lists the validation errors only, never CV
text or the invalid values. A truncated answer is explained as such. Two invalid answers mark the
document `failed` with an error message. A document whose redaction found no name (no `[NAME]`) is
**not sent** to the LLM. It is set to `needs_review`, because unredacted personal data may be in it.

### 6. Storage
`src/recruiter/extract_profiles.py` writes `candidate_profiles` (profile JSON, model,
`prompt_version`) and sets the document to `profiled`. The profile also stores the counts of kept
and dropped items.

### 7. Evaluation
`eval/extraction_eval.py` runs on the dev split by default and writes nothing to the database. It
compares the extraction with the hidden truth in `eval/gold/cv_specs/`:
- validity
- hallucination rate (dropped items / all items)
- evidence coverage, matched by text position, so a skill counts as covered even if named
  differently
- context accuracy
- experience years error
- education level
- time per CV

## Results

Dev split (20 CVs), qwen3:4b-instruct:

| Metric | extract-v4 | extract-v6 |
|---|---|---|
| Valid on first try | 0.95 | **1.00** |
| Valid after retry | 1.00 | 1.00 |
| Evidence coverage | 0.782 | **0.984** |
| Coverage, paraphrased skills | 0.500 | **0.929** |
| Hallucination rate (all caught and dropped) | 0.002 | 0.030 |
| Context accuracy | 0.99 | 0.984 |
| Experience years MAE | 0.05 | **0.00** |
| Education level accuracy | 1.00 | 1.00 |
| Seconds per CV, mean / max | 49 / 238 | 75 / 143 |

The v4 → v6 changes were per-section skills, required fields, dates parsed in code, the year taken
from the quote, and context taken from the heading. The hallucination rate went up because more
calls produce more candidate items. Every one of them failed quote verification and was dropped, so
no unverified item reaches a profile.

**Full run, 50 benchmark CVs:** 50 profiled, 0 failed, 0 needs_review, and no retries. It took 39
minutes, with a mean of 47 s per CV and a maximum of 106 s (a CV with 75 skills).

## qwen3:8b is deferred

Brief Q8 planned a comparison with qwen3:8b. It was not run.
- With 4b, the metrics that matter for matching are at or near their ceiling: valid output, evidence
  coverage, years and education.
- The remaining errors are caught by code (quote verification), not by a bigger model.
- 8b would need a 5.2 GB download and about twice the time per CV on a 16 GB machine.

The model name stays in `.env`. The same harness can compare 8b if a later phase shows an
extraction error that the code cannot catch.

## Limitations

- The data are synthetic and the dev set is small (20 CVs, about 125 truth skills). The test split
  is not used here.
- The prompts were tuned on dev, so the dev numbers are optimistic.
- Ollama is not fully deterministic, even at temperature 0 with a fixed seed.
- Quote verification proves that the text exists in the CV, not that the item is interpreted
  correctly. For example, a skill can be quoted from a sentence that negates it.
- The time per CV depends on the machine load. It was 75 s mean on dev and 47 s in the full run.

## Consequences

- Phase 10 matching reads `candidate_profiles` and can trust that every quote exists in the CV.
- A prompt change bumps `PROMPT_VERSION`, and `--reprocess` re-extracts the documents.
