"""GIS dashboard endpoints: manifest (ETag/304), layers, raster tiles, inspector, route planning/approval, sources health, and read-only replay."""

from datetime import datetime
import hashlib
import json
from pathlib import Path
from typing import Literal
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from . import assessment, auth, geo, logic, ml, planner, routing, store, water_ai

router = APIRouter(prefix="/api")


def _parse_bbox(bbox_str: str | None) -> list[float] | None:
    if not bbox_str:
        return None
    parts = [float(x.strip()) for x in bbox_str.split(",")]
    if len(parts) != 4:
        raise HTTPException(422, "bbox must be min_lon,min_lat,max_lon,max_lat")
    return parts


def _age_seconds(iso: str | None) -> int | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return max(0, int((store.utcnow() - dt).total_seconds()))
    except Exception:
        return None


class RoutePlanIn(BaseModel):
    incident_id: str
    mission_id: str | None = None
    origin_lat: float = Field(ge=-90, le=90)
    origin_lon: float = Field(ge=-180, le=180)
    dest_lat: float | None = Field(None, ge=-90, le=90)
    dest_lon: float | None = Field(None, ge=-180, le=180)
    target_type: Literal["point", "shelter", "depot", "teams"] = "point"
    mode: Literal["road", "boat"] = "road"
    vehicle_type: Literal["any", "ambulance", "boat_trailer", "bus", "truck"] = "any"
    expected_evidence_version: int | None = None
    model_config = ConfigDict(extra="forbid")


