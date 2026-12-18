SET search_path TO pilot, public;

DROP TABLE IF EXISTS incident_exercise_clocks;

ALTER TABLE drishti_events DROP COLUMN IF EXISTS sub_event_type;

ALTER TABLE rescue_plans DROP COLUMN IF EXISTS supersedes_plan_id;
ALTER TABLE rescue_plans DROP COLUMN IF EXISTS input_revision;

ALTER TABLE communities DROP COLUMN IF EXISTS contact_source;
ALTER TABLE communities DROP COLUMN IF EXISTS external_sos_count;
ALTER TABLE communities DROP COLUMN IF EXISTS state_label;
ALTER TABLE communities DROP COLUMN IF EXISTS original_flag;
ALTER TABLE communities DROP COLUMN IF EXISTS coverage_window_ok;
ALTER TABLE communities DROP COLUMN IF EXISTS last_report_observed_at;
ALTER TABLE communities DROP COLUMN IF EXISTS valid_until;
ALTER TABLE communities DROP COLUMN IF EXISTS observed_at;
ALTER TABLE communities DROP COLUMN IF EXISTS source_name;
ALTER TABLE communities DROP COLUMN IF EXISTS representative_point;
ALTER TABLE communities DROP COLUMN IF EXISTS geometry_type;
ALTER TABLE communities DROP COLUMN IF EXISTS external_community_id;
