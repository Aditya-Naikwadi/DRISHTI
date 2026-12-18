"""Triage queue, report acknowledgement, grouping/splitting, reopening, mission reassessment, SLA policy, and queue metrics routes."""

import json
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from . import auth, ml, store, triage

router = APIRouter(prefix="/api")


class AcknowledgeIn(BaseModel):
    expected_version: int = Field(ge=1)
    notes: str | None = Field(None, max_length=300)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReopenReportIn(BaseModel):
    expected_version: int = Field(ge=1)
    rationale: str = Field(min_length=2, max_length=500)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class GroupLinkIn(BaseModel):
    incident_id: str
    related_report_ids: list[str] = Field(min_length=1)
    group_id: str | None = None
    title: str = Field(default="Verified incident group", min_length=2, max_length=180)
    verified_headcount: int | None = Field(None, ge=0, le=10000)
    link_status: Literal["confirmed", "rejected_suggestion"] = "confirmed"
    rationale: str = Field(min_length=2, max_length=500)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class GroupSplitIn(BaseModel):
    report_id: str
    rationale: str = Field(min_length=2, max_length=500)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class MissionReassessIn(BaseModel):
    expected_version: int = Field(ge=1)
    urgency: Literal["critical", "high", "medium", "low"] | None = None
    verified_headcount: int | None = Field(None, ge=0, le=10000)
    escalated_owner_id: str | None = None
    rationale: str = Field(min_length=2, max_length=500)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SlaPolicyIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    version_tag: str = Field(min_length=1, max_length=40)
    ack_minutes: dict[str, int]
    review_minutes: dict[str, int]
    incomplete_case_policy: str = Field(min_length=2, max_length=400)
    activate: bool = True
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


@router.get("/incidents/{incident_id}/queue")
def get_incident_queue(
    incident_id: str,
    include_unassigned: bool = Query(default=True),
    limit: int = Query(default=50, ge=1, le=500),
    unassessed_cursor: str | None = Query(default=None),
    reviewed_cursor: str | None = Query(default=None),
    user=Depends(auth.require_roles("admin", "command")),
):
    with store.connect(False) as q:
        auth.check_incident_access(q, user, incident_id)
        return triage.build_incident_queue(
            q,
            incident_id=incident_id,
            include_unassigned=include_unassigned,
            limit=limit,
            unassessed_cursor=unassessed_cursor,
            reviewed_cursor=reviewed_cursor,
        )


@router.get("/incidents/{incident_id}/triage-metrics")
def get_triage_metrics(incident_id: str, user=Depends(auth.require_roles("admin", "command"))):
    with store.connect(False) as q:
        auth.check_incident_access(q, user, incident_id)
        return {
            "incident_id": incident_id,
            "queue_metrics": triage.compute_triage_metrics(q, incident_id=incident_id),
            "model_status": ml.get_model_status(q),
        }