class RouteApproveIn(BaseModel):
    version_num: int = Field(ge=1)
    rationale: str = Field(min_length=2, max_length=500)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RoadObsV2In(BaseModel):
    edge_id: str | None = None
    incident_id: str | None = None
    status: Literal["passable", "obstructed", "closed", "flooded", "inspection_required"]
    confidence: Literal["reported", "confirmed", "disputed", "expired"] = "reported"
    affected_direction: str | None = Field(None, max_length=40)
    vehicle_class: str | None = Field(None, max_length=60)
    location_accuracy_m: float | None = Field(None, ge=0, le=100000)
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    observed_at: str
    expires_at: str | None = None
    notes: str = Field(min_length=2, max_length=500)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReplayCreateIn(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    hazard_type: str = Field(default="flood", max_length=40)
    description: str = Field(min_length=2, max_length=500)
    frames: list[dict] = Field(min_length=1)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


@router.get("/map/manifest")
def map_manifest(
    incident_id: str | None = Query(default=None),
    bbox: str | None = Query(default=None),
    time_start: str | None = Query(default=None),
    time_end: str | None = Query(default=None),
    if_none_match: str = Header(default=""),
    user=Depends(auth.current_user),
):
    _parse_bbox(bbox)
    if time_start:
        assessment._parse_dt(time_start)
    if time_end:
        assessment._parse_dt(time_end)
    cfg = store.settings()
    poll_ms = int(cfg.get("MANIFEST_POLL_MS", "5000"))

    with store.connect(False) as q:
        if incident_id:
            auth.check_incident_access(q, user, incident_id)

        latest_evt = q("SELECT COALESCE(MAX(id), 0) AS id FROM outbox_events").fetchone()["id"]
        if time_start and time_end:
            latest_ana = q(
                "SELECT * FROM water_analyses WHERE status='completed' AND captured_at >= %s AND captured_at <= %s ORDER BY completed_at DESC LIMIT 1",
                (time_start, time_end),
            ).fetchone()
        else:
            latest_ana = q(
                "SELECT * FROM water_analyses WHERE status='completed' ORDER BY completed_at DESC LIMIT 1"
            ).fetchone()
        running_job = q(
            "SELECT id, tile_key, queued_at, started_at FROM tile_jobs WHERE status IN ('queued', 'running') ORDER BY queued_at ASC LIMIT 1"
        ).fetchone()
        latest_weather = q(
            "SELECT provider, observation_type, observed_at, valid_until, fetched_at FROM source_observations WHERE observation_type IN ('aws_temperature','rainfall_1h','warning') ORDER BY fetched_at DESC LIMIT 1"
        ).fetchone()
        latest_fc = q(
            "SELECT provider, kind, issued_at, valid_until, fetched_at FROM weather_forecasts ORDER BY fetched_at DESC LIMIT 1"
        ).fetchone()
        latest_road = q("SELECT MAX(observed_at) AS t FROM road_observations").fetchone()["t"]
        edge_count = q("SELECT COUNT(*) AS n FROM road_edges").fetchone()["n"]
        latest_asmt = (
            q("SELECT * FROM assessments WHERE incident_id=%s AND status='completed' ORDER BY revision DESC LIMIT 1", (incident_id,)).fetchone()
            if incident_id
            else None
        )
        latest_hf = q("SELECT COALESCE(MAX(version), 0) AS v, COUNT(*) AS n FROM hazard_features").fetchone()
        latest_insp = q("SELECT COALESCE(MAX(version), 0) AS v, COUNT(*) AS n FROM field_inspections").fetchone()

        attention_now = []
        if latest_ana and float(latest_ana.get("new_water_km2") or 0) > 0:
            attention_now.append(
                {
                    "kind": "new_water",
                    "label": "Estimated new water detected",
                    "detail": f"{latest_ana['new_water_km2']} km² ({'Experimental radar change' if latest_ana['is_experimental'] else latest_ana['model_version']})",
                    "observed_at": str(latest_ana["captured_at"]),
                    "age_seconds": _age_seconds(str(latest_ana["captured_at"])),
                    "reason": "Derived from latest comparable radar acquisition pair.",
                }
            )
        if incident_id:
            urgent_reps = q(
                "SELECT id, help_type, received_at FROM citizen_reports WHERE incident_id=%s AND danger_reported=TRUE AND status IN ('received','reviewed')",
                (incident_id,),
            ).fetchall()
            for ur in urgent_reps[:10]:
                attention_now.append(
                    {
                        "kind": "urgent_report",
                        "label": f"Unresolved urgent {ur['help_type']} report",
                        "detail": ur["id"],
                        "observed_at": str(ur["received_at"]),
                        "age_seconds": _age_seconds(str(ur["received_at"])),
                        "reason": "Citizen reported immediate danger; pending mission resolution.",
                    }
                )
            blocked_roads = q(
                "SELECT id, edge_id, status, observed_at, notes FROM road_observations WHERE (incident_id=%s OR incident_id IS NULL) AND status IN ('closed','flooded','obstructed','inspection_required') ORDER BY observed_at DESC LIMIT 10",
                (incident_id,),
            ).fetchall()
            for br in blocked_roads:
                attention_now.append(
                    {
                        "kind": "blocked_road",
                        "label": f"Road {br['status']}",
                        "detail": br.get("notes") or br.get("edge_id") or br["id"],
                        "observed_at": str(br["observed_at"]),
                        "age_seconds": _age_seconds(str(br["observed_at"])),
                        "reason": "Active hazard or closure excludes dependent routes.",
                    }
                )
            vq = planner.build_verification_queue(q, incident_id=incident_id)
            for chk in vq.get("checks", [])[:5]:
                attention_now.append(
                    {
                        "kind": "verification_check",
                        "label": f"Missing road/field check: {chk['check_key']}",
                        "detail": chk["description"],
                        "observed_at": chk["oldest_pending_at"],
                        "age_seconds": _age_seconds(chk["oldest_pending_at"]),
                        "reason": f"Unblocks {chk['newly_eligible_count']} pending mission(s) ({chk['highest_urgency']} urgency).",
                    }
                )

    ana_summary = (
        {
            "status": "completed",
            "id": latest_ana["id"],
            "model_version": latest_ana["model_version"],
            "is_experimental": bool(latest_ana["is_experimental"]),
            "label": "Experimental radar change" if latest_ana["is_experimental"] else f"Water U-Net {latest_ana['model_version']}",
            "captured_at": str(latest_ana["captured_at"]) if latest_ana["captured_at"] else None,
            "completed_at": str(latest_ana["completed_at"]) if latest_ana["completed_at"] else None,
            "new_water_km2": latest_ana["new_water_km2"],
            "persistent_water_km2": latest_ana["persistent_water_km2"],
            "excluded_km2": latest_ana["excluded_km2"],
            "mask_tile_url": f"/api/map/tiles/{latest_ana['id']}/{{z}}/{{x}}/{{y}}.png?layer=water_mask",
            "backscatter_tile_url": f"/api/map/tiles/{latest_ana['id']}/{{z}}/{{x}}/{{y}}.png?layer=backscatter",
        }
        if latest_ana
        else {"status": "No prior analysis", "id": None}
    )

    version_tuple = {
        "evt": int(latest_evt),
        "ana": latest_ana["id"] if latest_ana else None,
        "ana_v": latest_ana["version"] if latest_ana else 0,
        "job": running_job["id"] if running_job else None,
        "road": str(latest_road or ""),
        "edges": int(edge_count),
        "wx": str(latest_weather["fetched_at"]) if latest_weather else "",
        "fc": str(latest_fc["fetched_at"]) if latest_fc else "",
        "inc": incident_id or "",
        "asmt": latest_asmt["id"] if latest_asmt else None,
        "asmt_r": latest_asmt["revision"] if latest_asmt else 0,
        "hf_n": int(latest_hf["n"]),
        "hf_v": int(latest_hf["v"]),
        "insp_n": int(latest_insp["n"]),
        "insp_v": int(latest_insp["v"]),
    }
    etag = '"' + hashlib.sha256(json.dumps(version_tuple, sort_keys=True).encode("utf8")).hexdigest()[:24] + '"'
    if if_none_match and if_none_match.strip() == etag:
        return Response(status_code=304, headers={"ETag": etag})

    asmt_summary = assessment.format_assessment_row(latest_asmt) if latest_asmt else None
    body = {
        "etag": etag,
        "manifest_poll_ms": poll_ms,
        "server_time": store.utcnow_iso(),
        "cursor": int(latest_evt),
        "analysis": ana_summary,
        "assessment": asmt_summary,
        "pending_job": dict(running_job) if running_job else None,
        "weather_observed_at": str(latest_weather["observed_at"]) if latest_weather else None,
        "weather_fetched_at": str(latest_weather["fetched_at"]) if latest_weather else None,
        "forecast_issued_at": str(latest_fc["issued_at"]) if latest_fc else None,
        "bins": water_ai.DEFAULT_BINS,
        "layers": {
            "grid": f"/api/map/layers/grid?incident_id={incident_id or ''}",
            "roads": f"/api/map/layers/roads?incident_id={incident_id or ''}",
            "observations": f"/api/map/layers/observations?incident_id={incident_id or ''}",
            "warnings": f"/api/map/layers/warnings?incident_id={incident_id or ''}",
            "stations": f"/api/map/layers/stations?incident_id={incident_id or ''}",
            "routes": f"/api/map/layers/routes?incident_id={incident_id or ''}",
            "operations": f"/api/map/layers/operations?incident_id={incident_id or ''}",
            "assets": f"/api/map/layers/assets?incident_id={incident_id or ''}",
            "hazards_candidate": f"/api/map/layers/hazards_candidate?incident_id={incident_id or ''}",
            "hazards_verified": f"/api/map/layers/hazards_verified?incident_id={incident_id or ''}",
            "inspections": f"/api/map/layers/inspections?incident_id={incident_id or ''}",
        },
        "attention_now": attention_now,
    }
    return Response(
        content=json.dumps(body, default=str),
        media_type="application/json",
        headers={"ETag": etag},
    )


@router.get("/map/layers/{layer}")
def map_layer(
    layer: Literal[
        "grid",
        "roads",
        "observations",
        "warnings",
        "stations",
        "routes",
        "operations",
        "persistent_water",
        "coverage_unknown",
        "assets",
        "hazards_candidate",
        "hazards_verified",
        "inspections",
    ],
    incident_id: str | None = Query(default=None),
    bbox: str | None = Query(default=None),
    analysis_id: str | None = Query(default=None),
    user=Depends(auth.current_user),
):
    box = _parse_bbox(bbox)
    features = []
    with store.connect(False) as q:
        if incident_id:
            auth.check_incident_access(q, user, incident_id)

        if layer in ("grid", "coverage_unknown", "persistent_water"):
            ana_id = analysis_id
            if not ana_id:
                row = q("SELECT id FROM water_analyses WHERE status='completed' ORDER BY completed_at DESC LIMIT 1").fetchone()
                ana_id = row["id"] if row else None
            if ana_id:
                rows = q("SELECT * FROM grid_cells WHERE analysis_id=%s", (ana_id,)).fetchall()
                for r in rows:
                    if layer == "coverage_unknown" and r["confidence_flag"] != "insufficient_coverage":
                        continue
                    if layer == "persistent_water" and not r["has_persistent_water"]:
                        continue
                    geom = json.loads(r["geometry_geojson"])
                    if box and not any(geo.point_in_bbox(pt[1], pt[0], box) for pt in geom["coordinates"][0]):
                        continue
                    features.append(
                        {
                            "type": "Feature",
                            "id": r["id"],
                            "geometry": geom,
                            "properties": {
                                "cell_id": r["id"],
                                "analysis_id": ana_id,
                                "cell_size_m": r["cell_size_m"],
                                "valid_area_m2": r["valid_area_m2"],
                                "new_water_area_m2": r["new_water_area_m2"],
                                "coverage_ratio": r["coverage_ratio"],
                                "new_water_share": r["new_water_share"],
                                "bin_label": r["bin_label"],
                                "color_hex": r["color_hex"],
                                "has_persistent_water": bool(r["has_persistent_water"]),
                                "confidence_flag": r["confidence_flag"],
                            },
                        }
                    )
        elif layer == "roads":
            obs_rows = q("SELECT edge_id, status, confidence, observed_at FROM road_observations ORDER BY observed_at DESC").fetchall()
            latest_obs = {}
            for o in obs_rows:
                if o["edge_id"] and o["edge_id"] not in latest_obs:
                    latest_obs[o["edge_id"]] = o
            edges = q("SELECT id, name, highway_type, oneway, is_bridge, length_m, risk_band, ST_AsGeoJSON(geom) AS gj FROM road_edges LIMIT 1500").fetchall()
            for e in edges:
                if not e["gj"]:
                    continue
                geom = json.loads(e["gj"])
                o = latest_obs.get(e["id"])
                features.append(
                    {
                        "type": "Feature",
                        "id": e["id"],
                        "geometry": geom,
                        "properties": {
                            "edge_id": e["id"],
                            "name": e["name"],
                            "highway_type": e["highway_type"],
                            "oneway": bool(e["oneway"]),
                            "is_bridge": bool(e["is_bridge"]),
                            "length_m": e["length_m"],
                            "risk_band": e["risk_band"],
                            "obs_status": o["status"] if o else "unverified",
                            "obs_confidence": o["confidence"] if o else None,
                            "obs_time": str(o["observed_at"]) if o else None,
                        },
                    }
                )
        elif layer == "observations":
            rows = q("SELECT id, edge_id, status, confidence, observed_at, notes, latitude, longitude FROM road_observations WHERE latitude IS NOT NULL ORDER BY observed_at DESC LIMIT 200").fetchall()
            for r in rows:
                features.append(
                    {
                        "type": "Feature",
                        "id": r["id"],
                        "geometry": {"type": "Point", "coordinates": [r["longitude"], r["latitude"]]},
                        "properties": {k: v for k, v in dict(r).items() if k not in ("latitude", "longitude")},
                    }
                )
        elif layer == "warnings":
            rows = q("SELECT id, provider, observation_type, status, observed_at, valid_until, payload_json, ST_AsGeoJSON(geom) AS gj FROM source_observations WHERE observation_type='warning' AND geom IS NOT NULL ORDER BY observed_at DESC LIMIT 50").fetchall()
            for r in rows:
                features.append(
                    {
                        "type": "Feature",
                        "id": r["id"],
                        "geometry": json.loads(r["gj"]),
                        "properties": {
                            "provider": r["provider"],
                            "status": r["status"],
                            "observed_at": str(r["observed_at"]),
                            "valid_until": str(r["valid_until"]),
                            **json.loads(r["payload_json"] or "{}"),
                        },
                    }
                )
        elif layer == "stations":
            rows = q("SELECT id, provider, observation_type, status, observed_at, valid_until, payload_json, ST_AsGeoJSON(geom) AS gj FROM source_observations WHERE observation_type IN ('aws_temperature','rainfall_1h') AND geom IS NOT NULL ORDER BY observed_at DESC LIMIT 100").fetchall()
            for r in rows:
                features.append(
                    {
                        "type": "Feature",
                        "id": r["id"],
                        "geometry": json.loads(r["gj"]),
                        "properties": {
                            "provider": r["provider"],
                            "observation_type": r["observation_type"],
                            "status": r["status"],
                            "observed_at": str(r["observed_at"]),
                            **json.loads(r["payload_json"] or "{}"),
                        },
                    }
                )
        elif layer == "routes" and incident_id:
            rows = q("SELECT id, mission_id, version_num, status, geometry_geojson, distance_m, estimated_minutes, rank_label, safety_note FROM route_versions WHERE incident_id=%s AND status='valid'", (incident_id,)).fetchall()
            for r in rows:
                features.append(
                    {
                        "type": "Feature",
                        "id": r["id"],
                        "geometry": json.loads(r["geometry_geojson"]),
                        "properties": {k: v for k, v in dict(r).items() if k != "geometry_geojson"},
                    }
                )
        elif layer == "operations" and incident_id:
            # Role-scoped operational markers: shelters/depots/missions/teams (SOS only for command/admin)
            for m in q("SELECT id, title, location_name, urgency, status, latitude, longitude FROM missions WHERE incident_id=%s AND latitude IS NOT NULL", (incident_id,)).fetchall():
                features.append(
                    {
                        "type": "Feature",
                        "id": m["id"],
                        "geometry": {"type": "Point", "coordinates": [m["longitude"], m["latitude"]]},
                        "properties": {"kind": "mission", "title": m["title"], "status": m["status"], "urgency": m["urgency"]},
                    }
                )
            for s in q("SELECT id, name, site_type, capacity, latitude, longitude, verified_at FROM sites WHERE incident_id=%s AND latitude IS NOT NULL", (incident_id,)).fetchall():
                features.append(
                    {
                        "type": "Feature",
                        "id": s["id"],
                        "geometry": {"type": "Point", "coordinates": [s["longitude"], s["latitude"]]},
                        "properties": {"kind": s["site_type"], "name": s["name"], "capacity": s["capacity"], "verified_at": str(s["verified_at"]) if s["verified_at"] else None},
                    }
                )
            for t in q("SELECT id, name, status, last_lat, last_lon, last_fix_at FROM teams WHERE incident_id=%s AND sharing_consent=TRUE AND last_lat IS NOT NULL", (incident_id,)).fetchall():
                features.append(
                    {
                        "type": "Feature",
                        "id": t["id"],
                        "geometry": {"type": "Point", "coordinates": [t["last_lon"], t["last_lat"]]},
                        "properties": {"kind": "team", "name": t["name"], "status": t["status"], "last_fix_at": str(t["last_fix_at"])},
                    }
                )
        elif layer == "assets" and incident_id:
            insp_rows = q(
                "SELECT asset_id, observed_condition, verification_status, observed_at FROM field_inspections WHERE incident_id=%s AND verification_status <> 'superseded' ORDER BY observed_at DESC",
                (incident_id,),
            ).fetchall()
            latest_insp = {}
            for ir in insp_rows:
                if ir["asset_id"] not in latest_insp:
                    latest_insp[ir["asset_id"]] = ir
            for a in q("SELECT * FROM assets WHERE incident_id=%s", (incident_id,)).fetchall():
                li = latest_insp.get(a["id"])
                features.append(
                    {
                        "type": "Feature",
                        "id": a["id"],
                        "geometry": json.loads(a["geometry_geojson"]),
                        "properties": {
                            "asset_id": a["id"],
                            "external_asset_id": a["external_asset_id"],
                            "asset_type": a["asset_type"],
                            "name": a["name"],
                            "criticality": a["criticality"],
                            "occupancy_status": a["occupancy_status"],
                            "condition": li["observed_condition"] if li else "uninspected",
                            "verification_status": li["verification_status"] if li else "uninspected",
                        },
                    }
                )
        elif layer in ("hazards_candidate", "hazards_verified"):
            target_statuses = ("proposed", "disputed") if layer == "hazards_candidate" else ("reviewed", "confirmed")
            sql_hf = (
                "SELECT * FROM hazard_features WHERE review_status IN (%s,%s) AND (incident_id=%s OR incident_id IS NULL) ORDER BY observed_at DESC LIMIT 200"
                if incident_id
                else "SELECT * FROM hazard_features WHERE review_status IN (%s,%s) ORDER BY observed_at DESC LIMIT 200"
            )
            hf_params = (*target_statuses, incident_id) if incident_id else target_statuses
            for hf in q(sql_hf, hf_params).fetchall():
                features.append(
                    {
                        "type": "Feature",
                        "id": hf["id"],
                        "geometry": json.loads(hf["geometry_geojson"]),
                        "properties": {
                            "hazard_id": hf["id"],
                            "hazard_type": hf["hazard_type"],
                            "source_type": hf["source_type"],
                            "classification": hf["classification"],
                            "review_status": hf["review_status"],
                            "method": hf["method"],
                            "observed_at": str(hf["observed_at"]),
                            "valid_until": str(hf["valid_until"]) if hf.get("valid_until") else None,
                            "version": int(hf["version"]),
                        },
                    }
                )
        elif layer == "inspections" and incident_id:
            rows = q(
                """SELECT fi.*, a.name AS asset_name, a.asset_type, a.geometry_geojson
                   FROM field_inspections fi
                   JOIN assets a ON a.id=fi.asset_id
                   WHERE fi.incident_id=%s AND fi.verification_status <> 'superseded'
                   ORDER BY fi.observed_at DESC LIMIT 300""",
                (incident_id,),
            ).fetchall()
            for r in rows:
                g = json.loads(r["geometry_geojson"])
                coords = g["coordinates"][0][0] if g["type"] == "Polygon" else (g["coordinates"][0] if g["type"] == "LineString" else g["coordinates"])
                if isinstance(coords[0], list):
                    coords = coords[0]
                features.append(
                    {
                        "type": "Feature",
                        "id": r["id"],
                        "geometry": {"type": "Point", "coordinates": coords[:2]},
                        "properties": {
                            "inspection_id": r["id"],
                            "asset_id": r["asset_id"],
                            "asset_name": r["asset_name"],
                            "asset_type": r["asset_type"],
                            "observed_condition": r["observed_condition"],
                            "verification_status": r["verification_status"],
                            "service_interruption": r["service_interruption"],
                            "observed_at": str(r["observed_at"]),
                            "version": int(r["version"]),
                        },
                    }
                )

    return {"type": "FeatureCollection", "features": features}


@router.get("/map/tiles/{analysis_id}/{z}/{x}/{y}.png")
def map_raster_tile(
    analysis_id: str,
    z: int,
    x: int,
    y: int,
    layer: Literal["water_mask", "backscatter"] = Query(default="water_mask"),
    if_none_match: str = Header(default=""),
):
    with store.connect(False) as q:
        row = q("SELECT id, version, raster_tile_dir FROM water_analyses WHERE id=%s", (analysis_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Analysis not found")
    etag = f'"{analysis_id}-{row["version"]}-{layer}-{z}-{x}-{y}"'
    if if_none_match and if_none_match.strip() == etag:
        return Response(status_code=304, headers={"ETag": etag})
    tdir = Path(row["raster_tile_dir"]) if row.get("raster_tile_dir") else None
    png = water_ai.render_analysis_tile_png(tdir, analysis_id, layer=layer)
    return Response(
        content=png,
        media_type="image/png",
        headers={"ETag": etag, "Cache-Control": "public, max-age=3600"},
    )


@router.get("/map/inspect")
def map_inspect(
    incident_id: str | None = Query(default=None),
    cell_id: str | None = Query(default=None),
    edge_id: str | None = Query(default=None),
    asset_id: str | None = Query(default=None),
    hazard_id: str | None = Query(default=None),
    user=Depends(auth.current_user),
):
    with store.connect(False) as q:
        if incident_id:
            auth.check_incident_access(q, user, incident_id)
        if cell_id:
            cell = q("SELECT * FROM grid_cells WHERE id=%s", (cell_id,)).fetchone()
            if not cell:
                raise HTTPException(404, "Grid cell not found")
            ana = q("SELECT * FROM water_analyses WHERE id=%s", (cell["analysis_id"],)).fetchone()
            return {
                "target": "grid_cell",
                "cell": {k: v for k, v in dict(cell).items() if k not in ("geom", "geometry_geojson")},
                "analysis": {
                    "id": ana["id"],
                    "model_version": ana["model_version"],
                    "is_experimental": bool(ana["is_experimental"]),
                    "captured_at": str(ana["captured_at"]),
                    "completed_at": str(ana["completed_at"]),
                    "uncertainty": json.loads(ana["uncertainty_summary"] or "{}"),
                },
                "note": "Transparent cells mean no new water detected under adequate valid coverage; they never declare an area safe.",
            }
        if edge_id:
            edge = q("SELECT * FROM road_edges WHERE id=%s", (edge_id,)).fetchone()
            if not edge:
                raise HTTPException(404, "Road edge not found")
            obs = q("SELECT * FROM road_observations WHERE edge_id=%s ORDER BY observed_at DESC LIMIT 10", (edge_id,)).fetchall()
            affected = []
            if incident_id:
                for rv in q("SELECT id, mission_id, version_num, status, edge_ids_json FROM route_versions WHERE incident_id=%s AND status='valid'", (incident_id,)).fetchall():
                    if edge_id in json.loads(rv["edge_ids_json"] or "[]"):
                        affected.append({"route_version_id": rv["id"], "mission_id": rv["mission_id"], "version_num": rv["version_num"]})
            return {
                "target": "road_edge",
                "edge": {k: v for k, v in dict(edge).items() if k != "geom"},
                "observations": [dict(o) for o in obs],
                "affected_active_routes": affected,
                "decision_rule": "Excluded if closed, flooded, obstructed, disputed, or overlapping confirmed flood polygon without confirmed elevated bridge clearance.",
            }
        if asset_id:
            asset = q("SELECT * FROM assets WHERE id=%s", (asset_id,)).fetchone()
            if not asset:
                raise HTTPException(404, "Asset not found")
            if incident_id and asset["incident_id"] != incident_id:
                raise HTTPException(403, "Asset belongs to another incident")
            auth.check_incident_access(q, user, asset["incident_id"])
            insps = q("SELECT * FROM field_inspections WHERE asset_id=%s ORDER BY observed_at DESC", (asset_id,)).fetchall()
            return {
                "target": "asset",
                "asset": {k: v for k, v in dict(asset).items() if k not in ("geom", "geometry_geojson")},
                "inspections": [dict(i) for i in insps],
                "note": "Intersecting hazard indicates potential exposure only; verified field inspection is required before counting confirmed damage.",
            }
        if hazard_id:
            hf = q("SELECT * FROM hazard_features WHERE id=%s", (hazard_id,)).fetchone()
            if not hf:
                raise HTTPException(404, "Hazard feature not found")
            if hf.get("incident_id"):
                auth.check_incident_access(q, user, hf["incident_id"])
            return {
                "target": "hazard_feature",
                "hazard": {k: v for k, v in dict(hf).items() if k not in ("geom", "geometry_geojson")},
                "note": "Proposed or model-estimated hazard features remain separate from human-confirmed hazards until reviewed.",
            }
        raise HTTPException(422, "Provide cell_id, edge_id, asset_id, or hazard_id")


@router.post("/roads/observations")
def create_road_obs_v2(body: RoadObsV2In, user=Depends(auth.require_roles("admin", "command", "rescue"))):
    from .main import HUB, _commit_events

    geo.validate_coords(body.latitude, body.longitude)
    if body.status == "passable" and body.confidence == "confirmed" and user["role"] not in ("admin", "command"):
        raise HTTPException(403, "Authorized command/admin inspection required to confirm reopening.")
    effective_confidence = body.confidence
    if body.status in ("closed", "flooded", "obstructed") and body.confidence == "confirmed" and user["role"] not in ("admin", "command"):
        effective_confidence = "reported"
    now = store.utcnow_iso()
    oid = store.new_id("robs")
    with store.connect(True) as q:
        if body.incident_id:
            auth.check_incident_access(q, user, body.incident_id)
        verified_by = user["id"] if effective_confidence == "confirmed" and user["role"] in ("admin", "command") else None
        verified_at = now if verified_by else None
        if body.latitude is not None and body.longitude is not None:
            q(
                """INSERT INTO road_observations
                   (id, edge_id, incident_id, status, confidence, affected_direction, vehicle_class, location_accuracy_m,
                    latitude, longitude, geom, observed_at, expires_at, notes, reported_by, verified_by, verified_at, version)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,ST_SetSRID(ST_MakePoint(%s,%s),4326),%s,%s,%s,%s,%s,%s,1)""",
                (oid, body.edge_id, body.incident_id, body.status, effective_confidence, body.affected_direction, body.vehicle_class, body.location_accuracy_m, body.latitude, body.longitude, body.longitude, body.latitude, body.observed_at, body.expires_at, body.notes, user["id"], verified_by, verified_at),
            )
        else:
            q(
                """INSERT INTO road_observations
                   (id, edge_id, incident_id, status, confidence, affected_direction, vehicle_class, location_accuracy_m,
                    observed_at, expires_at, notes, reported_by, verified_by, verified_at, version)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1)""",
                (oid, body.edge_id, body.incident_id, body.status, effective_confidence, body.affected_direction, body.vehicle_class, body.location_accuracy_m, body.observed_at, body.expires_at, body.notes, user["id"], verified_by, verified_at),
            )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=body.incident_id, action="road.changed" if effective_confidence == "confirmed" else "road.report_pending", entity_type="road_observation", entity_id=oid, rationale=body.notes)
        invalidation = {"invalidated_routes": [], "held_missions": [], "held_assignments": [], "released_reservations": [], "held_reservations": [], "held_shipments": []}
        if body.status in ("closed", "flooded", "obstructed", "inspection_required") and effective_confidence == "confirmed":
            invalidation = routing.invalidate_dependent_routes(
                q,
                edge_id=body.edge_id,
                latitude=body.latitude,
                longitude=body.longitude,
                reason=f"Road {body.status}: {body.notes}",
                actor_id=user["id"],
                actor_role=user["role"],
            )
        pending_events = [
            {
                "event_type": "road.changed" if effective_confidence == "confirmed" else "road.report_pending",
                "scope_type": "incident" if body.incident_id else "staff",
                "scope_id": body.incident_id or "all",
                "entity_type": "road_observation",
                "entity_id": oid,
                "entity_version": 1,
                "payload": {"edge_id": body.edge_id, "status": body.status, "confidence": effective_confidence},
            }
        ]
        # Recompute candidate alternatives in background for any held missions with confirmed origin and destination
        proposed_replans = []
        for hm_id in invalidation["held_missions"]:
            hm = q("SELECT * FROM missions WHERE id=%s", (hm_id,)).fetchone()
            inc = q("SELECT center_lat, center_lon FROM incidents WHERE id=%s", (hm["incident_id"],)).fetchone() if hm else None
            held_tm = q(
                """SELECT t.last_lat, t.last_lon FROM assignments a
                   JOIN teams t ON t.id = a.team_id
                   WHERE a.mission_id=%s AND t.sharing_consent=TRUE AND t.last_lat IS NOT NULL
                   ORDER BY a.assigned_at DESC LIMIT 1""",
                (hm_id,),
            ).fetchone() if hm else None
            o_lat = held_tm["last_lat"] if held_tm else (inc["center_lat"] if inc else None)
            o_lon = held_tm["last_lon"] if held_tm else (inc["center_lon"] if inc else None)
            if hm and hm.get("latitude") is not None and o_lat is not None and o_lon is not None:
                alt = routing.compute_route(
                    q,
                    origin_lat=float(o_lat),
                    origin_lon=float(o_lon),
                    dest_lat=float(hm["latitude"]),
                    dest_lon=float(hm["longitude"]),
                    vehicle_type=hm.get("required_vehicle", "any"),
                )
                if alt.get("ok"):
                    saved_alt = routing.save_route_version(q, mission_id=hm["id"], incident_id=hm["incident_id"], route=alt)
                    proposed_replans.append({"mission_id": hm["id"], "route_id": saved_alt["id"], "distance_m": saved_alt["distance_m"]})
                    pending_events.append(
                        {
                            "event_type": "route.proposed",
                            "scope_type": "incident",
                            "scope_id": hm["incident_id"],
                            "entity_type": "route_version",
                            "entity_id": saved_alt["id"],
                            "entity_version": saved_alt["version_num"],
                            "payload": {"mission_id": hm["id"], "distance_m": saved_alt["distance_m"], "requires_approval": True},
                        }
                    )
        events = _commit_events(q, pending_events)
    HUB.notify(events)
    return {"id": oid, "status": body.status, "invalidation": invalidation, "proposed_replans": proposed_replans}


@router.post("/routes/plan")
def plan_routes(body: RoutePlanIn, user=Depends(auth.require_roles("admin", "command", "resources"))):
    from .main import HUB, _commit_events

    with store.connect(True) as q:
        auth.check_incident_access(q, user, body.incident_id)
        if body.expected_evidence_version is not None:
            latest_evt = q("SELECT COALESCE(MAX(id), 0) AS c FROM outbox_events").fetchone()["c"]
            if int(latest_evt) != body.expected_evidence_version:
                raise HTTPException(409, "Evidence version changed; refresh map state before planning.")

        if body.target_type == "point":
            if body.dest_lat is None or body.dest_lon is None:
                raise HTTPException(422, "Destination coordinates required for target_type='point'")
            res = routing.compute_route(
                q,
                origin_lat=body.origin_lat,
                origin_lon=body.origin_lon,
                dest_lat=body.dest_lat,
                dest_lon=body.dest_lon,
                vehicle_type=body.vehicle_type,
                mode=body.mode,
            )
            if res["ok"] and body.mission_id:
                saved = routing.save_route_version(q, mission_id=body.mission_id, incident_id=body.incident_id, route=res)
                evts = _commit_events(
                    q,
                    [
                        {
                            "event_type": "route.proposed",
                            "scope_type": "incident",
                            "scope_id": body.incident_id,
                            "entity_type": "route_version",
                            "entity_id": saved["id"],
                            "entity_version": saved["version_num"],
                            "payload": {"mission_id": body.mission_id, "distance_m": saved["distance_m"]},
                        }
                    ],
                )
                HUB.notify(evts)
                return {"ok": True, "options": [{"id": body.mission_id, "name": "Target", "route": saved}], "excluded": []}
            return {"ok": res["ok"], "options": [{"id": "point", "name": "Target", "route": res}] if res["ok"] else [], "excluded": [] if res["ok"] else [{"id": "point", "name": "Target", "reason": res["reason"], "blocker_reasons": res.get("blocker_reasons", [])}]}

        if body.target_type == "shelter":
            sites = q("SELECT id, name, capacity, latitude, longitude FROM sites WHERE incident_id=%s AND site_type='shelter'", (body.incident_id,)).fetchall()
            cands = [
                {
                    "id": s["id"],
                    "name": s["name"],
                    "latitude": s["latitude"],
                    "longitude": s["longitude"],
                    "excluded_reason": (
                        "Shelter capacity pending verification"
                        if s["capacity"] is None
                        else ("Shelter full (capacity 0)" if int(s["capacity"]) <= 0 else None)
                    ),
                }
                for s in sites
            ]
        elif body.target_type == "depot":
            deps = q("SELECT id, name, latitude, longitude FROM depots WHERE incident_id=%s", (body.incident_id,)).fetchall()
            cands = [dict(d) for d in deps]
        else:  # teams
            tms = q("SELECT id, name, status, vehicle_type, sharing_consent, last_lat, last_lon, last_fix_at FROM teams WHERE incident_id=%s", (body.incident_id,)).fetchall()
            cands = []
            for t in tms:
                gps_ok, gps_reason = routing.is_team_gps_fresh(dict(t))
                excl = None
                if t["status"] != "available":
                    excl = f"Team status is {t['status']}"
                elif body.vehicle_type != "any" and t["vehicle_type"] not in (body.vehicle_type, "any"):
                    excl = "Incompatible vehicle"
                elif not gps_ok:
                    excl = gps_reason
                cands.append({**dict(t), "latitude": t["last_lat"], "longitude": t["last_lon"], "excluded_reason": excl})

        return routing.plan_nearest_candidates(
            q,
            origin_lat=body.origin_lat,
            origin_lon=body.origin_lon,
            candidates=cands,
            vehicle_type=body.vehicle_type,
            mode=body.mode,
        )


@router.post("/routes/{route_id}/approve")
def approve_route(route_id: str, body: RouteApproveIn, user=Depends(auth.require_roles("admin", "command"))):
    from .main import HUB, _commit_events

    now = store.utcnow_iso()
    now_dt = store.utcnow()
    with store.connect(True) as q:
        rv = q("SELECT * FROM route_versions WHERE id=%s", (route_id,)).fetchone()
        if not rv:
            raise HTTPException(404, "Route version not found")
        auth.check_incident_access(q, user, rv["incident_id"])
        if rv["status"] != "valid" or int(rv["version_num"]) != body.version_num:
            raise HTTPException(409, "Route version is stale or invalidated; recompute before approving.")
        exp_dt = routing._parse_dt(rv.get("expires_at"))
        if exp_dt and exp_dt <= now_dt:
            raise HTTPException(409, "Route proposal expired; recompute route from fresh observations before approving.")
        edge_ids = json.loads(rv["edge_ids_json"] or "[]")
        for eid in edge_ids:
            obs = q("SELECT status, confidence, expires_at FROM road_observations WHERE edge_id=%s ORDER BY observed_at DESC LIMIT 1", (eid,)).fetchone()
            if obs:
                if not routing._is_active_obs(obs, now_dt):
                    raise HTTPException(409, f"Route edge {eid} observation expired; fresh verification required before approval.")
                if obs["status"] in ("closed", "flooded", "obstructed", "inspection_required") or (obs["status"] == "passable" and obs.get("confidence") in ("disputed", "reported")):
                    raise HTTPException(409, f"Route edge {eid} is {obs['status']} ({obs.get('confidence')}); cannot approve.")
        q("UPDATE route_versions SET approved_by=%s, approved_at=%s WHERE id=%s", (user["id"], now, route_id))
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=rv["incident_id"], action="route.approved", entity_type="route_version", entity_id=route_id, rationale=body.rationale)
        events = _commit_events(q, [{"event_type": "route.approved", "scope_type": "incident", "scope_id": rv["incident_id"], "entity_type": "route_version", "entity_id": route_id, "entity_version": rv["version_num"]}])
    HUB.notify(events)
    return {"ok": True, "route_id": route_id, "approved_at": now}


@router.get("/routes/{route_id}")
def get_route_detail(route_id: str, user=Depends(auth.current_user)):
    with store.connect(False) as q:
        rv = q("SELECT * FROM route_versions WHERE id=%s", (route_id,)).fetchone()
        if not rv:
            raise HTTPException(404, "Route version not found")
        auth.check_incident_access(q, user, rv["incident_id"])
    return {
        "id": rv["id"],
        "incident_id": rv["incident_id"],
        "mission_id": rv["mission_id"],
        "version_num": int(rv["version_num"]),
        "status": rv["status"],
        "mode": rv.get("mode", "road"),
        "distance_m": rv["distance_m"],
        "estimated_minutes": rv.get("estimated_minutes"),
        "weight_source": rv.get("weight_source"),
        "rank_label": rv.get("rank_label"),
        "risk_band_worst": rv.get("risk_band_worst"),
        "exposure_m": rv.get("exposure_m"),
        "edge_ids": json.loads(rv["edge_ids_json"] or "[]"),
        "turn_list": json.loads(rv.get("turn_list_json") or "[]"),
        "shortest_alternative": json.loads(rv["alternatives_json"]) if rv.get("alternatives_json") else None,
        "source_ages": json.loads(rv.get("source_ages_json") or "{}"),
        "expires_at": str(rv["expires_at"]) if rv.get("expires_at") else None,
        "compute_ms": rv.get("compute_ms"),
        "closure_to_hold_ms": rv.get("closure_to_hold_ms"),
        "invalidated_reason": rv.get("invalidated_reason"),
        "safety_note": rv["safety_note"],
        "approved_by": rv.get("approved_by"),
        "approved_at": str(rv["approved_at"]) if rv.get("approved_at") else None,
    }


class RoadVerifyIn(BaseModel):
    incident_id: str | None = None
    status: Literal["passable", "closed", "flooded", "obstructed", "inspection_required"] = "passable"
    vehicle_class: str = Field(default="any", max_length=60)
    bridge_deck_elev_m: float | None = None
    expires_at: str | None = None
    observed_at: str
    rationale: str = Field(min_length=2, max_length=500)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


@router.post("/roads/{edge_id}/verify")
def verify_road_segment(edge_id: str, body: RoadVerifyIn, user=Depends(auth.require_roles("admin", "command"))):
    from .main import HUB, _commit_events

    now = store.utcnow_iso()
    oid = store.new_id("robs")
    with store.connect(True) as q:
        edge = q("SELECT * FROM road_edges WHERE id=%s", (edge_id,)).fetchone()
        if not edge:
            raise HTTPException(404, "Road edge not found")
        if body.incident_id:
            auth.check_incident_access(q, user, body.incident_id)
        if body.bridge_deck_elev_m is not None:
            q("UPDATE road_edges SET bridge_deck_elev_m=%s WHERE id=%s", (body.bridge_deck_elev_m, edge_id))
        q(
            """INSERT INTO road_observations
               (id, edge_id, incident_id, status, confidence, vehicle_class, authority, observed_at, expires_at, notes, reported_by, verified_by, verified_at, version)
               VALUES (%s,%s,%s,%s,'confirmed',%s,%s,%s,%s,%s,%s,%s,%s,1)""",
            (oid, edge_id, body.incident_id, body.status, body.vehicle_class, user["role"], body.observed_at, body.expires_at, body.rationale, user["id"], user["id"], now),
        )
        invalidation = {"invalidated_routes": [], "held_missions": [], "held_assignments": [], "released_reservations": []}
        if body.status != "passable":
            invalidation = routing.invalidate_dependent_routes(q, edge_id=edge_id, reason=f"Verified {body.status}: {body.rationale}", actor_id=user["id"], actor_role=user["role"])
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=body.incident_id, action="road.verified", entity_type="road_edge", entity_id=edge_id, rationale=body.rationale)
        events = _commit_events(
            q,
            [
                {
                    "event_type": "road.changed",
                    "scope_type": "incident" if body.incident_id else "staff",
                    "scope_id": body.incident_id or "all",
                    "entity_type": "road_observation",
                    "entity_id": oid,
                    "entity_version": 1,
                    "payload": {"edge_id": edge_id, "status": body.status, "confirmed": True},
                }
            ],
        )
    HUB.notify(events)
    return {"id": oid, "edge_id": edge_id, "status": body.status, "confidence": "confirmed", "invalidation": invalidation}


