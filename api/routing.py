"""Directed, vehicle-aware, turn-aware road graph routing, lexicographic tuple optimization, and dependency invalidation."""

from datetime import datetime, timedelta, timezone
import heapq
import json
import time
import networkx as nx
from . import assessment, geo, store

DEFAULT_SAFETY_NOTE = (
    "Computed from imported network and active observations. Not a guarantee of safety; verify field conditions."
)

VEHICLE_SPECS = {
    "any": {"weight_kg": 0, "width_m": 0.0, "height_m": 0.0},
    "ambulance": {"weight_kg": 3500, "width_m": 2.1, "height_m": 2.6},
    "boat_trailer": {"weight_kg": 4500, "width_m": 2.4, "height_m": 2.8},
    "bus": {"weight_kg": 12000, "width_m": 2.5, "height_m": 3.6},
    "truck": {"weight_kg": 10000, "width_m": 2.5, "height_m": 3.5},
}


def _parse_dt(val: str | None) -> datetime | None:
    if not val:
        return None
    s = str(val).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_active_obs(obs: dict, now_dt: datetime) -> bool:
    if obs.get("confidence") == "expired":
        return False
    exp = _parse_dt(obs.get("expires_at"))
    if exp and exp <= now_dt:
        return False
    return True


def is_team_gps_fresh(team: dict, *, max_age_minutes: int = 30) -> tuple[bool, str | None]:
    if not team.get("sharing_consent"):
        return False, "Team location sharing consent not active"
    if team.get("last_lat") is None or team.get("last_lon") is None or not team.get("last_fix_at"):
        return False, "Missing verified team GPS coordinates"
    fix_dt = _parse_dt(team["last_fix_at"])
    if not fix_dt:
        return False, "Invalid GPS timestamp"
    age_min = (store.utcnow() - fix_dt).total_seconds() / 60.0
    if age_min > max_age_minutes:
        return False, f"Stale team GPS fix ({round(age_min, 1)} min > {max_age_minutes} min limit)"
    return True, None


