-- Index of raw responses archived on disk (see gene_research/archive.py). Bodies stay on disk.
CREATE TABLE IF NOT EXISTS raw_response (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request_key text NOT NULL,
    body_sha256 text NOT NULL,
    source text NOT NULL,
    url text NOT NULL,
    params jsonb NOT NULL,
    status integer NOT NULL,
    content_type text,
    fetched_at timestamptz NOT NULL,
    bytes bigint NOT NULL,
    body_path text NOT NULL,
    UNIQUE (request_key, body_sha256)
);

-- Trial identifiers are split by registry: ClinicalTrials.gov (nct) and CTIS (euct).
UPDATE study_identifier SET scheme = 'nct'
WHERE scheme = 'trial' AND identifier ~ '^nct[0-9]{8}$';
UPDATE study_identifier SET scheme = 'euct' WHERE scheme = 'trial';

-- Snapshots used the record URL as external_id; store the source's native identifier.
UPDATE source_snapshot SET external_id = payload->>'pmid'
WHERE source = 'PubMed' AND external_id = url AND payload->>'pmid' IS NOT NULL;
UPDATE source_snapshot SET external_id = payload->>'trial_id'
WHERE source = 'ClinicalTrials.gov' AND external_id = url AND payload->>'trial_id' IS NOT NULL;
UPDATE source_snapshot
SET external_id = substring(url FROM '^https://europepmc\.org/article/(.+)$')
WHERE source = 'Europe PMC' AND external_id = url
  AND url ~ '^https://europepmc\.org/article/.+$';

-- Citation edges keyed by identifiers, so cited works need not be saved studies yet.
-- Each endpoint uses WorkRef.key(); join on study_identifier to resolve saved studies.
CREATE TABLE IF NOT EXISTS citation_edge (
    citing_scheme text NOT NULL,
    citing_id text NOT NULL,
    cited_scheme text NOT NULL,
    cited_id text NOT NULL,
    source text NOT NULL,
    citing jsonb NOT NULL,
    cited jsonb NOT NULL,
    first_observed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (citing_scheme, citing_id, cited_scheme, cited_id, source)
);
CREATE INDEX IF NOT EXISTS citation_edge_cited ON citation_edge (cited_scheme, cited_id);
