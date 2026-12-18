"""Copernicus Sentinel-1 GRD Catalog & aligned backscatter change adapter."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import httpx
from .. import store

TOKEN_URL = "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
CATALOG_URL = "https://sh.dataspace.copernicus.eu/api/v1/catalog/1.0.0/search"
PROCESS_URL = "https://sh.dataspace.copernicus.eu/api/v1/process"


def get_oauth_token(client_id: str, client_secret: str, timeout: float = 20.0) -> str:
    if not client_id or not client_secret:
        raise RuntimeError("COPERNICUS_CLIENT_ID and COPERNICUS_CLIENT_SECRET are required.")
    resp = httpx.post(
        TOKEN_URL,
        data={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
        },
        timeout=timeout,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Copernicus authentication failed with HTTP {resp.status_code}.")
    return resp.json()["access_token"]


def search_s1_grd_catalog(
    token: str,
    *,
    bbox: list[float],
    start_iso: str,
    end_iso: str,
    limit: int = 20,
    max_pages: int = 3,
    timeout: float = 30.0,
) -> list[dict]:
    features: list[dict] = []
    next_token = None
    for _ in range(max_pages):
        body: dict = {
            "bbox": bbox,
            "datetime": f"{start_iso}/{end_iso}",
            "collections": ["sentinel-1-grd"],
            "limit": limit,
        }
        if next_token:
            body["next"] = next_token
        resp = httpx.post(
            CATALOG_URL,
            headers={"Authorization": f"Bearer {token}"},
            json=body,
            timeout=timeout,
        )
        if resp.status_code == 429:
            raise RuntimeError(f"Copernicus Catalog rate limit (HTTP 429). Retry-After: {resp.headers.get('Retry-After', '60')}s")
        if resp.status_code != 200:
            raise RuntimeError(f"Copernicus Catalog returned HTTP {resp.status_code}.")
        payload = resp.json()
        features.extend(payload.get("features", []))
        next_token = (payload.get("context") or {}).get("next")
        if not next_token:
            break
    return features


def persist_catalog_scenes(q, features: list[dict]) -> int:
    """Persist Sentinel-1 catalog footprints and metadata into sentinel_scenes without overwriting staged paths."""
    inserted = 0
    now = store.utcnow_iso()
    for f in features:
        pid = str(f.get("id") or "").strip()
        props = f.get("properties", {})
        if not pid or not props.get("datetime"):
            continue
        exists = q("SELECT id FROM sentinel_scenes WHERE product_id=%s", (pid,)).fetchone()
        if exists:
            continue
        geom_json = json.dumps(f["geometry"]) if f.get("geometry") else None
        sid = store.new_id("s1")
        if geom_json:
            q(
                """INSERT INTO sentinel_scenes
                   (id, product_id, mission, acquisition_time, relative_orbit, orbit_direction, instrument_mode,
                    polarizations_json, footprint_geojson, geom, bbox_json, metadata_json, status, fetched_at)
                   VALUES (%s, %s, 'Sentinel-1', %s, %s, %s, %s, %s, %s, ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326), %s, %s, 'cataloged', %s)""",
                (
                    sid, pid, props["datetime"], props.get("sat:relative_orbit"), props.get("sat:orbit_state"),
                    props.get("sar:instrument_mode"), json.dumps(props.get("sar:polarizations") or []),
                    geom_json, geom_json, json.dumps(f.get("bbox")), json.dumps(props), now,
                ),
            )
        else:
            q(
                """INSERT INTO sentinel_scenes
                   (id, product_id, mission, acquisition_time, relative_orbit, orbit_direction, instrument_mode,
                    polarizations_json, metadata_json, status, fetched_at)
                   VALUES (%s, %s, 'Sentinel-1', %s, %s, %s, %s, %s, %s, 'cataloged', %s)""",
                (
                    sid, pid, props["datetime"], props.get("sat:relative_orbit"), props.get("sat:orbit_state"),
                    props.get("sar:instrument_mode"), json.dumps(props.get("sar:polarizations") or []),
                    json.dumps(props), now,
                ),
            )
        inserted += 1
    return inserted


def select_comparable_pair(features: list[dict]) -> tuple[dict, dict] | None:
    """Select latest pair sharing relative orbit, orbit direction, instrument mode, and polarization."""
    groups: dict[tuple, list[dict]] = {}
    for f in features:
        props = f.get("properties", {})
        key = (
            props.get("sat:relative_orbit"),
            props.get("sat:orbit_state"),
            props.get("sar:instrument_mode"),
            tuple(props.get("sar:polarizations") or []),
        )
        if None in key[:3]:
            continue
        groups.setdefault(key, []).append(f)

    best_pair = None
    best_after = ""
    for items in groups.values():
        if len(items) < 2:
            continue
        items.sort(key=lambda x: x["properties"].get("datetime", ""))
        after = items[-1]
        before = items[-2]
        if after["properties"].get("datetime", "") > best_after:
            best_after = after["properties"].get("datetime", "")
            best_pair = (before, after)
    return best_pair


def compute_radar_change(
    before_path: Path,
    after_path: Path,
    *,
    threshold_db: float = -17.0,
    before_time: str,
    after_time: str,
    provider: str = "sentinel1",
    permanent_water_path: Path | None = None,
) -> dict:
    """Compute aligned dB radar water-change statistics and WGS84 coverage/candidate polygon."""
    import numpy as np
    import rasterio
    import rasterio.warp

    with rasterio.open(before_path) as a, rasterio.open(after_path) as b:
        if not (
            a.crs
            and a.crs.is_projected
            and a.crs.linear_units_factor[1] == 1.0
            and a.crs == b.crs
            and a.shape == b.shape
            and a.transform == b.transform
            and a.count == b.count == 1
        ):
            raise ValueError("Need two aligned, single-band, projected metre GeoTIFF grids.")

        t = a.transform
        pixel_area_m2 = abs(t.a * t.e - t.d * t.b)
        count = 0
        valid = 0
        perm_water_excluded = 0
        min_r, max_r, min_c, max_c = a.height, -1, a.width, -1

        perm_ds = rasterio.open(permanent_water_path) if permanent_water_path else None
        try:
            for _, window in a.block_windows(1):
                x = a.read(1, masked=True, window=window).astype(float).filled(np.nan)
                y = b.read(1, masked=True, window=window).astype(float).filled(np.nan)
                ok = np.isfinite(x) & np.isfinite(y)
                if perm_ds is not None:
                    pw = perm_ds.read(1, masked=True, window=window).filled(0) > 0
                    perm_water_excluded += int(np.count_nonzero(ok & pw))
                    ok = ok & (~pw)
                changed = ok & (x > threshold_db) & (y <= threshold_db)
                c_num = int(np.count_nonzero(changed))
                if c_num > 0:
                    rs, cs = np.where(changed)
                    min_r = min(min_r, int(window.row_off + rs.min()))
                    max_r = max(max_r, int(window.row_off + rs.max()))
                    min_c = min(min_c, int(window.col_off + cs.min()))
                    max_c = max(max_c, int(window.col_off + cs.max()))
                count += c_num
                valid += int(ok.sum())
        finally:
            if perm_ds is not None:
                perm_ds.close()

        if not valid:
            raise ValueError("No valid overlapping pixels between scenes.")

        # Transform scene bounds and candidate extent to EPSG:4326
        scene_wgs84 = rasterio.warp.transform_bounds(a.crs, "EPSG:4326", *a.bounds)
        if max_r >= min_r and max_c >= min_c:
            x0, y0 = t * (min_c, max_r + 1)
            x1, y1 = t * (max_c + 1, min_r)
            cand_wgs84 = rasterio.warp.transform_bounds(a.crs, "EPSG:4326", min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
            poly_coords = [[
                [cand_wgs84[0], cand_wgs84[1]],
                [cand_wgs84[2], cand_wgs84[1]],
                [cand_wgs84[2], cand_wgs84[3]],
                [cand_wgs84[0], cand_wgs84[3]],
                [cand_wgs84[0], cand_wgs84[1]],
            ]]
            candidate_geom = {"type": "Polygon", "coordinates": poly_coords}
        else:
            candidate_geom = None

    total_pixels = a.width * a.height
    excluded_pixels = total_pixels - valid
    candidate_km2 = round(count * pixel_area_m2 / 1e6, 6)
    excluded_km2 = round(excluded_pixels * pixel_area_m2 / 1e6, 6)
    after_dt = datetime.fromisoformat(str(after_time).replace("Z", "+00:00"))
    if after_dt.tzinfo is None:
        after_dt = after_dt.replace(tzinfo=timezone.utc)

    payload = {
        "before_file": before_path.name,
        "after_file": after_path.name,
        "before_time": before_time,
        "after_time": after_time,
        "method": "aligned_db_threshold_cross",
        "threshold_db": threshold_db,
        "crs": str(a.crs),
        "valid_pixels": valid,
        "excluded_pixels": excluded_pixels,
        "permanent_water_excluded_pixels": perm_water_excluded,
        "candidate_km2": candidate_km2,
        "excluded_area_km2": excluded_km2,
        "uncertainty": "Exploratory radar backscatter threshold; validate shadows and permanent water before operational conclusions.",
        "display_label": "Latest available scene",
    }
    rec_id = f"s1_{before_time}_{after_time}_{threshold_db}"
    rec_hash = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf8")).hexdigest()
    return {
        "provider": provider,
        "source_record_id": rec_id,
        "record_hash": rec_hash,
        "observation_type": "flood_change",
        "observed_at": after_dt.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "coverage_bbox": list(scene_wgs84),
        "geometry": candidate_geom,
        "unit": "km2",
        "quality_flag": f"excluded_pixels:{excluded_pixels}",
        "payload": payload,
    }


def store_sentinel_observation(q, obs: dict, *, status: str = "ok") -> tuple[str, bool]:
    existing = q(
        "SELECT id FROM source_observations WHERE provider=%s AND source_record_id=%s AND record_hash=%s",
        (obs["provider"], obs["source_record_id"], obs["record_hash"]),
    ).fetchone()
    if existing:
        return existing["id"], False
    oid = store.new_id("obs")
    now = store.utcnow_iso()
    geom_json = json.dumps(obs["geometry"]) if obs.get("geometry") else None
    if geom_json:
        q(
            """INSERT INTO source_observations
               (id, provider, source_record_id, record_hash, observation_type, status, observed_at, valid_until,
                fetched_at, coverage_bbox, geom, unit, quality_flag, payload_json, error_message)
               VALUES (%s, %s, %s, %s, %s, %s, %s, NULL, %s, %s, ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326), %s, %s, %s, NULL)""",
            (
                oid,
                obs["provider"],
                obs["source_record_id"],
                obs["record_hash"],
                obs["observation_type"],
                status,
                obs["observed_at"],
                now,
                json.dumps(obs["coverage_bbox"]),
                geom_json,
                obs["unit"],
                obs["quality_flag"],
                json.dumps(obs["payload"]),
            ),
        )
    else:
        q(
            """INSERT INTO source_observations
               (id, provider, source_record_id, record_hash, observation_type, status, observed_at, valid_until,
                fetched_at, coverage_bbox, geom, unit, quality_flag, payload_json, error_message)
               VALUES (%s, %s, %s, %s, %s, %s, %s, NULL, %s, %s, NULL, %s, %s, %s, NULL)""",
            (
                oid,
                obs["provider"],
                obs["source_record_id"],
                obs["record_hash"],
                obs["observation_type"],
                status,
                obs["observed_at"],
                now,
                json.dumps(obs["coverage_bbox"]),
                obs["unit"],
                obs["quality_flag"],
                json.dumps(obs["payload"]),
            ),
        )
    return oid, True
