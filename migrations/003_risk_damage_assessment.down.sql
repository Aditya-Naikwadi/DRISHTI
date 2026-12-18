-- Reversible rollback for 003_risk_damage_assessment.sql

SET search_path TO pilot, public;

DROP TABLE IF EXISTS assessment_jobs;
DROP TABLE IF EXISTS field_inspections;
DROP TABLE IF EXISTS asset_intersections;
DROP TABLE IF EXISTS assessments;
DROP TABLE IF EXISTS risk_policies;
DROP TABLE IF EXISTS assets;
DROP TABLE IF EXISTS hazard_features;