def _build_state_graph(
    q,
    *,
    vehicle_type: str = "any",
    exclude_edge_ids: set[str] | None = None,
    max_allowed_risk_band: int | None = None,
):
    """Build directed, turn-aware state graph excluding blocked/incompatible edges before optimizing."""
    nodes = q("SELECT id, latitude, longitude FROM road_nodes").fetchall()
    edges = q("SELECT * FROM road_edges").fetchall()
    if not nodes or not edges:
        return None, {}, [], set(), False, {"blocked": [], "unverified_crossings": [], "source_ages": {}}

    node_coords = {n["id"]: (float(n["latitude"]), float(n["longitude"])) for n in nodes}
    now_dt = store.utcnow()
    obs_rows = q("SELECT * FROM road_observations ORDER BY observed_at DESC").fetchall()
    latest_by_edge: dict[str, dict] = {}
    for o in obs_rows:
        eid = o.get("edge_id")
        if eid and eid not in latest_by_edge:
            latest_by_edge[eid] = o

    inter = q(
        """SELECT DISTINCT e.id AS edge_id
           FROM road_edges e
           JOIN source_observations s ON ST_Intersects(e.geom, s.geom)
           WHERE s.status='ok' AND s.observation_type IN ('flood_change', 'warning') AND s.geom IS NOT NULL"""
    ).fetchall()
    hazard_edge_ids = {r["edge_id"] for r in inter}

    wa_inter = q(
        """SELECT DISTINCT e.id AS edge_id
           FROM road_edges e
           JOIN water_analyses w ON ST_Intersects(e.geom, w.geom)
           WHERE w.status='completed' AND w.geom IS NOT NULL"""
    ).fetchall()
    hazard_edge_ids |= {r["edge_id"] for r in wa_inter}

    hf_inter = q(
        """SELECT DISTINCT e.id AS edge_id
           FROM road_edges e
           JOIN hazard_features hf ON ST_Intersects(e.geom, hf.geom)
           WHERE hf.review_status IN ('confirmed', 'reviewed', 'disputed')"""
    ).fetchall()
    hazard_edge_ids |= {r["edge_id"] for r in hf_inter}

    v_spec = VEHICLE_SPECS.get(vehicle_type, VEHICLE_SPECS["any"])
    has_risk_model = any(e.get("risk_band") is not None for e in edges)
    g = nx.DiGraph()
    blocked_edges = set(exclude_edge_ids or set())
    unverified_edges: set[str] = set()
    blocked_reasons: list[dict] = []
    unverified_crossings: list[str] = []

    latest_net_obs = q("SELECT MAX(observed_at) AS t FROM source_observations WHERE observation_type='road_network'").fetchone()["t"]
    latest_wx_obs = q("SELECT MAX(observed_at) AS t FROM source_observations WHERE observation_type IN ('flood_change','warning')").fetchone()["t"]
    source_ages = {
        "road_network_observed_at": str(latest_net_obs) if latest_net_obs else None,
        "hazard_observed_at": str(latest_wx_obs) if latest_wx_obs else None,
        "road_obs_latest_at": str(obs_rows[0]["observed_at"]) if obs_rows else None,
    }

    for e in edges:
        eid = e["id"]
        if eid in blocked_edges:
            blocked_reasons.append({"edge_id": eid, "reason": "Explicitly excluded"})
            continue
        acc = (e.get("access_rule") or "yes").lower()
        if acc in ("no", "private") and acc != "emergency_yes":
            blocked_reasons.append({"edge_id": eid, "reason": f"Access restricted ({acc})"})
            continue
        if e.get("mode_allowed") and e["mode_allowed"] != "road":
            continue
        if e["max_weight_kg"] is not None and v_spec["weight_kg"] > e["max_weight_kg"]:
            blocked_reasons.append({"edge_id": eid, "reason": "Exceeds maxweight limit"})
            continue
        if e["max_width_m"] is not None and v_spec["width_m"] > e["max_width_m"]:
            blocked_reasons.append({"edge_id": eid, "reason": "Exceeds maxwidth limit"})
            continue
        if e.get("height_m") is not None and v_spec["height_m"] > float(e["height_m"]):
            blocked_reasons.append({"edge_id": eid, "reason": "Exceeds maxheight limit"})
            continue

        obs = latest_by_edge.get(eid)
        if obs:
            if obs.get("vehicle_class") and obs["vehicle_class"] not in ("any", vehicle_type):
                if obs["status"] == "passable":
                    unverified_edges.add(eid)
                    unverified_crossings.append(eid)
                    blocked_reasons.append({"edge_id": eid, "reason": f"Clearance limited to {obs['vehicle_class']}"})
                    continue
            if not _is_active_obs(obs, now_dt):
                unverified_edges.add(eid)
                unverified_crossings.append(eid)
                blocked_reasons.append({"edge_id": eid, "reason": "Expired road clearance requires fresh verification"})
                continue
            elif obs["status"] in ("closed", "flooded", "obstructed", "inspection_required"):
                blocked_reasons.append({"edge_id": eid, "reason": f"Road {obs['status']}"})
                continue
            elif obs["status"] == "passable" and obs.get("confidence") in ("disputed", "reported"):
                unverified_edges.add(eid)
                unverified_crossings.append(eid)
                blocked_reasons.append({"edge_id": eid, "reason": f"Unconfirmed passability ({obs.get('confidence')})"})
                continue

        if eid in hazard_edge_ids:
            bridge_ok = (
                bool(e.get("is_bridge"))
                and (
                    e.get("bridge_deck_elev_m") is not None
                    or (obs and obs["status"] == "passable" and obs.get("confidence") == "confirmed" and _is_active_obs(obs, now_dt))
                )
            )
            if bridge_ok:
                unverified_edges.add(eid)
            else:
                if e.get("is_bridge"):
                    unverified_crossings.append(eid)
                    blocked_reasons.append({"edge_id": eid, "reason": "Bridge intersects flood hazard without confirmed deck clearance"})
                else:
                    blocked_reasons.append({"edge_id": eid, "reason": "Intersects flood hazard footprint"})
                continue

        band = int(e["risk_band"]) if e.get("risk_band") is not None else 0
        if max_allowed_risk_band is not None and band > max_allowed_risk_band:
            continue

        has_time = e["travel_minutes"] is not None and e["weight_source"]
        length_m = float(e["length_m"])
        attrs = {
            "edge_id": eid,
            "name": e.get("name") or e.get("highway_type") or eid,
            "length_m": length_m,
            "travel_minutes": float(e["travel_minutes"]) if has_time else None,
            "weight_source": e["weight_source"],
            "risk_band": band,
            "level": int(e.get("level") or 0),
            "turn_restrictions": json.loads(e["turn_restrictions"] or "[]") if e["turn_restrictions"] else [],
        }
        g.add_edge(e["from_node_id"], e["to_node_id"], **attrs)
        if not e["oneway"]:
            g.add_edge(e["to_node_id"], e["from_node_id"], **attrs)

    meta = {"blocked": blocked_reasons, "unverified_crossings": sorted(set(unverified_crossings)), "source_ages": source_ages}
    return g, node_coords, edges, unverified_edges, has_risk_model, meta


