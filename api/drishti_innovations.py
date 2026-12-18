"""Community Checks (Silent Zone Detection), Dynamic Rescue Replanning, and Chiplun Exercise."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import heapq
import json
import secrets
from . import allocation, assessment, geo, store

DEFAULT_SILENCE_MINUTES = 30
DEFAULT_HEARTBEAT_FRESHNESS_MINUTES = 5

CLASSIFICATION_META = {
    "SOS received": {"color": "red", "label": "SOS received", "db_cls": "SOS RECEIVED"},
    "Check contact": {"color": "orange", "label": "Check contact", "db_cls": "CHECK CONTACT"},
    "Reporting unavailable": {"color": "purple", "label": "Reporting unavailable", "db_cls": "REPORTING UNAVAILABLE"},
    "Monitoring": {"color": "blue", "label": "Monitoring", "db_cls": "MONITORING"},
    "Contact verified": {"color": "blue", "label": "Contact verified", "db_cls": "MONITORING"},
    "Outside mapped zone": {"color": "blue", "label": "Outside mapped zone", "db_cls": "MONITORING"},
    "Exposure unknown": {"color": "grey", "label": "Exposure unknown", "db_cls": "EXPOSURE UNKNOWN"},
    "Withdrawn": {"color": "grey", "label": "Withdrawn", "db_cls": "EXPOSURE UNKNOWN"},
}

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
}


def _parse_dt(val: str | datetime | None) -> datetime | None:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val.astimezone(timezone.utc) if val.tzinfo else val.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(val).strip().replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _format_ist(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    ist = timezone(timedelta(hours=5, minutes=30))
    return dt.astimezone(ist).strftime("%Y-%m-%d %H:%M IST")


def _get_exercise_clock(q, incident_id: str) -> dict | None:
    row = q("SELECT * FROM incident_exercise_clocks WHERE incident_id=%s", (incident_id,)).fetchone()
    return dict(row) if row else None


def _bump_input_revision(q, incident_id: str, now_iso: str) -> int:
    clk = _get_exercise_clock(q, incident_id)
    if clk:
        nxt = int(clk.get("input_revision") or 1) + 1
        q(
            "UPDATE incident_exercise_clocks SET input_revision=%s, updated_at=%s WHERE incident_id=%s",
            (nxt, now_iso, incident_id),
        )
        return nxt
    q(
        """INSERT INTO incident_exercise_clocks
           (incident_id, controlled_now_utc, exposure_started_utc, input_revision, silence_minutes, heartbeat_freshness_minutes, is_exercise, updated_at)
           VALUES (%s, NULL, NULL, 2, %s, %s, FALSE, %s)
           ON CONFLICT (incident_id) DO UPDATE SET input_revision = incident_exercise_clocks.input_revision + 1, updated_at=%s""",
        (incident_id, DEFAULT_SILENCE_MINUTES, DEFAULT_HEARTBEAT_FRESHNESS_MINUTES, now_iso, now_iso),
    )
    row = q("SELECT input_revision FROM incident_exercise_clocks WHERE incident_id=%s", (incident_id,)).fetchone()
    return int(row["input_revision"]) if row else 2


def _current_input_revision(q, incident_id: str) -> int:
    clk = _get_exercise_clock(q, incident_id)
    return int(clk.get("input_revision") or 1) if clk else 1


def _resolve_hazard_state(q, *, incident_id: str, now_dt: datetime) -> dict:
    """Resolve current hazard polygons, reconciling supersedes_id / withdrawn alerts."""
    rows = [
        dict(r)
        for r in q(
            """SELECT id, source_id, supersedes_id, method, observed_at, valid_until, review_status, geometry_geojson, review_rationale
               FROM hazard_features
               WHERE incident_id=%s
               ORDER BY observed_at DESC, created_at DESC""",
            (incident_id,),
        ).fetchall()
    ]
    superseded_ids = {r["supersedes_id"] for r in rows if r.get("supersedes_id")}
    latest_by_source: dict[str, dict] = {}
    effective: list[dict] = []
    for r in rows:
        if r["id"] in superseded_ids:
            continue
        sid = r.get("source_id")
        if sid:
            if sid in latest_by_source:
                continue
            latest_by_source[sid] = r
        effective.append(r)

    active: list[dict] = []
    has_withdrawn = False
    has_expired = False
    has_unreviewed = False

    for r in effective:
        st = (r.get("review_status") or "").lower()
        if r.get("method") == "hazard_withdrawal" or st in ("rejected", "superseded"):
            has_withdrawn = True
            continue
        if st not in ("reviewed", "confirmed"):
            has_unreviewed = True
            continue
        exp = _parse_dt(r.get("valid_until"))
        if exp and exp <= now_dt:
            has_expired = True
            continue
        if r.get("geometry_geojson"):
            active.append(
                {
                    "id": r["id"],
                    "source_id": r.get("source_id"),
                    "observed_at": str(r["observed_at"]),
                    "valid_until": str(r["valid_until"]) if r.get("valid_until") else None,
                    "geometry": json.loads(r["geometry_geojson"]),
                }
            )

    if active:
        state = "active"
    elif has_withdrawn:
        state = "withdrawn"
    elif has_expired:
        state = "expired"
    elif has_unreviewed:
        state = "unreviewed"
    else:
        state = "missing"

    return {"state": state, "active": active, "raw_count": len(rows)}


def validate_no_pii(obj: dict) -> None:
    for k in obj.keys():
        if str(k).lower() in FORBIDDEN_PII_KEYS:
            raise ValueError(f"Personal identifier or household coordinate field '{k}' is prohibited in community intake.")


def import_communities_geojson(
    q,
    *,
    incident_id: str,
    fc: dict,
    actor_id: str,
    default_source: str | None = None,
    default_observed_at: str | None = None,
    default_valid_until: str | None = None,
) -> dict:
    """Import authorized community points or boundaries from GeoJSON FeatureCollection ([lon, lat])."""
    if not isinstance(fc, dict) or fc.get("type") != "FeatureCollection":
        raise ValueError("Payload must be a valid GeoJSON FeatureCollection.")
    features = fc.get("features")
    if not isinstance(features, list) or not features:
        raise ValueError("GeoJSON FeatureCollection must contain at least one feature.")

    src = fc.get("source") or (fc.get("metadata") or {}).get("source") or default_source or "authorized_geojson_import"
    obs_top = fc.get("observed_at") or (fc.get("metadata") or {}).get("observed_at") or default_observed_at
    val_top = fc.get("valid_until") or (fc.get("metadata") or {}).get("valid_until") or default_valid_until

    now_dt = store.utcnow()
    now_iso = now_dt.isoformat(timespec="seconds")
    inc = q("SELECT * FROM incidents WHERE id=%s", (incident_id,)).fetchone()
    if not inc:
        raise ValueError("Incident not found.")
    is_demo = bool(fc.get("exercise_only")) or ("[DEMO ONLY]" in inc["title"])

    imported_ids: list[str] = []
    for idx, feat in enumerate(features):
        if not isinstance(feat, dict) or feat.get("type") != "Feature":
            raise ValueError(f"Feature #{idx} is invalid.")
        props = feat.get("properties") or {}
        validate_no_pii(props)
        geom = feat.get("geometry")
        assessment.validate_geojson_geometry(geom, "EPSG:4326")
        gtype = geom["type"]
        if gtype not in ("Point", "Polygon", "MultiPolygon"):
            raise ValueError(f"Community geometry must be Point, Polygon, or MultiPolygon; got {gtype}.")

        obs_str = props.get("observed_at") or obs_top or now_iso
        if _parse_dt(obs_str) is None:
            raise ValueError("observed_at must be a valid timezone-aware ISO timestamp.")
        val_str = props.get("valid_until") or val_top
        if val_str and _parse_dt(val_str) is None:
            raise ValueError("valid_until must be a valid timezone-aware ISO timestamp.")

        ext_id = str(props.get("community_id") or feat.get("id") or f"comm_{idx + 1}")
        name = str(props.get("name") or f"Sector {ext_id}")
        pop = props.get("population_estimate")
        if pop is not None:
            pop = int(pop)
            if pop < 0:
                raise ValueError("population_estimate cannot be negative.")

        boundary_json = None
        rep_point = bool(props.get("representative_point", False))
        if gtype == "Point":
            lon, lat = float(geom["coordinates"][0]), float(geom["coordinates"][1])
        else:
            boundary_json = json.dumps(geom)
            pts = assessment._coords_of(geom)
            lon = sum(p[0] for p in pts) / len(pts)
            lat = sum(p[1] for p in pts) / len(pts)
        geo.validate_coords(lat, lon)

        existing = q(
            "SELECT * FROM communities WHERE incident_id=%s AND external_community_id=%s",
            (incident_id, ext_id),
        ).fetchone()
        if existing:
            prev_obs = _parse_dt(existing.get("observed_at"))
            cur_obs = _parse_dt(obs_str)
            if prev_obs and cur_obs and cur_obs < prev_obs:
                continue
            cid = existing["id"]
            new_v = int(existing["version"]) + 1
            q(
                """UPDATE communities
                   SET name=%s, population_estimate=%s, latitude=%s, longitude=%s,
                       geom=ST_SetSRID(ST_MakePoint(%s,%s),4326), boundary_geojson=%s, geometry_type=%s,
                       representative_point=%s, source_name=%s, observed_at=%s, valid_until=%s,
                       version=%s, updated_at=%s
                   WHERE id=%s""",
                (name, pop, lat, lon, lon, lat, boundary_json, gtype, rep_point, src, obs_str, val_str, new_v, now_iso, cid),
            )
        else:
            cid = store.new_id("com")
            q(
                """INSERT INTO communities
                   (id, incident_id, external_community_id, name, population_estimate, latitude, longitude, geom,
                    boundary_geojson, geometry_type, representative_point, source_name, observed_at, valid_until,
                    reporting_coverage_ok, coverage_window_ok, comms_status, last_reporting_at, state_label, is_demo, created_at, updated_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,ST_SetSRID(ST_MakePoint(%s,%s),4326),%s,%s,%s,%s,%s,%s,TRUE,TRUE,'available',%s,'Monitoring',%s,%s,%s)""",
                (cid, incident_id, ext_id, name, pop, lat, lon, lon, lat, boundary_json, gtype, rep_point, src, obs_str, val_str, obs_str, is_demo, now_iso, now_iso),
            )
        imported_ids.append(cid)

    _bump_input_revision(q, incident_id, now_iso)
    store.record_audit(
        q,
        actor_user_id=actor_id,
        actor_role="command",
        incident_id=incident_id,
        action="drishti.communities_geojson_imported",
        entity_type="incident",
        entity_id=incident_id,
        rationale=f"Imported {len(imported_ids)} community geometries from {src}",
    )
    return {"imported_count": len(imported_ids), "community_ids": imported_ids, "source": src}


def import_sos_health_json(q, *, incident_id: str, payload: dict, actor_id: str) -> dict:
    """Import aggregate SOS counts and reporting feed health with dedup and out-of-order protection."""
    if payload.get("incident_id") and payload["incident_id"] != incident_id:
        raise ValueError("Payload incident_id does not match target incident.")
    records = payload.get("records")
    if not isinstance(records, list) or not records:
        raise ValueError("Aggregate SOS/health JSON must contain non-empty 'records' list.")

    src = payload.get("source") or "authorized_aggregate_sos_import"
    top_obs = payload.get("observed_at")
    top_val = payload.get("valid_until")
    now_iso = store.utcnow_iso()

    applied = 0
    deduplicated = 0
    ignored_stale = 0

    for idx, rec in enumerate(records):
        validate_no_pii(rec)
        eid = str(rec.get("event_id") or "")
        if not eid:
            raise ValueError(f"Record #{idx} missing required stable 'event_id'.")
        if q("SELECT id FROM drishti_events WHERE event_key=%s", (eid,)).fetchone():
            deduplicated += 1
            continue

        ext_cid = str(rec.get("community_id") or "")
        comm = q(
            "SELECT * FROM communities WHERE incident_id=%s AND (id=%s OR external_community_id=%s)",
            (incident_id, ext_cid, ext_cid),
        ).fetchone()
        if not comm:
            raise ValueError(f"Community '{ext_cid}' not found in incident {incident_id}.")

        obs_str = rec.get("observed_at") or top_obs or rec.get("heartbeat_at")
        obs_dt = _parse_dt(obs_str)
        if obs_dt is None:
            raise ValueError(f"Record #{idx} missing valid timezone-aware 'observed_at'.")
        hb_str = rec.get("heartbeat_at") or obs_str
        val_str = rec.get("valid_until") or top_val

        prev_obs_dt = _parse_dt(comm.get("last_report_observed_at"))
        if prev_obs_dt and obs_dt < prev_obs_dt:
            ignored_stale += 1
            continue

        cov_ok = bool(rec.get("coverage_ok", True))
        cov_win = bool(rec.get("coverage_window_ok", cov_ok))
        comms = str(rec.get("comms_status") or ("available" if cov_ok else "unavailable"))
        sos_val = rec.get("sos_count")
        if sos_val is not None:
            sos_val = int(sos_val)
            if sos_val < 0:
                raise ValueError("sos_count cannot be negative.")
        elif not cov_ok:
            sos_val = None  # Never coerce failed reporting to zero!

        new_v = int(comm["version"]) + 1
        q(
            """UPDATE communities
               SET external_sos_count=%s, reporting_coverage_ok=%s, coverage_window_ok=%s,
                   comms_status=%s, last_reporting_at=%s, last_report_observed_at=%s,
                   source_name=%s, valid_until=%s, version=%s, updated_at=%s
               WHERE id=%s""",
            (
                sos_val,
                cov_ok,
                cov_win,
                comms,
                hb_str,
                obs_dt.isoformat(timespec="seconds"),
                src,
                val_str,
                new_v,
                now_iso,
                comm["id"],
            ),
        )
        q(
            """INSERT INTO drishti_events (id, incident_id, event_key, event_type, sub_event_type, payload_json, is_demo, actor_id, created_at)
               VALUES (%s,%s,%s,'field_condition','sos_health_import',%s,%s,%s,%s)""",
            (store.new_id("dev"), incident_id, eid, json.dumps(rec), bool(comm.get("is_demo")), actor_id, now_iso),
        )
        applied += 1

    if applied > 0:
        _bump_input_revision(q, incident_id, now_iso)
    return {"applied": applied, "deduplicated": deduplicated, "ignored_stale": ignored_stale, "source": src}


def _route_blocked_edges(q, now_dt: datetime) -> list[dict]:
    obs = q("SELECT edge_id, status, confidence, observed_at, notes FROM road_observations ORDER BY observed_at DESC, COALESCE(observed_seq, 0) DESC, id DESC").fetchall()
    seen: set[str] = set()
    blocked: list[dict] = []
    edges_by_id = {e["id"]: dict(e) for e in q("SELECT id, name, is_bridge FROM road_edges").fetchall()}
    for o in obs:
        eid = o.get("edge_id")
        if not eid or eid in seen:
            continue
        seen.add(eid)
        if _is_active_obs(o, now_dt) and o["status"] != "passable":
            ed = edges_by_id.get(eid) or {}
            blocked.append(
                {
                    "edge_id": eid,
                    "name": ed.get("name") or eid,
                    "is_bridge": bool(ed.get("is_bridge")),
                    "status": o["status"],
                    "notes": o.get("notes"),
                }
            )
    return blocked


def _is_active_obs(obs: dict, now_dt: datetime) -> bool:
    exp = _parse_dt(obs.get("valid_until"))
    if exp and exp <= now_dt:
        return False
    return True


def _screen_and_route_dijkstra(
    q,
    *,
    incident_id: str,
    origin_lat: float,
    origin_lon: float,
    dest_lat: float,
    dest_lon: float,
    active_hazards: list[dict],
    now_dt: datetime,
    vehicle_type: str = "any",
) -> dict:
    """Directed Dijkstra (heapq) screening closed edges and hazard intersections via screen_road_geometry()."""
    nodes = [dict(n) for n in q("SELECT id, latitude, longitude FROM road_nodes").fetchall()]
    edges = [dict(e) for e in q("SELECT *, ST_AsGeoJSON(geom) AS geometry_geojson FROM road_edges").fetchall()]
    if not nodes or not edges:
        return {"ok": False, "reason": "No verified road network imported."}

    for h in active_hazards:
        if assessment.point_covers_geometry(origin_lon, origin_lat, h["geometry"]):
            return {"ok": False, "reason": "Origin staging point falls inside active hazard zone; select reviewed staging outside hazard."}
        if assessment.point_covers_geometry(dest_lon, dest_lat, h["geometry"]):
            return {"ok": False, "reason": "Destination staging point falls inside active hazard zone; use reviewed staging point outside hazard."}

    obs_rows = q("SELECT * FROM road_observations ORDER BY observed_at DESC, COALESCE(observed_seq, 0) DESC, id DESC").fetchall()
    latest_obs: dict[str, dict] = {}
    for o in obs_rows:
        eid = o.get("edge_id")
        if eid and eid not in latest_obs:
            latest_obs[eid] = o

    node_coords = {n["id"]: (float(n["latitude"]), float(n["longitude"])) for n in nodes}
    adj: dict[str, list[dict]] = {}
    excluded_reasons: list[dict] = []

    for e in edges:
        eid = e["id"]
        if (e.get("access_rule") or "yes").lower() in ("no", "private"):
            excluded_reasons.append({"edge_id": eid, "name": e.get("name") or eid, "reason": f"Access {e.get('access_rule')}"})
            continue
        obs = latest_obs.get(eid)
        if obs and _is_active_obs(obs, now_dt) and obs["status"] in ("closed", "flooded", "obstructed", "inspection_required"):
            excluded_reasons.append({"edge_id": eid, "name": e.get("name") or eid, "reason": f"Road {obs['status']}"})
            continue

        e_geom = json.loads(e["geometry_geojson"])
        if any(assessment.screen_road_geometry(e_geom, h["geometry"]) for h in active_hazards):
            excluded_reasons.append({"edge_id": eid, "name": e.get("name") or eid, "reason": "Intersects active flood hazard zone (screen_road)"})
            continue

        u_lat, u_lon = node_coords[e["from_node_id"]]
        v_lat, v_lon = node_coords[e["to_node_id"]]
        dist_m = float(e.get("length_m") or geo.haversine_m(u_lat, u_lon, v_lat, v_lon))
        mins = float(e["travel_minutes"]) if e.get("travel_minutes") is not None else round((dist_m / 1000.0) / 30.0 * 60.0, 2)
        rec = {
            "edge_id": eid,
            "name": e.get("name") or eid,
            "from": e["from_node_id"],
            "to": e["to_node_id"],
            "length_m": dist_m,
            "minutes": mins,
            "coords": e_geom.get("coordinates") or [[u_lon, u_lat], [v_lon, v_lat]],
        }
        adj.setdefault(e["from_node_id"], []).append(rec)
        if not bool(e.get("oneway")):
            rev = {**rec, "from": e["to_node_id"], "to": e["from_node_id"], "coords": list(reversed(rec["coords"]))}
            adj.setdefault(e["to_node_id"], []).append(rev)

    start_node = min(node_coords.keys(), key=lambda nid: geo.haversine_m(origin_lat, origin_lon, *node_coords[nid]))
    end_node = min(node_coords.keys(), key=lambda nid: geo.haversine_m(dest_lat, dest_lon, *node_coords[nid]))
    if (
        geo.haversine_m(origin_lat, origin_lon, *node_coords[start_node]) > 750.0
        or geo.haversine_m(dest_lat, dest_lon, *node_coords[end_node]) > 750.0
    ):
        return {"ok": False, "reason": "No verified staging node within road snap tolerance.", "excluded": excluded_reasons}

    # Python heapq Dijkstra minimizing travel minutes, breaking ties by distance & edge IDs
    pq: list[tuple[float, float, tuple[str, ...], str, list[dict]]] = [(0.0, 0.0, (), start_node, [])]
    best: dict[str, tuple[float, float, tuple[str, ...]]] = {start_node: (0.0, 0.0, ())}
    chosen_path: list[dict] | None = None

    while pq:
        cost_m, cost_d, e_tup, u, path = heapq.heappop(pq)
        if (cost_m, cost_d, e_tup) > best.get(u, (cost_m, cost_d, e_tup)):
            continue
        if u == end_node:
            chosen_path = path
            break
        for ed in adj.get(u, []):
            nxt = ed["to"]
            nc = (round(cost_m + ed["minutes"], 4), round(cost_d + ed["length_m"], 2), e_tup + (ed["edge_id"],))
            if nxt not in best or nc < best[nxt]:
                best[nxt] = nc
                heapq.heappush(pq, (*nc, nxt, path + [ed]))

    if chosen_path is None:
        return {
            "ok": False,
            "reason": "No verified route available under current closures and active hazard exclusions; human review requested.",
            "excluded": excluded_reasons,
        }

    route_coords: list[list[float]] = []
    for seg in chosen_path:
        for pt in seg["coords"]:
            if not route_coords or route_coords[-1] != pt:
                route_coords.append(pt)
    if not route_coords:
        route_coords = [[origin_lon, origin_lat], [dest_lon, dest_lat]]
    route_geom = {"type": "LineString", "coordinates": route_coords}

    # Final full-route screen_road() safety verification
    if any(assessment.screen_road_geometry(route_geom, h["geometry"]) for h in active_hazards):
        return {
            "ok": False,
            "reason": "Final route geometry failed screen_road() clearance check against hazard boundary.",
            "excluded": excluded_reasons,
        }

    total_mins = round(sum(s["minutes"] for s in chosen_path), 1)
    total_dist = round(sum(s["length_m"] for s in chosen_path), 1)
    return {
        "ok": True,
        "edge_ids": [s["edge_id"] for s in chosen_path],
        "node_path": [start_node] + [s["to"] for s in chosen_path],
        "geometry_geojson": route_geom,
        "distance_m": total_dist,
        "estimated_minutes": total_mins,
        "turn_list": [f"{s['name']} ({s['minutes']} min)" for s in chosen_path],
        "field_confirmation_required": True,
        "excluded": excluded_reasons,
    }


def evaluate_communities(
    q,
    *,
    incident_id: str,
    silence_minutes: int | None = None,
    heartbeat_freshness_minutes: int | None = None,
    at_time: str | None = None,
    now_dt: datetime | None = None,
) -> dict:
    """Evaluate communities strictly by hazard validity, spatial exposure, SOS intake, coverage freshness, and 30m rule."""
    clk = _get_exercise_clock(q, incident_id)
    if at_time:
        now_dt = _parse_dt(at_time)
    if now_dt is None:
        now_dt = _parse_dt(clk.get("controlled_now_utc")) if (clk and clk.get("controlled_now_utc")) else store.utcnow()
    assert now_dt is not None
    now_iso = now_dt.isoformat(timespec="seconds")

    silence_thresh = int(silence_minutes or (clk.get("silence_minutes") if clk else None) or DEFAULT_SILENCE_MINUTES)
    hb_thresh = int(heartbeat_freshness_minutes or (clk.get("heartbeat_freshness_minutes") if clk else None) or DEFAULT_HEARTBEAT_FRESHNESS_MINUTES)

    haz_res = _resolve_hazard_state(q, incident_id=incident_id, now_dt=now_dt)
    haz_state = haz_res["state"]
    hazards = haz_res["active"]

    exposure_started_dt = _parse_dt(clk.get("exposure_started_utc")) if (clk and clk.get("exposure_started_utc")) else None
    if exposure_started_dt is None and hazards:
        dts = [_parse_dt(h["observed_at"]) for h in hazards if _parse_dt(h["observed_at"]) is not None]
        exposure_started_dt = min(dts) if dts else None
    elapsed_exposure_min = round((now_dt - exposure_started_dt).total_seconds() / 60.0, 1) if exposure_started_dt else None

    communities = [
        dict(c)
        for c in q(
            "SELECT * FROM communities WHERE incident_id=%s ORDER BY COALESCE(external_community_id, id) ASC, name ASC",
            (incident_id,),
        ).fetchall()
    ]
    reports = [
        dict(r)
        for r in q(
            """SELECT id, landmark, latitude, longitude, help_type, danger_reported, status, received_at, observed_at
               FROM citizen_reports
               WHERE incident_id=%s AND status != 'resolved'""",
            (incident_id,),
        ).fetchall()
    ]
    depots = [
        dict(d)
        for d in q(
            "SELECT id, name, latitude, longitude FROM depots WHERE incident_id=%s AND latitude IS NOT NULL AND longitude IS NOT NULL LIMIT 1",
            (incident_id,),
        ).fetchall()
    ]
    has_roads = int(q("SELECT COUNT(*) AS c FROM road_edges").fetchone()["c"]) > 0

    evaluated = []
    ver_queue = []
    unavail_queue = []

    for comm in communities:
        lon, lat = float(comm["longitude"]), float(comm["latitude"])
        gtype = comm.get("geometry_type") or "Point"
        rep_point = bool(comm.get("representative_point", False))

        if haz_state != "active":
            exposed = False
            exposure_status = "withdrawn" if haz_state == "withdrawn" else "exposure_unknown"
        else:
            if comm.get("boundary_geojson") and gtype in ("Polygon", "MultiPolygon"):
                b_geom = json.loads(comm["boundary_geojson"])
                exposed = any(assessment.polygon_positive_overlap(b_geom, h["geometry"]) for h in hazards)
            else:
                exposed = any(assessment.point_covers_geometry(lon, lat, h["geometry"]) for h in hazards)
            exposure_status = "exposed" if exposed else "outside_mapped_zone"

        # Valid unique citizen reports for this incident matching community (since exposure began or currently open)
        matched_ids: list[str] = []
        cname_low = comm["name"].strip().lower()
        ext_low = (comm.get("external_community_id") or "").strip().lower()
        for rep in reports:
            near = (
                rep.get("latitude") is not None
                and rep.get("longitude") is not None
                and geo.haversine_m(lat, lon, float(rep["latitude"]), float(rep["longitude"])) <= 150.0
            )
            lm = (rep.get("landmark") or "").strip().lower()
            lm_match = bool(lm) and (cname_low in lm or lm in cname_low or (ext_low and f"community {ext_low}" in lm))
            if near or lm_match:
                matched_ids.append(rep["id"])

        ext_sos = comm.get("external_sos_count")
        report_sos_count = len(matched_ids)
        if ext_sos is not None:
            known_sos: int | None = max(report_sos_count, int(ext_sos)) if report_sos_count > 0 else int(ext_sos)
            # If a citizen/simulated SOS added records beyond initial seed snapshot, prefer report sum when larger or additive
            if report_sos_count > 0 and int(ext_sos) == 0:
                known_sos = report_sos_count
        else:
            known_sos = report_sos_count if (report_sos_count > 0 or bool(comm.get("reporting_coverage_ok"))) else None

        assistance_open = bool((known_sos or 0) > 0)
        road_accessible = None
        if has_roads and depots:
            r_chk = _screen_and_route_dijkstra(
                q,
                incident_id=incident_id,
                origin_lat=float(depots[0]["latitude"]),
                origin_lon=float(depots[0]["longitude"]),
                dest_lat=lat,
                dest_lon=lon,
                active_hazards=hazards,
                now_dt=now_dt,
            )
            road_accessible = bool(r_chk.get("ok"))

        last_hb_dt = _parse_dt(comm.get("last_reporting_at"))
        hb_age_min = round((now_dt - last_hb_dt).total_seconds() / 60.0, 1) if last_hb_dt else None
        cov_flag = bool(comm.get("reporting_coverage_ok"))
        cov_win = bool(comm.get("coverage_window_ok", True))
        comms_st = str(comm.get("comms_status") or "unknown")
        hb_fresh = hb_age_min is not None and 0.0 <= hb_age_min <= hb_thresh

        coverage_healthy = cov_flag and cov_win and comms_st == "available" and hb_fresh
        if not cov_flag or comms_st in ("unavailable", "missing"):
            coverage_status = "unavailable"
        elif not cov_win:
            coverage_status = "incomplete"
        elif not hb_fresh:
            coverage_status = "stale"
        else:
            coverage_status = "healthy"

        cv_dt = _parse_dt(comm.get("last_contact_verified_at"))
        contact_verified = bool(cv_dt and (not exposure_started_dt or cv_dt >= exposure_started_dt))
        orig_flag = comm.get("original_flag")
        ver_task_id = comm.get("verification_task_id")

        if haz_state == "withdrawn":
            state_label = "Withdrawn"
            why = "Referenced hazard alert was withdrawn or cancelled. Any open assistance requests remain preserved."
            next_step = "Reconcile replacement polygon or keep open SOS requests active."
        elif haz_state != "active":
            state_label = "Exposure unknown"
            why = f"Hazard exposure is unavailable ({haz_state}); point outside/missing zone is never proof of safety."
            next_step = "Obtain reviewed, unexpired flood polygon boundary before confirming exposure."
        elif not exposed:
            state_label = "Outside mapped zone"
            why = "Outside current reviewed hazard boundary (note: point outside zone is not proof of safety)."
            next_step = "Continue routine monitoring; inspect updated flood boundaries if released."
        elif (known_sos or 0) > 0:
            state_label = "SOS received"
            why = f"{known_sos} valid unique SOS report(s) recorded during active exposure window."
            next_step = "Track open assistance mission and stage supply/rescue dispatch via Plan Changes."
        elif not coverage_healthy:
            state_label = "Reporting unavailable"
            why = (
                f"Inside mapped flood zone with reporting coverage {coverage_status} "
                f"(heartbeat age: {hb_age_min if hb_age_min is not None else 'missing'} min, window ok: {cov_win}). "
                "Zero/missing reports never implies zero victims."
            )
            next_step = "Restore communication link or dispatch field welfare scout via verification queue."
            if not ver_task_id:
                ver_task_id = store.new_id("vtsk")
            if not orig_flag:
                orig_flag = "Reporting unavailable"
        elif contact_verified:
            state_label = "Contact verified"
            why = (
                f"Independent welfare confirmation recorded at {_format_ist(cv_dt)} via "
                f"{comm.get('contact_source') or 'authorized channel'} ({comm.get('contact_notes') or 'confirmed'})."
            )
            next_step = "Maintain monitoring; original flag preserved in audit history."
        elif elapsed_exposure_min is None or elapsed_exposure_min < silence_thresh:
            state_label = "Monitoring"
            why = (
                f"Inside mapped flood zone with healthy reporting coverage; {elapsed_exposure_min or 0:.0f} min "
                f"elapsed since exposure began (< {silence_thresh} min check-contact threshold)."
            )
            next_step = f"Re-evaluate automatically once {silence_thresh} minutes of confirmed exposure elapse."
        else:
            state_label = "Check contact"
            why = (
                f"Exposed inside flood zone for {elapsed_exposure_min:.0f} min (>= {silence_thresh} min), "
                f"full healthy coverage (heartbeat {hb_age_min:.0f} min old), and 0 SOS reports received. "
                "Zero SOS never confirms residents are safe."
            )
            next_step = "Complete independent voice/radio welfare check or create field communication task."
            if not ver_task_id:
                ver_task_id = store.new_id("vtsk")
            if not orig_flag:
                orig_flag = "Check contact"

        meta = CLASSIFICATION_META[state_label]
        q(
            """UPDATE communities
               SET classification=%s, state_label=%s, original_flag=%s, exposed=%s, road_accessible=%s,
                   sos_count=%s, why_flagged=%s, verification_task_id=%s, updated_at=%s
               WHERE id=%s""",
            (
                meta["db_cls"],
                state_label,
                orig_flag,
                exposed,
                road_accessible,
                int(known_sos or 0),
                why,
                ver_task_id,
                now_iso,
                comm["id"],
            ),
        )

        item = {
            **comm,
            "classification": state_label,
            "state_label": state_label,
            "exposure_status": exposure_status,
            "coverage_status": coverage_status,
            "coverage_healthy": coverage_healthy,
            "coverage_window_ok": cov_win,
            "welfare_status": "verified" if contact_verified else ("check_required" if state_label in ("Check contact", "Reporting unavailable") else "unverified"),
            "original_flag": orig_flag,
            "exposed": exposed,
            "road_accessible": road_accessible,
            "sos_count": known_sos,
            "assistance_request_open": assistance_open,
            "matched_report_ids": matched_ids,
            "why_flagged": why,
            "next_verification_step": next_step,
            "verification_task_id": ver_task_id,
            "elapsed_minutes": elapsed_exposure_min,
            "heartbeat_age_minutes": hb_age_min,
            "population_note": f"{comm['population_estimate']} (community total, never trapped count)" if comm.get("population_estimate") is not None else "Unknown community total",
            "representative_point": rep_point,
            "evaluated_at_ist": _format_ist(now_dt),
            "exposure_started_ist": _format_ist(exposure_started_dt),
            "last_reporting_ist": _format_ist(last_hb_dt),
            "last_contact_verified_ist": _format_ist(cv_dt),
            "color_indicator": meta["color"],
            "badge_label": meta["label"],
            "verification_status": (
                "verified"
                if state_label == "Contact verified"
                else ("pending_contact" if state_label in ("Check contact", "Reporting unavailable") else "not_required")
            ),
        }
        evaluated.append(item)
        if state_label in ("Check contact", "Reporting unavailable"):
            ver_queue.append(item)
        if state_label == "Reporting unavailable":
            unavail_queue.append(item)

    return {
        "incident_id": incident_id,
        "evaluated_at": now_iso,
        "evaluated_at_ist": _format_ist(now_dt),
        "exposure_started_at": exposure_started_dt.isoformat(timespec="seconds") if exposure_started_dt else None,
        "exposure_started_ist": _format_ist(exposure_started_dt),
        "hazard_state": haz_state,
        "hazard_count": len(hazards),
        "input_revision": _current_input_revision(q, incident_id),
        "silence_threshold_minutes": silence_thresh,
        "heartbeat_freshness_minutes": hb_thresh,
        "rule_basis": "Rule-based decision support only (non-predictive; zero agency auto-dispatch).",
        "communities": evaluated,
        "verification_queue": ver_queue,
        "reporting_unavailable_queue": unavail_queue,
        "hazards": [{"id": h["id"], "observed_at": h["observed_at"], "valid_until": h["valid_until"], "geometry": h["geometry"]} for h in hazards],
        "summary": {
            "total": len(evaluated),
            "exposed": sum(1 for c in evaluated if c["exposed"]),
            "check_contact": sum(1 for c in evaluated if c["state_label"] == "Check contact"),
            "reporting_unavailable": sum(1 for c in evaluated if c["state_label"] == "Reporting unavailable"),
            "sos_received": sum(1 for c in evaluated if c["state_label"] == "SOS received"),
            "outside_mapped_zone": sum(1 for c in evaluated if c["state_label"] == "Outside mapped zone"),
            "monitoring": sum(1 for c in evaluated if c["state_label"] == "Monitoring"),
            "contact_verified": sum(1 for c in evaluated if c["state_label"] == "Contact verified"),
            "exposure_unknown": sum(1 for c in evaluated if c["state_label"] == "Exposure unknown"),
            "withdrawn": sum(1 for c in evaluated if c["state_label"] == "Withdrawn"),
            "open_requests": sum(1 for c in evaluated if c["assistance_request_open"]),
        },
    }


def compute_and_propose_replan(
    q,
    *,
    incident_id: str,
    trigger_event_id: str | None,
    replan_reason: str,
    actor_id: str | None,
    is_demo: bool = False,
    initial_approved: bool = False,
    input_revision: int | None = None,
    recheck_better_route: bool = False,
) -> dict:
    """Compute route-, team-, and resource-constrained plan revision using Dijkstra + screen_road()."""
    clk = _get_exercise_clock(q, incident_id)
    now_dt = _parse_dt(clk.get("controlled_now_utc")) if (clk and clk.get("controlled_now_utc")) else store.utcnow()
    assert now_dt is not None
    now_iso = now_dt.isoformat(timespec="seconds")

    comm_eval = evaluate_communities(q, incident_id=incident_id, now_dt=now_dt)
    active_hazards = comm_eval["hazards"]

    # Synchronize Opportunity 1 (6-input overlooked settlements) automatically when present
    ov_summary = None
    ov_cnt = q("SELECT COUNT(*) AS c FROM settlement_features WHERE incident_id=%s", (incident_id,)).fetchone()["c"]
    if int(ov_cnt) > 0:
        from .overlooked import store_repo as ov_repo

        ov_res = ov_repo.run_assessment(q, incident_id=incident_id)
        ov_summary = ov_res["summary"]
        for ras_h in [ov_res.get("raster_layer")] if ov_res.get("raster_layer") else []:
            if ras_h and ras_h.get("bbox_geojson"):
                # Keep hazard geometries aligned if settlement raster is present without polygon vector
                pass

    blocked_edges = _route_blocked_edges(q, now_dt)
    blocked_ids = {b["edge_id"] for b in blocked_edges}

    prev_row = q(
        "SELECT * FROM rescue_plans WHERE incident_id=%s ORDER BY version_num DESC LIMIT 1",
        (incident_id,),
    ).fetchone()
    prev_approved_row = q(
        "SELECT * FROM rescue_plans WHERE incident_id=%s AND status='approved' ORDER BY version_num DESC LIMIT 1",
        (incident_id,),
    ).fetchone()
    baseline_compare_row = prev_approved_row or prev_row
    prev_version = int(prev_row["version_num"]) if prev_row else None
    prev_snapshot = json.loads(baseline_compare_row["plan_snapshot_json"]) if baseline_compare_row else {}
    prev_missions_by_id = {m["mission_id"]: m for m in prev_snapshot.get("mission_plans", [])}

    depots = [dict(d) for d in q("SELECT * FROM depots WHERE incident_id=%s ORDER BY created_at ASC", (incident_id,)).fetchall()]
    origin_lat = float(depots[0]["latitude"]) if depots and depots[0].get("latitude") is not None else None
    origin_lon = float(depots[0]["longitude"]) if depots and depots[0].get("longitude") is not None else None

    teams = [dict(t) for t in q("SELECT * FROM teams WHERE incident_id=%s ORDER BY id ASC", (incident_id,)).fetchall()]
    missions = [
        dict(m)
        for m in q(
            "SELECT * FROM missions WHERE incident_id=%s AND status NOT IN ('completed', 'cancelled') ORDER BY created_at ASC",
            (incident_id,),
        ).fetchall()
    ]
    assignments = [
        dict(a)
        for a in q(
            "SELECT * FROM assignments WHERE incident_id=%s AND status IN ('pending_ack', 'accepted', 'held') ORDER BY assigned_at DESC",
            (incident_id,),
        ).fetchall()
    ]
    active_asg_by_m: dict[str, dict] = {}
    for a in assignments:
        if a["mission_id"] not in active_asg_by_m:
            active_asg_by_m[a["mission_id"]] = a

    used_team_ids: set[str] = set()
    mission_plans: list[dict] = []
    team_by_id = {t["id"]: t for t in teams}
    has_roads = int(q("SELECT COUNT(*) AS c FROM road_edges").fetchone()["c"]) > 0

    invs = [dict(i) for i in q("SELECT i.*, d.name AS depot_name FROM inventories i JOIN depots d ON d.id=i.depot_id WHERE d.incident_id=%s ORDER BY i.item_name ASC", (incident_id,)).fetchall()]
    reqs = [dict(r) for r in q("SELECT * FROM resource_requests WHERE incident_id=%s ORDER BY created_at ASC", (incident_id,)).fetchall()]
    today = now_dt.date()
    lot_bals = {i["id"]: allocation.compute_lot_balances(i, today=today) for i in invs}

    stock_by_item: dict[str, dict] = {}
    for i in invs:
        lb = lot_bals[i["id"]]
        k = i["item_name"]
        ent = stock_by_item.setdefault(k, {"item_name": k, "unit": i["unit"], "free_stock": 0, "reserved": 0, "unusable": 0})
        if lb["usable"] and lb["free_stock"] is not None:
            ent["free_stock"] += max(0, int(lb["free_stock"]))
        elif lb["physically_present"] is not None:
            ent["unusable"] += max(0, int(lb["physically_present"]))
        ent["reserved"] += max(0, int(lb["reserved"]))

    demand_by_item: dict[str, int] = {}
    for r in reqs:
        if r.get("requested_qty"):
            demand_by_item[r["item_name"]] = demand_by_item.get(r["item_name"], 0) + max(0, int(r["requested_qty"]))

    resource_changes = []
    prev_res_map = {x["item_name"]: x for x in prev_snapshot.get("resource_summary", [])}
    for item_name, st in sorted(stock_by_item.items()):
        dem = demand_by_item.get(item_name, 0)
        prev_ent = prev_res_map.get(item_name)
        allocated = min(dem, st["free_stock"] + st["reserved"])
        shortfall = max(0, dem - allocated)
        resource_changes.append(
            {
                "item_name": item_name,
                "unit": st["unit"],
                "previous_free_stock": prev_ent["free_stock"] if prev_ent else st["free_stock"],
                "free_stock": st["free_stock"],
                "allocated": allocated,
                "demand": dem,
                "shortfall": shortfall,
                "changed": bool(prev_ent and prev_ent["free_stock"] != st["free_stock"]),
            }
        )

    # Pass 1: Evaluate route/team preservation first and lock unaffected teams so no recomputed mission steals them
    pre_eval: list[dict] = []
    for m in missions:
        mid = m["id"]
        cur_asg = active_asg_by_m.get(mid)
        assigned_team = team_by_id.get(cur_asg["team_id"]) if cur_asg else None

        existing_route_ok = False
        existing_route_info = None
        if m.get("active_route_id"):
            rv = q("SELECT * FROM route_versions WHERE id=%s", (m["active_route_id"],)).fetchone()
            if rv and rv["status"] == "valid":
                rv_edges = json.loads(rv["edge_ids_json"] or "[]")
                rv_geom = json.loads(rv["geometry_geojson"])
                hits_hazard = any(assessment.screen_road_geometry(rv_geom, h["geometry"]) for h in active_hazards)
                if not hits_hazard and not any(eid in blocked_ids for eid in rv_edges):
                    existing_route_ok = True
                    existing_route_info = {
                        "ok": True,
                        "edge_ids": rv_edges,
                        "distance_m": float(rv["distance_m"]),
                        "estimated_minutes": rv.get("estimated_minutes"),
                        "geometry_geojson": rv_geom,
                        "turn_list": json.loads(rv.get("turn_list_json") or "[]") if rv.get("turn_list_json") else [],
                    }

        team_still_ok = bool(assigned_team and assigned_team["status"] in ("available", "en_route", "assigned"))
        unaffected = bool(cur_asg and cur_asg["status"] in ("pending_ack", "accepted") and existing_route_ok and team_still_ok)
        if unaffected and recheck_better_route and has_roads and origin_lat is not None and m.get("latitude") is not None and existing_route_info:
            cand_recheck = _screen_and_route_dijkstra(
                q,
                incident_id=incident_id,
                origin_lat=origin_lat,
                origin_lon=origin_lon,
                dest_lat=float(m["latitude"]),
                dest_lon=float(m["longitude"]),
                active_hazards=active_hazards,
                now_dt=now_dt,
                vehicle_type=m.get("required_vehicle") or "any",
            )
            if cand_recheck.get("ok") and (cand_recheck["estimated_minutes"] or 0) < (existing_route_info.get("estimated_minutes") or 1e9):
                unaffected = False
        if unaffected and assigned_team:
            if assigned_team["id"] in used_team_ids:
                unaffected = False
            else:
                used_team_ids.add(assigned_team["id"])
        # Route from live recorded vehicle/team position if available, otherwise depot origin
        veh_lat = float(assigned_team["last_lat"]) if (assigned_team and assigned_team.get("last_lat") is not None) else origin_lat
        veh_lon = float(assigned_team["last_lon"]) if (assigned_team and assigned_team.get("last_lon") is not None) else origin_lon
        pre_eval.append(
            {
                "m": m,
                "assigned_team": assigned_team,
                "veh_lat": veh_lat,
                "veh_lon": veh_lon,
                "existing_route_ok": existing_route_ok,
                "existing_route_info": existing_route_info,
                "team_still_ok": team_still_ok,
                "unaffected": unaffected,
            }
        )

    # Pass 2: Build plan entries without double-booking any locked or newly allocated team
    for item in pre_eval:
        m = item["m"]
        mid = m["id"]
        prev_m = prev_missions_by_id.get(mid)
        assigned_team = item["assigned_team"]
        veh_lat = item["veh_lat"]
        veh_lon = item["veh_lon"]
        existing_route_ok = item["existing_route_ok"]
        existing_route_info = item["existing_route_info"]
        team_still_ok = item["team_still_ok"]
        unaffected = item["unaffected"]

        if unaffected and assigned_team:
            route_out = existing_route_info
            chosen_team = assigned_team
            preservation_note = "Unaffected assignment and route preserved."
        else:
            route_out = {"ok": False, "reason": "No verified route available."}
            if has_roads and veh_lat is not None and veh_lon is not None and m.get("latitude") is not None:
                route_out = _screen_and_route_dijkstra(
                    q,
                    incident_id=incident_id,
                    origin_lat=veh_lat,
                    origin_lon=veh_lon,
                    dest_lat=float(m["latitude"]),
                    dest_lon=float(m["longitude"]),
                    active_hazards=active_hazards,
                    now_dt=now_dt,
                    vehicle_type=m.get("required_vehicle") or "any",
                )

            chosen_team = None
            if team_still_ok and assigned_team and assigned_team["id"] not in used_team_ids and route_out.get("ok"):
                chosen_team = assigned_team
            elif route_out.get("ok"):
                req_v = m.get("required_vehicle") or "any"
                for cand in teams:
                    if cand["id"] in used_team_ids:
                        continue
                    if cand["status"] not in ("available", "en_route"):
                        continue
                    if req_v != "any" and cand["vehicle_type"] not in (req_v, "any"):
                        continue
                    chosen_team = cand
                    break
            if chosen_team:
                used_team_ids.add(chosen_team["id"])
            preservation_note = (
                "Previous route invalidated; recomputed candidate awaiting operator review."
                if (prev_m and prev_m.get("route_available") and route_out.get("ok"))
                else ("No verified route available; leave unassigned & request human review." if not route_out.get("ok") else "Initial candidate plan generated.")
            )

        prev_route_summary = prev_m.get("proposed_route") if prev_m else None
        prev_eta = prev_route_summary.get("estimated_minutes") if prev_route_summary else None
        upd_eta = route_out.get("estimated_minutes") if route_out.get("ok") else None
        eta_delta = round(upd_eta - prev_eta, 1) if (upd_eta is not None and prev_eta is not None) else None

        mission_plans.append(
            {
                "mission_id": mid,
                "title": m["title"],
                "location_name": m["location_name"],
                "urgency": m["urgency"],
                "status": m["status"] if route_out.get("ok") else "unassigned_needs_review",
                "preserved_unaffected": unaffected,
                "preservation_note": preservation_note,
                "previous_route_invalid": bool(prev_m and not existing_route_ok),
                "team_id": chosen_team["id"] if chosen_team else None,
                "team_name": chosen_team["name"] if chosen_team else "Unassigned (human review required)",
                "previous_team_name": prev_m.get("team_name") if prev_m else None,
                "route_available": bool(route_out.get("ok")),
                "route_status": "Verified route candidate (field confirmation needed)" if route_out.get("ok") else "No verified route available",
                "route_reason": route_out.get("reason") if not route_out.get("ok") else None,
                "previous_route": prev_route_summary,
                "proposed_route": (
                    {
                        "edge_ids": route_out["edge_ids"],
                        "node_path": route_out.get("node_path"),
                        "distance_m": route_out["distance_m"],
                        "estimated_minutes": upd_eta,
                        "geometry_geojson": route_out["geometry_geojson"],
                        "turn_list": route_out.get("turn_list") or [],
                    }
                    if route_out.get("ok")
                    else None
                ),
                "previous_eta_min": prev_eta,
                "updated_eta_min": upd_eta,
                "eta_delta_min": eta_delta,
            }
        )

    team_availability = [
        {
            "id": t["id"],
            "name": t["name"],
            "vehicle_type": t["vehicle_type"],
            "status": t["status"],
            "last_lat": t.get("last_lat"),
            "last_lon": t.get("last_lon"),
            "assigned_in_plan": t["id"] in used_team_ids,
        }
        for t in teams
    ]
    rev_num = input_revision if input_revision is not None else _current_input_revision(q, incident_id)

    affected_missions = [mp["mission_id"] for mp in mission_plans if not mp["preserved_unaffected"]]
    route_dependencies = {
        mp["mission_id"]: mp["proposed_route"]["edge_ids"] if mp.get("proposed_route") else []
        for mp in mission_plans
    }
    snapshot = {
        "mission_plans": mission_plans,
        "blocked_edges": blocked_edges,
        "resource_summary": [{"item_name": r["item_name"], "unit": r["unit"], "free_stock": r["free_stock"], "allocated": r["allocated"], "demand": r["demand"], "shortfall": r["shortfall"]} for r in resource_changes],
        "resource_changes": resource_changes,
        "team_availability": team_availability,
        "vehicle_positions": [
            {"team_id": t["id"], "name": t["name"], "latitude": t["last_lat"], "longitude": t["last_lon"], "status": t["status"]}
            for t in teams
            if t.get("last_lat") is not None and t.get("last_lon") is not None
        ],
        "affected_missions": affected_missions,
        "route_dependencies": route_dependencies,
        "community_summary": ov_summary if ov_summary else comm_eval["summary"],
        "overlooked_summary": ov_summary,
        "verification_tasks_separate": [c["id"] for c in comm_eval["verification_queue"]],
    }
    diff_summary = {
        "previous_version_num": prev_version,
        "input_revision": rev_num,
        "blocked_edge_count": len(blocked_edges),
        "missions_recomputed": len(affected_missions),
        "missions_preserved": sum(1 for mp in mission_plans if mp["preserved_unaffected"]),
        "no_route_count": sum(1 for mp in mission_plans if not mp["route_available"]),
        "resource_shortfalls": [r for r in resource_changes if r["shortfall"] > 0],
        "unavailable_teams": [t["name"] for t in teams if t["status"] == "offline"],
    }

    next_ver = (prev_version or 0) + 1
    plan_id = store.new_id("rpl")
    st_val = "approved" if initial_approved else "proposed"
    q(
        """INSERT INTO rescue_plans
           (id, incident_id, version_num, status, trigger_event_id, replan_reason, previous_version_num,
            input_revision, supersedes_plan_id, affected_missions_json, route_dependencies_json,
            plan_snapshot_json, diff_summary_json, approved_by, approved_at, is_demo, created_by, created_at)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            plan_id,
            incident_id,
            next_ver,
            st_val,
            trigger_event_id,
            replan_reason,
            prev_version,
            rev_num,
            prev_row["id"] if prev_row else None,
            json.dumps(affected_missions),
            json.dumps(route_dependencies),
            json.dumps(snapshot),
            json.dumps(diff_summary),
            actor_id if initial_approved else None,
            now_iso if initial_approved else None,
            is_demo,
            actor_id,
            now_iso,
        ),
    )

    notification_id = None
    if st_val == "proposed" and prev_row is not None:
        notification_id = store.new_id("cnot")
        sev = "critical" if (diff_summary["no_route_count"] > 0 or diff_summary["blocked_edge_count"] > 0) else "high"
        notif_title = f"Plan v{next_ver} awaiting commander approval"
        notif_msg = f"{replan_reason} · {len(affected_missions)} affected mission(s), {diff_summary['missions_preserved']} unaffected preserved."
        q(
            """INSERT INTO commander_notifications
               (id, incident_id, plan_id, plan_version, trigger_event_id, severity, title, message,
                affected_missions_json, status, created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'unread',%s)""",
            (
                notification_id,
                incident_id,
                plan_id,
                next_ver,
                trigger_event_id,
                sev,
                notif_title,
                notif_msg,
                json.dumps(affected_missions),
                store.utcnow_iso(),
            ),
        )
        store.publish_outbox(
            q,
            event_type="drishti.commander_notification",
            scope_type="incident",
            scope_id=incident_id,
            entity_type="commander_notification",
            entity_id=notification_id,
            entity_version=next_ver,
            payload={"plan_version": next_ver, "severity": sev, "title": notif_title},
        )

    store.publish_outbox(
        q,
        event_type="drishti.plan_proposed",
        scope_type="incident",
        scope_id=incident_id,
        entity_type="rescue_plan",
        entity_id=plan_id,
        entity_version=next_ver,
        payload={"version_num": next_ver, "input_revision": rev_num, "status": st_val, "reason": replan_reason},
    )
    return {
        "id": plan_id,
        "incident_id": incident_id,
        "version_num": next_ver,
        "input_revision": rev_num,
        "status": st_val,
        "replan_reason": replan_reason,
        "previous_version_num": prev_version,
        "notification_id": notification_id,
        "snapshot": snapshot,
        "diff_summary": diff_summary,
        "created_at": now_iso,
        "created_at_ist": _format_ist(now_dt),
    }


