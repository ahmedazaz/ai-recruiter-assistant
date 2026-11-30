# ⚠️ Hidden ground truth: do not open before labelling

This folder holds the generator's per-CV plan and specs: target job, intended level, hard-case type.

- **Reviewers:** do not open `assignment.csv` or `cv_specs/` until your blind labels are
  submitted, because seeing them biases the labels. **Exception:** `job_requirements/` is safe to
  read. It only restates the job descriptions and says nothing about any CV.
- **The system under test:** must never read from this folder. Only evaluation code may.

Aggregate design: [docs/DATASET_PLAN.md](../../docs/DATASET_PLAN.md).
