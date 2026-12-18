# DRISHTI | Supervised Flood-Response GIS Coordination Pilot

**Pilot Notice:** `Pilot · No connection to emergency services`. DRISHTI is built for human-supervised evaluation and coordination. It is not an official public warning, navigation, clinical triage, or autonomous vehicle dispatch system. Every consequential assignment, route approval, plan revision, and supply commitment requires explicit authorization from an authenticated operator.

---

## Architecture & Workspaces

DRISHTI connects four role-scoped workspaces through FastAPI, PostgreSQL 17 + PostGIS (`pilot` schema), transactional outbox + WebSockets, and a 5,000 ms ETag manifest recovery clock:

| Workspace | Route | Purpose |
| --- | --- | --- |
| **Citizen Intake (PWA)** | `/citizen` | Installable offline-first emergency SOS app (English, Marathi, Hindi) with IndexedDB queue, cached geo/landmarks, low-bandwidth mode, GPS + offline coordinate picker, separate voice recording upload, and private status tracking (`tracking_secret`). |
| **Command Desk** | `/command` | Incident creation, multi-source SOS verification, triage queue, overlooked community checks, event-driven rescue replanning & mission control, risk/damage map inspector, route approval, and evaluation ledger. |
| **Rescue Desk** | `/rescue` | Vehicle-aware team check-in, consent-gated GPS updates (30-min freshness enforcement), accessible corridor routing, assignment acknowledgement, and verified arrival reporting. |
| **Resources Desk** | `/resources` | Depot & lot reconciliation, medicine/cold-chain validation, policy-approved OR-Tools CP-SAT supply allocation, reservations, issue/delivery handoffs, and append-only custody ledger. |

### Technology Stack

- **Backend:** Python 3.12, FastAPI, Uvicorn, PostgreSQL 17 + PostGIS (`psycopg`), NetworkX, Google OR-Tools CP-SAT, Shapely, GeoPandas, Rasterio, scikit-learn, PyTorch (CPU optional offline water segmentation).
- **Frontend:** React 19, TypeScript, Tailwind CSS v4, Vite 7, MapLibre GL JS, Lucide React, Service Worker (`/sw.js`), Web App Manifest (`/manifest.webmanifest`), IndexedDB v2.
- **Deployment:** Docker Compose (`db`, `migrate`, `web`, `worker`) or native Windows PowerShell / `start_windows.cmd`.

---

## Implemented Modules & Interconnections

1. **Offline-First Citizen Emergency PWA (`frontend/src/Citizen.tsx`, `frontend/public/sw.js`, `frontend/public/manifest.webmanifest`, `frontend/src/client.ts`)**
   - Stores unsent SOS drafts, `MediaRecorder` voice clips (`audio_blobs`), and anonymized reference geography (`geo_cache`) in IndexedDB v2 so pending reports persist across browser reloads and network drops.
   - Displays `PENDING` locally until `POST /api/reports` returns HTTP `200` (`report_id` and `received_at`); retries automatically with exponential backoff on `online` events, periodic timers, and Service Worker Background Sync (`drishti-sos-sync`), preserving one `idempotency_key` to prevent duplicate reports.
   - Supports Marathi (`mr`), Hindi (`hi`), and English (`en`) interfaces, low-bandwidth compact mode, offline SVG coordinate selection over `GET /api/citizen/geo-cache`, and separate `POST /api/reports/{report_id}/audio` uploads (2 MB cap) so GPS or audio issues never delay urgent text SOS submission.

2. **Multi-Source Emergency SOS Verification (`api/sos_verify/`, `frontend/src/map/SosVerificationPanel.tsx`)**
   - Extracts emergency types, assistance requirements, locations, timestamps, and clause-level negations/uncertainty across English, Hindi, Marathi, Hinglish, and mixed text while keeping the original message untouched.
   - Examines six independent sources (citizen report, Sentinel-1 flood rasters/polygons, IMD weather/rainfall, GIS settlements/assets, nearby SOS clusters, and responder confirmations) into `confirmed_by_responder`, `supported_by_multiple_sources`, `unverified`, `conflicting_evidence`, or `insufficient_information`, keeping urgency and `possible_duplicate` independent without deleting reports or inventing confidence percentages.
   - Includes `admin`/`command`-only voice playback (`GET /api/reports/{report_id}/audio`) and propagates updates into Overlooked Community Detection and Automatic Replanning without recursive loops.

3. **Overlooked Community Detection (`api/overlooked/`, `frontend/src/map/CommunityChecksPanel.tsx`)**
   - Combines six inputs (Sentinel-1 GeoTIFF/flood masks, settlement polygons/populations, SOS intake, responder welfare checks, local communications & feed health, and evacuation records) using PostGIS, Shapely, and Rasterio (`all_touched=False`).
   - Flags sectors needing welfare checks (`Check contact`, `Reporting unavailable`, `Exposure unknown`, `Monitoring`, `SOS received`, `Contact verified`) without extrapolating population totals into trapped counts.