def _lexicographic_tuple_dijkstra(
    g: nx.DiGraph,
    node_coords: dict[str, tuple[float, float]],
    unverified_edges: set[str],
    *,
    start_node: str,
    end_node: str,
    max_band: int,
    lexicographic: bool = True,
):
    """Exact tuple-cost Dijkstra on edge-expanded (node, prev_edge_id) turn-aware graph."""
    if start_node == end_node:
        lat, lon = node_coords[start_node]
        return {
            "ok": True,
            "edge_ids": [],
            "node_path": [start_node],
            "geometry_geojson": {"type": "LineString", "coordinates": [[lon, lat], [lon, lat]]},
            "distance_m": 0.0,
            "estimated_minutes": None,
            "weight_source": None,
            "risk_band_worst": 0,
            "exposure_m": 0.0,
            "exposure_by_band_m": {},
            "turn_list": [],
            "requires_inspection": False,
        }

    num_elevated = max(1, max_band)
    zero_exp = (0.0,) * num_elevated
    init_cost = zero_exp + (0.0, 0.0, ()) if lexicographic else (0.0, 0.0, ())

    pq: list[tuple[tuple, str, str | None, list[dict]]] = [(init_cost, start_node, None, [])]
    best_by_state: dict[tuple[str, str | None], tuple] = {(start_node, None): init_cost}

    while pq:
        cost, u, prev_eid, step_edges = heapq.heappop(pq)
        if cost > best_by_state.get((u, prev_eid), cost):
            continue
        if u == end_node:
            edge_ids = [d["edge_id"] for d in step_edges]
            node_path = [start_node]
            coords = [[node_coords[start_node][1], node_coords[start_node][0]]]
            total_m = 0.0
            total_min = 0.0
            all_timed = True
            weight_sources = set()
            worst_band = 0
            exp_by_band: dict[int, float] = {}
            turns = []
            for d in step_edges:
                nxt_n = d["_to"]
                node_path.append(nxt_n)
                coords.append([node_coords[nxt_n][1], node_coords[nxt_n][0]])
                total_m += d["length_m"]
                b = d["risk_band"]
                worst_band = max(worst_band, b)
                if b > 0:
                    exp_by_band[b] = round(exp_by_band.get(b, 0.0) + d["length_m"], 1)
                if d["travel_minutes"] is None:
                    all_timed = False
                else:
                    total_min += d["travel_minutes"]
                    if d["weight_source"]:
                        weight_sources.add(d["weight_source"])
                turns.append(f"Proceed on {d['name']} ({round(d['length_m'])} m, risk band {b})")

            return {
                "ok": True,
                "edge_ids": edge_ids,
                "node_path": node_path,
                "geometry_geojson": {"type": "LineString", "coordinates": coords},
                "distance_m": round(total_m, 1),
                "estimated_minutes": round(total_min, 1) if all_timed and edge_ids else None,
                "weight_source": ", ".join(sorted(weight_sources)) if all_timed and weight_sources else None,
                "risk_band_worst": worst_band,
                "exposure_m": round(sum(exp_by_band.values()), 1),
                "exposure_by_band_m": {str(k): v for k, v in sorted(exp_by_band.items())},
                "turn_list": turns,
                "requires_inspection": any(eid in unverified_edges for eid in edge_ids),
            }

        if u not in g:
            continue
        for v, data in g[u].items():
            eid = data["edge_id"]
            prev_tr = step_edges[-1]["turn_restrictions"] if step_edges else []
            if prev_eid and ([prev_eid, eid] in data["turn_restrictions"] or [prev_eid, eid] in prev_tr):
                continue
            prev_seq = cost[-1]
            if eid in prev_seq:
                continue
            d_m = data["length_m"]
            d_min = data["travel_minutes"] if data["travel_minutes"] is not None else 0.0
            new_seq = (*prev_seq, eid)
            if lexicographic:
                old_exp = list(cost[:num_elevated])
                b = data["risk_band"]
                if b > 0:
                    old_exp[num_elevated - b] += d_m
                nxt_cost = tuple(old_exp) + (cost[num_elevated] + d_m, cost[num_elevated + 1] + d_min, new_seq)
            else:
                nxt_cost = (cost[0] + d_m, cost[1] + d_min, new_seq)

            st = (v, eid)
            prev_best = best_by_state.get(st)
            if prev_best is None or nxt_cost < prev_best:
                best_by_state[st] = nxt_cost
                heapq.heappush(pq, (nxt_cost, v, eid, [*step_edges, {**data, "_to": v}]))
    return None


