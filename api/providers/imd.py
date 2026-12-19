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


# --- Additional IMD API v1 endpoints (official schemas supplied by operator) ---

IMD_CITY_FORECAST_LOC_URL = "https://api.imd.gov.in/api/v1/cityforecastloc"
IMD_CURRENT_WX_URL = "https://api.imd.gov.in/api/v1/current_wx"
IMD_DISTRICT_NOWCAST_URL = "https://api.imd.gov.in/api/v1/districtnowcast"
IMD_DISTRICT_RAINFALL_URL = "https://api.imd.gov.in/api/v1/districtrainfall"
IMD_DISTRICT_WARNING_URL = "https://api.imd.gov.in/api/v1/districtwarning"
IMD_DISTRICT_RAIN_FORECAST_5D_URL = "https://api.imd.gov.in/api/v1/state_district_rainfall_forecast"
IMD_BASIN_QPF_URL = "https://api.imd.gov.in/api/v1/basinqpf"

# Note the two DIFFERENT color conventions in IMD v1 docs:
NOWCAST_COLOR_MAP = {"1": "Green", "2": "Yellow", "3": "Orange", "4": "Red"}
DISTRICT_WARNING_COLOR_MAP = {"1": "Red", "2": "Orange", "3": "Yellow", "4": "Green"}
DISTRICT_WARNING_CODE_MAP = {
    "1": "No Warning",
    "2": "Heavy Rain",
    "3": "Heavy Snow",
    "4": "Thunderstorm & Lightning, Squall etc",
    "5": "Hailstorm",
    "6": "Dust Storm",
    "7": "Dust Raising Winds",
    "8": "Strong Surface Winds",
    "9": "Heat Wave",
    "10": "Hot Day",
    "11": "Warm Night",
    "12": "Cold Wave",
    "13": "Cold Day",
    "14": "Ground Frost",
    "15": "Fog",
    "16": "Very Heavy Rain",
    "17": "Extremely Heavy Rain",
}
RAINFALL_CATEGORY_MAP = {
    "LE": "Large Excess (>= +60%)",
    "E": "Excess (+20% to +59%)",
    "N": "Normal (-19% to +19%)",
    "D": "Deficient (-59% to -20%)",
    "LD": "Large Deficient (-99% to -60%)",
    "NR": "No Rain (-100%)",
    "ND": "No Data",
}


def _safe_float(val) -> float | None:
    if val in (None, "", "NA", "ND", "-"):
        return None
    try:
        f = float(str(val).strip().rstrip("%"))
        return f if math.isfinite(f) else None
    except ValueError:
        return None


def _parse_hhmm_utc_or_ist(date_str: str, hhmm: str | None, *, tz=IST) -> datetime | None:
    if not date_str:
        return None
    s = str(hhmm or "").strip().replace(":", "")
    if len(s) == 4 and s.isdigit():
        hh, mm = int(s[:2]), int(s[2:])
    else:
        hh, mm = 0, 0
    try:
        base = datetime.fromisoformat(str(date_str).strip()[:10])
        return base.replace(hour=hh, minute=mm, tzinfo=tz)
    except ValueError:
        return None


