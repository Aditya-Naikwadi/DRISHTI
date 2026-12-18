"""Live verification queue: ranks which missing field check unblocks the most urgent pending missions.

Uses only actual mission requirements, verified facts, and dependency checks.
Never invents response probabilities, never clears roads, and never dispatches automatically.
"""

from datetime import datetime

URGENCY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1}


def _is_requirement_confirmed(req: dict, now_dt: datetime) -> bool:
    if req["status"] != "confirmed":
        return False
    exp = req.get("expires_at")
    if exp:
        exp_dt = datetime.fromisoformat(str(exp).replace("Z", "+00:00"))
        if exp_dt <= now_dt:
            return False
    return True


def build_verification_queue(q, *, incident_id: str | None = None, now_dt: datetime | None = None) -> dict:
    from . import store

    now_dt = now_dt or store.utcnow()
    if incident_id:
        missions = q(
            """SELECT * FROM missions
               WHERE incident_id=%s AND status IN ('pending_checks', 'ready', 'held')
               ORDER BY created_at ASC""",
            (incident_id,),
        ).fetchall()
    else:
        missions = q(
            """SELECT * FROM missions
               WHERE status IN ('pending_checks', 'ready', 'held')
               ORDER BY created_at ASC"""
        ).fetchall()

    if not missions:
        return {
            "question": "Which missing field check could unblock the most urgent pending missions?",
            "ordering_explanation": "Ordered by highest affected mission urgency, then newly eligible missions, then oldest pending request.",
            "conditional_preview": True,
            "cannot_authorize_dispatch": True,
            "ready_missions": [],
            "blocked_missions": [],
            "checks": [],
        }

    reqs_by_mission: dict[str, list[dict]] = {}
    for m in missions:
        reqs_by_mission[m["id"]] = q(
            "SELECT * FROM mission_requirements WHERE mission_id=%s ORDER BY check_key ASC",
            (m["id"],),
        ).fetchall()

    ready_missions = []
    blocked_missions = []
    unresolved_items = []

    for m in missions:
        reqs = reqs_by_mission[m["id"]]
        missing = [r for r in reqs if not _is_requirement_confirmed(r, now_dt)]
        denied = [r for r in missing if r["status"] == "denied"]
        mission_summary = {
            "mission_id": m["id"],
            "incident_id": m["incident_id"],
            "title": m["title"],
            "location_name": m["location_name"],
            "urgency": m["urgency"],
            "verified_headcount": m["verified_headcount"],
            "reported_headcount": m["reported_headcount"],
            "missing_headcount": m["verified_headcount"] is None,
            "status": m["status"],
            "created_at": str(m["created_at"]),
            "missing_checks": [
                {
                    "id": r["id"],
                    "check_key": r["check_key"],
                    "check_type": r["check_type"],
                    "description": r["description"],
                    "status": r["status"],
                    "requested_from_team_id": r["requested_from_team_id"],
                }
                for r in missing
            ],
        }
        if not missing and m["status"] != "held":
            ready_missions.append(mission_summary)
        else:
            blocked_missions.append(mission_summary)
            # Only non-denied unresolved checks can potentially unblock via verification
            for r in missing:
                if not denied:
                    unresolved_items.append((m, r, missing))

    # Group candidate checks by (check_key, check_type) across blocked missions
    grouped: dict[tuple[str, str], dict] = {}
    for m, r, missing_for_m in unresolved_items:
        gk = (r["check_key"], r["check_type"])
        entry = grouped.setdefault(
            gk,
            {
                "check_key": r["check_key"],
                "check_type": r["check_type"],
                "description": r["description"],
                "requirement_ids": [],
                "affected_missions": [],
                "newly_eligible_missions": [],
                "highest_urgency_rank": 0,
                "highest_urgency": "low",
                "oldest_pending_at": str(m["created_at"]),
                "remaining_blockers_by_mission": {},
                "conditional_preview": True,
                "label": "Conditional preview · cannot clear road or authorize dispatch",
            },
        )
        entry["requirement_ids"].append(r["id"])
        entry["affected_missions"].append(m["id"])
        urg_val = URGENCY_RANK.get(m["urgency"], 1)
        if urg_val > entry["highest_urgency_rank"]:
            entry["highest_urgency_rank"] = urg_val
            entry["highest_urgency"] = m["urgency"]
        if str(m["created_at"]) < entry["oldest_pending_at"]:
            entry["oldest_pending_at"] = str(m["created_at"])

        # Simulate temporary positive assumption for this single check
        still_missing = [
            other["check_key"]
            for other in missing_for_m
            if (other["check_key"], other["check_type"]) != gk
        ]
        if not still_missing:
            entry["newly_eligible_missions"].append(
                {
                    "mission_id": m["id"],
                    "title": m["title"],
                    "urgency": m["urgency"],
                    "verified_headcount": m["verified_headcount"],
                    "reported_headcount": m["reported_headcount"],
                }
            )
        else:
            entry["remaining_blockers_by_mission"][m["id"]] = still_missing

    checks = sorted(
        grouped.values(),
        key=lambda c: (
            -c["highest_urgency_rank"],
            -len(c["newly_eligible_missions"]),
            c["oldest_pending_at"],
            c["check_key"],
        ),
    )
    for c in checks:
        c["newly_eligible_count"] = len(c["newly_eligible_missions"])
        c["affected_mission_count"] = len(c["affected_missions"])

    return {
        "question": "Which missing field check could unblock the most urgent pending missions?",
        "ordering_explanation": "Ordered by highest affected urgency, then newly eligible missions under a single confirmed check, then oldest pending request.",
        "conditional_preview": True,
        "cannot_authorize_dispatch": True,
        "ready_missions": ready_missions,
        "blocked_missions": blocked_missions,
        "checks": checks,
    }