class AssignmentAckV2In(BaseModel):
    version: int = Field(ge=1)
    ack_type: Literal["accept", "acknowledge_hold", "reassess"] = "accept"
    notes: str | None = Field(None, max_length=500)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


@router.post("/assignments/{assignment_id}/acknowledge")
def acknowledge_assignment_v2(assignment_id: str, body: AssignmentAckV2In, user=Depends(auth.require_roles("rescue", "command", "admin"))):
    from .main import HUB, _commit_events, respond_assignment, AssignmentRespondIn

    if body.ack_type == "accept":
        return respond_assignment(assignment_id, AssignmentRespondIn(action="acknowledge", version=body.version, notes=body.notes), user=user)

    now = store.utcnow_iso()
    with store.connect(True) as q:
        a = q("SELECT * FROM assignments WHERE id=%s", (assignment_id,)).fetchone()
        if not a:
            raise HTTPException(404, "Assignment not found")
        auth.check_incident_access(q, user, a["incident_id"])
        if int(a["version"]) != body.version:
            raise HTTPException(409, "Stale assignment version; refresh state and retry.")
        new_v = int(a["version"]) + 1
        q("UPDATE assignments SET acknowledged_at=%s, notes=COALESCE(%s, notes), version=%s WHERE id=%s", (now, body.notes, new_v, assignment_id))
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=a["incident_id"], action="assignment.hold_acknowledged", entity_type="assignment", entity_id=assignment_id, rationale=body.notes)
        events = _commit_events(
            q,
            [
                {
                    "event_type": "assignment.acknowledged",
                    "scope_type": "incident",
                    "scope_id": a["incident_id"],
                    "entity_type": "assignment",
                    "entity_id": assignment_id,
                    "entity_version": new_v,
                    "payload": {"ack_type": body.ack_type, "status": a["status"]},
                }
            ],
        )
    HUB.notify(events)
    return {"id": assignment_id, "ack_type": body.ack_type, "status": a["status"], "acknowledged_at": now, "version": new_v}


