-- DRISHTI Opportunity 2: Automatic Rescue Replanning & Commander Notification Centre
-- Additive migration extending schema 'pilot' cleanly.

SET search_path TO pilot, public;

ALTER TABLE road_observations ADD COLUMN IF NOT EXISTS observed_seq INTEGER NOT NULL DEFAULT 0;

ALTER TABLE rescue_plans ADD COLUMN IF NOT EXISTS affected_missions_json TEXT;
ALTER TABLE rescue_plans ADD COLUMN IF NOT EXISTS route_dependencies_json TEXT;

CREATE TABLE IF NOT EXISTS commander_notifications (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    plan_id TEXT REFERENCES rescue_plans(id) ON DELETE SET NULL,
    plan_version INTEGER,
    trigger_event_id TEXT REFERENCES drishti_events(id) ON DELETE SET NULL,
    severity TEXT NOT NULL CHECK (severity IN ('critical', 'high', 'medium', 'info')),
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    affected_missions_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'unread' CHECK (status IN ('unread', 'acknowledged', 'resolved')),
    created_at TIMESTAMPTZ NOT NULL,
    acknowledged_by TEXT REFERENCES users(id),
    acknowledged_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_cmd_notif_inc ON commander_notifications(incident_id, created_at DESC);
