-- Pages from research organizations (RSRT, IRSF). Organization communications, kept apart
-- from studies and evidence passages. A changed page adds a version; an unchanged one is a no-op.
CREATE TABLE IF NOT EXISTS org_update (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source text NOT NULL,
    external_id text NOT NULL,
    kind text NOT NULL,
    url text NOT NULL,
    title text NOT NULL,
    published_at timestamptz,
    modified_at timestamptz,
    categories jsonb NOT NULL,
    text text,
    content_hash text NOT NULL,
    observed_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source, external_id, content_hash)
);
