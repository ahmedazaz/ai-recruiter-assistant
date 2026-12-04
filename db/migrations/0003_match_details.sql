-- Phase 10: details the matcher reports (ADR 0009).

-- The score if every `unknown` requirement were met. Shown next to the score, so unverified
-- requirements are visible instead of silently counted as not met.
ALTER TABLE match_results
    ADD COLUMN score_upper double precision CHECK (score_upper IS NULL OR score_upper >= score);

-- Section of the CV the evidence quote comes from (experience, skills, ...). A required item whose
-- only evidence is a skills list is unverified (RUBRIC §2).
ALTER TABLE requirement_verdicts
    ADD COLUMN evidence_section text;