4. **Automatic Rescue Replanning & Mission Control (`api/drishti_innovations.py`, `api/drishti_routes.py`, `frontend/src/map/PlanChangesPanel.tsx`)**
   - Reacts to road/bridge closures, flood boundary expansion, urgent SOS alerts, team unavailability, and resource stock changes.
   - Recomputes vehicle-origin Dijkstra detours, preserves unaffected assignments, emits commander notifications, and holds revised proposals until explicit commander approval (`POST /api/drishti/incidents/{incident_id}/plans/{version}/decision`) with HTTP `409` stale-version protection.

5. **Risk & Damage Assessment (`api/assessment.py`, `api/water_ai.py`, `api/gis_routes.py`, `frontend/src/map/RiskDamagePanel.tsx`)**
   - Processes aligned Sentinel-1 VV+VH GeoTIFF pairs, IMD station readings/warnings, hazard features, 250 m metric coverage grids (flagging `< 0.5` coverage as `Unknown`), and signed asset field inspections. Optional U-Net segmentation stays isolated in offline evaluation (`"Model unavailable"` when unconfigured).

6. **Rescue Request Triage & Prioritization (`api/triage.py`, `api/triage_routes.py`, `frontend/src/map/TriageQueuePanel.tsx`)**
   - Keyset-paginated 4-column queue separating self-reported danger, confirmed priority, evidence status, and operational feasibility with neutral sort keys, group report linking/splitting without headcount double-counting, and mandatory two-officer review before downgrading critical cases.

7. **Vehicle- & Turn-Aware Accessible Routing (`api/routing.py`, `api/providers/osm.py`, `frontend/src/map/RouteComparisonPanel.tsx`)**
   - Directed OpenStreetMap road graph enforcing one-way edges, bridges/tunnels, vehicle weight/width/height limits, turn restriction relations, 30-minute responder GPS freshness, cross-hazard snap checks, and lexicographic risk-band vs. shortest route comparison.

8. **Fair Supply Allocation & Custody Ledger (`api/allocation.py`, `api/supply_routes.py`, `frontend/src/map/SupplyAllocationPanel.tsx`)**
   - Sequential Google OR-Tools CP-SAT allocation over policy-approved urgency tiers (`max_min_floor_bp`, total coverage, earliest expiry, distance, rotation, and `AddNoOverlap` vehicle schedules), enforcing medicine strength/formulation/cold-chain checks, row-locked reservations, and an append-only `supply_ledger`.

9. **Decision Inspector & Evaluation Ledger (`api/evaluation.py`, `api/eval_routes.py`, `frontend/src/map/EvaluationDashboardPanel.tsx`)**
   - Unified provenance tracking (`observed`, `calculated`, `unknown`, `approved_by`, `invalidated_by`) and quantitative response/fairness/reliability evaluation metrics.

---

## Database Schema & Migrations (`pilot` Schema)

Migrations live in `migrations/` (`001` through `013`, creating **69 tables** in PostgreSQL schema `pilot`) with matching `.down.sql` rollback files:

- `001_pilot_schema` .. `007_evaluation_ledger`: core users/sessions, incidents, reports, missions, assignments, GIS grid/water/hazard/asset assessments, triage SLAs, directed OSM road constraints, OR-Tools supply allocation/ledger, and evaluation runs.
- `008_silent_zones_and_replans`, `009_drishti_community_replan_v2`, `010_overlooked_communities`: community checks, communication outages, evacuations, GeoTIFF masks, and replanning tables.
- `011_replanning_mission_control`: bridge closure dependencies, plan diffs, and `commander_notifications`.
- `012_sos_verification`: `sos_verifications` and `sos_verification_events`.
- `013_offline_sos_pwa`: offline/low-bandwidth columns on `citizen_reports` and `citizen_report_audio`.

All timestamps are stored in UTC (`TIMESTAMPTZ`) and rendered in `Asia/Kolkata` (`IST`) in the UI.

---

## Quick Start (Windows PowerShell)

### Option A: Docker Compose (Recommended Full Stack)

Starts PostgreSQL 17 + PostGIS, migrator, FastAPI web app (`http://127.0.0.1:8000`), and background worker:

1. Create `.env` from `.env.example` with generated secrets:
   ```powershell
   .\.venv\Scripts\python.exe init.py
   ```
2. Build images, run migrations `001..013`, and start services:
   ```powershell
   docker compose -f compose.yaml up -d --build
   ```
3. Bootstrap the first individual admin/command user (interactive hidden password):
   ```powershell
   docker compose exec web python -m api.cli bootstrap-admin
   ```
