"""DRISHTI /api/drishti routes for Community Checks, Automatic Replanning, and Chiplun Exercise."""

import json
from typing import Any, Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from . import auth, drishti_innovations, geo, store

router = APIRouter(prefix="/api/drishti", tags=["drishti_innovations"])


def _flush_outbox(q, incident_id: str, event_type: str, entity_type: str, entity_id: str, version: int):
    row = store.publish_outbox(
        q,
        event_type=event_type,
        scope_type="incident",
        scope_id=incident_id,
        entity_type=entity_type,
        entity_id=entity_id,
        entity_version=version,
        payload={},
    )
    from .main import HUB

    HUB.notify(
        [
            {
                "id": int(row["id"]),
                "event_uid": row["event_uid"],
                "event_type": event_type,
                "scope_type": "incident",
                "scope_id": incident_id,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "entity_version": version,
                "created_at": str(row["created_at"]),
            }
        ]
    )


class CommunityIn(BaseModel):
    community_id: str | None = Field(None, max_length=64)
    name: str = Field(min_length=2, max_length=120)
    population_estimate: int | None = Field(None, ge=0, le=5000000)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    reporting_coverage_ok: bool = True
    coverage_window_ok: bool = True
    comms_status: Literal["available", "degraded", "unavailable", "unknown"] = "available"
    last_reporting_at: str | None = None
    source_name: str | None = Field(None, max_length=120)
    observed_at: str | None = None
    valid_until: str | None = None
    representative_point: bool = False
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class VerifyContactIn(BaseModel):
    notes: str = Field(min_length=2, max_length=400)
    comms_status: Literal["available", "degraded", "unavailable", "unknown"] = "available"
    contact_source: str = Field("authorized_operator_call", min_length=2, max_length=120)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class GeoJSONImportIn(BaseModel):
    geojson: dict[str, Any]
    source: str | None = Field(None, max_length=120)
    observed_at: str | None = None
    valid_until: str | None = None
    model_config = ConfigDict(extra="forbid")


class SOSHealthImportIn(BaseModel):
    incident_id: str | None = None
    source: str = Field("authorized_aggregate_sos_import", min_length=2, max_length=120)
    observed_at: str | None = None
    valid_until: str | None = None
    exercise_only: bool = False
    records: list[dict[str, Any]]
    model_config = ConfigDict(extra="forbid")


class EventTriggerIn(BaseModel):
    event_type: Literal[
        "new_sos",
        "silent_community",
        "road_closure",
        "bridge_closure",
        "road_reopened",
        "flood_expansion",
        "hazard_updated",
        "hazard_withdrawn",
        "team_unavailable",
        "team_restored",
        "resource_shortage",
        "stock_updated",
        "feed_failure",
        "restore_coverage",
        "clock_advance",
        "warning_updated",
        "field_condition",
    ]
    event_key: str | None = Field(None, min_length=4, max_length=128)
    community_id: str | None = None
    edge_id: str | None = None
    edge_name: str | None = None
    source_id: str | None = None
    team_id: str | None = None
    inventory_id: str | None = None
    name: str | None = Field(None, max_length=120)
    population_estimate: int | None = Field(None, ge=0, le=5000000)
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    headcount: int | None = Field(None, ge=0, le=10000)
    reduction: int | None = Field(None, ge=1, le=100000)
    new_quantity: int | None = Field(None, ge=0, le=100000)
    observed_at: str | None = None
    valid_until: str | None = None
    controlled_now_utc: str | None = None
    exposure_started_utc: str | None = None
    geometry: dict[str, Any] | None = None
    notes: str | None = Field(None, max_length=400)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PlanDecisionIn(BaseModel):
    decision: Literal["approve", "reject"]
    notes: str = Field(min_length=2, max_length=500)
    expected_input_revision: int | None = None
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