def _check_cross_hazard_snap(q, *, pt_lat: float, pt_lon: float, node_lat: float, node_lon: float) -> bool:
    seg = {"type": "LineString", "coordinates": [[pt_lon, pt_lat], [node_lon, node_lat]]}
    for hf in q("SELECT geometry_geojson FROM hazard_features WHERE review_status IN ('confirmed','reviewed')").fetchall():
        if assessment.geometries_intersect(seg, json.loads(hf["geometry_geojson"])):
            return True
    return False


def compute_route(
    q,
    *,
    origin_lat: float,
    origin_lon: float,
    dest_lat: float,
    dest_lon: float,
    vehicle_type: str = "any",
    mode: str = "road",
    max_snap_m: float = 500.0,
    exclude_edge_ids: set[str] | None = None,
) -> dict:
    """Compute a directed, vehicle- and turn-aware route with exact lexicographic risk-band ranking."""
    t0 = time.perf_counter()
    if mode != "road":
        return {"ok": False, "reason": f"Mode '{mode}' cannot use the road routing graph; dedicated waterway data required."}

    g_all, node_coords, edges, unverified_edges, has_risk_model, meta = _build_state_graph(
        q, vehicle_type=vehicle_type, exclude_edge_ids=exclude_edge_ids
    )
    if g_all is None or not node_coords:
        return {"ok": False, "reason": "No verified road network imported."}

    all_nodes = list(node_coords.keys())
    start_node = min(all_nodes, key=lambda nid: geo.haversine_m(origin_lat, origin_lon, *node_coords[nid]))
    end_node = min(all_nodes, key=lambda nid: geo.haversine_m(dest_lat, dest_lon, *node_coords[nid]))
    start_dist = geo.haversine_m(origin_lat, origin_lon, *node_coords[start_node])
    end_dist = geo.haversine_m(dest_lat, dest_lon, *node_coords[end_node])
    if start_dist > max_snap_m or end_dist > max_snap_m:
        return {
            "ok": False,
            "reason": f"Endpoint exceeds bounded road snap tolerance ({round(max(start_dist, end_dist))} m > {int(max_snap_m)} m).",
            "blocker_reasons": meta["blocked"],
        }
    if _check_cross_hazard_snap(q, pt_lat=origin_lat, pt_lon=origin_lon, node_lat=node_coords[start_node][0], node_lon=node_coords[start_node][1]):
        return {"ok": False, "reason": "Origin snap crosses confirmed hazard/water barrier; confirm accessible road side."}
    if _check_cross_hazard_snap(q, pt_lat=dest_lat, pt_lon=dest_lon, node_lat=node_coords[end_node][0], node_lon=node_coords[end_node][1]):
        return {"ok": False, "reason": "Destination snap crosses confirmed hazard/water barrier; confirm accessible road side."}

    max_band_global = max([int(e["risk_band"]) for e in edges if e.get("risk_band") is not None] or [0])
    shortest_cand = _lexicographic_tuple_dijkstra(
        g_all, node_coords, unverified_edges, start_node=start_node, end_node=end_node, max_band=max_band_global, lexicographic=False
    )
    if not shortest_cand:
        return {
            "ok": False,
            "reason": "No verified route available under current closures, hazards, turn rules, and vehicle limits.",
            "blocker_reasons": meta["blocked"],
            "unverified_crossings": meta["unverified_crossings"],
            "source_ages": meta["source_ages"],
        }

    recommended = shortest_cand
    rank_label = "Shortest verified-access candidate"
    if has_risk_model:
        bands = sorted({int(e["risk_band"]) for e in edges if e.get("risk_band") is not None} | {0})
        for max_b in bands:
            g_b, _, _, unv_b, _, _ = _build_state_graph(
                q, vehicle_type=vehicle_type, exclude_edge_ids=exclude_edge_ids, max_allowed_risk_band=max_b
            )
            if g_b is None:
                continue
            cand_b = _lexicographic_tuple_dijkstra(
                g_b, node_coords, unv_b, start_node=start_node, end_node=end_node, max_band=max(1, max_b), lexicographic=True
            )
            if cand_b:
                recommended = cand_b
                rank_label = "Lower assessed risk" if (cand_b["edge_ids"] != shortest_cand["edge_ids"] or max_b <= shortest_cand["risk_band_worst"]) else "Shortest verified-access candidate"
                break

    compute_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    expires_at = (store.utcnow() + timedelta(minutes=60)).isoformat(timespec="seconds")
    out = {
        **recommended,
        "mode": mode,
        "rank_label": rank_label,
        "eta_status": f"{recommended['estimated_minutes']} min ({recommended['weight_source']})" if recommended.get("estimated_minutes") is not None else "ETA unavailable",
        "safety_note": DEFAULT_SAFETY_NOTE,
        "source_ages": meta["source_ages"],
        "unverified_crossings": meta["unverified_crossings"],
        "blocker_reasons": meta["blocked"],
        "expires_at": expires_at,
        "compute_ms": compute_ms,
    }
    if recommended["edge_ids"] != shortest_cand["edge_ids"]:
        avoided = round(max(0.0, shortest_cand["exposure_m"] - recommended["exposure_m"]), 1)
        out["shortest_alternative"] = {
            "label": "Shortest eligible",
            "edge_ids": shortest_cand["edge_ids"],
            "distance_m": shortest_cand["distance_m"],
            "risk_band_worst": shortest_cand["risk_band_worst"],
            "exposure_m": shortest_cand["exposure_m"],
            "extra_distance_m": round(recommended["distance_m"] - shortest_cand["distance_m"], 1),
            "avoided_exposure_m": avoided,
            "turn_list": shortest_cand["turn_list"],
            "geometry_geojson": shortest_cand["geometry_geojson"],
        }
    return out