4. Additional operator provisioning & incident membership grants:
   ```powershell
   docker compose exec web python -m api.cli create-user --username <user> --role command
   docker compose exec web python -m api.cli grant-incident --username <user> --incident-id <inc_id>
   ```

### Option B: Local Windows Setup (No Docker for API/UI)

1. Install PostgreSQL 17+ with PostGIS and create database `drishti_pilot`.
2. Provision Python 3.12 and install dependencies:
   ```powershell
   uv venv .venv --python 3.12
   uv pip install --python .venv\Scripts\python.exe --extra-index-url https://download.pytorch.org/whl/cpu -r api\requirements.txt
   ```
3. Build the production PWA & MapLibre frontend:
   ```powershell
   npm --prefix frontend ci
   npm --prefix frontend run build
   ```
4. Configure `DATABASE_URL` in `.env`, rehearse and apply migrations, bootstrap admin, and launch web + worker (or run `start_windows.cmd`):
   ```powershell
   .\.venv\Scripts\python.exe -m api.migrate --dry-run
   .\.venv\Scripts\python.exe -m api.migrate
   .\.venv\Scripts\python.exe -m api.cli bootstrap-admin
   .\.venv\Scripts\python.exe -m uvicorn api.main:app --host 127.0.0.1 --port 8000
   .\.venv\Scripts\python.exe -m api.worker
   ```

---

## Automated Tests (Offline, No Docker or API Keys Required)

All automated suites run against an isolated temporary SQLite + PostGIS-emulation harness (`tests/harness.py`) plus disposable DB migration checks:

```powershell
# Complete release gates (disposable DB 001..007 rollback check, UI bundle check, E2E pilot modules, WS latency)
.\.venv\Scripts\python.exe -u -m tools.release_gates

# Unit suites (Offline SOS PWA, Multi-Source SOS Verification, Overlooked Communities, Bridge Replanning)
.\.venv\Scripts\python.exe -u -m unittest tests.test_offline_sos_pwa tests.test_sos_verification tests.test_overlooked_communities tests.test_drishti_innovations -v

# Individual acceptance & replay scripts
.\.venv\Scripts\python.exe -u -m tests.fixtures.offline_sos.verify_offline_sos
.\.venv\Scripts\python.exe -u -m tests.fixtures.sos_verify.verify_sos
.\.venv\Scripts\python.exe -u -m tests.fixtures.bridge_replan.verify_bridge
.\.venv\Scripts\python.exe -u -m tests.fixtures.kolhapur_replay.verify_replay
.\.venv\Scripts\python.exe -u -m tests.benchmark_tiles
```

---

## Environment Configuration (`.env`)

- **Database & Security:** `DATABASE_URL`, `PILOT_SCHEMA` (default `pilot`), `SESSION_SECRET`, `REQUIRE_TLS`, `ALLOWED_ORIGINS`.
- **Map & Sync Clocks:** `MAP_CENTER_LAT` (`19.239`), `MAP_CENTER_LON` (`73.130`), `MAP_ZOOM` (`13`), `PILOT_BBOX`, `GRID_CELL_METRES` (`250`), `MIN_COVERAGE_RATIO` (`0.5`), `MANIFEST_POLL_MS` (`5000`).
- **External Providers (optional, disabled by default):**
  - `IMD_ENABLED`, `IMD_STATE_ID=21`, `IMD_STATION_ID`, `IMD_HEADER_NAME`, `IMD_HEADER_VALUE`
  - `COPERNICUS_ENABLED`, `COPERNICUS_CLIENT_ID`, `COPERNICUS_CLIENT_SECRET`
  - `OPEN_METEO_ENABLED` (forecast only, never substituted for IMD station observations)
  - `DRISHTI_LOCAL_ST_MODEL` (optional local-only SentenceTransformer path for offline SOS semantic matching)

---

## Backup & Rollback

```powershell
# PostgreSQL schema backup
pg_dump -Fc --schema=pilot "$env:DATABASE_URL" > pilot_backup.dump

# Roll back latest migration cleanly
.\.venv\Scripts\python.exe -m api.migrate --down 013_offline_sos_pwa
```

---

## Supporting Documentation

- [IMPLEMENTATION.md](IMPLEMENTATION.md): Detailed module architecture and judge walkthrough
- [POLICY.md](POLICY.md): Operating policies, fairness objectives, triage ordering, and routing exclusions
- [DATA_SOURCES.md](DATA_SOURCES.md): Sentinel-1, IMD, Open-Meteo, and OSM provider contracts
- [SOURCE_AUDIT.md](SOURCE_AUDIT.md): Exercise removal & live-pilot audit trail
- [VERIFICATION.md](VERIFICATION.md): Release gates and test methodology
