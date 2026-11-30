-- 0001: initial schema (Phase 4). See docs/PROJECT_BRIEF.md §5 and §7.
-- Names are not schema-qualified, so the same file runs in a throwaway test schema.
-- The `vector` extension is installed in `public` by infra/postgres/init/01-init.sh.

-- Candidates hold no identity (name, email): in v1 it stays only in the original file.
CREATE TABLE candidates (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- One row per received file. The hash makes ingestion idempotent (dedup).
-- Only the redacted text (protected attributes stripped) is stored: it is what the LLM sees
-- and what evidence quotes are verified against.
CREATE TABLE documents (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    candidate_id   bigint REFERENCES candidates (id) ON DELETE SET NULL,
    sha256         text NOT NULL UNIQUE CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    source         text NOT NULL CHECK (source IN ('gmail', 'benchmark', 'manual')),
    source_ref     text,                 -- e.g. Gmail message id, or C001 for the benchmark
    filename       text NOT NULL,
    mime_type      text NOT NULL,
    storage_path   text NOT NULL,
    status         text NOT NULL DEFAULT 'received'
                   CHECK (status IN ('received', 'extracted', 'profiled', 'failed')),
    error          text,
    redacted_text  text,
    page_offsets   integer[],            -- character offset where each page starts
    received_at    timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    CHECK (status <> 'failed' OR error IS NOT NULL),
    CHECK (status NOT IN ('extracted', 'profiled') OR redacted_text IS NOT NULL)
);
CREATE INDEX documents_candidate_idx ON documents (candidate_id);
CREATE INDEX documents_status_idx ON documents (status);

-- Validated extraction output. Several versions per candidate, to compare models/prompts.
CREATE TABLE candidate_profiles (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    candidate_id    bigint NOT NULL REFERENCES candidates (id) ON DELETE CASCADE,
    document_id     bigint NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    profile         jsonb NOT NULL,
    model           text NOT NULL,
    prompt_version  text NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX candidate_profiles_candidate_idx ON candidate_profiles (candidate_id, created_at DESC);

-- Section-aware chunks of the redacted text, for hybrid retrieval of evidence.
-- 1024 dimensions fits both bge-m3 and qwen3-embedding:0.6b (brief Q7).
CREATE TABLE cv_chunks (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id      bigint NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    ord              integer NOT NULL CHECK (ord >= 0),
    section          text,
    page             integer CHECK (page >= 1),
    char_start       integer NOT NULL,
    char_end         integer NOT NULL,
    text             text NOT NULL,
    embedding        vector(1024),
    embedding_model  text,
    tsv              tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED,
    UNIQUE (document_id, ord),
    CHECK (0 <= char_start AND char_start < char_end),
    CHECK ((embedding IS NULL) = (embedding_model IS NULL))
);
CREATE INDEX cv_chunks_embedding_idx ON cv_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX cv_chunks_tsv_idx ON cv_chunks USING gin (tsv);

CREATE TABLE jobs (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    external_ref  text UNIQUE,           -- e.g. J1 for the benchmark
    title         text NOT NULL,
    description   text NOT NULL,
    status        text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- No weight column: weights live in config (brief §5) and are recorded per match run.
CREATE TABLE job_requirements (
    id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id    bigint NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    ord       integer NOT NULL CHECK (ord >= 0),
    kind      text NOT NULL CHECK (kind IN ('required', 'preferred')),
    category  text,
    text      text NOT NULL,
    UNIQUE (job_id, ord)
);

-- One scoring run: the exact config, weights and models, so every result is reproducible.
CREATE TABLE match_runs (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    config          jsonb NOT NULL,
    config_version  text NOT NULL,
    llm_model       text,
    embed_model     text,
    git_sha         text,
    created_at      timestamptz NOT NULL DEFAULT now()
);

-- The score is computed in code from config weights, never by the LLM.
CREATE TABLE match_results (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id        bigint NOT NULL REFERENCES match_runs (id) ON DELETE CASCADE,
    job_id        bigint NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    candidate_id  bigint NOT NULL REFERENCES candidates (id) ON DELETE CASCADE,
    score         double precision NOT NULL CHECK (score >= 0),
    n_met         integer NOT NULL CHECK (n_met >= 0),
    n_not_met     integer NOT NULL CHECK (n_not_met >= 0),
    n_unknown     integer NOT NULL CHECK (n_unknown >= 0),
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, job_id, candidate_id)
);
CREATE INDEX match_results_ranking_idx ON match_results (run_id, job_id, score DESC);

-- Three-state verdicts. `met` must quote the CV; `unknown` is never collapsed into `not_met`.
CREATE TABLE requirement_verdicts (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    match_result_id  bigint NOT NULL REFERENCES match_results (id) ON DELETE CASCADE,
    requirement_id   bigint NOT NULL REFERENCES job_requirements (id) ON DELETE CASCADE,
    verdict          text NOT NULL CHECK (verdict IN ('met', 'not_met', 'unknown')),
    quote            text,
    chunk_id         bigint REFERENCES cv_chunks (id) ON DELETE SET NULL,
    quote_start      integer,            -- offset in documents.redacted_text
    quote_end        integer,
    verified         boolean NOT NULL DEFAULT false,
    rationale        text,
    UNIQUE (match_result_id, requirement_id),
    -- IS NOT NULL is needed: a CHECK that evaluates to NULL passes.
    CHECK (verdict <> 'met' OR (quote IS NOT NULL AND length(btrim(quote)) > 0)),
    CHECK (NOT verified OR quote IS NOT NULL),
    CHECK ((quote_start IS NULL) = (quote_end IS NULL)),
    CHECK (quote_start IS NULL OR (0 <= quote_start AND quote_start < quote_end))
);
CREATE INDEX requirement_verdicts_requirement_idx ON requirement_verdicts (requirement_id);

CREATE TABLE eval_runs (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    match_run_id  bigint REFERENCES match_runs (id) ON DELETE SET NULL,
    dataset_tag   text NOT NULL,         -- e.g. dataset-v1
    split         text NOT NULL CHECK (split IN ('dev', 'test', 'all')),
    metrics       jsonb NOT NULL,
    notes         text,
    created_at    timestamptz NOT NULL DEFAULT now()
);
