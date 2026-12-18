"""Fair, explainable rescue request triage, grouping, prioritization, and queue metrics.

Clinical triage remains with trained professionals; this module strictly handles
operational request ordering, evidence status, and human-approved escalations.
Identity, language, device, channel, writing style, duplicate calls, and group size
never enter sorting before the neutral ID tie-break.
"""

from datetime import datetime, timezone
import json
import statistics
from . import logic, store

PRIORITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1}


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    s = str(ts).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def neutral_unassessed_sort_key(item: dict) -> tuple:
    """Invariance-safe sort key: excludes language, device, channel, name, and headcount."""
    return (
        0 if item["attention_required"]["flag"] else 1,
        0 if item["is_overdue"] else 1,
        str(item["waiting_started_at"]),
    )


def unassessed_sort_key(item: dict) -> tuple:
    return (*neutral_unassessed_sort_key(item), str(item["id"]))


def neutral_reviewed_sort_key(item: dict) -> tuple:
    rank = PRIORITY_RANK.get(item["confirmed_rescue_priority"].get("priority") or "", 0)
    deadline = item["confirmed_rescue_priority"].get("next_review_at") or "9999-12-31T23:59:59+00:00"
    return (
        -rank,
        str(deadline),
        str(item["waiting_started_at"]),
    )


def reviewed_sort_key(item: dict) -> tuple:
    return (*neutral_reviewed_sort_key(item), str(item["id"]))


def explain_queue_reason(row: dict, *, is_overdue: bool, has_missing_deadline: bool) -> list[str]:
    """Build exact stored-fact explanations; never invent reasons from unsupported fields."""
    reasons = []
    if row.get("danger_reported"):
        reasons.append("Immediate danger reported.")
    if row.get("location_mode") in ("unknown", "landmark") or row.get("latitude") is None:
        reasons.append("Location requires confirmation.")
    if row.get("headcount") is None:
        reasons.append("Headcount unknown.")
    if row.get("second_review_required"):
        reasons.append("Downgrade awaits second authorized review.")
    if is_overdue:
        reasons.append("Approved review deadline exceeded.")
    elif has_missing_deadline and row.get("confirmed_priority"):
        reasons.append("Next-review deadline missing; retained without penalty.")
    if row.get("source_language") and row.get("source_language") not in ("en", "unknown"):
        reasons.append("Original language preserved; verify any translation before relying on it.")
    if int(row.get("reopened_count") or 0) > 0:
        reasons.append("Reopened case preserving original waiting history.")
    return reasons


def _active_sla_policy(q) -> dict | None:
    return q("SELECT * FROM triage_sla_policies WHERE status='active' ORDER BY approved_at DESC LIMIT 1").fetchone()