def _invalidate_routes_using_edge(q, *, edge_id: str, reason: str, incident_id: str | None = None) -> list[str]:
    affected_routes: list[str] = []
    affected_missions: list[str] = []
    sql = "SELECT id, mission_id, incident_id, edge_ids_json FROM route_versions WHERE status='valid'"
    params: tuple = ()
    if incident_id:
        sql += " AND incident_id=%s"
        params = (incident_id,)
    for rv in q(sql, params).fetchall():
        eids = json.loads(rv["edge_ids_json"] or "[]")
        if edge_id in eids:
            q("UPDATE route_versions SET status='invalidated' WHERE id=%s", (rv["id"],))
            affected_routes.append(rv["id"])
            if rv.get("mission_id"):
                affected_missions.append(rv["mission_id"])
    for mid in set(affected_missions):
        q(
            "UPDATE assignments SET status='held', notes=%s, version=version+1 WHERE mission_id=%s AND status IN ('pending_ack','accepted')",
            (reason, mid),
        )
    return affected_routes


def _find_edge_by_id_or_name(q, *, edge_id: str | None = None, edge_name: str | None = None) -> str | None:
    if edge_id:
        r = q("SELECT id FROM road_edges WHERE id=%s", (edge_id,)).fetchone()
        if r:
            return r["id"]
    if edge_name:
        r = q("SELECT id FROM road_edges WHERE name=%s OR id=%s LIMIT 1", (edge_name, edge_name)).fetchone()
        if r:
            return r["id"]
        r2 = q("SELECT id FROM road_edges WHERE name LIKE %s LIMIT 1", (f"%{edge_name}%",)).fetchone()
        if r2:
            return r2["id"]
    return None


