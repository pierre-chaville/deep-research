CREATE TABLE IF NOT EXISTS study_extraction (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    snapshot_id bigint NOT NULL REFERENCES source_snapshot(id),
    model text NOT NULL,
    prompt_version text NOT NULL,
    extracted_at timestamptz NOT NULL DEFAULT now(),
    passages jsonb NOT NULL,
    result jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS study_extraction_snapshot ON study_extraction (snapshot_id);

