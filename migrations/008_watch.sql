-- Module C: the weekly watch. Steps are recorded per ISO week so a rerun resumes; each
-- source keeps a watermark that advances only after a successful poll.
CREATE TABLE IF NOT EXISTS watch_run (
    week text PRIMARY KEY CHECK (week ~ '^\d{4}-W\d{2}$'),
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    digest_path text
);
CREATE TABLE IF NOT EXISTS watch_step (
    week text NOT NULL REFERENCES watch_run(week),
    step text NOT NULL,
    status text NOT NULL CHECK (status IN ('done', 'failed')),
    finished_at timestamptz NOT NULL DEFAULT now(),
    result jsonb,
    error text,
    PRIMARY KEY (week, step)
);
CREATE TABLE IF NOT EXISTS watch_watermark (
    source text PRIMARY KEY,
    polled_through timestamptz NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- Normalized tracked fields of each distinct registry record version.
CREATE TABLE IF NOT EXISTS trial_version (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    trial_id text NOT NULL,
    content_hash text NOT NULL,
    fields jsonb NOT NULL,
    last_update_posted text,
    observed_at timestamptz NOT NULL DEFAULT now(),
    observed_week text NOT NULL,
    -- Updated on every observation, so a record that returns to an earlier version
    -- (A, B, A) is compared with what the registry showed last, not with the newest row.
    last_observed_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (trial_id, content_hash)
);
CREATE INDEX IF NOT EXISTS trial_version_latest ON trial_version (trial_id, last_observed_at DESC);

-- Typed differences between consecutive versions; each cites its field and both versions.
CREATE TABLE IF NOT EXISTS trial_change (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    trial_id text NOT NULL,
    from_version bigint NOT NULL REFERENCES trial_version(id),
    to_version bigint NOT NULL REFERENCES trial_version(id),
    change_type text NOT NULL,
    field text NOT NULL,
    locator text NOT NULL,
    old_value jsonb,
    new_value jsonb,
    detail jsonb NOT NULL,
    detected_week text NOT NULL,
    UNIQUE (from_version, to_version, change_type, field, locator)
);
CREATE INDEX IF NOT EXISTS trial_change_week ON trial_change (detected_week);

CREATE TABLE IF NOT EXISTS materiality_event (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    week text NOT NULL,
    rule_id text NOT NULL,
    subject text NOT NULL,
    question text NOT NULL,
    facts jsonb NOT NULL,
    status text NOT NULL CHECK (
        status IN ('pending', 'escalated', 'escalation_failed', 'skipped_budget',
                   'skipped_disabled')
    ),
    escalation_run_id text,
    escalation_stop_reason text,
    escalation_cost_usd double precision,
    escalation_report_path text,
    UNIQUE (week, rule_id, subject)
);