@router.get("/incidents/{incident_id}/communities")
def list_evaluated_communities(
    incident_id: str,
    silence_minutes: int | None = Query(default=None, ge=1, le=1440),
    heartbeat_freshness_minutes: int | None = Query(default=None, ge=1, le=1440),
    at_time: str | None = Query(default=None),
    state: str | None = Query(default=None),
    data_mode: str | None = Query(default=None),
    user=Depends(auth.current_user),
):
    from .overlooked import store_repo as ov_repo

    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        try:
            cnt = q("SELECT COUNT(*) AS c FROM settlement_features WHERE incident_id=%s", (incident_id,)).fetchone()["c"]
            if int(cnt) > 0:
                res = ov_repo.run_assessment(
                    q,
                    incident_id=incident_id,
                    as_of_utc=at_time,
                    state_filter=state,
                    data_mode_filter=data_mode,
                )
                return {**res, "engine_mode": "overlooked_6input"}
            res = drishti_innovations.evaluate_communities(
                q,
                incident_id=incident_id,
                silence_minutes=silence_minutes,
                heartbeat_freshness_minutes=heartbeat_freshness_minutes,
                at_time=at_time,
            )
            return {**res, "engine_mode": "chiplun_exercise", "estimated_trapped": None, "storage_mode": ov_repo.get_storage_mode()}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.post("/incidents/{incident_id}/communities")
def create_community(incident_id: str, body: CommunityIn, user=Depends(auth.require_roles("admin", "command", "resources"))):
    geo.validate_coords(body.latitude, body.longitude)
    cid = store.new_id("com")
    now = store.utcnow_iso()
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        q(
            """INSERT INTO communities
               (id, incident_id, external_community_id, name, population_estimate, latitude, longitude, geom,
                geometry_type, representative_point, source_name, observed_at, valid_until,
                reporting_coverage_ok, coverage_window_ok, comms_status, last_reporting_at, state_label, is_demo, created_at, updated_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,ST_SetSRID(ST_MakePoint(%s,%s),4326),'Point',%s,%s,%s,%s,%s,%s,%s,%s,'Monitoring',FALSE,%s,%s)""",
            (
                cid,
                incident_id,
                body.community_id,
                body.name,
                body.population_estimate,
                body.latitude,
                body.longitude,
                body.longitude,
                body.latitude,
                body.representative_point,
                body.source_name or "authorized_manual_entry",
                body.observed_at or now,
                body.valid_until,
                body.reporting_coverage_ok,
                body.coverage_window_ok,
                body.comms_status,
                body.last_reporting_at or now,
                now,
                now,
            ),
        )
        res = drishti_innovations.evaluate_communities(q, incident_id=incident_id)
        _flush_outbox(q, incident_id, "drishti.communities_updated", "community", cid, 1)
    return {"id": cid, "evaluation": res}


@router.post("/incidents/{incident_id}/communities/import-geojson")
def import_communities_geojson_route(
    incident_id: str,
    body: GeoJSONImportIn,
    user=Depends(auth.require_roles("admin", "command", "resources")),
):
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        try:
            imp = drishti_innovations.import_communities_geojson(
                q,
                incident_id=incident_id,
                fc=body.geojson,
                actor_id=user["id"],
                default_source=body.source,
                default_observed_at=body.observed_at,
                default_valid_until=body.valid_until,
            )
            res = drishti_innovations.evaluate_communities(q, incident_id=incident_id)
            _flush_outbox(q, incident_id, "drishti.communities_updated", "incident", incident_id, res["input_revision"])
            return {**imp, "evaluation": res}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.post("/incidents/{incident_id}/communities/import-reports")
def import_sos_health_route(
    incident_id: str,
    body: SOSHealthImportIn,
    user=Depends(auth.require_roles("admin", "command", "resources")),
):
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        try:
            imp = drishti_innovations.import_sos_health_json(
                q,
                incident_id=incident_id,
                payload=body.model_dump(),
                actor_id=user["id"],
            )
            res = drishti_innovations.evaluate_communities(q, incident_id=incident_id)
            _flush_outbox(q, incident_id, "drishti.communities_updated", "incident", incident_id, res["input_revision"])
            return {**imp, "evaluation": res}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.post("/incidents/{incident_id}/communities/{community_id}/verify-contact")
