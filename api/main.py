"""DRISHTI Pilot FastAPI application: auth, intake, command, rescue, resources, spatial, and outbox WebSockets."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import secrets
from typing import Literal
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, model_validator
from . import allocation, auth, drishti_routes, eval_routes, geo, gis_routes, guided_routes, logic, ml, planner, routing, store, supply_routes, triage, triage_routes, worker
from .overlooked import routes as overlooked_routes
from .sos_verify import routes as sos_verify_routes, service as sos_verify_service
from .providers import imd, osm, sentinel

PUBLIC_LIMITER = auth.RateLimiter(limit=60, window_seconds=60)


class EventHub:
    """In-process pub/sub wake-up hub triggered immediately after DB commit."""

    def __init__(self):
        self._staff_queues: set[asyncio.Queue] = set()
        self._citizen_queues: dict[str, set[asyncio.Queue]] = {}
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop):
        self._loop = loop

    def subscribe_staff(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=256)
        self._staff_queues.add(q)
        return q

    def unsubscribe_staff(self, q: asyncio.Queue):
        self._staff_queues.discard(q)

    def subscribe_citizen(self, report_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=64)
        self._citizen_queues.setdefault(report_id, set()).add(q)
        return q

    def unsubscribe_citizen(self, report_id: str, q: asyncio.Queue):
        s = self._citizen_queues.get(report_id)
        if s:
            s.discard(q)
            if not s:
                self._citizen_queues.pop(report_id, None)

    def _enqueue(self, evt: dict):
        if evt.get("scope_type") == "citizen":
            for q in list(self._citizen_queues.get(evt["scope_id"], ())):
                try:
                    q.put_nowait(evt)
                except asyncio.QueueFull:
                    pass
        else:
            for q in list(self._staff_queues):
                try:
                    q.put_nowait(evt)
                except asyncio.QueueFull:
                    pass

    def notify(self, events: list[dict]):
        if not events:
            return
        try:
            loop = self._loop or asyncio.get_running_loop()
            for evt in events:
                loop.call_soon_threadsafe(self._enqueue, evt)
        except RuntimeError:
            for evt in events:
                self._enqueue(evt)


HUB = EventHub()


def _commit_events(q, pending_events: list[dict]):
    committed = []
    for ev in pending_events:
        row = store.publish_outbox(q, **ev)
        committed.append(
            {
                "id": int(row["id"]),
                "event_uid": row["event_uid"],
                "event_type": ev["event_type"],
                "scope_type": ev["scope_type"],
                "scope_id": ev["scope_id"],
                "entity_type": ev["entity_type"],
                "entity_id": ev["entity_id"],
                "entity_version": int(ev["entity_version"]),
                "created_at": str(row["created_at"]),
            }
        )
    return committed


@asynccontextmanager
async def lifespan(app: FastAPI):
    HUB.bind_loop(asyncio.get_running_loop())
    store.check_ready()
    yield


app = FastAPI(title="DRISHTI Pilot API", version="2.0.0", lifespan=lifespan)
app.include_router(gis_routes.router)
app.include_router(triage_routes.router)
app.include_router(supply_routes.router)
app.include_router(eval_routes.router)
app.include_router(drishti_routes.router)
app.include_router(overlooked_routes.router)
app.include_router(sos_verify_routes.router)
app.include_router(guided_routes.router)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


# --- Pydantic Schemas ---


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class UserCreateIn(BaseModel):
    username: str = Field(min_length=2, max_length=80)
    display_name: str = Field(min_length=1, max_length=120)
    role: Literal["admin", "command", "rescue", "resources"]
    password: str = Field(min_length=8, max_length=200)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class MemberGrantIn(BaseModel):
    user_id: str = Field(min_length=1, max_length=80)
    role: Literal["command", "rescue", "resources", "observer"]
    model_config = ConfigDict(extra="forbid")


class CitizenReportIn(BaseModel):
    idempotency_key: str = Field(min_length=16, max_length=128)
    tracking_secret: str = Field(min_length=32, max_length=128)
    help_type: Literal["evacuation", "medical", "supplies", "road_hazard", "other"]
    message: str = Field(min_length=1, max_length=1000)
    headcount: int | None = Field(None, ge=0, le=10000)
    danger_reported: bool = False
    contact_pref: str | None = Field(None, max_length=200)
    location_mode: Literal["gps", "pin", "landmark", "unknown"]
    landmark: str | None = Field(None, max_length=200)
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    accuracy_m: float | None = Field(None, ge=0, le=100000)
    observed_at: str | None = Field(None, max_length=64)
    submission_channel: Literal["web", "mobile", "phone_intake", "responder_relay", "other"] = "web"
    source_language: Literal["en", "mr", "hi", "mixed", "other"] | None = None
    translated_text: str | None = Field(None, max_length=1500)
    translation_source: str | None = Field(None, max_length=80)
    additional_needs: list[Literal["evacuation", "medical_request", "food", "water", "shelter", "blocked_access", "other"]] = Field(default_factory=list)
    onset_at: str | None = Field(None, max_length=64)
    onset_confidence: Literal["reported", "approximate", "unknown"] = "unknown"
    accessibility_support: str | None = Field(None, max_length=200)
    incident_id: str | None = Field(None, max_length=80)
    low_bandwidth: bool = False
    offline_queued: bool = False
    client_queued_at: str | None = Field(None, max_length=64)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @model_validator(mode="after")
    def check_location(self):
        geo.validate_coords(self.latitude, self.longitude)
        if self.location_mode in ("gps", "pin") and self.latitude is None:
            raise ValueError("Coordinates are required for GPS or map pin mode.")
        if self.location_mode == "unknown" and self.latitude is not None:
            raise ValueError("Coordinates must be empty when location is unknown.")
        if self.location_mode == "landmark" and not self.landmark:
            raise ValueError("Landmark description is required for landmark mode.")
        return self


class TrackIn(BaseModel):
    tracking_secret: str = Field(min_length=32, max_length=128)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class IncidentIn(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    severity: Literal["critical", "high", "medium", "low"] = "high"
    area_name: str = Field(min_length=2, max_length=150)
    center_lat: float | None = Field(None, ge=-90, le=90)
    center_lon: float | None = Field(None, ge=-180, le=180)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReportReviewIn(BaseModel):
    incident_id: str | None = None
    human_label: str | None = Field(None, max_length=60)
    confirmed_priority: Literal["critical", "high", "medium", "low"] | None = None
    next_review_at: str | None = Field(None, max_length=64)
    escalated_owner_id: str | None = None
    second_review: bool = False
    expected_version: int | None = Field(None, ge=1)
    rationale: str = Field(min_length=2, max_length=500)
    status: Literal["reviewed", "linked", "resolved", "archived"] = "reviewed"
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RequirementIn(BaseModel):
    check_key: str = Field(min_length=1, max_length=60, pattern="^[a-z0-9_-]+$")
    check_type: Literal["road_segment", "vehicle_access", "shelter", "team_capability", "stock", "field_check"]
    description: str = Field(min_length=2, max_length=300)
    edge_id: str | None = None
    site_id: str | None = None
    requested_from_team_id: str | None = None
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class MissionIn(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    location_name: str = Field(min_length=1, max_length=200)
    urgency: Literal["critical", "high", "medium", "low"]
    verified_headcount: int | None = Field(None, ge=0, le=10000)
    reported_headcount: int | None = Field(None, ge=0, le=10000)
    required_vehicle: Literal["any", "ambulance", "boat_trailer", "bus", "truck"] = "any"
    site_id: str | None = None
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    rationale: str = Field(min_length=2, max_length=500)
    requirements: list[RequirementIn] = Field(default_factory=list)
    report_ids: list[str] = Field(default_factory=list)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LinkReportIn(BaseModel):
    report_id: str
    link_type: Literal["primary", "duplicate", "related"]
    rationale: str = Field(min_length=2, max_length=500)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class VerifyRequirementIn(BaseModel):
    status: Literal["confirmed", "denied", "expired", "unanswered", "unknown"]
    notes: str | None = Field(None, max_length=500)
    expires_at: str | None = None
    requested_from_team_id: str | None = None
    version: int = Field(ge=1)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ComputeRouteIn(BaseModel):
    origin_lat: float = Field(ge=-90, le=90)
    origin_lon: float = Field(ge=-180, le=180)
    dest_lat: float | None = Field(None, ge=-90, le=90)
    dest_lon: float | None = Field(None, ge=-180, le=180)
    model_config = ConfigDict(extra="forbid")


class ApproveMissionIn(BaseModel):
    version: int = Field(ge=1)
    rationale: str = Field(min_length=2, max_length=500)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TeamIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    role_type: str = Field(min_length=2, max_length=80)
    vehicle_type: Literal["any", "ambulance", "boat_trailer", "bus", "truck"] = "any"
    capacity: int = Field(ge=1, le=500)
    user_id: str | None = None
    last_lat: float | None = Field(None, ge=-90, le=90)
    last_lon: float | None = Field(None, ge=-180, le=180)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class AssignTeamIn(BaseModel):
    team_id: str
    mission_version: int = Field(ge=1)
    notes: str | None = Field(None, max_length=500)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class AssignmentRespondIn(BaseModel):
    action: Literal["acknowledge", "arrive", "decline", "reassess", "complete"]
    version: int = Field(ge=1)
    notes: str | None = Field(None, max_length=500)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TeamLocationIn(BaseModel):
    sharing_consent: bool
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    accuracy_m: float | None = Field(None, ge=0, le=100000)
    observed_at: str | None = None
    model_config = ConfigDict(extra="forbid")


class RoadObservationIn(BaseModel):
    edge_id: str | None = None
    incident_id: str | None = None
    status: Literal["passable", "obstructed", "closed", "flooded", "inspection_required"]
    confidence: Literal["reported", "confirmed", "disputed", "expired"] = "reported"
    vehicle_limit: str | None = Field(None, max_length=120)
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    observed_at: str
    expires_at: str | None = None
    notes: str = Field(min_length=2, max_length=500)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SiteIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    site_type: Literal["pickup", "shelter", "depot", "camp"]
    capacity: int | None = Field(None, ge=0, le=100000)
    receiving_authorized: bool = True
    cold_chain_capable: bool = False
    receiving_capacity_kg: int | None = Field(None, ge=0, le=1000000)
    receiving_windows: list[dict] | None = None
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DepotIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class InventoryIn(BaseModel):
    item_name: str = Field(min_length=1, max_length=120)
    unit: str = Field(min_length=1, max_length=40)
    quantity: int | None = Field(None, ge=0, le=1000000)
    expiry_date: str | None = None
    handling_req: str | None = Field(None, max_length=200)
    reason: str = Field(default="Stock count / receipt", min_length=2, max_length=300)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ResourceRequestIn(BaseModel):
    site_name: str = Field(min_length=1, max_length=120)
    site_id: str | None = None
    item_name: str = Field(min_length=1, max_length=120)
    unit: str = Field(min_length=1, max_length=40)
    requested_qty: int | None = Field(None, ge=0, le=1000000)
    urgency: Literal["critical", "high", "medium", "low"] = "high"
    required_edge_id: str | None = None
    destination_lat: float | None = Field(None, ge=-90, le=90)
    destination_lon: float | None = Field(None, ge=-180, le=180)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReservationIn(BaseModel):
    incident_id: str
    request_id: str
    inventory_id: str
    quantity: int = Field(gt=0, le=1000000)
    route_version_id: str | None = None
    model_config = ConfigDict(extra="forbid")


class ReservationTransitionIn(BaseModel):
    action: Literal["release", "issue", "deliver"]
    version: int = Field(ge=1)
    reason: str = Field(min_length=2, max_length=300)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ManualImportJsonIn(BaseModel):
    snapshot_date: str | None = None
    payload: dict
    model_config = ConfigDict(extra="forbid")


# --- Health & Auth ---


@app.get("/api/health")
def health():
    cfg = store.settings()
    db_ok = True
    db_err = None
    model_info = {"status": "Model unavailable", "version": None}
    try:
        store.check_ready()
        with store.connect(False) as q:
            model_info = ml.get_model_status(q)
    except Exception as exc:
        db_ok = False
        db_err = str(exc)
    return {
        "mode": "pilot",
        "notice": "Pilot · No connection to emergency services",
        "database": "ready" if db_ok else "unavailable",
        "database_error": db_err,
        "model": model_info,
        "map_viewport": {
            "lat": float(cfg.get("MAP_CENTER_LAT", "19.239")),
            "lon": float(cfg.get("MAP_CENTER_LON", "73.130")),
            "zoom": int(cfg.get("MAP_ZOOM", "13")),
        },
    }


@app.post("/api/auth/login")
def login(body: LoginIn, response: Response):
    with store.connect(True) as q:
        u = q(
            "SELECT * FROM users WHERE username=%s AND is_active=TRUE",
            (body.username.lower(),),
        ).fetchone()
        if not u or not auth.verify_password(body.password, u["password_hash"]):
            raise HTTPException(401, "Invalid username or password")
        raw_token, csrf_token, sid, expires_at = auth.create_session(q, u["id"])
        store.record_audit(
            q,
            actor_user_id=u["id"],
            actor_role=u["role"],
            incident_id=None,
            action="auth.login",
            entity_type="session",
            entity_id=sid,
        )
    secure = store.settings().get("REQUIRE_TLS", "false").lower() == "true"
    response.set_cookie(
        key=auth.SESSION_COOKIE,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=secure,
        max_age=auth.SESSION_TTL_HOURS * 3600,
    )
    return {
        "user": {
            "id": u["id"],
            "username": u["username"],
            "display_name": u["display_name"],
            "role": u["role"],
        },
        "csrf_token": csrf_token,
        "expires_at": expires_at,
        "token": raw_token,
    }


@app.post("/api/auth/logout")
def logout(response: Response, user=Depends(auth.current_user)):
    with store.connect(True) as q:
        now = store.utcnow_iso()
        q("UPDATE sessions SET revoked_at=%s WHERE id=%s", (now, user["session_id"]))
        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=None,
            action="auth.logout",
            entity_type="session",
            entity_id=user["session_id"],
        )
    response.delete_cookie(auth.SESSION_COOKIE)
    return {"ok": True}


@app.get("/api/auth/me")
def me(user=Depends(auth.current_user)):
    with store.connect(False) as q:
        mems = q(
            "SELECT incident_id, role FROM incident_memberships WHERE user_id=%s",
            (user["id"],),
        ).fetchall()
    return {
        "user": {
            "id": user["id"],
            "username": user["username"],
            "display_name": user["display_name"],
            "role": user["role"],
            "csrf_token": user["csrf_token"],
        },
        "memberships": [dict(m) for m in mems],
    }


@app.get("/api/users")
def list_users(user=Depends(auth.require_roles("admin", "command"))):
    with store.connect(False) as q:
        rows = q(
            "SELECT id, username, display_name, role, is_active, created_at FROM users ORDER BY username ASC"
        ).fetchall()
    return {"users": [dict(r) for r in rows]}


@app.post("/api/users")
def create_user_ep(body: UserCreateIn, user=Depends(auth.require_roles("admin"))):
    with store.connect(True) as q:
        exists = q("SELECT 1 FROM users WHERE username=%s", (body.username.lower(),)).fetchone()
        if exists:
            raise HTTPException(409, "Username already exists")
        uid = auth.create_user(
            q,
            username=body.username,
            display_name=body.display_name,
            role=body.role,
            password=body.password,
            actor_id=user["id"],
        )
    return {"id": uid, "username": body.username.lower(), "role": body.role}


# --- Citizen Public Intake & Private Receipt Tracking ---


@app.post("/api/reports")
def submit_report(body: CitizenReportIn, request: Request):
    PUBLIC_LIMITER.check(f"submit:{_client_ip(request)}")
    t_hash = auth.hash_token(body.tracking_secret)
    now = store.utcnow_iso()
    retention_days = int(store.settings().get("REPORT_RETENTION_DAYS", "30"))
    expires_at = (store.utcnow() + timedelta(days=retention_days)).isoformat(timespec="milliseconds")

    with store.connect(True) as q:
        old = q(
            "SELECT * FROM citizen_reports WHERE idempotency_key=%s",
            (body.idempotency_key,),
        ).fetchone()
        if old:
            same = (
                old["help_type"] == body.help_type
                and old["message"] == body.message
                and old["headcount"] == body.headcount
                and bool(old["danger_reported"]) == bool(body.danger_reported)
                and old["location_mode"] == body.location_mode
                and old["landmark"] == body.landmark
                and old["latitude"] == body.latitude
                and old["longitude"] == body.longitude
                and (old.get("submission_channel") or "web") == body.submission_channel
                and json.loads(old.get("additional_needs_json") or "[]") == body.additional_needs
            )
            if not same:
                raise HTTPException(409, "Idempotency key already used with different payload.")
            return {
                "id": old["id"],
                "status": old["status"],
                "received_at": str(old["received_at"]),
            }

        if body.incident_id:
            inc_ok = q("SELECT id FROM incidents WHERE id=%s", (body.incident_id,)).fetchone()
            if not inc_ok:
                raise HTTPException(404, "Incident not found")

        ai = ml.predict_report(q, body.message)
        cues = ml.extract_need_cues(body.message)
        rid = store.new_id("rep")
        src_lang = body.source_language or ("mr" if ml._detect_script(body.message) == "devanagari" else "en")
        needs_json = json.dumps(body.additional_needs)
        if body.latitude is not None and body.longitude is not None:
            q(
                """INSERT INTO citizen_reports
                   (id, idempotency_key, tracking_hash, incident_id, help_type, message, headcount, danger_reported,
                    contact_pref, location_mode, landmark, latitude, longitude, accuracy_m, observed_at, geom, status,
                    ai_label, ai_confidence, ai_reason, ai_model_version, received_at, waiting_started_at, expires_at,
                    submission_channel, source_language, translated_text, translation_source, additional_needs_json,
                    onset_at, onset_confidence, accessibility_support, low_bandwidth, offline_queued, client_queued_at, version)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                           ST_SetSRID(ST_MakePoint(%s, %s), 4326), 'received', %s, %s, %s, %s, %s, %s, %s,
                           %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1)""",
                (
                    rid, body.idempotency_key, t_hash, body.incident_id, body.help_type, body.message, body.headcount,
                    body.danger_reported, body.contact_pref, body.location_mode, body.landmark,
                    body.latitude, body.longitude, body.accuracy_m, body.observed_at,
                    body.longitude, body.latitude,
                    ai["label"], ai["confidence"], ai["reason"], ai["model_version"],
                    now, now, expires_at,
                    body.submission_channel, src_lang, body.translated_text, body.translation_source,
                    needs_json, body.onset_at, body.onset_confidence, body.accessibility_support,
                    bool(body.low_bandwidth), bool(body.offline_queued), body.client_queued_at,
                ),
            )
        else:
            q(
                """INSERT INTO citizen_reports
                   (id, idempotency_key, tracking_hash, incident_id, help_type, message, headcount, danger_reported,
                    contact_pref, location_mode, landmark, latitude, longitude, accuracy_m, observed_at, geom, status,
                    ai_label, ai_confidence, ai_reason, ai_model_version, received_at, waiting_started_at, expires_at,
                    submission_channel, source_language, translated_text, translation_source, additional_needs_json,
                    onset_at, onset_confidence, accessibility_support, low_bandwidth, offline_queued, client_queued_at, version)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, NULL, NULL, %s,
                           NULL, 'received', %s, %s, %s, %s, %s, %s, %s,
                           %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1)""",
                (
                    rid, body.idempotency_key, t_hash, body.incident_id, body.help_type, body.message, body.headcount,
                    body.danger_reported, body.contact_pref, body.location_mode, body.landmark,
                    body.observed_at,
                    ai["label"], ai["confidence"], ai["reason"], ai["model_version"],
                    now, now, expires_at,
                    body.submission_channel, src_lang, body.translated_text, body.translation_source,
                    needs_json, body.onset_at, body.onset_confidence, body.accessibility_support,
                    bool(body.low_bandwidth), bool(body.offline_queued), body.client_queued_at,
                ),
            )
        # Store multi-need records separately (primary + self-reported additional needs + non-binding cues)
        primary_need = "medical_request" if body.help_type == "medical" else ("blocked_access" if body.help_type == "road_hazard" else ("evacuation" if body.help_type == "evacuation" else "other"))
        for nc in dict.fromkeys([primary_need, *body.additional_needs]):
            q(
                "INSERT INTO report_needs (id, report_id, need_category, source, created_at) VALUES (%s,%s,%s,'self_reported',%s)",
                (store.new_id("need"), rid, nc, now),
            )
        for sp in cues.get("spans", []):
            if sp["need"] not in body.additional_needs and sp["need"] != primary_need:
                q(
                    "INSERT INTO report_needs (id, report_id, need_category, source, evidence_span, created_at) VALUES (%s,%s,%s,'model_suggestion',%s,%s)",
                    (store.new_id("need"), rid, sp["need"], sp["span"], now),
                )
        if body.incident_id:
            rep_row = dict(q("SELECT * FROM citizen_reports WHERE id=%s", (rid,)).fetchone())
            sos_verify_service.verify_single_report(q, report=rep_row, incident_id=body.incident_id, propagate=True)
        store.record_audit(
            q,
            actor_user_id=None,
            actor_role="citizen",
            incident_id=body.incident_id,
            action="report.received",
            entity_type="citizen_report",
            entity_id=rid,
            details={
                "help_type": body.help_type,
                "location_mode": body.location_mode,
                "danger_reported": body.danger_reported,
                "channel": body.submission_channel,
                "offline_queued": bool(body.offline_queued),
                "low_bandwidth": bool(body.low_bandwidth),
            },
        )
        pending_evts = [
            {
                "event_type": "report.received",
                "scope_type": "incident" if body.incident_id else "staff",
                "scope_id": body.incident_id or "all",
                "entity_type": "citizen_report",
                "entity_id": rid,
                "entity_version": 1,
                "payload": {"help_type": body.help_type, "danger_reported": body.danger_reported, "offline_queued": bool(body.offline_queued)},
            }
        ]
        if body.danger_reported:
            pending_evts.append(
                {
                    "event_type": "review.required",
                    "scope_type": "incident" if body.incident_id else "staff",
                    "scope_id": body.incident_id or "all",
                    "entity_type": "citizen_report",
                    "entity_id": rid,
                    "entity_version": 1,
                    "payload": {"reason": "self_reported_immediate_danger"},
                }
            )
        events = _commit_events(q, pending_evts)
    HUB.notify(events)
    return {"id": rid, "status": "received", "received_at": now}


@app.post("/api/track")
def track_report(body: TrackIn, request: Request):
    PUBLIC_LIMITER.check(f"track:{_client_ip(request)}")
    t_hash = auth.hash_token(body.tracking_secret)
    with store.connect(False) as q:
        r = q(
            "SELECT id, help_type, status, received_at, acknowledged_at, reviewed_at, version FROM citizen_reports WHERE tracking_hash=%s",
            (t_hash,),
        ).fetchone()
        if not r:
            raise HTTPException(404, "No report found for this tracking credential")
        link = q(
            """SELECT m.id AS mission_id, m.status AS mission_status, m.updated_at AS mission_updated_at
               FROM report_links rl
               JOIN missions m ON m.id = rl.mission_id
               WHERE rl.report_id=%s
               ORDER BY rl.created_at DESC LIMIT 1""",
            (r["id"],),
        ).fetchone()
        assignment_status = None
        if link:
            asgn = q(
                "SELECT status, assigned_at, acknowledged_at, completed_at FROM assignments WHERE mission_id=%s ORDER BY assigned_at DESC LIMIT 1",
                (link["mission_id"],),
            ).fetchone()
            if asgn:
                assignment_status = asgn["status"]
    stage = "received"
    if r["status"] == "resolved" or assignment_status == "completed":
        stage = "completed"
    elif link and link["mission_status"] in ("held", "pending_checks"):
        stage = "delayed"
    elif assignment_status in ("accepted", "pending_ack"):
        stage = "assigned"
    elif r["reviewed_at"] or r["acknowledged_at"] or r["status"] in ("reviewed", "linked"):
        stage = "under_review"
    return {
        "id": r["id"],
        "help_type": r["help_type"],
        "status": r["status"],
        "citizen_stage": stage,
        "received_at": str(r["received_at"]),
        "acknowledged_at": str(r["acknowledged_at"]) if r.get("acknowledged_at") else None,
        "reviewed_at": str(r["reviewed_at"]) if r["reviewed_at"] else None,
        "mission_status": link["mission_status"] if link else None,
        "assignment_status": assignment_status,
        "version": r["version"],
    }


@app.get("/api/citizen/geo-cache")
def citizen_geo_cache(request: Request):
    """Anonymized public geographical cache (viewport, verified sites, and community centroids) for offline Citizen PWA."""
    PUBLIC_LIMITER.check(f"geo_cache:{_client_ip(request)}")
    cfg = store.settings()
    viewport = {
        "lat": float(cfg.get("MAP_DEFAULT_LAT", "19.2390")),
        "lon": float(cfg.get("MAP_DEFAULT_LON", "73.1300")),
        "zoom": int(cfg.get("MAP_DEFAULT_ZOOM", "13")),
    }
    with store.connect(False) as q:
        incidents = q(
            "SELECT id, title, severity, area_name, center_lat, center_lon, updated_at FROM incidents WHERE status='active' ORDER BY created_at DESC LIMIT 20"
        ).fetchall()
        sites = q(
            "SELECT id, incident_id, name, site_type, latitude, longitude, receiving_authorized FROM sites WHERE latitude IS NOT NULL AND longitude IS NOT NULL ORDER BY name ASC LIMIT 100"
        ).fetchall()
        comm_rows = q(
            "SELECT id, incident_id, name, latitude, longitude FROM communities ORDER BY name ASC LIMIT 100"
        ).fetchall()
        sf_rows = q(
            "SELECT incident_id, community_id, name, geometry_geojson FROM settlement_features ORDER BY name ASC LIMIT 150"
        ).fetchall()

    communities_out: list[dict] = [
        {
            "incident_id": c["incident_id"],
            "community_id": c["id"],
            "name": c["name"],
            "centroid_lat": float(c["latitude"]),
            "centroid_lon": float(c["longitude"]),
        }
        for c in comm_rows
    ]
    seen_comm = {(c["incident_id"], c["name"]) for c in communities_out}
    if sf_rows:
        from shapely.geometry import shape as _shp

        for sf in sf_rows:
            if (sf["incident_id"], sf["name"]) in seen_comm:
                continue
            try:
                pt = _shp(json.loads(sf["geometry_geojson"])).centroid
                communities_out.append(
                    {
                        "incident_id": sf["incident_id"],
                        "community_id": sf["community_id"],
                        "name": sf["name"],
                        "centroid_lat": round(float(pt.y), 6),
                        "centroid_lon": round(float(pt.x), 6),
                    }
                )
                seen_comm.add((sf["incident_id"], sf["name"]))
            except Exception:
                continue
    return {
        "cached_at": store.utcnow_iso(),
        "viewport": viewport,
        "incidents": [
            {
                "id": r["id"],
                "title": r["title"],
                "severity": r["severity"],
                "area_name": r["area_name"],
                "center_lat": float(r["center_lat"]) if r.get("center_lat") is not None else None,
                "center_lon": float(r["center_lon"]) if r.get("center_lon") is not None else None,
            }
            for r in incidents
        ],
        "sites": [
            {
                "id": s["id"],
                "incident_id": s["incident_id"],
                "name": s["name"],
                "site_type": s["site_type"],
                "latitude": float(s["latitude"]),
                "longitude": float(s["longitude"]),
                "receiving_authorized": bool(s.get("receiving_authorized")),
            }
            for s in sites
        ],
        "communities": communities_out,
        "privacy_notice": "Public reference landmarks and shelters only. Contains zero citizen reports or contact details.",
    }


@app.post("/api/reports/{report_id}/audio")
async def upload_report_audio(
    report_id: str,
    request: Request,
    tracking_secret: str = Form(...),
    idempotency_key: str = Form(...),
    duration_s: float | None = Form(None),
    file: UploadFile = File(...),
):
    """Separate citizen voice attachment upload authenticated via tracking_secret so audio never delays urgent text SOS."""
    PUBLIC_LIMITER.check(f"audio:{_client_ip(request)}")
    if len(tracking_secret) < 32 or len(idempotency_key) < 16:
        raise HTTPException(422, "Valid tracking_secret and idempotency_key are required")
    content_type = (file.content_type or "audio/webm").split(";")[0].strip().lower()
    if not content_type.startswith("audio/"):
        raise HTTPException(415, "Only audio/* attachments are allowed")
    raw = await file.read()
    if not raw:
        raise HTTPException(422, "Audio recording cannot be empty")
    if len(raw) > 2 * 1024 * 1024:
        raise HTTPException(413, "Audio attachment exceeds 2 MB low-bandwidth cap")
    sha = hashlib.sha256(raw).hexdigest()
    t_hash = auth.hash_token(tracking_secret)
    now = store.utcnow_iso()

    with store.connect(True) as q:
        rep = q("SELECT id, incident_id, tracking_hash, version FROM citizen_reports WHERE id=%s", (report_id,)).fetchone()
        if not rep:
            raise HTTPException(404, "Report not found")
        if rep["tracking_hash"] != t_hash:
            raise HTTPException(403, "Invalid tracking credential for audio upload")
        existing = q("SELECT * FROM citizen_report_audio WHERE idempotency_key=%s", (idempotency_key,)).fetchone()
        if existing:
            if existing["sha256"] != sha or existing["report_id"] != report_id:
                raise HTTPException(409, "Audio idempotency key reused with different content")
            return {
                "id": existing["id"],
                "report_id": report_id,
                "mime_type": existing["mime_type"],
                "byte_size": int(existing["byte_size"]),
                "duration_s": float(existing["duration_s"]) if existing.get("duration_s") is not None else None,
                "sha256": existing["sha256"],
                "duplicate_skipped": True,
            }

        audio_dir = store.ROOT / "artifacts" / "sos_audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        ext = "webm" if "webm" in content_type else ("ogg" if "ogg" in content_type else ("wav" if "wav" in content_type else "m4a"))
        aid = store.new_id("aud")
        dest = audio_dir / f"{aid}.{ext}"
        dest.write_bytes(raw)

        q(
            """INSERT INTO citizen_report_audio
               (id, report_id, idempotency_key, storage_path, mime_type, byte_size, sha256, duration_s, created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (aid, report_id, idempotency_key, str(dest), content_type, len(raw), sha, duration_s, now),
        )
        store.record_audit(
            q,
            actor_user_id=None,
            actor_role="citizen",
            incident_id=rep.get("incident_id"),
            action="report.audio_attached",
            entity_type="citizen_report",
            entity_id=report_id,
            details={"audio_id": aid, "byte_size": len(raw), "mime_type": content_type},
        )
        events = _commit_events(
            q,
            [
                {
                    "event_type": "report.audio_attached",
                    "scope_type": "incident" if rep.get("incident_id") else "staff",
                    "scope_id": rep.get("incident_id") or "all",
                    "entity_type": "citizen_report",
                    "entity_id": report_id,
                    "entity_version": int(rep["version"]),
                    "payload": {"audio_id": aid, "byte_size": len(raw)},
                }
            ],
        )
    HUB.notify(events)
    return {
        "id": aid,
        "report_id": report_id,
        "mime_type": content_type,
        "byte_size": len(raw),
        "duration_s": duration_s,
        "sha256": sha,
        "duplicate_skipped": False,
    }


