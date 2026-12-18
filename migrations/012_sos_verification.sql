-- DRISHTI Opportunity 3: Multi-Source Emergency Verification Engine
-- Additive migration extending schema 'pilot'. Compatible with PostgreSQL 17 + PostGIS & SQLite test harness.

SET search_path TO pilot, public;

CREATE TABLE IF NOT EXISTS sos_verifications (
    id TEXT PRIMARY KEY,
    report_id TEXT NOT NULL UNIQUE REFERENCES citizen_reports(id) ON DELETE CASCADE,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    detected_language TEXT NOT NULL DEFAULT 'unknown',
    extracted_json TEXT NOT NULL,
    verification_category TEXT NOT NULL CHECK (verification_category IN (
        'confirmed_by_responder',
        'supported_by_multiple_sources',
        'unverified',
        'conflicting_evidence',
        'insufficient_information'
    )),
    urgency TEXT NOT NULL CHECK (urgency IN ('critical', 'high', 'medium', 'low')),
    possible_duplicate BOOLEAN NOT NULL DEFAULT FALSE,
    duplicate_of_report_id TEXT,
    duplicate_cluster_id TEXT,
    duplicate_candidates_json TEXT NOT NULL,
    nearby_report_ids_json TEXT NOT NULL,
    evidence_summary_json TEXT NOT NULL,
    explanation_text TEXT NOT NULL,
    responder_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
    responder_id TEXT REFERENCES users(id),
    responder_notes TEXT,
    responder_confirmed_at TIMESTAMPTZ,
    human_review_status TEXT NOT NULL DEFAULT 'pending' CHECK (human_review_status IN ('pending', 'reviewed', 'escalated')),
    reviewed_by TEXT REFERENCES users(id),
    reviewed_at TIMESTAMPTZ,
    review_rationale TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sos_verif_inc ON sos_verifications(incident_id, urgency, verification_category);

CREATE TABLE IF NOT EXISTS sos_verification_events (
    id TEXT PRIMARY KEY,
    report_id TEXT NOT NULL REFERENCES citizen_reports(id) ON DELETE CASCADE,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    previous_category TEXT,
    new_category TEXT,
    actor_id TEXT REFERENCES users(id),
    actor_role TEXT,
    details_json TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sos_vevt_inc ON sos_verification_events(incident_id, created_at DESC);
