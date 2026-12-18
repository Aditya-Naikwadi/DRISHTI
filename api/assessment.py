"""Geography, risk, exposure, and field damage assessment engine for the DRISHTI pilot.

Computes answers to the four core operational questions strictly from recorded
evidence, versioned constraints, and authorized inspections:
  1. Which hazards have been observed or reported?
  2. How much land has evidence of new inundation?
  3. Which people, facilities or routes might be exposed?
  4. Which damage has a documented assessment?
"""

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import numpy as np
from . import geo, store


def _parse_dt(iso: str | None) -> datetime | None:
    if not iso:
        return None
    s = str(iso).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        raise ValueError(f"Timestamp must include timezone offset or Z: {iso}")
    return dt.astimezone(timezone.utc)


def bbox_to_polygon(bbox: list[float]) -> dict:
    if len(bbox) != 4:
        raise ValueError("Area bounding box must have 4 coordinates [min_lon, min_lat, max_lon, max_lat].")
    min_lon, min_lat, max_lon, max_lat = [float(x) for x in bbox]
    if not (-180 <= min_lon < max_lon <= 180 and -90 <= min_lat < max_lat <= 90):
        raise ValueError("Invalid area bounding box coordinate bounds.")
    return {
        "type": "Polygon",
        "coordinates": [[
            [min_lon, min_lat],
            [max_lon, min_lat],
            [max_lon, max_lat],
            [min_lon, max_lat],
            [min_lon, min_lat],
        ]],
    }


def validate_geojson_geometry(geom: dict, crs: str = "EPSG:4326") -> dict:
    if str(crs).upper() not in ("EPSG:4326", "OGC:CRS84", "WGS84"):
        raise ValueError(f"GeoJSON vector features require WGS84 (EPSG:4326), got {crs}.")
    if not isinstance(geom, dict):
        raise ValueError("Geometry must be a GeoJSON object.")
    gtype = geom.get("type")
    coords = geom.get("coordinates")
    if gtype not in ("Point", "LineString", "Polygon", "MultiPolygon") or not coords:
        raise ValueError(f"Unsupported or empty GeoJSON geometry type: {gtype}")

    def _check_pt(pt):
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            raise ValueError("Invalid coordinate tuple.")
        lon, lat = float(pt[0]), float(pt[1])
        if not (math.isfinite(lon) and math.isfinite(lat) and -180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
            raise ValueError(f"Coordinate out of WGS84 bounds: [{lon}, {lat}]")

    if gtype == "Point":
        _check_pt(coords)
    elif gtype == "LineString":
        if len(coords) < 2:
            raise ValueError("LineString requires at least 2 points.")
        for pt in coords:
            _check_pt(pt)
    elif gtype == "Polygon":
        for ring in coords:
            if len(ring) < 4 or ring[0] != ring[-1]:
                raise ValueError("Polygon rings must have at least 4 positions and close cleanly.")
            for pt in ring:
                _check_pt(pt)
    elif gtype == "MultiPolygon":
        for poly in coords:
            for ring in poly:
                if len(ring) < 4 or ring[0] != ring[-1]:
                    raise ValueError("MultiPolygon rings must close cleanly.")
                for pt in ring:
                    _check_pt(pt)
    return geom


def _coords_of(g: dict) -> list[list[float]]:
    t = g.get("type")
    c = g.get("coordinates", [])
    if t == "Point":
        return [c]
    if t == "LineString":
        return c
    if t == "Polygon":
        return [pt for ring in c for pt in ring]
    if t == "MultiPolygon":
        return [pt for poly in c for ring in poly for pt in ring]
    return []


def _bbox_of(g: dict) -> tuple[float, float, float, float] | None:
    pts = _coords_of(g)
    if not pts:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _point_in_ring(lon: float, lat: float, ring: list[list[float]]) -> bool:
    inside = False
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[(i + 1) % n][0], ring[(i + 1) % n][1]
        if ((y1 > lat) != (y2 > lat)) and (
            lon < (x2 - x1) * (lat - y1) / ((y2 - y1) or 1e-15) + x1
        ):
            inside = not inside
    return inside


def _point_in_poly(lon: float, lat: float, coords: list) -> bool:
    if not coords or not _point_in_ring(lon, lat, coords[0]):
        return False
    for hole in coords[1:]:
        if _point_in_ring(lon, lat, hole):
            return False
    return True


def _on_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float, eps: float = 1e-12) -> bool:
    cross = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
    if abs(cross) > eps:
        return False
    return min(ax, bx) - eps <= px <= max(ax, bx) + eps and min(ay, by) - eps <= py <= max(ay, by) + eps


