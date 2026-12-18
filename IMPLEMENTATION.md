# DRISHTI Pilot Implementation Guide

DRISHTI is a human-supervised flood-response pilot for Maharashtra (default map viewport Kalyan-Titwala, configurable via environment variables) across four web workspaces: Citizen (`/citizen`), Command (`/command`), Rescue (`/rescue`), and Resources (`/resources`).

## Architecture & Module Handoffs

1. **Citizen Intake & Triage (`api/triage.py`, `api/triage_routes.py`)**
   - Supports English, Marathi, Hindi, and mixed submissions with client idempotency keys, high-entropy SHA-256-hashed tracking credentials, GPS opt-in consent, and private citizen tracking.
   - Commits report storage, audit log, and outbox event in one database transaction.
   - Maintains a four-column server-owned queue (`attention_required`, `confirmed_rescue_priority`, `evidence_status`, `operational_feasibility`) with keyset pagination and second-review safeguards on priority downgrades.

2. **Risk & Damage Assessment (`api/assessment.py`, `api/water_ai.py`)**
   - Ingests dated Sentinel-1 GRD VV+VH GeoTIFFs, IMD station observations/warnings, hazard polygons, and asset inspection logs into PostGIS (`pilot` schema).
   - Separates potential exposure (PostGIS intersection of hazard footprint and asset) from confirmed damage (human-signed field inspection).
   - Provides optional offline training/evaluation (`api/water_ai.py`, `tools/train_water.py`) kept separate from operational decisions; missing weights display `"Model unavailable"`.

3. **Vehicle- and Turn-Aware Routing (`api/providers/osm.py`, `api/routing.py`)**
   - Imports dated OpenStreetMap extracts (`road_nodes`, `road_edges` with directed oneway, bridge/tunnel/level, weight/width/height limits, and `type=restriction` turn relations).
   - Evaluates exact lexicographic tuple Dijkstra over `(node, prev_edge_id)` states comparing risk-band exposure tuples before total distance in metres.
   - Compares `"Lower assessed risk"` against `"Shortest eligible"`, checks team GPS freshness (30-minute threshold), rejects cross-hazard endpoint snaps, and invalidates dependent routes/shipments immediately when road observations close segments.

4. **Fair Supply Allocation & Custody Ledger (`api/allocation.py`, `api/supply_routes.py`)**
   - Requires explicit operator approval of an objective policy (`allocation_policies`) before solving operational reservations.
   - Models `free_stock`, `physically_present`, `reserved`, `in_transit`, `delivered`, `remaining_need`, and `uncommitted_need` in integer base units and full packs.
   - Executes sequential OR-Tools CP-SAT solves (`max_min_floor_bp`, then `sum_coverage_bp` per descending urgency tier, then earliest expiry, lowest verified transport distance, and documented waiting/shortage rotation) alongside `AddNoOverlap` vehicle/crew schedule constraints, followed by an independent post-solver invariant check and read-only FCFS baseline comparison.
   - Enforces deterministic `FOR UPDATE` row locking and HTTP `409 Conflict` checks on stale versions, route closures, insufficient stock, or unverified cold-chain/medicine rules, plus append-only `supply_ledger` custody records.

5. **Decision Inspector & Evaluation Engine (`api/evaluation.py`, `api/eval_routes.py`)**
   - Implements unified `Decision<T>` / `Finding<T>` provenance views answering what was observed, what was calculated, what remains unknown, who approved it, and what invalidates it.
   - Computes coordination, response (receipt-to-arrival kept distinct from receipt-to-ack), operational impact (`unmet_unit_hours`, on-time fill rate), fairness (all-site vs reachable-subset fill gaps), and technical reliability metrics, marking zero denominators `"Insufficient data"`.

## Database Migrations & Rollback (`api/migrate.py`)

Migrations target isolated PostgreSQL schema `pilot` (`001_pilot_schema.sql` through `007_evaluation_ledger.sql`), each paired with a `.down.sql` rollback file:
- `001_pilot_schema`: Auth, incidents, reports, missions, assignments, depots, inventories, reservations, audit logs, outbox.
- `002_gis_dashboard`: Sentinel scenes, water analyses, 250 m grid cells, weather forecasts, tile jobs.
- `003_risk_damage_assessment`: Hazard features, assets, risk policies, assessments, asset intersections, field inspections.
- `004_triage_queue`: Triage SLA policies, report groups, multi-needs, revision history, onset & waiting timestamps.
- `005_routing_constraints`: Edge levels/modes/access rules, road observation supersession, route expiry/turns, route jobs.
- `006_supply_allocation`: Lot SKUs/packs/weights/medicine/cold-chain fields, vehicles, fairness policies, allocation runs/items, shipments, append-only `supply_ledger`.
- `007_evaluation_ledger`: Verified assignment arrival columns (`arrived_at`, `arrived_confirmed_by`) and immutable `evaluation_runs`.

## Running & Reproducing Tests (Windows PowerShell)

```powershell
# 1. Start PostgreSQL/PostGIS stack, migrate, worker, and FastAPI web server
docker compose -f compose.yaml up -d --build

# 2. Bootstrap the initial admin/command user (interactive hidden password)
docker compose exec web python -m api.bootstrap

# 3. Validate all migrations, disposable rollback rehearsal, UI bundle, and 10 integration suites
.\.venv\Scripts\python.exe -u -m tools.release_gates

# 4. Run 30-tile CPU U-Net benchmark
.\.venv\Scripts\python.exe -u -m tests.benchmark_tiles
```

## Judge Walkthrough Scenario (Isolated Demo)

1. Sign in at `/command` on the pilot banner (`Pilot · No connection to emergency services`).
2. Inspect an active mission or allocation in **Decision provenance inspector** to review source observations, system calculation, unknown checks, approver identity, and invalidation triggers.
3. Open **Resources** (`/resources`), review the approved fairness policy, compute an OR-Tools proposal, and verify eligible vs all-site coverage and baseline comparison.
4. Submit a road closure observation on an active corridor edge from Command to observe immediate route invalidation, assignment hold (with preserved urgency and issued stock), stale approval `409 Conflict`, and updated citizen tracking status.
5. Open **Connected results & policy registry** in Command to examine denominators, missing targets, fairness gaps, and shadow baseline comparison tabs.
