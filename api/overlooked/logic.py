"""Deterministic 6-input assessment engine for potentially overlooked communities."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from . import validation

DEFAULT_EXERCISE_POLICY: dict[str, Any] = {
    "policy_name": "Exercise / replay default policy (not a validated emergency threshold)",
    "min_valid_coverage_pct": 80.0,
    "min_flood_cells": 10,
    "min_flooded_fraction": 0.10,
    "max_observation_age_minutes": 360,
    "review_window_minutes": 30,
    "heartbeat_max_age_minutes": 5,
    "comms_max_age_minutes": 30,
}

STATE_META = {
    "check_contact": {"label": "Check contact", "color": "orange", "queue": "contact_checks"},
    "sos_received": {"label": "SOS received", "color": "red", "queue": "assistance"},
    "reporting_unavailable": {"label": "Reporting unavailable", "color": "purple", "queue": "reporting_unavailable"},
    "contact_verified": {"label": "Contact verified", "color": "blue", "queue": "cleared"},
    "evacuation_recorded": {"label": "Evacuation recorded", "color": "teal", "queue": "cleared"},
    "monitoring": {"label": "Monitoring", "color": "blue", "queue": "monitoring"},
    "below_demo_threshold": {"label": "Below threshold", "color": "slate", "queue": "below_threshold"},
    "exposure_unknown": {"label": "Exposure unknown", "color": "grey", "queue": "unknown_exposure"},
    "manual_review": {"label": "Manual review", "color": "amber", "queue": "manual_review"},
}


def assess_settlement(
    *,
    settlement: dict,
    raster_meta: dict | None,
    raster_stats: dict | None,
    sos_reports: list[dict],
    team_observations: list[dict],
    comms_record: dict | None,
    evacuations: list[dict],
    as_of_dt: datetime,
    exposure_started_dt: datetime | None,
    policy: dict[str, Any] | None = None,
) -> dict:
    """Compute a deterministic, human-reviewable overlooked community recommendation."""
    pol = {**DEFAULT_EXERCISE_POLICY, **(policy or {})}
    cid = settlement["community_id"]
    pop_total = settlement.get("population_total")

    # Filter out future records (> as_of_dt) so replay clocks and late simulations behave deterministically
    valid_sos = [r for r in sos_reports if validation.parse_utc(r["observed_at"]) <= as_of_dt and r.get("status") != "cancelled"]
    open_sos = [r for r in valid_sos if r.get("status") in ("open", "acknowledged") and not r.get("conflict_quarantined") and not r.get("ambiguous_match")]
    conflicted_sos = [r for r in valid_sos if r.get("conflict_quarantined") or r.get("ambiguous_match")]

    valid_team = [t for t in team_observations if validation.parse_utc(t["observed_at"]) <= as_of_dt]
    needs_help_team = [t for t in valid_team if t["outcome"] == "needs_help" and t["verified_status"] in ("verified", "unverified")]
    eligible_confirmed_team = [
        t
        for t in valid_team
        if t["scope"] == "community_wide"
        and t["outcome"] == "contact_confirmed"
        and t["verified_status"] == "verified"
        and (exposure_started_dt is None or validation.parse_utc(t["observed_at"]) >= exposure_started_dt)
        and (t.get("valid_until") is None or validation.parse_utc(t["valid_until"]) > as_of_dt)
    ]

    valid_evac = [e for e in evacuations if validation.parse_utc(e["observed_at"]) <= as_of_dt]
    conflicting_evac = any(e["status"] == "conflicting" for e in valid_evac)
    full_evac = [
        e
        for e in valid_evac
        if e["verified"]
        and e["scope"] == "community_wide"
        and e["status"] == "complete"
        and (exposure_started_dt is None or validation.parse_utc(e["observed_at"]) >= exposure_started_dt)
        and (e.get("valid_until") is None or validation.parse_utc(e["valid_until"]) > as_of_dt)
    ]
    partial_evac = [e for e in valid_evac if e["status"] == "partial" or e["scope"] == "partial"]

    # Raster / Flood exposure check
    total_cells = raster_stats["total_cells"] if raster_stats else 0
    valid_cells = raster_stats["valid_cells"] if raster_stats else 0
    flood_cells = raster_stats["flood_cells"] if raster_stats else 0
    valid_cov_pct = raster_stats["valid_coverage_pct"] if raster_stats else 0.0
    flooded_frac = raster_stats["flooded_fraction"] if raster_stats else None
    proximity_m = raster_stats["proximity_m"] if raster_stats else None
    small_poly_uncertain = bool(raster_stats and raster_stats.get("small_polygon_uncertain"))

    raster_obs_dt = validation.optional_utc(raster_meta.get("observed_at")) if raster_meta else None
    raster_age_min = round((as_of_dt - raster_obs_dt).total_seconds() / 60.0, 1) if raster_obs_dt else None
    raster_status = (raster_meta.get("review_status") or "missing").lower() if raster_meta else "missing"
    raster_usable = bool(
        raster_meta
        and not raster_meta.get("is_context_only")
        and raster_status in ("reviewed", "confirmed")
        and (raster_meta.get("valid_until") is None or validation.parse_utc(raster_meta["valid_until"]) > as_of_dt)
        and (raster_age_min is not None and 0.0 <= raster_age_min <= pol["max_observation_age_minutes"])
    )

    cov_ok = bool(raster_usable and not small_poly_uncertain and valid_cells > 0 and valid_cov_pct >= pol["min_valid_coverage_pct"])
    exposed_above_threshold = bool(
        cov_ok
        and flood_cells >= pol["min_flood_cells"]
        and flooded_frac is not None
        and flooded_frac >= pol["min_flooded_fraction"]
    )

    # Communications & feed health evaluation (kept strictly separate!)
    comms_obs_dt = validation.optional_utc(comms_record.get("observed_at")) if comms_record else None
    comms_age_min = round((as_of_dt - comms_obs_dt).total_seconds() / 60.0, 1) if comms_obs_dt else None
    comms_expired = comms_age_min is not None and comms_age_min > pol["comms_max_age_minutes"]
    local_connectivity = (
        "unknown"
        if (not comms_record or comms_expired)
        else comms_record.get("local_connectivity", "unknown")
    )

    hb_dt = validation.optional_utc(comms_record.get("heartbeat_at")) if comms_record else None
    hb_age_min = round((as_of_dt - hb_dt).total_seconds() / 60.0, 1) if hb_dt else None
    feed_health = comms_record.get("feed_health", "unknown") if comms_record else "unknown"
    feed_healthy = bool(
        comms_record
        and feed_health == "healthy"
        and bool(comms_record.get("coverage_window_ok", True))
        and hb_age_min is not None
        and 0.0 <= hb_age_min <= pol["heartbeat_max_age_minutes"]
    )

    elapsed_since_exposure_min = (
        round((as_of_dt - exposure_started_dt).total_seconds() / 60.0, 1) if exposure_started_dt else None
    )

    # Sub-states stored independently
    exposure_state = (
        "withdrawn"
        if raster_status == "withdrawn"
        else ("exposed" if exposed_above_threshold else ("below_demo_threshold" if cov_ok else "exposure_unknown"))
    )
    known_sos_count: int | None = len(open_sos) if (len(open_sos) > 0 or feed_healthy) else None
    reporting_state = "positive_sos" if len(open_sos) > 0 else ("healthy" if feed_healthy else feed_health)
    contact_state = (
        "needs_help"
        if needs_help_team
        else ("community_confirmed" if eligible_confirmed_team else ("unverified_or_partial" if valid_team else "none"))
    )
    evac_state = (
        "conflicting"
        if conflicting_evac
        else ("complete" if full_evac else ("partial" if partial_evac else "unknown"))
    )

    threshold_checks = {
        "valid_coverage": {"passed": valid_cells > 0 and valid_cov_pct >= pol["min_valid_coverage_pct"], "value_pct": valid_cov_pct, "required_pct": pol["min_valid_coverage_pct"]},
        "flood_cells": {"passed": flood_cells >= pol["min_flood_cells"], "value": flood_cells, "required": pol["min_flood_cells"]},
        "flooded_fraction": {"passed": (flooded_frac or 0.0) >= pol["min_flooded_fraction"], "value": flooded_frac, "required": pol["min_flooded_fraction"]},
        "observation_age_min": {"passed": raster_age_min is not None and raster_age_min <= pol["max_observation_age_minutes"], "value": raster_age_min, "limit": pol["max_observation_age_minutes"]},
        "review_window_min": {"passed": elapsed_since_exposure_min is not None and elapsed_since_exposure_min >= pol["review_window_minutes"], "value": elapsed_since_exposure_min, "required": pol["review_window_minutes"]},
        "feed_heartbeat_min": {"passed": feed_healthy, "value": hb_age_min, "limit": pol["heartbeat_max_age_minutes"]},
    }

    reasons: list[str] = []
    # Ordered deterministic state decision (Rule 4)
    if open_sos or needs_help_team:
        state = "sos_received"
        if open_sos:
            reasons.append(f"{len(open_sos)} unique open SOS report(s) active in settlement.")
        if needs_help_team:
            reasons.append("Team field observation recorded verified needs_help.")
        card_text = "Active assistance request recorded. Keep in priority assistance queue regardless of flood-layer or feed changes."
        next_action = "Coordinate rescue/assistance dispatch; do not auto-close request."
    elif conflicted_sos or conflicting_evac or (eligible_confirmed_team and needs_help_team):
        state = "manual_review"
        reasons.append("Conflicting emergency, evacuation, or field records quarantined for human adjudication.")
        card_text = "Conflicting evidence detected across intake sources. Coordinator adjudication required before clearing."
        next_action = "Inspect quarantined/conflicting records and resolve manually."
    elif not raster_usable or not cov_ok:
        state = "exposure_unknown"
        if not raster_meta:
            reasons.append("No reviewed classified flood GeoTIFF uploaded for incident.")
        elif raster_status == "withdrawn":
            reasons.append("Hazard evidence withdrawn; withdrawal alone does not prove floodwaters have receded.")
        elif not raster_usable:
            reasons.append(f"Flood raster unusable (status={raster_status}, age={raster_age_min} min > {pol['max_observation_age_minutes']} min limit).")
        elif small_poly_uncertain or valid_cells == 0:
            reasons.append(f"No valid unmasked pixels inside settlement polygon (valid={valid_cells}/{total_cells}); treated as uncertain.")
        else:
            reasons.append(f"Valid raster coverage {valid_cov_pct}% is below {pol['min_valid_coverage_pct']}% policy requirement.")
        card_text = "Flood exposure cannot be verified from current imagery. Absence of usable pixels does not establish safety."
        next_action = "Request updated classified flood GeoTIFF or manual field reconnaissance."
    elif not exposed_above_threshold:
        state = "below_demo_threshold"
        reasons.append(
            f"Valid coverage is {valid_cov_pct}% ({valid_cells}/{total_cells} cells), with {flood_cells} flood cells "
            f"({round((flooded_frac or 0.0) * 100, 1)}% flooded fraction), below exercise threshold "
            f"({pol['min_flood_cells']} cells & {int(pol['min_flooded_fraction'] * 100)}%)."
        )
        prox_txt = f" Nearest flood edge is ~{proximity_m} m away (proximity indicator only)." if proximity_m is not None else ""
        card_text = f"Flood overlap is below the configured exercise trigger.{prox_txt} Below-threshold status does not confirm residents are out of danger."
        next_action = "Keep routine monitoring; watch proximity updates."
    elif pop_total is None:
        state = "manual_review"
        reasons.append("Confirmed flood overlap detected, but settlement population reference is missing (null).")
        card_text = "Flood overlap confirmed on settlement with missing population context. Human review required."
        next_action = "Verify census settlement profile and inspect on ground."
    elif full_evac:
        state = "evacuation_recorded"
        latest_evac = max(full_evac, key=lambda x: x["observed_at"])
        reasons.append(
            f"Verified community-wide evacuation recorded at {validation.format_ist(validation.parse_utc(latest_evac['observed_at']))} "
            f"(recorded count: {latest_evac.get('recorded_count') if latest_evac.get('recorded_count') is not None else 'unspecified'})."
        )
        card_text = "Community-wide evacuation verified with no subsequent SOS or conflict."
        next_action = "Retain verification timestamp; reopen review if new SOS arrives."
    elif eligible_confirmed_team:
        state = "contact_verified"
        latest_tc = max(eligible_confirmed_team, key=lambda x: x["observed_at"])
        reasons.append(
            f"Fresh community-wide welfare check confirmed by {latest_tc['team_id']} at "
            f"{validation.format_ist(validation.parse_utc(latest_tc['observed_at']))}."
        )
        card_text = "Recent community-wide field confirmation recorded. Prior history remains preserved."
        next_action = "Continue monitoring comms feed and SOS intake."
    elif not feed_healthy:
        state = "reporting_unavailable"
        reasons.append(
            f"Confirmed flood overlap ({flood_cells}/{valid_cells} valid cells), but SOS feed is {feed_health} "
            f"(heartbeat age: {hb_age_min if hb_age_min is not None else 'missing'} min). Zero reports never inferred from failure."
        )
        card_text = "SOS ingestion feed failed, incomplete, or stale while settlement overlaps flood extent. Report count is Unknown."
        next_action = "Dispatch radio/alternative contact check and restore SOS feed telemetry."
    elif elapsed_since_exposure_min is None or elapsed_since_exposure_min < pol["review_window_minutes"]:
        state = "monitoring"
        reasons.append(
            f"Flood overlap detected ({flood_cells}/{valid_cells} cells), healthy SOS feed, and {elapsed_since_exposure_min or 0:.0f} min "
            f"elapsed (< {pol['review_window_minutes']} min waiting period)."
        )
        card_text = "Exposed settlement under active monitoring window; waiting period has not yet elapsed."
        next_action = f"Reassess automatically after {pol['review_window_minutes']} minutes elapsed."
    else:
        state = "check_contact"
        reasons.append(
            f"Flood mask overlaps settlement ({flood_cells} flood / {valid_cells} valid / {total_cells} total cells), "
            f"population reference is {pop_total:,}, feed healthy for {elapsed_since_exposure_min:.0f} min (>= {pol['review_window_minutes']} min), "
            "with 0 recent SOS, no community-wide field confirmation, and no verified full evacuation."
        )
        if local_connectivity in ("outage", "limited"):
            reasons.append(f"Local connectivity is {local_connectivity}.")
        if partial_evac:
            reasons.append("Partial evacuation recorded; cannot suppress community-wide welfare check.")
        conn_note = (
            "Local connectivity is experiencing an outage. Coordinate radio or field verification through the coordinator."
            if local_connectivity == "outage"
            else f"Local connectivity is {local_connectivity}. Field verification recommended."
        )
        part_note = " Partial evacuation recorded does not clear remaining residents." if partial_evac else ""
        card_text = (
            f"Potentially overlooked community detected\n"
            f"Satellite-derived flood extent overlaps this settlement. No SOS was recorded in the last {pol['review_window_minutes']} minutes, "
            f"and no recent community-wide field confirmation is available. {conn_note}{part_note}"
        )
        next_action = "Request a welfare check (radio / field scout)"

    evac_display = (
        f"Verified complete ({full_evac[0].get('recorded_count') or 'count N/A'})"
        if full_evac
        else (f"Partial only ({partial_evac[0].get('recorded_count') or 'count N/A'})" if partial_evac else "Unknown")
    )

    meta = STATE_META[state]
    return {
        "community_id": cid,
        "name": settlement["name"],
        "population_total": pop_total,
        "population_label": f"{pop_total:,} (reference total)" if pop_total is not None else "Unknown",
        "estimated_trapped": None,  # Explicitly prohibited and always null
        "estimated_trapped_display": "Unknown",
        "evacuation_status_display": evac_display,
        "state": state,
        "state_label": meta["label"],
        "color_indicator": meta["color"],
        "queue": meta["queue"],
        "exposure_state": exposure_state,
        "reporting_state": reporting_state,
        "comms_state": local_connectivity,
        "contact_state": contact_state,
        "evacuation_state": evac_state,
        "sos_count": known_sos_count,
        "representative_point": bool(settlement.get("representative_point", False)),
        "total_cells": total_cells,
        "valid_cells": valid_cells,
        "flood_cells": flood_cells,
        "valid_coverage_pct": valid_cov_pct,
        "flooded_fraction": flooded_frac,
        "proximity_m": proximity_m,
        "raster_observation_age_min": raster_age_min,
        "elapsed_minutes": elapsed_since_exposure_min,
        "heartbeat_age_minutes": hb_age_min,
        "as_of_utc": as_of_dt.isoformat(timespec="seconds"),
        "as_of_ist": validation.format_ist(as_of_dt),
        "threshold_checks": threshold_checks,
        "reasons": reasons,
        "card_text": card_text,
        "next_action": next_action,
        "evidence_sources": {
            "flood_raster": {
                "source": raster_meta.get("source") if raster_meta else None,
                "observed_at": raster_meta.get("observed_at") if raster_meta else None,
                "observed_at_ist": validation.format_ist(raster_obs_dt),
                "review_status": raster_status,
            },
            "settlement": {
                "source": settlement.get("source"),
                "reference_year": settlement.get("reference_year"),
            },
            "sos_reports_matched": len(open_sos),
            "sos_conflicts_quarantined": len(conflicted_sos),
            "team_observations": [
                {
                    "team_id": t["team_id"],
                    "scope": t["scope"],
                    "outcome": t["outcome"],
                    "verified_status": t["verified_status"],
                    "observed_at_ist": validation.format_ist(validation.parse_utc(t["observed_at"])),
                }
                for t in valid_team
            ],
            "communications": {
                "local_connectivity": local_connectivity,
                "feed_health": feed_health,
                "heartbeat_at_ist": validation.format_ist(hb_dt),
                "observed_at_ist": validation.format_ist(comms_obs_dt),
            },
            "evacuation": {
                "status": evac_state,
                "records": [
                    {
                        "scope": e["scope"],
                        "status": e["status"],
                        "recorded_count": e.get("recorded_count"),
                        "verified": e["verified"],
                        "observed_at_ist": validation.format_ist(validation.parse_utc(e["observed_at"])),
                    }
                    for e in valid_evac
                ],
            },
        },
    }