def _decorate_report_row(
    row: dict,
    *,
    now_dt: datetime,
    sla_policy: dict | None,
    group_by_rep: dict[str, dict],
    mission_by_rep: dict[str, dict],
    reqs_by_mission: dict[str, list[dict]],
    needs_by_rep: dict[str, list[dict]],
) -> dict:
    wait_iso = str(row.get("waiting_started_at") or row["received_at"])
    wait_dt = _parse_iso(wait_iso) or now_dt
    wait_seconds = max(0, int((now_dt - wait_dt).total_seconds()))

    overdue_status = "Overdue status unavailable"
    is_overdue = False
    if sla_policy:
        ack_map = json.loads(sla_policy["ack_minutes_json"] or "{}")
        rev_map = json.loads(sla_policy["review_minutes_json"] or "{}")
        band = row.get("confirmed_priority") or ("critical" if row.get("danger_reported") else "medium")
        limit_min = rev_map.get(band) or ack_map.get(band)
        if limit_min is not None:
            overdue_status = "Overdue" if wait_seconds > int(limit_min) * 60 else "Within SLA window"
            is_overdue = wait_seconds > int(limit_min) * 60
        else:
            overdue_status = "No band threshold in active policy"

    grp = group_by_rep.get(row["id"])
    linked_mission = mission_by_rep.get(row["id"])
    missing_info = []
    if row.get("location_mode") in ("unknown", "landmark") or row.get("latitude") is None:
        missing_info.append("location_confirmation")
    if row.get("headcount") is None:
        missing_info.append("headcount_unknown")
    if not row.get("contact_pref"):
        missing_info.append("contact_missing")
    if not row.get("observed_at") and not row.get("onset_at"):
        missing_info.append("onset_time_unknown")

    evidence_state = "reported"
    if grp and grp["member_count"] > 1:
        evidence_state = "corroborated"
    if row.get("second_review_required"):
        evidence_state = "conflicting"
    elif row.get("reviewed_at") and not missing_info:
        evidence_state = "verified"

    mission_reqs = reqs_by_mission.get(linked_mission["id"], []) if linked_mission else []
    missing_checks = [r["check_key"] for r in mission_reqs if r["status"] != "confirmed"]
    if not linked_mission:
        feasibility_status = "unlinked"
    elif linked_mission["status"] == "held":
        feasibility_status = "held_blocked"
    elif missing_checks:
        feasibility_status = "missing_verification"
    else:
        feasibility_status = linked_mission["status"]

    has_missing_deadline = not bool(row.get("next_review_at"))
    reasons = explain_queue_reason(row, is_overdue=is_overdue, has_missing_deadline=has_missing_deadline)

    attention_flag = bool(row.get("danger_reported")) or bool(row.get("escalated_owner_id"))
    attention_reason = (
        "Self-reported immediate danger (cannot be cleared by model output)"
        if row.get("danger_reported")
        else ("Escalated by reviewer" if row.get("escalated_owner_id") else "Standard review")
    )

    item = {
        "id": row["id"],
        "incident_id": row.get("incident_id"),
        "help_type": row["help_type"],
        "additional_needs": json.loads(row.get("additional_needs_json") or "[]"),
        "needs_records": needs_by_rep.get(row["id"], []),
        "message": row["message"],
        "translated_text": row.get("translated_text"),
        "translation_source": row.get("translation_source"),
        "source_language": row.get("source_language") or "unknown",
        "submission_channel": row.get("submission_channel") or "web",
        "accessibility_support": row.get("accessibility_support"),
        "headcount": row.get("headcount"),
        "danger_reported": bool(row.get("danger_reported")),
        "contact_pref": row.get("contact_pref"),
        "location_mode": row["location_mode"],
        "landmark": row.get("landmark"),
        "latitude": row.get("latitude"),
        "longitude": row.get("longitude"),
        "accuracy_m": row.get("accuracy_m"),
        "onset_at": str(row["onset_at"]) if row.get("onset_at") else None,
        "onset_confidence": row.get("onset_confidence") or "unknown",
        "status": row["status"],
        "received_at": str(row["received_at"]),
        "waiting_started_at": wait_iso,
        "waiting_seconds": wait_seconds,
        "acknowledged_at": str(row["acknowledged_at"]) if row.get("acknowledged_at") else None,
        "acknowledged_by": row.get("acknowledged_by"),
        "reopened_count": int(row.get("reopened_count") or 0),
        "is_overdue": is_overdue,
        "overdue_status": overdue_status,
        "ai_label": row.get("ai_label"),
        "ai_confidence": row.get("ai_confidence"),
        "ai_reason": row.get("ai_reason"),
        "ai_model_version": row.get("ai_model_version"),
        "version": int(row["version"]),
        "group": grp,
        "queue_reason": " ".join(reasons) if reasons else "Awaiting operational review.",
        "attention_required": {
            "flag": attention_flag,
            "reason": attention_reason,
            "acknowledged": bool(row.get("acknowledged_at")),
            "escalated_owner_id": row.get("escalated_owner_id"),
        },
        "confirmed_rescue_priority": {
            "priority": row.get("confirmed_priority"),
            "label": row["confirmed_priority"].upper() if row.get("confirmed_priority") else "Pending human assessment",
            "reason": row.get("priority_reason"),
            "assessor_id": row.get("priority_assessor_id"),
            "reviewed_at": str(row["priority_reviewed_at"]) if row.get("priority_reviewed_at") else None,
            "next_review_at": str(row["next_review_at"]) if row.get("next_review_at") else None,
            "second_review_required": bool(row.get("second_review_required")),
        },
        "evidence_status": {
            "state": evidence_state,
            "missing_info": missing_info,
            "corroborating_count": grp["member_count"] if grp else 1,
            "classification": "human_confirmed" if row.get("reviewed_at") else "reported",
        },
        "operational_feasibility": {
            "status": feasibility_status,
            "mission_id": linked_mission["id"] if linked_mission else None,
            "mission_status": linked_mission["status"] if linked_mission else None,
            "missing_checks": missing_checks,
            "escalated_owner_id": row.get("escalated_owner_id"),
        },
    }
    return item


