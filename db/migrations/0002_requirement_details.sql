-- Phase 8: structured details for job requirements (ADR 0007).
-- `text` stays the requirement bullet copied verbatim from the job description, so it is the quote.

ALTER TABLE job_requirements
    ADD COLUMN min_years      integer CHECK (min_years IS NULL OR min_years BETWEEN 0 AND 50),
    ADD COLUMN terms          text[] NOT NULL DEFAULT '{}',
    ADD COLUMN model          text,
    ADD COLUMN prompt_version text;

ALTER TABLE job_requirements
    ADD CONSTRAINT job_requirements_category_check CHECK (
        category IS NULL OR category IN ('skill', 'experience', 'education', 'certification',
                                         'language', 'domain', 'soft_skill'));
