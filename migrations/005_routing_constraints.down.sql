-- Reversible rollback for 005_routing_constraints.sql

SET search_path TO pilot, public;

DROP TABLE IF EXISTS route_jobs;
