-- DRISHTI Opportunity 6: Offline-First Emergency Communication (PWA + Separate Voice Audio + Low-Bandwidth Flags)
SET search_path TO pilot, public;

ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS low_bandwidth BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS client_queued_at TIMESTAMPTZ;
ALTER TABLE citizen_reports ADD COLUMN IF NOT EXISTS offline_queued BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE IF NOT EXISTS citizen_report_audio (
    id TEXT PRIMARY KEY,
    report_id TEXT NOT NULL REFERENCES citizen_reports(id) ON DELETE CASCADE,
    idempotency_key TEXT NOT NULL UNIQUE,
    storage_path TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    byte_size INTEGER NOT NULL CHECK (byte_size > 0),
    sha256 TEXT NOT NULL,
    duration_s DOUBLE PRECISION CHECK (duration_s IS NULL OR duration_s >= 0),
    created_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_citizen_report_audio_report
    ON citizen_report_audio(report_id, created_at DESC);
