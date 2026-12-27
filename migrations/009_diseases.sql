-- Which disease a study was collected for: the disease of the search, ingestion or watch
-- that stored it. A study can belong to several. This is not a statement of what the study
-- is about; `disease` is a profile ID (config/diseases/<id>.toml).
CREATE TABLE IF NOT EXISTS study_disease (
    study_id bigint NOT NULL REFERENCES study(id),
    disease text NOT NULL CHECK (disease ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
    added_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (study_id, disease)
);
CREATE INDEX IF NOT EXISTS study_disease_disease ON study_disease (disease, study_id);

-- Everything stored before this migration was collected for Rett syndrome. Later writes
-- always add a row, so a rerun finds nothing to tag and never labels another disease's study.
INSERT INTO study_disease (study_id, disease, added_at)
SELECT study.id, 'rett',
       coalesce((SELECT min(observed_at) FROM source_snapshot WHERE study_id = study.id), now())
FROM study
WHERE NOT EXISTS (SELECT 1 FROM study_disease WHERE study_id = study.id);

-- The modality label is renamed, not reclassified: same excerpt, disease-neutral name. In
-- jsonb text, a quoted source passage has escaped quotes, so only the field itself matches.
UPDATE extracted_intervention SET modality = 'gene_reactivation'
WHERE modality = 'mecp2_reactivation';
UPDATE extraction_run
SET result = replace(result::text, '"modality": "mecp2_reactivation"',
                     '"modality": "gene_reactivation"')::jsonb
WHERE result::text LIKE '%"modality": "mecp2_reactivation"%';