def build_incident_queue(
    q,
    *,
    incident_id: str | None = None,
    include_unassigned: bool = True,
    limit: int = 50,
    unassessed_cursor: str | None = None,
    reviewed_cursor: str | None = None,
) -> dict:
    """Build keyset-paginated unassessed and reviewed queues with global counts and zero starvation."""
    now_dt = store.utcnow()
    sla = _active_sla_policy(q)

    if incident_id and include_unassigned:
        rows = q(
            "SELECT * FROM citizen_reports WHERE (incident_id=%s OR incident_id IS NULL) AND status <> 'archived'",
            (incident_id,),
        ).fetchall()
    elif incident_id:
        rows = q(
            "SELECT * FROM citizen_reports WHERE incident_id=%s AND status <> 'archived'",
            (incident_id,),
        ).fetchall()
    else:
        rows = q("SELECT * FROM citizen_reports WHERE status <> 'archived'").fetchall()

    # Load group memberships, report needs, and mission links
    groups = q("SELECT * FROM report_groups").fetchall()
    members = q("SELECT * FROM report_group_members WHERE link_status='confirmed'").fetchall()
    grp_map = {g["id"]: dict(g) for g in groups}
    members_by_grp: dict[str, list[str]] = {}
    for m in members:
        members_by_grp.setdefault(m["group_id"], []).append(m["report_id"])
    group_by_rep: dict[str, dict] = {}
    for m in members:
        g = grp_map.get(m["group_id"])
        if g:
            group_by_rep[m["report_id"]] = {
                "group_id": g["id"],
                "title": g["title"],
                "primary_report_id": g["primary_report_id"],
                "verified_headcount": g["verified_headcount"],
                "earliest_credible_at": str(g["earliest_credible_at"]),
                "strongest_danger_reported": bool(g["strongest_danger_reported"]),
                "member_count": len(members_by_grp.get(g["id"], [])),
                "member_report_ids": members_by_grp.get(g["id"], []),
            }

    links = q(
        """SELECT rl.report_id, m.* FROM report_links rl
           JOIN missions m ON m.id = rl.mission_id
           ORDER BY rl.created_at DESC"""
    ).fetchall()
    mission_by_rep: dict[str, dict] = {}
    for lk in links:
        if lk["report_id"] not in mission_by_rep:
            mission_by_rep[lk["report_id"]] = dict(lk)

    reqs_by_mission: dict[str, list[dict]] = {}
    if mission_by_rep:
        for req in q("SELECT * FROM mission_requirements").fetchall():
            reqs_by_mission.setdefault(req["mission_id"], []).append(dict(req))

    needs_by_rep: dict[str, list[dict]] = {}
    for nr in q("SELECT * FROM report_needs").fetchall():
        needs_by_rep.setdefault(nr["report_id"], []).append(dict(nr))

    decorated = [
        _decorate_report_row(
            dict(r),
            now_dt=now_dt,
            sla_policy=sla,
            group_by_rep=group_by_rep,
            mission_by_rep=mission_by_rep,
            reqs_by_mission=reqs_by_mission,
            needs_by_rep=needs_by_rep,
        )
        for r in rows
    ]

    # Attach duplicate suggestions deterministically
    for it in decorated:
        it["duplicate_suggestions"] = logic.find_duplicate_candidates(it, decorated)

    immediate_alerts = sorted(
        [it for it in decorated if it["attention_required"]["flag"] and it["status"] != "resolved"],
        key=unassessed_sort_key,
    )
    unassessed_all = sorted(
        [
            it
            for it in decorated
            if it["confirmed_rescue_priority"]["priority"] is None and it["status"] in ("received", "reviewed")
        ],
        key=unassessed_sort_key,
    )
    reviewed_all = sorted(
        [
            it
            for it in decorated
            if it["confirmed_rescue_priority"]["priority"] is not None or it["status"] in ("linked", "resolved")
        ],
        key=reviewed_sort_key,
    )

    def _paginate(items: list[dict], key_fn, cursor_str: str | None):
        for it in items:
            it["neutral_sort_key"] = list(key_fn(it)[:-1])
        start_idx = 0
        if cursor_str:
            for idx, it in enumerate(items):
                if it["id"] == cursor_str:
                    start_idx = idx + 1
                    break
        page = items[start_idx : start_idx + max(1, limit)]
        next_cur = page[-1]["id"] if (start_idx + len(page)) < len(items) and page else None
        return page, next_cur

    unassessed_page, next_unassessed = _paginate(unassessed_all, unassessed_sort_key, unassessed_cursor)
    reviewed_page, next_reviewed = _paginate(reviewed_all, reviewed_sort_key, reviewed_cursor)

    counts = {
        "total_unresolved": sum(1 for it in decorated if it["status"] != "resolved"),
        "unassessed_count": len(unassessed_all),
        "reviewed_count": len(reviewed_all),
        "immediate_alert_count": len(immediate_alerts),
        "awaiting_contact_count": sum(1 for it in decorated if it["status"] != "resolved" and not it["acknowledged_at"]),
        "unlocated_count": sum(1 for it in decorated if it["status"] != "resolved" and (it["latitude"] is None or it["location_mode"] == "unknown")),
        "overdue_count": sum(1 for it in decorated if it["is_overdue"] and it["status"] != "resolved"),
        "held_count": sum(1 for it in decorated if it["operational_feasibility"]["status"] == "held_blocked"),
    }

    return {
        "incident_id": incident_id,
        "sla_policy_id": sla["id"] if sla else None,
        "sla_policy_version": f"{sla['name']}:{sla['version_tag']}" if sla else None,
        "counts": counts,
        "immediate_alerts": immediate_alerts,
        "unassessed": {"items": unassessed_page, "next_cursor": next_unassessed, "total": len(unassessed_all)},
        "reviewed": {"items": reviewed_page, "next_cursor": next_reviewed, "total": len(reviewed_all)},
    }