def _segments_intersect(a: list[float], b: list[float], c: list[float], d: list[float], eps: float = 1e-12) -> bool:
    def _orient(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        if abs(v) <= eps:
            return 0
        return 1 if v > 0 else -1

    o1 = _orient(a, b, c)
    o2 = _orient(a, b, d)
    o3 = _orient(c, d, a)
    o4 = _orient(c, d, b)
    if o1 != o2 and o3 != o4:
        return True
    if o1 == 0 and _on_segment(c[0], c[1], a[0], a[1], b[0], b[1], eps):
        return True
    if o2 == 0 and _on_segment(d[0], d[1], a[0], a[1], b[0], b[1], eps):
        return True
    if o3 == 0 and _on_segment(a[0], a[1], c[0], c[1], d[0], d[1], eps):
        return True
    if o4 == 0 and _on_segment(b[0], b[1], c[0], c[1], d[0], d[1], eps):
        return True
    return False


def point_covers_geometry(lon: float, lat: float, geom: dict | None) -> bool:
    """Exact covers(point) test: interior OR boundary of Polygon / MultiPolygon."""
    if not geom:
        return False
    t = geom.get("type")
    if t == "Polygon":
        coords = geom.get("coordinates") or []
        if not coords:
            return False
        outer = coords[0]
        on_outer = any(_on_segment(lon, lat, outer[i][0], outer[i][1], outer[(i + 1) % len(outer)][0], outer[(i + 1) % len(outer)][1]) for i in range(len(outer)))
        if on_outer:
            return True
        return _point_in_poly(lon, lat, coords)
    if t == "MultiPolygon":
        return any(point_covers_geometry(lon, lat, {"type": "Polygon", "coordinates": poly}) for poly in geom.get("coordinates") or [])
    return False


def polygon_positive_overlap(g1: dict | None, g2: dict | None) -> bool:
    """True when two Polygons/MultiPolygons have positive overlapping area (boundary-only touch is False)."""
    if not g1 or not g2:
        return False
    b1, b2 = _bbox_of(g1), _bbox_of(g2)
    if not b1 or not b2:
        return False
    if b1[2] <= b2[0] or b2[2] <= b1[0] or b1[3] <= b2[1] or b2[3] <= b1[1]:
        return False

    # Strict interior sampling + Sutherland-Hodgman style grid check on bounding overlap
    ix0, iy0 = max(b1[0], b2[0]), max(b1[1], b2[1])
    ix1, iy1 = min(b1[2], b2[2]), min(b1[3], b2[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return False

    def _strictly_in(lon: float, lat: float, g: dict) -> bool:
        gt = g.get("type")
        polys = [g["coordinates"]] if gt == "Polygon" else (g["coordinates"] if gt == "MultiPolygon" else [])
        for poly in polys:
            if _point_in_poly(lon, lat, poly):
                outer = poly[0]
                if not any(_on_segment(lon, lat, outer[i][0], outer[i][1], outer[(i + 1) % len(outer)][0], outer[(i + 1) % len(outer)][1]) for i in range(len(outer))):
                    return True
        return False

    for nx_i in range(1, 10):
        for ny_i in range(1, 10):
            px = ix0 + (ix1 - ix0) * (nx_i / 10.0)
            py = iy0 + (iy1 - iy0) * (ny_i / 10.0)
            if _strictly_in(px, py, g1) and _strictly_in(px, py, g2):
                return True
    # Also check strict midpoints of polygon vertices/edges in case overlap is thin
    for p in _coords_of(g1) + _coords_of(g2):
        cx = (p[0] + (ix0 + ix1) * 0.5) * 0.5
        cy = (p[1] + (iy0 + iy1) * 0.5) * 0.5
        if _strictly_in(cx, cy, g1) and _strictly_in(cx, cy, g2):
            return True
    return False


def screen_road_geometry(line_geom: dict | None, hazard_geom: dict | None) -> bool:
    """Exact spatial screen_road(): True if LineString crosses or touches an active hazard polygon."""
    if not line_geom or not hazard_geom:
        return False
    b1, b2 = _bbox_of(line_geom), _bbox_of(hazard_geom)
    if not b1 or not b2:
        return False
    if b1[2] < b2[0] or b2[2] < b1[0] or b1[3] < b2[1] or b2[3] < b1[1]:
        return False
    if line_geom.get("type") != "LineString":
        return geometries_intersect(line_geom, hazard_geom)
    pts = line_geom.get("coordinates") or []
    ht = hazard_geom.get("type")
    polys = [hazard_geom["coordinates"]] if ht == "Polygon" else (hazard_geom["coordinates"] if ht == "MultiPolygon" else [])
    if not polys:
        return False
    for pt in pts:
        if point_covers_geometry(float(pt[0]), float(pt[1]), hazard_geom):
            return True
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        mid_x, mid_y = (float(a[0]) + float(b[0])) * 0.5, (float(a[1]) + float(b[1])) * 0.5
        if point_covers_geometry(mid_x, mid_y, hazard_geom):
            return True
        for poly in polys:
            for ring in poly:
                for j in range(len(ring) - 1):
                    if _segments_intersect(a, b, ring[j], ring[j + 1]):
                        return True
    return False


def geometries_intersect(g1: dict | None, g2: dict | None) -> bool:
    if not g1 or not g2:
        return False
    b1, b2 = _bbox_of(g1), _bbox_of(g2)
    if not b1 or not b2:
        return False
    if b1[2] < b2[0] or b2[2] < b1[0] or b1[3] < b2[1] or b2[3] < b1[1]:
        return False

    t1, t2 = g1.get("type"), g2.get("type")
    if t1 == "LineString" and t2 in ("Polygon", "MultiPolygon"):
        return screen_road_geometry(g1, g2)
    if t2 == "LineString" and t1 in ("Polygon", "MultiPolygon"):
        return screen_road_geometry(g2, g1)
    if t1 == "Point":
        px, py = g1["coordinates"][0], g1["coordinates"][1]
        if t2 in ("Polygon", "MultiPolygon"):
            return point_covers_geometry(px, py, g2)
        if t2 == "Point":
            return geo.haversine_m(py, px, g2["coordinates"][1], g2["coordinates"][0]) <= 25.0
    if t2 == "Point":
        return geometries_intersect(g2, g1)
    if t1 in ("Polygon", "MultiPolygon") and t2 in ("Polygon", "MultiPolygon"):
        return polygon_positive_overlap(g1, g2)

    pts1 = _coords_of(g1)
    pts2 = _coords_of(g2)
    if t2 == "Polygon" and any(_point_in_poly(p[0], p[1], g2["coordinates"]) for p in pts1):
        return True
    if t2 == "MultiPolygon" and any(_point_in_poly(p[0], p[1], poly) for poly in g2["coordinates"] for p in pts1):
        return True
    if t1 == "Polygon" and any(_point_in_poly(p[0], p[1], g1["coordinates"]) for p in pts2):
        return True
    if t1 == "MultiPolygon" and any(_point_in_poly(p[0], p[1], poly) for poly in g1["coordinates"] for p in pts2):
        return True
    return True


def geodesic_length_km(geom: dict | None) -> float:
    if not geom:
        return 0.0
    t = geom.get("type")
    if t == "LineString":
        pts = geom["coordinates"]
        total_m = sum(
            geo.haversine_m(pts[i][1], pts[i][0], pts[i + 1][1], pts[i + 1][0])
            for i in range(len(pts) - 1)
        )
        return round(total_m / 1000.0, 4)
    return 0.0


def geodesic_area_km2(geom: dict | None) -> float:
    if not geom:
        return 0.0
    t = geom.get("type")

    def _ring_m2(ring: list[list[float]]) -> float:
        if len(ring) < 4:
            return 0.0
        lat0 = sum(p[1] for p in ring) / len(ring)
        mx = 111320.0 * math.cos(math.radians(lat0))
        my = 111320.0
        area = 0.0
        for i in range(len(ring) - 1):
            x1, y1 = ring[i][0] * mx, ring[i][1] * my
            x2, y2 = ring[i + 1][0] * mx, ring[i + 1][1] * my
            area += x1 * y2 - x2 * y1
        return abs(area) * 0.5

    if t == "Polygon":
        c = geom["coordinates"]
        outer = _ring_m2(c[0])
        holes = sum(_ring_m2(h) for h in c[1:])
        return round(max(0.0, outer - holes) / 1e6, 6)
    if t == "MultiPolygon":
        return round(sum(_ring_m2(p[0]) for p in geom["coordinates"]) / 1e6, 6)
    return 0.0


def compute_mask_coverage(chips: list[dict]) -> dict:
    """Compute overlap-deduplicated comparable, unknown, persistent, and new-water areas in km2.

    Each chip dict provides:
      - valid_mask: bool ndarray (HxW)
      - cur_water: bool ndarray (HxW)
      - ref_water: bool ndarray (HxW) or None (if single-date without baseline)
      - persistent_water: bool ndarray (HxW), optional
      - transform: affine.Affine (from rasterio)
      - crs: rasterio.crs.CRS (projected metre CRS)
      - ref_time: optional UTC ISO string
      - cur_time: UTC ISO string
    """
    if not chips:
        raise ValueError("At least one aligned raster chip is required.")

    base_crs = chips[0].get("crs")
    if (
        not base_crs
        or not getattr(base_crs, "is_projected", False)
        or abs(base_crs.linear_units_factor[1] - 1.0) > 1e-6
    ):
        raise ValueError("Corrupt or non-projected metre CRS: projected metric coordinates are required.")

    base_tf = chips[0]["transform"]
    px_w = abs(float(base_tf.a))
    px_h = abs(float(base_tf.e))
    if px_w <= 0 or px_h <= 0:
        raise ValueError("Invalid pixel resolution in transform.")

    all_ref_times = set()
    all_cur_times = set()
    has_baseline = True

    min_x = float("inf")
    min_y = float("inf")
    max_x = float("-inf")
    max_y = float("-inf")

    for ch in chips:
        crs = ch.get("crs")
        if crs != base_crs:
            raise ValueError("Mismatched CRS across chips; reproject to a shared projected metric grid first.")
        tf = ch["transform"]
        if abs(abs(float(tf.a)) - px_w) > 1e-6 or abs(abs(float(tf.e)) - px_h) > 1e-6:
            raise ValueError("Mismatched pixel size across mosaic chips.")
        cur_dt = _parse_dt(ch.get("cur_time"))
        if not cur_dt:
            raise ValueError("Missing current observation timestamp.")
        all_cur_times.add(cur_dt.isoformat())
        ref_raw = ch.get("ref_time")
        if ref_raw:
            ref_dt = _parse_dt(ref_raw)
            if cur_dt <= ref_dt:
                raise ValueError("Mismatched dates: current acquisition must be strictly after reference baseline.")
            all_ref_times.add(ref_dt.isoformat())
        if ch.get("ref_water") is None:
            has_baseline = False

        h, w = ch["cur_water"].shape
        if h == 0 or w == 0:
            raise ValueError("Zero-pixel raster chip cannot be assessed.")
        x0 = float(tf.c)
        x1 = x0 + w * float(tf.a)
        y0 = float(tf.f)
        y1 = y0 + h * float(tf.e)
        min_x = min(min_x, x0, x1)
        max_x = max(max_x, x0, x1)
        min_y = min(min_y, y0, y1)
        max_y = max(max_y, y0, y1)

    grid_w = max(1, int(round((max_x - min_x) / px_w)))
    grid_h = max(1, int(round((max_y - min_y) / px_h)))

    seen = np.zeros((grid_h, grid_w), dtype=bool)
    valid_u = np.zeros((grid_h, grid_w), dtype=bool)
    perm_u = np.zeros((grid_h, grid_w), dtype=bool)
    ref_u = np.zeros((grid_h, grid_w), dtype=bool)
    cur_u = np.zeros((grid_h, grid_w), dtype=bool)

    for ch in chips:
        tf = ch["transform"]
        vm = np.asarray(ch["valid_mask"], dtype=bool)
        cw = np.asarray(ch["cur_water"], dtype=bool)
        rw = np.asarray(ch["ref_water"], dtype=bool) if ch.get("ref_water") is not None else np.zeros_like(cw)
        pw = np.asarray(ch.get("persistent_water"), dtype=bool) if ch.get("persistent_water") is not None else np.zeros_like(cw)
        h, w = cw.shape

        col_off = int(round((min(float(tf.c), float(tf.c) + w * float(tf.a)) - min_x) / px_w))
        row_top = int(round((max_y - max(float(tf.f), float(tf.f) + h * float(tf.e))) / px_h))

        r_slice = slice(row_top, row_top + h)
        c_slice = slice(col_off, col_off + w)
        seen[r_slice, c_slice] = True
        valid_u[r_slice, c_slice] |= vm
        perm_u[r_slice, c_slice] |= (pw & vm)
        cur_u[r_slice, c_slice] |= (cw & vm)
        ref_u[r_slice, c_slice] |= (rw & vm)

    px_km2 = (px_w * px_h) / 1e6
    seen_px = int(np.count_nonzero(seen))
    valid_px = int(np.count_nonzero(seen & valid_u))
    invalid_px = seen_px - valid_px

    covered_km2 = round(valid_px * px_km2, 6)
    unknown_km2 = round(invalid_px * px_km2, 6)
    coverage_pct = round(100.0 * valid_px / seen_px, 4) if seen_px > 0 else 0.0

    persistent_mask = valid_u & (perm_u | (ref_u & cur_u if has_baseline else False))
    persistent_km2 = round(int(np.count_nonzero(persistent_mask)) * px_km2, 6)

    if valid_px == 0:
        return {
            "total_km2": round(seen_px * px_km2, 6),
            "covered_km2": 0.0,
            "unknown_km2": unknown_km2,
            "persistent_water_km2": 0.0,
            "observed_water_km2": None,
            "new_water_km2": None,
            "coverage_pct": 0.0,
            "new_water_pct_of_valid": None,
            "classification": "measured",
            "reason": "Zero valid comparable pixels; inundation extent unknown.",
            "input_dates": {"reference": sorted(all_ref_times), "current": sorted(all_cur_times)},
        }

    observed_km2 = round(int(np.count_nonzero(cur_u & valid_u)) * px_km2, 6)
    if not has_baseline:
        return {
            "total_km2": round(seen_px * px_km2, 6),
            "covered_km2": covered_km2,
            "unknown_km2": unknown_km2,
            "persistent_water_km2": persistent_km2,
            "observed_water_km2": observed_km2,
            "new_water_km2": None,
            "coverage_pct": coverage_pct,
            "new_water_pct_of_valid": None,
            "classification": "measured",
            "reason": "Same-day water footprint observed without reference baseline; new flooding cannot be isolated.",
            "input_dates": {"reference": [], "current": sorted(all_cur_times)},
        }

    new_mask = valid_u & cur_u & (~ref_u) & (~persistent_mask)
    new_px = int(np.count_nonzero(new_mask))
    new_km2 = round(new_px * px_km2, 6)
    new_pct = round(100.0 * new_km2 / covered_km2, 4)
    return {
        "total_km2": round(seen_px * px_km2, 6),
        "covered_km2": covered_km2,
        "unknown_km2": unknown_km2,
        "persistent_water_km2": persistent_km2,
        "observed_water_km2": observed_km2,
        "new_water_km2": new_km2,
        "coverage_pct": coverage_pct,
        "new_water_pct_of_valid": new_pct,
        "classification": "measured",
        "reason": (
            "Measured zero new water within valid covered footprint; uncovered area remains unknown."
            if new_km2 == 0.0 and unknown_km2 > 0
            else "Computed from overlap-deduplicated comparable projected pixels excluding persistent water and invalid coverage."
        ),
        "input_dates": {"reference": sorted(all_ref_times), "current": sorted(all_cur_times)},
    }


def evaluate_risk_policy(q, *, hazards_summary: dict, exposure: dict, damage: dict) -> dict:
    """Evaluate active versioned risk policy rules without inventing probabilities or arbitrary scores."""
    policy = q("SELECT * FROM risk_policies WHERE status='active' ORDER BY approved_at DESC LIMIT 1").fetchone()
    if not policy:
        return {
            "policy_id": None,
            "policy_version": None,
            "rating_status": "Risk rating pending review",
            "fired_rules": [],
            "note": "No approved versioned risk policy is active; raw hazard, exposure, and damage evidence shown without synthetic risk score.",
        }

    rules = json.loads(policy["rules_json"] or "[]")
    fired = []
    has_active_warning = hazards_summary.get("active_warning_count", 0) > 0
    occupied_critical_exposed = [
        a for a in exposure.get("exposed_assets", [])
        if a.get("occupancy_status") == "occupied" and a.get("criticality") in ("critical", "high")
    ]
    access_unknown = exposure.get("unknown_access_routes_count", 0) > 0 or exposure.get("blocked_road_count", 0) > 0
    confirmed_damaged = damage.get("confirmed_damaged_assets_count", 0) > 0

    for rule in rules:
        code = rule.get("code")
        matched = False
        evidence_ids = []
        if code == "active_warning_occupied_critical_access_unknown":
            if has_active_warning and occupied_critical_exposed and access_unknown:
                matched = True
                evidence_ids = [a["id"] for a in occupied_critical_exposed]
        elif code == "confirmed_damage_on_exposed_asset" and confirmed_damaged:
            matched = True
            evidence_ids = [a["asset_id"] for a in damage.get("confirmed_damaged_items", [])]
        elif code == "new_water_overlaps_route" and exposure.get("exposed_routes_count", 0) > 0:
            matched = True
            evidence_ids = [r["route_version_id"] for r in exposure.get("exposed_routes", [])]
        if matched:
            fired.append(
                {
                    "code": code,
                    "label": rule.get("label", code),
                    "action": rule.get("action", "review_required"),
                    "evidence_ids": evidence_ids,
                }
            )

    return {
        "policy_id": policy["id"],
        "policy_version": f"{policy['name']}:{policy['version_tag']}",
        "rating_status": "Review flags triggered" if fired else "No policy threshold triggered",
        "fired_rules": fired,
        "note": "Evaluated strictly from versioned approved decision table.",
    }


def _aggregate_damage(q, *, incident_id: str, exposed_assets: list[dict], exposed_asset_ids: set[str], eval_end_iso: str) -> dict:
    """Count each asset once per reporting window while preserving contradictions."""
    rows = q(
        """SELECT fi.*, a.asset_type, a.name AS asset_name, a.criticality, a.geometry_geojson
           FROM field_inspections fi
           JOIN assets a ON a.id = fi.asset_id
           WHERE fi.incident_id=%s AND fi.verification_status <> 'superseded' AND fi.observed_at <= %s
           ORDER BY fi.observed_at DESC, fi.version DESC""",
        (incident_id, eval_end_iso),
    ).fetchall()

    by_asset: dict[str, list[dict]] = {}
    for r in rows:
        by_asset.setdefault(r["asset_id"], []).append(dict(r))

    contradictions = []
    confirmed_damaged = []
    inspected_no_damage = []
    reported_unverified = []
    disputed_assets = []
    inspected_asset_ids: set[str] = set()
    verified_damaged_road_km = 0.0
    service_outages = []
    by_type: dict[str, dict[str, int]] = {}

    for aid, items in by_asset.items():
        distinct_conds = {it["observed_condition"] for it in items if it["observed_condition"] != "uninspected"}
        verified_items = [it for it in items if it["verification_status"] == "verified"]
        chosen = verified_items[0] if verified_items else items[0]
        cond = chosen["observed_condition"]
        atype = chosen["asset_type"]
        by_type.setdefault(atype, {"confirmed_damaged": 0, "inspected_no_damage": 0, "reported_damage": 0, "disputed": 0})

        if len(distinct_conds) > 1 and not verified_items:
            contradictions.append(
                {
                    "asset_id": aid,
                    "asset_name": chosen["asset_name"],
                    "conditions": sorted(distinct_conds),
                    "inspection_ids": [it["id"] for it in items],
                    "note": "Contradictory field observations coexist pending authorized review.",
                }
            )

        if cond != "uninspected":
            inspected_asset_ids.add(aid)

        if chosen["verification_status"] == "verified" and cond in ("verified_partial_damage", "verified_destruction"):
            confirmed_damaged.append(
                {
                    "asset_id": aid,
                    "asset_name": chosen["asset_name"],
                    "asset_type": atype,
                    "condition": cond,
                    "damage_type": chosen["damage_type"],
                    "affected_qty": chosen["affected_qty"],
                    "unit": chosen["unit"],
                    "inspection_id": chosen["id"],
                    "classification": "human_confirmed",
                }
            )
            by_type[atype]["confirmed_damaged"] += 1
            if atype in ("road_segment", "bridge"):
                verified_damaged_road_km += geodesic_length_km(json.loads(chosen["geometry_geojson"]))
        elif cond == "inspected_no_damage":
            inspected_no_damage.append(aid)
            by_type[atype]["inspected_no_damage"] += 1
        elif cond == "disputed" or chosen["verification_status"] == "disputed":
            disputed_assets.append(aid)
            by_type[atype]["disputed"] += 1
        elif cond == "reported_damage":
            reported_unverified.append(aid)
            by_type[atype]["reported_damage"] += 1

        if chosen["service_interruption"] in ("partial", "full_outage"):
            service_outages.append(
                {
                    "asset_id": aid,
                    "asset_name": chosen["asset_name"],
                    "asset_type": atype,
                    "service_interruption": chosen["service_interruption"],
                    "verified": chosen["verification_status"] == "verified",
                }
            )

    inspected_exposed_ids = exposed_asset_ids & inspected_asset_ids
    uninspected_exposed = [a for a in exposed_assets if a["id"] not in inspected_asset_ids]

    by_exposed_type: dict[str, dict[str, int]] = {}
    for a in exposed_assets:
        t = a["asset_type"]
        rec = by_exposed_type.setdefault(t, {"exposed": 0, "inspected": 0, "confirmed_damaged": 0, "uninspected": 0})
        rec["exposed"] += 1
        if a["id"] in inspected_asset_ids:
            rec["inspected"] += 1
        else:
            rec["uninspected"] += 1
        if any(cd["asset_id"] == a["id"] for cd in confirmed_damaged):
            rec["confirmed_damaged"] += 1

    cov_pct = round(100.0 * len(inspected_exposed_ids) / len(exposed_asset_ids), 2) if exposed_asset_ids else None
    return {
        "exposed_assets_count": len(exposed_asset_ids),
        "inspected_assets_count": len(inspected_exposed_ids),
        "all_inspected_assets_count": len(inspected_asset_ids),
        "confirmed_damaged_assets_count": len(confirmed_damaged),
        "inspected_no_damage_count": len(inspected_no_damage),
        "reported_unverified_damage_count": len(reported_unverified),
        "disputed_assets_count": len(disputed_assets),
        "uninspected_exposed_count": len(uninspected_exposed),
        "inspection_coverage_pct": cov_pct,
        "verified_damaged_road_km": round(verified_damaged_road_km, 4),
        "confirmed_damaged_items": confirmed_damaged,
        "service_interruption_count": len(service_outages),
        "service_interruptions": service_outages,
        "contradictions": contradictions,
        "by_asset_type": by_type,
        "by_exposed_asset_type": by_exposed_type,
        "classification": "human_confirmed" if confirmed_damaged else "reported",
    }


def compute_and_persist_assessment(
    q,
    *,
    incident_id: str,
    area_bbox: list[float],
    time_start: str,
    time_end: str,
    actor_user_id: str,
    actor_role: str,
    assessment_id: str | None = None,
    revision: int | None = None,
    water_analysis_id: str | None = None,
    supersede_existing: bool = True,
) -> dict:
    """Compute and durably persist an immutable, versioned 4-question assessment."""
    t_start_dt = _parse_dt(time_start)
    t_end_dt = _parse_dt(time_end)
    if not t_start_dt or not t_end_dt or t_end_dt <= t_start_dt:
        raise ValueError("time_end must be strictly after time_start with timezone offsets.")

    area_poly = bbox_to_polygon(area_bbox)
    area_geojson = json.dumps(area_poly)
    area_km2 = geodesic_area_km2(area_poly)
    t_start_iso = t_start_dt.isoformat(timespec="seconds")
    t_end_iso = t_end_dt.isoformat(timespec="seconds")
    now = store.utcnow_iso()

    if revision is None:
        max_r = q("SELECT COALESCE(MAX(revision), 0) AS r FROM assessments WHERE incident_id=%s", (incident_id,)).fetchone()["r"]
        revision = int(max_r) + 1
    if supersede_existing:
        q("UPDATE assessments SET status='superseded' WHERE incident_id=%s AND status='completed'", (incident_id,))

    aid = assessment_id or store.new_id("asmt")
    input_ids: dict[str, list[str]] = {"hazard_features": [], "water_analyses": [], "source_observations": [], "citizen_reports": [], "assets": [], "route_versions": []}
    input_versions: dict[str, int] = {}
    missing_inputs: list[str] = []
    conflicts: list[str] = []
    reasons: list[str] = []

    # --- Q1: Observed / reported hazards strictly scoped to [time_start, time_end] & area_bbox ---
    hf_rows = q(
        """SELECT * FROM hazard_features
           WHERE (incident_id=%s OR incident_id IS NULL)
             AND review_status NOT IN ('rejected', 'superseded')
             AND observed_at >= %s AND observed_at <= %s
           ORDER BY observed_at DESC""",
        (incident_id, t_start_iso, t_end_iso),
    ).fetchall()
    hazards_list = []
    active_hazard_geoms: list[tuple[str, dict, str]] = []
    candidate_hazard_geoms: list[tuple[str, dict]] = []

    for hf in hf_rows:
        geom = json.loads(hf["geometry_geojson"])
        if not geometries_intersect(geom, area_poly):
            continue
        input_ids["hazard_features"].append(hf["id"])
        input_versions[hf["id"]] = int(hf["version"])
        is_expired = bool(hf.get("valid_until") and str(hf["valid_until"]) <= t_end_iso)
        hazards_list.append(
            {
                "id": hf["id"],
                "hazard_type": hf["hazard_type"],
                "source_type": hf["source_type"],
                "classification": hf["classification"],
                "review_status": hf["review_status"],
                "method": hf["method"],
                "method_version": hf["method_version"],
                "observed_at": str(hf["observed_at"]),
                "valid_until": str(hf["valid_until"]) if hf.get("valid_until") else None,
                "expired_by_window_end": is_expired,
            }
        )
        if hf["review_status"] in ("confirmed", "reviewed"):
            active_hazard_geoms.append((hf["id"], geom, hf["classification"]))
        else:
            candidate_hazard_geoms.append((hf["id"], geom))

    obs_rows = q(
        """SELECT id, provider, observation_type, status, observed_at, valid_until, unit, payload_json, ST_AsGeoJSON(geom) AS gj
           FROM source_observations
           WHERE observed_at IS NOT NULL AND observed_at >= %s AND observed_at <= %s
           ORDER BY observed_at DESC""",
        (t_start_iso, t_end_iso),
    ).fetchall()
    later_warnings = q(
        "SELECT COUNT(*) AS n FROM source_observations WHERE observation_type='warning' AND observed_at > %s",
        (t_end_iso,),
    ).fetchone()["n"]

    active_warnings = []
    expired_warnings = []
    weather_obs = []
    for o in obs_rows:
        g = json.loads(o["gj"]) if o["gj"] else None
        if g and not geometries_intersect(g, area_poly):
            continue
        input_ids["source_observations"].append(o["id"])
        input_versions[o["id"]] = 1
        is_exp = bool(o.get("valid_until") and str(o["valid_until"]) <= t_end_iso) or o["status"] == "stale"
        rec = {
            "id": o["id"],
            "provider": o["provider"],
            "observation_type": o["observation_type"],
            "status": "expired" if is_exp else o["status"],
            "observed_at": str(o["observed_at"]),
            "valid_until": str(o["valid_until"]) if o.get("valid_until") else None,
            "unit": o["unit"],
            "payload": json.loads(o["payload_json"] or "{}"),
            "classification": "measured" if o["observation_type"] != "warning" else "derived",
        }
        if o["observation_type"] == "warning":
            if is_exp:
                expired_warnings.append(rec)
            else:
                active_warnings.append(rec)
                if g:
                    active_hazard_geoms.append((o["id"], g, "derived"))
        else:
            weather_obs.append(rec)

    if int(later_warnings) > 0:
        reasons.append(f"{later_warnings} warning(s) issued after time_end excluded from historical window; historical imagery unchanged.")

    rep_rows = q(
        """SELECT id, help_type, danger_reported, headcount, status, received_at, latitude, longitude, version
           FROM citizen_reports
           WHERE incident_id=%s AND status <> 'archived' AND received_at >= %s AND received_at <= %s""",
        (incident_id, t_start_iso, t_end_iso),
    ).fetchall()
    exposed_reports = []
    for r in rep_rows:
        in_area = r["latitude"] is None or geo.point_in_bbox(float(r["latitude"]), float(r["longitude"]), area_bbox)
        if not in_area:
            continue
        input_ids["citizen_reports"].append(r["id"])
        input_versions[r["id"]] = int(r["version"])
        hazards_list.append(
            {
                "id": r["id"],
                "hazard_type": r["help_type"],
                "source_type": "citizen_report",
                "classification": "reported",
                "review_status": r["status"],
                "danger_reported": bool(r["danger_reported"]),
                "observed_at": str(r["received_at"]),
                "note": "Receipt or review does not confirm structural damage without inspection.",
            }
        )
        if r["latitude"] is not None:
            pt = {"type": "Point", "coordinates": [float(r["longitude"]), float(r["latitude"])]}
            if any(geometries_intersect(pt, hg) for _, hg, _ in active_hazard_geoms):
                exposed_reports.append({"id": r["id"], "help_type": r["help_type"], "headcount": r["headcount"], "danger_reported": bool(r["danger_reported"])})

    # --- Q2: Evidence of new inundation ---
    if water_analysis_id:
        wa = q("SELECT * FROM water_analyses WHERE id=%s AND status='completed'", (water_analysis_id,)).fetchone()
    else:
        wa = q(
            """SELECT * FROM water_analyses
               WHERE status='completed' AND captured_at >= %s AND captured_at <= %s
               ORDER BY completed_at DESC LIMIT 1""",
            (t_start_iso, t_end_iso),
        ).fetchone()

    covered_km2 = 0.0
    unknown_km2 = area_km2
    new_water_km2 = None
    persistent_km2 = 0.0
    coverage_pct = 0.0
    new_water_pct = None
    inundation_classification = "derived"
    input_dates: list[str] = []

    if wa:
        input_ids["water_analyses"].append(wa["id"])
        input_versions[wa["id"]] = int(wa["version"])
        input_dates.append(str(wa["captured_at"]))
        cells = q("SELECT * FROM grid_cells WHERE analysis_id=%s", (wa["id"],)).fetchall()
        matched_cells = []
        for c in cells:
            cg = json.loads(c["geometry_geojson"])
            if geometries_intersect(cg, area_poly):
                matched_cells.append(c)

        if matched_cells:
            seen_coords = set()
            valid_m2 = 0.0
            new_m2 = 0.0
            unknown_m2 = 0.0
            for c in matched_cells:
                key = (c["row_idx"], c["col_idx"])
                if key in seen_coords:
                    continue
                seen_coords.add(key)
                cell_total_m2 = float(c["cell_size_m"]) ** 2
                if c["confidence_flag"] == "insufficient_coverage":
                    unknown_m2 += cell_total_m2
                else:
                    valid_m2 += float(c["valid_area_m2"])
                    new_m2 += float(c["new_water_area_m2"])
                    unknown_m2 += max(0.0, cell_total_m2 - float(c["valid_area_m2"]))
            cells_total_km2 = (valid_m2 + unknown_m2) / 1e6
            outside_unknown_km2 = max(0.0, area_km2 - cells_total_km2) if area_km2 > cells_total_km2 * 1.05 else 0.0
            covered_km2 = round(valid_m2 / 1e6, 6)
            unknown_km2 = round((unknown_m2 / 1e6) + outside_unknown_km2, 6)
            persistent_km2 = round(float(wa.get("persistent_water_km2") or 0.0), 6)
            denom = covered_km2 + unknown_km2
            coverage_pct = round(100.0 * covered_km2 / denom, 4) if denom > 0 else 0.0
            if covered_km2 > 0:
                new_water_km2 = round(new_m2 / 1e6, 6)
                new_water_pct = round(100.0 * new_water_km2 / covered_km2, 4)
            else:
                new_water_km2 = None
                new_water_pct = None
                missing_inputs.append("Zero valid comparable satellite pixels inside selected area.")
        else:
            covered_km2 = round(max(0.0, area_km2 - float(wa.get("excluded_km2") or 0.0)), 6)
            unknown_km2 = round(float(wa.get("excluded_km2") or 0.0), 6)
            persistent_km2 = round(float(wa.get("persistent_water_km2") or 0.0), 6)
            new_water_km2 = round(float(wa.get("new_water_km2") or 0.0), 6) if covered_km2 > 0 else None
            denom = covered_km2 + unknown_km2
            coverage_pct = round(100.0 * covered_km2 / denom, 4) if denom > 0 else 0.0
            new_water_pct = round(100.0 * new_water_km2 / covered_km2, 4) if (covered_km2 > 0 and new_water_km2 is not None) else None

        inundation_classification = "proposed" if wa.get("is_experimental") else "model_estimate"
        if wa.get("candidate_polygons_geojson"):
            cand_g = json.loads(wa["candidate_polygons_geojson"])
            if geometries_intersect(cand_g, area_poly):
                candidate_hazard_geoms.append((wa["id"], cand_g))
    elif active_hazard_geoms:
        # Use unioned confirmed flood polygons if raster grid is unavailable
        confirmed_polys = [g for _, g, cls in active_hazard_geoms if g.get("type") in ("Polygon", "MultiPolygon") and cls == "human_confirmed"]
        if confirmed_polys:
            total_poly_km2 = sum(geodesic_area_km2(g) for g in confirmed_polys)
            covered_km2 = min(area_km2, round(total_poly_km2, 6))
            unknown_km2 = round(max(0.0, area_km2 - covered_km2), 6)
            new_water_km2 = round(total_poly_km2, 6)
            coverage_pct = round(100.0 * covered_km2 / area_km2, 4) if area_km2 > 0 else 0.0
            new_water_pct = round(100.0 * new_water_km2 / covered_km2, 4) if covered_km2 > 0 else None
            inundation_classification = "human_confirmed"
        else:
            missing_inputs.append("No completed satellite water analysis inside selected window.")
    else:
        missing_inputs.append("No Sentinel-1 analysis or verified inundation polygon available inside selected window.")

    # --- Q3: Exposure (distinct assets, centerline road km, routes, reports, low-report checks) ---
    asset_rows = q("SELECT * FROM assets WHERE incident_id=%s", (incident_id,)).fetchall()
    exposed_assets: list[dict] = []
    exposed_asset_ids: set[str] = set()
    pop_estimates = []
    pending_intersections: list[tuple] = []

    for a in asset_rows:
        ag = json.loads(a["geometry_geojson"])
        if not geometries_intersect(ag, area_poly):
            continue
        input_ids["assets"].append(a["id"])
        input_versions[a["id"]] = int(a["version"])
        matched_hid = None
        exp_cls = None
        for hid, hg, hcls in active_hazard_geoms:
            if geometries_intersect(ag, hg):
                matched_hid = hid if hid.startswith("hf_") else None
                exp_cls = hcls
                break
        if matched_hid is None and exp_cls is None:
            # Check active non-hf hazard sources or candidate inundation
            for _, hg, hcls in active_hazard_geoms:
                if geometries_intersect(ag, hg):
                    exp_cls = hcls
                    break
        if exp_cls is None:
            for _, cg in candidate_hazard_geoms:
                if geometries_intersect(ag, cg):
                    exp_cls = "model_estimate"
                    break
        if exp_cls is not None and a["id"] not in exposed_asset_ids:
            exposed_asset_ids.add(a["id"])
            road_km = geodesic_length_km(ag) if a["asset_type"] in ("road_segment", "bridge") else None
            exposed_assets.append(
                {
                    "id": a["id"],
                    "external_asset_id": a["external_asset_id"],
                    "asset_type": a["asset_type"],
                    "name": a["name"],
                    "occupancy_status": a["occupancy_status"],
                    "criticality": a["criticality"],
                    "road_length_km": road_km,
                    "classification": exp_cls,
                }
            )
            pending_intersections.append(
                (store.new_id("aint"), aid, incident_id, a["id"], matched_hid, "hazard_overlap", road_km, exp_cls, now)
            )
            if a.get("population_estimate") is not None:
                pop_estimates.append(
                    {
                        "asset_id": a["id"],
                        "estimate": int(a["population_estimate"]),
                        "method": a.get("pop_method"),
                        "date": a.get("pop_date"),
                        "uncertainty": a.get("pop_uncertainty"),
                    }
                )

    # Intersecting road_edges with carriageway deduplication for centerline length km
    edge_rows = q("SELECT id, external_way_id, name, length_m, ST_AsGeoJSON(geom) AS gj FROM road_edges").fetchall()
    seen_centerlines: dict[str, float] = {}
    for e in edge_rows:
        if not e["gj"]:
            continue
        eg = json.loads(e["gj"])
        if not geometries_intersect(eg, area_poly):
            continue
        if any(geometries_intersect(eg, hg) for _, hg, _ in active_hazard_geoms) or any(geometries_intersect(eg, cg) for _, cg in candidate_hazard_geoms):
            ckey = (e.get("external_way_id") or "").strip() or (e.get("name") or "").strip() or e["id"]
            seen_centerlines[ckey] = max(seen_centerlines.get(ckey, 0.0), float(e["length_m"] or 0.0) / 1000.0)
    exposed_road_km = round(sum(seen_centerlines.values()), 4)

    blocked_road_count = q(
        "SELECT COUNT(*) AS n FROM road_observations WHERE (incident_id=%s OR incident_id IS NULL) AND status IN ('closed','flooded','obstructed','inspection_required') AND observed_at <= %s",
        (incident_id, t_end_iso),
    ).fetchone()["n"]
    unknown_access_routes = q(
        "SELECT COUNT(*) AS n FROM mission_requirements mr JOIN missions m ON m.id=mr.mission_id WHERE m.incident_id=%s AND mr.status IN ('unknown','unanswered','expired')",
        (incident_id,),
    ).fetchone()["n"]

    routes = q(
        "SELECT id, mission_id, version_num, geometry_geojson FROM route_versions WHERE incident_id=%s AND status='valid'",
        (incident_id,),
    ).fetchall()
    exposed_routes = []
    for rv in routes:
        input_ids["route_versions"].append(rv["id"])
        input_versions[rv["id"]] = int(rv["version_num"])
        rg = json.loads(rv["geometry_geojson"])
        if any(geometries_intersect(rg, hg) for _, hg, _ in active_hazard_geoms):
            exposed_routes.append({"route_version_id": rv["id"], "mission_id": rv["mission_id"], "version_num": rv["version_num"]})

    # Verification checks for areas with hazard evidence but 0 nearby citizen reports
    low_report_checks = []
    if (hazards_list or (new_water_km2 is not None and new_water_km2 > 0) or active_warnings) and len(rep_rows) == 0:
        low_report_checks.append(
            {
                "area_bbox": area_bbox,
                "reason": "Hazard evidence present with zero citizen reports; communications or satellite/field coverage may be incomplete. Never infer area is empty.",
                "recommended_action": "Request field verification check for affected zone.",
            }
        )

    exposure_summary = {
        "exposed_buildings_count": sum(1 for a in exposed_assets if a["asset_type"] == "building"),
        "exposed_critical_facilities_count": sum(1 for a in exposed_assets if a["asset_type"] in ("hospital", "school", "shelter", "depot")),
        "exposed_assets_count": len(exposed_assets),
        "exposed_assets": exposed_assets,
        "exposed_road_centerline_km": exposed_road_km,
        "exposed_routes_count": len(exposed_routes),
        "exposed_routes": exposed_routes,
        "exposed_reports_count": len(exposed_reports),
        "blocked_road_count": int(blocked_road_count),
        "unknown_access_routes_count": int(unknown_access_routes),
        "population_exposure_estimate": (
            {
                "total_estimated_people": sum(p["estimate"] for p in pop_estimates),
                "sources": pop_estimates,
                "disclosure": "Separate population-grid estimate only; never inferred from report or building counts.",
            }
            if pop_estimates
            else None
        ),
        "low_report_verification_checks": low_report_checks,
        "classification": "derived",
    }

    # --- Q4: Documented damage assessment ---
    damage_summary = _aggregate_damage(
        q,
        incident_id=incident_id,
        exposed_assets=exposed_assets,
        exposed_asset_ids=exposed_asset_ids,
        eval_end_iso=t_end_iso,
    )

    hazards_summary = {
        "observed_and_reported_count": len(hazards_list) + len(active_warnings) + len(weather_obs),
        "active_warning_count": len(active_warnings),
        "expired_warning_count": len(expired_warnings),
        "hazards": hazards_list,
        "active_warnings": active_warnings,
        "expired_warnings": expired_warnings,
        "weather_observations": weather_obs,
        "later_warnings_outside_window": int(later_warnings),
    }

    inundation_summary = {
        "covered_km2": covered_km2,
        "unknown_km2": unknown_km2,
        "new_water_km2": new_water_km2,
        "persistent_water_km2": persistent_km2,
        "coverage_pct": coverage_pct,
        "new_water_pct_of_valid": new_water_pct,
        "input_dates": input_dates,
        "method": wa["method"] if wa else ("polygon_overlay" if active_hazard_geoms else "unavailable"),
        "classification": inundation_classification,
        "note": "Transparent or zero values never declare an area safe; uncovered regions remain unknown.",
    }

    policy_eval = evaluate_risk_policy(q, hazards_summary=hazards_summary, exposure=exposure_summary, damage=damage_summary)

    result_payload = {
        "q1_hazards": hazards_summary,
        "q2_inundation": inundation_summary,
        "q3_exposure": exposure_summary,
        "q4_damage": damage_summary,
        "risk_policy": policy_eval,
    }
    reviewer_history = [
        {"actor_user_id": actor_user_id, "actor_role": actor_role, "action": "computed", "at": now, "revision": revision}
    ]

    q(
        """INSERT INTO assessments
           (id, incident_id, revision, time_start, time_end, area_bbox_json, area_geom, method, method_version,
            status, classification, covered_km2, unknown_km2, new_water_km2, persistent_water_km2,
            coverage_pct, new_water_pct_of_valid, input_ids_json, input_versions_json, missing_inputs_json,
            conflicts_json, reasons_json, policy_id, policy_flags_json, result_json, reviewer_history_json,
            computed_at, created_by, created_at, version)
           VALUES (%s,%s,%s,%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),'evidence_and_gis_intersection','assessment_v1',
                   'completed',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1)""",
        (
            aid, incident_id, revision, t_start_iso, t_end_iso, json.dumps(area_bbox), area_geojson,
            inundation_classification, covered_km2, unknown_km2, new_water_km2, persistent_km2,
            coverage_pct, new_water_pct, json.dumps(input_ids), json.dumps(input_versions),
            json.dumps(missing_inputs), json.dumps(conflicts), json.dumps(reasons),
            policy_eval["policy_id"], json.dumps(policy_eval["fired_rules"]),
            json.dumps(result_payload), json.dumps(reviewer_history), now, actor_user_id, now,
        ),
    )
    for row_vals in pending_intersections:
        q(
            """INSERT INTO asset_intersections
               (id, assessment_id, incident_id, asset_id, hazard_feature_id, exposure_kind, road_length_km, classification, created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            row_vals,
        )

    return format_assessment_row(q("SELECT * FROM assessments WHERE id=%s", (aid,)).fetchone())


def format_assessment_row(row: dict) -> dict:
    return {
        "id": row["id"],
        "incident_id": row["incident_id"],
        "revision": int(row["revision"]),
        "method": row["method"],
        "method_version": row["method_version"],
        "status": row["status"],
        "classification": row["classification"],
        "time_start": str(row["time_start"]),
        "time_end": str(row["time_end"]),
        "area_bbox": json.loads(row["area_bbox_json"]),
        "computed_at": str(row["computed_at"]) if row["computed_at"] else None,
        "covered_km2": row["covered_km2"],
        "unknown_km2": row["unknown_km2"],
        "new_water_km2": row["new_water_km2"],
        "persistent_water_km2": row["persistent_water_km2"],
        "coverage_pct": row["coverage_pct"],
        "new_water_pct_of_valid": row["new_water_pct_of_valid"],
        "input_ids": json.loads(row["input_ids_json"] or "{}"),
        "input_versions": json.loads(row["input_versions_json"] or "{}"),
        "missing_inputs": json.loads(row["missing_inputs_json"] or "[]"),
        "conflicts": json.loads(row["conflicts_json"] or "[]"),
        "reasons": json.loads(row["reasons_json"] or "[]"),
        "policy_id": row.get("policy_id"),
        "policy_flags": json.loads(row["policy_flags_json"] or "[]"),
        "reviewer_history": json.loads(row["reviewer_history_json"] or "[]"),
        "questions": json.loads(row["result_json"] or "{}"),
        "version": int(row["version"]),
    }