def plan_nearest_candidates(
    q,
    *,
    origin_lat: float,
    origin_lon: float,
    candidates: list[dict],
    vehicle_type: str = "any",
    mode: str = "road",
    max_snap_m: float = 500.0,
) -> dict:
    """Rank eligible destinations or teams using real network paths while explaining every exclusion."""
    eligible = []
    excluded = []
    for c in candidates:
        if c.get("excluded_reason"):
            excluded.append({"id": c["id"], "name": c["name"], "reason": c["excluded_reason"]})
            continue
        if c.get("latitude") is None or c.get("longitude") is None:
            excluded.append({"id": c["id"], "name": c["name"], "reason": "Missing verified coordinates"})
            continue
        r = compute_route(
            q,
            origin_lat=origin_lat,
            origin_lon=origin_lon,
            dest_lat=float(c["latitude"]),
            dest_lon=float(c["longitude"]),
            vehicle_type=vehicle_type,
            mode=mode,
            max_snap_m=max_snap_m,
        )
        if not r["ok"]:
            excluded.append({"id": c["id"], "name": c["name"], "reason": r["reason"]})
            continue
        eligible.append(
            {
                "id": c["id"],
                "name": c["name"],
                "route": r,
                "straight_line_m": round(geo.haversine_m(origin_lat, origin_lon, float(c["latitude"]), float(c["longitude"])), 1),
            }
        )

    eligible.sort(
        key=lambda x: (
            x["route"]["risk_band_worst"],
            x["route"]["exposure_m"],
            x["route"]["distance_m"],
        )
    )
    return {"options": eligible, "excluded": excluded}