@router.get("/incidents/{incident_id}/route-metrics")
def get_route_metrics(incident_id: str, user=Depends(auth.current_user)):
    with store.connect(False) as q:
        auth.check_incident_access(q, user, incident_id)
        return {"incident_id": incident_id, "route_metrics": routing.compute_route_metrics(q, incident_id=incident_id)}


@router.get("/sources/health")
def sources_health(user=Depends(auth.current_user)):
    from .main import sources_status

    base = sources_status(user)
    for info in base["providers"].values():
        info["observation_age_seconds"] = _age_seconds(info.get("observed_at"))
    return base


@router.post("/water-analyses/run")
async def run_water_analysis_upload(
    area_key: str = Form("default"),
    captured_at: str = Form(...),
    cell_size_m: int = Form(250),
    ref_vv: UploadFile = File(...),
    ref_vh: UploadFile | None = File(None),
    cur_vv: UploadFile = File(...),
    cur_vh: UploadFile | None = File(None),
    user=Depends(auth.require_roles("admin", "command")),
):
    import tempfile
    from .main import HUB, _commit_events

    if ref_vh is None or cur_vh is None:
        raise HTTPException(422, "Missing VH polarization band; 2-channel VV+VH model requires both VV and VH.")
    cfg = store.settings()
    tile_dir = Path(cfg.get("RASTER_TILE_DIR", str(store.ROOT / "artifacts" / "tiles")))
    with tempfile.TemporaryDirectory() as td:
        p_rv = Path(td) / "ref_vv.tif"
        p_rh = Path(td) / "ref_vh.tif"
        p_cv = Path(td) / "cur_vv.tif"
        p_ch = Path(td) / "cur_vh.tif"
        p_rv.write_bytes(await ref_vv.read())
        p_rh.write_bytes(await ref_vh.read())
        p_cv.write_bytes(await cur_vv.read())
        p_ch.write_bytes(await cur_vh.read())
        with store.connect(True) as q:
            try:
                out = water_ai.run_water_analysis_pair(
                    q,
                    area_key=area_key,
                    ref_vv_path=p_rv,
                    ref_vh_path=p_rh,
                    cur_vv_path=p_cv,
                    cur_vh_path=p_ch,
                    captured_at=captured_at,
                    cell_size_m=cell_size_m,
                    tile_out_dir=tile_dir,
                )
            except (ValueError, RuntimeError) as exc:
                raise HTTPException(422, str(exc))
            wa_row = q("SELECT candidate_polygons_geojson, captured_at, model_version FROM water_analyses WHERE id=%s", (out["analysis_id"],)).fetchone()
            if wa_row and wa_row.get("candidate_polygons_geojson"):
                cand_gj = wa_row["candidate_polygons_geojson"]
                chash = hashlib.sha256(cand_gj.encode("utf8")).hexdigest()
                q(
                    """INSERT INTO hazard_features
                       (id, incident_id, hazard_type, source_type, source_id, source_hash, classification, method, method_version,
                        crs, resolution_m, unit, quality_summary_json, observed_at, review_status, geometry_geojson, geom, version, created_by, created_at)
                       VALUES (%s, NULL, 'flood', 'water_analysis', %s, %s, 'model_estimate', 'unet_vv_vh', %s,
                               'EPSG:4326', 10.0, 'km2_polygon', %s, %s, 'proposed', %s, ST_SetSRID(ST_GeomFromGeoJSON(%s),4326), 1, %s, %s)""",
                    (
                        store.new_id("hf"),
                        out["analysis_id"],
                        chash,
                        wa_row["model_version"],
                        json.dumps({"note": "Model estimate pending independent human review"}),
                        str(wa_row["captured_at"]),
                        cand_gj,
                        cand_gj,
                        user["id"],
                        store.utcnow_iso(),
                    ),
                )
            store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=None, action="analysis.published", entity_type="water_analysis", entity_id=out["analysis_id"])
            events = _commit_events(q, [{"event_type": "analysis.published", "scope_type": "staff", "scope_id": "all", "entity_type": "water_analysis", "entity_id": out["analysis_id"], "entity_version": 1}])
    HUB.notify(events)
    return out