def process_drishti_event(
    q,
    *,
    incident_id: str,
    event_type: str,
    event_key: str | None,
    payload: dict,
    actor_id: str,
    actor_role: str,
) -> dict:
    """Validate, deduplicate, apply event atomically, and return updated community & plan states."""
    ekey = event_key or store.new_id("evk")
    dup = q("SELECT * FROM drishti_events WHERE event_key=%s", (ekey,)).fetchone()
    if dup:
        return {
            "id": dup["id"],
            "event_key": ekey,
            "deduplicated": True,
            "event_type": dup["sub_event_type"] or dup["event_type"],
            "triggered_replan_version": dup["triggered_replan_version"],
            "communities": evaluate_communities(q, incident_id=incident_id),
        }

    inc = q("SELECT * FROM incidents WHERE id=%s", (incident_id,)).fetchone()
    if not inc:
        raise ValueError("Incident not found")
    is_demo = "[DEMO ONLY]" in inc["title"] or "[Exercise" in inc["title"]

    clk = _get_exercise_clock(q, incident_id)
    now_dt = _parse_dt(clk.get("controlled_now_utc")) if (clk and clk.get("controlled_now_utc")) else store.utcnow()
    assert now_dt is not None
    now_iso = now_dt.isoformat(timespec="seconds")

    # Reject out-of-order late event if observed_at explicitly older than latest recorded event for same target
    obs_param = _parse_dt(payload.get("observed_at"))
    evt_id = store.new_id("dev")
    replan_reason = payload.get("notes") or f"Trigger event: {event_type}"
    db_event_type = event_type if event_type in (
        "new_sos", "silent_community", "road_closure", "bridge_closure",
        "flood_expansion", "team_unavailable", "resource_shortage",
        "warning_updated", "field_condition", "contact_verified", "demo_reset"
    ) else "field_condition"

    no_op = False
    if event_type == "new_sos":
        cid = payload.get("community_id")
        comm = (
            q("SELECT * FROM communities WHERE incident_id=%s AND (id=%s OR external_community_id=%s)", (incident_id, cid, cid)).fetchone()
            if cid
            else None
        )
        if comm and obs_param:
            prev_obs = _parse_dt(comm.get("last_report_observed_at"))
            if prev_obs and obs_param < prev_obs:
                no_op = True
        if not no_op:
            lat = float(comm["latitude"]) if comm else float(payload.get("latitude") or inc.get("center_lat") or 17.529)
            lon = float(comm["longitude"]) if comm else float(payload.get("longitude") or inc.get("center_lon") or 73.5275)
            lm = comm["name"] if comm else payload.get("landmark") or "Reported sector SOS"
            msg = payload.get("message") or f"[EXERCISE SOS] Flood assistance requested near {lm}"
            rep_id = store.new_id("rep")
            sec_hash = hashlib.sha256(secrets.token_bytes(32)).hexdigest()
            rep_obs = (obs_param or now_dt).isoformat(timespec="seconds")
            q(
                """INSERT INTO citizen_reports
                   (id, idempotency_key, tracking_hash, incident_id, help_type, message, headcount, danger_reported,
                    location_mode, landmark, latitude, longitude, geom, observed_at, status, waiting_started_at, received_at, version)
                   VALUES (%s,%s,%s,%s,'evacuation',%s,%s,TRUE,'pin',%s,%s,%s,ST_SetSRID(ST_MakePoint(%s,%s),4326),%s,'received',%s,%s,1)""",
                (rep_id, f"drishti_{ekey}", sec_hash, incident_id, msg, payload.get("headcount"), lm, lat, lon, lon, lat, rep_obs, rep_obs, rep_obs),
            )
            if comm:
                q("UPDATE communities SET last_report_observed_at=%s, updated_at=%s WHERE id=%s", (rep_obs, now_iso, comm["id"]))
            # Interconnect Opportunity 1 overlooked settlements when present
            if q("SELECT COUNT(*) AS c FROM settlement_features WHERE incident_id=%s", (incident_id,)).fetchone()["c"] > 0:
                from .overlooked import store_repo as ov_repo

                target_cid = cid or payload.get("settlement_id")
                if target_cid:
                    ov_repo.ingest_evidence(
                        q,
                        incident_id=incident_id,
                        evidence_type="sos_reports",
                        payload={
                            "source": "replan_event_sos",
                            "event_id": f"drishti_{ekey}",
                            "community_id": target_cid,
                            "status": "open",
                            "observed_at": rep_obs,
                            "latitude": lat,
                            "longitude": lon,
                        },
                        data_mode="replay" if is_demo else "exercise",
                        actor_id=actor_id,
                    )
            replan_reason = payload.get("notes") or f"New SOS received for {lm}"

    elif event_type in ("feed_failure", "restore_coverage"):
        cid = payload.get("community_id")
        comm = (
            q("SELECT * FROM communities WHERE incident_id=%s AND (id=%s OR external_community_id=%s)", (incident_id, cid, cid)).fetchone()
            if cid
            else q("SELECT * FROM communities WHERE incident_id=%s ORDER BY name ASC LIMIT 1", (incident_id,)).fetchone()
        )
        if comm:
            if obs_param:
                prev_obs = _parse_dt(comm.get("last_report_observed_at"))
                if prev_obs and obs_param < prev_obs:
                    no_op = True
            if not no_op:
                healthy = event_type == "restore_coverage"
                hb_iso = (obs_param or now_dt).isoformat(timespec="seconds") if healthy else comm.get("last_reporting_at")
                q(
                    """UPDATE communities
                       SET reporting_coverage_ok=%s, coverage_window_ok=%s, comms_status=%s,
                           last_reporting_at=%s, last_report_observed_at=%s,
                           external_sos_count=CASE WHEN %s THEN COALESCE(external_sos_count, 0) ELSE NULL END,
                           updated_at=%s, version=version+1
                       WHERE id=%s""",
                    (
                        healthy,
                        healthy,
                        "available" if healthy else "unavailable",
                        hb_iso,
                        (obs_param or now_dt).isoformat(timespec="seconds"),
                        healthy,
                        now_iso,
                        comm["id"],
                    ),
                )
                replan_reason = payload.get("notes") or (
                    f"Reporting coverage restored for {comm['name']}" if healthy else f"Reporting feed failure simulated on {comm['name']}"
                )

    elif event_type == "silent_community":
        lat = float(payload.get("latitude") or 17.526)
        lon = float(payload.get("longitude") or 73.526)
        name = payload.get("name") or f"Silent Sector {evt_id[-4:]}"
        old_ts = (now_dt - timedelta(minutes=1)).isoformat(timespec="seconds")
        cid = store.new_id("com")
        q(
            """INSERT INTO communities
               (id, incident_id, name, population_estimate, latitude, longitude, geom, reporting_coverage_ok,
                coverage_window_ok, comms_status, last_reporting_at, state_label, is_demo, created_at, updated_at)
               VALUES (%s,%s,%s,%s,%s,%s,ST_SetSRID(ST_MakePoint(%s,%s),4326),TRUE,TRUE,'available',%s,'Check contact',%s,%s,%s)""",
            (cid, incident_id, name, payload.get("population_estimate"), lat, lon, lon, lat, old_ts, is_demo, now_iso, now_iso),
        )
        replan_reason = f"Newly identified silent exposed community: {name}"

    elif event_type in ("road_closure", "bridge_closure", "road_reopened"):
        target_eid = _find_edge_by_id_or_name(q, edge_id=payload.get("edge_id"), edge_name=payload.get("edge_name"))
        if not target_eid and event_type in ("bridge_closure", "road_closure"):
            if event_type == "bridge_closure":
                row = q(
                    """SELECT re.id FROM road_edges re
                       LEFT JOIN (
                           SELECT edge_id, status FROM road_observations
                           ORDER BY observed_at DESC, COALESCE(observed_seq, 0) DESC, id DESC
                       ) ro ON ro.edge_id=re.id
                       WHERE re.is_bridge=TRUE
                       ORDER BY re.length_m ASC LIMIT 1"""
                ).fetchone()
                target_eid = row["id"] if row else None
            if not target_eid:
                row = q(
                    """SELECT re.id FROM road_edges re
                       LEFT JOIN road_observations ro ON ro.edge_id=re.id AND ro.status != 'passable'
                       WHERE ro.id IS NULL ORDER BY re.is_bridge DESC, re.length_m ASC LIMIT 1"""
                ).fetchone()
                target_eid = row["id"] if row else None
        if target_eid:
            latest = q(
                "SELECT status, COALESCE(observed_seq, 0) AS seq FROM road_observations WHERE edge_id=%s ORDER BY observed_at DESC, COALESCE(observed_seq, 0) DESC, id DESC LIMIT 1",
                (target_eid,),
            ).fetchone()
            desired = "passable" if event_type == "road_reopened" else "closed"
            if latest and latest["status"] == desired:
                no_op = True
            elif not latest and desired == "passable":
                no_op = True
            else:
                max_seq_row = q("SELECT COALESCE(MAX(observed_seq), 0) AS ms FROM road_observations").fetchone()
                next_seq = int(max_seq_row["ms"] or 0) + 1
                q(
                    """INSERT INTO road_observations
                       (id, edge_id, incident_id, status, confidence, observed_at, observed_seq, notes, reported_by)
                       VALUES (%s,%s,%s,%s,'confirmed',%s,%s,%s,%s)""",
                    (store.new_id("rob"), target_eid, incident_id, desired, now_iso, next_seq, replan_reason, actor_id),
                )
                if desired == "closed":
                    _invalidate_routes_using_edge(q, edge_id=target_eid, reason=replan_reason, incident_id=incident_id)
                replan_reason = payload.get("notes") or (
                    f"Bridge/road reopened for review ({target_eid}); new candidate plan proposed."
                    if desired == "passable"
                    else f"Confirmed {event_type.replace('_', ' ')} ({target_eid}); affected routes invalidated and alternatives recomputed."
                )

    elif event_type in ("flood_expansion", "hazard_updated", "hazard_withdrawn"):
        sid = payload.get("source_id")
        hf = (
            q("SELECT * FROM hazard_features WHERE incident_id=%s AND source_id=%s ORDER BY observed_at DESC LIMIT 1", (incident_id, sid)).fetchone()
            if sid
            else q("SELECT * FROM hazard_features WHERE incident_id=%s ORDER BY observed_at DESC LIMIT 1", (incident_id,)).fetchone()
        )
        if event_type == "hazard_withdrawn" and hf:
            q(
                """INSERT INTO hazard_features
                   (id, incident_id, hazard_type, source_type, source_id, source_hash, classification,
                    method, method_version, crs, unit, observed_at, review_status, reviewed_by, reviewed_at,
                    review_rationale, supersedes_id, geometry_geojson, geom, version, created_by, created_at)
                   VALUES (%s,%s,'flood','manual_polygon',%s,%s,'human_confirmed','hazard_withdrawal','1.0',
                           'EPSG:4326','polygon',%s,'rejected',%s,%s,%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),1,%s,%s)""",
                (store.new_id("hf"), incident_id, hf.get("source_id") or "withdrawn_alert", hf["source_hash"], now_iso, actor_id, now_iso, replan_reason, hf["id"], hf["geometry_geojson"], hf["geometry_geojson"], actor_id, now_iso),
            )
            replan_reason = payload.get("notes") or "Hazard alert withdrawn; open SOS requests preserved."
        elif payload.get("geometry"):
            g = payload["geometry"]
            assessment.validate_geojson_geometry(g, "EPSG:4326")
            g_json = json.dumps(g)
            q(
                """INSERT INTO hazard_features
                   (id, incident_id, hazard_type, source_type, source_id, source_hash, classification,
                    method, method_version, crs, unit, observed_at, valid_until, review_status, reviewed_by, reviewed_at,
                    review_rationale, supersedes_id, geometry_geojson, geom, version, created_by, created_at)
                   VALUES (%s,%s,'flood','manual_polygon',%s,%s,'human_confirmed','revised_boundary','1.0',
                           'EPSG:4326','polygon',%s,%s,'reviewed',%s,%s,%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),1,%s,%s)""",
                (
                    store.new_id("hf"),
                    incident_id,
                    sid or "revised_zone",
                    hashlib.sha256(g_json.encode()).hexdigest(),
                    payload.get("observed_at") or now_iso,
                    payload.get("valid_until"),
                    actor_id,
                    now_iso,
                    replan_reason,
                    hf["id"] if hf else None,
                    g_json,
                    g_json,
                    actor_id,
                    now_iso,
                ),
            )
            replan_reason = payload.get("notes") or "Revised hazard polygon boundary applied."
        elif hf:
            g = json.loads(hf["geometry_geojson"])
            ring = g["coordinates"][0]
            cx = sum(p[0] for p in ring) / len(ring)
            cy = sum(p[1] for p in ring) / len(ring)
            expanded_ring = [[round(cx + (p[0] - cx) * 1.5, 6), round(cy + (p[1] - cy) * 1.5, 6)] for p in ring]
            exp_poly = {"type": "Polygon", "coordinates": [expanded_ring]}
            exp_json = json.dumps(exp_poly)
            q(
                """INSERT INTO hazard_features
                   (id, incident_id, hazard_type, source_type, source_id, source_hash, classification,
                    method, method_version, crs, unit, observed_at, valid_until, review_status, reviewed_by, reviewed_at,
                    review_rationale, supersedes_id, geometry_geojson, geom, version, created_by, created_at)
                   VALUES (%s,%s,'flood','manual_polygon',%s,%s,'human_confirmed','flood_expansion','1.0',
                           'EPSG:4326','polygon',%s,%s,'confirmed',%s,%s,%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),1,%s,%s)""",
                (store.new_id("hf"), incident_id, hf.get("source_id") or "sim_expansion", hashlib.sha256(exp_json.encode()).hexdigest(), now_iso, hf.get("valid_until"), actor_id, now_iso, replan_reason, hf["id"], exp_json, exp_json, actor_id, now_iso),
            )
            replan_reason = payload.get("notes") or "Flood boundary expanded across river corridor."

    elif event_type in ("team_unavailable", "team_restored"):
        tid = payload.get("team_id")
        if not tid:
            target_st = ("available", "en_route") if event_type == "team_unavailable" else ("offline",)
            t_row = q(
                f"SELECT id FROM teams WHERE incident_id=%s AND status IN ({','.join(['%s'] * len(target_st))}) ORDER BY id ASC LIMIT 1",
                (incident_id, *target_st),
            ).fetchone()
            tid = t_row["id"] if t_row else None
        if tid:
            nxt_st = "offline" if event_type == "team_unavailable" else "available"
            q("UPDATE teams SET status=%s, version=version+1 WHERE id=%s", (nxt_st, tid))
            if nxt_st == "offline":
                for asg in q("SELECT * FROM assignments WHERE team_id=%s AND status IN ('pending_ack','accepted')", (tid,)).fetchall():
                    q("UPDATE assignments SET status='held', notes=%s, version=version+1 WHERE id=%s", (replan_reason, asg["id"]))
            replan_reason = payload.get("notes") or f"Rescue team {tid} marked {nxt_st}"

    elif event_type in ("resource_shortage", "stock_updated"):
        iid = payload.get("inventory_id")
        inv = (
            q("SELECT i.* FROM inventories i JOIN depots d ON d.id=i.depot_id WHERE i.id=%s FOR UPDATE", (iid,)).fetchone()
            if iid
            else q("SELECT i.* FROM inventories i JOIN depots d ON d.id=i.depot_id WHERE d.incident_id=%s ORDER BY i.quantity DESC LIMIT 1 FOR UPDATE", (incident_id,)).fetchone()
        )
        if inv:
            cur_q = int(inv["quantity"] or 0)
            if payload.get("new_quantity") is not None:
                new_q = max(0, int(payload["new_quantity"]))
                delta = new_q - cur_q
            else:
                drop_qty = min(int(payload.get("reduction") or 10), max(0, cur_q - int(inv["reserved_qty"]) - int(inv["issued_qty"])))
                new_q = max(0, cur_q - drop_qty)
                delta = -drop_qty
            if delta == 0:
                no_op = True
            else:
                q("UPDATE inventories SET quantity=%s, version=version+1 WHERE id=%s", (new_q, inv["id"]))
                q(
                    "INSERT INTO stock_movements (id, inventory_id, reservation_id, movement_type, quantity_delta, reason, actor_id, created_at) VALUES (%s,%s,NULL,'reconcile',%s,%s,%s,%s)",
                    (store.new_id("mov"), inv["id"], delta, replan_reason, actor_id, now_iso),
                )
                replan_reason = payload.get("notes") or f"Stock updated for {inv['item_name']}: {cur_q} -> {new_q} {inv['unit']}"

    elif event_type == "clock_advance":
        if payload.get("controlled_now_utc"):
            clk_iso = _parse_dt(payload["controlled_now_utc"]).isoformat(timespec="seconds")  # type: ignore[union-attr]
            q(
                """INSERT INTO incident_exercise_clocks (incident_id, controlled_now_utc, exposure_started_utc, input_revision, silence_minutes, heartbeat_freshness_minutes, is_exercise, updated_at)
                   VALUES (%s,%s,%s,1,%s,%s,TRUE,%s)
                   ON CONFLICT (incident_id) DO UPDATE SET controlled_now_utc=%s, updated_at=%s""",
                (incident_id, clk_iso, payload.get("exposure_started_utc"), DEFAULT_SILENCE_MINUTES, DEFAULT_HEARTBEAT_FRESHNESS_MINUTES, now_iso, clk_iso, now_iso),
            )
            replan_reason = payload.get("notes") or f"Exercise clock updated to {clk_iso}"

    if no_op:
        latest_plan = q("SELECT version_num FROM rescue_plans WHERE incident_id=%s ORDER BY version_num DESC LIMIT 1", (incident_id,)).fetchone()
        return {
            "id": evt_id,
            "event_key": ekey,
            "event_type": event_type,
            "no_op": True,
            "deduplicated": True,
            "triggered_replan_version": int(latest_plan["version_num"]) if latest_plan else None,
            "communities": evaluate_communities(q, incident_id=incident_id),
        }

    new_rev = _bump_input_revision(q, incident_id, now_iso)
    q(
        """INSERT INTO drishti_events (id, incident_id, event_key, event_type, sub_event_type, payload_json, is_demo, actor_id, created_at)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (evt_id, incident_id, ekey, db_event_type, event_type, json.dumps(payload), is_demo, actor_id, now_iso),
    )

    plan = compute_and_propose_replan(
        q,
        incident_id=incident_id,
        trigger_event_id=evt_id,
        replan_reason=replan_reason,
        actor_id=actor_id,
        is_demo=is_demo,
        initial_approved=False,
        input_revision=new_rev,
        recheck_better_route=(event_type == "road_reopened"),
    )
    q("UPDATE drishti_events SET triggered_replan_version=%s WHERE id=%s", (plan["version_num"], evt_id))
    store.record_audit(
        q,
        actor_user_id=actor_id,
        actor_role=actor_role,
        incident_id=incident_id,
        action=f"drishti.event.{event_type}",
        entity_type="rescue_plan",
        entity_id=plan["id"],
        rationale=replan_reason,
        details={"event_id": evt_id, "plan_version": plan["version_num"], "input_revision": new_rev},
    )
    return {
        "id": evt_id,
        "event_key": ekey,
        "event_type": event_type,
        "deduplicated": False,
        "no_op": False,
        "input_revision": new_rev,
        "communities": evaluate_communities(q, incident_id=incident_id),
        "plan": plan,
    }


def reset_chiplun_demo_scenario(q, *, actor_id: str, actor_role: str) -> dict:
    """Reset the strictly isolated fictional Chiplun exercise at 10:00 IST (09:30 exposure start)."""
    now_iso = "2026-07-15T04:30:00+00:00"  # 10:00 IST controlled exercise clock
    exp_iso = "2026-07-15T04:00:00+00:00"  # 09:30 IST exposure start (30 min elapsed)
    hb_ok_iso = "2026-07-15T04:29:00+00:00"  # 09:59 IST heartbeat (1 min old <= 5 min rule)
    hb_stale_iso = "2026-07-15T04:10:00+00:00"  # 09:40 IST heartbeat (20 min old > 5 min rule)
    exp_valid_until = "2026-07-15T10:00:00+00:00"

    inc_id = "inc_demo_chiplun"
    for tbl in (
        "commander_notifications",
        "rescue_plans",
        "drishti_events",
        "communities",
        "incident_exercise_clocks",
        "hazard_features",
        "assignments",
        "route_versions",
        "missions",
        "resource_requests",
    ):
        q(f"DELETE FROM {tbl} WHERE incident_id=%s", (inc_id,))
    q("DELETE FROM stock_movements WHERE inventory_id IN (SELECT id FROM inventories WHERE depot_id='dep_demo_ch')")
    q("DELETE FROM inventories WHERE depot_id='dep_demo_ch'")
    q("DELETE FROM depots WHERE id='dep_demo_ch'")
    q("DELETE FROM teams WHERE incident_id=%s", (inc_id,))
    q("DELETE FROM road_observations WHERE incident_id=%s OR edge_id LIKE 'edge_ch_%'", (inc_id,))
    q("DELETE FROM road_edges WHERE id LIKE 'edge_ch_%'")
    q("DELETE FROM road_nodes WHERE id LIKE 'CH_%'")
    q("DELETE FROM citizen_reports WHERE id LIKE 'rep_demo_%'")
    q("DELETE FROM incidents WHERE id=%s", (inc_id,))

    q(
        """INSERT INTO incidents
           (id, title, hazard_type, area_name, center_lat, center_lon, severity, status, created_by, created_at, updated_at, version)
           VALUES (%s, '[DEMO ONLY · Exercise only] Chiplun Flood Simulation', 'flood', 'Chiplun-Vashishti (Exercise Only)', 17.5275, 73.5260, 'critical', 'active', %s, %s, %s, 1)""",
        (inc_id, actor_id, now_iso, now_iso),
    )
    q(
        """INSERT INTO incident_exercise_clocks
           (incident_id, controlled_now_utc, exposure_started_utc, input_revision, silence_minutes, heartbeat_freshness_minutes, is_exercise, updated_at)
           VALUES (%s,%s,%s,1,30,5,TRUE,%s)""",
        (inc_id, now_iso, exp_iso, now_iso),
    )

    for u in q("SELECT id, role FROM users WHERE is_active=TRUE").fetchall():
        mrole = "command" if u["role"] == "admin" else u["role"]
        q(
            "INSERT INTO incident_memberships (id, incident_id, user_id, role, created_at) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (incident_id, user_id) DO NOTHING",
            (store.new_id("mem"), inc_id, u["id"], mrole, now_iso),
        )

    # Directed exercise road graph: S -> T (direct, crosses flood), S -> N1 -> N2 -> T (12 min), S -> P -> T (18 min) + unaffected Upland
    nodes = [
        ("CH_S", 17.5300, 73.5200),
        ("CH_T", 17.5220, 73.5320),
        ("CH_N1", 17.5330, 73.5200),
        ("CH_N2", 17.5330, 73.5320),
        ("CH_P", 17.5220, 73.5200),
        ("CH_UPL_0", 17.5190, 73.5160),
        ("CH_UPL_1", 17.5190, 73.5220),
    ]
    for nid, lat, lon in nodes:
        q(
            "INSERT INTO road_nodes (id, external_node_id, latitude, longitude, geom) VALUES (%s,%s,%s,%s,ST_SetSRID(ST_MakePoint(%s,%s),4326))",
            (nid, nid, lat, lon, lon, lat),
        )

    node_map = {nid: (lat, lon) for nid, lat, lon in nodes}
    edges = [
        ("edge_ch_st", "S -> T Direct (Crosses Flood Zone)", "CH_S", "CH_T", 8.0),
        ("edge_ch_sn1", "S -> N1 North Approach", "CH_S", "CH_N1", 3.0),
        ("edge_ch_n1n2", "N1 -> N2 North Road", "CH_N1", "CH_N2", 6.0),
        ("edge_ch_n2t", "N2 -> T Staging Approach", "CH_N2", "CH_T", 3.0),
        ("edge_ch_sp", "S -> P South Bypass", "CH_S", "CH_P", 8.0),
        ("edge_ch_pt", "P -> T South Approach", "CH_P", "CH_T", 10.0),
        ("edge_ch_upl", "Upland Support Corridor [Exercise]", "CH_UPL_0", "CH_UPL_1", 7.0),
    ]
    for eid, name, fn, tn, mins in edges:
        f_lat, f_lon = node_map[fn]
        t_lat, t_lon = node_map[tn]
        dist_m = round(geo.haversine_m(f_lat, f_lon, t_lat, t_lon), 1)
        g_json = json.dumps({"type": "LineString", "coordinates": [[f_lon, f_lat], [t_lon, t_lat]]})
        is_br = eid == "edge_ch_n1n2"
        q(
            """INSERT INTO road_edges
               (id, external_way_id, from_node_id, to_node_id, name, highway_type, oneway, is_bridge, is_tunnel,
                access_rule, length_m, travel_minutes, weight_source, turn_restrictions, geom)
               VALUES (%s,%s,%s,%s,%s,'secondary',TRUE,%s,FALSE,'yes',%s,%s,'chiplun_exercise_minutes','[]',ST_SetSRID(ST_GeomFromGeoJSON(%s),4326))""",
            (eid, eid, fn, tn, name, is_br, dist_m, mins, g_json),
        )

    # Fictional Chiplun flood zone polygon (matches imports/samples/chiplun_zone.geojson)
    flood_poly = {
        "type": "Polygon",
        "coordinates": [[[73.5240, 17.5245], [73.5295, 17.5245], [73.5295, 17.5305], [73.5240, 17.5305], [73.5240, 17.5245]]],
    }
    f_json = json.dumps(flood_poly)
    q(
        """INSERT INTO hazard_features
           (id, incident_id, hazard_type, source_type, source_id, source_hash, classification,
            method, method_version, crs, unit, observed_at, valid_until, review_status, reviewed_by, reviewed_at,
            review_rationale, geometry_geojson, geom, version, created_by, created_at)
           VALUES (%s,%s,'flood','manual_polygon','chiplun_zone_alert_1',%s,'human_confirmed','exercise_zone','1.0',
                   'EPSG:4326','polygon',%s,%s,'confirmed',%s,%s,'[Exercise only] Fictional Chiplun flood polygon',%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),1,%s,%s)""",
        ("hf_demo_chiplun", inc_id, hashlib.sha256(f_json.encode()).hexdigest(), exp_iso, exp_valid_until, actor_id, now_iso, f_json, f_json, actor_id, now_iso),
    )

    # 4 Communities: A (Check contact), B (SOS received), C (Outside mapped zone), D (Reporting unavailable)
    demo_comms = [
        ("com_ch_A", "A", "Community A - Market Ward [Exercise]", 1450, 17.5270, 73.5250, True, True, "available", hb_ok_iso, 0, "Check contact"),
        ("com_ch_B", "B", "Community B - Riverfront [Exercise]", 980, 17.5290, 73.5275, True, True, "available", hb_ok_iso, 1, "SOS received"),
        ("com_ch_C", "C", "Community C - Hillside [Exercise]", 920, 17.5340, 73.5310, True, True, "available", hb_ok_iso, 0, "Outside mapped zone"),
        ("com_ch_D", "D", "Community D - Lowland Spur [Exercise]", 420, 17.5260, 73.5260, False, False, "unavailable", hb_stale_iso, None, "Reporting unavailable"),
    ]
    for cid, ext_id, nm, pop, lt, ln, rep_ok, cov_win, c_st, l_rep, ext_sos, st_lbl in demo_comms:
        q(
            """INSERT INTO communities
               (id, incident_id, external_community_id, name, population_estimate, latitude, longitude, geom,
                geometry_type, representative_point, source_name, observed_at, valid_until, last_report_observed_at,
                reporting_coverage_ok, coverage_window_ok, comms_status, last_reporting_at, state_label, external_sos_count, is_demo, created_at, updated_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,ST_SetSRID(ST_MakePoint(%s,%s),4326),'Point',FALSE,'chiplun_exercise_sample',%s,%s,%s,%s,%s,%s,%s,%s,%s,TRUE,%s,%s)""",
            (cid, inc_id, ext_id, nm, pop, lt, ln, ln, lt, exp_iso, exp_valid_until, l_rep, rep_ok, cov_win, c_st, l_rep, st_lbl, ext_sos, now_iso, now_iso),
        )

    # 1 confirmed SOS at Community B (preserves open request)
    q(
        """INSERT INTO citizen_reports
           (id, idempotency_key, tracking_hash, incident_id, help_type, message, headcount, danger_reported,
            location_mode, landmark, latitude, longitude, geom, observed_at, status, waiting_started_at, received_at, version)
           VALUES ('rep_demo_B','demo_chiplun_sos_B',%s,%s,'evacuation','[Exercise only] Assistance requested for Community B',12,TRUE,'pin','Community B - Riverfront [Exercise]',17.5290,73.5275,ST_SetSRID(ST_MakePoint(73.5275,17.5290),4326),%s,'reviewed',%s,%s,1)""",
        (hashlib.sha256(b"demo_chiplun_secret").hexdigest(), inc_id, hb_ok_iso, hb_ok_iso, hb_ok_iso),
    )

    # Depot at S + 30 Food Packs in stock for 45 requested (15-pack shortfall)
    q("INSERT INTO depots (id, incident_id, name, latitude, longitude, geom, created_by, created_at, version) VALUES ('dep_demo_ch',%s,'Start Depot S [Exercise]',17.5300,73.5200,ST_SetSRID(ST_MakePoint(73.5200,17.5300),4326),%s,%s,1)", (inc_id, actor_id, now_iso))
    q("INSERT INTO inventories (id, depot_id, item_name, category, unit, quantity, reserved_qty, issued_qty, counted_at, updated_by, version) VALUES ('inv_demo_food','dep_demo_ch','Food Packs','food','pack',30,0,0,%s,%s,1)", (now_iso, actor_id))
    q("INSERT INTO resource_requests (id, incident_id, site_name, item_name, unit, requested_qty, urgency, status, waiting_since, created_by, created_at, version) VALUES ('rrq_demo_mkt',%s,'Staging Point T (Community B Supply) [Exercise]','Food Packs','pack',45,'critical','open',%s,%s,%s,1)", (inc_id, hb_ok_iso, actor_id, now_iso))

    # 2 Teams with live vehicle positions + Supply Mission to Staging Point T (12-min North) + Unaffected Upland Mission
    q("INSERT INTO teams (id, incident_id, name, role_type, vehicle_type, capacity, status, last_lat, last_lon, last_fix_at, sharing_consent, geom, created_at, version) VALUES ('tm_demo_1',%s,'Chiplun Supply Unit-1 [Exercise]','logistics','truck',8,'available',17.5300,73.5200,%s,TRUE,ST_SetSRID(ST_MakePoint(73.5200,17.5300),4326),%s,1)", (inc_id, now_iso, now_iso))
    q("INSERT INTO teams (id, incident_id, name, role_type, vehicle_type, capacity, status, last_lat, last_lon, last_fix_at, sharing_consent, geom, created_at, version) VALUES ('tm_demo_2',%s,'Upland Med Unit-2 [Exercise]','medical','truck',6,'en_route',17.5190,73.5160,%s,TRUE,ST_SetSRID(ST_MakePoint(73.5160,17.5190),4326),%s,1)", (inc_id, now_iso, now_iso))

    q("INSERT INTO missions (id, incident_id, title, location_name, urgency, verified_headcount, required_vehicle, latitude, longitude, geom, status, rationale, approved_by, approved_at, created_by, created_at, updated_at, version) VALUES ('mis_demo_mkt',%s,'Community B Supply Trip -> Staging T [Exercise]','Staging Point T (outside flood zone)', 'critical',12,'truck',17.5220,73.5320,ST_SetSRID(ST_MakePoint(73.5320,17.5220),4326),'in_progress','Supply trip for Community B using outside-hazard staging T',%s,%s,%s,%s,%s,1)", (inc_id, actor_id, now_iso, actor_id, now_iso, now_iso))
    q("INSERT INTO missions (id, incident_id, title, location_name, urgency, verified_headcount, required_vehicle, latitude, longitude, geom, status, rationale, approved_by, approved_at, created_by, created_at, updated_at, version) VALUES ('mis_demo_upl',%s,'Upland Clinic Staging [Exercise]','Upland Support Corridor','medium',4,'truck',17.5190,73.5220,ST_SetSRID(ST_MakePoint(73.5220,17.5190),4326),'in_progress','Unaffected upland corridor assignment',%s,%s,%s,%s,%s,1)", (inc_id, actor_id, now_iso, actor_id, now_iso, now_iso))

    # Save valid initial baseline route for Upland (preserved) & North candidate route for T (so operator sees v1 candidate to approve!)
    r_upl = _screen_and_route_dijkstra(q, incident_id=inc_id, origin_lat=17.5190, origin_lon=73.5160, dest_lat=17.5190, dest_lon=73.5220, active_hazards=[{"geometry": flood_poly}], now_dt=_parse_dt(now_iso))  # type: ignore[arg-type]
    if r_upl.get("ok"):
        rid_u = store.new_id("rte")
        gu = json.dumps(r_upl["geometry_geojson"])
        q(
            """INSERT INTO route_versions
               (id, mission_id, incident_id, version_num, status, edge_ids_json, node_path_json, geometry_geojson,
                distance_m, estimated_minutes, weight_source, safety_note, mode, rank_label, turn_list_json, created_at, geom)
               VALUES (%s,'mis_demo_upl',%s,1,'valid',%s,%s,%s,%s,%s,'chiplun_exercise_minutes','Field check required','road','Shortest verified candidate',%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326))""",
            (rid_u, inc_id, json.dumps(r_upl["edge_ids"]), json.dumps(r_upl["node_path"]), gu, r_upl["distance_m"], r_upl["estimated_minutes"], json.dumps(r_upl["turn_list"]), now_iso, gu),
        )
        q("UPDATE missions SET active_route_id=%s WHERE id='mis_demo_upl'", (rid_u,))
        q("INSERT INTO assignments (id, mission_id, team_id, incident_id, status, route_version_id, assigned_by, assigned_at, acknowledged_at, version) VALUES ('asg_demo_2','mis_demo_upl','tm_demo_2',%s,'accepted',%s,%s,%s,%s,1)", (inc_id, rid_u, actor_id, now_iso, now_iso))

    r_mkt = _screen_and_route_dijkstra(q, incident_id=inc_id, origin_lat=17.5300, origin_lon=73.5200, dest_lat=17.5220, dest_lon=73.5320, active_hazards=[{"geometry": flood_poly}], now_dt=_parse_dt(now_iso))  # type: ignore[arg-type]
    if r_mkt.get("ok"):
        rid_m = store.new_id("rte")
        gm = json.dumps(r_mkt["geometry_geojson"])
        q(
            """INSERT INTO route_versions
               (id, mission_id, incident_id, version_num, status, edge_ids_json, node_path_json, geometry_geojson,
                distance_m, estimated_minutes, weight_source, safety_note, mode, rank_label, turn_list_json, created_at, geom)
               VALUES (%s,'mis_demo_mkt',%s,1,'valid',%s,%s,%s,%s,%s,'chiplun_exercise_minutes','Field check required','road','Shortest verified candidate',%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326))""",
            (rid_m, inc_id, json.dumps(r_mkt["edge_ids"]), json.dumps(r_mkt["node_path"]), gm, r_mkt["distance_m"], r_mkt["estimated_minutes"], json.dumps(r_mkt["turn_list"]), now_iso, gm),
        )
        q("UPDATE missions SET active_route_id=%s WHERE id='mis_demo_mkt'", (rid_m,))
        q("INSERT INTO assignments (id, mission_id, team_id, incident_id, status, route_version_id, assigned_by, assigned_at, acknowledged_at, version) VALUES ('asg_demo_1','mis_demo_mkt','tm_demo_1',%s,'pending_ack',%s,%s,%s,NULL,1)", (inc_id, rid_m, actor_id, now_iso))

    ev_id = store.new_id("dev")
    q(
        "INSERT INTO drishti_events (id, incident_id, event_key, event_type, sub_event_type, payload_json, triggered_replan_version, is_demo, actor_id, created_at) VALUES (%s,%s,%s,'demo_reset','demo_reset','{\"scenario\":\"chiplun_exercise\"}',1,TRUE,%s,%s)",
        (ev_id, inc_id, f"demo_reset_{store.new_id('r')}", actor_id, now_iso),
    )
    baseline = compute_and_propose_replan(
        q,
        incident_id=inc_id,
        trigger_event_id=ev_id,
        replan_reason="[Exercise only] Initial 12-min North candidate (S->N1->N2->T) awaiting approval",
        actor_id=actor_id,
        is_demo=True,
        initial_approved=False,
        input_revision=1,
    )
    store.record_audit(q, actor_user_id=actor_id, actor_role=actor_role, incident_id=inc_id, action="drishti.demo_reset", entity_type="incident", entity_id=inc_id, rationale="Chiplun reproducible exercise initialized")
    return {
        "incident_id": inc_id,
        "title": "[DEMO ONLY · Exercise only] Chiplun Flood Simulation",
        "baseline_plan_version": baseline["version_num"],
        "input_revision": 1,
        "exercise_clock_ist": "2026-07-15 10:00 IST",
        "exposure_started_ist": "2026-07-15 09:30 IST",
        "communities": evaluate_communities(q, incident_id=inc_id)["communities"],
        "plan": baseline,
    }