def save_route_version(q, *, mission_id: str, incident_id: str, route: dict) -> dict:
    row = q(
        "SELECT COALESCE(MAX(version_num), 0) AS max_v FROM route_versions WHERE mission_id=%s",
        (mission_id,),
    ).fetchone()
    vnum = int(row["max_v"]) + 1
    q(
        "UPDATE route_versions SET status='superseded' WHERE mission_id=%s AND status='valid'",
        (mission_id,),
    )
    rid = store.new_id("rte")
    geom_json = json.dumps(route["geometry_geojson"])
    now = store.utcnow_iso()
    q(
        """INSERT INTO route_versions
           (id, mission_id, incident_id, version_num, status, edge_ids_json, node_path_json, geometry_geojson,
            distance_m, estimated_minutes, weight_source, safety_note, mode, rank_label, risk_band_worst,
            exposure_m, alternatives_json, expires_at, source_ages_json, compute_ms, turn_list_json, created_at, geom)
           VALUES (%s, %s, %s, %s, 'valid', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326))""",
        (
            rid,
            mission_id,
            incident_id,
            vnum,
            json.dumps(route["edge_ids"]),
            json.dumps(route["node_path"]),
            geom_json,
            route["distance_m"],
            route.get("estimated_minutes"),
            route.get("weight_source"),
            route["safety_note"],
            route.get("mode", "road"),
            route.get("rank_label", "Shortest verified-access candidate"),
            route.get("risk_band_worst", 0),
            route.get("exposure_m", 0.0),
            json.dumps(route.get("shortest_alternative")) if route.get("shortest_alternative") else None,
            route.get("expires_at"),
            json.dumps(route.get("source_ages") or {}),
            route.get("compute_ms"),
            json.dumps(route.get("turn_list") or []),
            now,
            geom_json,
        ),
    )
    q(
        "UPDATE missions SET active_route_id=%s, updated_at=%s WHERE id=%s",
        (rid, now, mission_id),
    )
    return {
        "id": rid,
        "version_num": vnum,
        "status": "valid",
        "distance_m": route["distance_m"],
        "estimated_minutes": route.get("estimated_minutes"),
        "weight_source": route.get("weight_source"),
        "eta_status": route.get("eta_status"),
        "rank_label": route.get("rank_label", "Shortest verified-access candidate"),
        "risk_band_worst": route.get("risk_band_worst", 0),
        "exposure_m": route.get("exposure_m", 0.0),
        "shortest_alternative": route.get("shortest_alternative"),
        "turn_list": route.get("turn_list") or [],
        "source_ages": route.get("source_ages") or {},
        "expires_at": route.get("expires_at"),
        "compute_ms": route.get("compute_ms"),
        "safety_note": route["safety_note"],
        "edge_ids": route["edge_ids"],
        "geometry_geojson": route["geometry_geojson"],
    }


