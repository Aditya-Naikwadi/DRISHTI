-- DRISHTI Fair Supply Allocation, Custody Ledger, Vehicles, and Policy Extension (PostgreSQL 17 + PostGIS)
-- Additive migration extending the isolated 'pilot' schema.

SET search_path TO pilot, public;

ALTER TABLE sites ADD COLUMN IF NOT EXISTS receiving_authorized BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE sites ADD COLUMN IF NOT EXISTS cold_chain_capable BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE sites ADD COLUMN IF NOT EXISTS receiving_capacity_kg INTEGER;
ALTER TABLE sites ADD COLUMN IF NOT EXISTS receiving_windows_json TEXT;

ALTER TABLE inventories ADD COLUMN IF NOT EXISTS sku TEXT;
ALTER TABLE inventories ADD COLUMN IF NOT EXISTS category TEXT NOT NULL DEFAULT 'general';
ALTER TABLE inventories ADD COLUMN IF NOT EXISTS pack_size INTEGER NOT NULL DEFAULT 1;
ALTER TABLE inventories ADD COLUMN IF NOT EXISTS pack_unit TEXT;
ALTER TABLE inventories ADD COLUMN IF NOT EXISTS unit_weight_g INTEGER;
ALTER TABLE inventories ADD COLUMN IF NOT EXISTS unit_volume_ml INTEGER;
ALTER TABLE inventories ADD COLUMN IF NOT EXISTS lot_number TEXT;
ALTER TABLE inventories ADD COLUMN IF NOT EXISTS strength TEXT;
ALTER TABLE inventories ADD COLUMN IF NOT EXISTS formulation TEXT;
ALTER TABLE inventories ADD COLUMN IF NOT EXISTS authorized_use TEXT;
ALTER TABLE inventories ADD COLUMN IF NOT EXISTS cold_chain_required BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE inventories ADD COLUMN IF NOT EXISTS cold_chain_verified BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE inventories ADD COLUMN IF NOT EXISTS handling_evidence_json TEXT;
ALTER TABLE inventories ADD COLUMN IF NOT EXISTS lot_status TEXT NOT NULL DEFAULT 'available';
ALTER TABLE inventories ADD COLUMN IF NOT EXISTS delivered_qty INTEGER NOT NULL DEFAULT 0;
ALTER TABLE inventories ADD COLUMN IF NOT EXISTS returned_qty INTEGER NOT NULL DEFAULT 0;

ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS verified_need_id TEXT;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS sku TEXT;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS category TEXT NOT NULL DEFAULT 'general';
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS pack_size INTEGER NOT NULL DEFAULT 1;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS pack_unit TEXT;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS strength TEXT;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS formulation TEXT;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS due_at TIMESTAMPTZ;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS service_window_start TIMESTAMPTZ;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS service_window_end TIMESTAMPTZ;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS allow_split BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS min_useful_packs INTEGER NOT NULL DEFAULT 1;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS all_or_nothing BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS cold_chain_required BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS receiving_capacity_packs INTEGER;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS approved_by TEXT;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS approved_at TIMESTAMPTZ;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS delivered_qty INTEGER NOT NULL DEFAULT 0;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS duplicate_of_request_id TEXT;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS consolidated_evidence_json TEXT;
ALTER TABLE resource_requests ADD COLUMN IF NOT EXISTS waiting_since TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS vehicles (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    depot_id TEXT REFERENCES depots(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    vehicle_type TEXT NOT NULL CHECK (vehicle_type IN ('truck', 'ambulance', 'van', 'bus', 'boat_trailer', 'boat', 'any')),
    max_payload_g INTEGER CHECK (max_payload_g IS NULL OR max_payload_g >= 0),
    max_volume_ml INTEGER CHECK (max_volume_ml IS NULL OR max_volume_ml >= 0),
    cold_chain_capable BOOLEAN NOT NULL DEFAULT FALSE,
    cold_chain_verified_at TIMESTAMPTZ,
    handling_equipment_json TEXT,
    schedule_start TIMESTAMPTZ,
    schedule_end TIMESTAMPTZ,
    turnaround_s INTEGER NOT NULL DEFAULT 1800 CHECK (turnaround_s >= 0),
    crew_id TEXT,
    status TEXT NOT NULL DEFAULT 'available' CHECK (status IN ('available', 'in_use', 'maintenance', 'unavailable')),
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_vehicles_incident ON vehicles(incident_id, status);

CREATE TABLE IF NOT EXISTS allocation_policies (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    version_num INTEGER NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('draft', 'approved', 'superseded')),
    policy_json TEXT NOT NULL,
    approved_by TEXT REFERENCES users(id),
    approved_at TIMESTAMPTZ,
    rationale TEXT,
    created_by TEXT REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (incident_id, version_num)
);
CREATE INDEX IF NOT EXISTS idx_alloc_policies_incident ON allocation_policies(incident_id, status);

CREATE TABLE IF NOT EXISTS allocation_runs (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    policy_id TEXT REFERENCES allocation_policies(id) ON DELETE SET NULL,
    policy_version INTEGER,
    method TEXT NOT NULL,
    method_version TEXT NOT NULL,
    solver_version TEXT NOT NULL,
    solver_status TEXT NOT NULL CHECK (solver_status IN ('OPTIMAL', 'FEASIBLE', 'INFEASIBLE', 'MODEL_INVALID', 'UNKNOWN', 'NO_SOLVE_NEEDED')),
    is_partial BOOLEAN NOT NULL DEFAULT FALSE,
    time_limit_s DOUBLE PRECISION NOT NULL,
    solve_ms DOUBLE PRECISION,
    classification TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('proposed', 'approved', 'partially_reserved', 'rejected', 'superseded', 'invalidated')),
    input_ids_json TEXT NOT NULL,
    input_versions_json TEXT NOT NULL,
    source_times_json TEXT NOT NULL,
    objective_summary_json TEXT NOT NULL,
    shortfalls_json TEXT NOT NULL,
    blockers_json TEXT NOT NULL,
    rejected_options_json TEXT NOT NULL,
    baseline_comparison_json TEXT,
    independent_check_json TEXT,
    metrics_json TEXT,
    computed_at TIMESTAMPTZ NOT NULL,
    valid_until TIMESTAMPTZ,
    reviewed_by TEXT REFERENCES users(id),
    reviewed_at TIMESTAMPTZ,
    review_notes TEXT,
    created_by TEXT REFERENCES users(id),
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_alloc_runs_incident ON allocation_runs(incident_id, computed_at DESC);

CREATE TABLE IF NOT EXISTS allocation_items (
    id TEXT PRIMARY KEY,
    allocation_id TEXT NOT NULL REFERENCES allocation_runs(id) ON DELETE CASCADE,
    request_id TEXT NOT NULL REFERENCES resource_requests(id) ON DELETE CASCADE,
    inventory_id TEXT NOT NULL REFERENCES inventories(id) ON DELETE CASCADE,
    depot_id TEXT REFERENCES depots(id) ON DELETE SET NULL,
    site_id TEXT REFERENCES sites(id) ON DELETE SET NULL,
    vehicle_id TEXT REFERENCES vehicles(id) ON DELETE SET NULL,
    trip_key TEXT NOT NULL,
    route_version_id TEXT,
    route_edge_ids_json TEXT,
    proposed_packs INTEGER NOT NULL CHECK (proposed_packs >= 0),
    pack_size INTEGER NOT NULL CHECK (pack_size >= 1),
    proposed_units INTEGER NOT NULL CHECK (proposed_units >= 0),
    unit TEXT NOT NULL,
    weight_g INTEGER,
    volume_ml INTEGER,
    projected_coverage_bp INTEGER NOT NULL CHECK (projected_coverage_bp >= 0),
    status TEXT NOT NULL CHECK (status IN ('proposed', 'reserved', 'rejected', 'held')),
    reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_alloc_items_run ON allocation_items(allocation_id);

CREATE TABLE IF NOT EXISTS shipments (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    allocation_id TEXT REFERENCES allocation_runs(id) ON DELETE SET NULL,
    reservation_id TEXT NOT NULL REFERENCES reservations(id) ON DELETE CASCADE,
    request_id TEXT NOT NULL REFERENCES resource_requests(id) ON DELETE CASCADE,
    inventory_id TEXT NOT NULL REFERENCES inventories(id) ON DELETE CASCADE,
    depot_id TEXT REFERENCES depots(id) ON DELETE SET NULL,
    site_id TEXT REFERENCES sites(id) ON DELETE SET NULL,
    vehicle_id TEXT REFERENCES vehicles(id) ON DELETE SET NULL,
    route_version_id TEXT,
    route_edge_ids_json TEXT,
    planned_departure_at TIMESTAMPTZ,
    planned_arrival_at TIMESTAMPTZ,
    reserved_qty INTEGER NOT NULL CHECK (reserved_qty > 0),
    issued_qty INTEGER NOT NULL DEFAULT 0 CHECK (issued_qty >= 0),
    delivered_qty INTEGER NOT NULL DEFAULT 0 CHECK (delivered_qty >= 0),
    returned_qty INTEGER NOT NULL DEFAULT 0 CHECK (returned_qty >= 0),
    custody_holder TEXT,
    status TEXT NOT NULL CHECK (status IN ('reserved', 'held', 'issued', 'in_transit', 'partially_delivered', 'delivered', 'returned', 'released')),
    proof_of_delivery_json TEXT,
    handoff_notes TEXT,
    idempotency_key TEXT UNIQUE,
    created_by TEXT REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_shipments_incident ON shipments(incident_id, status);
CREATE INDEX IF NOT EXISTS idx_shipments_vehicle ON shipments(vehicle_id, planned_departure_at);

CREATE TABLE IF NOT EXISTS supply_ledger (
    id TEXT PRIMARY KEY,
    transaction_uid TEXT UNIQUE NOT NULL,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    inventory_id TEXT NOT NULL REFERENCES inventories(id) ON DELETE CASCADE,
    reservation_id TEXT REFERENCES reservations(id) ON DELETE SET NULL,
    shipment_id TEXT REFERENCES shipments(id) ON DELETE SET NULL,
    event_type TEXT NOT NULL CHECK (event_type IN ('receipt', 'reserve', 'release', 'issue', 'handoff', 'deliver', 'return', 'quarantine', 'loss', 'reconcile')),
    quantity_delta_base INTEGER NOT NULL,
    unit TEXT NOT NULL,
    custody_state TEXT NOT NULL,
    proof_json TEXT,
    reason TEXT NOT NULL,
    actor_id TEXT REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_supply_ledger_inv ON supply_ledger(inventory_id, created_at DESC);
