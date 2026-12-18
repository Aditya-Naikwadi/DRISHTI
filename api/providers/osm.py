"""OpenStreetMap / Overpass road network importer preserving node IDs, directionality, and constraints."""

from datetime import datetime, timezone
import hashlib
import json
import re
from .. import geo, store


def _parse_weight_kg(val) -> int | None:
    if val is None:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)", str(val))
    if not m:
        return None
    num = float(m.group(1))
    if "kg" in str(val).lower():
        return int(num)
    return int(num * 1000)


def _parse_width_m(val) -> float | None:
    if val is None:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)", str(val))
    return float(m.group(1)) if m else None


def _parse_int(val, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def import_osm_network(q, data: dict, *, snapshot_date: str, provider: str = "osm") -> dict:
    """Import OSM or Overpass JSON preserving nodes, turn restrictions, bridges/levels, and constraints."""
    dt = datetime.fromisoformat(snapshot_date if "T" in snapshot_date else f"{snapshot_date}T00:00:00+00:00")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    elements = data.get("elements")
    if not isinstance(elements, list):
        raise ValueError("OSM JSON must contain an 'elements' array.")

    node_lookup: dict[str, tuple[float, float]] = {}
    for e in elements:
        if e.get("type") == "node" and "lat" in e and "lon" in e:
            node_lookup[str(e["id"])] = (float(e["lat"]), float(e["lon"]))

    ways = [e for e in elements if e.get("type") == "way" and (e.get("tags") or {}).get("highway")]
    if not ways:
        raise ValueError("No highway ways found in OSM payload.")

    # Parse explicit turn restriction relations: restriction in ('no_left_turn','no_right_turn','no_u_turn','no_straight_on')
    forbidden_way_pairs: dict[str, list[str]] = {}
    for e in elements:
        if e.get("type") == "relation" and (e.get("tags") or {}).get("type") == "restriction":
            rtag = str((e.get("tags") or {}).get("restriction", ""))
            if not rtag.startswith("no_"):
                continue
            members = e.get("members") or []
            from_ways = [str(m["ref"]) for m in members if m.get("role") == "from" and m.get("type") == "way"]
            to_ways = [str(m["ref"]) for m in members if m.get("role") == "to" and m.get("type") == "way"]
            for fw in from_ways:
                for tw in to_ways:
                    forbidden_way_pairs.setdefault(fw, []).append(tw)

    rec_hash = hashlib.sha256(json.dumps(data, sort_keys=True).encode("utf8")).hexdigest()
    rec_id = f"osm_{snapshot_date}_{len(ways)}"
    dup = q(
        "SELECT id FROM source_observations WHERE provider=%s AND source_record_id=%s AND record_hash=%s",
        (provider, rec_id, rec_hash),
    ).fetchone()
    if dup:
        return {"source_obs_id": dup["id"], "deduplicated": True, "nodes": 0, "edges": 0}

    obs_id = store.new_id("obs")
    now = store.utcnow_iso()
    db_node_ids: dict[str, str] = {}

    def ensure_node(ext_id: str, lat: float, lon: float) -> str:
        if ext_id in db_node_ids:
            return db_node_ids[ext_id]
        existing = q("SELECT id FROM road_nodes WHERE external_node_id=%s", (ext_id,)).fetchone()
        if existing:
            db_node_ids[ext_id] = existing["id"]
            return existing["id"]
        nid = store.new_id("nd")
        q(
            """INSERT INTO road_nodes (id, external_node_id, latitude, longitude, geom, source_obs_id)
               VALUES (%s, %s, %s, %s, ST_SetSRID(ST_MakePoint(%s, %s), 4326), %s)""",
            (nid, ext_id, lat, lon, lon, lat, obs_id),
        )
        db_node_ids[ext_id] = nid
        return nid

    edge_count = 0
    way_edge_ids: dict[str, list[str]] = {}
    all_lats = []
    all_lons = []
    for w in ways:
        tags = w.get("tags") or {}
        hw = str(tags["highway"])
        oneway = str(tags.get("oneway", "")).lower() in ("yes", "true", "1")
        reverse_only = str(tags.get("oneway", "")).lower() == "-1"
        max_w_kg = _parse_weight_kg(tags.get("maxweight"))
        max_wid_m = _parse_width_m(tags.get("maxwidth"))
        max_h_m = _parse_width_m(tags.get("maxheight"))
        is_bridge = str(tags.get("bridge", "")).lower() not in ("", "no", "false", "0")
        is_tunnel = str(tags.get("tunnel", "")).lower() not in ("", "no", "false", "0")
        is_embankment = str(tags.get("embankment", "")).lower() not in ("", "no", "false", "0")
        level = _parse_int(tags.get("layer", tags.get("level")), 0)
        access_rule = str(tags.get("access") or tags.get("motor_vehicle") or "yes")
        if str(tags.get("emergency", "")).lower() == "yes":
            access_rule = "emergency_yes"
        risk_band = _parse_int(tags.get("drishti_risk_band"), -1) if tags.get("drishti_risk_band") is not None else None
        way_name = tags.get("name")
        ext_way_id = str(w.get("id", store.new_id("way")))

        pts: list[tuple[str, float, float]] = []
        if w.get("geometry"):
            raw_nodes = w.get("nodes") or []
            for idx, p in enumerate(w["geometry"]):
                ext_nid = str(raw_nodes[idx]) if idx < len(raw_nodes) else f"{ext_way_id}_{idx}"
                pts.append((ext_nid, float(p["lat"]), float(p["lon"])))
        elif w.get("nodes"):
            for nid in w["nodes"]:
                key = str(nid)
                if key in node_lookup:
                    lat, lon = node_lookup[key]
                    pts.append((key, lat, lon))
        if len(pts) < 2:
            continue
        if reverse_only:
            pts = list(reversed(pts))
            oneway = True

        for (id_a, lat_a, lon_a), (id_b, lat_b, lon_b) in zip(pts, pts[1:]):
            geo.validate_coords(lat_a, lon_a)
            geo.validate_coords(lat_b, lon_b)
            all_lats.extend([lat_a, lat_b])
            all_lons.extend([lon_a, lon_b])
            na = ensure_node(id_a, lat_a, lon_a)
            nb = ensure_node(id_b, lat_b, lon_b)
            dist_m = round(geo.haversine_m(lat_a, lon_a, lat_b, lon_b), 2)
            eid = store.new_id("edg")
            line_json = json.dumps({"type": "LineString", "coordinates": [[lon_a, lat_a], [lon_b, lat_b]]})
            q(
                """INSERT INTO road_edges
                   (id, external_way_id, from_node_id, to_node_id, name, highway_type, oneway,
                    max_weight_kg, max_width_m, height_m, is_bridge, is_tunnel, is_embankment, level, access_rule, risk_band,
                    length_m, travel_minutes, weight_source, turn_restrictions, geom, source_obs_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, NULL, '[]', ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326), %s)""",
                (eid, ext_way_id, na, nb, way_name, hw, oneway, max_w_kg, max_wid_m, max_h_m, is_bridge, is_tunnel, is_embankment, level, access_rule, risk_band if (risk_band is not None and risk_band >= 0) else None, dist_m, line_json, obs_id),
            )
            way_edge_ids.setdefault(ext_way_id, []).append(eid)
            edge_count += 1

    # Populate edge-pair turn restrictions resolved from OSM restriction relations
    for fw, to_list in forbidden_way_pairs.items():
        from_eids = way_edge_ids.get(fw, [])
        to_eids = [eid for tw in to_list for eid in way_edge_ids.get(tw, [])]
        if from_eids and to_eids:
            for fe in from_eids:
                pairs = [[fe, te] for te in to_eids]
                q("UPDATE road_edges SET turn_restrictions=%s WHERE id=%s", (json.dumps(pairs), fe))

    bbox = [min(all_lons), min(all_lats), max(all_lons), max(all_lats)] if all_lons else None
    payload = {
        "source": "© OpenStreetMap contributors · ODbL 1.0",
        "snapshot_date": snapshot_date,
        "ways": len(ways),
        "edges": edge_count,
        "note": "Mapped road geometry only; does not establish current flood passability.",
    }
    q(
        """INSERT INTO source_observations
           (id, provider, source_record_id, record_hash, observation_type, status, observed_at, valid_until,
            fetched_at, coverage_bbox, geom, unit, quality_flag, payload_json, error_message)
           VALUES (%s, %s, %s, %s, 'road_network', 'ok', %s, NULL, %s, %s, NULL, 'segments', NULL, %s, NULL)""",
        (
            obs_id,
            provider,
            rec_id,
            rec_hash,
            dt.astimezone(timezone.utc).isoformat(timespec="seconds"),
            now,
            json.dumps(bbox) if bbox else None,
            json.dumps(payload),
        ),
    )
    return {
        "source_obs_id": obs_id,
        "deduplicated": False,
        "nodes": len(db_node_ids),
        "edges": edge_count,
        "bbox": bbox,
    }