def validate_current_wx(row: dict, *, provider_label: str = "imd") -> dict:
    """Validate IMD current_wx record; keeps 24h rainfall separate from hourly rates."""
    station_id = str(row.get("Station Id") or row.get("ID") or "").strip()
    station = str(row.get("Station") or row.get("STATION") or "").strip()
    if not station_id or not station:
        raise ValueError("IMD current_wx requires 'Station Id' and 'Station'.")
    date_s = str(row.get("Date of Observation") or "").strip()
    time_s = str(row.get("Time of Observation") or "00:00").strip()
    obs_dt = _parse_hhmm_utc_or_ist(date_s, time_s, tz=timezone.utc)
    if obs_dt is None:
        raise ValueError(f"Invalid current_wx timestamp: {date_s} {time_s}")
    rain_24h = _safe_float(row.get("Last 24 hrs Rainfall"))
    return {
        "provider": provider_label,
        "source_record_id": f"imd_current_wx_{station_id}_{obs_dt.isoformat()}",
        "observation_type": "current_wx",
        "observed_at": obs_dt.isoformat(timespec="seconds"),
        "valid_until": (obs_dt + timedelta(hours=3)).isoformat(timespec="seconds"),
        "unit": "degC",
        "payload": {
            "kind": "observation",
            "station_id": station_id,
            "station": station,
            "temperature_c": _safe_float(row.get("Temperature")),
            "mslp_hpa": _safe_float(row.get("M.S.L.P")),
            "wind_speed_kmph": _safe_float(row.get("Wind Speed")),
            "wind_direction_code": str(row.get("Wind Direction") or "").strip() or None,
            "humidity_pct": _safe_float(row.get("Humidity")),
            "weather_code": str(row.get("Weather Code") or "").strip() or None,
            "nebulosity_oktas": _safe_float(row.get("Nebulosity")),
            "rainfall_24h_mm": rain_24h,
            "rainfall_interval": "24h",
            "note": "24-hour accumulation is context only; never converted to 1-hour rainfall or street inundation.",
        },
    }


def validate_district_nowcast(row: dict, *, provider_label: str = "imd") -> dict:
    """Validate IMD districtnowcast record (color: 1=Green, 2=Yellow, 3=Orange, 4=Red)."""
    district = str(row.get("Station") or row.get("District") or "").strip()
    date_s = str(row.get("Date") or "").strip()
    if not district or not date_s:
        raise ValueError("IMD districtnowcast requires 'Station' and 'Date'.")
    issued = _parse_hhmm_utc_or_ist(date_s, row.get("toi"), tz=IST)
    valid_until = _parse_hhmm_utc_or_ist(date_s, row.get("Vupto"), tz=IST)
    if issued is None:
        raise ValueError(f"Invalid districtnowcast date: {date_s}")
    if valid_until is not None and valid_until < issued:
        valid_until = valid_until + timedelta(days=1)
    color_code = str(row.get("color") or "").strip()
    return {
        "provider": provider_label,
        "source_record_id": f"imd_nowcast_{district}_{issued.isoformat()}",
        "observation_type": "nowcast",
        "observed_at": issued.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "valid_until": (valid_until or (issued + timedelta(hours=3))).astimezone(timezone.utc).isoformat(timespec="seconds"),
        "unit": "alert_level",
        "payload": {
            "kind": "nowcast",
            "district": district,
            "color_code": color_code,
            "severity_color": NOWCAST_COLOR_MAP.get(color_code, "Unknown"),
            "message": str(row.get("message") or "").strip(),
            "categories": {f"Cat{i}": row.get(f"Cat{i}") for i in range(1, 20) if row.get(f"Cat{i}") not in (None, "", 0, "0")},
            "geographic_scale": "district",
        },
    }


def validate_district_rainfall(row: dict, *, provider_label: str = "imd") -> dict:
    """Validate IMD districtrainfall preserving daily/weekly/cumulative/monthly intervals."""
    district = str(row.get("District") or "").strip()
    date_s = str(row.get("Date") or "").strip()
    obj_id = str(row.get("OBJ_ID") or district).strip()
    if not district or not date_s:
        raise ValueError("IMD districtrainfall requires 'District' and 'Date'.")
    obs_dt = _parse_hhmm_utc_or_ist(date_s, "0830", tz=IST)
    if obs_dt is None:
        raise ValueError(f"Invalid districtrainfall date: {date_s}")
    daily_cat = str(row.get("Daily Category") or "").strip().upper()
    return {
        "provider": provider_label,
        "source_record_id": f"imd_dist_rain_{obj_id}_{date_s}",
        "observation_type": "rainfall_district",
        "observed_at": obs_dt.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "valid_until": (obs_dt + timedelta(hours=24)).astimezone(timezone.utc).isoformat(timespec="seconds"),
        "unit": "mm/24h",
        "payload": {
            "kind": "observation",
            "obj_id": obj_id,
            "district": district,
            "accumulation_interval": "daily_24h",
            "daily_actual_mm": _safe_float(row.get("Daily Actual")),
            "daily_normal_mm": _safe_float(row.get("Daily Normal")),
            "daily_departure_pct": str(row.get("Daily Departure Per") or "").strip() or None,
            "daily_category": daily_cat or None,
            "daily_category_label": RAINFALL_CATEGORY_MAP.get(daily_cat, "Unspecified"),
            "weekly_actual_mm": _safe_float(row.get("Weekly Actual")),
            "monthly_actual_mm": _safe_float(row.get("Monthly Actual")),
            "cumulative_actual_mm": _safe_float(row.get("Cumulative Actual")),
            "geographic_scale": "district",
            "note": "District daily rainfall is context only; cannot establish street-level inundation or road passability.",
        },
    }