@app.get("/api/reports/{report_id}/audio")
def download_report_audio(report_id: str, user=Depends(auth.require_roles("admin", "command"))):
    with store.connect(False) as q:
        rep = q("SELECT id, incident_id FROM citizen_reports WHERE id=%s", (report_id,)).fetchone()
        if not rep:
            raise HTTPException(404, "Report not found")
        if rep.get("incident_id"):
            auth.check_incident_access(q, user, rep["incident_id"])
        row = q(
            "SELECT * FROM citizen_report_audio WHERE report_id=%s ORDER BY created_at DESC LIMIT 1",
            (report_id,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "No voice recording attached")
    p = Path(row["storage_path"])
    if not p.is_file():
        raise HTTPException(404, "Audio file unavailable on storage")
    return FileResponse(p, media_type=row["mime_type"], headers={"Cache-Control": "no-store"})


# --- Incidents, Reports Review & Missions ---


@app.get("/api/incidents")
def list_incidents(user=Depends(auth.current_user)):
    with store.connect(False) as q:
        if user["role"] == "admin":
            rows = q("SELECT * FROM incidents ORDER BY created_at DESC").fetchall()
        else:
            rows = q(
                """SELECT i.* FROM incidents i
                   JOIN incident_memberships m ON m.incident_id = i.id
                   WHERE m.user_id=%s ORDER BY i.created_at DESC""",
                (user["id"],),
            ).fetchall()
    return {"incidents": [dict(r) for r in rows]}


@app.post("/api/incidents")
def create_incident(body: IncidentIn, user=Depends(auth.require_roles("admin", "command"))):
    geo.validate_coords(body.center_lat, body.center_lon)
    iid = store.new_id("inc")
    now = store.utcnow_iso()
    with store.connect(True) as q:
        if body.center_lat is not None and body.center_lon is not None:
            q(
                """INSERT INTO incidents (id, title, status, severity, area_name, center_lat, center_lon, geom, created_by, created_at, updated_at, version)
                   VALUES (%s, %s, 'active', %s, %s, %s, %s, ST_SetSRID(ST_MakePoint(%s, %s), 4326), %s, %s, %s, 1)""",
                (iid, body.title, body.severity, body.area_name, body.center_lat, body.center_lon, body.center_lon, body.center_lat, user["id"], now, now),
            )
        else:
            q(
                """INSERT INTO incidents (id, title, status, severity, area_name, center_lat, center_lon, geom, created_by, created_at, updated_at, version)
                   VALUES (%s, %s, 'active', %s, %s, NULL, NULL, NULL, %s, %s, %s, 1)""",
                (iid, body.title, body.severity, body.area_name, user["id"], now, now),
            )
        q(
            """INSERT INTO incident_memberships (id, incident_id, user_id, role, created_at)
               VALUES (%s, %s, %s, %s, %s)""",
            (store.new_id("mem"), iid, user["id"], "command" if user["role"] == "admin" else user["role"], now),
        )
        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=iid,
            action="incident.created",
            entity_type="incident",
            entity_id=iid,
            details={"title": body.title, "area_name": body.area_name},
        )
        events = _commit_events(
            q,
            [
                {
                    "event_type": "incident.created",
                    "scope_type": "staff",
                    "scope_id": "all",
                    "entity_type": "incident",
                    "entity_id": iid,
                    "entity_version": 1,
                    "payload": {"title": body.title},
                }
            ],
        )
    HUB.notify(events)
    return {"id": iid, "title": body.title, "status": "active", "version": 1}


