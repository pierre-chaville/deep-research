-- The weekly watch runs once per disease (a profile ID). Everything stored before this
-- migration was the Rett syndrome watch. The default is dropped at once, so every later
-- write must name its disease.
--
-- Trial versions are kept per disease even when two diseases track the same trial: with a
-- shared history, the first watch to see a change would hide it from the other.
-- trial_change has no column of its own: a change belongs to the disease of its versions.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_attribute
        WHERE attrelid = 'watch_run'::regclass AND attname = 'disease' AND NOT attisdropped
    ) THEN
        ALTER TABLE watch_run ADD COLUMN disease text NOT NULL DEFAULT 'rett';
        ALTER TABLE watch_step ADD COLUMN disease text NOT NULL DEFAULT 'rett';
        ALTER TABLE watch_watermark ADD COLUMN disease text NOT NULL DEFAULT 'rett';
        ALTER TABLE trial_version ADD COLUMN disease text NOT NULL DEFAULT 'rett';
        ALTER TABLE materiality_event ADD COLUMN disease text NOT NULL DEFAULT 'rett';

        ALTER TABLE watch_step DROP CONSTRAINT watch_step_week_fkey;
        ALTER TABLE watch_step DROP CONSTRAINT watch_step_pkey;
        ALTER TABLE watch_run DROP CONSTRAINT watch_run_pkey;
        ALTER TABLE watch_watermark DROP CONSTRAINT watch_watermark_pkey;
        ALTER TABLE trial_version DROP CONSTRAINT trial_version_trial_id_content_hash_key;
        ALTER TABLE materiality_event DROP CONSTRAINT materiality_event_week_rule_id_subject_key;

        ALTER TABLE watch_run ADD PRIMARY KEY (disease, week);
        ALTER TABLE watch_step ADD PRIMARY KEY (disease, week, step);
        ALTER TABLE watch_step ADD FOREIGN KEY (disease, week) REFERENCES watch_run (disease, week);
        ALTER TABLE watch_watermark ADD PRIMARY KEY (disease, source);
        ALTER TABLE trial_version ADD UNIQUE (disease, trial_id, content_hash);
        ALTER TABLE materiality_event ADD UNIQUE (disease, week, rule_id, subject);

        ALTER TABLE watch_run ALTER COLUMN disease DROP DEFAULT;
        ALTER TABLE watch_step ALTER COLUMN disease DROP DEFAULT;
        ALTER TABLE watch_watermark ALTER COLUMN disease DROP DEFAULT;
        ALTER TABLE trial_version ALTER COLUMN disease DROP DEFAULT;
        ALTER TABLE materiality_event ALTER COLUMN disease DROP DEFAULT;
    END IF;
END
$$;
