-- Passages: every text the extractor reads is stored once per snapshot, with a hash.
ALTER TABLE evidence_passage ADD COLUMN IF NOT EXISTS text_sha256 text;
ALTER TABLE evidence_passage ADD COLUMN IF NOT EXISTS url text;
ALTER TABLE evidence_passage ADD COLUMN IF NOT EXISTS section text;
ALTER TABLE evidence_passage ADD COLUMN IF NOT EXISTS quantitative boolean NOT NULL DEFAULT false;
UPDATE evidence_passage SET text_sha256 = encode(sha256(convert_to(passage, 'UTF8')), 'hex')
WHERE text_sha256 IS NULL;
UPDATE evidence_passage AS passage
SET url = snapshot.url,
    section = CASE WHEN passage.locator = 'Brief summary' THEN 'registry_summary'
                   ELSE 'abstract' END
FROM source_snapshot AS snapshot
WHERE snapshot.id = passage.snapshot_id AND passage.url IS NULL;
ALTER TABLE evidence_passage ALTER COLUMN text_sha256 SET NOT NULL;
ALTER TABLE evidence_passage ALTER COLUMN url SET NOT NULL;
ALTER TABLE evidence_passage ALTER COLUMN section SET NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS evidence_passage_identity
    ON evidence_passage (snapshot_id, locator, text_sha256);

-- One row per extraction attempt (accepted or quarantined). The legacy study_extraction
-- table (schema version 1) is kept unchanged and is no longer written.
CREATE TABLE IF NOT EXISTS extraction_run (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    snapshot_id bigint NOT NULL REFERENCES source_snapshot(id),
    status text NOT NULL CHECK (status IN ('accepted', 'quarantined')),
    schema_version integer NOT NULL,
    prompt_version text NOT NULL,
    requested_model text NOT NULL,
    model text,
    source_text_sha256 text NOT NULL,
    passage_ids bigint[] NOT NULL,
    attempts integer NOT NULL,
    input_tokens integer NOT NULL,
    output_tokens integer NOT NULL,
    cost_usd numeric,
    started_at timestamptz NOT NULL,
    finished_at timestamptz NOT NULL DEFAULT now(),
    result jsonb,
    CHECK ((status = 'accepted') = (result IS NOT NULL AND model IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS extraction_run_snapshot ON extraction_run (snapshot_id);
CREATE INDEX IF NOT EXISTS extraction_run_reuse
    ON extraction_run (source_text_sha256, schema_version, prompt_version, requested_model)
    WHERE status = 'accepted';

-- Typed copies of accepted results, for SQL filters and comparison matrices.
CREATE TABLE IF NOT EXISTS extracted_study (
    run_id bigint PRIMARY KEY REFERENCES extraction_run(id),
    study_design text,
    evidence_basis text,
    publication_status text,
    age_group text,
    age_range text,
    sex text,
    mutation text,
    sample_size integer,
    model_strain text,
    limitations text,
    adult_relevance text,
    examined_sections text[] NOT NULL
);
CREATE TABLE IF NOT EXISTS extracted_intervention (
    run_id bigint NOT NULL REFERENCES extraction_run(id),
    ordinal integer NOT NULL,
    name text NOT NULL,
    regimen text,
    modality text,
    PRIMARY KEY (run_id, ordinal)
);
CREATE TABLE IF NOT EXISTS extracted_mechanism (
    run_id bigint NOT NULL REFERENCES extraction_run(id),
    ordinal integer NOT NULL,
    description text NOT NULL,
    PRIMARY KEY (run_id, ordinal)
);
CREATE TABLE IF NOT EXISTS extracted_finding (
    run_id bigint NOT NULL REFERENCES extraction_run(id),
    ordinal integer NOT NULL,
    endpoint text NOT NULL,
    endpoint_domain text,
    result text,
    effect_size text,
    significance text,
    uncertainty text,
    table_locator text,
    PRIMARY KEY (run_id, ordinal)
);
CREATE TABLE IF NOT EXISTS field_evidence (
    run_id bigint NOT NULL REFERENCES extraction_run(id),
    field_path text NOT NULL,
    passage_id bigint REFERENCES evidence_passage(id),
    identifier text NOT NULL,
    url text NOT NULL,
    locator text NOT NULL,
    quote text NOT NULL,
    basis text NOT NULL CHECK (basis IN ('quoted', 'classified', 'structured')),
    verification text CHECK (verification IN ('exact', 'normalized')),
    char_start integer,
    char_end integer,
    PRIMARY KEY (run_id, field_path)
);
CREATE TABLE IF NOT EXISTS extraction_quarantine (
    run_id bigint PRIMARY KEY REFERENCES extraction_run(id),
    reason text NOT NULL,
    raw_output text,
    errors jsonb NOT NULL
);

-- The latest accepted run of each study, whichever snapshot it read.
CREATE OR REPLACE VIEW current_extraction AS
SELECT DISTINCT ON (snapshot.study_id) snapshot.study_id, run.*
FROM extraction_run AS run
JOIN source_snapshot AS snapshot ON snapshot.id = run.snapshot_id
WHERE run.status = 'accepted'
ORDER BY snapshot.study_id, run.finished_at DESC, run.id DESC;
