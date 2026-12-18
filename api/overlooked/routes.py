"""FastAPI /api/drishti routes for Potentially Overlooked Communities (6-input engine & Kolhapur replay)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from .. import auth, store
from . import store_repo, validation

router = APIRouter(prefix="/api/drishti", tags=["overlooked_communities"])
MAX_UPLOAD_BYTES = 25 * 1024 * 1024


class EvidenceIn(BaseModel):
    evidence_type: Literal[
        "flood_raster",
        "settlements_geojson",
        "sos_reports",
        "team_observations",
        "comms_status",
        "evacuations",
    ]
    data_mode: Literal["exercise", "replay", "live"] = "exercise"
    payload: dict[str, Any]
    model_config = ConfigDict(extra="forbid")


class AssessIn(BaseModel):
    as_of_utc: str | None = None
    policy: dict[str, Any] | None = None
    model_config = ConfigDict(extra="forbid")


class CheckRecordIn(BaseModel):
    check_kind: Literal["team_observation", "evacuation"] = "team_observation"
    community_id: str = Field(min_length=1, max_length=64)
    data_mode: Literal["exercise", "replay", "live"] = "exercise"
    # Team fields
    team_id: str = Field("coord_field_unit", max_length=64)
    verified_status: Literal["verified", "unverified", "disputed"] = "verified"
    scope: Literal["community_wide", "single_household", "passing_vehicle", "road_check", "partial", "unknown"] = "community_wide"
    outcome: Literal["contact_confirmed", "needs_help", "unable_to_reach", "unverified"] = "contact_confirmed"
    notes: str | None = Field(None, max_length=400)
    # Evacuation fields
    evac_status: Literal["complete", "partial", "none", "conflicting"] = "partial"
    recorded_count: int | None = Field(None, ge=0, le=5000000)
    observed_at: str | None = None
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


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
    from ..main import HUB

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


@router.post("/incidents/{incident_id}/evidence")
def ingest_incident_evidence(
    incident_id: str,
    body: EvidenceIn,
    user=Depends(auth.require_roles("admin", "command", "rescue", "resources")),
):
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        try:
            imp = store_repo.ingest_evidence(
                q,
                incident_id=incident_id,
                evidence_type=body.evidence_type,
                payload=body.payload,
                data_mode=body.data_mode,
                actor_id=user["id"],
            )
            assessment_out = store_repo.run_assessment(q, incident_id=incident_id)
            # Interconnect Opportunity 1 -> Opportunity 2: if rescue plans or missions exist, trigger automatic replanning
            has_plan = q("SELECT COUNT(*) AS c FROM rescue_plans WHERE incident_id=%s", (incident_id,)).fetchone()["c"]
            proposed_plan = None
            if int(has_plan) > 0:
                from .. import drishti_innovations

                proposed_plan = drishti_innovations.compute_and_propose_replan(
                    q,
                    incident_id=incident_id,
                    trigger_event_id=None,
                    replan_reason=f"Opportunity 1 evidence update ({body.evidence_type}) synchronized into rescue plan",
                    actor_id=user["id"],
                    is_demo=(body.data_mode != "live"),
                    initial_approved=False,
                )
            _flush_outbox(q, incident_id, "drishti.overlooked_assessed", "incident", incident_id, 1)
            return {**imp, "assessment": assessment_out, "proposed_plan": proposed_plan, "estimated_trapped": None}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.post("/incidents/{incident_id}/evidence/upload")
async def upload_incident_evidence_file(
    incident_id: str,
    evidence_type: Literal["flood_raster", "settlements_geojson", "sos_reports", "team_observations", "comms_status", "evacuations"] = Form(...),
    data_mode: Literal["exercise", "replay", "live"] = Form("exercise"),
    observed_at: str | None = Form(None),
    source: str = Form("authorized_file_upload"),
    file: UploadFile = File(...),
    user=Depends(auth.require_roles("admin", "command", "resources")),
):
    raw = await file.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Uploaded file exceeds 25 MB pilot limit.")
    fname = Path(file.filename or "upload.bin").name
    ext = Path(fname).suffix.lower()
    if evidence_type == "flood_raster" and ext not in (".tif", ".tiff"):
        raise HTTPException(422, "Flood layer must be a .tif/.tiff classified GeoTIFF, never PNG/JPEG screenshot.")
    if evidence_type != "flood_raster" and ext not in (".json", ".geojson"):
        raise HTTPException(422, "Vector or tabular evidence must be .json or .geojson.")

    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        try:
            if evidence_type == "flood_raster":
                if not observed_at:
                    raise HTTPException(422, "observed_at (UTC ISO timestamp) is required for raster uploads.")
                validation.PRIVATE_RASTER_DIR.mkdir(parents=True, exist_ok=True)
                tmp_dest = validation.PRIVATE_RASTER_DIR / f"upload_{store.new_id('up')}_{fname}"
                tmp_dest.write_bytes(raw)
                payload = {
                    "file_path": str(tmp_dest),
                    "source": source,
                    "record_id": fname,
                    "observed_at": observed_at,
                    "band": 1,
                    "class_map": {"1": "flood", "0": "non_flood", "255": "ignore"},
                }
            else:
                parsed = json.loads(raw.decode("utf8"))
                payload = parsed if isinstance(parsed, dict) else {"records": parsed}
                if observed_at and "observed_at" not in payload:
                    payload["observed_at"] = observed_at
            imp = store_repo.ingest_evidence(
                q,
                incident_id=incident_id,
                evidence_type=evidence_type,
                payload=payload,
                data_mode=data_mode,
                actor_id=user["id"],
            )
            assessment_out = store_repo.run_assessment(q, incident_id=incident_id)
            # Interconnect Opportunity 1 -> Opportunity 2: if rescue plans or missions exist, trigger automatic replanning
            has_plan = q("SELECT COUNT(*) AS c FROM rescue_plans WHERE incident_id=%s", (incident_id,)).fetchone()["c"]
            proposed_plan = None
            if int(has_plan) > 0:
                from .. import drishti_innovations

                proposed_plan = drishti_innovations.compute_and_propose_replan(
                    q,
                    incident_id=incident_id,
                    trigger_event_id=None,
                    replan_reason=f"Opportunity 1 evidence update ({body.evidence_type}) synchronized into rescue plan",
                    actor_id=user["id"],
                    is_demo=(body.data_mode != "live"),
                    initial_approved=False,
                )
            _flush_outbox(q, incident_id, "drishti.overlooked_assessed", "incident", incident_id, 1)
            return {**imp, "assessment": assessment_out, "proposed_plan": proposed_plan, "estimated_trapped": None}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.post("/incidents/{incident_id}/assess")
def assess_incident_communities(
    incident_id: str,
    body: AssessIn | None = None,
    user=Depends(auth.require_roles("admin", "command", "rescue", "resources")),
):
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        try:
            out = store_repo.run_assessment(
                q,
                incident_id=incident_id,
                as_of_utc=body.as_of_utc if body else None,
                policy=body.policy if body else None,
            )
            _flush_outbox(q, incident_id, "drishti.overlooked_assessed", "incident", incident_id, 1)
            return out
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.get("/incidents/{incident_id}/communities/{cid}")
def get_overlooked_community_detail(
    incident_id: str,
    cid: str,
    user=Depends(auth.current_user),
):
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        sett = q("SELECT * FROM settlement_features WHERE incident_id=%s AND community_id=%s", (incident_id, cid)).fetchone()
        if not sett:
            comm = q("SELECT * FROM communities WHERE incident_id=%s AND (id=%s OR external_community_id=%s)", (incident_id, cid, cid)).fetchone()
            if not comm:
                raise HTTPException(404, f"Community '{cid}' not found in incident {incident_id}.")
            return {
                "incident_id": incident_id,
                "community": dict(comm),
                "estimated_trapped": None,
                "history": [
                    dict(a)
                    for a in q("SELECT * FROM audit_logs WHERE incident_id=%s AND entity_id=%s ORDER BY created_at DESC LIMIT 25", (incident_id, comm["id"])).fetchall()
                ],
            }

        assessed = store_repo.run_assessment(q, incident_id=incident_id)
        detail = next((c for c in assessed["communities"] if c["community_id"] == cid), None)
        if not detail:
            raise HTTPException(404, f"Assessment for '{cid}' not found.")
        audits = [
            dict(a)
            for a in q(
                "SELECT id, actor_user_id, actor_role, action, rationale, created_at FROM audit_logs WHERE incident_id=%s ORDER BY created_at DESC LIMIT 25",
                (incident_id,),
            ).fetchall()
        ]
        tasks = [
            dict(t)
            for t in q("SELECT * FROM overlooked_tasks WHERE incident_id=%s AND community_id=%s ORDER BY updated_at DESC", (incident_id, cid)).fetchall()
        ]
        return {
            "incident_id": incident_id,
            "storage_mode": assessed["storage_mode"],
            "estimated_trapped": None,
            "community": detail,
            "tasks": tasks,
            "history": audits,
        }


@router.post("/incidents/{incident_id}/checks")
def record_community_verification_check(
    incident_id: str,
    body: CheckRecordIn,
    user=Depends(auth.require_roles("admin", "command", "rescue")),
):
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        clk = q("SELECT controlled_now_utc FROM incident_exercise_clocks WHERE incident_id=%s", (incident_id,)).fetchone()
        ts = body.observed_at or (clk["controlled_now_utc"] if (clk and clk.get("controlled_now_utc")) else store.utcnow_iso())

        if body.check_kind == "evacuation":
            ev_scope = body.scope if body.scope in ("community_wide", "partial", "unknown") else ("community_wide" if body.evac_status == "complete" else "partial")
            imp = store_repo.ingest_evidence(
                q,
                incident_id=incident_id,
                evidence_type="evacuations",
                payload={
                    "record_id": f"chk_evac_{body.community_id}_{store.new_id('e')}",
                    "community_id": body.community_id,
                    "scope": ev_scope,
                    "status": body.evac_status,
                    "recorded_count": body.recorded_count,
                    "verified": True,
                    "observed_at": ts,
                    "source": f"operator_{user['id']}",
                },
                data_mode=body.data_mode,
                actor_id=user["id"],
            )
        else:
            t_scope = body.scope if body.scope in validation.ALLOWED_TEAM_SCOPES else "community_wide"
            imp = store_repo.ingest_evidence(
                q,
                incident_id=incident_id,
                evidence_type="team_observations",
                payload={
                    "record_id": f"chk_team_{body.community_id}_{store.new_id('t')}",
                    "community_id": body.community_id,
                    "team_id": body.team_id,
                    "verified_status": body.verified_status,
                    "scope": t_scope,
                    "outcome": body.outcome,
                    "notes": body.notes,
                    "observed_at": ts,
                    "source": f"operator_{user['id']}",
                },
                data_mode=body.data_mode,
                actor_id=user["id"],
            )
        assessed = store_repo.run_assessment(q, incident_id=incident_id)
        _flush_outbox(q, incident_id, "drishti.overlooked_assessed", "incident", incident_id, 1)
        return {**imp, "assessment": assessed, "estimated_trapped": None}


@router.post("/exercise/kolhapur/reset")
def reset_kolhapur_replay_route(user=Depends(auth.require_roles("admin", "command", "rescue", "resources"))):
    with store.connect(True) as q:
        res = store_repo.reset_kolhapur_replay(q, actor_id=user["id"], actor_role=user["role"])
        _flush_outbox(q, res["incident_id"], "drishti.kolhapur_replay_reset", "incident", res["incident_id"], 1)
        return res