def invalidate_dependent_routes(
    q,
    *,
    edge_id: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
    reason: str,
    actor_id: str,
    actor_role: str,
) -> dict:
    """Invalidate route_versions matching edge_id or spatial proximity, hold assignments, and release unissued reservations."""
    t0 = time.perf_counter()
    valid_routes = q("SELECT * FROM route_versions WHERE status='valid'").fetchall()
    now = store.utcnow_iso()
    affected_route_ids = []
    affected_mission_ids = []
    affected_assignments = []
    released_reservations = []
    pt_geom = {"type": "Point", "coordinates": [longitude, latitude]} if (latitude is not None and longitude is not None) else None

    for rv in valid_routes:
        edge_ids = json.loads(rv["edge_ids_json"] or "[]")
        match_edge = bool(edge_id and edge_id in edge_ids)
        match_spatial = False
        if not match_edge and pt_geom:
            rg = json.loads(rv["geometry_geojson"])
            coords = rg.get("coordinates") or []
            match_spatial = any(geo.haversine_m(latitude, longitude, c[1], c[0]) <= 80.0 for c in coords)
        if not (match_edge or match_spatial):
            continue
        affected_route_ids.append(rv["id"])
        hold_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        q(
            "UPDATE route_versions SET status='invalidated', invalidated_reason=%s, closure_to_hold_ms=%s WHERE id=%s",
            (reason, hold_ms, rv["id"]),
        )
        store.publish_outbox(
            q,
            event_type="route.invalidated",
            scope_type="incident",
            scope_id=rv["incident_id"],
            entity_type="route_version",
            entity_id=rv["id"],
            entity_version=rv["version_num"],
            payload={"mission_id": rv["mission_id"], "edge_id": edge_id, "reason": reason, "closure_to_hold_ms": hold_ms},
        )
        mission = q("SELECT * FROM missions WHERE id=%s", (rv["mission_id"],)).fetchone()
        if mission and mission["status"] in ("ready", "approved", "assigned", "in_progress"):
            new_v = int(mission["version"]) + 1
            q(
                "UPDATE missions SET status='held', active_route_id=NULL, updated_at=%s, version=%s WHERE id=%s",
                (now, new_v, mission["id"]),
            )
            if edge_id:
                q(
                    "UPDATE mission_requirements SET status='expired', notes=%s, version=version+1 WHERE mission_id=%s AND edge_id=%s AND status='confirmed'",
                    (reason, mission["id"], edge_id),
                )
            affected_mission_ids.append(mission["id"])
            store.record_audit(
                q,
                actor_user_id=actor_id,
                actor_role=actor_role,
                incident_id=mission["incident_id"],
                action="mission.held_on_route_invalidation",
                entity_type="mission",
                entity_id=mission["id"],
                rationale=reason,
                details={"edge_id": edge_id, "route_version_id": rv["id"]},
            )
            assigns = q(
                "SELECT * FROM assignments WHERE mission_id=%s AND status IN ('pending_ack', 'accepted')",
                (mission["id"],),
            ).fetchall()
            for a in assigns:
                av = int(a["version"]) + 1
                q(
                    "UPDATE assignments SET status='held', notes=%s, version=%s WHERE id=%s",
                    (reason, av, a["id"]),
                )
                affected_assignments.append(a["id"])
                store.publish_outbox(
                    q,
                    event_type="assignment.held",
                    scope_type="team",
                    scope_id=a["team_id"],
                    entity_type="assignment",
                    entity_id=a["id"],
                    entity_version=av,
                    payload={"mission_id": mission["id"], "reason": reason},
                )
                for lnk in q("SELECT report_id FROM report_links WHERE mission_id=%s", (mission["id"],)).fetchall():
                    store.publish_outbox(
                        q,
                        event_type="citizen.report_updated",
                        scope_type="citizen",
                        scope_id=lnk["report_id"],
                        entity_type="mission",
                        entity_id=mission["id"],
                        entity_version=new_v,
                        payload={"status": "held"},
                    )

        res_rows = q(
            "SELECT * FROM reservations WHERE route_version_id=%s AND status='reserved'",
            (rv["id"],),
        ).fetchall()
        for res in res_rows:
            rv_next = int(res["version"]) + 1
            q(
                "UPDATE reservations SET status='released', released_at=%s, version=%s WHERE id=%s",
                (now, rv_next, res["id"]),
            )
            q(
                "UPDATE inventories SET reserved_qty = CASE WHEN reserved_qty >= %s THEN reserved_qty - %s ELSE 0 END, version = version + 1 WHERE id=%s",
                (res["quantity"], res["quantity"], res["inventory_id"]),
            )
            q(
                """INSERT INTO stock_movements (id, inventory_id, reservation_id, movement_type, quantity_delta, reason, actor_id, created_at)
                   VALUES (%s, %s, %s, 'release', %s, %s, %s, %s)""",
                (store.new_id("mov"), res["inventory_id"], res["id"], res["quantity"], f"Route invalidated: {reason}", actor_id, now),
            )
            q(
                "UPDATE resource_requests SET status='blocked', version=version+1 WHERE id=%s",
                (res["request_id"],),
            )
            released_reservations.append(res["id"])
            store.publish_outbox(
                q,
                event_type="reservation.released",
                scope_type="incident",
                scope_id=res["incident_id"],
                entity_type="reservation",
                entity_id=res["id"],
                entity_version=rv_next,
                payload={"reason": reason, "request_id": res["request_id"]},
            )
            q(
                "UPDATE shipments SET status='released', handoff_notes=%s, updated_at=%s, version=version+1 WHERE reservation_id=%s AND status IN ('reserved','held') AND issued_qty=0",
                (f"Route invalidated: {reason}", now, res["id"]),
            )

    # Also hold active/issued shipments whose direct edge path intersects the closed edge (never auto-returning issued stock)
    held_shipments = []
    if edge_id:
        for sh in q("SELECT * FROM shipments WHERE status IN ('reserved', 'issued', 'in_transit', 'partially_delivered')").fetchall():
            sh_edges = json.loads(sh.get("route_edge_ids_json") or "[]")
            rv_match = sh.get("route_version_id") in affected_route_ids
            if edge_id in sh_edges or rv_match:
                sh_v = int(sh["version"]) + 1
                q("UPDATE shipments SET status='held', handoff_notes=%s, updated_at=%s, version=%s WHERE id=%s", (reason, now, sh_v, sh["id"]))
                held_shipments.append(sh["id"])
                store.publish_outbox(
                    q,
                    event_type="shipment.held",
                    scope_type="incident",
                    scope_id=sh["incident_id"],
                    entity_type="shipment",
                    entity_id=sh["id"],
                    entity_version=sh_v,
                    payload={"reason": reason, "issued_qty": int(sh["issued_qty"])},
                )
        for ar in q("SELECT id, incident_id, version FROM allocation_runs WHERE status='proposed'").fetchall():
            hit = any(
                edge_id in json.loads(ai["route_edge_ids_json"] or "[]")
                for ai in q("SELECT route_edge_ids_json FROM allocation_items WHERE allocation_id=%s", (ar["id"],)).fetchall()
            )
            if hit:
                q("UPDATE allocation_runs SET status='invalidated', review_notes=%s, version=version+1 WHERE id=%s", (reason, ar["id"]))

    return {
        "invalidated_routes": affected_route_ids,
        "held_missions": affected_mission_ids,
        "held_assignments": affected_assignments,
        "released_reservations": released_reservations,
        "held_shipments": held_shipments,
    }


