# ADR 0007: Job description analysis, split in code and classified by the LLM

- **Status:** Accepted
- **Date:** 2026-12-04
- **Phase:** 8
- **Changes:** brief §7 (`job_requirements`), migration `0002_requirement_details.sql`

## Context

Matching (Phase 10) gives each requirement of a job its own verdict: met, not_met or unknown. It
therefore needs each job as a list of separate requirements. For each one it needs:
- whether it is required or preferred;
- what kind of requirement it is;
- the minimum years of experience, if any;
- the terms it names.

## Decisions

### 1. Code splits, the LLM classifies
`src/recruiter/jobs.py`:
1. **Split (code).** The job description (Markdown) is read by its `##` headings.
   - Bullets under a required heading (Requirements, Qualifications, Must have, ...) become
     `required`.
   - Bullets under a preferred heading (Nice to have, Preferred, Bonus, ...) become `preferred`.
   - Responsibilities and the other sections are not requirements.
   - Each bullet is one requirement, and its text is stored verbatim, so it is its own quote.
2. **Classify (LLM, one small call per bullet).** The model gives:
   - `category`: one of skill, experience, education, certification, language, domain, soft_skill;
   - `min_years`;
   - `terms`: what the bullet names.
3. **Verify (code).**
   - `min_years` must be a number written in the bullet.
   - Each term must be written in the bullet.
   - Anything else is dropped and counted. Duplicate terms are merged.

Required versus preferred decides how a requirement is weighted, so it is decided by code, never
guessed by the model. A description without a recognised requirements heading raises `JobError`.
It is not analysed, and a person has to look at it.

*Alternatives:*
- **The LLM reads the whole description and returns the list.** It can merge two bullets, split
  one, invent a requirement, or put a requirement under the wrong kind.
- **Rules only.** They cannot assign categories or pick out terms reliably.

### 2. No synonyms at this stage
Terms are only what the bullet says. For example, "CI/CD pipelines" is kept as written, and "GitHub
Actions" is not added. Related wording is found by the retriever (embeddings plus full text, Phase 9)
and judged by the matcher (Phase 10). Invented synonyms would be unverifiable claims about the job.

### 3. Storage
Migration `0002` adds the following columns to `job_requirements`:
- `min_years`;
- `terms text[]`;
- `model` and `prompt_version`;
- a CHECK on `category`.

`text` stays the verbatim bullet. Weights stay in config (Phase 10). Re-analysis needs
`--reprocess`. It is refused when the job already has match results, because deleting its
requirements would cascade to their verdicts.

### 4. Evaluation
`eval/jd_eval.py` compares the analysis with `eval/gold/job_requirements/`, matching requirements
by quote. It writes nothing to the database.

## Results

qwen3:4b-instruct, prompt `jd-v1`, 3 jobs:

| Metric | Value |
|---|---|
| Requirements found / gold | 38 / 38 |
| Matched by quote | 1.000 |
| Kind accuracy (required / preferred) | 1.000 |
| Category accuracy | 1.000 |
| min_years accuracy | 1.000 |
| Term recall, gold terms written in the bullet | 0.952 |
| Retries | 0 |
| Total time | 48 s |

The three missed terms are "RAG" (written in brackets after its long form), "automated tests" and
"API security". All three are phrases that retrieval will still match through the full bullet
text. There are 55 gold `any_of` terms that are not written in the bullets, such as
"GitHub Actions", "MySQL" and "LoRA". They are synonyms and out of scope here by design (decision 2).

## Limitations

- There are only 3 job descriptions. They follow one template and were written by the same model
  family that wrote the gold, so these numbers are optimistic. The prompt was not tuned on them
  (`jd-v1` is the first version).
- Jobs are shared by all CVs, so they have no dev and test split.
- A real job description with other headings, or with requirements written as prose, will hit
  `JobError` and need a person, or a new heading in the lists.

## Consequences

- Phase 9 retrieves evidence per requirement using its text and terms.
- Phase 10 weights requirements by `kind` and `category` from config, and checks `min_years`
  against the computed experience years from Phase 7.
