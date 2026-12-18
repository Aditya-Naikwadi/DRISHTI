# DRISHTI Pilot Verification Record

## 1. Commands and Observed Outputs

### Release Gates, Migrations (001-007), Disposable Rollback Rehearsal, and 10 Connected Test Suites
Command:
```powershell
.\.venv\Scripts\python.exe -u -m tools.release_gates
```
Observed results (exit code `0`):
- Forward migrations validated (`dry-run`): `001_pilot_schema` (71), `002_gis_dashboard` (40), `003_risk_damage_assessment` (19), `004_triage_queue` (35), `005_routing_constraints` (15), `006_supply_allocation` (55), `007_evaluation_ledger` (5).
- Rollback scripts validated (`dry-run`): `007` (4) through `001` (30).
- Disposable SQLite copy forward (`001`..`007`) + `007` rollback rehearsal: `PASS  Disposable DB forward (001..007) + rollback rehearsal`.
- Production UI standalone check: `PASS  Production UI bundle present and standalone`.
- All 10 isolated integration suites (`tests/integration.py` via `tests/harness.py`):
  - `PASS  empty pilot boot, individual auth, CSRF, incident isolation, and session revocation`
  - `PASS  Marathi intake, idempotency, tracking privacy, and 30-submission WS latency (n=30, p50=14.53ms, p95=17.42ms)`
  - `PASS  OSM import, route invalidation, selective hold, concurrent reservation, and issued-stock preservation`
  - `PASS  radar GeoTIFF intersection, worker stale-warning marking, and offline ML pipeline`
  - `PASS  manifest ETag/304, VV+VH validation, 250m bins, raster tiles, shelter/disputed routing, and replay isolation`
  - `PASS  exact 10m grid & duplicate tile invariance, 3-asset damage counts, expired/later warnings, and late-worker guard`
  - `PASS  triage language/headcount invariance, 4-column queue, second review, reopen, injection guard, and 250-case pagination`
  - `PASS  3-path lexicographic trade-off, closure-to-hold, no-route, turn rules, expired/stale blocks, and late route job`
  - `PASS  OR-Tools fairness (10/20/30->5/10/15, order invariance, unreachable isolation), medicine/cold-chain/pack/volume/overlap bounds, custody math, & closure hold`
  - `PASS  connected 4-module scenario (Marathi intake->risk->triage->route->arrival->supply->closure hold->inspector & evaluation)`

### 30-Tile U-Net Inference & Publication Benchmark (`tests/benchmark_tiles.py`)
Command:
```powershell
.\.venv\Scripts\python.exe -u -m tests.benchmark_tiles
```
Observed results (30 synthetic `512x512x2` VV+VH tiles on 12-core Intel64 CPU, 4 PyTorch threads):
- `cold_start_ms`: `92.95`
- `total_p50_ms`: `784.76`
- `total_p95_ms`: `2119.05` (`misses_above_5000ms`: `0`, target `<= 5000.0 ms`)
- `total_worst_ms`: `2145.23`
- `inference_p50_ms`: `416.65`, `postprocess_p50_ms`: `273.11`, `persistence_p50_ms`: `65.08`

### Live Docker Compose, PostGIS 3.7, and Frontend Build
Commands:
```powershell
docker compose -f compose.yaml up -d --build
docker compose exec -T db psql -U drishti -d drishti_pilot -c "SELECT version FROM pilot.schema_migrations ORDER BY applied_at;" -c "SELECT count(*) AS pilot_tables FROM information_schema.tables WHERE table_schema='pilot';"
Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/health" | ConvertTo-Json -Depth 4
```
Observed results:
- Docker Vite build (`tsc --noEmit && vite build`): `1718` modules transformed, built in `5.53 s` (`dist/assets/index-DxnIPJAX.js`, `1,401.84 kB`).
- `drishti-migrate-1` applied `007_evaluation_ledger`; live `pilot.schema_migrations` contains `001` through `007` (`7` rows) and `53` tables in schema `pilot`.
- `GET http://127.0.0.1:8000/api/health` returned `mode: "pilot"`, `database: "ready"`, `model.status: "Model unavailable"`, `map_viewport: { lat: 19.239, lon: 73.13, zoom: 13 }`.
- `GET /citizen`, `/command`, `/rescue`, `/resources` all returned HTTP `200 OK`.

## 2. Verification Status Table

| Capability | Status | Basis and Conditions |
| --- | --- | --- |
| Live PostgreSQL 17 + PostGIS 3.7 schema `001`-`007` | Verified live | `7` migrations and `53` tables in `pilot` verified in `drishti-db-1` |
| Production React/TS/MapLibre build & 4 workspace routes | Verified live | `tsc --noEmit && vite build` (`1718` modules) and HTTP `200` on `/citizen`, `/command`, `/rescue`, `/resources` |
| Connected 4-module end-to-end scenario, release gates & 10 suites | Verified isolated | Passed `tools.release_gates` (`tests/harness.py` isolated DB, including rollback rehearsal) |
| OR-Tools fairness, lexicographic routing, triage & damage accounting | Verified isolated | Deterministic math & constraint invariants verified in `tests/integration.py` |
| `512x512x2` VV+VH U-Net pipeline timing (`n=30`) | Verified benchmark | CPU benchmark (`p95=2119.05 ms`), isolated synthetic tiles without trained Maharashtra weights |
| Multi-browser mobile HTTPS GPS & physical field arrival latency | Implemented, unverified live | Requires live TLS origin + field devices in supervised pilot |
| Trained Maharashtra flood segmentation checkpoint | Unavailable / unverified | No pinned local weights (`model.status: "Model unavailable"`) |
| Live IMD & Copernicus OAuth provider feeds | Unconfigured | Credentials intentionally omitted from `.env`; provider adapters report unconfigured/waiting cleanly |