def verify_community_contact(
    incident_id: str,
    community_id: str,
    body: VerifyContactIn,
    user=Depends(auth.require_roles("admin", "command", "rescue")),
):
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        clk = drishti_innovations._get_exercise_clock(q, incident_id)
        now = (clk.get("controlled_now_utc") if (clk and clk.get("controlled_now_utc")) else None) or store.utcnow_iso()
        comm = q(
            "SELECT * FROM communities WHERE incident_id=%s AND (id=%s OR external_community_id=%s) FOR UPDATE",
            (incident_id, community_id, community_id),
        ).fetchone()
        if not comm:
            raise HTTPException(404, "Community not found in incident")
        new_v = int(comm["version"]) + 1
        orig_flag = comm.get("original_flag") or comm.get("state_label") or comm.get("classification")
        q(
            """UPDATE communities
               SET last_contact_verified_at=%s, last_reporting_at=%s, contact_verified_by=%s, contact_notes=%s,
                   contact_source=%s, original_flag=%s, comms_status=%s, reporting_coverage_ok=%s, coverage_window_ok=%s,
                   version=%s, updated_at=%s
               WHERE id=%s""",
            (
                now,
                now,
                user["id"],
                body.notes,
                body.contact_source,
                orig_flag,
                body.comms_status,
                body.comms_status != "unavailable",
                body.comms_status != "unavailable",
                new_v,
                store.utcnow_iso(),
                comm["id"],
            ),
        )
        ev_id = store.new_id("dev")
        q(
            "INSERT INTO drishti_events (id, incident_id, event_key, event_type, sub_event_type, payload_json, is_demo, actor_id, created_at) VALUES (%s,%s,%s,'contact_verified','contact_verified',%s,%s,%s,%s)",
            (ev_id, incident_id, f"verify_{comm['id']}_{new_v}_{store.new_id('k')}", json.dumps({"notes": body.notes, "source": body.contact_source}), bool(comm.get("is_demo")), user["id"], store.utcnow_iso()),
        )
        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=incident_id,
            action="drishti.contact_verified",
            entity_type="community",
            entity_id=comm["id"],
            rationale=f"{body.contact_source}: {body.notes}",
        )
        res = drishti_innovations.evaluate_communities(q, incident_id=incident_id)
        _flush_outbox(q, incident_id, "drishti.contact_verified", "community", comm["id"], new_v)
    return {"community_id": comm["id"], "version": new_v, "evaluation": res}


