-- Reversible rollback for 004_triage_queue.sql

SET search_path TO pilot, public;

DROP TABLE IF EXISTS report_revisions;
DROP TABLE IF EXISTS report_needs;
DROP TABLE IF EXISTS report_group_members;
DROP TABLE IF EXISTS report_groups;
DROP TABLE IF EXISTS triage_sla_policies;
DROP INDEX IF EXISTS idx_reports_queue_order;