def validate_district_warning(row: dict, *, provider_label: str = "imd") -> dict:
    """Validate IMD districtwarning (color: 1=Red, 2=Orange, 3=Yellow, 4=Green — reversed from nowcast!)."""
    district = str(row.get("District") or "").strip()
    date_s = str(row.get("Date") or "").strip()
    obj_id = str(row.get("Obj_id") or district).strip()
    if not district or not date_s:
        raise ValueError("IMD districtwarning requires 'District' and 'Date'.")
    issued = _parse_hhmm_utc_or_ist(date_s, row.get("UTC"), tz=timezone.utc)
    if issued is None:
        raise ValueError(f"Invalid districtwarning date: {date_s}")
    days = []
    for i in range(1, 6):
        raw_codes = str(row.get(f"Day_{i}") or "").strip()
        codes = [c.strip() for c in raw_codes.split(",") if c.strip()]
        cc = str(row.get(f"Day{i}_Color") or "").strip()
        days.append(
            {
                "day": i,
                "codes": codes,
                "labels": [DISTRICT_WARNING_CODE_MAP.get(c, f"Code {c}") for c in codes],
                "color_code": cc or None,
                "severity_color": DISTRICT_WARNING_COLOR_MAP.get(cc, "Unknown"),
            }
        )
    return {
        "provider": provider_label,
        "source_record_id": f"imd_dist_warn_{obj_id}_{issued.isoformat()}",
        "observation_type": "warning",
        "observed_at": issued.isoformat(timespec="seconds"),
        "valid_until": (issued + timedelta(days=1)).isoformat(timespec="seconds"),
        "unit": "alert_level",
        "payload": {
            "kind": "warning",
            "obj_id": obj_id,
            "district": district,
            "day1_color": days[0]["severity_color"],
            "day1_warnings": days[0]["labels"],
            "days": days,
            "geographic_scale": "district",
        },
    }


def validate_city_forecast(row: dict, *, provider_label: str = "imd") -> dict:
    """Validate IMD cityforecastloc 7-day forecast (separate from observations)."""
    code = str(row.get("Station_Code") or "").strip()
    name = str(row.get("Station_Name") or "").strip()
    date_s = str(row.get("Date") or "").strip()
    if not code or not date_s:
        raise ValueError("IMD cityforecastloc requires 'Station_Code' and 'Date'.")
    issued = _parse_hhmm_utc_or_ist(date_s, "0830", tz=IST)
    if issued is None:
        raise ValueError(f"Invalid cityforecastloc date: {date_s}")
    return {
        "provider": provider_label,
        "source_record_id": f"imd_cityfc_{code}_{date_s}",
        "kind": "forecast",
        "issued_at": issued.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "valid_from": issued.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "valid_until": (issued + timedelta(days=7)).astimezone(timezone.utc).isoformat(timespec="seconds"),
        "area_name": name or code,
        "latitude": _safe_float(row.get("Latitude")),
        "longitude": _safe_float(row.get("Longitude")),
        "payload": {
            "station_code": code,
            "station_name": name,
            "past_24h_rainfall_mm": _safe_float(row.get("Past_24_hrs_Rainfall")),
            "today_forecast": row.get("Todays_Forecast"),
            "days": [
                {
                    "day": d,
                    "max_c": _safe_float(row.get(f"Day_{d}_Max_Temp")),
                    "min_c": _safe_float(row.get(f"Day_{d}_Min_temp")),
                    "forecast": row.get(f"Day_{d}_Forecast"),
                }
                for d in range(2, 8)
            ],
        },
    }


