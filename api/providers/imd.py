"""India Meteorological Department (IMD) observation, warning, and 1h rainfall adapter."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import httpx
from .. import store

IST = timezone(timedelta(hours=5, minutes=30))
IMD_AWS_URL = "https://api.imd.gov.in/api/v1/aws_data"


def _hash_payload(payload) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf8")).hexdigest()


def parse_aws_rows(data) -> list[dict]:
    if isinstance(data, dict):
        data = data.get("data", [data])
    if not isinstance(data, list) or not any(isinstance(r, dict) and "ID" in r for r in data):
        raise ValueError("Expected IMD AWS records containing ID and STATION.")
    return [r for r in data if isinstance(r, dict) and "ID" in r]


def validate_aws_observation(row: dict, *, provider_label: str = "imd") -> dict:
    station_id = str(row.get("ID", "")).strip()
    station = str(row.get("STATION", "")).strip()
    if not station_id or not station:
        raise ValueError("IMD AWS record requires station ID and STATION name.")
    dt_str = f"{row['DATE']}T{row['TIME']}"
    dt = datetime.fromisoformat(dt_str)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    temp = float(row["CURR_TEMP"])
    if not math.isfinite(temp) or not (-90.0 <= temp <= 65.0):
        raise ValueError("Station temperature out of valid range (-90 to 65 C).")
    lat = row.get("LATITUDE")
    lon = row.get("LONGITUDE")
    lat_f = float(lat) if lat not in (None, "") else None
    lon_f = float(lon) if lon not in (None, "") else None
    return {
        "provider": provider_label,
        "source_record_id": f"imd_aws_{station_id}_{dt.isoformat()}",
        "observation_type": "aws_temperature",
        "observed_at": dt.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "valid_until": (dt + timedelta(hours=3)).astimezone(timezone.utc).isoformat(timespec="seconds"),
        "unit": "degC",
        "latitude": lat_f,
        "longitude": lon_f,
        "payload": {
            "station_id": station_id,
            "station": station,
            "temperature_c": temp,
            "source_time": dt.isoformat(),
            "kind": "observation",
        },
    }


def validate_rainfall_1h(row: dict, *, provider_label: str = "manual_import") -> dict:
    """Validate strictly 1-hour accumulated rainfall. Never derive 1h from daily totals."""
    if str(row.get("accumulation_interval", "1h")).lower() not in ("1h", "60m"):
        raise ValueError("Only explicit 1-hour rainfall accumulations are accepted.")
    value = float(row["rain_mm_1h"])
    iso = datetime.fromisoformat(str(row["observed_at"]))
    if not (math.isfinite(value) and value >= 0.0 and iso.tzinfo and str(row.get("station", "")).strip()):
        raise ValueError("Require nonnegative 1h rainfall, station name, and timezone-aware observed_at.")
    lat = float(row["latitude"]) if row.get("latitude") is not None else None
    lon = float(row["longitude"]) if row.get("longitude") is not None else None
    return {
        "provider": provider_label,
        "source_record_id": f"rain_1h_{row['station'].strip()}_{iso.isoformat()}",
        "observation_type": "rainfall_1h",
        "observed_at": iso.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "valid_until": (iso + timedelta(hours=2)).astimezone(timezone.utc).isoformat(timespec="seconds"),
        "unit": "mm/h",
        "latitude": lat,
        "longitude": lon,
        "payload": {
            "station": str(row["station"]).strip(),
            "source": str(row.get("source") or provider_label),
            "rain_mm_1h": value,
            "source_time": iso.isoformat(),
            "kind": "observation",
        },
    }


def validate_warning(row: dict, *, provider_label: str = "imd") -> dict:
    """Validate district/area weather warning with issue time, validity window, and geometry."""
    issue = datetime.fromisoformat(str(row["issued_at"]))
    valid_until = datetime.fromisoformat(str(row["valid_until"]))
    if issue.tzinfo is None or valid_until.tzinfo is None:
        raise ValueError("Warning timestamps must include timezone offsets.")
    if valid_until <= issue:
        raise ValueError("Warning valid_until must be after issued_at.")
    district = str(row.get("district") or "").strip()
    level = str(row.get("level") or "").strip()
    if not district or not level:
        raise ValueError("Warning requires district and level.")
    geom = row.get("geometry")
    return {
        "provider": provider_label,
        "source_record_id": f"warning_{district}_{issue.isoformat()}",
        "observation_type": "warning",
        "observed_at": issue.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "valid_until": valid_until.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "unit": "alert_level",
        "geometry": geom,
        "payload": {
            "district": district,
            "level": level,
            "headline": str(row.get("headline") or ""),
            "kind": "warning",
            "issued_at": issue.isoformat(),
            "valid_until": valid_until.isoformat(),
        },
    }


def store_observation(q, obs: dict, *, status: str = "ok", error_message: str | None = None) -> tuple[str, bool]:
    rec_hash = _hash_payload(obs["payload"])
    existing = q(
        "SELECT id FROM source_observations WHERE provider=%s AND source_record_id=%s AND record_hash=%s",
        (obs["provider"], obs["source_record_id"], rec_hash),
    ).fetchone()
    if existing:
        return existing["id"], False
    oid = store.new_id("obs")
    now = store.utcnow_iso()
    geom_json = None
    if obs.get("geometry"):
        geom_json = json.dumps(obs["geometry"])
    elif obs.get("latitude") is not None and obs.get("longitude") is not None:
        geom_json = json.dumps({"type": "Point", "coordinates": [obs["longitude"], obs["latitude"]]})

    if geom_json:
        q(
            """INSERT INTO source_observations
               (id, provider, source_record_id, record_hash, observation_type, status, observed_at, valid_until,
                fetched_at, coverage_bbox, geom, unit, quality_flag, payload_json, error_message)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326), %s, %s, %s, %s)""",
            (
                oid,
                obs["provider"],
                obs["source_record_id"],
                rec_hash,
                obs["observation_type"],
                status,
                obs.get("observed_at"),
                obs.get("valid_until"),
                now,
                json.dumps(obs.get("coverage_bbox")) if obs.get("coverage_bbox") else None,
                geom_json,
                obs.get("unit"),
                obs.get("quality_flag"),
                json.dumps(obs["payload"], default=str),
                error_message,
            ),
        )
    else:
        q(
            """INSERT INTO source_observations
               (id, provider, source_record_id, record_hash, observation_type, status, observed_at, valid_until,
                fetched_at, coverage_bbox, geom, unit, quality_flag, payload_json, error_message)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, %s, %s, %s, %s)""",
            (
                oid,
                obs["provider"],
                obs["source_record_id"],
                rec_hash,
                obs["observation_type"],
                status,
                obs.get("observed_at"),
                obs.get("valid_until"),
                now,
                json.dumps(obs.get("coverage_bbox")) if obs.get("coverage_bbox") else None,
                obs.get("unit"),
                obs.get("quality_flag"),
                json.dumps(obs["payload"], default=str),
                error_message,
            ),
        )
    return oid, True


def fetch_open_meteo_forecast(*, lat: float, lon: float, area_name: str = "Configured AOI", timeout: float = 15.0) -> dict:
    """Optional separately labeled Open-Meteo modeled forecast. Never labeled as an IMD observation."""
    resp = httpx.get(
        "https://api.open-meteo.com/v1/forecast",
        params={"latitude": lat, "longitude": lon, "hourly": "precipitation", "forecast_days": 1, "timezone": "UTC"},
        timeout=timeout,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Open-Meteo returned HTTP {resp.status_code}.")
    data = resp.json()
    now_iso = store.utcnow_iso()
    times = data.get("hourly", {}).get("time", [])
    prec = data.get("hourly", {}).get("precipitation", [])
    return {
        "provider": "open_meteo",
        "source_record_id": f"openmeteo_{lat:.3f}_{lon:.3f}_{times[0] if times else now_iso}",
        "kind": "forecast",
        "issued_at": now_iso,
        "valid_from": times[0] + ":00Z" if times else now_iso,
        "valid_until": (times[-1] + ":00Z") if times else now_iso,
        "area_name": area_name,
        "latitude": lat,
        "longitude": lon,
        "payload": {
            "label": "Open-Meteo modeled forecast (not an IMD observation)",
            "hourly_time_utc": times[:12],
            "hourly_precipitation_mm": prec[:12],
        },
    }


def store_weather_forecast(q, item: dict) -> tuple[str, bool]:
    existing = q(
        "SELECT id FROM weather_forecasts WHERE provider=%s AND source_record_id=%s",
        (item["provider"], item["source_record_id"]),
    ).fetchone()
    if existing:
        return existing["id"], False
    wid = store.new_id("wfc")
    now = store.utcnow_iso()
    geom_json = None
    if item.get("geometry"):
        geom_json = json.dumps(item["geometry"])
    elif item.get("latitude") is not None and item.get("longitude") is not None:
        geom_json = json.dumps({"type": "Point", "coordinates": [item["longitude"], item["latitude"]]})
    if geom_json:
        q(
            """INSERT INTO weather_forecasts
               (id, provider, source_record_id, kind, issued_at, valid_from, valid_until, fetched_at, area_name, payload_json, geom)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326))""",
            (wid, item["provider"], item["source_record_id"], item["kind"], item["issued_at"], item["valid_from"], item["valid_until"], now, item.get("area_name"), json.dumps(item["payload"]), geom_json),
        )
    else:
        q(
            """INSERT INTO weather_forecasts
               (id, provider, source_record_id, kind, issued_at, valid_from, valid_until, fetched_at, area_name, payload_json, geom)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULL)""",
            (wid, item["provider"], item["source_record_id"], item["kind"], item["issued_at"], item["valid_from"], item["valid_until"], now, item.get("area_name"), json.dumps(item["payload"])),
        )
    return wid, True


def fetch_imd_aws(*, header_name: str, header_value: str, state_id: int = 21, station_id: str | None = None, timeout: float = 20.0) -> list[dict]:
    if not header_value:
        raise RuntimeError("IMD_HEADER_VALUE is not configured.")
    resp = httpx.get(
        IMD_AWS_URL,
        params={"sid": state_id},
        headers={header_name: header_value},
        timeout=timeout,
    )
    if resp.status_code == 429:
        retry = resp.headers.get("Retry-After", "60")
        raise RuntimeError(f"IMD rate limit (HTTP 429). Retry-After: {retry}s")
    if resp.status_code != 200:
        raise RuntimeError(f"IMD API returned HTTP {resp.status_code}.")
    rows = parse_aws_rows(resp.json())
    if station_id:
        rows = [r for r in rows if str(r.get("ID")) == str(station_id)]
    return [validate_aws_observation(r, provider_label="imd") for r in rows]
