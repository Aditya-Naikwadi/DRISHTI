-- DRISHTI Rescue Request Triage & Prioritization Extension (PostgreSQL 17 + PostGIS)
-- Additive migration extending the isolated 'pilot' schema.

SET search_path TO pilot, public;

ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS submission_channel TEXT NOT NULL DEFAULT 'web';
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS source_language TEXT;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS translated_text TEXT;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS translation_source TEXT;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS additional_needs_json TEXT;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS onset_at TIMESTAMPTZ;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS onset_confidence TEXT NOT NULL DEFAULT 'unknown';
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS accessibility_support TEXT;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS is_verified_group BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS acknowledged_by TEXT REFERENCES users(id);
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS acknowledged_at TIMESTAMPTZ;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS confirmed_priority TEXT CHECK (confirmed_priority IS NULL OR confirmed_priority IN ('critical', 'high', 'medium', 'low'));
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS priority_reason TEXT;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS priority_assessor_id TEXT REFERENCES users(id);
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS priority_reviewed_at TIMESTAMPTZ;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS next_review_at TIMESTAMPTZ;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS waiting_started_at TIMESTAMPTZ;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS reopened_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS second_review_required BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS second_reviewed_by TEXT REFERENCES users(id);
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS second_reviewed_at TIMESTAMPTZ;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS escalated_owner_id TEXT REFERENCES users(id);
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS field_arrived_at TIMESTAMPTZ;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS completed_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_reports_queue_order ON citizen_reports(status, danger_reported DESC, received_at ASC, id ASC);

CREATE TABLE IF NOT EXISTS triage_sla_policies (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    version_tag TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('draft', 'active', 'archived')),
    ack_minutes_json TEXT NOT NULL,
    review_minutes_json TEXT NOT NULL,
    incomplete_case_policy TEXT NOT NULL,
    approved_by TEXT REFERENCES users(id),
    approved_at TIMESTAMPTZ,
    created_by TEXT REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (name, version_tag)
);

CREATE TABLE IF NOT EXISTS report_groups (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    primary_report_id TEXT NOT NULL REFERENCES citizen_reports(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    verified_headcount INTEGER CHECK (verified_headcount IS NULL OR verified_headcount >= 0),
    earliest_credible_at TIMESTAMPTZ NOT NULL,
    strongest_danger_reported BOOLEAN NOT NULL DEFAULT FALSE,
    rationale TEXT NOT NULL,
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL,
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_report_groups_inc ON report_groups(incident_id, created_at DESC);

CREATE TABLE IF NOT EXISTS report_group_members (
    id TEXT PRIMARY KEY,
    group_id TEXT NOT NULL REFERENCES report_groups(id) ON DELETE CASCADE,
    report_id TEXT NOT NULL REFERENCES citizen_reports(id) ON DELETE CASCADE,
    link_status TEXT NOT NULL CHECK (link_status IN ('confirmed', 'split_unmatched', 'rejected_suggestion')),
    rationale TEXT NOT NULL,
    linked_by TEXT NOT NULL REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    UNIQUE (group_id, report_id)
);
CREATE INDEX IF NOT EXISTS idx_rgm_report ON report_group_members(report_id);

CREATE TABLE IF NOT EXISTS report_needs (
    id TEXT PRIMARY KEY,
    report_id TEXT NOT NULL REFERENCES citizen_reports(id) ON DELETE CASCADE,
    need_category TEXT NOT NULL CHECK (need_category IN (
        'evacuation', 'medical_request', 'food', 'water', 'shelter', 'blocked_access', 'other'
    )),
    source TEXT NOT NULL CHECK (source IN ('self_reported', 'human_verified', 'model_suggestion')),
    evidence_span TEXT,
    verified_by TEXT REFERENCES users(id),
    verified_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_report_needs_rep ON report_needs(report_id);

CREATE TABLE IF NOT EXISTS report_revisions (
    id TEXT PRIMARY KEY,
    report_id TEXT NOT NULL REFERENCES citizen_reports(id) ON DELETE CASCADE,
    incident_id TEXT REFERENCES incidents(id) ON DELETE SET NULL,
    revision_num INTEGER NOT NULL,
    change_type TEXT NOT NULL,
    previous_json TEXT NOT NULL,
    next_json TEXT NOT NULL,
    rationale TEXT NOT NULL,
    actor_user_id TEXT REFERENCES users(id),
    actor_role TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_report_revisions_rep ON report_revisions(report_id, revision_num DESC);