@router.post("/incidents/{incident_id}/events")
def trigger_event_and_replan(incident_id: str, body: EventTriggerIn, user=Depends(auth.require_roles("admin", "command", "rescue", "resources"))):
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        payload = body.model_dump(exclude={"event_type", "event_key"}, exclude_none=True)
        try:
            res = drishti_innovations.process_drishti_event(
                q,
                incident_id=incident_id,
                event_type=body.event_type,
                event_key=body.event_key,
                payload=payload,
                actor_id=user["id"],
                actor_role=user["role"],
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not res.get("deduplicated") and res.get("plan"):
            _flush_outbox(q, incident_id, "drishti.plan_proposed", "rescue_plan", res["plan"]["id"], res["plan"]["version_num"])
        return res


@router.get("/incidents/{incident_id}/plans")
def list_rescue_plans(incident_id: str, user=Depends(auth.current_user)):
    with store.connect(False) as q:
        auth.check_incident_access(q, user, incident_id)
        clk = drishti_innovations._get_exercise_clock(q, incident_id)
        rows = q(
            "SELECT * FROM rescue_plans WHERE incident_id=%s ORDER BY version_num DESC",
            (incident_id,),
        ).fetchall()
        plans = []
        for r in rows:
            plans.append(
                {
                    "id": r["id"],
                    "incident_id": r["incident_id"],
                    "version_num": int(r["version_num"]),
                    "input_revision": int(r.get("input_revision") or 1),
                    "status": r["status"],
                    "trigger_event_id": r["trigger_event_id"],
                    "replan_reason": r["replan_reason"],
                    "previous_version_num": r["previous_version_num"],
                    "snapshot": json.loads(r["plan_snapshot_json"]),
                    "diff_summary": json.loads(r["diff_summary_json"]),
                    "approved_by": r["approved_by"],
                    "approved_at": str(r["approved_at"]) if r["approved_at"] else None,
                    "decision_notes": r["decision_notes"],
                    "is_demo": bool(r["is_demo"]),
                    "created_at": str(r["created_at"]),
                }
            )
        events = [
            {**dict(ev), "payload": json.loads(ev["payload_json"])}
            for ev in q("SELECT * FROM drishti_events WHERE incident_id=%s ORDER BY created_at DESC LIMIT 40", (incident_id,)).fetchall()
        ]
        hazards = [
            {"id": h["id"], "observed_at": str(h["observed_at"]), "review_status": h["review_status"], "geometry": json.loads(h["geometry_geojson"])}
            for h in q("SELECT id, observed_at, review_status, geometry_geojson FROM hazard_features WHERE incident_id=%s AND review_status IN ('reviewed','confirmed')", (incident_id,)).fetchall()
        ]
        roads = [
            {"id": e["id"], "name": e["name"], "is_bridge": bool(e.get("is_bridge")), "geometry": json.loads(e["geometry_geojson"])}
            for e in q("SELECT id, name, is_bridge, ST_AsGeoJSON(geom) AS geometry_geojson FROM road_edges ORDER BY name ASC LIMIT 60").fetchall()
        ]
        notifications = [
            {
                **dict(n),
                "affected_missions": json.loads(n["affected_missions_json"] or "[]"),
                "created_at": str(n["created_at"]),
                "acknowledged_at": str(n["acknowledged_at"]) if n.get("acknowledged_at") else None,
            }
            for n in q(
                "SELECT * FROM commander_notifications WHERE incident_id=%s ORDER BY created_at DESC LIMIT 30",
                (incident_id,),
            ).fetchall()
        ]
        return {
            "incident_id": incident_id,
            "input_revision": int(clk.get("input_revision") or 1) if clk else 1,
            "controlled_now_utc": str(clk["controlled_now_utc"]) if (clk and clk.get("controlled_now_utc")) else None,
            "exposure_started_utc": str(clk["exposure_started_utc"]) if (clk and clk.get("exposure_started_utc")) else None,
            "plans": plans,
            "timeline": events,
            "hazards": hazards,
            "roads": roads,
            "notifications": notifications,
        }


@router.post("/incidents/{incident_id}/plans/{version}/decision")
def decide_rescue_plan(incident_id: str, version: int, body: PlanDecisionIn, user=Depends(auth.require_roles("admin", "command"))):
    now = store.utcnow_iso()
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        cur_rev = drishti_innovations._current_input_revision(q, incident_id)
        plan = q(
            "SELECT * FROM rescue_plans WHERE incident_id=%s AND version_num=%s FOR UPDATE",
            (incident_id, version),
        ).fetchone()
        if not plan:
            raise HTTPException(404, f"Plan v{version} not found")
        if plan["status"] != "proposed":
            raise HTTPException(409, f"Plan v{version} is already '{plan['status']}'; refresh and inspect latest plan.")
        plan_rev = int(plan.get("input_revision") or 1)
        if body.expected_input_revision is not None and body.expected_input_revision != cur_rev:
            raise HTTPException(409, f"Stale input revision ({body.expected_input_revision} != current {cur_rev}); refresh latest plan before deciding.")
        latest_ver_row = q("SELECT MAX(version_num) AS mv FROM rescue_plans WHERE incident_id=%s", (incident_id,)).fetchone()
        if latest_ver_row and int(latest_ver_row["mv"]) > version and body.decision == "approve":
            raise HTTPException(409, f"Plan v{version} is outdated (v{int(latest_ver_row['mv'])} exists); inspect and approve latest plan.")

        next_status = "approved" if body.decision == "approve" else "rejected"
        if next_status == "approved":
            q(
                "UPDATE rescue_plans SET status='superseded' WHERE incident_id=%s AND status='approved' AND version_num != %s",
                (incident_id, version),
            )
            # Commit approved route versions onto missions (rejected NEVER restores blocked paths!)
            snap = json.loads(plan["plan_snapshot_json"] or "{}")
            for mp in snap.get("mission_plans", []):
                pr = mp.get("proposed_route")
                if mp.get("route_available") and pr and pr.get("geometry_geojson"):
                    rid = store.new_id("rte")
                    gm = json.dumps(pr["geometry_geojson"])
                    q(
                        """INSERT INTO route_versions
                           (id, mission_id, incident_id, version_num, status, edge_ids_json, node_path_json, geometry_geojson,
                            distance_m, estimated_minutes, weight_source, safety_note, mode, rank_label, turn_list_json, created_at, geom)
                           VALUES (%s,%s,%s,%s,'valid',%s,%s,%s,%s,%s,'chiplun_exercise_minutes','Approved operator plan route','road','Approved plan',%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326))""",
                        (
                            rid,
                            mp["mission_id"],
                            incident_id,
                            version,
                            json.dumps(pr["edge_ids"]),
                            json.dumps(pr.get("node_path") or []),
                            gm,
                            pr["distance_m"],
                            pr.get("estimated_minutes"),
                            json.dumps(pr.get("turn_list") or []),
                            now,
                            gm,
                        ),
                    )
                    q("UPDATE missions SET active_route_id=%s, updated_at=%s WHERE id=%s", (rid, now, mp["mission_id"]))

        q(
            "UPDATE rescue_plans SET status=%s, approved_by=%s, approved_at=%s, decision_notes=%s WHERE id=%s",
            (next_status, user["id"], now, body.notes, plan["id"]),
        )
        q(
            "UPDATE commander_notifications SET status='acknowledged', acknowledged_by=%s, acknowledged_at=%s WHERE incident_id=%s AND plan_version=%s AND status='unread'",
            (user["id"], now, incident_id, version),
        )
        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=incident_id,
            action=f"drishti.plan_{next_status}",
            entity_type="rescue_plan",
            entity_id=plan["id"],
            rationale=body.notes,
            details={"version_num": version, "input_revision": plan_rev},
        )
        _flush_outbox(q, incident_id, f"drishti.plan_{next_status}", "rescue_plan", plan["id"], version)
    return {"incident_id": incident_id, "version_num": version, "input_revision": plan_rev, "status": next_status, "approved_at": now}


@router.post("/incidents/{incident_id}/notifications/{notification_id}/ack")
def acknowledge_commander_notification(
    incident_id: str,
    notification_id: str,
    user=Depends(auth.require_roles("admin", "command")),
):
    now = store.utcnow_iso()
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        row = q(
            "SELECT id, plan_version FROM commander_notifications WHERE id=%s AND incident_id=%s",
            (notification_id, incident_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Notification not found")
        q(
            "UPDATE commander_notifications SET status='acknowledged', acknowledged_by=%s, acknowledged_at=%s WHERE id=%s",
            (user["id"], now, notification_id),
        )
        _flush_outbox(q, incident_id, "drishti.commander_notification", "commander_notification", notification_id, int(row.get("plan_version") or 1))
    return {"id": notification_id, "status": "acknowledged", "acknowledged_at": now}


@router.post("/exercise/innovations/reset")
def reset_chiplun_demo(user=Depends(auth.require_roles("admin", "command", "rescue", "resources"))):
    with store.connect(True) as q:
        res = drishti_innovations.reset_chiplun_demo_scenario(q, actor_id=user["id"], actor_role=user["role"])
        _flush_outbox(q, res["incident_id"], "drishti.demo_reset", "incident", res["incident_id"], 1)
        return res
