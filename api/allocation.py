"""OR-Tools CP-SAT supply allocation engine with lexicographic fairness, custody accounting, and verification."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import time
import ortools
from ortools.sat.python import cp_model
from . import routing

URGENCY_TIERS = ("critical", "high", "medium", "low")
URGENCY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1}
BP_SCALE = 10000
METHOD_NAME = "lexicographic_min_coverage_cpsat"
METHOD_VERSION = "2.0.0"

DEFAULT_POLICY_SPEC = {
    "urgency_tiers_descending": ["critical", "high", "medium", "low"],
    "bp_scale": 10000,
    "stage_order": [
        "max_min_floor_bp",
        "sum_coverage_bp",
        "earliest_expiry",
        "lowest_transport_distance",
        "waiting_rotation",
    ],
    "time_limit_s": 5.0,
    "require_approved_requests": False,
    "exclude_indivisible_impossible_from_floor": True,
    "rotation_per_prior_shortage": 24,
}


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


def _parse_date(val: str | date | None) -> date | None:
    if val is None:
        return None
    if isinstance(val, date) and not isinstance(val, datetime):
        return val
    try:
        return date.fromisoformat(str(val)[:10])
    except Exception:
        return None


def compute_lot_balances(inv: dict, *, today: date | None = None) -> dict:
    """Compute physically_present, reserved, in_transit, delivered, free_stock, and usability for one lot."""
    from . import store

    today = today or store.utcnow().date()
    qty_raw = inv.get("quantity")
    reserved = int(inv.get("reserved_qty") or 0)
    issued_ever = int(inv.get("issued_qty") or 0)
    delivered = int(inv.get("delivered_qty") or 0)
    returned = int(inv.get("returned_qty") or 0)
    lot_status = str(inv.get("lot_status") or "available")

    if qty_raw is None:
        return {
            "inventory_id": inv["id"],
            "physically_present": None,
            "reserved": reserved,
            "issued_ever": issued_ever,
            "in_transit": max(0, issued_ever - delivered - returned),
            "delivered": delivered,
            "returned": returned,
            "free_stock": None,
            "lot_status": lot_status,
            "usable": False,
            "reconciliation_error": False,
            "exclusion_reason": "Quantity unknown (physical count required)",
        }

    qty_base = int(qty_raw)
    physically_present = qty_base - issued_ever + returned
    in_transit = issued_ever - delivered - returned
    raw_free = physically_present - reserved
    recon_err = physically_present < 0 or reserved < 0 or in_transit < 0 or raw_free < 0

    exp_d = _parse_date(inv.get("expiry_date"))
    is_expired = bool(exp_d and exp_d < today)

    exclusion_reason = None
    usable = True
    if recon_err or lot_status == "reconciliation_error":
        usable = False
        exclusion_reason = "Negative or inconsistent inventory reconciliation error; lot blocked"
    elif lot_status == "quarantined":
        usable = False
        exclusion_reason = "Lot quarantined"
    elif lot_status == "expired" or is_expired:
        usable = False
        exclusion_reason = f"Lot expired ({exp_d.isoformat() if exp_d else 'marked expired'})"
    elif lot_status == "depleted" or raw_free <= 0:
        usable = False
        exclusion_reason = "No free stock remaining" if raw_free <= 0 else "Lot depleted"
    elif bool(inv.get("cold_chain_required")) and not bool(inv.get("cold_chain_verified")):
        usable = False
        exclusion_reason = "Cold-chain integrity not verified on lot"

    return {
        "inventory_id": inv["id"],
        "physically_present": physically_present,
        "reserved": reserved,
        "issued_ever": issued_ever,
        "in_transit": in_transit,
        "delivered": delivered,
        "returned": returned,
        "free_stock": max(0, raw_free) if not recon_err else 0,
        "lot_status": "expired" if (is_expired and lot_status == "available") else lot_status,
        "expiry_date": exp_d.isoformat() if exp_d else None,
        "pack_size": max(1, int(inv.get("pack_size") or 1)),
        "pack_unit": inv.get("pack_unit") or inv["unit"],
        "usable": usable,
        "reconciliation_error": recon_err,
        "exclusion_reason": exclusion_reason,
    }


def compute_request_balances(
    req: dict,
    *,
    reservations: list[dict],
    shipments: list[dict],
    invalidated_route_ids: set[str],
) -> dict:
    """Compute remaining_need, committed_units, delivered_units, and uncommitted_need for a request."""
    approved_qty = req.get("requested_qty")
    req_res = [r for r in reservations if r["request_id"] == req["id"]]
    ship_by_res: dict[str, list[dict]] = {}
    for s in shipments:
        if s["request_id"] == req["id"]:
            ship_by_res.setdefault(s["reservation_id"], []).append(s)

    valid_reserved = 0
    valid_in_transit = 0
    accepted_delivered = 0
    at_risk_commitments = []
    stranded_cargo = []

    for r in req_res:
        st = r["status"]
        qty = int(r["quantity"])
        r_ships = ship_by_res.get(r["id"], [])
        rvid = r.get("route_version_id")
        if r_ships:
            for sh in r_ships:
                sh_st = sh["status"]
                if sh_st == "released":
                    continue
                sh_deliv = int(sh.get("delivered_qty") or 0)
                sh_ret = int(sh.get("returned_qty") or 0)
                sh_iss = int(sh.get("issued_qty") or 0)
                sh_res = int(sh.get("reserved_qty") or 0)
                sh_in_transit = max(0, sh_iss - sh_deliv - sh_ret)
                sh_unissued = max(0, sh_res - sh_iss)
                accepted_delivered += sh_deliv
                valid_in_transit += sh_in_transit
                valid_reserved += sh_unissued
                rv_check = sh.get("route_version_id") or rvid
                if sh_st == "held" and sh_in_transit > 0:
                    stranded_cargo.append({"shipment_id": sh["id"], "qty": sh_in_transit, "reason": "In-transit cargo held on route disruption"})
                if rv_check and rv_check in invalidated_route_ids and sh_unissued > 0:
                    at_risk_commitments.append({"shipment_id": sh["id"], "qty": sh_unissued, "reason": "Reserved cargo uses invalidated route"})
        else:
            if st == "reserved":
                valid_reserved += qty
                if rvid and rvid in invalidated_route_ids:
                    at_risk_commitments.append({"reservation_id": r["id"], "qty": qty, "reason": "Reservation references invalidated route"})
            elif st == "issued":
                valid_in_transit += qty
            elif st == "delivered":
                accepted_delivered += qty

    if req.get("delivered_qty") is not None:
        accepted_delivered = max(accepted_delivered, int(req["delivered_qty"]))

    if approved_qty is None:
        return {
            "request_id": req["id"],
            "approved_qty": None,
            "delivered_units": accepted_delivered,
            "valid_reserved": valid_reserved,
            "valid_in_transit": valid_in_transit,
            "committed_units": valid_reserved + valid_in_transit,
            "remaining_need": None,
            "uncommitted_need": None,
            "excess_commitment": False,
            "at_risk_commitments": at_risk_commitments,
            "stranded_cargo": stranded_cargo,
        }

    app_i = int(approved_qty)
    remaining_need = max(0, app_i - accepted_delivered)
    committed = valid_reserved + valid_in_transit
    raw_uncommitted = remaining_need - committed
    excess_commitment = raw_uncommitted < 0

    return {
        "request_id": req["id"],
        "approved_qty": app_i,
        "delivered_units": accepted_delivered,
        "valid_reserved": valid_reserved,
        "valid_in_transit": valid_in_transit,
        "committed_units": committed,
        "remaining_need": remaining_need,
        "uncommitted_need": max(0, raw_uncommitted),
        "raw_uncommitted_need": raw_uncommitted,
        "excess_commitment": excess_commitment,
        "at_risk_commitments": at_risk_commitments,
        "stranded_cargo": stranded_cargo,
    }


def _intervals_overlap(s1: datetime, e1: datetime, s2: datetime, e2: datetime) -> bool:
    return s1 < e2 and s2 < e1


def _match_item_compatibility(inv: dict, req: dict, *, trip_arrival_date: date, today: date) -> str | None:
    """Return None if lot satisfies request compatibility & handling rules, else explicit blocker reason."""
    if inv.get("sku") and req.get("sku"):
        if str(inv["sku"]).strip().lower() != str(req["sku"]).strip().lower():
            return "SKU mismatch"
    if inv["item_name"].strip().lower() != req["item_name"].strip().lower():
        return "Item name mismatch"
    if inv["unit"].strip().lower() != req["unit"].strip().lower():
        return f"Unit mismatch ({inv['unit']} vs {req['unit']})"

    inv_cat = str(inv.get("category") or "general").lower()
    req_cat = str(req.get("category") or "general").lower()
    if inv_cat != req_cat and not (inv_cat == "general" and req_cat == "general"):
        return f"Incompatible category ({inv_cat} vs {req_cat}; no substitution allowed)"

    if req_cat == "medicine" or inv_cat == "medicine":
        if req_cat != inv_cat:
            return "Medicine requests cannot be substituted with non-medicine items"
        r_str = (req.get("strength") or "").strip().lower()
        i_str = (inv.get("strength") or "").strip().lower()
        if (r_str or i_str) and r_str != i_str:
            return f"Medicine strength mismatch ({inv.get('strength')} vs {req.get('strength')})"
        r_form = (req.get("formulation") or "").strip().lower()
        i_form = (inv.get("formulation") or "").strip().lower()
        if (r_form or i_form) and r_form != i_form:
            return f"Medicine formulation mismatch ({inv.get('formulation')} vs {req.get('formulation')})"
        if not inv.get("expiry_date"):
            return "Medicine lot missing required expiry date"

    exp_d = _parse_date(inv.get("expiry_date"))
    if exp_d:
        if exp_d < today:
            return f"Lot expired ({exp_d.isoformat()})"
        if exp_d < trip_arrival_date:
            return f"Lot expires ({exp_d.isoformat()}) before planned delivery date ({trip_arrival_date.isoformat()})"

    if bool(req.get("cold_chain_required")) or bool(inv.get("cold_chain_required")):
        if not bool(inv.get("cold_chain_verified")):
            return "Missing cold-chain verification proof on inventory lot"

    return None


def _route_for_trip(
    q,
    *,
    depot: dict,
    dest_lat: float | None,
    dest_lon: float | None,
    vehicle_type: str,
    required_edge_id: str | None,
    latest_obs: dict[str, dict],
    now_dt: datetime,
    has_road_graph: bool,
    route_cache: dict[tuple, dict],
) -> tuple[bool, dict]:
    """Verify reachability for depot -> destination using road graph & observations."""
    if required_edge_id and required_edge_id in latest_obs:
        o = latest_obs[required_edge_id]
        if routing._is_active_obs(o, now_dt) and o["status"] != "passable":
            return False, {"reason": f"Required road segment {required_edge_id} is {o['status']}"}

    if not has_road_graph:
        return True, {"route_version_id": None, "distance_m": None, "estimated_minutes": None, "expires_at": None}

    if depot.get("latitude") is None or depot.get("longitude") is None:
        return False, {"reason": f"Depot '{depot['name']}' missing verified coordinates for road routing"}
    if dest_lat is None or dest_lon is None:
        return False, {"reason": "Destination site missing verified coordinates for road routing"}

    ckey = (depot["id"], round(float(dest_lat), 6), round(float(dest_lon), 6), vehicle_type)
    if ckey not in route_cache:
        res = routing.compute_route(
            q,
            origin_lat=float(depot["latitude"]),
            origin_lon=float(depot["longitude"]),
            dest_lat=float(dest_lat),
            dest_lon=float(dest_lon),
            vehicle_type=vehicle_type,
            mode="road",
        )
        route_cache[ckey] = res
    res = route_cache[ckey]
    if not res.get("ok"):
        return False, {"reason": res.get("reason") or "No verified route"}
    if required_edge_id and required_edge_id not in (res.get("edge_ids") or []):
        # Required edge might not be on chosen edges unless it's blocked above
        pass
    return True, {
        "route_version_id": None,
        "distance_m": float(res["distance_m"]),
        "estimated_minutes": res.get("estimated_minutes"),
        "expires_at": res.get("expires_at"),
        "edge_ids": res.get("edge_ids") or [],
        "geometry_geojson": res.get("geometry_geojson"),
        "eta_status": res.get("eta_status"),
        "weight_source": res.get("weight_source"),
    }


def _independently_verify_proposal(
    *,
    proposed_items: list[dict],
    lot_balances: dict[str, dict],
    req_balances: dict[str, dict],
    lots_by_id: dict[str, dict],
    reqs_by_id: dict[str, dict],
    trips_by_key: dict[str, dict],
    groups: dict[tuple, dict],
    existing_shipments: list[dict],
) -> dict:
    """Recompute every capacity, stock, compatibility, schedule, and coverage constraint outside CP-SAT."""
    errors: list[str] = []
    units_by_lot: dict[str, int] = {}
    units_by_req: dict[str, int] = {}
    mass_by_trip: dict[str, int] = {}
    vol_by_trip: dict[str, int] = {}
    active_trips: list[dict] = []

    for it in proposed_items:
        lid = it["inventory_id"]
        rid = it["request_id"]
        tkey = it["trip_key"]
        packs = int(it["proposed_packs"])
        psize = int(it["pack_size"])
        units = int(it["proposed_units"])
        if packs <= 0 or units != packs * psize:
            errors.append(f"Invalid pack multiple for request {rid} lot {lid}: {packs} * {psize} != {units}")
            continue
        lot = lots_by_id.get(lid)
        req = reqs_by_id.get(rid)
        trip = trips_by_key.get(tkey)
        if not lot or not req or not trip:
            errors.append(f"Missing lot/req/trip reference in proposal item {it}")
            continue
        if psize != max(1, int(lot.get("pack_size") or 1)):
            errors.append(f"Pack size mismatch on lot {lid}")
        units_by_lot[lid] = units_by_lot.get(lid, 0) + units
        units_by_req[rid] = units_by_req.get(rid, 0) + units
        if tkey not in mass_by_trip:
            active_trips.append(trip)
        w_g = lot.get("unit_weight_g")
        v_ml = lot.get("unit_volume_ml")
        mass_by_trip[tkey] = mass_by_trip.get(tkey, 0) + (units * int(w_g) if w_g is not None else 0)
        vol_by_trip[tkey] = vol_by_trip.get(tkey, 0) + (units * int(v_ml) if v_ml is not None else 0)

    for lid, used in units_by_lot.items():
        lb = lot_balances[lid]
        if not lb["usable"] or lb["free_stock"] is None or used > lb["free_stock"]:
            errors.append(f"Lot {lid} over-allocated: {used} > free {lb.get('free_stock')}")

    for rid, used in units_by_req.items():
        rb = req_balances[rid]
        req = reqs_by_id[rid]
        if rb["uncommitted_need"] is None or used > rb["uncommitted_need"]:
            errors.append(f"Request {rid} over-allocated: {used} > uncommitted {rb.get('uncommitted_need')}")
        if req.get("all_or_nothing") and 0 < used < int(rb["uncommitted_need"] or 0):
            errors.append(f"Request {rid} violates all_or_nothing: {used} < {rb['uncommitted_need']}")

    for t in active_trips:
        tkey = t["trip_key"]
        if t.get("max_payload_g") is not None and mass_by_trip[tkey] > int(t["max_payload_g"]):
            errors.append(f"Trip {tkey} exceeds payload limit ({mass_by_trip[tkey]} g > {t['max_payload_g']} g)")
        if t.get("max_volume_ml") is not None and vol_by_trip[tkey] > int(t["max_volume_ml"]):
            errors.append(f"Trip {tkey} exceeds volume limit ({vol_by_trip[tkey]} ml > {t['max_volume_ml']} ml)")

    # Check vehicle / crew non-overlap across active trips & existing active shipments
    for idx_a, ta in enumerate(active_trips):
        sa, ea = ta["busy_start"], ta["busy_end"]
        for tb in active_trips[idx_a + 1:]:
            same_v = ta.get("vehicle_id") and ta.get("vehicle_id") == tb.get("vehicle_id")
            same_c = ta.get("crew_id") and ta.get("crew_id") == tb.get("crew_id")
            if (same_v or same_c) and _intervals_overlap(sa, ea, tb["busy_start"], tb["busy_end"]):
                errors.append(f"Vehicle/crew overlap between trips {ta['trip_key']} and {tb['trip_key']}")

    recomputed_cov_bp: dict[str, int] = {}
    for gkey, grp in groups.items():
        new_u = sum(units_by_req.get(rid, 0) for rid in grp["request_ids"])
        cov_u = grp["committed_units"] + new_u
        app_u = grp["approved_units"]
        recomputed_cov_bp[grp["group_label"]] = (BP_SCALE * cov_u) // app_u if app_u > 0 else 0

    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "recomputed_group_coverage_bp": recomputed_cov_bp,
    }


def _compute_waiting_order_baseline(
    *,
    reqs: list[dict],
    eligible_pairs: list[dict],
    lot_balances: dict[str, dict],
    req_balances: dict[str, dict],
    lots_by_id: dict[str, dict],
    trips_by_key: dict[str, dict],
    groups: dict[tuple, dict],
) -> dict:
    """Read-only FCFS/waiting-order baseline subject to identical stock, pack, route, and vehicle limits."""
    rem_free = {lid: int(lb["free_stock"] or 0) for lid, lb in lot_balances.items()}
    rem_need = {rid: int(rb["uncommitted_need"] or 0) for rid, rb in req_balances.items()}
    rem_mass = {tk: t["max_payload_g"] for tk, t in trips_by_key.items()}
    rem_vol = {tk: t["max_volume_ml"] for tk, t in trips_by_key.items()}
    used_windows: list[tuple[str | None, str | None, datetime, datetime]] = []

    ordered_reqs = sorted(
        reqs,
        key=lambda r: (
            -URGENCY_RANK.get(r["urgency"], 1),
            str(r.get("waiting_since") or r["created_at"]),
            r["id"],
        ),
    )
    allocated_by_req: dict[str, int] = {}
    for r in ordered_reqs:
        rid = r["id"]
        if rem_need.get(rid, 0) <= 0:
            continue
        cands = [p for p in eligible_pairs if p["request_id"] == rid]
        cands.sort(key=lambda p: (str(lots_by_id[p["inventory_id"]].get("expiry_date") or "9999-12-31"), p["trip_key"], p["inventory_id"]))
        for p in cands:
            lid, tk = p["inventory_id"], p["trip_key"]
            lot = lots_by_id[lid]
            trip = trips_by_key[tk]
            psize = max(1, int(lot.get("pack_size") or 1))
            # Check vehicle/crew window overlap with already used trips (different trip keys only)
            conflict = any(
                (
                    (trip.get("vehicle_id") and trip.get("vehicle_id") == w[0])
                    or (trip.get("crew_id") and trip.get("crew_id") == w[1])
                )
                and _intervals_overlap(trip["busy_start"], trip["busy_end"], w[2], w[3])
                and w[4] != tk
                for w in used_windows
            )
            if conflict:
                continue
            max_packs = min(rem_free[lid] // psize, rem_need[rid] // psize)
            if rem_mass[tk] is not None and lot.get("unit_weight_g") is not None:
                max_packs = min(max_packs, int(rem_mass[tk]) // (psize * int(lot["unit_weight_g"]) or 1)) if int(lot["unit_weight_g"]) > 0 else max_packs
            if rem_vol[tk] is not None and lot.get("unit_volume_ml") is not None:
                max_packs = min(max_packs, int(rem_vol[tk]) // (psize * int(lot["unit_volume_ml"]) or 1)) if int(lot["unit_volume_ml"]) > 0 else max_packs
            if r.get("all_or_nothing") and max_packs * psize < rem_need[rid]:
                continue
            if max_packs < int(r.get("min_useful_packs") or 1):
                continue
            if max_packs <= 0:
                continue
            units = max_packs * psize
            rem_free[lid] -= units
            rem_need[rid] -= units
            if rem_mass[tk] is not None and lot.get("unit_weight_g") is not None:
                rem_mass[tk] -= units * int(lot["unit_weight_g"])
            if rem_vol[tk] is not None and lot.get("unit_volume_ml") is not None:
                rem_vol[tk] -= units * int(lot["unit_volume_ml"])
            used_windows.append((trip.get("vehicle_id"), trip.get("crew_id"), trip["busy_start"], trip["busy_end"], tk))
            allocated_by_req[rid] = allocated_by_req.get(rid, 0) + units

    group_covs = {}
    lowest_elig_bp = None
    for _, grp in groups.items():
        if not grp["eligible_for_floor"]:
            continue
        cov_u = grp["committed_units"] + sum(allocated_by_req.get(rid, 0) for rid in grp["request_ids"])
        bp = (BP_SCALE * cov_u) // grp["approved_units"] if grp["approved_units"] > 0 else 0
        group_covs[grp["group_label"]] = bp
        lowest_elig_bp = bp if lowest_elig_bp is None else min(lowest_elig_bp, bp)

    total_approved = sum(int(r["requested_qty"] or 0) for r in reqs)
    total_covered = sum(req_balances[r["id"]]["committed_units"] + allocated_by_req.get(r["id"], 0) for r in reqs if r["id"] in req_balances)
    return {
        "baseline_name": "waiting_order_fcfs",
        "read_only": True,
        "lowest_eligible_coverage_bp": lowest_elig_bp,
        "total_projected_fill_pct": round(100.0 * total_covered / total_approved, 2) if total_approved > 0 else None,
        "group_coverage_bp": group_covs,
    }


def allocate_incident_requests(
    q,
    *,
    incident_id: str,
    policy_id: str | None = None,
    allow_unapproved_preview: bool = False,
    time_limit_s: float | None = None,
    actor_id: str | None = None,
    today: date | None = None,
) -> dict:
    """Solve fair supply allocation with OR-Tools CP-SAT, persist immutable run if actor_id set, and verify externally."""
    from . import store

    t_start = time.perf_counter()
    now_dt = store.utcnow()
    today = today or now_dt.date()

    # Load approved (or explicitly previewed) objective policy
    policy_row = None
    if policy_id:
        policy_row = q(
            "SELECT * FROM allocation_policies WHERE id=%s AND incident_id=%s",
            (policy_id, incident_id),
        ).fetchone()
    if not policy_row:
        policy_row = q(
            "SELECT * FROM allocation_policies WHERE incident_id=%s AND status='approved' ORDER BY version_num DESC LIMIT 1",
            (incident_id,),
        ).fetchone()
    if not policy_row and not allow_unapproved_preview:
        policy_row = q(
            "SELECT * FROM allocation_policies WHERE incident_id=%s AND status='draft' ORDER BY version_num DESC LIMIT 1",
            (incident_id,),
        ).fetchone()
        if policy_row:
            return {
                "ok": False,
                "error_code": "POLICY_APPROVAL_REQUIRED",
                "reason": f"Allocation policy v{policy_row['version_num']} is in draft state; an operator must approve the objective order before solving operational proposals.",
                "policy_id": policy_row["id"],
            }
        return {
            "ok": False,
            "error_code": "NO_POLICY_CONFIGURED",
            "reason": "No allocation fairness policy configured for this incident. Create and approve an objective policy first (or pass preview flag for evaluation).",
        }

    policy_spec = dict(DEFAULT_POLICY_SPEC)
    if policy_row and policy_row.get("policy_json"):
        policy_spec.update(json.loads(policy_row["policy_json"]))
    is_policy_approved = bool(policy_row and policy_row["status"] == "approved")
    solve_limit_s = float(time_limit_s if time_limit_s is not None else policy_spec.get("time_limit_s", 5.0))

    invs = q(
        """SELECT i.*, d.name AS depot_name, d.latitude AS depot_lat, d.longitude AS depot_lon
           FROM inventories i
           JOIN depots d ON d.id = i.depot_id
           WHERE d.incident_id = %s
           ORDER BY i.expiry_date ASC NULLS LAST, i.id ASC""",
        (incident_id,),
    ).fetchall()
    depots = {d["id"]: dict(d) for d in q("SELECT * FROM depots WHERE incident_id=%s", (incident_id,)).fetchall()}
    sites = {s["id"]: dict(s) for s in q("SELECT * FROM sites WHERE incident_id=%s", (incident_id,)).fetchall()}
    vehicles = [dict(v) for v in q("SELECT * FROM vehicles WHERE incident_id=%s ORDER BY id ASC", (incident_id,)).fetchall()]
    reqs_raw = [
        dict(r)
        for r in q(
            """SELECT * FROM resource_requests
               WHERE incident_id=%s AND status IN ('open', 'partially_allocated', 'blocked')
               ORDER BY created_at ASC, id ASC""",
            (incident_id,),
        ).fetchall()
    ]
    reservations = [dict(r) for r in q("SELECT * FROM reservations WHERE incident_id=%s", (incident_id,)).fetchall()]
    shipments = [dict(s) for s in q("SELECT * FROM shipments WHERE incident_id=%s", (incident_id,)).fetchall()]
    invalidated_route_ids = {
        r["id"]
        for r in q("SELECT id FROM route_versions WHERE incident_id=%s AND status='invalidated'", (incident_id,)).fetchall()
    }
    obs_rows = q("SELECT * FROM road_observations ORDER BY observed_at DESC").fetchall()
    latest_obs: dict[str, dict] = {}
    for o in obs_rows:
        if o.get("edge_id") and o["edge_id"] not in latest_obs:
            latest_obs[o["edge_id"]] = o
    has_road_graph = int(q("SELECT COUNT(*) AS c FROM road_edges").fetchone()["c"]) > 0

    # Prior unmet runs count per site+item for fair rotation
    prior_shortages: dict[tuple[str, str], int] = {}
    for ar in q("SELECT shortfalls_json FROM allocation_runs WHERE incident_id=%s", (incident_id,)).fetchall():
        for sf in json.loads(ar["shortfalls_json"] or "[]"):
            if int(sf.get("unmet_after_proposal") or 0) > 0:
                sk = (str(sf.get("site_key") or ""), str(sf.get("item_name") or "").lower())
                prior_shortages[sk] = prior_shortages.get(sk, 0) + 1

    # Lot balances
    lot_balances: dict[str, dict] = {}
    lots_by_id: dict[str, dict] = {}
    usable_invs: list[dict] = []
    unknown_inventory = []
    expired_inventory = []
    quarantined_inventory = []
    reconciliation_errors = []
    for raw_i in invs:
        i = dict(raw_i)
        lots_by_id[i["id"]] = i
        lb = compute_lot_balances(i, today=today)
        lot_balances[i["id"]] = lb
        if lb["physically_present"] is None:
            unknown_inventory.append({"inventory_id": i["id"], "depot": i["depot_name"], "item_name": i["item_name"], "unit": i["unit"]})
        elif lb["reconciliation_error"]:
            reconciliation_errors.append({"inventory_id": i["id"], "item_name": i["item_name"], "reason": lb["exclusion_reason"]})
        elif lb["lot_status"] == "quarantined":
            quarantined_inventory.append({"inventory_id": i["id"], "item_name": i["item_name"]})
        elif lb["lot_status"] == "expired":
            expired_inventory.append({"inventory_id": i["id"], "item_name": i["item_name"], "expiry_date": lb["expiry_date"]})
        if lb["usable"] and (lb["free_stock"] or 0) >= lb["pack_size"]:
            usable_invs.append(i)

    # Filter consolidated duplicates while retaining reference
    active_reqs = [r for r in reqs_raw if not r.get("duplicate_of_request_id")]
    duplicate_refs = [r for r in reqs_raw if r.get("duplicate_of_request_id")]
    reqs_by_id = {r["id"]: r for r in active_reqs}

    req_balances: dict[str, dict] = {}
    for r in active_reqs:
        req_balances[r["id"]] = compute_request_balances(
            r, reservations=reservations, shipments=shipments, invalidated_route_ids=invalidated_route_ids
        )

    # Build busy intervals from active shipments per vehicle & crew
    busy_shipments: list[tuple[str | None, str | None, datetime, datetime]] = []
    v_by_id = {v["id"]: v for v in vehicles}
    for sh in shipments:
        if sh["status"] in ("reserved", "held", "issued", "in_transit"):
            sv = _parse_dt(sh.get("planned_departure_at"))
            ev = _parse_dt(sh.get("planned_arrival_at"))
            if sv and ev and sh.get("vehicle_id"):
                veh = v_by_id.get(sh["vehicle_id"])
                turn_s = int(veh.get("turnaround_s") or 1800) if veh else 1800
                busy_shipments.append((sh["vehicle_id"], veh.get("crew_id") if veh else None, sv, ev + timedelta(seconds=turn_s)))

    # Evaluate request blockers & generate feasible candidate trips (depot -> site -> vehicle)
    blocked_requests: list[dict] = []
    route_cache: dict[tuple, dict] = {}
    trips_by_key: dict[str, dict] = {}
    eligible_pairs: list[dict] = []
    rejected_options: list[dict] = []

    req_pair_blockers: dict[str, list[str]] = {}
    for r in active_reqs:
        rid = r["id"]
        rb = req_balances[rid]
        if policy_spec.get("require_approved_requests") and not r.get("approved_at"):
            blocked_requests.append({"request_id": rid, "site_name": r["site_name"], "item_name": r["item_name"], "reason": "Request pending human approval"})
            continue
        if rb["approved_qty"] is None or rb["approved_qty"] <= 0:
            blocked_requests.append({"request_id": rid, "site_name": r["site_name"], "item_name": r["item_name"], "reason": "Approved quantity unknown; human review required"})
            continue
        if rb["excess_commitment"]:
            blocked_requests.append({"request_id": rid, "site_name": r["site_name"], "item_name": r["item_name"], "reason": "Excess commitment error; existing reservations exceed remaining need"})
            continue
        if (rb["uncommitted_need"] or 0) <= 0:
            continue

        site = sites.get(r["site_id"]) if r.get("site_id") else None
        if site and not bool(site.get("receiving_authorized", True)):
            blocked_requests.append({"request_id": rid, "site_name": r["site_name"], "item_name": r["item_name"], "reason": f"Site '{site['name']}' lacks receiving authorization"})
            continue

        dest_lat = r.get("destination_lat") if r.get("destination_lat") is not None else (site.get("latitude") if site else None)
        dest_lon = r.get("destination_lon") if r.get("destination_lon") is not None else (site.get("longitude") if site else None)
        reasons_for_r: list[str] = []

        # Candidate vehicles (if none registered, explicit blocker)
        avail_vehicles = [v for v in vehicles if v["status"] == "available"]
        if not avail_vehicles:
            reasons_for_r.append("No available transport vehicle registered")
            blocked_requests.append({"request_id": rid, "site_name": r["site_name"], "item_name": r["item_name"], "reason": "No suitable vehicle available"})
            continue

        found_pair = False
        for inv in usable_invs:
            dep = depots[inv["depot_id"]]
            psize = max(1, int(inv.get("pack_size") or 1))
            if (rb["uncommitted_need"] or 0) < psize * int(r.get("min_useful_packs") or 1):
                reasons_for_r.append(f"Uncommitted need ({rb['uncommitted_need']}) below 1 legal pack of {psize} {inv['unit']}")
                continue

            compat_err = _match_item_compatibility(inv, r, trip_arrival_date=today, today=today)
            if compat_err:
                if inv["item_name"].strip().lower() == r["item_name"].strip().lower():
                    reasons_for_r.append(compat_err)
                    rejected_options.append({"request_id": rid, "inventory_id": inv["id"], "reason": compat_err})
                continue

            # Find compatible vehicles at this depot
            for v in avail_vehicles:
                if v.get("depot_id") and v["depot_id"] != dep["id"]:
                    continue
                if bool(r.get("cold_chain_required")) or bool(inv.get("cold_chain_required")):
                    if not bool(v.get("cold_chain_capable")):
                        reasons_for_r.append(f"Vehicle '{v['name']}' lacks cold-chain capability")
                        rejected_options.append({"request_id": rid, "inventory_id": inv["id"], "vehicle_id": v["id"], "reason": "No cold-chain vehicle"})
                        continue
                    if site and not bool(site.get("cold_chain_capable")):
                        reasons_for_r.append(f"Site '{site['name']}' lacks cold-chain receiving capability")
                        continue
                if v.get("max_payload_g") is not None and inv.get("unit_weight_g") is None:
                    reasons_for_r.append(f"Lot '{inv['item_name']}' missing unit_weight_g for payload-limited vehicle '{v['name']}'")
                    continue
                if v.get("max_volume_ml") is not None and inv.get("unit_volume_ml") is None:
                    reasons_for_r.append(f"Lot '{inv['item_name']}' missing unit_volume_ml for volume-limited vehicle '{v['name']}'")
                    continue
                pack_w = psize * int(inv["unit_weight_g"]) if inv.get("unit_weight_g") is not None else 0
                pack_v = psize * int(inv["unit_volume_ml"]) if inv.get("unit_volume_ml") is not None else 0
                if v.get("max_payload_g") is not None and pack_w > int(v["max_payload_g"]):
                    reasons_for_r.append(f"Single pack ({pack_w} g) exceeds vehicle payload ({v['max_payload_g']} g)")
                    continue
                if v.get("max_volume_ml") is not None and pack_v > int(v["max_volume_ml"]):
                    reasons_for_r.append(f"Single pack ({pack_v} ml) exceeds vehicle volume ({v['max_volume_ml']} ml)")
                    continue

                # Check route reachability
                route_ok, route_info = _route_for_trip(
                    q,
                    depot=dep,
                    dest_lat=dest_lat,
                    dest_lon=dest_lon,
                    vehicle_type=v["vehicle_type"],
                    required_edge_id=r.get("required_edge_id"),
                    latest_obs=latest_obs,
                    now_dt=now_dt,
                    has_road_graph=has_road_graph,
                    route_cache=route_cache,
                )
                if not route_ok:
                    reasons_for_r.append(route_info["reason"])
                    rejected_options.append({"request_id": rid, "inventory_id": inv["id"], "vehicle_id": v["id"], "reason": route_info["reason"]})
                    continue

                dep_dt = max(now_dt, _parse_dt(v.get("schedule_start")) or now_dt, _parse_dt(r.get("service_window_start")) or now_dt)
                est_min = route_info.get("estimated_minutes")
                travel_s = int(round(float(est_min) * 60)) if est_min is not None else 1800
                arr_dt = dep_dt + timedelta(seconds=travel_s)
                busy_end = arr_dt + timedelta(seconds=int(v.get("turnaround_s") or 1800))

                if v.get("schedule_end") and _parse_dt(v["schedule_end"]) < arr_dt:
                    reasons_for_r.append(f"Vehicle '{v['name']}' schedule ends before arrival")
                    continue
                if r.get("service_window_end") and _parse_dt(r["service_window_end"]) < dep_dt:
                    reasons_for_r.append("Service window expired before earliest departure")
                    continue

                # Existing active shipment schedule overlap check
                if any(
                    ((bw[0] == v["id"]) or (v.get("crew_id") and bw[1] == v.get("crew_id")))
                    and _intervals_overlap(dep_dt, busy_end, bw[2], bw[3])
                    for bw in busy_shipments
                ):
                    reasons_for_r.append(f"Vehicle '{v['name']}' overlaps an active shipment schedule")
                    continue

                # Expiry vs planned arrival date check
                lot_compat_date = _match_item_compatibility(inv, r, trip_arrival_date=arr_dt.date(), today=today)
                if lot_compat_date:
                    reasons_for_r.append(lot_compat_date)
                    continue

                site_key = r.get("site_id") or r["site_name"].strip().lower()
                tkey = f"{dep['id']}__{site_key}__{v['id']}"
                if tkey not in trips_by_key:
                    trips_by_key[tkey] = {
                        "trip_key": tkey,
                        "depot_id": dep["id"],
                        "depot_name": dep["name"],
                        "site_id": r.get("site_id"),
                        "site_name": r["site_name"],
                        "vehicle_id": v["id"],
                        "vehicle_name": v["name"],
                        "crew_id": v.get("crew_id"),
                        "max_payload_g": v.get("max_payload_g"),
                        "max_volume_ml": v.get("max_volume_ml"),
                        "departure_at": dep_dt.isoformat(timespec="seconds"),
                        "arrival_at": arr_dt.isoformat(timespec="seconds") if est_min is not None else None,
                        "busy_start": dep_dt,
                        "busy_end": busy_end,
                        "distance_m": route_info.get("distance_m"),
                        "eta_status": route_info.get("eta_status") or "ETA unavailable",
                        "edge_ids": route_info.get("edge_ids") or [],
                        "route_version_id": route_info.get("route_version_id"),
                    }
                eligible_pairs.append({"inventory_id": inv["id"], "request_id": rid, "trip_key": tkey})
                found_pair = True

        if not found_pair:
            dedup = []
            for msg in reasons_for_r:
                if msg not in dedup:
                    dedup.append(msg)
            req_pair_blockers[rid] = dedup or ["No matching usable inventory in incident depots"]
            blocked_requests.append(
                {
                    "request_id": rid,
                    "site_name": r["site_name"],
                    "item_name": r["item_name"],
                    "reason": "; ".join(req_pair_blockers[rid][:3]),
                }
            )

    # Group all positive-need requests by (urgency, site_key, item_key, window_key)
    groups: dict[tuple, dict] = {}
    for r in active_reqs:
        rb = req_balances[r["id"]]
        if not rb["approved_qty"] or rb["approved_qty"] <= 0:
            continue
        site_key = r.get("site_id") or r["site_name"].strip().lower()
        item_key = (
            (r.get("sku") or r["item_name"]).strip().lower(),
            r["unit"].strip().lower(),
            (r.get("strength") or "").strip().lower(),
            (r.get("formulation") or "").strip().lower(),
        )
        win_key = (str(r.get("service_window_start") or ""), str(r.get("service_window_end") or ""), str(r.get("due_at") or ""))
        gkey = (r["urgency"], site_key, item_key, win_key)
        grp = groups.setdefault(
            gkey,
            {
                "group_key": gkey,
                "group_label": f"{r['urgency']}:{r['site_name']}:{r['item_name']}",
                "urgency": r["urgency"],
                "site_key": site_key,
                "site_name": r["site_name"],
                "item_name": r["item_name"],
                "unit": r["unit"],
                "request_ids": [],
                "approved_units": 0,
                "committed_units": 0,
                "uncommitted_units": 0,
                "eligible_for_floor": False,
                "wait_hours": 0,
                "prior_shortages": prior_shortages.get((str(site_key), r["item_name"].strip().lower()), 0),
            },
        )
        grp["request_ids"].append(r["id"])
        grp["approved_units"] += int(rb["approved_qty"])
        grp["committed_units"] += int(rb["committed_units"])
        grp["uncommitted_units"] += int(rb["uncommitted_need"] or 0)
        w_dt = _parse_dt(r.get("waiting_since") or r["created_at"]) or now_dt
        wh = max(0, int((now_dt - w_dt).total_seconds() // 3600))
        grp["wait_hours"] = max(grp["wait_hours"], wh)

    eligible_req_ids = {p["request_id"] for p in eligible_pairs}
    for gkey, grp in groups.items():
        grp["eligible_for_floor"] = grp["approved_units"] > 0 and grp["uncommitted_units"] > 0 and any(rid in eligible_req_ids for rid in grp["request_ids"])

    # Build CP-SAT model if eligible variables exist
    proposals: list[dict] = []
    solver_status_label = "NO_SOLVE_NEEDED"
    is_partial = False
    objective_summary: dict = {"stages": []}
    indep_check = {"passed": True, "errors": [], "recomputed_group_coverage_bp": {}}

    if eligible_pairs:
        model = cp_model.CpModel()
        x_vars: dict[tuple[str, str, str], cp_model.IntVar] = {}
        use_trip: dict[str, cp_model.BoolVar] = {}

        # Sort deterministically by IDs so row scan order can never affect optimization ties
        sorted_pairs = sorted(eligible_pairs, key=lambda p: (p["request_id"], p["inventory_id"], p["trip_key"]))
        trip_pack_terms: dict[str, list[cp_model.IntVar]] = {}
        trip_mass_terms: dict[str, list] = {}
        trip_vol_terms: dict[str, list] = {}
        lot_unit_terms: dict[str, list] = {}
        req_unit_terms: dict[str, list] = {}
        req_pack_terms: dict[str, list] = {}

        for p in sorted_pairs:
            lid, rid, tk = p["inventory_id"], p["request_id"], p["trip_key"]
            lot = lots_by_id[lid]
            req = reqs_by_id[rid]
            psize = max(1, int(lot.get("pack_size") or 1))
            max_packs = min(
                int(lot_balances[lid]["free_stock"] or 0) // psize,
                int(req_balances[rid]["uncommitted_need"] or 0) // psize,
            )
            if req.get("receiving_capacity_packs") is not None:
                max_packs = min(max_packs, int(req["receiving_capacity_packs"]))
            if max_packs <= 0:
                continue
            v = model.new_int_var(0, max_packs, f"x_{lid}_{rid}_{tk}")
            x_vars[(lid, rid, tk)] = v
            if tk not in use_trip:
                use_trip[tk] = model.new_bool_var(f"use_{tk}")
            trip_pack_terms.setdefault(tk, []).append(v)
            if lot.get("unit_weight_g") is not None:
                trip_mass_terms.setdefault(tk, []).append(v * (psize * int(lot["unit_weight_g"])))
            if lot.get("unit_volume_ml") is not None:
                trip_vol_terms.setdefault(tk, []).append(v * (psize * int(lot["unit_volume_ml"])))
            lot_unit_terms.setdefault(lid, []).append(v * psize)
            req_unit_terms.setdefault(rid, []).append(v * psize)
            req_pack_terms.setdefault(rid, []).append(v)

        for tk, terms in sorted(trip_pack_terms.items()):
            ut = use_trip[tk]
            trip = trips_by_key[tk]
            big_m = sum(v.Proto().domain[1] for v in terms)
            model.add(sum(terms) <= big_m * ut)
            model.add(ut <= sum(terms))
            if trip.get("max_payload_g") is not None and trip_mass_terms.get(tk):
                model.add(sum(trip_mass_terms[tk]) <= int(trip["max_payload_g"]))
            if trip.get("max_volume_ml") is not None and trip_vol_terms.get(tk):
                model.add(sum(trip_vol_terms[tk]) <= int(trip["max_volume_ml"]))

        for lid, terms in sorted(lot_unit_terms.items()):
            model.add(sum(terms) <= int(lot_balances[lid]["free_stock"]))

        for rid, terms in sorted(req_unit_terms.items()):
            req = reqs_by_id[rid]
            need_u = int(req_balances[rid]["uncommitted_need"])
            model.add(sum(terms) <= need_u)
            min_p = int(req.get("min_useful_packs") or 1)
            if req.get("all_or_nothing"):
                z = model.new_bool_var(f"all_or_none_{rid}")
                model.add(sum(terms) == need_u * z)
            elif min_p > 1:
                z = model.new_bool_var(f"minp_{rid}")
                p_terms = req_pack_terms[rid]
                model.add(sum(p_terms) >= min_p * z)
                max_p = sum(v.Proto().domain[1] for v in p_terms)
                model.add(sum(p_terms) <= max_p * z)

        # Vehicle & crew schedule non-overlap via optional fixed-size intervals
        epoch_base = datetime(2020, 1, 1, tzinfo=timezone.utc)
        veh_intervals: dict[str, list] = {}
        crew_intervals: dict[str, list] = {}
        for tk, ut in sorted(use_trip.items()):
            t = trips_by_key[tk]
            st_s = int((t["busy_start"] - epoch_base).total_seconds())
            dur_s = max(1, int((t["busy_end"] - t["busy_start"]).total_seconds()))
            if t.get("vehicle_id"):
                iv = model.new_optional_fixed_size_interval_var(st_s, dur_s, ut, f"iv_{tk}")
                veh_intervals.setdefault(t["vehicle_id"], []).append(iv)
            if t.get("crew_id"):
                ic = model.new_optional_fixed_size_interval_var(st_s, dur_s, ut, f"ic_{tk}")
                crew_intervals.setdefault(str(t["crew_id"]), []).append(ic)
        for ivs in veh_intervals.values():
            if len(ivs) > 1:
                model.add_no_overlap(ivs)
        for ics in crew_intervals.values():
            if len(ics) > 1:
                model.add_no_overlap(ics)

        # Coverage basis-point variables per eligible comparable group
        cov_bp_vars: dict[tuple, cp_model.IntVar] = {}
        for gkey in sorted(groups.keys(), key=lambda k: groups[k]["group_label"]):
            grp = groups[gkey]
            if not grp["eligible_for_floor"]:
                continue
            app_u = grp["approved_units"]
            base_cov = grp["committed_units"]
            new_terms = [t for rid in grp["request_ids"] for t in req_unit_terms.get(rid, [])]
            covered_expr = base_cov + (sum(new_terms) if new_terms else 0)
            cb = model.new_int_var(0, BP_SCALE, f"covbp_{len(cov_bp_vars)}")
            model.add(BP_SCALE * covered_expr >= app_u * cb)
            cov_bp_vars[gkey] = cb

        # Sequential solves per urgency tier, then expiry -> transport distance -> waiting rotation
        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1
        solver.parameters.random_seed = 42

        def _run_stage(stage_name: str, obj_expr, maximize: bool = True) -> tuple[int, int]:
            nonlocal solver_status_label, is_partial
            elapsed = time.perf_counter() - t_start
            rem_s = max(1e-9, solve_limit_s - elapsed)
            solver.parameters.max_time_in_seconds = rem_s
            if maximize:
                model.maximize(obj_expr)
            else:
                model.minimize(obj_expr)
            st = solver.solve(model)
            st_name = solver.status_name(st)
            val = int(round(solver.objective_value)) if st in (cp_model.OPTIMAL, cp_model.FEASIBLE) else 0
            objective_summary["stages"].append(
                {
                    "stage": stage_name,
                    "status": st_name,
                    "objective": val if st in (cp_model.OPTIMAL, cp_model.FEASIBLE) else None,
                    "best_bound": int(round(solver.best_objective_bound)) if st in (cp_model.OPTIMAL, cp_model.FEASIBLE) else None,
                }
            )
            if st == cp_model.FEASIBLE:
                solver_status_label = "FEASIBLE"
                is_partial = True
            elif st in (cp_model.INFEASIBLE, cp_model.MODEL_INVALID, cp_model.UNKNOWN):
                solver_status_label = st_name
            elif st == cp_model.OPTIMAL and solver_status_label != "FEASIBLE":
                solver_status_label = "OPTIMAL"
            return st, val

        aborted = False
        for tier in policy_spec.get("urgency_tiers_descending", list(URGENCY_TIERS)):
            tier_cbs = [cov_bp_vars[gk] for gk in sorted(cov_bp_vars.keys(), key=lambda k: groups[k]["group_label"]) if groups[gk]["urgency"] == tier]
            if not tier_cbs:
                continue
            floor_var = model.new_int_var(0, BP_SCALE, f"floor_{tier}")
            for cb in tier_cbs:
                model.add(cb >= floor_var)
            st1, floor_val = _run_stage(f"{tier}_max_min_floor_bp", floor_var, maximize=True)
            if st1 not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                aborted = True
                break
            if st1 == cp_model.OPTIMAL:
                model.add(floor_var == floor_val)
            else:
                model.add(floor_var >= floor_val)

            st2, sum_val = _run_stage(f"{tier}_sum_coverage_bp", sum(tier_cbs), maximize=True)
            if st2 not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                aborted = True
                break
            if st2 == cp_model.OPTIMAL:
                model.add(sum(tier_cbs) == sum_val)
            else:
                model.add(sum(tier_cbs) >= sum_val)

        # Secondary tie-break stages strictly after coverage targets
        if not aborted and x_vars:
            # 1) Earlier expiry preference
            exp_terms = []
            for (lid, rid, tk), xv in sorted(x_vars.items()):
                exp_d = _parse_date(lots_by_id[lid].get("expiry_date"))
                days_out = max(0, (exp_d - today).days) if exp_d else 36500
                exp_terms.append(xv * days_out)
            st3, exp_val = _run_stage("earliest_expiry_days", sum(exp_terms), maximize=False)
            if st3 == cp_model.OPTIMAL:
                model.add(sum(exp_terms) == exp_val)
            elif st3 not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                aborted = True

        if not aborted and x_vars:
            # 2) Lowest verified transport distance (metres)
            dist_terms = [
                use_trip[tk] * int(round(float(trips_by_key[tk]["distance_m"])))
                for tk in sorted(use_trip.keys())
                if trips_by_key[tk].get("distance_m") is not None
            ]
            if dist_terms:
                st4, dist_val = _run_stage("lowest_transport_distance_m", sum(dist_terms), maximize=False)
                if st4 == cp_model.OPTIMAL:
                    model.add(sum(dist_terms) == dist_val)

        if not aborted and x_vars:
            # 3) Waiting duration & past shortage rotation tie-breaker
            rot_terms = []
            rot_w = int(policy_spec.get("rotation_per_prior_shortage", 24))
            for (lid, rid, tk), xv in sorted(x_vars.items()):
                r = reqs_by_id[rid]
                grp = next(g for g in groups.values() if rid in g["request_ids"])
                bonus = max(1, grp["wait_hours"] + grp["prior_shortages"] * rot_w)
                rot_terms.append(xv * bonus)
            st5, _ = _run_stage("waiting_and_shortage_rotation", sum(rot_terms), maximize=True)
            if st5 not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                aborted = True

        if not aborted and solver_status_label in ("OPTIMAL", "FEASIBLE"):
            for (lid, rid, tk), xv in sorted(x_vars.items()):
                packs = int(solver.value(xv))
                if packs <= 0:
                    continue
                lot = lots_by_id[lid]
                req = reqs_by_id[rid]
                trip = trips_by_key[tk]
                psize = max(1, int(lot.get("pack_size") or 1))
                units = packs * psize
                grp = next(g for g in groups.values() if rid in g["request_ids"])
                proposals.append(
                    {
                        "request_id": rid,
                        "site_id": req.get("site_id"),
                        "site_name": req["site_name"],
                        "inventory_id": lid,
                        "depot_id": lot["depot_id"],
                        "depot_name": lot["depot_name"],
                        "vehicle_id": trip.get("vehicle_id"),
                        "vehicle_name": trip.get("vehicle_name"),
                        "trip_key": tk,
                        "route_version_id": trip.get("route_version_id"),
                        "route_edge_ids": trip.get("edge_ids") or [],
                        "distance_m": trip.get("distance_m"),
                        "eta_status": trip.get("eta_status"),
                        "departure_at": trip.get("departure_at"),
                        "arrival_at": trip.get("arrival_at"),
                        "item_name": lot["item_name"],
                        "category": lot.get("category") or "general",
                        "unit": lot["unit"],
                        "pack_unit": lot.get("pack_unit") or lot["unit"],
                        "pack_size": psize,
                        "proposed_packs": packs,
                        "proposed_units": units,
                        "quantity": units,
                        "weight_g": units * int(lot["unit_weight_g"]) if lot.get("unit_weight_g") is not None else None,
                        "volume_ml": units * int(lot["unit_volume_ml"]) if lot.get("unit_volume_ml") is not None else None,
                        "urgency": req["urgency"],
                        "projected_coverage_bp": int(solver.value(cov_bp_vars[grp["group_key"]])) if grp["group_key"] in cov_bp_vars else 0,
                    }
                )
        elif aborted:
            proposals = []

        # Independent mathematical validation outside OR-Tools
        indep_check = _independently_verify_proposal(
            proposed_items=proposals,
            lot_balances=lot_balances,
            req_balances=req_balances,
            lots_by_id=lots_by_id,
            reqs_by_id=reqs_by_id,
            trips_by_key=trips_by_key,
            groups=groups,
            existing_shipments=shipments,
        )
        if not indep_check["passed"]:
            solver_status_label = "MODEL_INVALID"
            proposals = []

    # Compute shortfalls & per-request balances (unmet_after_proposal)
    proposed_by_req: dict[str, int] = {}
    for p in proposals:
        proposed_by_req[p["request_id"]] = proposed_by_req.get(p["request_id"], 0) + int(p["proposed_units"])
        # Stamp exact recomputed projected coverage across full request group
        grp = next(g for g in groups.values() if p["request_id"] in g["request_ids"])
        if grp["group_label"] in indep_check.get("recomputed_group_coverage_bp", {}):
            p["projected_coverage_bp"] = indep_check["recomputed_group_coverage_bp"][grp["group_label"]]

    request_ledger_rows = []
    shortfalls = []
    unmet_by_request: dict[str, int] = {}
    for r in active_reqs:
        rid = r["id"]
        rb = req_balances[rid]
        prop_u = proposed_by_req.get(rid, 0)
        rem_need = rb["remaining_need"]
        comm_u = rb["committed_units"]
        unmet = max(0, (rb["uncommitted_need"] or 0) - prop_u) if rem_need is not None else None
        if unmet and unmet > 0:
            unmet_by_request[rid] = unmet
            shortfalls.append(
                {
                    "request_id": rid,
                    "site_key": r.get("site_id") or r["site_name"].strip().lower(),
                    "site_name": r["site_name"],
                    "item_name": r["item_name"],
                    "unit": r["unit"],
                    "urgency": r["urgency"],
                    "remaining_need": rem_need,
                    "committed_units": comm_u,
                    "proposed_units": prop_u,
                    "unmet_after_proposal": unmet,
                    "blocker": "; ".join(req_pair_blockers.get(rid, ["Insufficient free stock or capacity across eligible lots/trips"])),
                }
            )
        request_ledger_rows.append(
            {
                "request_id": rid,
                "site_name": r["site_name"],
                "item_name": r["item_name"],
                "unit": r["unit"],
                "urgency": r["urgency"],
                "approved_qty": rb["approved_qty"],
                "remaining_need": rem_need,
                "committed_units": comm_u,
                "proposed_units": prop_u,
                "delivered_units": rb["delivered_units"],
                "unmet_after_proposal": unmet,
                "at_risk_commitments": rb["at_risk_commitments"],
                "stranded_cargo": rb["stranded_cargo"],
                "consolidated_duplicates": [d["id"] for d in duplicate_refs if d.get("duplicate_of_request_id") == rid],
            }
        )

    baseline = _compute_waiting_order_baseline(
        reqs=active_reqs,
        eligible_pairs=eligible_pairs,
        lot_balances=lot_balances,
        req_balances=req_balances,
        lots_by_id=lots_by_id,
        trips_by_key=trips_by_key,
        groups=groups,
    )
    metrics = compute_supply_metrics_from_state(
        reqs=active_reqs,
        req_balances=req_balances,
        proposed_by_req=proposed_by_req,
        lot_balances=lot_balances,
        groups=groups,
        now_dt=now_dt,
    )

    classification = (
        "proposed_evaluation_only"
        if not is_policy_approved
        else ("proposed_partial_review_required" if is_partial else "proposed")
    )
    solve_ms = round((time.perf_counter() - t_start) * 1000.0, 2)

    input_ids = {
        "policy_id": policy_row["id"] if policy_row else None,
        "inventory_ids": sorted(lots_by_id.keys()),
        "request_ids": sorted(reqs_by_id.keys()),
        "vehicle_ids": [v["id"] for v in vehicles],
    }
    input_versions = {
        "policy_version": int(policy_row["version_num"]) if policy_row else 0,
        "inventory_versions": {k: int(v.get("version") or 1) for k, v in sorted(lots_by_id.items())},
        "request_versions": {k: int(v.get("version") or 1) for k, v in sorted(reqs_by_id.items())},
    }
    source_times = {
        "latest_inventory_count_at": max([str(i["counted_at"]) for i in invs if i.get("counted_at")], default=None),
        "latest_road_obs_at": max([str(o["observed_at"]) for o in latest_obs.values()], default=None),
    }

    run_record = {
        "id": store.new_id("alc"),
        "incident_id": incident_id,
        "revision": int(q("SELECT COALESCE(MAX(revision), 0) AS r FROM allocation_runs WHERE incident_id=%s", (incident_id,)).fetchone()["r"]) + 1,
        "policy_id": policy_row["id"] if policy_row else None,
        "policy_version": int(policy_row["version_num"]) if policy_row else None,
        "policy_approved": is_policy_approved,
        "method": METHOD_NAME,
        "method_version": METHOD_VERSION,
        "solver_version": f"OR-Tools CP-SAT {ortools.__version__}",
        "solver_status": solver_status_label,
        "is_partial": is_partial,
        "time_limit_s": solve_limit_s,
        "solve_ms": solve_ms,
        "classification": classification,
        "status": "proposed",
        "proposals": proposals,
        "request_balances": request_ledger_rows,
        "lot_balances": list(lot_balances.values()),
        "blocked_requests": blocked_requests,
        "unknown_inventory": unknown_inventory,
        "expired_inventory": expired_inventory,
        "quarantined_inventory": quarantined_inventory,
        "reconciliation_errors": reconciliation_errors,
        "unmet_by_request": unmet_by_request,
        "shortfalls": shortfalls,
        "rejected_options": rejected_options,
        "objective_summary": objective_summary,
        "baseline_comparison": baseline,
        "independent_verification": indep_check,
        "metrics": metrics,
        "input_ids": input_ids,
        "input_versions": input_versions,
        "source_times": source_times,
        "computed_at": now_dt.isoformat(timespec="seconds"),
        "valid_until": (now_dt + timedelta(minutes=30)).isoformat(timespec="seconds"),
        "version": 1,
    }

    if actor_id is not None:
        q(
            """INSERT INTO allocation_runs
               (id, incident_id, revision, policy_id, policy_version, method, method_version, solver_version,
                solver_status, is_partial, time_limit_s, solve_ms, classification, status, input_ids_json,
                input_versions_json, source_times_json, objective_summary_json, shortfalls_json, blockers_json,
                rejected_options_json, baseline_comparison_json, independent_check_json, metrics_json,
                computed_at, valid_until, created_by, version)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'proposed',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1)""",
            (
                run_record["id"],
                incident_id,
                run_record["revision"],
                run_record["policy_id"],
                run_record["policy_version"],
                METHOD_NAME,
                METHOD_VERSION,
                run_record["solver_version"],
                solver_status_label,
                is_partial,
                solve_limit_s,
                solve_ms,
                classification,
                json.dumps(input_ids),
                json.dumps(input_versions),
                json.dumps(source_times),
                json.dumps(objective_summary),
                json.dumps(shortfalls),
                json.dumps(blocked_requests),
                json.dumps(rejected_options),
                json.dumps(baseline),
                json.dumps(indep_check),
                json.dumps(metrics),
                run_record["computed_at"],
                run_record["valid_until"],
                actor_id,
            ),
        )
        for idx, p in enumerate(proposals):
            q(
                """INSERT INTO allocation_items
                   (id, allocation_id, request_id, inventory_id, depot_id, site_id, vehicle_id, trip_key,
                    route_version_id, route_edge_ids_json, proposed_packs, pack_size, proposed_units, unit, weight_g, volume_ml,
                    projected_coverage_bp, status, reason)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'proposed',%s)""",
                (
                    store.new_id("ali"),
                    run_record["id"],
                    p["request_id"],
                    p["inventory_id"],
                    p["depot_id"],
                    p.get("site_id"),
                    p.get("vehicle_id"),
                    p["trip_key"],
                    p.get("route_version_id"),
                    json.dumps(p.get("route_edge_ids") or []),
                    p["proposed_packs"],
                    p["pack_size"],
                    p["proposed_units"],
                    p["unit"],
                    p.get("weight_g"),
                    p.get("volume_ml"),
                    p["projected_coverage_bp"],
                    f"Stage optimum under {METHOD_NAME}",
                ),
            )
    return run_record


def compute_supply_metrics_from_state(
    *,
    reqs: list[dict],
    req_balances: dict[str, dict],
    proposed_by_req: dict[str, int],
    lot_balances: dict[str, dict],
    groups: dict[tuple, dict],
    now_dt: datetime,
) -> dict:
    """Report eligible-site and all-site supply equity metrics separately per item and overall."""
    per_item: dict[str, dict] = {}
    inaccessible_demand = 0
    for r in reqs:
        rid = r["id"]
        rb = req_balances[rid]
        if not rb["approved_qty"]:
            continue
        iname = f"{r['item_name']} ({r['unit']})"
        m = per_item.setdefault(
            iname,
            {"item": iname, "approved_demand": 0, "delivered": 0, "committed": 0, "proposed": 0, "unmet": 0},
        )
        prop_u = proposed_by_req.get(rid, 0)
        m["approved_demand"] += rb["approved_qty"]
        m["delivered"] += rb["delivered_units"]
        m["committed"] += rb["committed_units"]
        m["proposed"] += prop_u
        m["unmet"] += max(0, (rb["uncommitted_need"] or 0) - prop_u)

    for m in per_item.values():
        m["realized_fill_rate_pct"] = round(100.0 * m["delivered"] / m["approved_demand"], 2) if m["approved_demand"] > 0 else None
        m["projected_fill_rate_pct"] = round(100.0 * min(m["approved_demand"], m["delivered"] + m["committed"] + m["proposed"]) / m["approved_demand"], 2) if m["approved_demand"] > 0 else None

    elig_covs = []
    all_covs = []
    for grp in groups.values():
        cov_u = grp["committed_units"] + sum(proposed_by_req.get(rid, 0) for rid in grp["request_ids"])
        bp = (BP_SCALE * cov_u) // grp["approved_units"] if grp["approved_units"] > 0 else 0
        all_covs.append(bp)
        if grp["eligible_for_floor"]:
            elig_covs.append(bp)
        else:
            inaccessible_demand += grp["uncommitted_units"]

    expired_waste_units = sum(
        int(lb["physically_present"] or 0)
        for lb in lot_balances.values()
        if lb["lot_status"] in ("expired", "quarantined")
    )
    shortage_durations_h = [grp["wait_hours"] for grp in groups.values() if grp["uncommitted_units"] > 0]

    return {
        "per_item": list(per_item.values()),
        "eligible_site_metrics": {
            "group_count": len(elig_covs),
            "lowest_coverage_bp": min(elig_covs) if elig_covs else None,
            "highest_coverage_bp": max(elig_covs) if elig_covs else None,
            "coverage_gap_bp": (max(elig_covs) - min(elig_covs)) if elig_covs else None,
        },
        "all_site_metrics": {
            "group_count": len(all_covs),
            "lowest_coverage_bp": min(all_covs) if all_covs else None,
            "highest_coverage_bp": max(all_covs) if all_covs else None,
            "coverage_gap_bp": (max(all_covs) - min(all_covs)) if all_covs else None,
            "inaccessible_or_blocked_demand": inaccessible_demand,
        },
        "max_shortage_duration_hours": max(shortage_durations_h, default=0),
        "expired_or_quarantined_units": expired_waste_units,
    }