def _record_report_revision(
    q,
    *,
    report_id: str,
    incident_id: str | None,
    rev_num: int,
    change_type: str,
    prev: dict,
    nxt: dict,
    rationale: str,
    user: dict,
):
    q(
        """INSERT INTO report_revisions
           (id, report_id, incident_id, revision_num, change_type, previous_json, next_json, rationale, actor_user_id, actor_role, created_at)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            store.new_id("rrev"),
            report_id,
            incident_id,
            rev_num,
            change_type,
            json.dumps(prev, default=str),
            json.dumps(nxt, default=str),
            rationale,
            user["id"],
            user["role"],
            store.utcnow_iso(),
        ),
    )


def compute_triage_metrics(q, *, incident_id: str | None = None) -> dict:
    """Compute waiting times, missingness, and parity slices with privacy/small-sample suppression."""
    now_dt = store.utcnow()
    if incident_id:
        rows = q("SELECT * FROM citizen_reports WHERE incident_id=%s AND status <> 'archived'", (incident_id,)).fetchall()
        grp_count = q("SELECT COUNT(*) AS n FROM report_groups WHERE incident_id=%s", (incident_id,)).fetchone()["n"]
    else:
        rows = q("SELECT * FROM citizen_reports WHERE status <> 'archived'").fetchall()
        grp_count = q("SELECT COUNT(*) AS n FROM report_groups").fetchone()["n"]

    ack_secs = []
    rev_secs = []
    unreviewed_ages = []
    unlocated = 0
    unreviewed = 0
    held = 0
    missed_urgent = 0

    for r in rows:
        rec_dt = _parse_iso(str(r["received_at"])) or now_dt
        if r.get("acknowledged_at"):
            ack_dt = _parse_iso(str(r["acknowledged_at"]))
            if ack_dt:
                ack_secs.append(max(0.0, (ack_dt - rec_dt).total_seconds()))
        if r.get("priority_reviewed_at") or r.get("reviewed_at"):
            rv_dt = _parse_iso(str(r.get("priority_reviewed_at") or r.get("reviewed_at")))
            if rv_dt:
                rev_secs.append(max(0.0, (rv_dt - rec_dt).total_seconds()))
        elif r["status"] in ("received",):
            unreviewed += 1
            unreviewed_ages.append(max(0.0, (now_dt - rec_dt).total_seconds()))
        if r.get("latitude") is None or r["location_mode"] == "unknown":
            unlocated += 1
        if r.get("danger_reported") and r.get("confirmed_priority") in ("low",):
            missed_urgent += 1

    if incident_id:
        held = q("SELECT COUNT(*) AS n FROM missions WHERE incident_id=%s AND status='held'", (incident_id,)).fetchone()["n"]
    false_splits = q("SELECT COUNT(*) AS n FROM report_group_members WHERE link_status='split_unmatched'").fetchone()["n"]

    def _p90(vals: list[float]) -> float | None:
        if not vals:
            return None
        s = sorted(vals)
        idx = min(len(s) - 1, int(0.9 * len(s)))
        return round(s[idx], 2)

    # Parity slices suppressed cleanly when sample_count < 5
    by_lang: dict[str, dict] = {}
    for lang in ("en", "mr", "hi", "mixed", "other", "unknown"):
        sub = [r for r in rows if (r.get("source_language") or "unknown") == lang]
        if not sub:
            continue
        waits = []
        for r in sub:
            rec_dt = _parse_iso(str(r["received_at"])) or now_dt
            rv = r.get("priority_reviewed_at") or r.get("reviewed_at")
            if rv:
                rv_dt = _parse_iso(str(rv))
                if rv_dt:
                    waits.append(max(0.0, (rv_dt - rec_dt).total_seconds()))
        if len(sub) < 5:
            by_lang[lang] = {"sample_count": len(sub), "suppressed": True, "median_review_s": None, "reason": "< 5 samples; parity summary suppressed"}
        else:
            by_lang[lang] = {"sample_count": len(sub), "suppressed": False, "median_review_s": round(statistics.median(waits), 2) if waits else None}

    return {
        "sample_count": len(rows),
        "receipt_to_ack_median_s": round(statistics.median(ack_secs), 2) if ack_secs else None,
        "receipt_to_ack_p90_s": _p90(ack_secs),
        "receipt_to_review_median_s": round(statistics.median(rev_secs), 2) if rev_secs else None,
        "receipt_to_review_p90_s": _p90(rev_secs),
        "oldest_unreviewed_age_s": round(max(unreviewed_ages), 2) if unreviewed_ages else None,
        "unreviewed_count": unreviewed,
        "unlocated_count": unlocated,
        "held_count": int(held),
        "duplicate_groups_count": int(grp_count),
        "false_merge_splits_count": int(false_splits),
        "missed_urgent_flags_count": missed_urgent,
        "by_language_parity": by_lang,
    }