@app.post("/api/incidents/{incident_id}/members")
def grant_member(incident_id: str, body: MemberGrantIn, user=Depends(auth.require_roles("admin", "command"))):
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        mid = store.new_id("mem")
        now = store.utcnow_iso()
        q(
            """INSERT INTO incident_memberships (id, incident_id, user_id, role, created_at)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (incident_id, user_id) DO UPDATE SET role=EXCLUDED.role""",
            (mid, incident_id, body.user_id, body.role, now),
        )
        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=incident_id,
            action="membership.granted",
            entity_type="incident_membership",
            entity_id=mid,
            details={"user_id": body.user_id, "role": body.role},
        )
    return {"ok": True}


@app.get("/api/reports/unassigned")
def unassigned_reports(limit: int = 500, user=Depends(auth.require_roles("admin", "command"))):
    with store.connect(False) as q:
        rows = q(
            """SELECT id, incident_id, help_type, message, headcount, danger_reported, contact_pref,
                      location_mode, landmark, latitude, longitude, accuracy_m, observed_at, status,
                      ai_label, ai_confidence, ai_reason, ai_model_version, human_label, review_rationale,
                      confirmed_priority, acknowledged_at, waiting_started_at, received_at, version
               FROM citizen_reports
               WHERE incident_id IS NULL
               ORDER BY danger_reported DESC, COALESCE(waiting_started_at, received_at) ASC, id ASC LIMIT %s""",
            (max(1, min(limit, 2000)),),
        ).fetchall()
        items = [dict(r) for r in rows]
        for item in items:
            item["duplicate_suggestions"] = logic.find_duplicate_candidates(item, items)
    return {"reports": items}


@app.post("/api/reports/{report_id}/review")
def review_report(report_id: str, body: ReportReviewIn, user=Depends(auth.require_roles("admin", "command"))):
    now = store.utcnow_iso()
    with store.connect(True) as q:
        r = q("SELECT * FROM citizen_reports WHERE id=%s", (report_id,)).fetchone()
        if not r:
            raise HTTPException(404, "Report not found")
        if body.expected_version is not None and int(r["version"]) != body.expected_version:
            raise HTTPException(409, "Report version is stale; refresh queue state and retry.")
        if body.incident_id:
            auth.check_incident_access(q, user, body.incident_id)

        old_prio = r.get("confirmed_priority")
        new_prio = body.confirmed_priority
        is_downgrade = False
        if new_prio:
            old_rank = triage.PRIORITY_RANK.get(old_prio or ("critical" if r["danger_reported"] else ""), 0)
            if triage.PRIORITY_RANK[new_prio] < old_rank and (r["danger_reported"] or old_prio in ("critical", "high")):
                is_downgrade = True

        sec_req = bool(r.get("second_review_required"))
        sec_by = r.get("second_reviewed_by")
        sec_at = r.get("second_reviewed_at")
        if is_downgrade:
            if body.second_review and r.get("priority_assessor_id") and r["priority_assessor_id"] != user["id"]:
                sec_req = False
                sec_by = user["id"]
                sec_at = now
            else:
                sec_req = True
        elif body.second_review and sec_req:
            if r.get("priority_assessor_id") == user["id"]:
                raise HTTPException(409, "Second review must be performed by a different authorized reviewer.")
            sec_req = False
            sec_by = user["id"]
            sec_at = now

        new_v = int(r["version"]) + 1
        q(
            """UPDATE citizen_reports
               SET incident_id=COALESCE(%s, incident_id),
                   human_label=COALESCE(%s, human_label),
                   confirmed_priority=COALESCE(%s, confirmed_priority),
                   priority_reason=CASE WHEN %s IS NOT NULL THEN %s ELSE priority_reason END,
                   priority_assessor_id=CASE WHEN %s IS NOT NULL THEN %s ELSE priority_assessor_id END,
                   priority_reviewed_at=CASE WHEN %s IS NOT NULL THEN %s ELSE priority_reviewed_at END,
                   next_review_at=COALESCE(%s, next_review_at),
                   escalated_owner_id=COALESCE(%s, escalated_owner_id),
                   second_review_required=%s,
                   second_reviewed_by=%s,
                   second_reviewed_at=%s,
                   review_rationale=%s,
                   status=%s,
                   reviewed_by=%s,
                   reviewed_at=%s,
                   version=%s
               WHERE id=%s""",
            (
                body.incident_id,
                body.human_label,
                new_prio,
                new_prio,
                body.rationale,
                new_prio,
                user["id"],
                new_prio,
                now,
                body.next_review_at,
                body.escalated_owner_id,
                sec_req,
                sec_by,
                sec_at,
                body.rationale,
                body.status,
                user["id"],
                now,
                new_v,
                report_id,
            ),
        )
        inc_id = body.incident_id or r["incident_id"]
        if inc_id:
            if not q("SELECT id FROM sos_verifications WHERE report_id=%s", (report_id,)).fetchone():
                updated_rep = dict(q("SELECT * FROM citizen_reports WHERE id=%s", (report_id,)).fetchone())
                sos_verify_service.verify_single_report(
                    q,
                    report=updated_rep,
                    incident_id=inc_id,
                    actor_id=user["id"],
                    actor_role=user["role"],
                    propagate=True,
                )
        triage._record_report_revision(
            q,
            report_id=report_id,
            incident_id=inc_id,
            rev_num=new_v,
            change_type="priority_downgrade_review" if is_downgrade else "reviewed",
            prev={"status": r["status"], "confirmed_priority": old_prio, "second_review_required": bool(r.get("second_review_required"))},
            nxt={"status": body.status, "confirmed_priority": new_prio or old_prio, "second_review_required": sec_req},
            rationale=body.rationale,
            user=user,
        )
        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=inc_id,
            action="priority.reviewed" if new_prio else "report.reviewed",
            entity_type="citizen_report",
            entity_id=report_id,
            rationale=body.rationale,
            details={"status": body.status, "human_label": body.human_label, "confirmed_priority": new_prio, "second_review_required": sec_req},
        )
        pending = [
            {
                "event_type": "priority.reviewed" if new_prio else "report.reviewed",
                "scope_type": "incident" if inc_id else "staff",
                "scope_id": inc_id or "all",
                "entity_type": "citizen_report",
                "entity_id": report_id,
                "entity_version": new_v,
                "payload": {"status": body.status, "confirmed_priority": new_prio, "second_review_required": sec_req},
            },
            {
                "event_type": "citizen.report_updated",
                "scope_type": "citizen",
                "scope_id": report_id,
                "entity_type": "citizen_report",
                "entity_id": report_id,
                "entity_version": new_v,
                "payload": {"status": body.status},
            },
        ]
        events = _commit_events(q, pending)
    HUB.notify(events)
    return {"id": report_id, "status": body.status, "confirmed_priority": new_prio or old_prio, "second_review_required": sec_req, "version": new_v}


