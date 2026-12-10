-- Phase 12: a queue of CV submissions from the API (n8n / Gmail), processed by one worker.
-- The table is the queue: a restart loses nothing, because the status is stored here.
CREATE TABLE submissions (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id   bigint NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    job_refs      text[] NOT NULL CHECK (cardinality(job_refs) > 0),
    status        text NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued', 'processing', 'done', 'failed', 'needs_review')),
    error         text,
    match_run_id  bigint REFERENCES match_runs (id) ON DELETE SET NULL,
    attempts      integer NOT NULL DEFAULT 0,
    notified_at   timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    CHECK (status <> 'failed' OR error IS NOT NULL)
);
CREATE INDEX submissions_queue_idx ON submissions (status, id);
