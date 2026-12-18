"""Multi-source SOS evidence examination & explainable rule-based verification (Opportunity 3)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import geopandas as gpd
import rasterio
from shapely.geometry import Point, shape
from .. import geo
from . import nlp

CATEGORY_LABELS = {
    "confirmed_by_responder": "Confirmed by an authorised responder",
    "supported_by_multiple_sources": "Supported by multiple sources",
    "unverified": "Unverified",
    "conflicting_evidence": "Conflicting evidence",
    "insufficient_information": "Insufficient information",
}


def _parse_dt(val: str | datetime | None) -> datetime | None:
    if not val:
        return None
    if isinstance(val, datetime):
        return val.astimezone(timezone.utc) if val.tzinfo else val.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(val).strip().replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _sample_flood_raster_at_point(raster_row: dict, *, lat: float, lon: float) -> dict:
    p = Path(raster_row["file_path_private"])
    if not p.is_file():
        return {"status": "unavailable", "detail": "Staged GeoTIFF missing on disk."}
    try:
        with rasterio.open(p) as src:
            if src.crs is None:
                return {"status": "unavailable", "detail": "Flood raster lacks valid CRS."}
            pt_proj = gpd.GeoSeries([Point(lon, lat)], crs="EPSG:4326").to_crs(src.crs).iloc[0]
            if not (src.bounds.left <= pt_proj.x <= src.bounds.right and src.bounds.bottom <= pt_proj.y <= src.bounds.top):
                return {"status": "outside_footprint", "detail": "SOS coordinates sit outside Sentinel-1 flood mask footprint."}
            row, col = src.index(pt_proj.x, pt_proj.y)
            val = int(src.read(int(raster_row.get("band") or 1), window=rasterio.windows.Window(col, row, 1, 1))[0, 0])
            cmap = json.loads(raster_row.get("class_map_json") or '{"1":"flood","0":"non_flood","255":"ignore"}')
            cls_name = cmap.get(str(val), "unknown")
            if cls_name == "flood":
                return {"status": "matched_flood", "detail": f"Sentinel-1 GFM pixel at coordinates is classified FLOOD (value={val})."}
            if cls_name == "ignore" or (src.nodata is not None and val == src.nodata):
                return {"status": "masked_nodata", "detail": "Sentinel-1 pixel at coordinates is masked/nodata (cannot prove dry)."}
            return {"status": "non_flood_pixel", "detail": "Sentinel-1 pixel at coordinates is classified non-flood."}
    except Exception as exc:
        return {"status": "unavailable", "detail": f"Raster sample error: {exc}"}


def evaluate_sos_evidence(
    q,
    *,
    report: dict,
    incident_id: str,
    extracted: dict,
    existing_verif: dict | None = None,
) -> dict:
    """Examine all 6 evidence sources and apply explainable verification rules without inventing probabilities."""
    lat = report.get("latitude")
    lon = report.get("longitude")
    has_coords = lat is not None and lon is not None

    # 1. Citizen report source
    src1_citizen = {
        "available": True,
        "supports": bool(report.get("message")),
        "detected_language": extracted["detected_language"],
        "emergency_types": extracted["emergency_types"],
        "negations_detected": extracted["negations_detected"],
        "uncertainty_flags": extracted["uncertainty_flags"],
        "location_mode": report.get("location_mode") or ("pin" if has_coords else "unknown"),
        "observed_at": str(report.get("observed_at") or report.get("received_at")),
        "detail": f"Original report preserved ({extracted['detected_language']}); urgency={extracted['urgency']}.",
    }

    # 2. Sentinel-1 flood observations (raster mask + reviewed hazard polygons + flood_change observations)
    rasters = [
        dict(r)
        for r in q(
            "SELECT * FROM flood_raster_layers WHERE incident_id=%s AND is_context_only=FALSE ORDER BY observed_at DESC LIMIT 1",
            (incident_id,),
        ).fetchall()
    ]
    hazards = [
        dict(h)
        for h in q(
            "SELECT id, observed_at, review_status, geometry_geojson FROM hazard_features WHERE incident_id=%s AND review_status IN ('reviewed','confirmed')",
            (incident_id,),
        ).fetchall()
    ]
    s1_obs = q(
        "SELECT id, observed_at, status, payload_json FROM source_observations WHERE observation_type='flood_change' AND status='ok' ORDER BY observed_at DESC LIMIT 1"
    ).fetchall()

    sat_available = bool(rasters or hazards or s1_obs)
    sat_supports = False
    sat_detail = "Satellite imagery unavailable."
    sat_observed_at = None
    if not has_coords:
        if sat_available:
            sat_detail = "Satellite layer available for incident, but SOS lacks precise coordinates for spatial overlay."
    else:
        pt = Point(float(lon), float(lat))
        raster_matched = False
        if rasters:
            r_res = _sample_flood_raster_at_point(rasters[0], lat=float(lat), lon=float(lon))
            sat_observed_at = str(rasters[0]["observed_at"])
            sat_detail = r_res["detail"]
            if r_res["status"] == "matched_flood":
                sat_supports = True
                raster_matched = True
        if not raster_matched and hazards:
            for h in hazards:
                sat_observed_at = sat_observed_at or str(h["observed_at"])
                poly = shape(json.loads(h["geometry_geojson"]))
                if poly.covers(pt) or poly.buffer(0.0005).covers(pt):
                    sat_supports = True
                    sat_detail = f"SOS lies inside reviewed flood hazard extent ({h['id']})."
                    break
            if not sat_supports and not rasters:
                sat_detail = "Reviewed flood polygon exists, but SOS point lies outside mapped polygon (not proof of safety)."
        if not rasters and not hazards and s1_obs:
            sat_observed_at = str(s1_obs[0]["observed_at"])
            sat_detail = "Sentinel-1 observation ingested for region; no localized polygon footprint overlapping SOS yet."

    src2_satellite = {
        "available": sat_available,
        "supports": sat_supports,
        "observed_at": sat_observed_at,
        "detail": sat_detail,
    }

    # 3. IMD weather & rainfall observations
    wx_rows = [
        dict(w)
        for w in q(
            "SELECT id, provider, observation_type, observed_at, valid_until, payload_json FROM source_observations WHERE observation_type IN ('weather','warning','rainfall') AND status='ok' ORDER BY observed_at DESC LIMIT 3"
        ).fetchall()
    ]
    wx_available = len(wx_rows) > 0
    wx_supports = False
    wx_detail = "Weather API / IMD observations unavailable."
    wx_observed_at = None
    if wx_rows:
        w = wx_rows[0]
        wx_observed_at = str(w["observed_at"])
        pl = json.loads(w.get("payload_json") or "{}")
        rain_mm = pl.get("rainfall_mm") or pl.get("rain_mm")
        sev = str(pl.get("severity") or pl.get("warning_level") or "").lower()
        if (rain_mm is not None and float(rain_mm) >= 35.0) or sev in ("red", "orange", "severe", "warning") or w["observation_type"] == "warning":
            wx_supports = True
            wx_detail = f"{w['provider']} ({w['observation_type']}) supports flood/heavy-rain alert (rain={rain_mm} mm, severity={sev or 'active'})."
        else:
            wx_detail = f"{w['provider']} observation available (rain={rain_mm}); no extreme rainfall threshold triggered."
    src3_weather = {
        "available": wx_available,
        "supports": wx_supports,
        "observed_at": wx_observed_at,
        "detail": wx_detail,
    }

    # 4. GIS elevation & infrastructure proximity (settlement polygons, bridges/closures within 750 m, nearest sites)
    settlements = [
        dict(s)
        for s in q("SELECT community_id, name, population_total, geometry_geojson FROM settlement_features WHERE incident_id=%s", (incident_id,)).fetchall()
    ]
    roads = [
        dict(r)
        for r in q("SELECT id, name, is_bridge, ST_AsGeoJSON(geom) AS geometry_geojson FROM road_edges").fetchall()
    ]
    closed_eids = {
        ro["edge_id"]
        for ro in q("SELECT edge_id, status FROM road_observations ORDER BY observed_at DESC, COALESCE(observed_seq, 0) DESC, id DESC").fetchall()
        if ro.get("edge_id") and ro["status"] != "passable"
    }
    gis_available = bool(settlements or roads)
    gis_supports = False
    gis_details: list[str] = ["DEM elevation raster unavailable (using GIS vector infrastructure/settlement geometry)."]
    matched_community_id = None
    if has_coords:
        pt = Point(float(lon), float(lat))
        for s in settlements:
            if shape(json.loads(s["geometry_geojson"])).covers(pt):
                matched_community_id = s["community_id"]
                gis_supports = True
                gis_details.append(f"Located inside settlement polygon {s['name']} ({s['community_id']}).")
                break
        # Check nearby bridges or blocked road segments within 800m
        nearby_closed = []
        nearby_bridges = []
        for re_row in roads:
            coords = json.loads(re_row["geometry_geojson"]).get("coordinates") or []
            if coords:
                mx = sum(p[0] for p in coords) / len(coords)
                my = sum(p[1] for p in coords) / len(coords)
                d_m = geo.haversine_m(float(lat), float(lon), my, mx)
                if d_m <= 800.0:
                    if re_row["id"] in closed_eids:
                        nearby_closed.append(f"{re_row['name']} ({round(d_m)}m)")
                    elif re_row.get("is_bridge"):
                        nearby_bridges.append(f"{re_row['name']} ({round(d_m)}m)")
        if nearby_closed:
            gis_supports = True
            gis_details.append(f"Closed/flooded road infrastructure nearby: {', '.join(nearby_closed)}.")
        elif nearby_bridges:
            gis_details.append(f"Bridge infrastructure nearby: {', '.join(nearby_bridges)}.")

    src4_gis = {
        "available": gis_available,
        "supports": gis_supports,
        "matched_community_id": matched_community_id,
        "detail": " ".join(gis_details),
    }

    # 5. Nearby emergency reports (spatial clustering <= 500m / <= 60 min) + Semantic duplicate detection
    other_reports = [
        dict(r)
        for r in q(
            "SELECT id, message, landmark, latitude, longitude, observed_at, received_at, status FROM citizen_reports WHERE incident_id=%s AND id != %s",
            (incident_id, report["id"]),
        ).fetchall()
    ]
    nearby_ids: list[str] = []
    duplicate_candidates: list[dict] = []
    rep_dt = _parse_dt(report.get("observed_at") or report.get("received_at"))

    for oth in other_reports:
        ol, olon = oth.get("latitude"), oth.get("longitude")
        dist_m = geo.haversine_m(float(lat), float(lon), float(ol), float(olon)) if (has_coords and ol is not None and olon is not None) else None
        oth_dt = _parse_dt(oth.get("observed_at") or oth.get("received_at"))
        min_apart = abs((rep_dt - oth_dt).total_seconds()) / 60.0 if (rep_dt and oth_dt) else 0.0

        is_near = dist_m is not None and dist_m <= 500.0 and min_apart <= 90.0
        if is_near:
            nearby_ids.append(oth["id"])

        sim = nlp.semantic_similarity_score(report.get("message") or "", oth.get("message") or "")
        lm_same = bool(
            report.get("landmark")
            and oth.get("landmark")
            and report["landmark"].strip().lower() == oth["landmark"].strip().lower()
        )
        # Semantic duplicate across EN/HI/MR/Hinglish (never deletes or merges; sets independent flag!)
        if sim >= 0.42 and (is_near or lm_same or not has_coords):
            duplicate_candidates.append(
                {
                    "report_id": oth["id"],
                    "similarity_basis": "multilingual_concept_and_char_ngram",
                    "distance_m": round(dist_m, 1) if dist_m is not None else None,
                    "semantic_match": sim >= 0.42,
                    "summary": (oth.get("message") or "")[:90],
                }
            )

    possible_duplicate = len(duplicate_candidates) > 0
    non_dup_nearby = [nid for nid in nearby_ids if nid not in {d["report_id"] for d in duplicate_candidates}]
    src5_nearby = {
        "available": len(other_reports) > 0,
        "supports": len(non_dup_nearby) > 0,
        "nearby_count": len(nearby_ids),
        "nearby_report_ids": nearby_ids,
        "non_duplicate_nearby_count": len(non_dup_nearby),
        "possible_duplicate": possible_duplicate,
        "duplicate_count": len(duplicate_candidates),
        "detail": (
            f"{len(nearby_ids)} nearby SOS report(s) within 500m ({len(duplicate_candidates)} flagged as possible semantic duplicate)."
            if nearby_ids or duplicate_candidates
            else "No nearby SOS cluster detected within 500m."
        ),
    }

    # 6. Authorised rescue team observations & responder confirmation
    team_obs = [
        dict(t)
        for t in q(
            "SELECT * FROM overlooked_team_observations WHERE incident_id=%s ORDER BY observed_at DESC",
            (incident_id,),
        ).fetchall()
    ]
    matched_team_obs = []
    for t in team_obs:
        if matched_community_id and t.get("community_id") == matched_community_id:
            matched_team_obs.append(t)
        elif has_coords and t.get("latitude") is not None and t.get("longitude") is not None:
            if geo.haversine_m(float(lat), float(lon), float(t["latitude"]), float(t["longitude"])) <= 600.0:
                matched_team_obs.append(t)

    responder_confirmed = bool(existing_verif and existing_verif.get("responder_confirmed"))
    team_confirms_need = any(t["outcome"] == "needs_help" and t["verified_status"] == "verified" for t in matched_team_obs)
    team_contradicts = any(
        t["outcome"] == "contact_confirmed"
        and t["scope"] == "community_wide"
        and t["verified_status"] == "verified"
        and t.get("notes")
        and "no assistance needed" in t["notes"].lower()
        for t in matched_team_obs
    )
    if team_confirms_need:
        responder_confirmed = True

    src6_team = {
        "available": responder_confirmed or len(matched_team_obs) > 0,
        "supports": responder_confirmed or team_confirms_need,
        "contradicts": team_contradicts,
        "matched_observations": len(matched_team_obs),
        "detail": (
            f"Confirmed on ground by authorised responder."
            if responder_confirmed
            else (
                "Field team reported community_wide check with no assistance needed, conflicting with urgent SOS."
                if team_contradicts
                else "No authorised rescue team ground confirmation yet."
            )
        ),
    }

    # Apply Explainable Verification Rules (NEVER invent confidence %, NEVER mark fake!)
    corroborating_sources = sum(
        [
            1 if src2_satellite["supports"] else 0,
            1 if src3_weather["supports"] else 0,
            1 if src4_gis["supports"] else 0,
            1 if src5_nearby["supports"] else 0,
        ]
    )
    any_external_available = any(
        [src2_satellite["available"], src3_weather["available"], src4_gis["available"], src5_nearby["available"], src6_team["available"]]
    )

    if existing_verif and existing_verif.get("human_review_status") == "escalated" and not responder_confirmed and team_contradicts:
        category = "conflicting_evidence"
        explanation = "Escalated urgent SOS conflicts with ground team check; human verification required."
    elif responder_confirmed:
        category = "confirmed_by_responder"
        explanation = "Confirmed by an authorised rescue responder on the ground."
    elif team_contradicts or (
        existing_verif and existing_verif.get("verification_category") == "conflicting_evidence"
    ):
        category = "conflicting_evidence"
        explanation = "Active citizen SOS conflicts with a field observation or contradictory report; kept visible for coordinator adjudication."
    elif corroborating_sources >= 2:
        category = "supported_by_multiple_sources"
        explanation = (
            f"Supported by citizen report plus {corroborating_sources} independent corroborating source(s) "
            f"(Satellite={src2_satellite['supports']}, Weather={src3_weather['supports']}, GIS={src4_gis['supports']}, NearbySOS={src5_nearby['supports']})."
        )
    elif (not has_coords and not report.get("landmark")) or not any_external_available:
        category = "insufficient_information"
        explanation = "Supporting satellite, weather, and ground evidence are currently unavailable or location is incomplete; SOS remains actionable for verification."
    else:
        category = "unverified"
        explanation = "Registered citizen SOS awaiting multi-source corroboration or authorised responder check; never dismissed due to missing imagery or feeds."

    return {
        "verification_category": category,
        "verification_label": CATEGORY_LABELS[category],
        "possible_duplicate": possible_duplicate,
        "duplicate_candidates": duplicate_candidates,
        "duplicate_of_report_id": duplicate_candidates[0]["report_id"] if duplicate_candidates else None,
        "nearby_report_ids": nearby_ids,
        "matched_community_id": matched_community_id,
        "confidence_pct": None,  # Prohibited: never invent verification confidence %
        "responder_confirmed": responder_confirmed,
        "explanation_text": explanation,
        "evidence_sources": {
            "1_citizen_report": src1_citizen,
            "2_sentinel1_flood": src2_satellite,
            "3_imd_weather": src3_weather,
            "4_gis_elevation_infra": src4_gis,
            "5_nearby_reports_cluster": src5_nearby,
            "6_authorised_team_obs": src6_team,
        },
    }