class AssetIn(BaseModel):
    external_asset_id: str = Field(min_length=1, max_length=120)
    asset_type: Literal["building", "hospital", "school", "shelter", "depot", "bridge", "road_segment", "settlement"]
    name: str = Field(min_length=1, max_length=200)
    occupancy_status: Literal["occupied", "evacuated", "closed", "unknown"] = "unknown"
    criticality: Literal["critical", "high", "standard"] = "standard"
    population_estimate: int | None = Field(None, ge=0)
    pop_method: str | None = Field(None, max_length=120)
    pop_date: str | None = Field(None, max_length=40)
    pop_uncertainty: str | None = Field(None, max_length=120)
    source_id: str = Field(default="manual_import", min_length=1, max_length=120)
    crs: str = "EPSG:4326"
    geometry: dict
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class HazardFeatureIn(BaseModel):
    hazard_type: str = Field(default="flood", min_length=2, max_length=40)
    source_type: Literal["citizen_report", "water_analysis", "imd_warning", "imd_observation", "manual_polygon", "inspection_point"] = "manual_polygon"
    source_id: str = Field(default="manual_import", min_length=1, max_length=120)
    classification: Literal["reported", "measured", "derived", "model_estimate", "proposed", "human_confirmed"] = "proposed"
    method: str = Field(default="manual_digitized", min_length=2, max_length=80)
    method_version: str = Field(default="v1", min_length=1, max_length=40)
    crs: str = "EPSG:4326"
    resolution_m: float | None = Field(None, gt=0)
    unit: str = Field(default="km2_polygon", min_length=1, max_length=40)
    observed_at: str
    valid_until: str | None = None
    geometry: dict
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class HazardReviewIn(BaseModel):
    decision: Literal["confirmed", "reviewed", "rejected", "disputed"]
    expected_version: int = Field(ge=1)
    rationale: str = Field(min_length=2, max_length=500)
    edited_geometry: dict | None = None
    crs: str = "EPSG:4326"
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RiskPolicyIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    version_tag: str = Field(min_length=1, max_length=40)
    rules: list[dict] = Field(min_length=1)
    activate: bool = True
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class AssessmentRequestIn(BaseModel):
    area_bbox: list[float] | None = Field(default=None, min_length=4, max_length=4)
    time_start: str
    time_end: str
    water_analysis_id: str | None = None
    async_worker: bool = False
    model_config = ConfigDict(extra="forbid")


