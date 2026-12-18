"""Cross-module Decision Inspector, Policy Registry, and Outcome Evaluation Engine."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from . import allocation, routing, store, triage

EVAL_METHOD_VERSION = "1.0.0"


def _parse_dt(val: str | datetime | None) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _percentile(vals: list[float], p: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    if len(s) == 1:
        return round(s[0], 2)
    idx = (len(s) - 1) * (p / 100.0)
    lo = math.floor(idx)
    hi = min(len(s) - 1, lo + 1)
    frac = idx - lo
    return round(s[lo] + frac * (s[hi] - s[lo]), 2)


def list_incident_policies(q, *, incident_id: str) -> dict:
    """Return active and missing operating policies with owner, version, and effective date."""
    risk_pol = q(
        "SELECT id, version_tag, name, status, approved_by, approved_at, created_at FROM risk_policies WHERE status='active' ORDER BY created_at DESC LIMIT 1",
    ).fetchone()
    sla_pol = q(
        "SELECT id, version_tag, status, approved_by, approved_at, created_at FROM triage_sla_policies WHERE status='active' ORDER BY created_at DESC LIMIT 1",
    ).fetchone()
    sup_pol = q(
        "SELECT id, version_num, name, status, approved_by, approved_at, created_at FROM allocation_policies WHERE incident_id=%s ORDER BY version_num DESC LIMIT 1",
        (incident_id,),
    ).fetchone()
    return {
        "incident_id": incident_id,
        "policies": [
            {
                "domain": "Evidence freshness & sync",
                "source": "Environment & worker config",
                "owner": "System operator",
                "version": "1.0",
                "status": "active",
                "date": None,
                "rule": f"Manifest recovery {os.getenv('DRISHTI_MANIFEST_POLL_MS', '5000')} ms; team GPS stale after 30 min (1800 s).",
            },
            {
                "domain": "GIS coverage & risk flags",
                "source": f"risk_policies ({risk_pol['id']})" if risk_pol else "Absent",
                "owner": (risk_pol["approved_by"] if risk_pol and risk_pol.get("approved_by") else "Pending authority"),
                "version": risk_pol["version_tag"] if risk_pol else None,
                "status": risk_pol["status"] if risk_pol else "Risk rating pending review",
                "date": str(risk_pol["approved_at"] or risk_pol["created_at"]) if risk_pol else None,
                "rule": "250 m grid min usable coverage ratio = 0.5; unreviewed exposures do not become confirmed damage.",
            },
            {
                "domain": "Triage SLA deadlines",
                "source": f"triage_sla_policies ({sla_pol['id']})" if sla_pol else "Absent",
                "owner": (sla_pol["approved_by"] if sla_pol and sla_pol.get("approved_by") else "Pending authority"),
                "version": sla_pol["version_tag"] if sla_pol else None,
                "status": sla_pol["status"] if sla_pol else "Manual review only (elapsed wait shown; overdue unavailable)",
                "date": str(sla_pol["approved_at"] or sla_pol["created_at"]) if sla_pol else None,
                "rule": "Danger flag triggers immediate alert; language/device/name excluded from queue sort.",
            },
            {
                "domain": "Route exclusions",
                "source": "api/routing.py deterministic graph policy",
                "owner": "Command & road engineering",
                "version": "3.0.0",
                "status": "approved",
                "date": None,
                "rule": "Bounded snap <= 500 m; expired/blocked/disputed/unverified bridges excluded before Dijkstra.",
            },
            {
                "domain": "Supply fairness objective",
                "source": f"allocation_policies ({sup_pol['id']})" if sup_pol else "Absent",
                "owner": (sup_pol["approved_by"] if sup_pol and sup_pol.get("approved_by") else "Pending authority"),
                "version": f"v{sup_pol['version_num']}" if sup_pol else None,
                "status": sup_pol["status"] if sup_pol else "Approval required before stock reservation",
                "date": str(sup_pol["approved_at"] or sup_pol["created_at"]) if sup_pol else None,
                "rule": "Lexicographic max-min basis-point coverage floor by urgency tier before expiry, distance, and waiting rotation.",
            },
        ],
    }


def inspect_decision(q, *, incident_id: str, entity_type: str, entity_id: str) -> dict | None:
    """Build a unified Decision<T> chain-of-evidence record answering the five provenance questions."""
    if entity_type == "mission":
        m = q("SELECT * FROM missions WHERE id=%s AND incident_id=%s", (entity_id, incident_id)).fetchone()
        if not m:
            return None
        links = q(
            """SELECT cr.id, cr.received_at, cr.observed_at, cr.status, cr.help_type, cr.danger_reported,
                      cr.location_mode, cr.accuracy_m, cr.version, cr.human_label, cr.review_rationale
               FROM report_links rl JOIN citizen_reports cr ON cr.id=rl.report_id
               WHERE rl.mission_id=%s""",
            (entity_id,),
        ).fetchall()
        reqs = q("SELECT * FROM mission_requirements WHERE mission_id=%s", (entity_id,)).fetchall()
        asg = q("SELECT * FROM assignments WHERE mission_id=%s ORDER BY assigned_at DESC LIMIT 1", (entity_id,)).fetchone()
        rv = q("SELECT * FROM route_versions WHERE id=%s", (m["active_route_id"],)).fetchone() if m.get("active_route_id") else None

        sources = [
            {
                "id": l["id"],
                "revision": int(l["version"]),
                "observedAt": str(l["observed_at"]) if l.get("observed_at") else None,
                "receivedAt": str(l["received_at"]),
                "expiresAt": None,
            }
            for l in links
        ]
        missing = [f"Requirement pending: {r['check_key']} ({r['status']})" for r in reqs if r["status"] != "confirmed"]
        if m.get("verified_headcount") is None:
            missing.append("Verified headcount unknown (self-reported only or omitted)")
        if not rv:
            missing.append("No active verified route version bound")

        inv_triggers = [f"Closure or flood observation on edge {r['edge_id']}" for r in reqs if r.get("edge_id")]
        if rv:
            for eid in json.loads(rv["edge_ids_json"] or "[]"):
                inv_triggers.append(f"Road observation change on route edge {eid}")
            if rv.get("expires_at"):
                inv_triggers.append(f"Route version {rv['id']} expires at {rv['expires_at']}")

        state_map = {"pending_checks": "pending_review", "ready": "pending_review", "approved": "approved", "assigned": "approved", "in_progress": "approved", "held": "held", "completed": "approved", "cancelled": "superseded"}
        decision = {
            "id": m["id"],
            "incidentId": incident_id,
            "revision": int(m["version"]),
            "computedAt": str(m["updated_at"]),
            "state": state_map.get(m["status"], "pending_review"),
            "policyVersion": m.get("urgency"),
            "validUntil": str(rv["expires_at"]) if rv and rv.get("expires_at") else None,
            "approvalId": m.get("approved_by"),
            "findings": {
                "missionTitle": {"value": m["title"], "unit": None, "evidenceClass": "human_confirmed" if m.get("approved_at") else "proposed", "sources": sources, "methodVersion": EVAL_METHOD_VERSION, "reasons": [m.get("rationale") or "Dispatch review"], "missing": missing},
                "verifiedHeadcount": {"value": m.get("verified_headcount"), "unit": "people", "evidenceClass": "human_confirmed" if m.get("verified_headcount") is not None else "reported", "sources": sources, "methodVersion": EVAL_METHOD_VERSION, "reasons": [], "missing": ["Verified count pending"] if m.get("verified_headcount") is None else []},
            },
        }
        return {
            "decision": decision,
            "answers": {
                "what_was_observed": [f"Report {l['id']}: help_type={l['help_type']}, danger={bool(l['danger_reported'])}, loc={l['location_mode']}" for l in links] or ["Direct mission created by authorized officer"],
                "what_system_calculated": [f"Mission status={m['status']}, urgency={m['urgency']}", f"Route distance={rv['distance_m']} m ({rv['status']})" if rv else "No route computed yet"],
                "what_remains_unknown": missing or ["All mission checks confirmed"],
                "who_approved_it": f"Approved by {m['approved_by']} at {m['approved_at']} (rationale: {m.get('rationale')})" if m.get("approved_by") else "Not yet approved by dispatcher",
                "what_change_would_invalidate_it": inv_triggers or ["Any new hazard intersection or road closure in incident area"],
            },
            "assignment": dict(asg) if asg else None,
        }

    if entity_type == "assessment":
        a = q("SELECT * FROM assessments WHERE id=%s AND incident_id=%s", (entity_id, incident_id)).fetchone()
        if not a:
            return None
        inp = json.loads(a["input_ids_json"] or "{}")
        miss = json.loads(a["missing_inputs_json"] or "[]")
        hist = json.loads(a["reviewer_history_json"] or "[]")
        dec = {
            "id": a["id"],
            "incidentId": incident_id,
            "revision": int(a["revision"]),
            "computedAt": str(a["computed_at"] or a["created_at"]),
            "state": "approved" if a["status"] == "published" else "pending_review",
            "policyVersion": a.get("policy_id"),
            "validUntil": None,
            "approvalId": hist[-1]["actor_user_id"] if hist else a.get("created_by"),
            "findings": {
                "newWaterKm2": {"value": a["new_water_km2"], "unit": "km2", "evidenceClass": a["classification"], "sources": [], "methodVersion": a["method_version"], "reasons": json.loads(a["reasons_json"] or "[]"), "missing": miss},
                "coveragePct": {"value": a["coverage_pct"], "unit": "percent", "evidenceClass": "measured", "sources": [], "methodVersion": a["method_version"], "reasons": [], "missing": miss},
            },
        }
        return {
            "decision": dec,
            "answers": {
                "what_was_observed": [f"Inputs: {inp}", f"Window: {a['time_start']} to {a['time_end']}"],
                "what_system_calculated": [f"Comparable covered={a['covered_km2']} km2, unknown={a['unknown_km2']} km2, newly_wet={a['new_water_km2']} km2 ({a['new_water_pct_of_valid']}%)"],
                "what_remains_unknown": miss or ["Full coverage observed inside selected window"],
                "who_approved_it": f"History: {hist}" if hist else f"Computed by {a.get('created_by')}",
                "what_change_would_invalidate_it": ["New reviewed hazard polygon, updated satellite pair, or field inspection revision within window"],
            },
        }

    if entity_type == "allocation":
        r = q("SELECT * FROM allocation_runs WHERE id=%s AND incident_id=%s", (entity_id, incident_id)).fetchone()
        if not r:
            return None
        shortfalls = json.loads(r["shortfalls_json"] or "[]")
        blockers = json.loads(r["blockers_json"] or "[]")
        inps = json.loads(r["input_ids_json"] or "{}")
        dec = {
            "id": r["id"],
            "incidentId": incident_id,
            "revision": int(r["revision"]),
            "computedAt": str(r["computed_at"]),
            "state": "approved" if r["status"] == "approved" else ("held" if r["status"] == "invalidated" else "pending_review"),
            "policyVersion": f"v{r['policy_version']}" if r.get("policy_version") else None,
            "validUntil": str(r["valid_until"]) if r.get("valid_until") else None,
            "approvalId": r.get("reviewed_by"),
            "findings": {
                "solverStatus": {"value": r["solver_status"], "unit": None, "evidenceClass": "proposed", "sources": [], "methodVersion": r["method_version"], "reasons": [r["classification"]], "missing": [b.get("reason", "") for b in blockers]},
            },
        }
        return {
            "decision": dec,
            "answers": {
                "what_was_observed": [f"Inventory lots={len(inps.get('inventory_ids', []))}, requests={len(inps.get('request_ids', []))}, vehicles={len(inps.get('vehicle_ids', []))}"],
                "what_system_calculated": [f"Solver={r['solver_version']}, status={r['solver_status']} (partial={bool(r['is_partial'])}), solve_ms={r['solve_ms']}"],
                "what_remains_unknown": [f"{s['site_name']} {s['item_name']}: unmet {s['unmet_after_proposal']} {s['unit']} ({s['blocker']})" for s in shortfalls] or ["Zero remaining shortfalls in proposal"],
                "who_approved_it": f"Reviewed by {r['reviewed_by']} at {r['reviewed_at']} ({r.get('review_notes')})" if r.get("reviewed_by") else "Awaiting operator reservation approval",
                "what_change_would_invalidate_it": [f"Version change on inputs {r['input_versions_json']}", "Active road closure on proposed trip edge", f"Proposal validity expires at {r.get('valid_until')}"],
            },
        }
    return None


def compute_cross_module_evaluation(q, *, incident_id: str, cutoff_dt: datetime | None = None) -> dict:
    """Compute cross-module coordination, response, operational impact, fairness, and reliability metrics."""
    now_dt = cutoff_dt or store.utcnow()
    cutoff_iso = now_dt.isoformat(timespec="seconds")

    reports = [dict(r) for r in q("SELECT * FROM citizen_reports WHERE incident_id=%s", (incident_id,)).fetchall()]
    links = [dict(r) for r in q("SELECT * FROM report_links WHERE incident_id=%s", (incident_id,)).fetchall()]
    missions = [dict(r) for r in q("SELECT * FROM missions WHERE incident_id=%s", (incident_id,)).fetchall()]
    assignments = [dict(r) for r in q("SELECT * FROM assignments WHERE incident_id=%s", (incident_id,)).fetchall()]
    routes = [dict(r) for r in q("SELECT * FROM route_versions WHERE incident_id=%s", (incident_id,)).fetchall()]
    reqs = [dict(r) for r in q("SELECT * FROM resource_requests WHERE incident_id=%s", (incident_id,)).fetchall()]
    reservations = [dict(r) for r in q("SELECT * FROM reservations WHERE incident_id=%s", (incident_id,)).fetchall()]
    shipments = [dict(r) for r in q("SELECT * FROM shipments WHERE incident_id=%s", (incident_id,)).fetchall()]
    invs = [dict(r) for r in q("SELECT i.* FROM inventories i JOIN depots d ON d.id=i.depot_id WHERE d.incident_id=%s", (incident_id,)).fetchall()]
    audits = [dict(r) for r in q("SELECT * FROM audit_logs WHERE incident_id=%s", (incident_id,)).fetchall()]
    analyses = [dict(r) for r in q("SELECT timings_json, completed_at FROM water_analyses WHERE status='completed'").fetchall()]
    ledger = [dict(r) for r in q("SELECT * FROM supply_ledger WHERE incident_id=%s", (incident_id,)).fetchall()]

    # 1. Better coordination
    active_by_mission: dict[str, int] = {}
    for a in assignments:
        if a["status"] in ("pending_ack", "accepted"):
            active_by_mission[a["mission_id"]] = active_by_mission.get(a["mission_id"], 0) + 1
    missions_with_assign = len({a["mission_id"] for a in assignments})
    dup_assign_missions = sum(1 for c in active_by_mission.values() if c > 1)
    dup_assign_rate = round(dup_assign_missions / missions_with_assign, 4) if missions_with_assign > 0 else "Insufficient data"

    unacked_handoffs = sum(1 for a in assignments if a["status"] == "pending_ack")
    ownership_gaps = sum(1 for m in missions if m["status"] in ("ready", "approved", "held") and m["id"] not in active_by_mission)
    stale_rejected = sum(1 for au in audits if "stale" in str(au.get("action") or "").lower() or "conflict" in str(au.get("rationale") or "").lower())
    hold_latencies = [float(r["closure_to_hold_ms"]) for r in routes if r.get("closure_to_hold_ms") is not None]

    # 2. Faster response
    links_by_m: dict[str, list[str]] = {}
    for l in links:
        if l.get("mission_id"):
            links_by_m.setdefault(l["mission_id"], []).append(l["report_id"])
    rep_map = {r["id"]: r for r in reports}

    r2arrival: list[float] = []
    r2ack: list[float] = []
    rev2accept: list[float] = []
    unresolved_waits: list[float] = []
    arrived_count = 0

    for r in reports:
        rec_dt = _parse_dt(r.get("waiting_started_at") or r.get("received_at"))
        ack_dt = _parse_dt(r.get("acknowledged_at"))
        if rec_dt and ack_dt:
            r2ack.append(max(0.0, (ack_dt - rec_dt).total_seconds()))
        if r["status"] in ("unreviewed", "in_review", "delayed") and rec_dt:
            unresolved_waits.append(max(0.0, (now_dt - rec_dt).total_seconds()))

    assigns_by_m: dict[str, list[dict]] = {}
    for a in assignments:
        assigns_by_m.setdefault(a["mission_id"], []).append(a)

    for m in missions:
        linked_recs = [_parse_dt(rep_map[rid].get("received_at")) for rid in links_by_m.get(m["id"], []) if rid in rep_map]
        linked_recs = [d for d in linked_recs if d is not None]
        earliest_rec = min(linked_recs) if linked_recs else _parse_dt(m["created_at"])
        m_asgs = assigns_by_m.get(m["id"], [])
        arr_dts = [_parse_dt(a.get("arrived_at")) for a in m_asgs if a.get("arrived_at")]
        arr_dts = [d for d in arr_dts if d is not None]
        if arr_dts:
            arrived_count += 1
            if earliest_rec:
                r2arrival.append(max(0.0, (min(arr_dts) - earliest_rec).total_seconds()))
        acc_dts = [_parse_dt(a.get("acknowledged_at")) for a in m_asgs if a.get("acknowledged_at")]
        acc_dts = [d for d in acc_dts if d is not None]
        app_dt = _parse_dt(m.get("approved_at"))
        if app_dt and acc_dts:
            rev2accept.append(max(0.0, (min(acc_dts) - app_dt).total_seconds()))

    # 3. Reduced impact (operational proxies)
    inv_rids = {r["id"] for r in routes if r["status"] == "invalidated"}
    today = now_dt.date()
    lot_bals = {i["id"]: allocation.compute_lot_balances(i, today=today) for i in invs}
    req_bals = {r["id"]: allocation.compute_request_balances(r, reservations=reservations, shipments=shipments, invalidated_route_ids=inv_rids) for r in reqs}

    unmet_unit_hours: dict[str, float] = {}
    due_approved = 0
    due_ontime_deliv = 0
    missing_due_count = 0
    for r in reqs:
        if r.get("duplicate_of_request_id") or not req_bals[r["id"]]["approved_qty"]:
            continue
        rb = req_bals[r["id"]]
        rem = int(rb["remaining_need"] or 0)
        w_dt = _parse_dt(r.get("waiting_since") or r["created_at"]) or now_dt
        hrs = max(0.0, (now_dt - w_dt).total_seconds() / 3600.0)
        unmet_unit_hours[r["item_name"]] = round(unmet_unit_hours.get(r["item_name"], 0.0) + rem * hrs, 2)
        if r.get("due_at"):
            due_approved += int(rb["approved_qty"])
            # Count confirmed delivered up to due_at
            due_dt = _parse_dt(r["due_at"])
            deliv_in_time = 0
            for sh in shipments:
                if sh["request_id"] == r["id"] and sh["delivered_qty"] > 0:
                    up_dt = _parse_dt(sh["updated_at"])
                    if due_dt is None or (up_dt and up_dt <= due_dt):
                        deliv_in_time += int(sh["delivered_qty"])
            due_ontime_deliv += min(int(rb["approved_qty"]), deliv_in_time)
        else:
            missing_due_count += 1

    ontime_fill_rate_pct = round(100.0 * due_ontime_deliv / due_approved, 2) if due_approved > 0 else "Insufficient data"
    verified_losses = sum(int(l["quantity_delta_base"] or 0) for l in ledger if l["event_type"] == "loss")

    # 4. Fairness + privacy-safe language breakdown
    triage_q_metrics = triage.compute_triage_metrics(q, incident_id=incident_id)
    sup_groups: dict[tuple, dict] = {}
    for r in reqs:
        if r.get("duplicate_of_request_id") or not req_bals[r["id"]]["approved_qty"]:
            continue
        sk = r.get("site_id") or r["site_name"].strip().lower()
        gk = (r["urgency"], sk, r["item_name"].lower(), r["unit"].lower())
        g = sup_groups.setdefault(gk, {"approved": 0, "delivered": 0, "committed": 0, "blocked": r["status"] == "blocked"})
        rb = req_bals[r["id"]]
        g["approved"] += int(rb["approved_qty"])
        g["delivered"] += int(rb["delivered_units"])
        g["committed"] += int(rb["committed_units"])
        if r["status"] != "blocked":
            g["blocked"] = False

    all_rates = [round(100.0 * g["delivered"] / g["approved"], 2) for g in sup_groups.values() if g["approved"] > 0]
    elig_rates = [round(100.0 * g["delivered"] / g["approved"], 2) for g in sup_groups.values() if g["approved"] > 0 and not g["blocked"]]

    # 5. Technical reliability
    tile_ms = []
    for a in analyses:
        tj = json.loads(a.get("timings_json") or "{}")
        if tj.get("total_ms") is not None:
            tile_ms.append(float(tj["total_ms"]))
    outbox_cnt = int(q("SELECT COUNT(*) AS c FROM outbox_events").fetchone()["c"])
    worker_err_cnt = int(q("SELECT COUNT(*) AS c FROM worker_jobs WHERE status='failed'").fetchone()["c"])

    return {
        "cohort": {
            "incident_id": incident_id,
            "cutoff_utc": cutoff_iso,
            "reports_count": len(reports),
            "missions_count": len(missions),
            "requests_count": len(reqs),
            "shipments_count": len(shipments),
            "missing_due_targets_count": missing_due_count,
            "clock_quality": "UTC synchronized server receipt vs optional client/field timestamps",
        },
        "better_coordination": {
            "duplicate_assignment_rate": dup_assign_rate,
            "missions_with_assignments": missions_with_assign,
            "unacknowledged_handoffs": unacked_handoffs,
            "ownership_gaps": ownership_gaps,
            "stale_decisions_rejected": stale_rejected,
            "closure_to_hold_ms_p50": _percentile(hold_latencies, 50.0) if hold_latencies else "Insufficient data",
            "closure_to_hold_ms_p95": _percentile(hold_latencies, 95.0) if hold_latencies else "Insufficient data",
        },
        "faster_response": {
            "receipt_to_arrival_median_s": _percentile(r2arrival, 50.0) if r2arrival else "Insufficient data",
            "receipt_to_arrival_p90_s": _percentile(r2arrival, 90.0) if r2arrival else "Insufficient data",
            "arrived_missions_count": arrived_count,
            "eligible_missions_count": len(missions),
            "unresolved_cases_count": len(unresolved_waits),
            "unresolved_max_wait_s": round(max(unresolved_waits), 2) if unresolved_waits else 0.0,
            "receipt_to_first_ack_median_s": _percentile(r2ack, 50.0) if r2ack else "Insufficient data",
            "review_to_team_accept_median_s": _percentile(rev2accept, 50.0) if rev2accept else "Insufficient data",
        },
        "reduced_impact": {
            "on_time_fill_rate_pct": ontime_fill_rate_pct,
            "due_approved_units": due_approved,
            "unmet_unit_hours_by_item": unmet_unit_hours,
            "sites_cut_off": sum(1 for r in reqs if r["status"] == "blocked"),
            "unserved_urgent_requests": sum(1 for r in reqs if r["urgency"] in ("critical", "high") and (req_bals[r["id"]]["remaining_need"] or 0) > 0),
            "verified_losses_units": verified_losses,
        },
        "fairness": {
            "eligible_site_fill_rate_min_pp": min(elig_rates) if elig_rates else "Insufficient data",
            "eligible_site_fill_rate_gap_pp": round(max(elig_rates) - min(elig_rates), 2) if elig_rates else "Insufficient data",
            "all_site_fill_rate_min_pp": min(all_rates) if all_rates else "Insufficient data",
            "all_site_fill_rate_gap_pp": round(max(all_rates) - min(all_rates), 2) if all_rates else "Insufficient data",
            "language_parity": triage_q_metrics["by_language_parity"],
        },
        "technical_reliability": {
            "outbox_events_committed": outbox_cnt,
            "tile_analysis_p50_ms": _percentile(tile_ms, 50.0) if tile_ms else "Insufficient data",
            "tile_analysis_p95_ms": _percentile(tile_ms, 95.0) if tile_ms else "Insufficient data",
            "worker_failures": worker_err_cnt,
            "five_second_poll_disclaimer": "Dashboard 5,000 ms manifest check detects DB changes only; it never fetches new satellite imagery.",
        },
    }


def compare_against_shadow_baseline(q, *, incident_id: str, actor_id: str) -> dict:
    """Compare OR-Tools equity allocation in read-only shadow mode against waiting-order FCFS baseline."""
    now_dt = store.utcnow()
    eval_metrics = compute_cross_module_evaluation(q, incident_id=incident_id, cutoff_dt=now_dt)

    # Read-only shadow solve (actor_id=None -> does NOT mutate allocation_runs or inventories)
    shadow = allocation.allocate_incident_requests(
        q,
        incident_id=incident_id,
        allow_unapproved_preview=True,
        actor_id=None,
    )
    if shadow.get("ok") is False:
        shadow_valid = False
        cand_floor = None
        base_floor = None
        paired_diffs = {"note": shadow.get("reason"), "comparable": False}
        cand_summary = {"solver_status": "UNAVAILABLE"}
        base_summary = {"baseline_name": "waiting_order_fcfs", "lowest_eligible_coverage_bp": None}
    else:
        shadow_valid = True
        cand_floor = shadow["metrics"]["eligible_site_metrics"]["lowest_coverage_bp"]
        base_floor = shadow["baseline_comparison"]["lowest_eligible_coverage_bp"]
        floor_gain_pp = (
            round((cand_floor - base_floor) / 100.0, 2)
            if (cand_floor is not None and base_floor is not None)
            else "Insufficient data"
        )
        cand_gap = shadow["metrics"]["eligible_site_metrics"]["coverage_gap_bp"]
        paired_diffs = {
            "comparable": cand_floor is not None and base_floor is not None,
            "lowest_eligible_coverage_diff_pp": floor_gain_pp,
            "candidate_coverage_gap_pp": round(cand_gap / 100.0, 2) if cand_gap is not None else "Insufficient data",
            "candidate_baseline_fill_pct": shadow["baseline_comparison"]["total_projected_fill_pct"],
            "outcome_disclaimer": "Planning behavior comparison only; real arrival or lives-saved outcomes require field observation.",
        }
        cand_summary = {
            "solver_status": shadow["solver_status"],
            "is_partial": shadow["is_partial"],
            "lowest_eligible_coverage_bp": cand_floor,
            "eligible_coverage_gap_bp": cand_gap,
        }
        base_summary = shadow["baseline_comparison"]

    eid = store.new_id("evr")
    now_iso = now_dt.isoformat(timespec="seconds")
    q(
        """INSERT INTO evaluation_runs
           (id, incident_id, tab_mode, cutoff_at, cohort_json, metrics_json, baseline_metrics_json, paired_diffs_json, created_by, created_at)
           VALUES (%s,%s,'shadow_baseline',%s,%s,%s,%s,%s,%s,%s)""",
        (
            eid,
            incident_id,
            now_iso,
            json.dumps(eval_metrics["cohort"]),
            json.dumps({"evaluation": eval_metrics, "candidate_planner": cand_summary}),
            json.dumps(base_summary),
            json.dumps(paired_diffs),
            actor_id,
            now_iso,
        ),
    )
    return {
        "evaluation_run_id": eid,
        "tab_mode": "shadow_baseline",
        "shadow_available": shadow_valid,
        "evaluation_metrics": eval_metrics,
        "candidate_planner": cand_summary,
        "baseline_planner": base_summary,
        "paired_differences": paired_diffs,
    }
