SET search_path TO pilot, public;

DROP TABLE IF EXISTS commander_notifications;

ALTER TABLE rescue_plans DROP COLUMN IF EXISTS route_dependencies_json;
ALTER TABLE rescue_plans DROP COLUMN IF EXISTS affected_missions_json;

ALTER TABLE road_observations DROP COLUMN IF EXISTS observed_seq;