class FieldInspectionIn(BaseModel):
    observed_condition: Literal[
        "reported_damage",
        "inspected_no_damage",
        "verified_partial_damage",
        "verified_destruction",
        "disputed",
        "uninspected",
    ]
    damage_type: str = Field(min_length=2, max_length=80)
    affected_qty: float | None = Field(None, ge=0)
    unit: str = Field(min_length=1, max_length=40)
    service_interruption: Literal["none", "partial", "full_outage", "unknown"] = "unknown"
    observed_at: str
    evidence_notes: str = Field(min_length=2, max_length=1000)
    evidence_ref: str | None = Field(None, max_length=300)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class InspectionReviewIn(BaseModel):
    decision: Literal["verified", "disputed"]
    observed_condition: Literal[
        "reported_damage",
        "inspected_no_damage",
        "verified_partial_damage",
        "verified_destruction",
        "disputed",
        "uninspected",
    ] | None = None
    expected_version: int = Field(ge=1)
    rationale: str = Field(min_length=2, max_length=500)
    supersede_conflicting: bool = True
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


@router.get("/incidents/{incident_id}/assets")
def list_incident_assets(incident_id: str, user=Depends(auth.current_user)):
    with store.connect(False) as q:
        auth.check_incident_access(q, user, incident_id)
        rows = q("SELECT * FROM assets WHERE incident_id=%s ORDER BY created_at DESC", (incident_id,)).fetchall()
        insps = q(
            "SELECT * FROM field_inspections WHERE incident_id=%s AND verification_status <> 'superseded' ORDER BY observed_at DESC",
            (incident_id,),
        ).fetchall()
    by_asset: dict[str, list[dict]] = {}
    for ir in insps:
        by_asset.setdefault(ir["asset_id"], []).append({k: v for k, v in dict(ir).items()})
    return {
        "assets": [
            {
                **{k: v for k, v in dict(a).items() if k != "geom"},
                "geometry": json.loads(a["geometry_geojson"]),
                "inspections": by_asset.get(a["id"], []),
            }
            for a in rows
        ]
    }