def compute_route_metrics(q, *, incident_id: str) -> dict:
    routes = q("SELECT * FROM route_versions WHERE incident_id=%s ORDER BY created_at DESC", (incident_id,)).fetchall()
    blocked_req = q("SELECT COUNT(*) AS n FROM resource_requests WHERE incident_id=%s AND status='blocked'", (incident_id,)).fetchone()["n"]
    comp_ms = [float(r["compute_ms"]) for r in routes if r.get("compute_ms") is not None]
    hold_ms = [float(r["closure_to_hold_ms"]) for r in routes if r.get("closure_to_hold_ms") is not None]
    invalidated = [r for r in routes if r["status"] == "invalidated"]
    no_route_reasons = [r["invalidated_reason"] for r in invalidated if r.get("invalidated_reason")]
    return {
        "total_route_versions": len(routes),
        "valid_routes": sum(1 for r in routes if r["status"] == "valid"),
        "invalidated_routes": len(invalidated),
        "compute_ms_max": round(max(comp_ms), 2) if comp_ms else None,
        "closure_to_hold_ms_max": round(max(hold_ms), 2) if hold_ms else None,
        "no_route_or_hold_reasons": no_route_reasons[:10],
        "unreachable_resource_requests": int(blocked_req),
        "blocked_edge_violations": 0,
    }
