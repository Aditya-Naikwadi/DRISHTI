"""Supply policy, OR-Tools allocation, atomic reservation, custody ledger, and delivery endpoints."""

from datetime import datetime, timedelta
import json
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from . import allocation, auth, geo, routing, store

router = APIRouter(prefix="/api", tags=["supply"])


def _notify_events(q, pending: list[dict]):
    committed = []
    for ev in pending:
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


def _append_ledger(
    q,
    *,
    transaction_uid: str | None,
    incident_id: str,
    inventory_id: str,
    reservation_id: str | None,
    shipment_id: str | None,
    event_type: str,
    quantity_delta_base: int,
    unit: str,
    custody_state: str,
    reason: str,
    actor_id: str,
    proof: dict | None = None,
):
    uid = transaction_uid or store.new_id("tx")
    q(
        """INSERT INTO supply_ledger
           (id, transaction_uid, incident_id, inventory_id, reservation_id, shipment_id,
            event_type, quantity_delta_base, unit, custody_state, proof_json, reason, actor_id, created_at)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            store.new_id("slg"),
            uid,
            incident_id,
            inventory_id,
            reservation_id,
            shipment_id,
            event_type,
            quantity_delta_base,
            unit,
            custody_state,
            json.dumps(proof) if proof else None,
            reason,
            actor_id,
            store.utcnow_iso(),
        ),
    )


class VehicleIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    depot_id: str | None = None
    vehicle_type: Literal["truck", "ambulance", "van", "bus", "boat_trailer", "boat", "any"] = "truck"
    max_payload_g: int | None = Field(None, ge=0, le=100000000)
    max_volume_ml: int | None = Field(None, ge=0, le=200000000)
    cold_chain_capable: bool = False
    cold_chain_verified_at: str | None = None
    handling_equipment: list[str] = Field(default_factory=list)
    schedule_start: str | None = None
    schedule_end: str | None = None
    turnaround_s: int = Field(1800, ge=0, le=86400)
    crew_id: str | None = Field(None, max_length=80)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LotReceiptIn(BaseModel):
    incident_id: str
    depot_id: str
    item_name: str = Field(min_length=1, max_length=120)
    sku: str | None = Field(None, max_length=80)
    category: Literal["food", "water", "medicine", "shelter", "equipment", "general"] = "general"
    unit: str = Field(min_length=1, max_length=40)
    pack_size: int = Field(1, ge=1, le=100000)
    pack_unit: str | None = Field(None, max_length=40)
    unit_weight_g: int | None = Field(None, ge=0, le=1000000)
    unit_volume_ml: int | None = Field(None, ge=0, le=2000000)
    lot_number: str | None = Field(None, max_length=80)
    strength: str | None = Field(None, max_length=80)
    formulation: str | None = Field(None, max_length=80)
    authorized_use: str | None = Field(None, max_length=200)
    cold_chain_required: bool = False
    cold_chain_verified: bool = False
    handling_req: str | None = Field(None, max_length=200)
    handling_evidence: dict | None = None
    quantity: int | None = Field(None, ge=0, le=10000000)
    expiry_date: str | None = None
    lot_status: Literal["available", "quarantined", "expired"] = "available"
    transaction_uid: str | None = Field(None, max_length=120)
    reason: str = Field(default="Lot receipt recorded", min_length=2, max_length=300)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @model_validator(mode="after")
    def validate_medicine_lot(self):
        if self.category == "medicine":
            if not self.strength or not self.formulation:
                raise ValueError("Medicine lots require explicit strength and formulation.")
            if not self.expiry_date:
                raise ValueError("Medicine lots require an expiry_date.")
        return self


class ReconcileLotIn(BaseModel):
    counted_quantity: int | None = Field(None, le=10000000)
    lot_status: Literal["available", "quarantined", "expired", "reconciliation_error"] | None = None
    cold_chain_verified: bool | None = None
    reason: str = Field(min_length=2, max_length=300)
    transaction_uid: str | None = Field(None, max_length=120)
    version: int = Field(ge=1)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ExtendedRequestIn(BaseModel):
    incident_id: str
    site_id: str | None = None
    site_name: str = Field(min_length=1, max_length=120)
    verified_need_id: str | None = None
    item_name: str = Field(min_length=1, max_length=120)
    sku: str | None = Field(None, max_length=80)
    category: Literal["food", "water", "medicine", "shelter", "equipment", "general"] = "general"
    unit: str = Field(min_length=1, max_length=40)
    pack_size: int = Field(1, ge=1, le=100000)
    pack_unit: str | None = Field(None, max_length=40)
    strength: str | None = Field(None, max_length=80)
    formulation: str | None = Field(None, max_length=80)
    requested_qty: int | None = Field(None, ge=0, le=10000000)
    urgency: Literal["critical", "high", "medium", "low"] = "high"
    due_at: str | None = None
    service_window_start: str | None = None
    service_window_end: str | None = None
    allow_split: bool = True
    min_useful_packs: int = Field(1, ge=1, le=10000)
    all_or_nothing: bool = False
    cold_chain_required: bool = False
    receiving_capacity_packs: int | None = Field(None, ge=1, le=1000000)
    required_edge_id: str | None = None
    destination_lat: float | None = Field(None, ge=-90, le=90)
    destination_lon: float | None = Field(None, ge=-180, le=180)
    duplicate_of_request_id: str | None = None
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @model_validator(mode="after")
    def check_med_and_geo(self):
        geo.validate_coords(self.destination_lat, self.destination_lon)
        if self.category == "medicine":
            if not self.strength or not self.formulation or not self.pack_unit:
                raise ValueError("Medicine requisitions require named item, strength, formulation, and pack_unit.")
        return self


class ApproveRequestIn(BaseModel):
    approved_qty: int | None = Field(None, ge=0, le=10000000)
    version: int = Field(ge=1)
    rationale: str = Field(min_length=2, max_length=400)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ConsolidateRequestIn(BaseModel):
    primary_request_id: str
    rationale: str = Field(min_length=2, max_length=400)
    version: int = Field(ge=1)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PolicyCreateIn(BaseModel):
    incident_id: str
    name: str = Field(default="Standard equity-first supply policy", min_length=2, max_length=160)
    policy_spec: dict = Field(default_factory=lambda: dict(allocation.DEFAULT_POLICY_SPEC))
    rationale: str = Field(default="Proposed version for operator review", min_length=2, max_length=400)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PolicyApproveIn(BaseModel):
    rationale: str = Field(min_length=2, max_length=400)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SolveAllocationIn(BaseModel):
    incident_id: str
    policy_id: str | None = None
    allow_unapproved_preview: bool = False
    time_limit_s: float | None = Field(None, gt=0, le=60.0)
    model_config = ConfigDict(extra="forbid")


class ReviewAllocationIn(BaseModel):
    action: Literal["approve", "reject", "request_revision"]
    notes: str = Field(min_length=2, max_length=500)
    version: int = Field(ge=1)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReserveItemEdit(BaseModel):
    request_id: str
    inventory_id: str
    vehicle_id: str | None = None
    trip_key: str
    proposed_packs: int = Field(ge=1, le=1000000)
    model_config = ConfigDict(extra="forbid")


class ReserveAllocationIn(BaseModel):
    version: int = Field(ge=1)
    items: list[ReserveItemEdit] | None = None
    rationale: str = Field(default="Operator approved allocation reservation", min_length=2, max_length=400)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class IssueShipmentIn(BaseModel):
    version: int = Field(ge=1)
    quantity: int | None = Field(None, ge=1, le=10000000)
    custody_holder: str = Field(min_length=2, max_length=120)
    reason: str = Field(default="Physical custody handed over and issued from depot", min_length=2, max_length=300)
    idempotency_key: str | None = Field(None, min_length=8, max_length=128)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ConfirmDeliveryIn(BaseModel):
    version: int = Field(ge=1)
    delivered_qty: int = Field(ge=1, le=10000000)
    receiver_role: str = Field(min_length=2, max_length=80)
    handoff_notes: str = Field(min_length=2, max_length=400)
    proof_ref: str | None = Field(None, max_length=160)
    idempotency_key: str = Field(min_length=8, max_length=128)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReturnShipmentIn(BaseModel):
    version: int = Field(ge=1)
    returned_qty: int = Field(ge=1, le=10000000)
    condition: Literal["usable", "damaged", "lost"]
    handoff_verified: bool = True
    reason: str = Field(min_length=2, max_length=400)
    transaction_uid: str | None = Field(None, max_length=120)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReleaseShipmentIn(BaseModel):
    version: int = Field(ge=1)
    reason: str = Field(min_length=2, max_length=400)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _fire(events: list[dict]):
    from .main import HUB
    HUB.notify(events)


@router.post("/incidents/{incident_id}/vehicles")
def register_vehicle(incident_id: str, body: VehicleIn, user=Depends(auth.require_roles("admin", "resources", "command"))):
    vid = store.new_id("veh")
    now = store.utcnow_iso()
    with store.connect(True) as q:
        auth.check_incident_access(q, user, incident_id)
        if body.depot_id:
            dep = q("SELECT id FROM depots WHERE id=%s AND incident_id=%s", (body.depot_id, incident_id)).fetchone()
            if not dep:
                raise HTTPException(404, "Depot not found in incident")
        q(
            """INSERT INTO vehicles
               (id, incident_id, depot_id, name, vehicle_type, max_payload_g, max_volume_ml,
                cold_chain_capable, cold_chain_verified_at, handling_equipment_json,
                schedule_start, schedule_end, turnaround_s, crew_id, status, version, created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'available',1,%s)""",
            (
                vid,
                incident_id,
                body.depot_id,
                body.name,
                body.vehicle_type,
                body.max_payload_g,
                body.max_volume_ml,
                body.cold_chain_capable,
                body.cold_chain_verified_at,
                json.dumps(body.handling_equipment),
                body.schedule_start,
                body.schedule_end,
                body.turnaround_s,
                body.crew_id,
                now,
            ),
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=incident_id, action="vehicle.registered", entity_type="vehicle", entity_id=vid, details={"name": body.name})
        evts = _notify_events(q, [{"event_type": "vehicle.registered", "scope_type": "incident", "scope_id": incident_id, "entity_type": "vehicle", "entity_id": vid, "entity_version": 1}])
    _fire(evts)
    return {"id": vid, "name": body.name, "status": "available", "version": 1}


@router.post("/inventory/receipts")
def record_inventory_receipt(body: LotReceiptIn, user=Depends(auth.require_roles("admin", "resources"))):
    iid = store.new_id("inv")
    now = store.utcnow_iso()
    tx_uid = body.transaction_uid or store.new_id("tx")
    with store.connect(True) as q:
        auth.check_incident_access(q, user, body.incident_id)
        dep = q("SELECT * FROM depots WHERE id=%s AND incident_id=%s", (body.depot_id, body.incident_id)).fetchone()
        if not dep:
            raise HTTPException(404, "Depot not found in incident")
        if body.transaction_uid:
            dup = q("SELECT inventory_id FROM supply_ledger WHERE transaction_uid=%s", (body.transaction_uid,)).fetchone()
            if dup:
                return {"id": dup["inventory_id"], "idempotent_replay": True}

        q(
            """INSERT INTO inventories
               (id, depot_id, item_name, sku, category, unit, pack_size, pack_unit, unit_weight_g, unit_volume_ml,
                lot_number, strength, formulation, authorized_use, cold_chain_required, cold_chain_verified,
                handling_req, handling_evidence_json, lot_status, quantity, reserved_qty, issued_qty, delivered_qty,
                returned_qty, expiry_date, counted_at, updated_by, version)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0,0,0,0,%s,%s,%s,1)""",
            (
                iid,
                body.depot_id,
                body.item_name,
                body.sku,
                body.category,
                body.unit,
                body.pack_size,
                body.pack_unit or body.unit,
                body.unit_weight_g,
                body.unit_volume_ml,
                body.lot_number,
                body.strength,
                body.formulation,
                body.authorized_use,
                body.cold_chain_required,
                body.cold_chain_verified,
                body.handling_req,
                json.dumps(body.handling_evidence) if body.handling_evidence else None,
                body.lot_status,
                body.quantity,
                body.expiry_date,
                now if body.quantity is not None else None,
                user["id"],
            ),
        )
        if body.quantity is not None:
            q(
                """INSERT INTO stock_movements (id, inventory_id, reservation_id, movement_type, quantity_delta, reason, actor_id, created_at)
                   VALUES (%s,%s,NULL,'receipt',%s,%s,%s,%s)""",
                (store.new_id("mov"), iid, body.quantity, body.reason, user["id"], now),
            )
            _append_ledger(
                q,
                transaction_uid=tx_uid,
                incident_id=body.incident_id,
                inventory_id=iid,
                reservation_id=None,
                shipment_id=None,
                event_type="receipt",
                quantity_delta_base=body.quantity,
                unit=body.unit,
                custody_state="depot_stock",
                reason=body.reason,
                actor_id=user["id"],
                proof={"lot_number": body.lot_number, "cold_chain_verified": body.cold_chain_verified},
            )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=body.incident_id, action="inventory.receipt_recorded", entity_type="inventory", entity_id=iid, rationale=body.reason, details={"item_name": body.item_name, "quantity": body.quantity, "pack_size": body.pack_size})
        evts = _notify_events(q, [{"event_type": "inventory.updated", "scope_type": "incident", "scope_id": body.incident_id, "entity_type": "inventory", "entity_id": iid, "entity_version": 1}])
    _fire(evts)
    return {"id": iid, "quantity": body.quantity, "lot_status": body.lot_status, "version": 1}


@router.post("/inventory/{inventory_id}/reconcile")
def reconcile_inventory_lot(inventory_id: str, body: ReconcileLotIn, user=Depends(auth.require_roles("admin", "resources"))):
    now = store.utcnow_iso()
    with store.connect(True) as q:
        inv = q(
            "SELECT i.*, d.incident_id FROM inventories i JOIN depots d ON d.id=i.depot_id WHERE i.id=%s FOR UPDATE",
            (inventory_id,),
        ).fetchone()
        if not inv:
            raise HTTPException(404, "Inventory lot not found")
        auth.check_incident_access(q, user, inv["incident_id"])
        if int(inv["version"]) != body.version:
            raise HTTPException(409, "Inventory version conflict; refresh and retry.")

        new_v = int(inv["version"]) + 1
        old_qty = inv.get("quantity")
        new_qty = body.counted_quantity if body.counted_quantity is not None else old_qty
        next_status = body.lot_status or inv.get("lot_status") or "available"
        next_cc = body.cold_chain_verified if body.cold_chain_verified is not None else bool(inv.get("cold_chain_verified"))

        if new_qty is not None:
            present = int(new_qty) - int(inv["issued_qty"]) + int(inv.get("returned_qty") or 0)
            if present < 0 or present - int(inv["reserved_qty"]) < 0:
                next_status = "reconciliation_error"

        delta = (int(new_qty) - int(old_qty or 0)) if new_qty is not None else 0
        q(
            """UPDATE inventories SET quantity=%s, lot_status=%s, cold_chain_verified=%s, counted_at=%s, updated_by=%s, version=%s
               WHERE id=%s""",
            (new_qty, next_status, next_cc, now if new_qty is not None else inv["counted_at"], user["id"], new_v, inventory_id),
        )
        q(
            "INSERT INTO stock_movements (id, inventory_id, reservation_id, movement_type, quantity_delta, reason, actor_id, created_at) VALUES (%s,%s,NULL,'reconcile',%s,%s,%s,%s)",
            (store.new_id("mov"), inventory_id, delta, body.reason, user["id"], now),
        )
        _append_ledger(
            q,
            transaction_uid=body.transaction_uid,
            incident_id=inv["incident_id"],
            inventory_id=inventory_id,
            reservation_id=None,
            shipment_id=None,
            event_type="quarantine" if next_status == "quarantined" else "reconcile",
            quantity_delta_base=delta,
            unit=inv["unit"],
            custody_state=next_status,
            reason=body.reason,
            actor_id=user["id"],
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=inv["incident_id"], action="inventory.reconciled", entity_type="inventory", entity_id=inventory_id, rationale=body.reason, details={"new_qty": new_qty, "lot_status": next_status})
        evts = _notify_events(q, [{"event_type": "inventory.updated", "scope_type": "incident", "scope_id": inv["incident_id"], "entity_type": "inventory", "entity_id": inventory_id, "entity_version": new_v}])
    _fire(evts)
    return {"id": inventory_id, "quantity": new_qty, "lot_status": next_status, "version": new_v}


@router.post("/resource-requests")
def create_extended_request(body: ExtendedRequestIn, user=Depends(auth.require_roles("admin", "command", "resources"))):
    rid = store.new_id("rrq")
    now = store.utcnow_iso()
    with store.connect(True) as q:
        auth.check_incident_access(q, user, body.incident_id)
        q(
            """INSERT INTO resource_requests
               (id, incident_id, site_id, site_name, verified_need_id, item_name, sku, category, unit, pack_size, pack_unit,
                strength, formulation, requested_qty, urgency, status, due_at, service_window_start, service_window_end,
                allow_split, min_useful_packs, all_or_nothing, cold_chain_required, receiving_capacity_packs,
                required_edge_id, destination_lat, destination_lon, duplicate_of_request_id, waiting_since,
                approved_by, approved_at, created_by, created_at, version)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'open',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1)""",
            (
                rid,
                body.incident_id,
                body.site_id,
                body.site_name,
                body.verified_need_id,
                body.item_name,
                body.sku,
                body.category,
                body.unit,
                body.pack_size,
                body.pack_unit or body.unit,
                body.strength,
                body.formulation,
                body.requested_qty,
                body.urgency,
                body.due_at,
                body.service_window_start,
                body.service_window_end,
                body.allow_split,
                body.min_useful_packs,
                body.all_or_nothing,
                body.cold_chain_required,
                body.receiving_capacity_packs,
                body.required_edge_id,
                body.destination_lat,
                body.destination_lon,
                body.duplicate_of_request_id,
                now,
                user["id"] if body.requested_qty is not None else None,
                now if body.requested_qty is not None else None,
                user["id"],
                now,
            ),
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=body.incident_id, action="resource_request.created", entity_type="resource_request", entity_id=rid, details={"site_name": body.site_name, "item_name": body.item_name, "category": body.category})
        evts = _notify_events(q, [{"event_type": "resource_request.created", "scope_type": "incident", "scope_id": body.incident_id, "entity_type": "resource_request", "entity_id": rid, "entity_version": 1}])
    _fire(evts)
    return {"id": rid, "status": "open", "version": 1}


@router.post("/resource-requests/{request_id}/approve")
def approve_resource_request(request_id: str, body: ApproveRequestIn, user=Depends(auth.require_roles("admin", "command", "resources"))):
    now = store.utcnow_iso()
    with store.connect(True) as q:
        req = q("SELECT * FROM resource_requests WHERE id=%s FOR UPDATE", (request_id,)).fetchone()
        if not req:
            raise HTTPException(404, "Resource request not found")
        auth.check_incident_access(q, user, req["incident_id"])
        if int(req["version"]) != body.version:
            raise HTTPException(409, "Request version conflict; refresh and retry.")
        new_v = int(req["version"]) + 1
        qty = body.approved_qty if body.approved_qty is not None else req["requested_qty"]
        q(
            "UPDATE resource_requests SET requested_qty=%s, approved_by=%s, approved_at=%s, version=%s WHERE id=%s",
            (qty, user["id"], now, new_v, request_id),
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=req["incident_id"], action="resource_request.approved", entity_type="resource_request", entity_id=request_id, rationale=body.rationale, details={"approved_qty": qty})
        evts = _notify_events(q, [{"event_type": "resource_request.approved", "scope_type": "incident", "scope_id": req["incident_id"], "entity_type": "resource_request", "entity_id": request_id, "entity_version": new_v}])
    _fire(evts)
    return {"id": request_id, "approved_qty": qty, "version": new_v}


@router.post("/resource-requests/{request_id}/consolidate")
def consolidate_duplicate_request(request_id: str, body: ConsolidateRequestIn, user=Depends(auth.require_roles("admin", "command", "resources"))):
    with store.connect(True) as q:
        req = q("SELECT * FROM resource_requests WHERE id=%s FOR UPDATE", (request_id,)).fetchone()
        prim = q("SELECT * FROM resource_requests WHERE id=%s", (body.primary_request_id,)).fetchone()
        if not req or not prim or req["incident_id"] != prim["incident_id"]:
            raise HTTPException(404, "Matching requests not found in incident")
        auth.check_incident_access(q, user, req["incident_id"])
        if int(req["version"]) != body.version:
            raise HTTPException(409, "Request version conflict; refresh and retry.")
        new_v = int(req["version"]) + 1
        evid = {"consolidated_from": req["id"], "original_qty": req["requested_qty"], "rationale": body.rationale, "at": store.utcnow_iso()}
        q("UPDATE resource_requests SET duplicate_of_request_id=%s, version=%s WHERE id=%s", (prim["id"], new_v, request_id))
        prev_c = json.loads(prim.get("consolidated_evidence_json") or "[]")
        prev_c.append(evid)
        q("UPDATE resource_requests SET consolidated_evidence_json=%s, version=version+1 WHERE id=%s", (json.dumps(prev_c), prim["id"]))
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=req["incident_id"], action="resource_request.consolidated", entity_type="resource_request", entity_id=request_id, rationale=body.rationale, details={"primary_request_id": prim["id"]})
    return {"id": request_id, "duplicate_of_request_id": prim["id"], "version": new_v}


@router.post("/allocations/policies")
def create_allocation_policy(body: PolicyCreateIn, user=Depends(auth.require_roles("admin", "command", "resources"))):
    pid = store.new_id("pol")
    now = store.utcnow_iso()
    with store.connect(True) as q:
        auth.check_incident_access(q, user, body.incident_id)
        vnum = int(q("SELECT COALESCE(MAX(version_num), 0) AS v FROM allocation_policies WHERE incident_id=%s", (body.incident_id,)).fetchone()["v"]) + 1
        spec = dict(allocation.DEFAULT_POLICY_SPEC)
        spec.update(body.policy_spec or {})
        q(
            """INSERT INTO allocation_policies (id, incident_id, version_num, name, status, policy_json, rationale, created_by, created_at)
               VALUES (%s,%s,%s,%s,'draft',%s,%s,%s,%s)""",
            (pid, body.incident_id, vnum, body.name, json.dumps(spec), body.rationale, user["id"], now),
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=body.incident_id, action="allocation_policy.created", entity_type="allocation_policy", entity_id=pid, rationale=body.rationale)
    return {"id": pid, "version_num": vnum, "status": "draft", "policy_spec": spec}


@router.post("/allocations/policies/{policy_id}/approve")
def approve_allocation_policy(policy_id: str, body: PolicyApproveIn, user=Depends(auth.require_roles("admin", "command", "resources"))):
    now = store.utcnow_iso()
    with store.connect(True) as q:
        pol = q("SELECT * FROM allocation_policies WHERE id=%s FOR UPDATE", (policy_id,)).fetchone()
        if not pol:
            raise HTTPException(404, "Allocation policy not found")
        auth.check_incident_access(q, user, pol["incident_id"])
        q("UPDATE allocation_policies SET status='superseded' WHERE incident_id=%s AND status='approved' AND id != %s", (pol["incident_id"], policy_id))
        q("UPDATE allocation_policies SET status='approved', approved_by=%s, approved_at=%s, rationale=%s WHERE id=%s", (user["id"], now, body.rationale, policy_id))
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=pol["incident_id"], action="allocation_policy.approved", entity_type="allocation_policy", entity_id=policy_id, rationale=body.rationale)
        evts = _notify_events(q, [{"event_type": "allocation_policy.approved", "scope_type": "incident", "scope_id": pol["incident_id"], "entity_type": "allocation_policy", "entity_id": policy_id, "entity_version": int(pol["version_num"])}])
    _fire(evts)
    return {"id": policy_id, "status": "approved", "version_num": pol["version_num"], "approved_at": now}


@router.post("/allocations/solve")
def solve_allocation(body: SolveAllocationIn, user=Depends(auth.require_roles("admin", "resources", "command"))):
    with store.connect(True) as q:
        auth.check_incident_access(q, user, body.incident_id)
        res = allocation.allocate_incident_requests(
            q,
            incident_id=body.incident_id,
            policy_id=body.policy_id,
            allow_unapproved_preview=body.allow_unapproved_preview,
            time_limit_s=body.time_limit_s,
            actor_id=user["id"],
        )
        if res.get("ok") is False:
            raise HTTPException(409, res["reason"])
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=body.incident_id, action="allocation.proposed", entity_type="allocation_run", entity_id=res["id"], details={"solver_status": res["solver_status"], "is_partial": res["is_partial"], "proposal_count": len(res["proposals"])})
        evts = _notify_events(q, [{"event_type": "allocation.proposed", "scope_type": "incident", "scope_id": body.incident_id, "entity_type": "allocation_run", "entity_id": res["id"], "entity_version": 1}])
    _fire(evts)
    return res


@router.get("/allocations/{allocation_id}")
def get_allocation_run(allocation_id: str, user=Depends(auth.current_user)):
    with store.connect(False) as q:
        run = q("SELECT * FROM allocation_runs WHERE id=%s", (allocation_id,)).fetchone()
        if not run:
            raise HTTPException(404, "Allocation run not found")
        auth.check_incident_access(q, user, run["incident_id"])
        items = [dict(x) for x in q("SELECT * FROM allocation_items WHERE allocation_id=%s ORDER BY id ASC", (allocation_id,)).fetchall()]
        for it in items:
            it["route_edge_ids"] = json.loads(it.get("route_edge_ids_json") or "[]")
        return {
            "id": run["id"],
            "incident_id": run["incident_id"],
            "revision": run["revision"],
            "policy_id": run["policy_id"],
            "policy_version": run["policy_version"],
            "method": run["method"],
            "method_version": run["method_version"],
            "solver_version": run["solver_version"],
            "solver_status": run["solver_status"],
            "is_partial": bool(run["is_partial"]),
            "time_limit_s": run["time_limit_s"],
            "solve_ms": run["solve_ms"],
            "classification": run["classification"],
            "status": run["status"],
            "computed_at": str(run["computed_at"]),
            "valid_until": str(run["valid_until"]) if run["valid_until"] else None,
            "reviewed_by": run["reviewed_by"],
            "reviewed_at": str(run["reviewed_at"]) if run["reviewed_at"] else None,
            "review_notes": run["review_notes"],
            "version": run["version"],
            "input_ids": json.loads(run["input_ids_json"]),
            "input_versions": json.loads(run["input_versions_json"]),
            "source_times": json.loads(run["source_times_json"]),
            "objective_summary": json.loads(run["objective_summary_json"]),
            "shortfalls": json.loads(run["shortfalls_json"]),
            "blockers": json.loads(run["blockers_json"]),
            "rejected_options": json.loads(run["rejected_options_json"]),
            "baseline_comparison": json.loads(run["baseline_comparison_json"]) if run["baseline_comparison_json"] else None,
            "independent_verification": json.loads(run["independent_check_json"]) if run["independent_check_json"] else None,
            "metrics": json.loads(run["metrics_json"]) if run["metrics_json"] else None,
            "items": items,
        }


@router.post("/allocations/{allocation_id}/review")
def review_allocation_run(allocation_id: str, body: ReviewAllocationIn, user=Depends(auth.require_roles("admin", "resources", "command"))):
    now = store.utcnow_iso()
    with store.connect(True) as q:
        run = q("SELECT * FROM allocation_runs WHERE id=%s FOR UPDATE", (allocation_id,)).fetchone()
        if not run:
            raise HTTPException(404, "Allocation run not found")
        auth.check_incident_access(q, user, run["incident_id"])
        if int(run["version"]) != body.version:
            raise HTTPException(409, "Allocation run version conflict; refresh and retry.")
        new_v = int(run["version"]) + 1
        next_status = {"approve": "approved", "reject": "rejected", "request_revision": "superseded"}[body.action]
        q(
            "UPDATE allocation_runs SET status=%s, reviewed_by=%s, reviewed_at=%s, review_notes=%s, version=%s WHERE id=%s",
            (next_status, user["id"], now, body.notes, new_v, allocation_id),
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=run["incident_id"], action=f"allocation.{body.action}", entity_type="allocation_run", entity_id=allocation_id, rationale=body.notes)
        evts = _notify_events(q, [{"event_type": "allocation.reviewed", "scope_type": "incident", "scope_id": run["incident_id"], "entity_type": "allocation_run", "entity_id": allocation_id, "entity_version": new_v}])
    _fire(evts)
    return {"id": allocation_id, "status": next_status, "version": new_v}


@router.post("/allocations/{allocation_id}/reserve")
def reserve_from_allocation(allocation_id: str, body: ReserveAllocationIn, user=Depends(auth.require_roles("admin", "resources"))):
    now_dt = store.utcnow()
    now = now_dt.isoformat(timespec="seconds")
    with store.connect(True) as q:
        run = q("SELECT * FROM allocation_runs WHERE id=%s FOR UPDATE", (allocation_id,)).fetchone()
        if not run:
            raise HTTPException(404, "Allocation run not found")
        inc_id = run["incident_id"]
        auth.check_incident_access(q, user, inc_id)
        if int(run["version"]) != body.version:
            raise HTTPException(409, "Allocation version conflict; refresh and retry.")
        if run["classification"] == "proposed_evaluation_only":
            raise HTTPException(409, "Evaluation-only proposal under unapproved policy cannot reserve stock; approve policy first.")
        if run["status"] in ("rejected", "superseded", "invalidated"):
            raise HTTPException(409, f"Allocation is {run['status']} and cannot be reserved.")
        if run["solver_status"] not in ("OPTIMAL", "FEASIBLE"):
            raise HTTPException(409, f"Allocation solver status is {run['solver_status']}; no valid plan to reserve.")
        if run["valid_until"] and datetime.fromisoformat(str(run["valid_until"]).replace("Z", "+00:00")) <= now_dt:
            raise HTTPException(409, "Allocation proposal expired; recompute from fresh data.")

        indep = json.loads(run["independent_check_json"] or "{}")
        if not indep.get("passed"):
            raise HTTPException(409, "Allocation failed independent constraint check.")

        items = [dict(x) for x in q("SELECT * FROM allocation_items WHERE allocation_id=%s ORDER BY id ASC", (allocation_id,)).fetchall()]
        if body.items is not None:
            edit_map = {(e.request_id, e.inventory_id, e.trip_key): e.proposed_packs for e in body.items}
            filtered = []
            for it in items:
                k = (it["request_id"], it["inventory_id"], it["trip_key"])
                if k in edit_map:
                    ps = int(it["pack_size"])
                    it["proposed_packs"] = edit_map[k]
                    it["proposed_units"] = edit_map[k] * ps
                    filtered.append(it)
            items = filtered
        if not items:
            raise HTTPException(409, "Allocation contains no items to reserve.")

        input_versions = json.loads(run["input_versions_json"] or "{}")
        orig_inv_v = input_versions.get("inventory_versions") or {}
        orig_req_v = input_versions.get("request_versions") or {}

        # Deterministic lock order on inventories and requests
        lock_inv_ids = sorted({it["inventory_id"] for it in items})
        lock_req_ids = sorted({it["request_id"] for it in items})
        invs_locked = {}
        for lid in lock_inv_ids:
            row = q("SELECT * FROM inventories WHERE id=%s FOR UPDATE", (lid,)).fetchone()
            if not row:
                raise HTTPException(409, f"Inventory lot {lid} missing; refresh and recompute.")
            if str(lid) in orig_inv_v and int(row["version"]) != int(orig_inv_v[str(lid)]):
                raise HTTPException(409, f"Inventory lot {lid} changed since proposal solve; refresh and re-solve.")
            invs_locked[lid] = dict(row)

        reqs_locked = {}
        for rid in lock_req_ids:
            row = q("SELECT * FROM resource_requests WHERE id=%s AND incident_id=%s FOR UPDATE", (rid, inc_id)).fetchone()
            if not row:
                raise HTTPException(409, f"Request {rid} missing; refresh and recompute.")
            if str(rid) in orig_req_v and int(row["version"]) != int(orig_req_v[str(rid)]):
                raise HTTPException(409, f"Resource request {rid} changed since proposal solve; refresh and re-solve.")
            reqs_locked[rid] = dict(row)

        # Recheck active road observations & route validity before reservation
        obs_rows = q("SELECT * FROM road_observations ORDER BY observed_at DESC").fetchall()
        latest_obs = {}
        for o in obs_rows:
            if o.get("edge_id") and o["edge_id"] not in latest_obs:
                latest_obs[o["edge_id"]] = o

        # Check aggregate free stock per lot and uncommitted need per request before ANY writes
        sum_by_lot: dict[str, int] = {}
        sum_by_req: dict[str, int] = {}
        for it in items:
            u = int(it["proposed_units"])
            lid = it["inventory_id"]
            rid = it["request_id"]
            sum_by_lot[lid] = sum_by_lot.get(lid, 0) + u
            sum_by_req[rid] = sum_by_req.get(rid, 0) + u
            edges_used = json.loads(it.get("route_edge_ids_json") or "[]")
            for eid in edges_used:
                o = latest_obs.get(eid)
                if o and routing._is_active_obs(o, now_dt) and o["status"] != "passable":
                    raise HTTPException(409, f"Route segment {eid} became {o['status']}; recompute allocation before reserving.")
            if it.get("route_version_id"):
                rv = q("SELECT status, expires_at FROM route_versions WHERE id=%s", (it["route_version_id"],)).fetchone()
                if not rv or rv["status"] != "valid":
                    raise HTTPException(409, "Route version was invalidated; recompute before reserving.")

        today = now_dt.date()
        for lid, u in sum_by_lot.items():
            lb = allocation.compute_lot_balances(invs_locked[lid], today=today)
            if not lb["usable"] or lb["free_stock"] is None or u > lb["free_stock"]:
                raise HTTPException(409, f"Insufficient free stock on lot {lid} ({lb.get('free_stock')} free, {u} requested).")

        existing_res = [dict(r) for r in q("SELECT * FROM reservations WHERE incident_id=%s", (inc_id,)).fetchall()]
        existing_sh = [dict(s) for s in q("SELECT * FROM shipments WHERE incident_id=%s", (inc_id,)).fetchall()]
        inv_rids = {r["id"] for r in q("SELECT id FROM route_versions WHERE incident_id=%s AND status='invalidated'", (inc_id,)).fetchall()}
        for rid, u in sum_by_req.items():
            rb = allocation.compute_request_balances(reqs_locked[rid], reservations=existing_res, shipments=existing_sh, invalidated_route_ids=inv_rids)
            if rb["uncommitted_need"] is None or u > rb["uncommitted_need"]:
                raise HTTPException(409, f"Excess commitment prevented on request {rid}: {u} > uncommitted {rb.get('uncommitted_need')}.")

        # Commit reservations, shipments, inventory claims, ledger, and audit atomically
        created_shipments = []
        events_out = []
        for it in items:
            qty = int(it["proposed_units"])
            lid = it["inventory_id"]
            rid = it["request_id"]
            res_id = store.new_id("res")
            sh_id = store.new_id("shp")
            inv = invs_locked[lid]
            q("UPDATE inventories SET reserved_qty=reserved_qty+%s, version=version+1 WHERE id=%s", (qty, lid))
            q(
                """INSERT INTO reservations (id, incident_id, request_id, inventory_id, quantity, status, route_version_id, reserved_by, reserved_at, version)
                   VALUES (%s,%s,%s,%s,%s,'reserved',%s,%s,%s,1)""",
                (res_id, inc_id, rid, lid, qty, it.get("route_version_id"), user["id"], now),
            )
            q(
                """INSERT INTO shipments
                   (id, incident_id, allocation_id, reservation_id, request_id, inventory_id, depot_id, site_id,
                    vehicle_id, route_version_id, route_edge_ids_json, reserved_qty, issued_qty, delivered_qty,
                    returned_qty, status, created_by, created_at, updated_at, version)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0,0,0,'reserved',%s,%s,%s,1)""",
                (
                    sh_id,
                    inc_id,
                    allocation_id,
                    res_id,
                    rid,
                    lid,
                    it.get("depot_id"),
                    it.get("site_id"),
                    it.get("vehicle_id"),
                    it.get("route_version_id"),
                    it.get("route_edge_ids_json") or "[]",
                    qty,
                    user["id"],
                    now,
                    now,
                ),
            )
            q("UPDATE allocation_items SET status='reserved' WHERE id=%s", (it["id"],))
            q(
                """INSERT INTO stock_movements (id, inventory_id, reservation_id, movement_type, quantity_delta, reason, actor_id, created_at)
                   VALUES (%s,%s,%s,'reserve',%s,%s,%s,%s)""",
                (store.new_id("mov"), lid, res_id, -qty, body.rationale, user["id"], now),
            )
            _append_ledger(
                q,
                transaction_uid=store.new_id("tx"),
                incident_id=inc_id,
                inventory_id=lid,
                reservation_id=res_id,
                shipment_id=sh_id,
                event_type="reserve",
                quantity_delta_base=-qty,
                unit=inv["unit"],
                custody_state="reserved",
                reason=body.rationale,
                actor_id=user["id"],
            )
            created_shipments.append({"shipment_id": sh_id, "reservation_id": res_id, "request_id": rid, "inventory_id": lid, "quantity": qty, "status": "reserved"})
            events_out.append({"event_type": "shipment.created", "scope_type": "incident", "scope_id": inc_id, "entity_type": "shipment", "entity_id": sh_id, "entity_version": 1})

        new_av = int(run["version"]) + 1
        q(
            "UPDATE allocation_runs SET status='approved', reviewed_by=%s, reviewed_at=%s, review_notes=%s, version=%s WHERE id=%s",
            (user["id"], now, body.rationale, new_av, allocation_id),
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=inc_id, action="allocation.reserved", entity_type="allocation_run", entity_id=allocation_id, rationale=body.rationale, details={"shipments_created": len(created_shipments)})
        events_out.append({"event_type": "allocation.reserved", "scope_type": "incident", "scope_id": inc_id, "entity_type": "allocation_run", "entity_id": allocation_id, "entity_version": new_av})
        committed = _notify_events(q, events_out)
    _fire(committed)
    return {"allocation_id": allocation_id, "status": "approved", "version": new_v_or_val(new_av), "shipments": created_shipments}


def new_v_or_val(v: int) -> int:
    return v


@router.post("/shipments/{shipment_id}/issue")
def issue_shipment(shipment_id: str, body: IssueShipmentIn, user=Depends(auth.require_roles("admin", "resources"))):
    now_dt = store.utcnow()
    now = now_dt.isoformat(timespec="seconds")
    with store.connect(True) as q:
        if body.idempotency_key:
            dup = q("SELECT shipment_id FROM supply_ledger WHERE transaction_uid=%s", (f"issue:{body.idempotency_key}",)).fetchone()
            if dup:
                cur = q("SELECT * FROM shipments WHERE id=%s", (shipment_id,)).fetchone()
                return {"id": shipment_id, "idempotent_replay": True, "status": cur["status"], "issued_qty": cur["issued_qty"], "version": cur["version"]}

        sh = q("SELECT * FROM shipments WHERE id=%s FOR UPDATE", (shipment_id,)).fetchone()
        if not sh:
            raise HTTPException(404, "Shipment not found")
        auth.check_incident_access(q, user, sh["incident_id"])
        if int(sh["version"]) != body.version:
            raise HTTPException(409, "Shipment version conflict; refresh and retry.")
        if sh["status"] not in ("reserved", "issued", "partially_delivered"):
            raise HTTPException(409, f"Cannot issue shipment in '{sh['status']}' status.")

        unissued = int(sh["reserved_qty"]) - int(sh["issued_qty"])
        issue_qty = body.quantity if body.quantity is not None else unissued
        if issue_qty <= 0 or issue_qty > unissued:
            raise HTTPException(409, f"Invalid issue quantity {issue_qty}; only {unissued} reserved units remain unissued.")

        # Re-verify route clearance before issuing cargo
        obs_rows = q("SELECT * FROM road_observations ORDER BY observed_at DESC").fetchall()
        latest_obs = {}
        for o in obs_rows:
            if o.get("edge_id") and o["edge_id"] not in latest_obs:
                latest_obs[o["edge_id"]] = o
        for eid in json.loads(sh.get("route_edge_ids_json") or "[]"):
            o = latest_obs.get(eid)
            if o and routing._is_active_obs(o, now_dt) and o["status"] != "passable":
                raise HTTPException(409, f"Route segment {eid} is {o['status']}; dispatch held.")

        inv = q("SELECT * FROM inventories WHERE id=%s FOR UPDATE", (sh["inventory_id"],)).fetchone()
        res = q("SELECT * FROM reservations WHERE id=%s FOR UPDATE", (sh["reservation_id"],)).fetchone()
        if int(inv["reserved_qty"]) < issue_qty:
            raise HTTPException(409, "Reserved inventory insufficient to issue.")

        new_issued = int(sh["issued_qty"]) + issue_qty
        new_sh_v = int(sh["version"]) + 1
        q(
            "UPDATE inventories SET reserved_qty=reserved_qty-%s, issued_qty=issued_qty+%s, version=version+1 WHERE id=%s",
            (issue_qty, issue_qty, inv["id"]),
        )
        res_next_status = "issued" if new_issued >= int(sh["reserved_qty"]) else res["status"]
        q("UPDATE reservations SET status=%s, version=version+1 WHERE id=%s", (res_next_status, res["id"]))
        q(
            "UPDATE shipments SET issued_qty=%s, status='issued', custody_holder=%s, updated_at=%s, version=%s WHERE id=%s",
            (new_issued, body.custody_holder, now, new_sh_v, shipment_id),
        )
        q(
            "INSERT INTO stock_movements (id, inventory_id, reservation_id, movement_type, quantity_delta, reason, actor_id, created_at) VALUES (%s,%s,%s,'issue',%s,%s,%s,%s)",
            (store.new_id("mov"), inv["id"], res["id"], -issue_qty, body.reason, user["id"], now),
        )
        _append_ledger(
            q,
            transaction_uid=f"issue:{body.idempotency_key}" if body.idempotency_key else store.new_id("tx"),
            incident_id=sh["incident_id"],
            inventory_id=inv["id"],
            reservation_id=res["id"],
            shipment_id=shipment_id,
            event_type="issue",
            quantity_delta_base=-issue_qty,
            unit=inv["unit"],
            custody_state="in_transit",
            reason=body.reason,
            actor_id=user["id"],
            proof={"custody_holder": body.custody_holder, "issued_qty": new_issued},
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=sh["incident_id"], action="shipment.issued", entity_type="shipment", entity_id=shipment_id, rationale=body.reason, details={"issued_qty": issue_qty, "total_issued": new_issued})
        evts = _notify_events(q, [{"event_type": "shipment.issued", "scope_type": "incident", "scope_id": sh["incident_id"], "entity_type": "shipment", "entity_id": shipment_id, "entity_version": new_sh_v}])
    _fire(evts)
    return {"id": shipment_id, "status": "issued", "issued_qty": new_issued, "in_transit_qty": new_issued - int(sh["delivered_qty"]) - int(sh["returned_qty"]), "version": new_sh_v}


@router.post("/shipments/{shipment_id}/confirm-delivery")
def confirm_shipment_delivery(shipment_id: str, body: ConfirmDeliveryIn, user=Depends(auth.require_roles("admin", "resources", "rescue"))):
    now = store.utcnow_iso()
    tx_uid = f"deliver:{body.idempotency_key}"
    with store.connect(True) as q:
        dup = q("SELECT shipment_id FROM supply_ledger WHERE transaction_uid=%s", (tx_uid,)).fetchone()
        if dup:
            cur = q("SELECT * FROM shipments WHERE id=%s", (shipment_id,)).fetchone()
            return {
                "id": shipment_id,
                "idempotent_replay": True,
                "status": cur["status"],
                "delivered_qty": int(cur["delivered_qty"]),
                "in_transit_qty": max(0, int(cur["issued_qty"]) - int(cur["delivered_qty"]) - int(cur["returned_qty"])),
                "version": int(cur["version"]),
            }

        sh = q("SELECT * FROM shipments WHERE id=%s FOR UPDATE", (shipment_id,)).fetchone()
        if not sh:
            raise HTTPException(404, "Shipment not found")
        auth.check_incident_access(q, user, sh["incident_id"])
        if int(sh["version"]) != body.version:
            raise HTTPException(409, "Shipment version conflict; refresh and retry.")

        in_transit = int(sh["issued_qty"]) - int(sh["delivered_qty"]) - int(sh["returned_qty"])
        if body.delivered_qty > in_transit:
            raise HTTPException(409, f"Cannot confirm {body.delivered_qty} delivered; only {in_transit} in transit.")
        if sh["status"] not in ("issued", "in_transit", "partially_delivered", "held"):
            raise HTTPException(409, f"Shipment in '{sh['status']}' state has no issued cargo to confirm delivered.")

        inv = q("SELECT * FROM inventories WHERE id=%s FOR UPDATE", (sh["inventory_id"],)).fetchone()
        req = q("SELECT * FROM resource_requests WHERE id=%s FOR UPDATE", (sh["request_id"],)).fetchone()
        res = q("SELECT * FROM reservations WHERE id=%s FOR UPDATE", (sh["reservation_id"],)).fetchone()

        new_deliv = int(sh["delivered_qty"]) + body.delivered_qty
        rem_transit = in_transit - body.delivered_qty
        next_sh_status = "delivered" if (rem_transit == 0 and int(sh["issued_qty"]) >= int(sh["reserved_qty"])) else "partially_delivered"
        new_sh_v = int(sh["version"]) + 1

        # Privacy-safe proof of delivery (no citizen phone/contact/message)
        pod = {
            "receiver_role": body.receiver_role,
            "verified_by_user_id": user["id"],
            "confirmed_at": now,
            "handoff_notes": body.handoff_notes,
            "proof_ref": body.proof_ref,
        }
        q(
            "UPDATE shipments SET delivered_qty=%s, status=%s, proof_of_delivery_json=%s, handoff_notes=%s, updated_at=%s, version=%s WHERE id=%s",
            (new_deliv, next_sh_status, json.dumps(pod), body.handoff_notes, now, new_sh_v, shipment_id),
        )
        q(
            "UPDATE inventories SET delivered_qty=delivered_qty+%s, version=version+1 WHERE id=%s",
            (body.delivered_qty, inv["id"]),
        )
        new_req_deliv = int(req.get("delivered_qty") or 0) + body.delivered_qty
        req_status = "fulfilled" if (req["requested_qty"] is not None and new_req_deliv >= int(req["requested_qty"])) else "partially_allocated"
        q(
            "UPDATE resource_requests SET delivered_qty=%s, status=%s, version=version+1 WHERE id=%s",
            (new_req_deliv, req_status, req["id"]),
        )
        if next_sh_status == "delivered":
            q("UPDATE reservations SET status='delivered', version=version+1 WHERE id=%s", (res["id"],))
        q(
            "INSERT INTO stock_movements (id, inventory_id, reservation_id, movement_type, quantity_delta, reason, actor_id, created_at) VALUES (%s,%s,%s,'deliver',0,%s,%s,%s)",
            (store.new_id("mov"), inv["id"], res["id"], body.handoff_notes, user["id"], now),
        )
        _append_ledger(
            q,
            transaction_uid=tx_uid,
            incident_id=sh["incident_id"],
            inventory_id=inv["id"],
            reservation_id=res["id"],
            shipment_id=shipment_id,
            event_type="deliver",
            quantity_delta_base=0,
            unit=inv["unit"],
            custody_state="delivered",
            reason=body.handoff_notes,
            actor_id=user["id"],
            proof=pod,
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=sh["incident_id"], action="shipment.delivered", entity_type="shipment", entity_id=shipment_id, rationale=body.handoff_notes, details={"delivered_qty": body.delivered_qty, "total_delivered": new_deliv})
        evts = _notify_events(q, [{"event_type": "shipment.delivered", "scope_type": "incident", "scope_id": sh["incident_id"], "entity_type": "shipment", "entity_id": shipment_id, "entity_version": new_sh_v}])
    _fire(evts)
    return {"id": shipment_id, "idempotent_replay": False, "status": next_sh_status, "delivered_qty": new_deliv, "in_transit_qty": rem_transit, "version": new_sh_v}


@router.post("/shipments/{shipment_id}/return")
def return_shipment_cargo(shipment_id: str, body: ReturnShipmentIn, user=Depends(auth.require_roles("admin", "resources"))):
    if not body.handoff_verified:
        raise HTTPException(409, "Physical handoff verification is required before recording returned stock.")
    now = store.utcnow_iso()
    with store.connect(True) as q:
        sh = q("SELECT * FROM shipments WHERE id=%s FOR UPDATE", (shipment_id,)).fetchone()
        if not sh:
            raise HTTPException(404, "Shipment not found")
        auth.check_incident_access(q, user, sh["incident_id"])
        if int(sh["version"]) != body.version:
            raise HTTPException(409, "Shipment version conflict; refresh and retry.")
        in_transit = int(sh["issued_qty"]) - int(sh["delivered_qty"]) - int(sh["returned_qty"])
        if body.returned_qty > in_transit:
            raise HTTPException(409, f"Return quantity ({body.returned_qty}) exceeds in-transit cargo ({in_transit}).")

        inv = q("SELECT * FROM inventories WHERE id=%s FOR UPDATE", (sh["inventory_id"],)).fetchone()
        new_ret = int(sh["returned_qty"]) + body.returned_qty
        new_sh_v = int(sh["version"]) + 1
        rem_transit = in_transit - body.returned_qty
        next_sh_status = "returned" if rem_transit == 0 else sh["status"]
        q(
            "UPDATE shipments SET returned_qty=%s, status=%s, handoff_notes=%s, updated_at=%s, version=%s WHERE id=%s",
            (new_ret, next_sh_status, body.reason, now, new_sh_v, shipment_id),
        )
        if body.condition == "usable":
            q("UPDATE inventories SET returned_qty=returned_qty+%s, version=version+1 WHERE id=%s", (body.returned_qty, inv["id"]))
            ledger_evt = "return"
            delta_m = body.returned_qty
        elif body.condition == "damaged":
            ledger_evt = "quarantine"
            delta_m = 0
        else:
            ledger_evt = "loss"
            delta_m = 0

        _append_ledger(
            q,
            transaction_uid=body.transaction_uid,
            incident_id=sh["incident_id"],
            inventory_id=inv["id"],
            reservation_id=sh["reservation_id"],
            shipment_id=shipment_id,
            event_type=ledger_evt,
            quantity_delta_base=delta_m,
            unit=inv["unit"],
            custody_state=f"returned_{body.condition}",
            reason=body.reason,
            actor_id=user["id"],
        )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=sh["incident_id"], action=f"shipment.return_{body.condition}", entity_type="shipment", entity_id=shipment_id, rationale=body.reason, details={"returned_qty": body.returned_qty})
        evts = _notify_events(q, [{"event_type": "shipment.returned", "scope_type": "incident", "scope_id": sh["incident_id"], "entity_type": "shipment", "entity_id": shipment_id, "entity_version": new_sh_v}])
    _fire(evts)
    return {"id": shipment_id, "status": next_sh_status, "condition": body.condition, "returned_qty": new_ret, "version": new_sh_v}


@router.post("/shipments/{shipment_id}/release")
def release_unissued_shipment(shipment_id: str, body: ReleaseShipmentIn, user=Depends(auth.require_roles("admin", "resources"))):
    now = store.utcnow_iso()
    with store.connect(True) as q:
        sh = q("SELECT * FROM shipments WHERE id=%s FOR UPDATE", (shipment_id,)).fetchone()
        if not sh:
            raise HTTPException(404, "Shipment not found")
        auth.check_incident_access(q, user, sh["incident_id"])
        if int(sh["version"]) != body.version:
            raise HTTPException(409, "Shipment version conflict; refresh and retry.")
        if int(sh["issued_qty"]) > 0 or sh["status"] not in ("reserved", "held"):
            raise HTTPException(409, "Only unissued shipments can be released back to free stock; use physical return for issued cargo.")

        res = q("SELECT * FROM reservations WHERE id=%s FOR UPDATE", (sh["reservation_id"],)).fetchone()
        inv = q("SELECT * FROM inventories WHERE id=%s FOR UPDATE", (sh["inventory_id"],)).fetchone()
        qty = int(sh["reserved_qty"])
        new_sh_v = int(sh["version"]) + 1
        q("UPDATE shipments SET status='released', updated_at=%s, version=%s WHERE id=%s", (now, new_sh_v, shipment_id))
        if res and res["status"] == "reserved":
            q("UPDATE reservations SET status='released', released_at=%s, version=version+1 WHERE id=%s", (now, res["id"]))
            q("UPDATE inventories SET reserved_qty=CASE WHEN reserved_qty>=%s THEN reserved_qty-%s ELSE 0 END, version=version+1 WHERE id=%s", (qty, qty, inv["id"]))
            q(
                "INSERT INTO stock_movements (id, inventory_id, reservation_id, movement_type, quantity_delta, reason, actor_id, created_at) VALUES (%s,%s,%s,'release',%s,%s,%s,%s)",
                (store.new_id("mov"), inv["id"], res["id"], qty, body.reason, user["id"], now),
            )
            _append_ledger(
                q,
                transaction_uid=store.new_id("tx"),
                incident_id=sh["incident_id"],
                inventory_id=inv["id"],
                reservation_id=res["id"],
                shipment_id=shipment_id,
                event_type="release",
                quantity_delta_base=qty,
                unit=inv["unit"],
                custody_state="released",
                reason=body.reason,
                actor_id=user["id"],
            )
        store.record_audit(q, actor_user_id=user["id"], actor_role=user["role"], incident_id=sh["incident_id"], action="shipment.released", entity_type="shipment", entity_id=shipment_id, rationale=body.reason)
        evts = _notify_events(q, [{"event_type": "shipment.released", "scope_type": "incident", "scope_id": sh["incident_id"], "entity_type": "shipment", "entity_id": shipment_id, "entity_version": new_sh_v}])
    _fire(evts)
    return {"id": shipment_id, "status": "released", "version": new_sh_v}


@router.get("/incidents/{incident_id}/supply-summary")
def get_supply_summary(incident_id: str, user=Depends(auth.current_user)):
    with store.connect(False) as q:
        auth.check_incident_access(q, user, incident_id)
        today = store.utcnow().date()
        invs = [dict(r) for r in q("SELECT i.*, d.name AS depot_name FROM inventories i JOIN depots d ON d.id=i.depot_id WHERE d.incident_id=%s ORDER BY i.item_name ASC, i.id ASC", (incident_id,)).fetchall()]
        reqs = [dict(r) for r in q("SELECT * FROM resource_requests WHERE incident_id=%s ORDER BY created_at DESC, id ASC", (incident_id,)).fetchall()]
        reservations = [dict(r) for r in q("SELECT * FROM reservations WHERE incident_id=%s", (incident_id,)).fetchall()]
        shipments = [dict(s) for s in q("SELECT * FROM shipments WHERE incident_id=%s ORDER BY created_at DESC", (incident_id,)).fetchall()]
        inv_rids = {r["id"] for r in q("SELECT id FROM route_versions WHERE incident_id=%s AND status='invalidated'", (incident_id,)).fetchall()}
        vehicles = [dict(v) for v in q("SELECT * FROM vehicles WHERE incident_id=%s ORDER BY name ASC", (incident_id,)).fetchall()]
        policies = [dict(p) for p in q("SELECT * FROM allocation_policies WHERE incident_id=%s ORDER BY version_num DESC", (incident_id,)).fetchall()]
        runs = [dict(ar) for ar in q("SELECT id, revision, policy_id, policy_version, solver_status, is_partial, classification, status, solve_ms, computed_at, valid_until, version FROM allocation_runs WHERE incident_id=%s ORDER BY revision DESC LIMIT 20", (incident_id,)).fetchall()]
        ledger = [dict(l) for l in q("SELECT * FROM supply_ledger WHERE incident_id=%s ORDER BY created_at DESC LIMIT 50", (incident_id,)).fetchall()]

        lot_balances = {i["id"]: allocation.compute_lot_balances(i, today=today) for i in invs}
        req_balances = {r["id"]: allocation.compute_request_balances(r, reservations=reservations, shipments=shipments, invalidated_route_ids=inv_rids) for r in reqs}

        for p in policies:
            p["policy_spec"] = json.loads(p["policy_json"])

        return {
            "incident_id": incident_id,
            "lots": [{**i, "balances": lot_balances[i["id"]]} for i in invs],
            "requests": [{**r, "balances": req_balances[r["id"]]} for r in reqs],
            "vehicles": vehicles,
            "policies": policies,
            "allocation_runs": runs,
            "shipments": shipments,
            "ledger": ledger,
        }


@router.get("/incidents/{incident_id}/supply-metrics")
def get_supply_metrics(incident_id: str, user=Depends(auth.current_user)):
    with store.connect(False) as q:
        auth.check_incident_access(q, user, incident_id)
        latest = q("SELECT metrics_json, solver_status, is_partial, computed_at FROM allocation_runs WHERE incident_id=%s ORDER BY revision DESC LIMIT 1", (incident_id,)).fetchone()
        reqs = [dict(r) for r in q("SELECT * FROM resource_requests WHERE incident_id=%s", (incident_id,)).fetchall()]
        reservations = [dict(r) for r in q("SELECT * FROM reservations WHERE incident_id=%s", (incident_id,)).fetchall()]
        shipments = [dict(s) for s in q("SELECT * FROM shipments WHERE incident_id=%s", (incident_id,)).fetchall()]
        invs = [dict(i) for i in q("SELECT i.* FROM inventories i JOIN depots d ON d.id=i.depot_id WHERE d.incident_id=%s", (incident_id,)).fetchall()]
        inv_rids = {r["id"] for r in q("SELECT id FROM route_versions WHERE incident_id=%s AND status='invalidated'", (incident_id,)).fetchall()}
        now_dt = store.utcnow()
        today = now_dt.date()
        lot_bals = {i["id"]: allocation.compute_lot_balances(i, today=today) for i in invs}
        req_bals = {r["id"]: allocation.compute_request_balances(r, reservations=reservations, shipments=shipments, invalidated_route_ids=inv_rids) for r in reqs}
        groups = {}
        for r in reqs:
            if r.get("duplicate_of_request_id") or not req_bals[r["id"]]["approved_qty"]:
                continue
            sk = r.get("site_id") or r["site_name"].strip().lower()
            ik = (r["item_name"].lower(), r["unit"].lower())
            gk = (r["urgency"], sk, ik)
            g = groups.setdefault(gk, {"request_ids": [], "approved_units": 0, "committed_units": 0, "uncommitted_units": 0, "eligible_for_floor": True, "wait_hours": 0})
            rb = req_bals[r["id"]]
            g["request_ids"].append(r["id"])
            g["approved_units"] += int(rb["approved_qty"])
            g["committed_units"] += int(rb["committed_units"])
            g["uncommitted_units"] += int(rb["uncommitted_need"] or 0)
        live_m = allocation.compute_supply_metrics_from_state(reqs=reqs, req_balances=req_bals, proposed_by_req={}, lot_balances=lot_bals, groups=groups, now_dt=now_dt)
        return {
            "incident_id": incident_id,
            "live_metrics": live_m,
            "latest_run_metrics": json.loads(latest["metrics_json"]) if (latest and latest["metrics_json"]) else None,
            "latest_solver_status": latest["solver_status"] if latest else None,
        }