@router.post("/incidents/{incident_id}/assets")
def register_incident_asset(incident_id: str, body: AssetIn, user=Depends(auth.require_roles("admin", "command", "resources"))):
    try:
        geom = assessment.validate_geojson_geometry(body.geometry, crs=body.crs)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    if body.population_estimate is not None and not (body.pop_method and body.pop_date and body.pop_uncertainty):
        raise HTTPException(422, "Population estimate requires explicit pop_method, pop_date, and pop_uncertainty.")

    aid = store.new_id("ast")
    now = store.utcnow_iso()
    gjson = json.dumps(geom)
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        existing = q(
            "SELECT id FROM assets WHERE incident_id=%s AND external_asset_id=%s",
            (incident_id, body.external_asset_id),
        ).fetchone()
        if existing:
            raise HTTPException(409, f"Asset {body.external_asset_id} already registered for this incident.")
        verified_by = user["id"] if user["role"] in ("admin", "command") else None
        verified_at = now if verified_by else None
        q(
            """INSERT INTO assets
               (id, incident_id, external_asset_id, asset_type, name, occupancy_status, criticality,
                population_estimate, pop_method, pop_date, pop_uncertainty, source_id, geometry_geojson, geom,
                verified_by, verified_at, version, created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),%s,%s,1,%s)""",
            (
                aid, incident_id, body.external_asset_id, body.asset_type, body.name, body.occupancy_status, body.criticality,
                body.population_estimate, body.pop_method, body.pop_date, body.pop_uncertainty, body.source_id,
                gjson, gjson, verified_by, verified_at, now,
            ),
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=incident_id, action="asset.registered", entity_type="asset", entity_id=aid)
    return {"id": aid, "external_asset_id": body.external_asset_id, "asset_type": body.asset_type}


@router.post("/incidents/{incident_id}/hazards")
def create_hazard_feature(incident_id: str, body: HazardFeatureIn, user=Depends(auth.require_roles("admin", "command", "rescue"))):
    try:
        geom = assessment.validate_geojson_geometry(body.geometry, crs=body.crs)
        obs_dt = assessment._parse_dt(body.observed_at)
        if body.valid_until:
            vu_dt = assessment._parse_dt(body.valid_until)
            if vu_dt and obs_dt and vu_dt <= obs_dt:
                raise ValueError("valid_until must be after observed_at")
    except ValueError as exc:
        raise HTTPException(422, str(exc))

    gjson = json.dumps(geom)
    hhash = hashlib.sha256(gjson.encode("utf8")).hexdigest()
    hid = store.new_id("hf")
    now = store.utcnow_iso()
    review_status = "confirmed" if (body.classification == "human_confirmed" and user["role"] in ("admin", "command")) else "proposed"
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        rev_by = user["id"] if review_status == "confirmed" else None
        rev_at = now if review_status == "confirmed" else None
        q(
            """INSERT INTO hazard_features
               (id, incident_id, hazard_type, source_type, source_id, source_hash, classification, method, method_version,
                crs, resolution_m, unit, observed_at, valid_until, review_status, reviewed_by, reviewed_at,
                geometry_geojson, geom, version, created_by, created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),1,%s,%s)""",
            (
                hid, incident_id, body.hazard_type, body.source_type, body.source_id, hhash, body.classification,
                body.method, body.method_version, body.crs, body.resolution_m, body.unit,
                obs_dt.isoformat(timespec="seconds"), body.valid_until, review_status, rev_by, rev_at,
                gjson, gjson, user["id"], now,
            ),
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=incident_id, action="hazard.created", entity_type="hazard_feature", entity_id=hid)
    return {"id": hid, "review_status": review_status, "classification": body.classification, "version": 1}


@router.post("/hazards/{hazard_id}/review")
def review_hazard_feature(hazard_id: str, body: HazardReviewIn, user=Depends(auth.require_roles("admin", "command"))):
    from .main import HUB, _commit_events

    now = store.utcnow_iso()
    with store.connect(True) as q:
        hf = q("SELECT * FROM hazard_features WHERE id=%s", (hazard_id,)).fetchone()
        if not hf:
            raise HTTPException(404, "Hazard feature not found")
        if hf.get("incident_id"):
            auth.check_incident_access(q, user, hf["incident_id"])
        if int(hf["version"]) != body.expected_version:
            raise HTTPException(409, "Hazard feature revision is stale; refresh map and retry.")

        new_geom = json.loads(hf["geometry_geojson"])
        if body.edited_geometry is not None:
            try:
                new_geom = assessment.validate_geojson_geometry(body.edited_geometry, crs=body.crs)
            except ValueError as exc:
                raise HTTPException(422, str(exc))
        new_gjson = json.dumps(new_geom)
        new_cls = "human_confirmed" if body.decision == "confirmed" else hf["classification"]
        next_ver = int(hf["version"]) + 1
        q(
            """UPDATE hazard_features
               SET review_status=%s, classification=%s, reviewed_by=%s, reviewed_at=%s, review_rationale=%s,
                   geometry_geojson=%s, geom=ST_SetSRID(ST_GeomFromGeoJSON(%s),4326), version=%s
               WHERE id=%s AND version=%s""",
            (body.decision, new_cls, user["id"], now, body.rationale, new_gjson, new_gjson, next_ver, hazard_id, body.expected_version),
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=hf.get("incident_id"), action="hazard.revised", entity_type="hazard_feature", entity_id=hazard_id, rationale=body.rationale)
        events = _commit_events(
            q,
            [
                {
                    "event_type": "hazard.revised",
                    "scope_type": "incident" if hf.get("incident_id") else "staff",
                    "scope_id": hf.get("incident_id") or "all",
                    "entity_type": "hazard_feature",
                    "entity_id": hazard_id,
                    "entity_version": next_ver,
                    "payload": {"decision": body.decision},
                }
            ],
        )
    HUB.notify(events)
    return {"id": hazard_id, "review_status": body.decision, "classification": new_cls, "version": next_ver}


