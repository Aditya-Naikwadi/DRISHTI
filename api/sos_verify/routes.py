"""FastAPI /api/drishti SOS Verification endpoints (Opportunity 3)."""

from __future__ import annotations

from typing import Literal
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from .. import auth, geo, store
from . import service

router = APIRouter(prefix="/api/drishti", tags=["sos_verification"])


class SosSubmitIn(BaseModel):
    message: str = Field(min_length=3, max_length=2000)
    help_type: str = Field("evacuation", max_length=60)
    landmark: str | None = Field(None, max_length=160)
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    headcount: int | None = Field(None, ge=0, le=5000)
    danger_reported: bool = False
    observed_at: str | None = None
    idempotency_key: str | None = Field(None, max_length=120)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SosVerifyDecisionIn(BaseModel):
    action: Literal["responder_confirm", "flag_conflicting", "mark_reviewed"]
    notes: str = Field(min_length=2, max_length=500)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _flush_outbox(q, incident_id: str, event_type: str, entity_type: str, entity_id: str):
    row = store.publish_outbox(
        q,
        event_type=event_type,
        scope_type="incident",
        scope_id=incident_id,
        entity_type=entity_type,
        entity_id=entity_id,
        entity_version=1,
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
                "entity_version": 1,
                "created_at": str(row["created_at"]),
            }
        ]
    )


@router.get("/incidents/{incident_id}/sos")
def get_incident_sos_verifications(incident_id: str, user=Depends(auth.current_user)):
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        return service.list_incident_sos(q, incident_id=incident_id)


@router.post("/incidents/{incident_id}/sos")
def submit_incident_sos(
    incident_id: str,
    body: SosSubmitIn,
    user=Depends(auth.require_roles("admin", "command", "rescue", "resources")),
):
    if body.latitude is not None or body.longitude is not None:
        geo.validate_coords(body.latitude, body.longitude)
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        res = service.submit_and_verify_sos(
            q,
            incident_id=incident_id,
            message=body.message,
            help_type=body.help_type,
            landmark=body.landmark,
            latitude=body.latitude,
            longitude=body.longitude,
            headcount=body.headcount,
            danger_reported=body.danger_reported,
            observed_at=body.observed_at,
            idempotency_key=body.idempotency_key,
            actor_id=user["id"],
            actor_role=user["role"],
        )
        _flush_outbox(q, incident_id, "drishti.sos_verified", "citizen_report", res["report_id"])
        return res


@router.post("/incidents/{incident_id}/sos/{report_id}/verify")
def verify_incident_sos(
    incident_id: str,
    report_id: str,
    body: SosVerifyDecisionIn,
    user=Depends(auth.require_roles("admin", "command", "rescue")),
):
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        try:
            card = service.record_human_verification(
                q,
                incident_id=incident_id,
                report_id=report_id,
                action=body.action,
                notes=body.notes,
                actor_id=user["id"],
                actor_role=user["role"],
            )
            _flush_outbox(q, incident_id, "drishti.sos_verified", "citizen_report", report_id)
            return card
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc


@router.post("/incidents/{incident_id}/sos/reassess")
def reassess_incident_sos(incident_id: str, user=Depends(auth.require_roles("admin", "command", "rescue"))):
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        reps = [dict(r) for r in q("SELECT * FROM citizen_reports WHERE incident_id=%s", (incident_id,)).fetchall()]
        for r in reps:
            service.verify_single_report(q, report=r, incident_id=incident_id, actor_id=user["id"], actor_role=user["role"], propagate=False)
        out = service.list_incident_sos(q, incident_id=incident_id)
        _flush_outbox(q, incident_id, "drishti.sos_reassessed", "incident", incident_id)
        return out


@router.post("/exercise/sos/reset")
def reset_sos_exercise_route(user=Depends(auth.require_roles("admin", "command", "rescue", "resources"))):
    with store.connect(True) as q:
        res = service.reset_sos_exercise(q, actor_id=user["id"], actor_role=user["role"])
        _flush_outbox(q, res["incident_id"], "drishti.sos_reset", "incident", res["incident_id"])
        return res
