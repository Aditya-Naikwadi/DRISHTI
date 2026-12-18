SET search_path TO pilot, public;

DROP TABLE IF EXISTS citizen_report_audio;
ALTER TABLE citizen_reports DROP COLUMN IF EXISTS offline_queued;
ALTER TABLE citizen_reports DROP COLUMN IF EXISTS client_queued_at;
ALTER TABLE citizen_reports DROP COLUMN IF EXISTS low_bandwidth;
