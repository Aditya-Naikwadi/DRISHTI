-- Rollback for 006_supply_allocation.sql
SET search_path TO pilot, public;

DROP TABLE IF EXISTS supply_ledger;
DROP TABLE IF EXISTS shipments;
DROP TABLE IF EXISTS allocation_items;
DROP TABLE IF EXISTS allocation_runs;
DROP TABLE IF EXISTS allocation_policies;
DROP TABLE IF EXISTS vehicles;

ALTER TABLE resource_requests DROP COLUMN IF EXISTS waiting_since;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS consolidated_evidence_json;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS duplicate_of_request_id;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS delivered_qty;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS approved_at;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS approved_by;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS receiving_capacity_packs;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS cold_chain_required;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS all_or_nothing;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS min_useful_packs;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS allow_split;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS service_window_end;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS service_window_start;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS due_at;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS formulation;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS strength;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS pack_unit;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS pack_size;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS category;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS sku;
ALTER TABLE resource_requests DROP COLUMN IF EXISTS verified_need_id;

ALTER TABLE inventories DROP COLUMN IF EXISTS returned_qty;
ALTER TABLE inventories DROP COLUMN IF EXISTS delivered_qty;
ALTER TABLE inventories DROP COLUMN IF EXISTS lot_status;
ALTER TABLE inventories DROP COLUMN IF EXISTS handling_evidence_json;
ALTER TABLE inventories DROP COLUMN IF EXISTS cold_chain_verified;
ALTER TABLE inventories DROP COLUMN IF EXISTS cold_chain_required;
ALTER TABLE inventories DROP COLUMN IF EXISTS authorized_use;
ALTER TABLE inventories DROP COLUMN IF EXISTS formulation;
ALTER TABLE inventories DROP COLUMN IF EXISTS strength;
ALTER TABLE inventories DROP COLUMN IF EXISTS lot_number;
ALTER TABLE inventories DROP COLUMN IF EXISTS unit_volume_ml;
ALTER TABLE inventories DROP COLUMN IF EXISTS unit_weight_g;
ALTER TABLE inventories DROP COLUMN IF EXISTS pack_unit;
ALTER TABLE inventories DROP COLUMN IF EXISTS pack_size;
ALTER TABLE inventories DROP COLUMN IF EXISTS category;
ALTER TABLE inventories DROP COLUMN IF EXISTS sku;

ALTER TABLE sites DROP COLUMN IF EXISTS receiving_windows_json;
ALTER TABLE sites DROP COLUMN IF EXISTS receiving_capacity_kg;
ALTER TABLE sites DROP COLUMN IF EXISTS cold_chain_capable;
ALTER TABLE sites DROP COLUMN IF EXISTS receiving_authorized;
