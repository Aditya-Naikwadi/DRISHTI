"""Pure domain functions operating only on explicit database records and versioned evidence."""

from datetime import datetime
import json
from . import geo


def find_duplicate_candidates(
    target: dict,
    candidates: list[dict],
    *,
    max_distance_m: float = 500.0,
    max_hours: float = 6.0,
    min_text_sim: float = 0.25,
) -> list[dict]:
    """Suggest possible duplicate reports strictly from observed distance, time, and text evidence."""
    t_time = datetime.fromisoformat(str(target["received_at"]).replace("Z", "+00:00"))
    out = []
    for c in candidates:
        if c["id"] == target["id"]:
            continue
        c_time = datetime.fromisoformat(str(c["received_at"]).replace("Z", "+00:00"))
        hours = abs((t_time - c_time).total_seconds()) / 3600.0
        if hours > max_hours:
            continue
        dist_m = None
        if (
            target.get("latitude") is not None
            and target.get("longitude") is not None
            and c.get("latitude") is not None
            and c.get("longitude") is not None
        ):
            dist_m = round(
                geo.haversine_m(
                    float(target["latitude"]),
                    float(target["longitude"]),
                    float(c["latitude"]),
                    float(c["longitude"]),
                ),
                1,
            )
            if dist_m > max_distance_m:
                continue
        text_sim = round(geo.jaccard_similarity(target.get("message", ""), c.get("message", "")), 3)
        same_landmark = (
            bool(target.get("landmark"))
            and bool(c.get("landmark"))
            and target["landmark"].strip().lower() == c["landmark"].strip().lower()
        )
        if dist_m is not None or same_landmark or text_sim >= min_text_sim:
            reasons = []
            if dist_m is not None:
                reasons.append(f"{dist_m} m apart")
            if same_landmark:
                reasons.append("matching landmark")
            if text_sim >= min_text_sim:
                reasons.append(f"text overlap {int(text_sim * 100)}%")
            out.append(
                {
                    "report_id": c["id"],
                    "distance_m": dist_m,
                    "hours_apart": round(hours, 2),
                    "text_similarity": text_sim,
                    "reason": ", ".join(reasons),
                }
            )
    return out


def compute_spatial_exposure(q, *, incident_id: str | None = None) -> dict:
    """Intersect incident reports, missions, and active routes with hazard source_observations via PostGIS."""
    obs = q(
        """SELECT id, provider, observation_type, status, observed_at, valid_until, coverage_bbox, payload_json
           FROM source_observations
           WHERE observation_type IN ('flood_change', 'warning')
           ORDER BY observed_at DESC"""
    ).fetchall()
    if not obs:
        return {
            "coverage_status": "Unknown",
            "exposed_reports": [],
            "exposed_missions": [],
            "exposed_routes": [],
        }

    active_obs = [o for o in obs if o["status"] == "ok"]
    if not active_obs:
        return {
            "coverage_status": "Stale or unavailable",
            "exposed_reports": [],
            "exposed_missions": [],
            "exposed_routes": [],
        }

    inc_filter = "AND r.incident_id = %s" if incident_id else ""
    params = (incident_id,) if incident_id else ()
    rep_rows = q(
        f"""SELECT DISTINCT r.id AS target_id, s.id AS obs_id, s.provider, s.observation_type
            FROM citizen_reports r
            JOIN source_observations s ON ST_Intersects(r.geom, s.geom)
            WHERE r.geom IS NOT NULL AND s.geom IS NOT NULL AND s.status='ok'
              AND s.observation_type IN ('flood_change', 'warning') {inc_filter}""",
        params,
    ).fetchall()

    inc_m_filter = "AND m.incident_id = %s" if incident_id else ""
    mis_rows = q(
        f"""SELECT DISTINCT m.id AS target_id, s.id AS obs_id, s.provider, s.observation_type
            FROM missions m
            JOIN source_observations s ON ST_Intersects(m.geom, s.geom)
            WHERE m.geom IS NOT NULL AND s.geom IS NOT NULL AND s.status='ok'
              AND s.observation_type IN ('flood_change', 'warning') {inc_m_filter}""",
        params,
    ).fetchall()

    inc_rv_filter = "AND rv.incident_id = %s" if incident_id else ""
    rte_rows = q(
        f"""SELECT DISTINCT rv.id AS target_id, rv.mission_id, s.id AS obs_id, s.provider, s.observation_type
            FROM route_versions rv
            JOIN source_observations s ON ST_Intersects(rv.geom, s.geom)
            WHERE rv.status='valid' AND rv.geom IS NOT NULL AND s.geom IS NOT NULL AND s.status='ok'
              AND s.observation_type IN ('flood_change', 'warning') {inc_rv_filter}""",
        params,
    ).fetchall()

    return {
        "coverage_status": "Possible exposure" if (rep_rows or mis_rows or rte_rows) else "No detected overlap in covered area",
        "exposed_reports": [dict(r) for r in rep_rows],
        "exposed_missions": [dict(r) for r in mis_rows],
        "exposed_routes": [dict(r) for r in rte_rows],
    }
