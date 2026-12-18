# DRISHTI Pilot Data Sources & Provider Contracts

Every externally sourced value is stored in PostgreSQL/PostGIS (`pilot.source_observations`, `pilot.weather_forecasts`, `pilot.sentinel_scenes`, `pilot.water_analyses`) with provider ID, source record ID, payload hash, observation/acquisition timestamp, receipt (`fetched_at`) timestamp, validity period, geometry/coverage, unit, and quality flag. Missing credentials keep providers in `"Not configured"` / `"Waiting for data"` states without falling back to synthetic defaults.

## 1. Citizen & Responder Field Reports

- Public intake: `POST /api/reports` (client idempotency key, SHA-256-hashed tracking secret, consented GPS accuracy/pin/landmark/unknown, Marathi/Hindi/English/mixed text).
- Field road/inspection evidence: `POST /api/roads/observations`, `POST /api/roads/{edge_id}/verify`, `POST /api/assets/{asset_id}/inspections`.
- Privacy: raw messages, tracking secrets, contact preferences, and exact report positions stay out of public layers and outbox broadcasts.

## 2. Sentinel-1 GRD & Water Segmentation Pipeline

- Copernicus Data Space Catalog & S1-GRD: https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Data/S1GRD.html
- `WaterUNet` (`api/water_ai.py`): requires matched `VV` and `VH` GeoTIFF bands, overlap tiling (`512x512`, overlap `32`) with feather blending, and pinned SHA-256 checksum (`model_runs.checksum_sha256`). Missing `VH` returns HTTP `422`. Missing weights display `"Model unavailable"`.
- Display bins (`Estimated new-water coverage`, 250 m grid): `coverage_ratio < 0.5` -> gray hatching (`Unknown`); `0%` valid -> transparent (`No new water detected`, never `"safe"`); `(0%, 10%]` -> `#FEE5D9`; `(10%, 30%]` -> `#FCAE91`; `(30%, 60%]` -> `#FB6A4A`; `(60%, 100%]` -> `#A50F15`.

## 3. India Meteorological Department (IMD) & Optional Open-Meteo

- IMD API reference: https://api.imd.gov.in/public/api_reference.html (`sid=21` Maharashtra filter).
- Keeps station observations (`rainfall_1h`, `aws_temperature`), issued/valid warning polygons, and optional Open-Meteo forecasts (`OPEN_METEO_ENABLED=true`, labeled modeled forecast) separated without deriving 1-hour rainfall from temperature or daily totals.

## 4. OpenStreetMap (OSM) & Supply Chain Records

- OSM copyright: https://www.openstreetmap.org/copyright (ODbL 1.0); tile attribution preserved in `MapLibreView.tsx` without scraping or bulk-caching public tiles.
- Imported OSM road edges (`pilot.road_edges`) preserve node/way IDs, `oneway`, `bridge`/`tunnel`/`embankment`, `level`, `max_weight_kg`, `max_width_m`, `height_m`, `access_rule`, and `turn_restrictions`.
- Supply ledger (`pilot.inventories`, `pilot.vehicles`, `pilot.allocation_runs`, `pilot.shipments`, `pilot.supply_ledger`) separates physically present depot stock, reservations, in-transit cargo, confirmed deliveries, and physical returns.
