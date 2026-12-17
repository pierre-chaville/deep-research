CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS study (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    metadata jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS study_identifier (
    scheme text NOT NULL,
    identifier text NOT NULL,
    study_id bigint NOT NULL REFERENCES study(id),
    PRIMARY KEY (scheme, identifier)
);
CREATE TABLE IF NOT EXISTS source_snapshot (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    study_id bigint NOT NULL REFERENCES study(id),
    source text NOT NULL,
    external_id text NOT NULL,
    url text NOT NULL,
    observed_at timestamptz NOT NULL DEFAULT now(),
    content_hash text NOT NULL,
    payload jsonb NOT NULL,
    UNIQUE (source, external_id, content_hash)
);
CREATE TABLE IF NOT EXISTS evidence_passage (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    snapshot_id bigint NOT NULL REFERENCES source_snapshot(id),
    locator text NOT NULL,
    passage text NOT NULL,
    search_terms tsvector GENERATED ALWAYS AS (to_tsvector('english', passage)) STORED
);
CREATE INDEX IF NOT EXISTS evidence_passage_terms ON evidence_passage USING gin (search_terms);
CREATE TABLE IF NOT EXISTS passage_embedding (
    passage_id bigint NOT NULL REFERENCES evidence_passage(id),
    model text NOT NULL,
    embedding vector NOT NULL,
    PRIMARY KEY (passage_id, model)
);
CREATE TABLE IF NOT EXISTS citation (
    citing_study_id bigint NOT NULL REFERENCES study(id),
    cited_study_id bigint NOT NULL REFERENCES study(id),
    snapshot_id bigint NOT NULL REFERENCES source_snapshot(id),
    PRIMARY KEY (citing_study_id, cited_study_id, snapshot_id)
);