@router.post("/incidents/{incident_id}/risk-policies")
def create_risk_policy(incident_id: str, body: RiskPolicyIn, user=Depends(auth.require_roles("admin", "command"))):
    pid = store.new_id("pol")
    now = store.utcnow_iso()
    status = "active" if body.activate else "draft"
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        if body.activate:
            q("UPDATE risk_policies SET status='archived' WHERE status='active'")
        q(
            """INSERT INTO risk_policies (id, name, version_tag, status, rules_json, approved_by, approved_at, created_by, created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (pid, body.name, body.version_tag, status, json.dumps(body.rules), user["id"] if body.activate else None, now if body.activate else None, user["id"], now),
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=incident_id, action="risk_policy.saved", entity_type="risk_policy", entity_id=pid)
    return {"id": pid, "status": status, "version_tag": body.version_tag}


@router.post("/incidents/{incident_id}/assessments")
def create_incident_assessment(incident_id: str, body: AssessmentRequestIn, user=Depends(auth.require_roles("admin", "command"))):
    from .main import HUB, _commit_events

    cfg = store.settings()
    if body.area_bbox:
        bbox = body.area_bbox
    else:
        bbox = [float(x) for x in cfg.get("PILOT_BBOX", "73.08,19.19,73.18,19.29").split(",")]
    try:
        assessment._parse_dt(body.time_start)
        assessment._parse_dt(body.time_end)
        assessment.bbox_to_polygon(bbox)
    except ValueError as exc:
        raise HTTPException(422, str(exc))

    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        if body.async_worker:
            max_r = q("SELECT COALESCE(MAX(revision), 0) AS r FROM assessments WHERE incident_id=%s", (incident_id,)).fetchone()["r"]
            target_rev = int(max_r) + 1
            jid = store.new_id("ajob")
            q(
                """INSERT INTO assessment_jobs
                   (id, incident_id, job_type, payload_json, status, created_by, queued_at)
                   VALUES (%s,%s,'full_assessment',%s,'queued',%s,%s)""",
                (
                    jid,
                    incident_id,
                    json.dumps(
                        {
                            "area_bbox": bbox,
                            "time_start": body.time_start,
                            "time_end": body.time_end,
                            "water_analysis_id": body.water_analysis_id,
                            "target_revision": target_rev,
                        }
                    ),
                    user["id"],
                    store.utcnow_iso(),
                ),
            )
            return {"job_id": jid, "status": "queued", "target_revision": target_rev}

        try:
            out = assessment.compute_and_persist_assessment(
                q,
                incident_id=incident_id,
                area_bbox=bbox,
                time_start=body.time_start,
                time_end=body.time_end,
                actor_user_id=user["id"],
                actor_role=user["role"],
                water_analysis_id=body.water_analysis_id,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=incident_id, action="assessment.published", entity_type="assessment", entity_id=out["id"])
        events = _commit_events(
            q,
            [
                {
                    "event_type": "assessment.published",
                    "scope_type": "incident",
                    "scope_id": incident_id,
                    "entity_type": "assessment",
                    "entity_id": out["id"],
                    "entity_version": out["revision"],
                    "payload": {"revision": out["revision"], "covered_km2": out["covered_km2"], "new_water_km2": out["new_water_km2"]},
                }
            ],
        )
    HUB.notify(events)
    return out


@router.get("/incidents/{incident_id}/assessments")
def list_incident_assessments(incident_id: str, user=Depends(auth.current_user)):
    with store.connect(False) as q:
        auth.check_incident_access(q, user, incident_id)
        rows = q("SELECT * FROM assessments WHERE incident_id=%s ORDER BY revision DESC", (incident_id,)).fetchall()
    return {"assessments": [assessment.format_assessment_row(r) for r in rows]}


@router.get("/assessments/{assessment_id}")
def get_assessment(assessment_id: str, user=Depends(auth.current_user)):
    with store.connect(False) as q:
        row = q("SELECT * FROM assessments WHERE id=%s", (assessment_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Assessment not found")
        auth.check_incident_access(q, user, row["incident_id"])
    return assessment.format_assessment_row(row)


@router.get("/assets/{asset_id}/inspections")
def list_asset_inspections(asset_id: str, user=Depends(auth.current_user)):
    with store.connect(False) as q:
        asset = q("SELECT * FROM assets WHERE id=%s", (asset_id,)).fetchone()
        if not asset:
            raise HTTPException(404, "Asset not found")
        auth.check_incident_access(q, user, asset["incident_id"])
        rows = q("SELECT * FROM field_inspections WHERE asset_id=%s ORDER BY observed_at DESC, version DESC", (asset_id,)).fetchall()
    return {"asset": {k: v for k, v in dict(asset).items() if k != "geom"}, "inspections": [dict(r) for r in rows]}


@router.post("/assets/{asset_id}/inspections")
def create_asset_inspection(asset_id: str, body: FieldInspectionIn, user=Depends(auth.require_roles("admin", "command", "rescue", "resources"))):
    from .main import HUB, _commit_events

    try:
        obs_dt = assessment._parse_dt(body.observed_at)
    except ValueError as exc:
        raise HTTPException(422, str(exc))

    iid = store.new_id("insp")
    now = store.utcnow_iso()
    with store.connect(True) as q:
        asset = q("SELECT * FROM assets WHERE id=%s", (asset_id,)).fetchone()
        if not asset:
            raise HTTPException(404, "Asset not found")
        auth.check_incident_access(q, user, asset["incident_id"])

        # Keep reported / unverified observations distinct until authorized review signs off
        v_status = "pending"
        cond = body.observed_condition
        if cond in ("verified_partial_damage", "verified_destruction") and user["role"] not in ("admin", "command"):
            cond = "reported_damage"
        q(
            """INSERT INTO field_inspections
               (id, incident_id, asset_id, observed_condition, damage_type, affected_qty, unit, service_interruption,
                assessor_id, observed_at, evidence_notes, evidence_ref, verification_status, version, created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1,%s)""",
            (
                iid, asset["incident_id"], asset_id, cond, body.damage_type, body.affected_qty, body.unit,
                body.service_interruption, user["id"], obs_dt.isoformat(timespec="seconds"),
                body.evidence_notes, body.evidence_ref, v_status, now,
            ),
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=asset["incident_id"], action="inspection.recorded", entity_type="field_inspection", entity_id=iid, rationale=body.evidence_notes)
        events = _commit_events(
            q,
            [
                {
                    "event_type": "inspection.recorded",
                    "scope_type": "incident",
                    "scope_id": asset["incident_id"],
                    "entity_type": "field_inspection",
                    "entity_id": iid,
                    "entity_version": 1,
                    "payload": {"asset_id": asset_id, "observed_condition": cond},
                }
            ],
        )
    HUB.notify(events)
    return {"id": iid, "asset_id": asset_id, "observed_condition": cond, "verification_status": v_status, "version": 1}


@router.post("/inspections/{inspection_id}/review")
def review_asset_inspection(inspection_id: str, body: InspectionReviewIn, user=Depends(auth.require_roles("admin", "command"))):
    from .main import HUB, _commit_events

    now = store.utcnow_iso()
    route_invalidation = {"invalidated_routes": [], "held_missions": [], "held_assignments": [], "released_reservations": []}
    with store.connect(True) as q:
        insp = q("SELECT * FROM field_inspections WHERE id=%s", (inspection_id,)).fetchone()
        if not insp:
            raise HTTPException(404, "Field inspection not found")
        auth.check_incident_access(q, user, insp["incident_id"])
        if int(insp["version"]) != body.expected_version:
            raise HTTPException(409, "Inspection version is stale; refresh and retry.")

        new_cond = body.observed_condition or insp["observed_condition"]
        if body.decision == "verified" and new_cond == "reported_damage":
            new_cond = "verified_partial_damage"
        next_ver = int(insp["version"]) + 1
        q(
            """UPDATE field_inspections
               SET verification_status=%s, observed_condition=%s, reviewed_by=%s, reviewed_at=%s, review_rationale=%s, version=%s
               WHERE id=%s AND version=%s""",
            (body.decision, new_cond, user["id"], now, body.rationale, next_ver, inspection_id, body.expected_version),
        )
        if body.decision == "verified" and body.supersede_conflicting:
            q(
                """UPDATE field_inspections
                   SET verification_status='superseded', supersedes_id=%s
                   WHERE asset_id=%s AND id <> %s AND verification_status='pending'""",
                (inspection_id, insp["asset_id"], inspection_id),
            )

        asset = q("SELECT * FROM assets WHERE id=%s", (insp["asset_id"],)).fetchone()
        if asset and body.decision == "verified" and new_cond in ("verified_partial_damage", "verified_destruction"):
            if asset["asset_type"] in ("road_segment", "bridge"):
                ag = json.loads(asset["geometry_geojson"])
                for rv in q("SELECT id, mission_id, geometry_geojson, edge_ids_json FROM route_versions WHERE incident_id=%s AND status='valid'", (insp["incident_id"],)).fetchall():
                    if assessment.geometries_intersect(ag, json.loads(rv["geometry_geojson"])):
                        edges = json.loads(rv["edge_ids_json"] or "[]")
                        if edges:
                            route_invalidation = routing.invalidate_dependent_routes(
                                q,
                                edge_id=edges[0],
                                reason=f"Verified asset damage on {asset['name']}: {body.rationale}",
                                actor_id=user["id"],
                                actor_role=user["role"],
                            )

        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=insp["incident_id"], action="inspection.verified", entity_type="field_inspection", entity_id=inspection_id, rationale=body.rationale)
        events = _commit_events(
            q,
            [
                {
                    "event_type": "inspection.verified",
                    "scope_type": "incident",
                    "scope_id": insp["incident_id"],
                    "entity_type": "field_inspection",
                    "entity_id": inspection_id,
                    "entity_version": next_ver,
                    "payload": {"asset_id": insp["asset_id"], "decision": body.decision, "observed_condition": new_cond},
                }
            ],
        )
    HUB.notify(events)
    return {"id": inspection_id, "verification_status": body.decision, "observed_condition": new_cond, "version": next_ver, "route_invalidation": route_invalidation}


@router.get("/replay")
def list_replays(user=Depends(auth.current_user)):
    with store.connect(False) as q:
        rows = q("SELECT id, title, hazard_type, description, frames_json, created_at FROM historical_replays ORDER BY created_at DESC").fetchall()
    return {
        "read_only": True,
        "replays": [
            {
                "id": r["id"],
                "title": r["title"],
                "hazard_type": r["hazard_type"],
                "description": r["description"],
                "frames": json.loads(r["frames_json"] or "[]"),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ],
    }


@router.post("/replay/load")
def load_replay(body: ReplayCreateIn, user=Depends(auth.require_roles("admin", "command"))):
    rid = store.new_id("rpl")
    now = store.utcnow_iso()
    with store.connect(True) as q:
        q(
            "INSERT INTO historical_replays (id, title, hazard_type, description, frames_json, created_at) VALUES (%s,%s,%s,%s,%s,%s)",
            (rid, body.title, body.hazard_type, body.description, json.dumps(body.frames), now),
        )
    return {"id": rid, "read_only": True, "frame_count": len(body.frames)}