@router.post("/triage-sla-policies")
def create_sla_policy(body: SlaPolicyIn, user=Depends(auth.require_roles("admin", "command"))):
    pid = store.new_id("sla")
    now = store.utcnow_iso()
    status = "active" if body.activate else "draft"
    with store.connect(True) as q:
        if body.activate:
            q("UPDATE triage_sla_policies SET status='archived' WHERE status='active'")
        q(
            """INSERT INTO triage_sla_policies
               (id, name, version_tag, status, ack_minutes_json, review_minutes_json, incomplete_case_policy,
                approved_by, approved_at, created_by, created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                pid,
                body.name,
                body.version_tag,
                status,
                json.dumps(body.ack_minutes),
                json.dumps(body.review_minutes),
                body.incomplete_case_policy,
                user["id"] if body.activate else None,
                now if body.activate else None,
                user["id"],
                now,
            ),
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=None, action="sla_policy.saved", entity_type="triage_sla_policy", entity_id=pid)
    return {"id": pid, "status": status, "version_tag": body.version_tag}


@router.post("/reports/{report_id}/acknowledge")
def acknowledge_report(report_id: str, body: AcknowledgeIn, user=Depends(auth.require_roles("admin", "command"))):
    """Record operator receipt acknowledgement only; never creates a mission or completes rescue."""
    from .main import HUB, _commit_events

    now = store.utcnow_iso()
    with store.connect(True) as q:
        r = q("SELECT * FROM citizen_reports WHERE id=%s", (report_id,)).fetchone()
        if not r:
            raise HTTPException(404, "Report not found")
        if int(r["version"]) != body.expected_version:
            raise HTTPException(409, "Report version is stale; refresh queue and retry.")
        new_v = int(r["version"]) + 1
        q(
            "UPDATE citizen_reports SET acknowledged_by=%s, acknowledged_at=COALESCE(acknowledged_at, %s), version=%s WHERE id=%s AND version=%s",
            (user["id"], now, new_v, report_id, body.expected_version),
        )
        triage._record_report_revision(
            q,
            report_id=report_id,
            incident_id=r.get("incident_id"),
            rev_num=new_v,
            change_type="acknowledged",
            prev={"acknowledged_at": r.get("acknowledged_at")},
            nxt={"acknowledged_at": now},
            rationale=body.notes or "Operator acknowledged receipt",
            user=user,
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=r.get("incident_id"), action="report.acknowledged", entity_type="citizen_report", entity_id=report_id, rationale=body.notes)
        events = _commit_events(
            q,
            [
                {
                    "event_type": "report.acknowledged",
                    "scope_type": "incident" if r.get("incident_id") else "staff",
                    "scope_id": r.get("incident_id") or "all",
                    "entity_type": "citizen_report",
                    "entity_id": report_id,
                    "entity_version": new_v,
                    "payload": {"acknowledged_at": now},
                }
            ],
        )
    HUB.notify(events)
    return {"id": report_id, "acknowledged_at": now, "status": r["status"], "version": new_v}


@router.post("/reports/{report_id}/reopen")
def reopen_report(report_id: str, body: ReopenReportIn, user=Depends(auth.require_roles("admin", "command"))):
    """Reopen a resolved or archived report while preserving original waiting_started_at."""
    from .main import HUB, _commit_events

    now = store.utcnow_iso()
    with store.connect(True) as q:
        r = q("SELECT * FROM citizen_reports WHERE id=%s", (report_id,)).fetchone()
        if not r:
            raise HTTPException(404, "Report not found")
        if r.get("incident_id"):
            auth.check_incident_access(q, user, r["incident_id"])
        if int(r["version"]) != body.expected_version:
            raise HTTPException(409, "Report version is stale; refresh queue and retry.")
        new_v = int(r["version"]) + 1
        reopen_n = int(r.get("reopened_count") or 0) + 1
        wait_orig = str(r.get("waiting_started_at") or r["received_at"])
        q(
            """UPDATE citizen_reports
               SET status='reviewed', waiting_started_at=%s, reopened_count=%s, review_rationale=%s, version=%s
               WHERE id=%s AND version=%s""",
            (wait_orig, reopen_n, body.rationale, new_v, report_id, body.expected_version),
        )
        triage._record_report_revision(
            q,
            report_id=report_id,
            incident_id=r.get("incident_id"),
            rev_num=new_v,
            change_type="reopened",
            prev={"status": r["status"], "reopened_count": r.get("reopened_count") or 0},
            nxt={"status": "reviewed", "reopened_count": reopen_n, "waiting_started_at": wait_orig},
            rationale=body.rationale,
            user=user,
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=r.get("incident_id"), action="report.reopened", entity_type="citizen_report", entity_id=report_id, rationale=body.rationale)
        events = _commit_events(
            q,
            [
                {
                    "event_type": "review.required",
                    "scope_type": "incident" if r.get("incident_id") else "staff",
                    "scope_id": r.get("incident_id") or "all",
                    "entity_type": "citizen_report",
                    "entity_id": report_id,
                    "entity_version": new_v,
                    "payload": {"reopened_count": reopen_n},
                }
            ],
        )
    HUB.notify(events)
    return {"id": report_id, "status": "reviewed", "waiting_started_at": wait_orig, "reopened_count": reopen_n, "version": new_v}


@router.post("/reports/{report_id}/links")
def link_reports_to_group(report_id: str, body: GroupLinkIn, user=Depends(auth.require_roles("admin", "command"))):
    """Link reports into one verified group or record a rejected duplicate suggestion without adding duplicate headcounts."""
    from .main import HUB, _commit_events

    now = store.utcnow_iso()
    with store.connect(True) as q:
        auth.check_incident_access(q, user, body.incident_id)
        all_ids = [report_id] + [x for x in body.related_report_ids if x != report_id]
        reps = [q("SELECT * FROM citizen_reports WHERE id=%s", (rid,)).fetchone() for rid in all_ids]
        if any(r is None for r in reps):
            raise HTTPException(404, "One or more reports not found")

        earliest = min(str(r.get("observed_at") or r["received_at"]) for r in reps if r)
        strongest_danger = any(bool(r["danger_reported"]) for r in reps if r)

        if body.group_id:
            gid = body.group_id
            grp = q("SELECT * FROM report_groups WHERE id=%s", (gid,)).fetchone()
            if not grp:
                raise HTTPException(404, "Report group not found")
            q(
                """UPDATE report_groups
                   SET earliest_credible_at=CASE WHEN earliest_credible_at < %s THEN earliest_credible_at ELSE %s END,
                       strongest_danger_reported=(strongest_danger_reported OR %s),
                       verified_headcount=COALESCE(%s, verified_headcount),
                       version=version+1
                   WHERE id=%s""",
                (earliest, earliest, strongest_danger, body.verified_headcount, gid),
            )
        else:
            gid = store.new_id("grp")
            q(
                """INSERT INTO report_groups
                   (id, incident_id, primary_report_id, title, verified_headcount, earliest_credible_at,
                    strongest_danger_reported, rationale, created_by, created_at, version)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1)""",
                (gid, body.incident_id, report_id, body.title, body.verified_headcount, earliest, strongest_danger, body.rationale, user["id"], now),
            )

        for rid in all_ids:
            q(
                """INSERT INTO report_group_members (id, group_id, report_id, link_status, rationale, linked_by, created_at, version)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,1)
                   ON CONFLICT (group_id, report_id) DO UPDATE SET link_status=EXCLUDED.link_status, rationale=EXCLUDED.rationale, version=report_group_members.version+1""",
                (store.new_id("rgm"), gid, rid, body.link_status, body.rationale, user["id"], now),
            )
            if body.link_status == "confirmed":
                q("UPDATE citizen_reports SET incident_id=COALESCE(incident_id, %s), is_verified_group=TRUE, version=version+1 WHERE id=%s", (body.incident_id, rid))

        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=body.incident_id, action=f"report_group.{body.link_status}", entity_type="report_group", entity_id=gid, rationale=body.rationale)
        events = _commit_events(
            q,
            [
                {
                    "event_type": "priority.reviewed",
                    "scope_type": "incident",
                    "scope_id": body.incident_id,
                    "entity_type": "report_group",
                    "entity_id": gid,
                    "entity_version": 1,
                    "payload": {"link_status": body.link_status, "member_count": len(all_ids)},
                }
            ],
        )
    HUB.notify(events)
    return {"group_id": gid, "link_status": body.link_status, "earliest_credible_at": earliest, "strongest_danger_reported": strongest_danger, "member_count": len(all_ids)}


@router.post("/report-groups/{group_id}/split")
def split_report_from_group(group_id: str, body: GroupSplitIn, user=Depends(auth.require_roles("admin", "command"))):
    """Split an incorrectly matched report back into independent review."""
    from .main import HUB, _commit_events

    with store.connect(True) as q:
        grp = q("SELECT * FROM report_groups WHERE id=%s", (group_id,)).fetchone()
        if not grp:
            raise HTTPException(404, "Report group not found")
        auth.check_incident_access(q, user, grp["incident_id"])
        res = q(
            "UPDATE report_group_members SET link_status='split_unmatched', rationale=%s, version=version+1 WHERE group_id=%s AND report_id=%s",
            (body.rationale, group_id, body.report_id),
        )
        if res.rowcount == 0:
            raise HTTPException(404, "Report is not in this group")
        q("UPDATE citizen_reports SET is_verified_group=FALSE, version=version+1 WHERE id=%s", (body.report_id,))
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=grp["incident_id"], action="report_group.split", entity_type="report_group", entity_id=group_id, rationale=body.rationale)
        events = _commit_events(
            q,
            [
                {
                    "event_type": "review.required",
                    "scope_type": "incident",
                    "scope_id": grp["incident_id"],
                    "entity_type": "citizen_report",
                    "entity_id": body.report_id,
                    "entity_version": 1,
                    "payload": {"split_from_group": group_id},
                }
            ],
        )
    HUB.notify(events)
    return {"ok": True, "group_id": group_id, "report_id": body.report_id, "link_status": "split_unmatched"}


@router.post("/missions/{mission_id}/reassess")
def reassess_mission(mission_id: str, body: MissionReassessIn, user=Depends(auth.require_roles("admin", "command"))):
    """Human reassessment of mission urgency, verified headcount, or escalation owner."""
    from .main import HUB, _commit_events

    now = store.utcnow_iso()
    with store.connect(True) as q:
        m = q("SELECT * FROM missions WHERE id=%s", (mission_id,)).fetchone()
        if not m:
            raise HTTPException(404, "Mission not found")
        auth.check_incident_access(q, user, m["incident_id"])
        if int(m["version"]) != body.expected_version:
            raise HTTPException(409, "Mission version is stale; refresh state and retry.")
        next_ver = int(m["version"]) + 1
        q(
            """UPDATE missions
               SET urgency=COALESCE(%s, urgency),
                   verified_headcount=COALESCE(%s, verified_headcount),
                   rationale=%s,
                   updated_at=%s,
                   version=%s
               WHERE id=%s AND version=%s""",
            (body.urgency, body.verified_headcount, body.rationale, now, next_ver, mission_id, body.expected_version),
        )
        if body.escalated_owner_id:
            for lnk in q("SELECT report_id FROM report_links WHERE mission_id=%s", (mission_id,)).fetchall():
                q("UPDATE citizen_reports SET escalated_owner_id=%s WHERE id=%s", (body.escalated_owner_id, lnk["report_id"]))
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=m["incident_id"], action="mission.reassessed", entity_type="mission", entity_id=mission_id, rationale=body.rationale)
        events = _commit_events(
            q,
            [
                {
                    "event_type": "priority.reviewed",
                    "scope_type": "incident",
                    "scope_id": m["incident_id"],
                    "entity_type": "mission",
                    "entity_id": mission_id,
                    "entity_version": next_ver,
                    "payload": {"urgency": body.urgency or m["urgency"]},
                }
            ],
        )
    HUB.notify(events)
    return {"id": mission_id, "urgency": body.urgency or m["urgency"], "version": next_ver}