@app.post("/api/incidents/{incident_id}/missions")
def create_mission(incident_id: str, body: MissionIn, user=Depends(auth.require_roles("admin", "command"))):
    geo.validate_coords(body.latitude, body.longitude)
    mid = store.new_id("mis")
    now = store.utcnow_iso()
    initial_status = "pending_checks" if body.requirements else "ready"
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        if body.latitude is not None and body.longitude is not None:
            q(
                """INSERT INTO missions
                   (id, incident_id, site_id, title, location_name, urgency, verified_headcount, reported_headcount,
                    required_vehicle, latitude, longitude, geom, status, rationale, created_by, created_at, updated_at, version)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, ST_SetSRID(ST_MakePoint(%s, %s), 4326), %s, %s, %s, %s, %s, 1)""",
                (
                    mid, incident_id, body.site_id, body.title, body.location_name, body.urgency,
                    body.verified_headcount, body.reported_headcount, body.required_vehicle,
                    body.latitude, body.longitude, body.longitude, body.latitude,
                    initial_status, body.rationale, user["id"], now, now,
                ),
            )
        else:
            q(
                """INSERT INTO missions
                   (id, incident_id, site_id, title, location_name, urgency, verified_headcount, reported_headcount,
                    required_vehicle, latitude, longitude, geom, status, rationale, created_by, created_at, updated_at, version)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, NULL, NULL, %s, %s, %s, %s, %s, 1)""",
                (
                    mid, incident_id, body.site_id, body.title, body.location_name, body.urgency,
                    body.verified_headcount, body.reported_headcount, body.required_vehicle,
                    initial_status, body.rationale, user["id"], now, now,
                ),
            )
        for req in body.requirements:
            q(
                """INSERT INTO mission_requirements
                   (id, mission_id, check_key, check_type, description, edge_id, site_id, status, requested_from_team_id, version)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, 'unknown', %s, 1)""",
                (
                    store.new_id("req"), mid, req.check_key, req.check_type, req.description,
                    req.edge_id, req.site_id, req.requested_from_team_id,
                ),
            )
        pending = [
            {
                "event_type": "mission.created",
                "scope_type": "incident",
                "scope_id": incident_id,
                "entity_type": "mission",
                "entity_id": mid,
                "entity_version": 1,
                "payload": {"status": initial_status, "urgency": body.urgency},
            }
        ]
        for idx, rep_id in enumerate(body.report_ids):
            rep = q("SELECT * FROM citizen_reports WHERE id=%s", (rep_id,)).fetchone()
            if not rep:
                raise HTTPException(404, f"Report {rep_id} not found")
            ltype = "primary" if idx == 0 else "duplicate"
            q(
                """INSERT INTO report_links (id, report_id, mission_id, incident_id, link_type, rationale, linked_by, created_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (store.new_id("lnk"), rep_id, mid, incident_id, ltype, body.rationale, user["id"], now),
            )
            rv = int(rep["version"]) + 1
            q(
                "UPDATE citizen_reports SET incident_id=%s, status='linked', reviewed_by=COALESCE(reviewed_by,%s), reviewed_at=COALESCE(reviewed_at,%s), version=%s WHERE id=%s",
                (incident_id, user["id"], now, rv, rep_id),
            )
            pending.append(
                {
                    "event_type": "citizen.report_updated",
                    "scope_type": "citizen",
                    "scope_id": rep_id,
                    "entity_type": "citizen_report",
                    "entity_id": rep_id,
                    "entity_version": rv,
                    "payload": {"status": "linked", "mission_status": initial_status},
                }
            )
        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=incident_id,
            action="mission.created",
            entity_type="mission",
            entity_id=mid,
            rationale=body.rationale,
            details={"title": body.title, "linked_reports": len(body.report_ids)},
        )
        events = _commit_events(q, pending)
    HUB.notify(events)
    return {"id": mid, "status": initial_status, "version": 1}


@app.post("/api/missions/{mission_id}/link-report")
def link_report(mission_id: str, body: LinkReportIn, user=Depends(auth.require_roles("admin", "command"))):
    now = store.utcnow_iso()
    with store.connect(True) as q:
        m = q("SELECT * FROM missions WHERE id=%s", (mission_id,)).fetchone()
        if not m:
            raise HTTPException(404, "Mission not found")
        auth.check_incident_access(q, user, m["incident_id"])
        rep = q("SELECT * FROM citizen_reports WHERE id=%s", (body.report_id,)).fetchone()
        if not rep:
            raise HTTPException(404, "Report not found")
        q(
            """INSERT INTO report_links (id, report_id, mission_id, incident_id, link_type, rationale, linked_by, created_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (report_id, mission_id) DO UPDATE SET link_type=EXCLUDED.link_type, rationale=EXCLUDED.rationale""",
            (store.new_id("lnk"), body.report_id, mission_id, m["incident_id"], body.link_type, body.rationale, user["id"], now),
        )
        rv = int(rep["version"]) + 1
        q("UPDATE citizen_reports SET incident_id=%s, status='linked', version=%s WHERE id=%s", (m["incident_id"], rv, body.report_id))
        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=m["incident_id"],
            action="report.linked",
            entity_type="report_link",
            entity_id=body.report_id,
            rationale=body.rationale,
            details={"mission_id": mission_id, "link_type": body.link_type},
        )
        events = _commit_events(
            q,
            [
                {
                    "event_type": "citizen.report_updated",
                    "scope_type": "citizen",
                    "scope_id": body.report_id,
                    "entity_type": "citizen_report",
                    "entity_id": body.report_id,
                    "entity_version": rv,
                    "payload": {"status": "linked", "mission_status": m["status"]},
                }
            ],
        )
    HUB.notify(events)
    return {"ok": True}


@app.post("/api/missions/{mission_id}/requirements")
def add_requirement(mission_id: str, body: RequirementIn, user=Depends(auth.require_roles("admin", "command"))):
    with store.connect(True) as q:
        m = q("SELECT * FROM missions WHERE id=%s", (mission_id,)).fetchone()
        if not m:
            raise HTTPException(404, "Mission not found")
        auth.check_incident_access(q, user, m["incident_id"])
        rid = store.new_id("req")
        q(
            """INSERT INTO mission_requirements
               (id, mission_id, check_key, check_type, description, edge_id, site_id, status, requested_from_team_id, version)
               VALUES (%s, %s, %s, %s, %s, %s, %s, 'unknown', %s, 1)""",
            (rid, mission_id, body.check_key, body.check_type, body.description, body.edge_id, body.site_id, body.requested_from_team_id),
        )
        if m["status"] == "ready":
            q("UPDATE missions SET status='pending_checks', version=version+1 WHERE id=%s", (mission_id,))
        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=m["incident_id"],
            action="requirement.added",
            entity_type="mission_requirement",
            entity_id=rid,
            details={"mission_id": mission_id, "check_key": body.check_key},
        )
        events = _commit_events(
            q,
            [
                {
                    "event_type": "requirement.added",
                    "scope_type": "incident",
                    "scope_id": m["incident_id"],
                    "entity_type": "mission_requirement",
                    "entity_id": rid,
                    "entity_version": 1,
                    "payload": {"mission_id": mission_id},
                }
            ],
        )
    HUB.notify(events)
    return {"id": rid, "status": "unknown", "version": 1}


@app.post("/api/requirements/{req_id}/verify")
def verify_requirement(req_id: str, body: VerifyRequirementIn, user=Depends(auth.require_roles("admin", "command", "rescue"))):
    now_dt = store.utcnow()
    now = now_dt.isoformat(timespec="milliseconds")
    with store.connect(True) as q:
        r = q("SELECT * FROM mission_requirements WHERE id=%s", (req_id,)).fetchone()
        if not r:
            raise HTTPException(404, "Requirement not found")
        if int(r["version"]) != body.version:
            raise HTTPException(409, "Requirement version conflict; refresh and try again.")
        m = q("SELECT * FROM missions WHERE id=%s", (r["mission_id"],)).fetchone()
        auth.check_incident_access(q, user, m["incident_id"])
        if user["role"] == "rescue":
            team = q("SELECT id FROM teams WHERE user_id=%s", (user["id"],)).fetchone()
            if not team or r["requested_from_team_id"] != team["id"]:
                raise HTTPException(403, "Responders may update only checks requested from their team.")

        new_v = int(r["version"]) + 1
        q(
            """UPDATE mission_requirements
               SET status=%s, notes=%s, expires_at=%s, requested_from_team_id=COALESCE(%s, requested_from_team_id),
                   verified_by=%s, verified_at=%s, version=%s
               WHERE id=%s""",
            (body.status, body.notes, body.expires_at, body.requested_from_team_id, user["id"], now, new_v, req_id),
        )
        # Re-evaluate mission status if currently pending_checks/ready/held
        all_reqs = q("SELECT * FROM mission_requirements WHERE mission_id=%s", (m["id"],)).fetchall()
        all_ok = all(planner._is_requirement_confirmed(x, now_dt) for x in all_reqs)
        m_status = m["status"]
        m_ver = int(m["version"])
        if m_status in ("pending_checks", "ready", "held"):
            next_m_status = "ready" if all_ok else "pending_checks"
            if next_m_status != m_status:
                m_ver += 1
                q("UPDATE missions SET status=%s, updated_at=%s, version=%s WHERE id=%s", (next_m_status, now, m_ver, m["id"]))
                m_status = next_m_status

        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=m["incident_id"],
            action="requirement.updated",
            entity_type="mission_requirement",
            entity_id=req_id,
            rationale=body.notes,
            details={"check_key": r["check_key"], "status": body.status},
        )
        events = _commit_events(
            q,
            [
                {
                    "event_type": "requirement.updated",
                    "scope_type": "incident",
                    "scope_id": m["incident_id"],
                    "entity_type": "mission_requirement",
                    "entity_id": req_id,
                    "entity_version": new_v,
                    "payload": {"mission_id": m["id"], "mission_status": m_status},
                }
            ],
        )
    HUB.notify(events)
    return {"id": req_id, "status": body.status, "mission_status": m_status, "version": new_v}


@app.post("/api/missions/{mission_id}/compute-route")
def compute_mission_route(mission_id: str, body: ComputeRouteIn, user=Depends(auth.require_roles("admin", "command"))):
    with store.connect(True) as q:
        m = q("SELECT * FROM missions WHERE id=%s", (mission_id,)).fetchone()
        if not m:
            raise HTTPException(404, "Mission not found")
        auth.check_incident_access(q, user, m["incident_id"])
        dlat = body.dest_lat if body.dest_lat is not None else m["latitude"]
        dlon = body.dest_lon if body.dest_lon is not None else m["longitude"]
        if dlat is None or dlon is None:
            raise HTTPException(422, "Mission destination coordinates required to compute route.")
        res = routing.compute_route(
            q,
            origin_lat=body.origin_lat,
            origin_lon=body.origin_lon,
            dest_lat=dlat,
            dest_lon=dlon,
            vehicle_type=m["required_vehicle"],
        )
        if not res["ok"]:
            return {"ok": False, "reason": res["reason"]}
        rv = routing.save_route_version(q, mission_id=mission_id, incident_id=m["incident_id"], route=res)
        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=m["incident_id"],
            action="route.computed",
            entity_type="route_version",
            entity_id=rv["id"],
            details={"mission_id": mission_id, "distance_m": rv["distance_m"]},
        )
        events = _commit_events(
            q,
            [
                {
                    "event_type": "route.computed",
                    "scope_type": "incident",
                    "scope_id": m["incident_id"],
                    "entity_type": "route_version",
                    "entity_id": rv["id"],
                    "entity_version": rv["version_num"],
                    "payload": {"mission_id": mission_id},
                }
            ],
        )
    HUB.notify(events)
    return {"ok": True, "route": rv}


@app.post("/api/missions/{mission_id}/approve")
def approve_mission(mission_id: str, body: ApproveMissionIn, user=Depends(auth.require_roles("admin", "command"))):
    now_dt = store.utcnow()
    now = now_dt.isoformat(timespec="milliseconds")
    with store.connect(True) as q:
        m = q("SELECT * FROM missions WHERE id=%s", (mission_id,)).fetchone()
        if not m:
            raise HTTPException(404, "Mission not found")
        auth.check_incident_access(q, user, m["incident_id"])
        if int(m["version"]) != body.version:
            raise HTTPException(409, "Mission version conflict; refresh and retry.")
        if m["status"] not in ("ready", "held", "pending_checks"):
            raise HTTPException(409, f"Cannot approve mission in status '{m['status']}'")
        reqs = q("SELECT * FROM mission_requirements WHERE mission_id=%s", (mission_id,)).fetchall()
        unmet = [r["check_key"] for r in reqs if not planner._is_requirement_confirmed(r, now_dt)]
        if unmet:
            raise HTTPException(409, f"Confirm required checks before approval: {', '.join(unmet)}")
        new_v = int(m["version"]) + 1
        q(
            "UPDATE missions SET status='approved', approved_by=%s, approved_at=%s, updated_at=%s, version=%s WHERE id=%s",
            (user["id"], now, now, new_v, mission_id),
        )
        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=m["incident_id"],
            action="mission.approved",
            entity_type="mission",
            entity_id=mission_id,
            rationale=body.rationale,
        )
        pending = [
            {
                "event_type": "mission.approved",
                "scope_type": "incident",
                "scope_id": m["incident_id"],
                "entity_type": "mission",
                "entity_id": mission_id,
                "entity_version": new_v,
                "payload": {"status": "approved"},
            }
        ]
        for lnk in q("SELECT report_id FROM report_links WHERE mission_id=%s", (mission_id,)).fetchall():
            pending.append(
                {
                    "event_type": "citizen.report_updated",
                    "scope_type": "citizen",
                    "scope_id": lnk["report_id"],
                    "entity_type": "mission",
                    "entity_id": mission_id,
                    "entity_version": new_v,
                    "payload": {"mission_status": "approved"},
                }
            )
        events = _commit_events(q, pending)
    HUB.notify(events)
    return {"id": mission_id, "status": "approved", "version": new_v}


# --- Teams & Rescue Assignments ---


@app.post("/api/incidents/{incident_id}/teams")
def create_team(incident_id: str, body: TeamIn, user=Depends(auth.require_roles("admin", "command"))):
    geo.validate_coords(body.last_lat, body.last_lon)
    tid = store.new_id("tm")
    now = store.utcnow_iso()
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        if body.last_lat is not None and body.last_lon is not None:
            q(
                """INSERT INTO teams (id, incident_id, user_id, name, role_type, vehicle_type, capacity, status,
                                      last_lat, last_lon, sharing_consent, geom, version, created_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, 'available', %s, %s, FALSE, ST_SetSRID(ST_MakePoint(%s, %s), 4326), 1, %s)""",
                (tid, incident_id, body.user_id, body.name, body.role_type, body.vehicle_type, body.capacity, body.last_lat, body.last_lon, body.last_lon, body.last_lat, now),
            )
        else:
            q(
                """INSERT INTO teams (id, incident_id, user_id, name, role_type, vehicle_type, capacity, status,
                                      sharing_consent, version, created_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, 'available', FALSE, 1, %s)""",
                (tid, incident_id, body.user_id, body.name, body.role_type, body.vehicle_type, body.capacity, now),
            )
        if body.user_id:
            q(
                """INSERT INTO incident_memberships (id, incident_id, user_id, role, created_at)
                   VALUES (%s, %s, %s, 'rescue', %s)
                   ON CONFLICT (incident_id, user_id) DO NOTHING""",
                (store.new_id("mem"), incident_id, body.user_id, now),
            )
        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=incident_id,
            action="team.created",
            entity_type="team",
            entity_id=tid,
            details={"name": body.name, "vehicle_type": body.vehicle_type, "capacity": body.capacity},
        )
        events = _commit_events(
            q,
            [
                {
                    "event_type": "team.created",
                    "scope_type": "incident",
                    "scope_id": incident_id,
                    "entity_type": "team",
                    "entity_id": tid,
                    "entity_version": 1,
                    "payload": {"name": body.name},
                }
            ],
        )
    HUB.notify(events)
    return {"id": tid, "name": body.name, "status": "available", "version": 1}


@app.post("/api/missions/{mission_id}/assign")
def assign_team(mission_id: str, body: AssignTeamIn, user=Depends(auth.require_roles("admin", "command"))):
    now = store.utcnow_iso()
    with store.connect(True) as q:
        m = q("SELECT * FROM missions WHERE id=%s", (mission_id,)).fetchone()
        if not m:
            raise HTTPException(404, "Mission not found")
        auth.check_incident_access(q, user, m["incident_id"])
        if int(m["version"]) != body.mission_version:
            raise HTTPException(409, "Mission version conflict; refresh and retry.")
        if m["status"] != "approved":
            raise HTTPException(409, "Mission must be approved by an authorized operator before assignment.")
        team = q("SELECT * FROM teams WHERE id=%s AND incident_id=%s", (body.team_id, m["incident_id"])).fetchone()
        if not team:
            raise HTTPException(404, "Team not found in this incident")
        if team["status"] != "available":
            raise HTTPException(409, f"Team is currently '{team['status']}' and unavailable.")
        if m["required_vehicle"] != "any" and team["vehicle_type"] != m["required_vehicle"] and team["vehicle_type"] != "any":
            raise HTTPException(409, "Team vehicle does not match mission vehicle requirement.")

        aid = store.new_id("asg")
        q(
            """INSERT INTO assignments
               (id, mission_id, team_id, incident_id, status, route_version_id, assigned_by, assigned_at, notes, version)
               VALUES (%s, %s, %s, %s, 'pending_ack', %s, %s, %s, %s, 1)""",
            (aid, mission_id, team["id"], m["incident_id"], m["active_route_id"], user["id"], now, body.notes),
        )
        m_ver = int(m["version"]) + 1
        q("UPDATE missions SET status='assigned', updated_at=%s, version=%s WHERE id=%s", (now, m_ver, mission_id))
        q("UPDATE teams SET status='assigned', version=version+1 WHERE id=%s", (team["id"],))
        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=m["incident_id"],
            action="assignment.created",
            entity_type="assignment",
            entity_id=aid,
            rationale=body.notes,
            details={"mission_id": mission_id, "team_id": team["id"]},
        )
        pending = [
            {
                "event_type": "assignment.created",
                "scope_type": "team",
                "scope_id": team["id"],
                "entity_type": "assignment",
                "entity_id": aid,
                "entity_version": 1,
                "payload": {"mission_id": mission_id},
            },
            {
                "event_type": "assignment.created",
                "scope_type": "incident",
                "scope_id": m["incident_id"],
                "entity_type": "assignment",
                "entity_id": aid,
                "entity_version": 1,
                "payload": {"mission_id": mission_id, "team_id": team["id"]},
            },
        ]
        for lnk in q("SELECT report_id FROM report_links WHERE mission_id=%s", (mission_id,)).fetchall():
            pending.append(
                {
                    "event_type": "citizen.report_updated",
                    "scope_type": "citizen",
                    "scope_id": lnk["report_id"],
                    "entity_type": "assignment",
                    "entity_id": aid,
                    "entity_version": 1,
                    "payload": {"mission_status": "assigned", "assignment_status": "pending_ack"},
                }
            )
        events = _commit_events(q, pending)
    HUB.notify(events)
    return {"id": aid, "status": "pending_ack", "version": 1}


@app.post("/api/assignments/{assignment_id}/respond")
def respond_assignment(assignment_id: str, body: AssignmentRespondIn, user=Depends(auth.require_roles("rescue", "command", "admin"))):
    now = store.utcnow_iso()
    with store.connect(True) as q:
        a = q("SELECT * FROM assignments WHERE id=%s", (assignment_id,)).fetchone()
        if not a:
            raise HTTPException(404, "Assignment not found")
        auth.check_incident_access(q, user, a["incident_id"])
        if user["role"] == "rescue":
            team = q("SELECT id, user_id FROM teams WHERE id=%s", (a["team_id"],)).fetchone()
            if team and team["user_id"] and team["user_id"] != user["id"]:
                raise HTTPException(403, "Assignment belongs to a different responder account.")
        if int(a["version"]) != body.version:
            raise HTTPException(409, "Stale assignment version; refresh and inspect updated state.")
        m = q("SELECT * FROM missions WHERE id=%s", (a["mission_id"],)).fetchone()
        if a["status"] == "held" or m["status"] == "held":
            raise HTTPException(409, "Assignment is held due to route or hazard change; command reassessment required.")
        if a["route_version_id"]:
            rv = q("SELECT status FROM route_versions WHERE id=%s", (a["route_version_id"],)).fetchone()
            if rv and rv["status"] != "valid":
                raise HTTPException(409, "Assigned route version has been invalidated.")

        new_v = int(a["version"]) + 1
        m_ver = int(m["version"]) + 1
        if body.action == "acknowledge":
            if a["status"] != "pending_ack":
                raise HTTPException(409, "Assignment is not awaiting acknowledgement.")
            next_a, next_m, next_t = "accepted", "in_progress", "en_route"
            q("UPDATE assignments SET status=%s, acknowledged_at=%s, notes=COALESCE(%s,notes), version=%s WHERE id=%s", (next_a, now, body.notes, new_v, assignment_id))
            q("UPDATE missions SET status=%s, updated_at=%s, version=%s WHERE id=%s", (next_m, now, m_ver, m["id"]))
            q("UPDATE teams SET status=%s, version=version+1 WHERE id=%s", (next_t, a["team_id"]))
            evt_type = "assignment.accepted"
        elif body.action == "arrive":
            if a["status"] != "accepted":
                raise HTTPException(409, "Assignment must be accepted before recording on-site arrival.")
            next_a, next_m, next_t = "accepted", m["status"], "en_route"
            q("UPDATE assignments SET arrived_at=COALESCE(arrived_at, %s), arrived_confirmed_by=%s, notes=COALESCE(%s,notes), version=%s WHERE id=%s", (now, user["id"], body.notes, new_v, assignment_id))
            evt_type = "assignment.arrived"
        elif body.action == "decline":
            if a["status"] != "pending_ack":
                raise HTTPException(409, "Only pending assignments can be declined.")
            next_a, next_m, next_t = "declined", "approved", "available"
            q("UPDATE assignments SET status=%s, notes=COALESCE(%s,notes), version=%s WHERE id=%s", (next_a, body.notes, new_v, assignment_id))
            q("UPDATE missions SET status=%s, updated_at=%s, version=%s WHERE id=%s", (next_m, now, m_ver, m["id"]))
            q("UPDATE teams SET status=%s, version=version+1 WHERE id=%s", (next_t, a["team_id"]))
            evt_type = "assignment.declined"
        elif body.action == "reassess":
            if a["status"] not in ("pending_ack", "accepted"):
                raise HTTPException(409, "Cannot request reassessment from current status.")
            next_a, next_m, next_t = "reassess_requested", "held", "available"
            q("UPDATE assignments SET status=%s, notes=COALESCE(%s,notes), version=%s WHERE id=%s", (next_a, body.notes, new_v, assignment_id))
            q("UPDATE missions SET status=%s, updated_at=%s, version=%s WHERE id=%s", (next_m, now, m_ver, m["id"]))
            q("UPDATE teams SET status=%s, version=version+1 WHERE id=%s", (next_t, a["team_id"]))
            evt_type = "assignment.reassess_requested"
        else:  # complete
            if a["status"] != "accepted":
                raise HTTPException(409, "Only an active accepted assignment can be completed.")
            next_a, next_m, next_t = "completed", "completed", "available"
            q("UPDATE assignments SET status=%s, completed_at=%s, notes=COALESCE(%s,notes), version=%s WHERE id=%s", (next_a, now, body.notes, new_v, assignment_id))
            q("UPDATE missions SET status=%s, updated_at=%s, version=%s WHERE id=%s", (next_m, now, m_ver, m["id"]))
            q("UPDATE teams SET status=%s, sharing_consent=FALSE, version=version+1 WHERE id=%s", (next_t, a["team_id"]))
            evt_type = "assignment.completed"

        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=a["incident_id"],
            action=evt_type,
            entity_type="assignment",
            entity_id=assignment_id,
            rationale=body.notes,
        )
        pending = [
            {
                "event_type": evt_type,
                "scope_type": "incident",
                "scope_id": a["incident_id"],
                "entity_type": "assignment",
                "entity_id": assignment_id,
                "entity_version": new_v,
                "payload": {"mission_id": m["id"], "status": next_a},
            }
        ]
        for lnk in q("SELECT report_id FROM report_links WHERE mission_id=%s", (m["id"],)).fetchall():
            if next_a == "completed":
                q("UPDATE citizen_reports SET status='resolved', version=version+1 WHERE id=%s", (lnk["report_id"],))
            pending.append(
                {
                    "event_type": "citizen.report_updated",
                    "scope_type": "citizen",
                    "scope_id": lnk["report_id"],
                    "entity_type": "assignment",
                    "entity_id": assignment_id,
                    "entity_version": new_v,
                    "payload": {"mission_status": next_m, "assignment_status": next_a},
                }
            )
        events = _commit_events(q, pending)
    HUB.notify(events)
    return {"id": assignment_id, "status": next_a, "mission_status": next_m, "version": new_v}


@app.post("/api/teams/{team_id}/location")
def update_team_location(team_id: str, body: TeamLocationIn, user=Depends(auth.require_roles("rescue", "admin"))):
    geo.validate_coords(body.latitude, body.longitude)
    now = store.utcnow_iso()
    with store.connect(True) as q:
        team = q("SELECT * FROM teams WHERE id=%s", (team_id,)).fetchone()
        if not team:
            raise HTTPException(404, "Team not found")
        if team["incident_id"]:
            auth.check_incident_access(q, user, team["incident_id"])
        if user["role"] == "rescue" and team["user_id"] and team["user_id"] != user["id"]:
            raise HTTPException(403, "Cannot update location for a different responder team.")
        if body.sharing_consent:
            active = q(
                "SELECT id FROM assignments WHERE team_id=%s AND status='accepted'",
                (team_id,),
            ).fetchone()
            if not active:
                raise HTTPException(409, "Location sharing is only allowed during an active accepted assignment.")
            if body.latitude is None:
                raise HTTPException(422, "Coordinates required when enabling location sharing.")
            q(
                """UPDATE teams SET sharing_consent=TRUE, last_lat=%s, last_lon=%s, last_accuracy_m=%s,
                          last_fix_at=%s, geom=ST_SetSRID(ST_MakePoint(%s, %s), 4326), version=version+1
                   WHERE id=%s""",
                (body.latitude, body.longitude, body.accuracy_m, body.observed_at or now, body.longitude, body.latitude, team_id),
            )
            if team["incident_id"]:
                events = _commit_events(
                    q,
                    [
                        {
                            "event_type": "team.position.updated",
                            "scope_type": "incident",
                            "scope_id": team["incident_id"],
                            "entity_type": "team",
                            "entity_id": team_id,
                            "entity_version": int(team["version"]) + 1,
                        }
                    ],
                )
            else:
                events = []
        else:
            q("UPDATE teams SET sharing_consent=FALSE, version=version+1 WHERE id=%s", (team_id,))
            events = []
    HUB.notify(events)
    return {"ok": True, "sharing_consent": body.sharing_consent}


# --- Road Observations & Route Invalidation ---


@app.post("/api/road-observations")
def record_road_observation(body: RoadObservationIn, user=Depends(auth.require_roles("admin", "command", "rescue"))):
    geo.validate_coords(body.latitude, body.longitude)
    if body.status == "passable" and body.confidence == "confirmed" and user["role"] not in ("admin", "command"):
        raise HTTPException(403, "Authorized command/admin inspection required to confirm reopening.")
    effective_confidence = body.confidence
    if body.status in ("closed", "flooded", "obstructed") and body.confidence == "confirmed" and user["role"] not in ("admin", "command"):
        effective_confidence = "reported"
    now = store.utcnow_iso()
    oid = store.new_id("robs")
    with store.connect(True) as q:
        if body.incident_id:
            auth.check_incident_access(q, user, body.incident_id)
        verified_by = user["id"] if effective_confidence == "confirmed" and user["role"] in ("admin", "command") else None
        verified_at = now if verified_by else None
        if body.latitude is not None and body.longitude is not None:
            q(
                """INSERT INTO road_observations
                   (id, edge_id, incident_id, status, confidence, vehicle_limit, latitude, longitude, geom,
                    observed_at, expires_at, notes, reported_by, verified_by, verified_at, version)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, ST_SetSRID(ST_MakePoint(%s, %s), 4326), %s, %s, %s, %s, %s, %s, 1)""",
                (
                    oid, body.edge_id, body.incident_id, body.status, effective_confidence, body.vehicle_limit,
                    body.latitude, body.longitude, body.longitude, body.latitude,
                    body.observed_at, body.expires_at, body.notes, user["id"], verified_by, verified_at,
                ),
            )
        else:
            q(
                """INSERT INTO road_observations
                   (id, edge_id, incident_id, status, confidence, vehicle_limit, latitude, longitude, geom,
                    observed_at, expires_at, notes, reported_by, verified_by, verified_at, version)
                   VALUES (%s, %s, %s, %s, %s, %s, NULL, NULL, NULL, %s, %s, %s, %s, %s, %s, 1)""",
                (
                    oid, body.edge_id, body.incident_id, body.status, effective_confidence, body.vehicle_limit,
                    body.observed_at, body.expires_at, body.notes, user["id"], verified_by, verified_at,
                ),
            )
        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=body.incident_id,
            action="road.status_changed" if effective_confidence == "confirmed" else "road.report_pending",
            entity_type="road_observation",
            entity_id=oid,
            rationale=body.notes,
            details={"edge_id": body.edge_id, "status": body.status, "confidence": effective_confidence, "requested_confidence": body.confidence},
        )
        invalidation = {"invalidated_routes": [], "held_missions": [], "held_assignments": [], "released_reservations": [], "held_reservations": [], "held_shipments": []}
        if body.edge_id and body.status in ("closed", "flooded", "obstructed", "inspection_required") and effective_confidence == "confirmed":
            invalidation = routing.invalidate_dependent_routes(
                q,
                edge_id=body.edge_id,
                reason=f"Road {body.status}: {body.notes}",
                actor_id=user["id"],
                actor_role=user["role"],
            )
            # Cross-module hook: automatically propose revised plan for incident commander approval when rescue_plans are active
            if body.incident_id and q("SELECT COUNT(*) AS c FROM rescue_plans WHERE incident_id=%s", (body.incident_id,)).fetchone()["c"] > 0:
                from . import drishti_innovations

                drishti_innovations.compute_and_propose_replan(
                    q,
                    incident_id=body.incident_id,
                    trigger_event_id=None,
                    replan_reason=f"Confirmed {body.status} on {body.edge_id}: {body.notes}",
                    actor_id=user["id"],
                    initial_approved=False,
                )
        events = _commit_events(
            q,
            [
                {
                    "event_type": "road.status_changed" if effective_confidence == "confirmed" else "road.report_pending",
                    "scope_type": "incident" if body.incident_id else "staff",
                    "scope_id": body.incident_id or "all",
                    "entity_type": "road_observation",
                    "entity_id": oid,
                    "entity_version": 1,
                    "payload": {"edge_id": body.edge_id, "status": body.status, "confidence": effective_confidence},
                }
            ],
        )
    HUB.notify(events)
    return {
        "id": oid,
        "status": body.status,
        "confidence": effective_confidence,
        "pending_confirmation": effective_confidence != "confirmed" and body.status in ("closed", "flooded", "obstructed"),
        "invalidation": invalidation,
    }


# --- Sites, Depots, Inventories, Requests & Atomic Reservations ---


@app.post("/api/incidents/{incident_id}/sites")
def create_site(incident_id: str, body: SiteIn, user=Depends(auth.require_roles("admin", "command", "resources"))):
    geo.validate_coords(body.latitude, body.longitude)
    sid = store.new_id("sit")
    now = store.utcnow_iso()
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        if body.latitude is not None and body.longitude is not None:
            q(
                """INSERT INTO sites (id, incident_id, name, site_type, capacity, receiving_authorized, cold_chain_capable, receiving_capacity_kg, receiving_windows_json, latitude, longitude, geom, verified_at, verified_by, version, created_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, ST_SetSRID(ST_MakePoint(%s, %s), 4326), %s, %s, 1, %s)""",
                (sid, incident_id, body.name, body.site_type, body.capacity, body.receiving_authorized, body.cold_chain_capable, body.receiving_capacity_kg, json.dumps(body.receiving_windows) if body.receiving_windows else None, body.latitude, body.longitude, body.longitude, body.latitude, now, user["id"], now),
            )
        else:
            q(
                """INSERT INTO sites (id, incident_id, name, site_type, capacity, receiving_authorized, cold_chain_capable, receiving_capacity_kg, receiving_windows_json, verified_at, verified_by, version, created_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1, %s)""",
                (sid, incident_id, body.name, body.site_type, body.capacity, body.receiving_authorized, body.cold_chain_capable, body.receiving_capacity_kg, json.dumps(body.receiving_windows) if body.receiving_windows else None, now, user["id"], now),
            )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=incident_id, action="site.created", entity_type="site", entity_id=sid, details={"name": body.name, "site_type": body.site_type})
    return {"id": sid, "name": body.name}


@app.post("/api/incidents/{incident_id}/depots")
def create_depot(incident_id: str, body: DepotIn, user=Depends(auth.require_roles("admin", "resources", "command"))):
    geo.validate_coords(body.latitude, body.longitude)
    did = store.new_id("dep")
    now = store.utcnow_iso()
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        if body.latitude is not None and body.longitude is not None:
            q(
                """INSERT INTO depots (id, incident_id, name, latitude, longitude, geom, created_by, created_at, version)
                   VALUES (%s, %s, %s, %s, %s, ST_SetSRID(ST_MakePoint(%s, %s), 4326), %s, %s, 1)""",
                (did, incident_id, body.name, body.latitude, body.longitude, body.longitude, body.latitude, user["id"], now),
            )
        else:
            q(
                """INSERT INTO depots (id, incident_id, name, created_by, created_at, version)
                   VALUES (%s, %s, %s, %s, %s, 1)""",
                (did, incident_id, body.name, user["id"], now),
            )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=incident_id, action="depot.created", entity_type="depot", entity_id=did, details={"name": body.name})
        events = _commit_events(q, [{"event_type": "depot.created", "scope_type": "incident", "scope_id": incident_id, "entity_type": "depot", "entity_id": did, "entity_version": 1}])
    HUB.notify(events)
    return {"id": did, "name": body.name}


@app.post("/api/depots/{depot_id}/inventory")
def add_inventory(depot_id: str, body: InventoryIn, user=Depends(auth.require_roles("admin", "resources"))):
    now = store.utcnow_iso()
    iid = store.new_id("inv")
    with store.connect(True) as q:
        dep = q("SELECT * FROM depots WHERE id=%s", (depot_id,)).fetchone()
        if not dep:
            raise HTTPException(404, "Depot not found")
        auth.check_incident_access(q, user, dep["incident_id"])
        q(
            """INSERT INTO inventories
               (id, depot_id, item_name, unit, quantity, reserved_qty, issued_qty, expiry_date, handling_req, counted_at, updated_by, version)
               VALUES (%s, %s, %s, %s, %s, 0, 0, %s, %s, %s, %s, 1)""",
            (iid, depot_id, body.item_name, body.unit, body.quantity, body.expiry_date, body.handling_req, now if body.quantity is not None else None, user["id"]),
        )
        if body.quantity is not None:
            q(
                """INSERT INTO stock_movements (id, inventory_id, reservation_id, movement_type, quantity_delta, reason, actor_id, created_at)
                   VALUES (%s, %s, NULL, 'receipt', %s, %s, %s, %s)""",
                (store.new_id("mov"), iid, body.quantity, body.reason, user["id"], now),
            )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=dep["incident_id"], action="inventory.recorded", entity_type="inventory", entity_id=iid, rationale=body.reason, details={"item_name": body.item_name, "quantity": body.quantity})
        events = _commit_events(q, [{"event_type": "inventory.updated", "scope_type": "incident", "scope_id": dep["incident_id"], "entity_type": "inventory", "entity_id": iid, "entity_version": 1}])
    HUB.notify(events)
    return {"id": iid, "quantity": body.quantity}


@app.post("/api/incidents/{incident_id}/requests")
def create_resource_request(incident_id: str, body: ResourceRequestIn, user=Depends(auth.require_roles("admin", "command", "resources"))):
    geo.validate_coords(body.destination_lat, body.destination_lon)
    rid = store.new_id("rrq")
    now = store.utcnow_iso()
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        q(
            """INSERT INTO resource_requests
               (id, incident_id, site_id, site_name, item_name, unit, requested_qty, urgency, status, required_edge_id,
                destination_lat, destination_lon, waiting_since, approved_by, approved_at, created_by, created_at, version)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'open', %s, %s, %s, %s, %s, %s, %s, %s, 1)""",
            (rid, incident_id, body.site_id, body.site_name, body.item_name, body.unit, body.requested_qty, body.urgency, body.required_edge_id, body.destination_lat, body.destination_lon, now, user["id"] if body.requested_qty is not None else None, now if body.requested_qty is not None else None, user["id"], now),
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=incident_id, action="resource_request.created", entity_type="resource_request", entity_id=rid, details={"site_name": body.site_name, "item_name": body.item_name})
        events = _commit_events(q, [{"event_type": "resource_request.created", "scope_type": "incident", "scope_id": incident_id, "entity_type": "resource_request", "entity_id": rid, "entity_version": 1}])
    HUB.notify(events)
    return {"id": rid, "status": "open"}


@app.post("/api/incidents/{incident_id}/allocate-proposal")
def allocate_proposal(incident_id: str, user=Depends(auth.require_roles("admin", "resources", "command"))):
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        return allocation.allocate_incident_requests(q, incident_id=incident_id, allow_unapproved_preview=True, actor_id=user["id"])


@app.post("/api/reservations")
def reserve_stock(body: ReservationIn, user=Depends(auth.require_roles("admin", "resources"))):
    now = store.utcnow_iso()
    rid = store.new_id("res")
    with store.connect(True) as q:
        auth.check_incident_access(q, user, body.incident_id)
        inv = q("SELECT * FROM inventories WHERE id=%s FOR UPDATE", (body.inventory_id,)).fetchone()
        if not inv:
            raise HTTPException(404, "Inventory item not found")
        if inv["quantity"] is None:
            raise HTTPException(409, "Inventory quantity is unknown; record a physical count first.")
        avail = int(inv["quantity"]) - int(inv["reserved_qty"]) - int(inv["issued_qty"])
        if avail < body.quantity:
            raise HTTPException(409, f"Insufficient available stock ({avail} available, {body.quantity} requested).")
        req = q("SELECT * FROM resource_requests WHERE id=%s AND incident_id=%s", (body.request_id, body.incident_id)).fetchone()
        if not req:
            raise HTTPException(404, "Resource request not found")

        q(
            "UPDATE inventories SET reserved_qty=reserved_qty+%s, version=version+1 WHERE id=%s",
            (body.quantity, inv["id"]),
        )
        q(
            """INSERT INTO reservations (id, incident_id, request_id, inventory_id, quantity, status, route_version_id, reserved_by, reserved_at, version)
               VALUES (%s, %s, %s, %s, %s, 'reserved', %s, %s, %s, 1)""",
            (rid, body.incident_id, body.request_id, body.inventory_id, body.quantity, body.route_version_id, user["id"], now),
        )
        q(
            """INSERT INTO stock_movements (id, inventory_id, reservation_id, movement_type, quantity_delta, reason, actor_id, created_at)
               VALUES (%s, %s, %s, 'reserve', %s, 'Reserved for site request', %s, %s)""",
            (store.new_id("mov"), inv["id"], rid, -body.quantity, user["id"], now),
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=body.incident_id, action="reservation.created", entity_type="reservation", entity_id=rid, details={"quantity": body.quantity, "request_id": body.request_id})
        events = _commit_events(q, [{"event_type": "reservation.created", "scope_type": "incident", "scope_id": body.incident_id, "entity_type": "reservation", "entity_id": rid, "entity_version": 1}])
    HUB.notify(events)
    return {"id": rid, "status": "reserved", "quantity": body.quantity, "version": 1}


@app.post("/api/reservations/{reservation_id}/transition")
def transition_reservation(reservation_id: str, body: ReservationTransitionIn, user=Depends(auth.require_roles("admin", "resources"))):
    now = store.utcnow_iso()
    with store.connect(True) as q:
        res = q("SELECT * FROM reservations WHERE id=%s FOR UPDATE", (reservation_id,)).fetchone()
        if not res:
            raise HTTPException(404, "Reservation not found")
        auth.check_incident_access(q, user, res["incident_id"])
        if int(res["version"]) != body.version:
            raise HTTPException(409, "Reservation version conflict; refresh and retry.")
        inv = q("SELECT * FROM inventories WHERE id=%s FOR UPDATE", (res["inventory_id"],)).fetchone()
        new_v = int(res["version"]) + 1
        qty = int(res["quantity"])

        if body.action == "release":
            if res["status"] != "reserved":
                raise HTTPException(409, "Only unissued reservations can be released back to available stock.")
            q("UPDATE reservations SET status='released', released_at=%s, version=%s WHERE id=%s", (now, new_v, reservation_id))
            q("UPDATE inventories SET reserved_qty=reserved_qty-%s, version=version+1 WHERE id=%s", (qty, inv["id"]))
            q("INSERT INTO stock_movements (id, inventory_id, reservation_id, movement_type, quantity_delta, reason, actor_id, created_at) VALUES (%s,%s,%s,'release',%s,%s,%s,%s)", (store.new_id("mov"), inv["id"], reservation_id, qty, body.reason, user["id"], now))
            next_status, evt = "released", "reservation.released"
        elif body.action == "issue":
            if res["status"] != "reserved":
                raise HTTPException(409, "Reservation must be in 'reserved' status to issue.")
            q("UPDATE reservations SET status='issued', version=%s WHERE id=%s", (new_v, reservation_id))
            q("UPDATE inventories SET reserved_qty=reserved_qty-%s, issued_qty=issued_qty+%s, version=version+1 WHERE id=%s", (qty, qty, inv["id"]))
            q("INSERT INTO stock_movements (id, inventory_id, reservation_id, movement_type, quantity_delta, reason, actor_id, created_at) VALUES (%s,%s,%s,'issue',%s,%s,%s,%s)", (store.new_id("mov"), inv["id"], reservation_id, -qty, body.reason, user["id"], now))
            next_status, evt = "issued", "reservation.issued"
        else:  # deliver
            if res["status"] != "issued":
                raise HTTPException(409, "Cargo must be issued before confirming delivery.")
            q("UPDATE reservations SET status='delivered', version=%s WHERE id=%s", (new_v, reservation_id))
            q("UPDATE inventories SET delivered_qty=delivered_qty+%s, version=version+1 WHERE id=%s", (qty, inv["id"]))
            q("INSERT INTO stock_movements (id, inventory_id, reservation_id, movement_type, quantity_delta, reason, actor_id, created_at) VALUES (%s,%s,%s,'deliver',0,%s,%s,%s)", (store.new_id("mov"), inv["id"], reservation_id, body.reason, user["id"], now))
            q("UPDATE resource_requests SET delivered_qty=delivered_qty+%s, status='fulfilled', version=version+1 WHERE id=%s", (qty, res["request_id"]))
            next_status, evt = "delivered", "reservation.delivered"

        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=res["incident_id"], action=evt, entity_type="reservation", entity_id=reservation_id, rationale=body.reason)
        events = _commit_events(q, [{"event_type": evt, "scope_type": "incident", "scope_id": res["incident_id"], "entity_type": "reservation", "entity_id": reservation_id, "entity_version": new_v}])
    HUB.notify(events)
    return {"id": reservation_id, "status": next_status, "version": new_v}


# --- Scoped Incident State, Sources, Imports & Spatial ---


@app.get("/api/incidents/{incident_id}/state")
def incident_state(incident_id: str, user=Depends(auth.current_user)):
    with store.connect(False) as q:
        auth.check_incident_access(q, user, incident_id)
        inc = q("SELECT * FROM incidents WHERE id=%s", (incident_id,)).fetchone()
        if not inc:
            raise HTTPException(404, "Incident not found")
        role = user["role"]

        missions = [dict(r) for r in q("SELECT * FROM missions WHERE incident_id=%s ORDER BY created_at DESC", (incident_id,)).fetchall()]
        teams = [dict(r) for r in q("SELECT * FROM teams WHERE incident_id=%s ORDER BY created_at ASC", (incident_id,)).fetchall()]
        assignments = [dict(r) for r in q("SELECT * FROM assignments WHERE incident_id=%s ORDER BY assigned_at DESC", (incident_id,)).fetchall()]
        routes = [dict(r) for r in q("SELECT id, mission_id, version_num, status, edge_ids_json, geometry_geojson, distance_m, estimated_minutes, weight_source, safety_note, invalidated_reason, created_at FROM route_versions WHERE incident_id=%s ORDER BY created_at DESC", (incident_id,)).fetchall()]
        road_obs = [dict(r) for r in q("SELECT * FROM road_observations WHERE incident_id=%s OR incident_id IS NULL ORDER BY observed_at DESC LIMIT 100", (incident_id,)).fetchall()]
        sites = [dict(r) for r in q("SELECT * FROM sites WHERE incident_id=%s ORDER BY created_at ASC", (incident_id,)).fetchall()]

        # Role-based data scoping: Rescue & Resources never receive raw citizen reports/contacts
        reports = []
        verification_queue = None
        triage_queue = None
        if role in ("admin", "command"):
            rep_rows = q(
                """SELECT id, incident_id, help_type, message, headcount, danger_reported, contact_pref,
                          location_mode, landmark, latitude, longitude, accuracy_m, observed_at, status,
                          ai_label, ai_confidence, ai_reason, ai_model_version, human_label, review_rationale,
                          confirmed_priority, acknowledged_at, waiting_started_at, received_at, version
                   FROM citizen_reports WHERE incident_id=%s
                   ORDER BY danger_reported DESC, COALESCE(waiting_started_at, received_at) ASC, id ASC""",
                (incident_id,),
            ).fetchall()
            reports = [dict(r) for r in rep_rows]
            for rep in reports:
                rep["duplicate_suggestions"] = logic.find_duplicate_candidates(rep, reports)
            verification_queue = planner.build_verification_queue(q, incident_id=incident_id)
            triage_queue = triage.build_incident_queue(q, incident_id=incident_id, limit=50)
        elif role == "rescue":
            my_team_ids = {t["id"] for t in teams if t.get("user_id") == user["id"]}
            if my_team_ids:
                assignments = [a for a in assignments if a["team_id"] in my_team_ids]
                assigned_missions = {a["mission_id"] for a in assignments}
                missions = [m for m in missions if m["id"] in assigned_missions]
                routes = [rv for rv in routes if rv["mission_id"] in assigned_missions]

        reqs_by_m = {}
        for m in missions:
            reqs_by_m[m["id"]] = [dict(rq) for rq in q("SELECT * FROM mission_requirements WHERE mission_id=%s ORDER BY check_key ASC", (m["id"],)).fetchall()]

        depots = [dict(r) for r in q("SELECT * FROM depots WHERE incident_id=%s ORDER BY created_at ASC", (incident_id,)).fetchall()]
        inventories = [dict(r) for r in q("SELECT i.*, d.name AS depot_name FROM inventories i JOIN depots d ON d.id=i.depot_id WHERE d.incident_id=%s ORDER BY i.item_name ASC", (incident_id,)).fetchall()]
        resource_requests = [dict(r) for r in q("SELECT * FROM resource_requests WHERE incident_id=%s ORDER BY created_at DESC", (incident_id,)).fetchall()]
        reservations = [dict(r) for r in q("SELECT * FROM reservations WHERE incident_id=%s ORDER BY reserved_at DESC", (incident_id,)).fetchall()]
        vehicles = [dict(r) for r in q("SELECT * FROM vehicles WHERE incident_id=%s ORDER BY created_at ASC", (incident_id,)).fetchall()]
        shipments = [dict(r) for r in q("SELECT * FROM shipments WHERE incident_id=%s ORDER BY created_at DESC", (incident_id,)).fetchall()]
        allocation_policies = [dict(r) for r in q("SELECT * FROM allocation_policies WHERE incident_id=%s ORDER BY version_num DESC", (incident_id,)).fetchall()]
        allocation_runs = [dict(r) for r in q("SELECT id, revision, policy_id, policy_version, solver_status, is_partial, classification, status, solve_ms, computed_at, valid_until, version FROM allocation_runs WHERE incident_id=%s ORDER BY revision DESC LIMIT 20", (incident_id,)).fetchall()]
        audit = [dict(r) for r in q("SELECT id, actor_role, action, entity_type, entity_id, rationale, created_at FROM audit_logs WHERE incident_id=%s ORDER BY created_at DESC LIMIT 100", (incident_id,)).fetchall()]
        exposure = logic.compute_spatial_exposure(q, incident_id=incident_id)
        max_evt = q("SELECT COALESCE(MAX(id), 0) AS cursor FROM outbox_events").fetchone()["cursor"]

    return {
        "incident": dict(inc),
        "cursor": int(max_evt),
        "reports": reports,
        "triage_queue": triage_queue,
        "missions": missions,
        "mission_requirements": reqs_by_m,
        "verification_queue": verification_queue,
        "teams": teams,
        "assignments": assignments,
        "routes": routes,
        "road_observations": road_obs,
        "sites": sites,
        "depots": depots,
        "inventories": inventories,
        "resource_requests": resource_requests,
        "reservations": reservations,
        "vehicles": vehicles,
        "shipments": shipments,
        "allocation_policies": allocation_policies,
        "allocation_runs": allocation_runs,
        "spatial_exposure": exposure,
        "audit_logs": audit,
    }


@app.get("/api/incidents/{incident_id}/spatial")
def incident_spatial(incident_id: str, user=Depends(auth.current_user)):
    with store.connect(False) as q:
        auth.check_incident_access(q, user, incident_id)
        edges = q("SELECT id, name, highway_type, oneway, length_m, ST_AsGeoJSON(geom) AS geojson FROM road_edges LIMIT 500").fetchall()
        hazards = q(
            "SELECT id, provider, observation_type, status, observed_at, valid_until, payload_json, ST_AsGeoJSON(geom) AS geojson FROM source_observations WHERE geom IS NOT NULL ORDER BY observed_at DESC LIMIT 50"
        ).fetchall()
        routes = q(
            "SELECT id, mission_id, version_num, status, geometry_geojson, distance_m, estimated_minutes, safety_note FROM route_versions WHERE incident_id=%s AND status='valid'",
            (incident_id,),
        ).fetchall()
        exposure = logic.compute_spatial_exposure(q, incident_id=incident_id)
    return {
        "road_edges": [
            {**{k: v for k, v in dict(e).items() if k != "geojson"}, "geometry": json.loads(e["geojson"]) if e["geojson"] else None}
            for e in edges
        ],
        "hazards": [
            {
                "id": h["id"],
                "provider": h["provider"],
                "observation_type": h["observation_type"],
                "status": h["status"],
                "observed_at": str(h["observed_at"]) if h["observed_at"] else None,
                "valid_until": str(h["valid_until"]) if h["valid_until"] else None,
                "payload": json.loads(h["payload_json"] or "{}"),
                "geometry": json.loads(h["geojson"]) if h["geojson"] else None,
            }
            for h in hazards
        ],
        "routes": [dict(r) for r in routes],
        "exposure": exposure,
    }


@app.get("/api/sources/status")
def sources_status(user=Depends(auth.current_user)):
    cfg = store.settings()
    with store.connect(False) as q:
        obs_rows = q(
            """SELECT provider, observation_type, status, observed_at, valid_until, fetched_at, coverage_bbox, unit, quality_flag, payload_json, error_message
               FROM source_observations ORDER BY fetched_at DESC LIMIT 50"""
        ).fetchall()
        jobs = q("SELECT job_key, provider, status, attempts, next_run_at, last_error, updated_at FROM worker_jobs ORDER BY job_key").fetchall()
        model_info = ml.get_model_status(q)
        sachet_rows = []
        try:
            sachet_rows = [
                dict(r)
                for r in q(
                    "SELECT id, identifier, sender, msg_type, status, sent_at, expires_at, references_text, area_desc, original_headline, is_exercise, received_at FROM sachet_alerts WHERE is_exercise=FALSE ORDER BY received_at DESC LIMIT 20"
                ).fetchall()
            ]
        except Exception:
            sachet_rows = []

    now_iso = store.utcnow_iso()
    by_provider = {}
    for o in obs_rows:
        p = o["provider"]
        if p not in by_provider:
            eff_status = o["status"]
            if eff_status == "ok" and o["valid_until"] and str(o["valid_until"]) <= now_iso:
                eff_status = "stale"
            by_provider[p] = {
                "status": eff_status,
                "observation_type": o["observation_type"],
                "observed_at": str(o["observed_at"]) if o["observed_at"] else None,
                "valid_until": str(o["valid_until"]) if o["valid_until"] else None,
                "fetched_at": str(o["fetched_at"]),
                "coverage_bbox": json.loads(o["coverage_bbox"]) if o["coverage_bbox"] else None,
                "payload": json.loads(o["payload_json"] or "{}"),
                "error_message": o["error_message"],
                "quality": o.get("quality_flag") or "unspecified",
            }

    def status_for(name: str, enabled_env: str, cred_env: str | None = None):
        if name in by_provider:
            return by_provider[name]
        if enabled_env and cfg.get(enabled_env, "false").lower() != "true":
            return {"status": "Not configured", "reason": f"{enabled_env} is disabled", "live_state": "source_unavailable"}
        if cred_env and not cfg.get(cred_env, "").strip():
            return {"status": "Not configured", "reason": f"{cred_env} missing", "live_state": "source_unavailable"}
        return {"status": "Waiting for data", "live_state": "source_unavailable"}

    if sachet_rows:
        from .providers import sachet as sachet_mod

        rec = sachet_mod.reconcile_active_alerts(sachet_rows, now_iso=now_iso, area_filter="thane")
        if rec["active"]:
            sachet_state = "ok"
            sachet_reason = f"{len(rec['active'])} active alert(s) covering Thane/Maharashtra."
        elif rec["outside_coverage"]:
            sachet_state = "outside_coverage"
            sachet_reason = f"{len(rec['outside_coverage'])} alert(s) received outside Thane coverage."
        elif rec["expired"]:
            sachet_state = "stale"
            sachet_reason = "Latest SACHET alert(s) expired."
        else:
            sachet_state = "no_active_alert"
            sachet_reason = "No active SACHET alerts (cancelled or none issued)."
        sachet_info = {
            "status": sachet_state,
            "live_state": sachet_state,
            "origin": cfg.get("SACHET_FEED_URL") or sachet_mod.SACHET_CAP_FEED_URL,
            "observed_at": str(sachet_rows[0]["sent_at"]) if sachet_rows[0].get("sent_at") else None,
            "fetched_at": str(sachet_rows[0]["received_at"]),
            "valid_until": str(sachet_rows[0]["expires_at"]) if sachet_rows[0].get("expires_at") else None,
            "coverage": "Maharashtra (Thane/Kalyan-Titwala)",
            "active_count": len(rec["active"]),
            "cancelled_count": len(rec["cancelled"]),
            "reason": sachet_reason,
        }
    else:
        sachet_enabled = cfg.get("SACHET_ENABLED", "false").lower() == "true"
        sachet_info = {
            "status": "source_unavailable" if not sachet_enabled else "no_active_alert",
            "live_state": "source_unavailable" if not sachet_enabled else "no_active_alert",
            "origin": cfg.get("SACHET_FEED_URL") or "https://sachet.ndma.gov.in/CapFeed",
            "coverage": "Maharashtra (Thane/Kalyan-Titwala)",
            "reason": "SACHET live RSS/CAP connector disabled or awaiting valid XML feed URL." if not sachet_enabled else "No active SACHET alert ingested.",
        }

    return {
        "providers": {
            "sachet": sachet_info,
            "imd": status_for("imd", "IMD_ENABLED", "IMD_HEADER_VALUE"),
            "open_meteo": status_for("open_meteo", "OPEN_METEO_ENABLED"),
            "sentinel1": status_for("sentinel1", "COPERNICUS_ENABLED", "COPERNICUS_CLIENT_ID"),
            "flood_imagery": status_for("sentinel1", "COPERNICUS_ENABLED", "COPERNICUS_CLIENT_ID"),
            "osm": by_provider.get("osm") or by_provider.get("manual_import") or {"status": "Waiting for data", "live_state": "source_unavailable"},
            "manual_import": by_provider.get("manual_import") or {"status": "Waiting for data", "live_state": "source_unavailable"},
        },
        "worker_jobs": [dict(j) for j in jobs],
        "model": model_info,
    }


@app.post("/api/imports/radar")
async def manual_import_radar(
    before_file: UploadFile = File(...),
    after_file: UploadFile = File(...),
    before_time: str = Form(...),
    after_time: str = Form(...),
    threshold_db: float = Form(-17.0),
    user=Depends(auth.require_roles("admin", "command")),
):
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        p1 = Path(td) / (before_file.filename or "before.tif")
        p2 = Path(td) / (after_file.filename or "after.tif")
        p1.write_bytes(await before_file.read())
        p2.write_bytes(await after_file.read())
        try:
            obs = sentinel.compute_radar_change(
                p1,
                p2,
                threshold_db=threshold_db,
                before_time=before_time,
                after_time=after_time,
                provider="manual_import",
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc))
    with store.connect(True) as q:
        oid, created = sentinel.store_sentinel_observation(q, obs)
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=None, action="import.radar", entity_type="source_observation", entity_id=oid)
        events = _commit_events(q, [{"event_type": "source.updated", "scope_type": "staff", "scope_id": "all", "entity_type": "source_observation", "entity_id": oid, "entity_version": 1}])
    HUB.notify(events)
    return {"ok": True, "id": oid, "created": created, "payload": obs["payload"]}


@app.post("/api/imports/{kind}")
def manual_import_json(kind: Literal["weather", "warning", "roads"], body: ManualImportJsonIn, user=Depends(auth.require_roles("admin", "command"))):
    with store.connect(True) as q:
        try:
            if kind == "weather":
                obs = imd.validate_rainfall_1h(body.payload, provider_label="manual_import")
                oid, created = imd.store_observation(q, obs)
                res = {"id": oid, "created": created}
            elif kind == "warning":
                obs = imd.validate_warning(body.payload, provider_label="manual_import")
                oid, created = imd.store_observation(q, obs)
                res = {"id": oid, "created": created}
            else:
                if not body.snapshot_date:
                    raise HTTPException(422, "snapshot_date (YYYY-MM-DD) is required for road network imports.")
                res = osm.import_osm_network(q, body.payload, snapshot_date=body.snapshot_date, provider="manual_import")
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        store.record_audit(
            q,
            actor_user_id=user["id"],
            actor_role=user["role"],
            incident_id=None,
            action=f"import.{kind}",
            entity_type="source_observation",
            entity_id=str(res.get("id") or res.get("source_obs_id")),
        )
        events = _commit_events(
            q,
            [
                {
                    "event_type": "source.updated",
                    "scope_type": "staff",
                    "scope_id": "all",
                    "entity_type": "source_observation",
                    "entity_id": kind,
                    "entity_version": 1,
                    "payload": {"kind": kind},
                }
            ],
        )
    HUB.notify(events)
    return {"ok": True, **res}


# --- Scoped Event Cursor & Authenticated WebSockets ---


def _can_receive_event(q, user: dict, evt: dict) -> bool:
    if evt["scope_type"] == "citizen":
        return False
    if user["role"] == "admin":
        return True
    if evt["scope_type"] == "staff":
        return True
    if evt["scope_type"] == "incident":
        row = q(
            "SELECT 1 FROM incident_memberships WHERE incident_id=%s AND user_id=%s",
            (evt["scope_id"], user["id"]),
        ).fetchone()
        return bool(row)
    if evt["scope_type"] == "team":
        row = q("SELECT 1 FROM teams WHERE id=%s AND user_id=%s", (evt["scope_id"], user["id"])).fetchone()
        return bool(row)
    return False


@app.get("/api/events")
def catchup_events(since_id: int = 0, user=Depends(auth.current_user)):
    with store.connect(False) as q:
        rows = q(
            "SELECT id, event_uid, event_type, scope_type, scope_id, entity_type, entity_id, entity_version, created_at FROM outbox_events WHERE id > %s ORDER BY id ASC LIMIT 200",
            (since_id,),
        ).fetchall()
        allowed = [dict(r) for r in rows if _can_receive_event(q, user, r)]
    return {"events": allowed}


@app.websocket("/api/ws")
async def staff_ws(ws: WebSocket):
    if not auth.validate_ws_origin(ws.headers.get("origin")):
        await ws.close(code=1008)
        return
    await ws.accept()
    queue = None
    try:
        cookie_token = ws.cookies.get(auth.SESSION_COOKIE, "")
        first = await asyncio.wait_for(ws.receive_text(), timeout=5)
        msg = json.loads(first)
        raw_token = str(msg.get("token") or cookie_token or "")
        since_id = int(msg.get("since_id", 0))
        with store.connect(False) as q:
            sess = auth.lookup_session(q, raw_token)
            if not sess:
                await ws.close(code=1008)
                return
            user = {"id": sess["user_id"], "role": sess["role"]}
            missed = q(
                "SELECT id, event_uid, event_type, scope_type, scope_id, entity_type, entity_id, entity_version, created_at FROM outbox_events WHERE id > %s ORDER BY id ASC LIMIT 200",
                (since_id,),
            ).fetchall()
            backlog = [dict(r) for r in missed if _can_receive_event(q, user, r)]
        queue = HUB.subscribe_staff()
        await ws.send_json({"type": "ready", "events": backlog})
        while True:
            recv_task = asyncio.create_task(ws.receive_text())
            q_task = asyncio.create_task(queue.get())
            done, pending = await asyncio.wait({recv_task, q_task}, return_when=asyncio.FIRST_COMPLETED)
            for p in pending:
                p.cancel()
            if q_task in done:
                evt = q_task.result()
                with store.connect(False) as q:
                    ok = _can_receive_event(q, user, evt)
                if ok:
                    await ws.send_json({"type": "event", "event": evt})
            if recv_task in done:
                raw_msg = recv_task.result()
                if raw_msg == "ping":
                    await ws.send_json({"type": "pong"})
    except (WebSocketDisconnect, asyncio.TimeoutError, ValueError, RuntimeError):
        pass
    finally:
        if queue:
            HUB.unsubscribe_staff(queue)


@app.websocket("/api/ws/citizen")
async def citizen_ws(ws: WebSocket):
    if not auth.validate_ws_origin(ws.headers.get("origin")):
        await ws.close(code=1008)
        return
    await ws.accept()
    report_id = None
    queue = None
    try:
        first = await asyncio.wait_for(ws.receive_text(), timeout=5)
        msg = json.loads(first)
        secret = str(msg.get("tracking_secret") or "")
        if len(secret) < 32:
            await ws.close(code=1008)
            return
        t_hash = auth.hash_token(secret)
        with store.connect(False) as q:
            row = q("SELECT id, status, version FROM citizen_reports WHERE tracking_hash=%s", (t_hash,)).fetchone()
            if not row:
                await ws.close(code=1008)
                return
            report_id = row["id"]
        queue = HUB.subscribe_citizen(report_id)
        await ws.send_json({"type": "ready", "report_id": report_id, "status": row["status"], "version": row["version"]})
        while True:
            recv_task = asyncio.create_task(ws.receive_text())
            q_task = asyncio.create_task(queue.get())
            done, pending = await asyncio.wait({recv_task, q_task}, return_when=asyncio.FIRST_COMPLETED)
            for p in pending:
                p.cancel()
            if q_task in done:
                evt = q_task.result()
                await ws.send_json({"type": "event", "event": evt})
            if recv_task in done:
                if recv_task.result() == "ping":
                    await ws.send_json({"type": "pong"})
    except (WebSocketDisconnect, asyncio.TimeoutError, ValueError, RuntimeError):
        pass
    finally:
        if report_id and queue:
            HUB.unsubscribe_citizen(report_id, queue)


dist = store.ROOT / "frontend" / "dist"
for path in ["/", "/citizen", "/command", "/rescue", "/resources"]:

    def workspace():
        return FileResponse(dist / "index.html")

    app.add_api_route(path, workspace, methods=["GET"], include_in_schema=False)


@app.get("/manifest.webmanifest", include_in_schema=False)
def pwa_manifest():
    p = dist / "manifest.webmanifest"
    if not p.is_file():
        p = store.ROOT / "frontend" / "public" / "manifest.webmanifest"
    return FileResponse(p, media_type="application/manifest+json")


@app.get("/sw.js", include_in_schema=False)
def pwa_service_worker():
    p = dist / "sw.js"
    if not p.is_file():
        p = store.ROOT / "frontend" / "public" / "sw.js"
    return FileResponse(
        p,
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


import mimetypes

mimetypes.add_type("application/javascript", ".mjs")

icons_dir = dist / "icons" if (dist / "icons").is_dir() else store.ROOT / "frontend" / "public" / "icons"
app.mount("/icons", StaticFiles(directory=icons_dir, check_dir=False), name="icons")
app.mount(
    "/assets", StaticFiles(directory=dist / "assets", check_dir=False), name="assets"
)