def validate_district_rainfall_forecast_5d(row: dict, *, provider_label: str = "imd") -> dict:
    district = str(row.get("District") or "").strip()
    date_s = str(row.get("date_obs") or "").strip()
    obj_id = str(row.get("Obj_id") or district).strip()
    if not district or not date_s:
        raise ValueError("IMD state_district_rainfall_forecast requires 'District' and 'date_obs'.")
    issued = _parse_hhmm_utc_or_ist(date_s, "0830", tz=IST)
    if issued is None:
        raise ValueError(f"Invalid forecast date: {date_s}")
    return {
        "provider": provider_label,
        "source_record_id": f"imd_dist_rf5_{obj_id}_{date_s}",
        "kind": "forecast",
        "issued_at": issued.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "valid_from": issued.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "valid_until": (issued + timedelta(days=5)).astimezone(timezone.utc).isoformat(timespec="seconds"),
        "area_name": f"{district}, {row.get('State') or ''}".strip(", "),
        "payload": {
            "obj_id": obj_id,
            "district": district,
            "state": row.get("State"),
            "days": [
                {
                    "day": i,
                    "color": row.get(f"day{i}_color"),
                    "distribution": row.get(f"day{i}_distribution"),
                    "distribution_pct": row.get(f"day{i}_distribution_percentage"),
                }
                for i in range(1, 6)
            ],
        },
    }


def validate_basin_qpf(row: dict, *, provider_label: str = "imd") -> dict:
    obj_id = str(row.get("Obj_Id") or row.get("Basin") or "").strip()
    date_s = str(row.get("Date") or "").strip()
    if not obj_id or not date_s:
        raise ValueError("IMD basinqpf requires 'Obj_Id' and 'Date'.")
    issued = _parse_hhmm_utc_or_ist(date_s, "0830", tz=IST)
    if issued is None:
        raise ValueError(f"Invalid basinqpf date: {date_s}")
    return {
        "provider": provider_label,
        "source_record_id": f"imd_basin_qpf_{obj_id}_{date_s}",
        "kind": "forecast",
        "issued_at": issued.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "valid_from": issued.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "valid_until": (issued + timedelta(days=5)).astimezone(timezone.utc).isoformat(timespec="seconds"),
        "area_name": str(row.get("SubBasin") or row.get("Basin") or obj_id),
        "payload": {
            "obj_id": obj_id,
            "fmo": row.get("FMO"),
            "basin": row.get("Basin"),
            "sub_basin": row.get("SubBasin"),
            "area_sq_km": _safe_float(row.get("Area (Sq. Km.)")),
            "aap": row.get("AAP"),
            "days": {f"day{i}": row.get(f"Day{i}") for i in range(1, 6)},
        },
    }


def fetch_imd_endpoint(
    url: str,
    *,
    header_name: str,
    header_value: str,
    params: dict | None = None,
    timeout: float = 20.0,
) -> list[dict]:
    """Fetch any authorized IMD API v1 JSON endpoint with honest 401/429 handling."""
    if not header_value:
        raise RuntimeError("IMD_HEADER_VALUE is not configured.")
    resp = httpx.get(url, params=params or {}, headers={header_name: header_value}, timeout=timeout)
    if resp.status_code == 401:
        raise RuntimeError("IMD API rejected credentials (HTTP 401).")
    if resp.status_code == 429:
        retry = resp.headers.get("Retry-After", "60")
        raise RuntimeError(f"IMD rate limit (HTTP 429). Retry-After: {retry}s")
    if resp.status_code != 200:
        raise RuntimeError(f"IMD API returned HTTP {resp.status_code}.")
    data = resp.json()
    if isinstance(data, dict):
        return data.get("data", [data])
    return data if isinstance(data, list) else []
