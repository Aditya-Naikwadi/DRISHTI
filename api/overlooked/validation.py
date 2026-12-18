"""Input validation, timezone normalization (UTC storage / IST display), and PII/raster guards."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import shutil
from .. import assessment, geo

ROOT = Path(__file__).resolve().parent.parent.parent
PRIVATE_RASTER_DIR = ROOT / "imports" / "private_rasters"
IST_TZ = timezone(timedelta(hours=5, minutes=30))

ALLOWED_DATA_MODES = ("exercise", "replay", "live")
ALLOWED_CONNECTIVITY = ("available", "limited", "outage", "unknown")
ALLOWED_FEED_HEALTH = ("healthy", "degraded", "failed", "incomplete", "stale", "unknown")
ALLOWED_TEAM_SCOPES = ("community_wide", "single_household", "passing_vehicle", "road_check")
ALLOWED_TEAM_OUTCOMES = ("contact_confirmed", "needs_help", "unable_to_reach", "unverified")
ALLOWED_EVAC_SCOPES = ("community_wide", "partial", "unknown")
ALLOWED_EVAC_STATUS = ("complete", "partial", "none", "conflicting")

FORBIDDEN_PII_KEYS = {
    "phone",
    "mobile",
    "email",
    "household_lat",
    "household_lon",
    "household_coordinates",
    "address",
    "street_address",
    "house_no",
    "aadhaar",
    "person_name",
    "full_name",
    "citizen_name",
}


def parse_utc(val: str | datetime | None, *, field_name: str = "timestamp") -> datetime:
    if val is None or val == "":
        raise ValueError(f"Missing required timezone-aware timestamp: {field_name}")
    if isinstance(val, datetime):
        if val.tzinfo is None:
            raise ValueError(f"{field_name} must include timezone information.")
        return val.astimezone(timezone.utc)
    s = str(val).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        raise ValueError(f"{field_name} must include timezone offset or 'Z': {val}")
    return dt.astimezone(timezone.utc)


def optional_utc(val: str | datetime | None, *, field_name: str = "timestamp") -> datetime | None:
    if val is None or val == "":
        return None
    return parse_utc(val, field_name=field_name)


def format_ist(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(IST_TZ).strftime("%Y-%m-%d %H:%M IST")


def reject_pii(obj: dict, *, context: str = "record") -> None:
    if not isinstance(obj, dict):
        return
    for k in obj.keys():
        if str(k).lower() in FORBIDDEN_PII_KEYS:
            raise ValueError(f"Prohibited PII or household coordinate field '{k}' in {context}.")


def validate_raster_file(path: str | Path, *, class_map: dict | None = None, is_context_only: bool = False) -> Path:
    p = Path(path)
    if not p.exists() or not p.is_file():
        raise ValueError(f"Raster file not found: {p}")
    ext = p.suffix.lower()
    if ext not in (".tif", ".tiff"):
        raise ValueError(f"Flood input must be a georeferenced GeoTIFF (.tif/.tiff), never screenshot/PNG ({ext}).")
    if is_context_only:
        return p
    if class_map:
        expected_keys = {str(k) for k in class_map.keys()}
        if "1" not in expected_keys and 1 not in class_map:
            raise ValueError("Classified flood mask must document class '1' (flood).")
    return p


def stage_private_raster(src_path: Path, *, incident_id: str, record_id: str) -> tuple[Path, str]:
    """Copy raster outside public static directories and return (private_path, sha256)."""
    PRIVATE_RASTER_DIR.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(src_path.read_bytes()).hexdigest()
    safe_inc = "".join(c for c in incident_id if c.isalnum() or c in ("_", "-"))
    dest = PRIVATE_RASTER_DIR / f"{safe_inc}_{digest[:16]}.tif"
    if not dest.exists():
        shutil.copy2(src_path, dest)
    return dest, digest


def validate_settlement_feature(feat: dict, idx: int) -> dict:
    if not isinstance(feat, dict) or feat.get("type") != "Feature":
        raise ValueError(f"Settlement feature #{idx} must be a GeoJSON Feature.")
    props = feat.get("properties") or {}
    reject_pii(props, context=f"settlement[{idx}]")
    cid = str(props.get("community_id") or feat.get("id") or "").strip()
    if not cid:
        raise ValueError(f"Settlement feature #{idx} missing required community_id.")
    name = str(props.get("name") or f"Settlement {cid}").strip()
    geom = feat.get("geometry")
    assessment.validate_geojson_geometry(geom, "EPSG:4326")
    if geom["type"] not in ("Polygon", "MultiPolygon"):
        raise ValueError(f"Settlement {cid} geometry must be Polygon or MultiPolygon (got {geom['type']}).")
    pop = props.get("population_total")
    if pop is not None:
        pop = int(pop)
        if pop < 0:
            raise ValueError(f"Settlement {cid} population_total cannot be negative.")
    ref_year = props.get("reference_year")
    if ref_year is not None:
        ref_year = int(ref_year)
    return {
        "community_id": cid,
        "name": name,
        "population_total": pop,
        "source": str(props.get("source") or "authorized_settlement_import"),
        "reference_year": ref_year,
        "representative_point": bool(props.get("representative_point", False)),
        "geometry": geom,
    }


def validate_sos_record(rec: dict, idx: int, *, default_source: str = "authorized_sos_feed") -> dict:
    reject_pii(rec, context=f"sos[{idx}]")
    src = str(rec.get("source") or default_source).strip()
    if "sachet" in src.lower() or rec.get("cap_alert"):
        raise ValueError("SACHET / CAP hazard bulletins are alerts, not citizen SOS requests.")
    eid = str(rec.get("event_id") or "").strip()
    if not eid:
        raise ValueError(f"SOS record #{idx} missing stable event_id.")
    obs = parse_utc(rec.get("observed_at"), field_name=f"sos[{idx}].observed_at")
    st = str(rec.get("status") or "open").lower()
    if st not in ("open", "acknowledged", "resolved", "cancelled"):
        raise ValueError(f"Invalid SOS status '{st}'.")
    lat = rec.get("latitude")
    lon = rec.get("longitude")
    geom = rec.get("geometry")
    if geom is None and lat is not None and lon is not None:
        geo.validate_coords(float(lat), float(lon))
        geom = {"type": "Point", "coordinates": [float(lon), float(lat)]}
    elif geom is not None:
        assessment.validate_geojson_geometry(geom, "EPSG:4326")
        if geom["type"] == "Point":
            lon, lat = float(geom["coordinates"][0]), float(geom["coordinates"][1])
    return {
        "source": src,
        "event_id": eid,
        "community_id": str(rec["community_id"]) if rec.get("community_id") else None,
        "status": st,
        "observed_at": obs.isoformat(timespec="seconds"),
        "latitude": float(lat) if lat is not None else None,
        "longitude": float(lon) if lon is not None else None,
        "geometry": geom,
        "provenance": str(rec.get("provenance") or src),
    }


def validate_team_observation(rec: dict, idx: int, *, default_source: str = "field_team") -> dict:
    reject_pii(rec, context=f"team_obs[{idx}]")
    cid = str(rec.get("community_id") or "").strip()
    if not cid:
        raise ValueError(f"Team observation #{idx} missing community_id.")
    ver = str(rec.get("verified_status") or "verified").lower()
    scope = str(rec.get("scope") or "").lower()
    outcome = str(rec.get("outcome") or "").lower()
    if ver not in ("verified", "unverified", "disputed"):
        raise ValueError(f"Invalid verified_status: {ver}")
    if scope not in ALLOWED_TEAM_SCOPES:
        raise ValueError(f"Invalid team scope: {scope}")
    if outcome not in ALLOWED_TEAM_OUTCOMES:
        raise ValueError(f"Invalid team outcome: {outcome}")
    obs = parse_utc(rec.get("observed_at"), field_name=f"team_obs[{idx}].observed_at")
    lat = rec.get("latitude")
    lon = rec.get("longitude")
    if lat is not None and lon is not None:
        geo.validate_coords(float(lat), float(lon))
    return {
        "record_id": str(rec.get("record_id") or f"tobs_{cid}_{obs.isoformat()}"),
        "source": str(rec.get("source") or default_source),
        "community_id": cid,
        "team_id": str(rec.get("team_id") or "field_team_unknown"),
        "verified_status": ver,
        "scope": scope,
        "outcome": outcome,
        "notes": str(rec.get("notes") or "")[:400] or None,
        "observed_at": obs.isoformat(timespec="seconds"),
        "valid_until": optional_utc(rec.get("valid_until"), field_name="valid_until").isoformat(timespec="seconds")
        if rec.get("valid_until")
        else None,
        "latitude": float(lat) if lat is not None else None,
        "longitude": float(lon) if lon is not None else None,
        "provenance": str(rec.get("provenance") or default_source),
    }


def validate_comms_record(rec: dict, idx: int, *, default_source: str = "comms_monitor") -> dict:
    reject_pii(rec, context=f"comms[{idx}]")
    cid = str(rec.get("community_id") or "").strip()
    if not cid:
        raise ValueError(f"Comms record #{idx} missing community_id.")
    lc = str(rec.get("local_connectivity") or "unknown").lower()
    fh = str(rec.get("feed_health") or "unknown").lower()
    if lc not in ALLOWED_CONNECTIVITY:
        raise ValueError(f"Invalid local_connectivity: {lc}")
    if fh not in ALLOWED_FEED_HEALTH:
        raise ValueError(f"Invalid feed_health: {fh}")
    obs = parse_utc(rec.get("observed_at") or rec.get("heartbeat_at"), field_name=f"comms[{idx}].observed_at")
    hb = optional_utc(rec.get("heartbeat_at"), field_name=f"comms[{idx}].heartbeat_at")
    return {
        "record_id": str(rec.get("record_id") or f"comms_{cid}_{obs.isoformat()}"),
        "source": str(rec.get("source") or default_source),
        "community_id": cid,
        "local_connectivity": lc,
        "feed_health": fh,
        "heartbeat_at": hb.isoformat(timespec="seconds") if hb else None,
        "coverage_window_ok": bool(rec.get("coverage_window_ok", fh == "healthy")),
        "observed_at": obs.isoformat(timespec="seconds"),
        "valid_until": optional_utc(rec.get("valid_until"), field_name="valid_until").isoformat(timespec="seconds")
        if rec.get("valid_until")
        else None,
        "provenance": str(rec.get("provenance") or default_source),
    }


def validate_evacuation_record(rec: dict, idx: int, *, default_source: str = "evacuation_register") -> dict:
    reject_pii(rec, context=f"evacuation[{idx}]")
    cid = str(rec.get("community_id") or "").strip()
    if not cid:
        raise ValueError(f"Evacuation record #{idx} missing community_id.")
    scope = str(rec.get("scope") or "unknown").lower()
    status = str(rec.get("status") or "none").lower()
    if scope not in ALLOWED_EVAC_SCOPES:
        raise ValueError(f"Invalid evacuation scope: {scope}")
    if status not in ALLOWED_EVAC_STATUS:
        raise ValueError(f"Invalid evacuation status: {status}")
    obs = parse_utc(rec.get("observed_at"), field_name=f"evacuation[{idx}].observed_at")
    cnt = rec.get("recorded_count")
    if cnt is not None:
        cnt = int(cnt)
        if cnt < 0:
            raise ValueError("recorded_count cannot be negative.")
    return {
        "record_id": str(rec.get("record_id") or f"evac_{cid}_{obs.isoformat()}"),
        "source": str(rec.get("source") or default_source),
        "community_id": cid,
        "scope": scope,
        "status": status,
        "recorded_count": cnt,
        "verified": bool(rec.get("verified", False)),
        "observed_at": obs.isoformat(timespec="seconds"),
        "valid_until": optional_utc(rec.get("valid_until"), field_name="valid_until").isoformat(timespec="seconds")
        if rec.get("valid_until")
        else None,
        "provenance": str(rec.get("provenance") or default_source),
    }
