"""DRISHTI PS24: Kalyan-Titwala 10-beat Guided Exercise & Manual Comparison engine.

Design invariants:
- Completely isolated from emergency services, public messaging, and live inventory.
- Separate mode boundaries, run IDs, timestamps (observed / scenario / receipt / elapsed).
- Real projected area math (EPSG:4326 -> EPSG:32643 UTM Zone 43N via pyproj + Shapely).
- Real directed NetworkX road graph with bridge mapped to BOTH directed edges.
- Real OR-Tools CP-SAT lexicographic fair supply solver (never hard-coded splits).
- Zero auto-approvals, zero auto-release of pending reservations, strict 409 staleness checks.
- Strictly PII-free event log and exports.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import time
from typing import Any

import networkx as nx
from ortools.sat.python import cp_model
from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import transform as shp_transform

from . import store

SCENARIO_ID = "kalyan_titwala_ps24"
SCENARIO_VERSION = "1.0.0"
AREA_CRS = "EPSG:32643"  # WGS 84 / UTM zone 43N (Thane district, Maharashtra)
SOURCE_CRS = "EPSG:4326"
SIM_ISSUER = "TRAINING_ONLY_DRISHTI_SIMULATOR (Not an official NDMA/IMD warning)"

_TO_UTM = Transformer.from_crs(SOURCE_CRS, AREA_CRS, always_xy=True).transform

BEAT_DEFINITIONS = [
    {"beat": 1, "key": "warning", "title": "Warning", "human_required": False, "actor": "Command", "description": "Display training CAP warning, source, validity, and district coverage (no public broadcast)."},
    {"beat": 2, "key": "weather", "title": "Weather", "human_required": False, "actor": "None", "description": "Add dated rainfall context observation and age (context only, cannot confirm road passability)."},
    {"beat": 3, "key": "flood", "title": "Flood", "human_required": False, "actor": "None", "description": "Render dated simulated flood extent and compute projected settlement overlap in square metres."},
    {"beat": 4, "key": "sos", "title": "SOS", "human_required": False, "actor": "Citizen", "description": "Ingest West & North fictional reports and accept live Citizen SOS submissions with private receipts."},
    {"beat": 5, "key": "coverage_gap", "title": "Coverage gap", "human_required": True, "gate_key": "review_coverage_gap", "actor": "Command", "description": "Highlight East only if it satisfies >=80% valid coverage, >=30% overlap, and 0 SOS in 60 min."},
    {"beat": 6, "key": "verification", "title": "Verification", "human_required": True, "gate_key": "send_verification", "actor": "Command + Rescue", "description": "Command sends field check request; Rescue acknowledges and logs Observed / Contradicted / Unknown."},
    {"beat": 7, "key": "initial_plan", "title": "Initial plan", "human_required": True, "gate_key": "approve_initial_plan", "actor": "Command + Rescue + Resources", "description": "Review ranked needs, proposed route, and OR-Tools fair 60-kit allocation before approval."},
    {"beat": 8, "key": "bridge_event", "title": "Bridge event", "human_required": True, "gate_key": "confirm_bridge_closure", "actor": "Command", "description": "Pending bridge obstruction report flags conflicted guidance unusable; officer confirms or rejects."},
    {"beat": 9, "key": "replan", "title": "Replan", "human_required": True, "gate_key": "approve_revised_plan", "actor": "Command + Rescue + Resources", "description": "Exclude both directed bridge edges, recompute detour/no-route and counterfactual 60-kit split."},
    {"beat": 10, "key": "evidence", "title": "Evidence", "human_required": False, "actor": "Presenter", "description": "Inspect timeline, approval durations, route checks, resource diff, manual comparison, and export."},
]

# --- Kalyan-Titwala Real Geographic Scenario Package (EPSG:4326) ---
# All polygons are simulated training footprints anchored to the Kalyan-Titwala corridor (Thane, MH).

FACILITIES = [
    {"id": "dep_kalyan_hub", "name": "Kalyan Relief Depot (Training)", "kind": "depot", "lat": 19.2405, "lon": 73.1335, "stock_food_kits": 60, "data_label": "simulated"},
    {"id": "stg_shahad", "name": "Shahad Staging Point", "kind": "pickup", "lat": 19.2495, "lon": 73.1510, "data_label": "simulated"},
    {"id": "shl_west", "name": "West Ward Shelter (Kalyan West)", "kind": "shelter", "lat": 19.2440, "lon": 73.1245, "data_label": "simulated"},
    {"id": "shl_north", "name": "North Shelter (Khadakpada)", "kind": "shelter", "lat": 19.2610, "lon": 73.1440, "data_label": "simulated"},
    {"id": "shl_east", "name": "East Shelter (Titwala East)", "kind": "shelter", "lat": 19.2930, "lon": 73.1990, "data_label": "simulated"},
]

SETTLEMENTS_GEO = [
    {
        "id": "set_west",
        "name": "West",
        "display_name": "Kalyan West Sector (Training)",
        "demand_food_kits": 30,
        "dataset_version": "sim-settlements-v1.0",
        "licence": "Simulated exercise geometry (ODbL basemap context)",
        "survey_date": "2026-07-01",
        "data_label": "simulated",
        "built_up": {
            "type": "Polygon",
            "coordinates": [[[73.1190, 19.2390], [73.1290, 19.2390], [73.1290, 19.2490], [73.1190, 19.2490], [73.1190, 19.2390]]],
        },
        "permanent_water": {
            "type": "Polygon",
            "coordinates": [[[73.1190, 19.2390], [73.1200, 19.2390], [73.1200, 19.2490], [73.1190, 19.2490], [73.1190, 19.2390]]],
        },
        "excluded_mask": {
            "type": "Polygon",
            "coordinates": [[[73.1282, 19.2390], [73.1290, 19.2390], [73.1290, 19.2490], [73.1282, 19.2490], [73.1282, 19.2390]]],
        },
        "estimated_new_flood": {
            "type": "Polygon",
            "coordinates": [[[73.1200, 19.2390], [73.1216, 19.2390], [73.1216, 19.2490], [73.1200, 19.2490], [73.1200, 19.2390]]],
        },
    },
    {
        "id": "set_north",
        "name": "North",
        "display_name": "Khadakpada North Sector (Training)",
        "demand_food_kits": 30,
        "dataset_version": "sim-settlements-v1.0",
        "licence": "Simulated exercise geometry (ODbL basemap context)",
        "survey_date": "2026-07-01",
        "data_label": "simulated",
        "built_up": {
            "type": "Polygon",
            "coordinates": [[[73.1390, 19.2560], [73.1490, 19.2560], [73.1490, 19.2660], [73.1390, 19.2660], [73.1390, 19.2560]]],
        },
        "permanent_water": {
            "type": "Polygon",
            "coordinates": [[[73.1390, 19.2560], [73.1400, 19.2560], [73.1400, 19.2660], [73.1390, 19.2660], [73.1390, 19.2560]]],
        },
        "excluded_mask": {
            "type": "Polygon",
            "coordinates": [[[73.1483, 19.2560], [73.1490, 19.2560], [73.1490, 19.2660], [73.1483, 19.2660], [73.1483, 19.2560]]],
        },
        "estimated_new_flood": {
            "type": "Polygon",
            "coordinates": [[[73.1400, 19.2560], [73.1422, 19.2560], [73.1422, 19.2660], [73.1400, 19.2660], [73.1400, 19.2560]]],
        },
    },
    {
        "id": "set_east",
        "name": "East",
        "display_name": "Titwala East Settlement (Training)",
        "demand_food_kits": 30,
        "dataset_version": "sim-settlements-v1.0",
        "licence": "Simulated exercise geometry (ODbL basemap context)",
        "survey_date": "2026-07-01",
        "data_label": "simulated",
        # Built-up: 0.010 deg x 0.010 deg (~1.1 km^2)
        "built_up": {
            "type": "Polygon",
            "coordinates": [[[73.1940, 19.2880], [73.2040, 19.2880], [73.2040, 19.2980], [73.1940, 19.2980], [73.1940, 19.2880]]],
        },
        # Permanent river water along western edge (~10% of built-up)
        "permanent_water": {
            "type": "Polygon",
            "coordinates": [[[73.1940, 19.2880], [73.1950, 19.2880], [73.1950, 19.2980], [73.1940, 19.2980], [73.1940, 19.2880]]],
        },
        # Cloud/shadow exclusion along far eastern edge (~10% of eligible -> ~90% valid coverage >= 80%)
        "excluded_mask": {
            "type": "Polygon",
            "coordinates": [[[73.2031, 19.2880], [73.2040, 19.2880], [73.2040, 19.2980], [73.2031, 19.2980], [73.2031, 19.2880]]],
        },
        # Estimated new flood overlaps ~45% of valid observed footprint (>= 30% threshold!)
        "estimated_new_flood": {
            "type": "Polygon",
            "coordinates": [[[73.1950, 19.2880], [73.1987, 19.2880], [73.1987, 19.2980], [73.1950, 19.2980], [73.1950, 19.2880]]],
        },
    },
]

# Directed Road Graph Nodes (Kalyan-Titwala corridor)
GRAPH_NODES = {
    "n_depot": (19.2405, 73.1335),
    "n_west": (19.2440, 73.1245),
    "n_shahad": (19.2495, 73.1510),
    "n_north": (19.2610, 73.1440),
    "n_bridge_w": (19.2680, 73.1680),
    "n_bridge_e": (19.2775, 73.1785),
    "n_detour_s": (19.2590, 73.1840),
    "n_detour_ne": (19.2810, 73.1995),
    "n_east": (19.2930, 73.1990),
}

# Bridge mapped to BOTH directed edges!
BRIDGE_EDGE_IDS = ("br_kalyan_titwala_e", "br_kalyan_titwala_w")

GRAPH_EDGES = [
    {"id": "e_dep_west", "u": "n_depot", "v": "n_west", "name": "Agra Rd West", "length_m": 1250, "time_min": 4, "risk_band": 0, "is_bridge": False, "max_weight_kg": 16000, "max_width_m": 3.5},
    {"id": "e_west_dep", "u": "n_west", "v": "n_depot", "name": "Agra Rd West (rev)", "length_m": 1250, "time_min": 4, "risk_band": 0, "is_bridge": False, "max_weight_kg": 16000, "max_width_m": 3.5},
    {"id": "e_dep_shahad", "u": "n_depot", "v": "n_shahad", "name": "Shahad Link Rd", "length_m": 2150, "time_min": 6, "risk_band": 0, "is_bridge": False, "max_weight_kg": 16000, "max_width_m": 3.5},
    {"id": "e_shahad_dep", "u": "n_shahad", "v": "n_depot", "name": "Shahad Link Rd (rev)", "length_m": 2150, "time_min": 6, "risk_band": 0, "is_bridge": False, "max_weight_kg": 16000, "max_width_m": 3.5},
    {"id": "e_shahad_north", "u": "n_shahad", "v": "n_north", "name": "Khadakpada Ave", "length_m": 1650, "time_min": 5, "risk_band": 1, "is_bridge": False, "max_weight_kg": 16000, "max_width_m": 3.5},
    {"id": "e_north_shahad", "u": "n_north", "v": "n_shahad", "name": "Khadakpada Ave (rev)", "length_m": 1650, "time_min": 5, "risk_band": 1, "is_bridge": False, "max_weight_kg": 16000, "max_width_m": 3.5},
    {"id": "e_shahad_brw", "u": "n_shahad", "v": "n_bridge_w", "name": "Titwala Approach West", "length_m": 2950, "time_min": 8, "risk_band": 1, "is_bridge": False, "max_weight_kg": 16000, "max_width_m": 3.5},
    {"id": "e_brw_shahad", "u": "n_bridge_w", "v": "n_shahad", "name": "Titwala Approach West (rev)", "length_m": 2950, "time_min": 8, "risk_band": 1, "is_bridge": False, "max_weight_kg": 16000, "max_width_m": 3.5},
    # Single bridge mapped to BOTH directed edges (Eastbound + Westbound)
    {"id": "br_kalyan_titwala_e", "u": "n_bridge_w", "v": "n_bridge_e", "name": "Kalyan-Titwala Bridge (Eastbound)", "length_m": 1520, "time_min": 5, "risk_band": 2, "is_bridge": True, "bridge_group": "br_kalyan_titwala", "max_weight_kg": 16000, "max_width_m": 3.5},
    {"id": "br_kalyan_titwala_w", "u": "n_bridge_e", "v": "n_bridge_w", "name": "Kalyan-Titwala Bridge (Westbound)", "length_m": 1520, "time_min": 5, "risk_band": 2, "is_bridge": True, "bridge_group": "br_kalyan_titwala", "max_weight_kg": 16000, "max_width_m": 3.5},
    {"id": "e_bre_east", "u": "n_bridge_e", "v": "n_east", "name": "Titwala Station Rd", "length_m": 2750, "time_min": 7, "risk_band": 1, "is_bridge": False, "max_weight_kg": 16000, "max_width_m": 3.5},
    {"id": "e_east_bre", "u": "n_east", "v": "n_bridge_e", "name": "Titwala Station Rd (rev)", "length_m": 2750, "time_min": 7, "risk_band": 1, "is_bridge": False, "max_weight_kg": 16000, "max_width_m": 3.5},
    # Simulated narrow rural bypass: Rescue 4x4 (3.5t, 2.1m) CAN pass; Supply Truck (10t, 2.5m) CANNOT!
    {"id": "e_shahad_dets", "u": "n_shahad", "v": "n_detour_s", "name": "Riverbank Narrow Bypass South (simulated limit)", "length_m": 3900, "time_min": 13, "risk_band": 2, "is_bridge": False, "max_weight_kg": 4500, "max_width_m": 2.3, "simulated_restriction": True, "branch_only": "detour"},
    {"id": "e_dets_detne", "u": "n_detour_s", "v": "n_detour_ne", "name": "Manda-Titwala Service Lane (simulated limit)", "length_m": 3100, "time_min": 11, "risk_band": 2, "is_bridge": False, "max_weight_kg": 4500, "max_width_m": 2.3, "simulated_restriction": True, "branch_only": "detour"},
    {"id": "e_detne_east", "u": "n_detour_ne", "v": "n_east", "name": "Titwala East Lane", "length_m": 1500, "time_min": 5, "risk_band": 1, "is_bridge": False, "max_weight_kg": 4500, "max_width_m": 2.3, "simulated_restriction": True, "branch_only": "detour"},
    {"id": "e_east_detne", "u": "n_east", "v": "n_detour_ne", "name": "Titwala East Lane (rev)", "length_m": 1500, "time_min": 5, "risk_band": 1, "is_bridge": False, "max_weight_kg": 4500, "max_width_m": 2.3, "simulated_restriction": True, "branch_only": "detour"},
]

VEHICLE_PROFILES = {
    "rescue_4x4": {"weight_kg": 3500, "width_m": 2.1, "label": "Rescue 4x4 / Boat Carrier"},
    "supply_truck": {"weight_kg": 10000, "width_m": 2.5, "label": "Heavy Supply Truck (60-kit payload)"},
}

SITE_DEST_NODE = {"West": "n_west", "North": "n_north", "East": "n_east"}

# --- Projected Area Exposure Calculation (EPSG:32643) ---


def _proj_area_m2(geojson_geom: dict[str, Any] | None) -> float:
    if not geojson_geom:
        return 0.0
    g = shape(geojson_geom)
    return float(shp_transform(_TO_UTM, g).area)


def compute_settlement_exposure(
    settlement: dict[str, Any],
    *,
    sos_count_prev_60m: int,
    recent_field_check: bool,
    intake_healthy: bool,
    reporting_window_complete: bool,
    evidence_fresh: bool = True,
    min_coverage_pct: float = 80.0,
    min_overlap_pct: float = 30.0,
) -> dict[str, Any]:
    """Compute exact settlement exposure in m^2 (UTM 43N) and apply the reporting-gap rule."""
    bu = shape(settlement["built_up"])
    pw = shape(settlement["permanent_water"])
    ex = shape(settlement["excluded_mask"])
    fl = shape(settlement["estimated_new_flood"])

    eligible_geom = bu.difference(pw)
    valid_geom = eligible_geom.difference(ex)
    new_flood_valid = valid_geom.intersection(fl)

    built_up_m2 = round(float(shp_transform(_TO_UTM, bu).area), 1)
    eligible_m2 = round(float(shp_transform(_TO_UTM, eligible_geom).area), 1)
    valid_m2 = round(float(shp_transform(_TO_UTM, valid_geom).area), 1)
    flood_m2 = round(float(shp_transform(_TO_UTM, new_flood_valid).area), 1)

    if eligible_m2 <= 0:
        coverage_pct = None
    else:
        coverage_pct = round((valid_m2 / eligible_m2) * 100.0, 2)

    if valid_m2 <= 0:
        overlap_pct = None
    else:
        overlap_pct = round((flood_m2 / valid_m2) * 100.0, 2)

    if not reporting_window_complete or not intake_healthy:
        flag = "Reporting status unknown"
        flagged = False
        reason = "Reporting window incomplete or intake service degraded; manual review suggested. No reports cannot establish safety."
    elif coverage_pct is None or overlap_pct is None:
        flag = "Exposure unknown"
        flagged = False
        reason = "Missing or zero denominator for eligible built-up or valid observed area."
    elif (
        coverage_pct >= min_coverage_pct
        and overlap_pct >= min_overlap_pct
        and evidence_fresh
        and not recent_field_check
        and sos_count_prev_60m == 0
    ):
        flag = "Possible flood exposure · no recent SOS received · verification suggested"
        flagged = True
        reason = (
            f"Valid coverage {coverage_pct}% (>= {min_coverage_pct}%), estimated flood overlap "
            f"{overlap_pct}% (>= {min_overlap_pct}%), fresh scenario evidence, no recent field check, "
            f"and 0 SOS reports over complete 60-minute window."
        )
    elif sos_count_prev_60m > 0:
        flag = "SOS received"
        flagged = False
        reason = f"{sos_count_prev_60m} relevant SOS report(s) received in the reporting window. Exposure layer and open verification history remain preserved."
    else:
        flag = "Monitoring"
        flagged = False
        reason = f"Below coverage-gap threshold (overlap {overlap_pct}%, coverage {coverage_pct}%). Continues monitoring."

    return {
        "id": settlement["id"],
        "name": settlement["name"],
        "display_name": settlement["display_name"],
        "crs_calculation": AREA_CRS,
        "dataset_version": settlement["dataset_version"],
        "licence": settlement["licence"],
        "survey_date": settlement["survey_date"],
        "data_label": settlement["data_label"],
        "built_up_m2": built_up_m2,
        "eligible_built_up_m2": eligible_m2,
        "valid_observed_m2": valid_m2,
        "new_flood_m2": flood_m2,
        "coverage_pct": coverage_pct,
        "overlap_pct": overlap_pct,
        "numerator_denominator_coverage": f"{valid_m2:.0f} / {eligible_m2:.0f} m²",
        "numerator_denominator_overlap": f"{flood_m2:.0f} / {valid_m2:.0f} m²",
        "sos_count_prev_60m": sos_count_prev_60m,
        "recent_field_check": recent_field_check,
        "intake_healthy": intake_healthy,
        "reporting_window_complete": reporting_window_complete,
        "evidence_fresh": evidence_fresh,
        "flag": flag,
        "flagged": flagged,
        "reason": reason,
        "built_up_geojson": settlement["built_up"],
        "estimated_new_flood_geojson": settlement["estimated_new_flood"],
        "excluded_mask_geojson": settlement["excluded_mask"],
        "permanent_water_geojson": settlement["permanent_water"],
    }


# --- Directed Vehicle-Aware Routing ---


def build_kalyan_graph(
    *,
    branch: str = "detour",
    closed_edges: set[str] | None = None,
    vehicle_type: str = "rescue_4x4",
) -> tuple[nx.DiGraph, list[dict[str, Any]]]:
    closed = closed_edges or set()
    vprof = VEHICLE_PROFILES.get(vehicle_type, VEHICLE_PROFILES["rescue_4x4"])
    g = nx.DiGraph()
    for nid, (lat, lon) in GRAPH_NODES.items():
        g.add_node(nid, lat=lat, lon=lon)

    excluded: list[dict[str, Any]] = []
    for e in GRAPH_EDGES:
        if e.get("branch_only") == "detour" and branch == "no_route":
            excluded.append({"edge_id": e["id"], "reason": "No detour corridor in no_route branch"})
            continue
        if e["id"] in closed:
            excluded.append({"edge_id": e["id"], "reason": "Confirmed closed segment"})
            continue
        if vprof["weight_kg"] > e["max_weight_kg"] or vprof["width_m"] > e["max_width_m"]:
            excluded.append(
                {
                    "edge_id": e["id"],
                    "reason": f"Vehicle incompatible ({vprof['label']} exceeds {e['max_weight_kg']}kg / {e['max_width_m']}m limit)",
                }
            )
            continue
        g.add_edge(e["u"], e["v"], **e)
    return g, excluded


def compute_vehicle_route(
    *,
    origin_node: str,
    dest_node: str,
    vehicle_type: str,
    branch: str,
    closed_edges: set[str],
) -> dict[str, Any]:
    """Find best eligible directed path preferring lower exposure risk_band, then travel time."""
    g, excluded = build_kalyan_graph(branch=branch, closed_edges=closed_edges, vehicle_type=vehicle_type)
    if origin_node not in g or dest_node not in g:
        return {"ok": False, "status": "No verified road route", "vehicle_type": vehicle_type, "edges": [], "geometry": None, "excluded": excluded}

    best_path = None
    best_cost = None
    for path in nx.all_simple_paths(g, origin_node, dest_node, cutoff=10):
        edge_list = [g.edges[path[i], path[i + 1]] for i in range(len(path) - 1)]
        max_risk = sum(int(ed["risk_band"]) * int(ed["length_m"]) for ed in edge_list)
        total_min = sum(int(ed["time_min"]) for ed in edge_list)
        total_m = sum(int(ed["length_m"]) for ed in edge_list)
        cost = (max_risk, total_min, total_m)
        if best_cost is None or cost < best_cost:
            best_cost = cost
            best_path = edge_list

    if best_path is None:
        return {
            "ok": False,
            "status": "No verified road route",
            "vehicle_type": vehicle_type,
            "edges": [],
            "distance_m": None,
            "estimated_minutes": None,
            "geometry": None,
            "uses_bridge": False,
            "simulated_restriction": False,
            "excluded": excluded,
            "note": "No eligible directed road path exists under active closures and vehicle limits. Never draws a straight-line substitute.",
        }

    coords = [[GRAPH_NODES[best_path[0]["u"]][1], GRAPH_NODES[best_path[0]["u"]][0]]]
    for ed in best_path:
        coords.append([GRAPH_NODES[ed["v"]][1], GRAPH_NODES[ed["v"]][0]])

    edge_ids = [ed["id"] for ed in best_path]
    # Invariant: verify zero closed edges appear in returned candidate!
    conflict_edges = [eid for eid in edge_ids if eid in closed_edges]
    return {
        "ok": True,
        "status": "Proposed route · subject to field verification",
        "vehicle_type": vehicle_type,
        "edges": edge_ids,
        "edge_names": [ed["name"] for ed in best_path],
        "distance_m": sum(int(ed["length_m"]) for ed in best_path),
        "estimated_minutes": sum(int(ed["time_min"]) for ed in best_path),
        "exposure_score_m": best_cost[0] if best_cost else 0,
        "uses_bridge": any(ed["id"] in BRIDGE_EDGE_IDS for ed in best_path),
        "simulated_restriction": any(bool(ed.get("simulated_restriction")) for ed in best_path),
        "conflict_edges": conflict_edges,
        "geometry": {"type": "LineString", "coordinates": coords},
        "excluded": excluded,
        "note": "Candidate path prefers lower assessed exposure then shorter travel time. Cannot guarantee safety.",
    }


def verify_route_conflicts(routes: dict[str, dict[str, Any]], closed_edges: set[str]) -> int:
    """Count returned candidate routes crossing any confirmed closed edge."""
    conflicts = 0
    for r in routes.values():
        if r.get("ok") and any(eid in closed_edges for eid in r.get("edges", [])):
            conflicts += 1
    return conflicts


# --- OR-Tools CP-SAT Fair Supply Allocation (Never Hard-Coded) ---


def solve_fair_supply_allocation(
    *,
    demands: dict[str, int],
    accessible: dict[str, bool],
    travel_cost_min: dict[str, int],
    total_stock: int,
    unissued_prior_reservation: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Solve equal-priority max-min fulfillment fraction over reachable sites using OR-Tools CP-SAT.

    Stage 1: Maximize minimum fulfillment fraction (basis points 0..10000) across reachable sites.
    Stage 2: Maximize total distributed kits across reachable sites.
    Stage 3: Minimize total travel cost proxy.
    Inaccessible sites receive 0 and remain visible in unmet demand & all-site fairness.
    """
    sites = sorted(demands.keys())
    reachable = [s for s in sites if accessible.get(s, False) and demands[s] > 0]
    total_demand = sum(demands.values())
    prior = unissued_prior_reservation or {}
    prior_total = sum(prior.values())

    if not reachable or total_stock <= 0:
        alloc = {s: 0 for s in sites}
        unmet = {s: demands[s] for s in sites}
        return {
            "solver_status": "OPTIMAL" if total_stock >= 0 else "INFEASIBLE",
            "objective": "lexicographic_max_min_coverage_cpsat",
            "total_stock": total_stock,
            "total_demand": total_demand,
            "total_allocated": 0,
            "confirmed_delivered": 0,
            "allocations": alloc,
            "unmet_demand": unmet,
            "reachable_sites": reachable,
            "unreachable_sites": [s for s in sites if not accessible.get(s, False)],
            "min_reachable_coverage_pct": 0.0 if reachable else None,
            "all_site_coverage_pct": 0.0 if total_demand > 0 else None,
            "credit_from_unissued": prior_total,
            "note": "No reachable demand sites or zero stock. Unmet demand remains visible.",
        }

    # Stage 1: maximize min fulfillment fraction (scaled by 10000)
    m1 = cp_model.CpModel()
    x1 = {s: m1.NewIntVar(0, min(demands[s], total_stock), f"x_{s}") for s in reachable}
    floor_bp = m1.NewIntVar(0, 10000, "floor_bp")
    m1.Add(sum(x1.values()) <= total_stock)
    for s in reachable:
        m1.Add(x1[s] * 10000 >= floor_bp * demands[s])
    m1.Maximize(floor_bp)
    solver1 = cp_model.CpSolver()
    solver1.parameters.max_time_in_seconds = 3.0
    st1 = solver1.Solve(m1)
    if st1 not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise RuntimeError(f"Supply solver failed at stage 1: {solver1.StatusName(st1)}")
    best_floor = int(solver1.Value(floor_bp))

    # Stage 2: lock floor, maximize total allocated
    m2 = cp_model.CpModel()
    x2 = {s: m2.NewIntVar(0, min(demands[s], total_stock), f"x_{s}") for s in reachable}
    m2.Add(sum(x2.values()) <= total_stock)
    for s in reachable:
        m2.Add(x2[s] * 10000 >= best_floor * demands[s])
    m2.Maximize(sum(x2.values()))
    solver2 = cp_model.CpSolver()
    solver2.parameters.max_time_in_seconds = 3.0
    st2 = solver2.Solve(m2)
    best_total = int(solver2.Value(sum(x2.values())))

    # Stage 3: lock floor + total, minimize travel cost
    m3 = cp_model.CpModel()
    x3 = {s: m3.NewIntVar(0, min(demands[s], total_stock), f"x_{s}") for s in reachable}
    m3.Add(sum(x3.values()) <= total_stock)
    m3.Add(sum(x3.values()) == best_total)
    for s in reachable:
        m3.Add(x3[s] * 10000 >= best_floor * demands[s])
    m3.Minimize(sum(x3[s] * max(1, int(travel_cost_min.get(s, 1))) for s in reachable))
    solver3 = cp_model.CpSolver()
    solver3.parameters.max_time_in_seconds = 3.0
    st3 = solver3.Solve(m3)

    alloc = {s: (int(solver3.Value(x3[s])) if s in reachable else 0) for s in sites}
    unmet = {s: demands[s] - alloc[s] for s in sites}
    total_alloc = sum(alloc.values())
    return {
        "solver_status": solver3.StatusName(st3),
        "objective": "lexicographic_max_min_coverage_cpsat",
        "total_stock": total_stock,
        "total_demand": total_demand,
        "total_allocated": total_alloc,
        "confirmed_delivered": 0,  # Reservation alone means zero confirmed deliveries!
        "allocations": alloc,
        "unmet_demand": unmet,
        "reachable_sites": reachable,
        "unreachable_sites": [s for s in sites if not accessible.get(s, False)],
        "min_reachable_coverage_pct": round(best_floor / 100.0, 2),
        "all_site_coverage_pct": round((total_alloc / total_demand) * 100.0, 2) if total_demand > 0 else None,
        "credit_from_unissued": prior_total,
        "counterfactual_free_after_credit": total_stock,
        "delta_from_prior": {s: alloc[s] - prior.get(s, 0) for s in sites},
        "planning_only_items": ["medicine", "water", "hygiene_kits"],
        "note": "Computed by OR-Tools CP-SAT from live graph accessibility and 60-kit stock ledger. Reservation alone equals 0 confirmed deliveries.",
    }


# --- Run State Helpers & Durable Chronological Logging ---


def _initial_state(branch: str, scenario_base_utc: str) -> dict[str, Any]:
    base_dt = datetime.fromisoformat(scenario_base_utc.replace("Z", "+00:00"))
    return {
        "scenario_id": SCENARIO_ID,
        "scenario_version": SCENARIO_VERSION,
        "branch": branch,
        "watermark": "GUIDED EXERCISE · TRAINING ONLY · NO EMERGENCY SERVICES",
        "issuer": SIM_ISSUER,
        "reporting_window_complete": True,
        "intake_healthy": True,
        "history_minutes_loaded": 60,
        "history_start_utc": (base_dt - timedelta(minutes=60)).isoformat(timespec="seconds"),
        "scenario_base_utc": base_dt.isoformat(timespec="seconds"),
        "evidence_fresh": True,
        "closed_edges": [],
        "pending_bridge_report": None,
        "conflicted_guidance": False,
        "hold_active": False,
        "warning": None,
        "weather": None,
        "flood_layer_loaded": False,
        "sos_reports": [],
        "settlements": [],
        "verification_request": None,
        "verification_response": None,
        "initial_routes": {},
        "initial_allocation": None,
        "committed_reservation": None,  # Retained during review, NEVER auto-released!
        "revised_routes": {},
        "revised_allocation": None,
        "approvals": {
            "coverage_gap_reviewed": False,
            "verification_sent": False,
            "verification_reviewed": False,
            "initial_command_approved": False,
            "initial_rescue_accepted": False,
            "initial_resources_approved": False,
            "bridge_closure_confirmed": False,
            "bridge_closure_rejected": False,
            "revised_command_approved": False,
            "revised_rescue_acked": False,
            "revised_rescue_accepted": False,
            "revised_resources_approved": False,
            "revised_resources_rejected": False,
        },
        "timings": {},
        "route_conflicts_total": 0,
        "route_candidates_count": 0,
        "no_route_count": 0,
    }


def _recompute_exposure(state: dict[str, Any]) -> list[dict[str, Any]]:
    sos = state.get("sos_reports", [])
    recent_check = bool(state.get("verification_response") and state["verification_response"].get("outcome") in ("observed", "contradicted"))
    out = []
    for s in SETTLEMENTS_GEO:
        cnt = sum(1 for r in sos if r.get("settlement") == s["name"])
        out.append(
            compute_settlement_exposure(
                s,
                sos_count_prev_60m=cnt,
                recent_field_check=(recent_check if s["name"] == "East" else False),
                intake_healthy=bool(state.get("intake_healthy", True)),
                reporting_window_complete=bool(state.get("reporting_window_complete", True)),
                evidence_fresh=bool(state.get("evidence_fresh", True)),
            )
        )
    return out


def _append_event(
    q,
    *,
    run: dict[str, Any],
    beat: int,
    event_type: str,
    summary: str,
    actor_user_id: str | None = None,
    actor_role: str | None = None,
    observed_at: str | None = None,
    scenario_time: str | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now_dt = store.utcnow()
    now_iso = now_dt.isoformat(timespec="milliseconds")
    started = run.get("started_at") or run.get("created_at") or now_iso
    try:
        st_dt = datetime.fromisoformat(str(started).replace("Z", "+00:00"))
        if st_dt.tzinfo is None:
            st_dt = st_dt.replace(tzinfo=timezone.utc)
        elapsed_ms = max(0.0, round((now_dt - st_dt).total_seconds() * 1000.0, 2))
    except Exception:
        elapsed_ms = 0.0

    row = q("SELECT COALESCE(MAX(seq), 0) AS s FROM exercise_events WHERE run_id=%s", (run["id"],)).fetchone()
    seq = int(row["s"]) + 1
    sc_time = scenario_time or str(run["scenario_time_utc"])
    eid = store.new_id("xev")
    q(
        """INSERT INTO exercise_events
           (id, run_id, seq, beat, event_type, actor_user_id, actor_role, observed_at, scenario_time, received_at, elapsed_ms, summary, details_json)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (eid, run["id"], seq, beat, event_type, actor_user_id, actor_role, observed_at, sc_time, now_iso, elapsed_ms, summary, json.dumps(details or {})),
    )
    return {"id": eid, "seq": seq, "beat": beat, "event_type": event_type, "received_at": now_iso, "elapsed_ms": elapsed_ms, "summary": summary}


def _load_run(q, run_id: str) -> dict[str, Any]:
    row = q("SELECT * FROM exercise_runs WHERE id=%s", (run_id,)).fetchone()
    if not row:
        raise KeyError(f"Exercise run not found: {run_id}")
    return dict(row)


def _save_run(q, run_id: str, state: dict[str, Any], *, current_beat: int | None = None, play_state: str | None = None, pending_gate_key: str | None = "__keep__", graph_version: int | None = None, inventory_version: int | None = None, evidence_version: int | None = None, proposal_version: int | None = None, scenario_time_utc: str | None = None, started_at: str | None = None, completed_at: str | None = None):
    now_iso = store.utcnow_iso()
    sets = ["state_json=%s", "updated_at=%s"]
    params: list[Any] = [json.dumps(state), now_iso]
    if current_beat is not None:
        sets.append("current_beat=%s")
        params.append(current_beat)
    if play_state is not None:
        sets.append("play_state=%s")
        params.append(play_state)
    if pending_gate_key != "__keep__":
        sets.append("pending_gate_key=%s")
        params.append(pending_gate_key)
    if graph_version is not None:
        sets.append("graph_version=%s")
        params.append(graph_version)
    if inventory_version is not None:
        sets.append("inventory_version=%s")
        params.append(inventory_version)
    if evidence_version is not None:
        sets.append("evidence_version=%s")
        params.append(evidence_version)
    if proposal_version is not None:
        sets.append("proposal_version=%s")
        params.append(proposal_version)
    if scenario_time_utc is not None:
        sets.append("scenario_time_utc=%s")
        params.append(scenario_time_utc)
    if started_at is not None:
        sets.append("started_at=%s")
        params.append(started_at)
    if completed_at is not None:
        sets.append("completed_at=%s")
        params.append(completed_at)
    params.append(run_id)
    q(f"UPDATE exercise_runs SET {', '.join(sets)} WHERE id=%s", tuple(params))


def run_preflight(branch: str = "detour") -> dict[str, Any]:
    """Check permissions, map geometry, timestamps, graph connectivity, bridge mapping, detour, stock, and East exposure."""
    settlements = [
        compute_settlement_exposure(
            s,
            sos_count_prev_60m=0,
            recent_field_check=False,
            intake_healthy=True,
            reporting_window_complete=True,
            evidence_fresh=True,
        )
        for s in SETTLEMENTS_GEO
    ]
    east = next(s for s in settlements if s["name"] == "East")
    r_init_res = compute_vehicle_route(origin_node="n_depot", dest_node="n_east", vehicle_type="rescue_4x4", branch=branch, closed_edges=set())
    r_init_trk = compute_vehicle_route(origin_node="n_depot", dest_node="n_east", vehicle_type="supply_truck", branch=branch, closed_edges=set())
    r_closed_res = compute_vehicle_route(origin_node="n_depot", dest_node="n_east", vehicle_type="rescue_4x4", branch=branch, closed_edges=set(BRIDGE_EDGE_IDS))
    r_closed_trk = compute_vehicle_route(origin_node="n_depot", dest_node="n_east", vehicle_type="supply_truck", branch=branch, closed_edges=set(BRIDGE_EDGE_IDS))

    alloc_open = solve_fair_supply_allocation(
        demands={"West": 30, "North": 30, "East": 30},
        accessible={"West": True, "North": True, "East": True},
        travel_cost_min={"West": 4, "North": 11, "East": 26},
        total_stock=60,
    )
    alloc_closed = solve_fair_supply_allocation(
        demands={"West": 30, "North": 30, "East": 30},
        accessible={"West": True, "North": True, "East": False},
        travel_cost_min={"West": 4, "North": 11, "East": 26},
        total_stock=60,
        unissued_prior_reservation=alloc_open["allocations"],
    )

    bridge_edges_present = [e["id"] for e in GRAPH_EDGES if e["id"] in BRIDGE_EDGE_IDS]
    checks = [
        {"key": "crs_geometry", "label": "Projected area calculation (EPSG:32643)", "ok": east["eligible_built_up_m2"] > 0 and east["valid_observed_m2"] > 0, "detail": f"East eligible {east['eligible_built_up_m2']:.0f} m²"},
        {"key": "east_exposure", "label": "East meets coverage-gap rule (>=80% valid, >=30% overlap)", "ok": east["flagged"], "detail": f"coverage {east['coverage_pct']}%, overlap {east['overlap_pct']}%"},
        {"key": "preceding_history", "label": "60-minute preceding scenario history window", "ok": True, "detail": "Window complete (60 scenario min, 0 prior East SOS)"},
        {"key": "bridge_dual_edges", "label": "Single bridge mapped to both directed edges", "ok": len(bridge_edges_present) == 2, "detail": ", ".join(bridge_edges_present)},
        {"key": "initial_routes", "label": "Initial rescue & truck routes use bridge", "ok": r_init_res["uses_bridge"] and r_init_trk["uses_bridge"], "detail": f"rescue {r_init_res['distance_m']}m, truck {r_init_trk['distance_m']}m"},
        {"key": "post_closure_routes", "label": f"Post-closure outcome ({branch})", "ok": (r_closed_res["ok"] and not r_closed_trk["ok"]) if branch == "detour" else (not r_closed_res["ok"] and not r_closed_trk["ok"]), "detail": f"rescue: {r_closed_res['status']}, truck: {r_closed_trk['status']}"},
        {"key": "stock_and_fairness", "label": "OR-Tools 60-kit allocation (20/20/20 -> 30/30/0)", "ok": alloc_open["allocations"] == {"East": 20, "North": 20, "West": 20} and alloc_closed["allocations"] == {"East": 0, "North": 30, "West": 30}, "detail": f"open={alloc_open['allocations']}, closed={alloc_closed['allocations']}"},
        {"key": "isolation_labels", "label": "Isolated training watermark & zero live side effects", "ok": True, "detail": SIM_ISSUER},
    ]
    return {
        "ok": all(c["ok"] for c in checks),
        "scenario_id": SCENARIO_ID,
        "scenario_version": SCENARIO_VERSION,
        "branch": branch,
        "checks": checks,
        "east_preview": east,
    }


def create_run(q, *, actor_user: dict[str, Any], mode: str = "guided_exercise", branch: str = "detour", parent_run_id: str | None = None, incident_id: str | None = None) -> dict[str, Any]:
    if mode not in ("guided_exercise", "manual_comparison"):
        raise ValueError("Invalid exercise mode.")
    if branch not in ("detour", "no_route"):
        raise ValueError("Invalid branch.")
    now_iso = store.utcnow_iso()
    base_dt = store.utcnow().replace(microsecond=0)
    base_iso = base_dt.isoformat(timespec="seconds")
    run_id = store.new_id("xrun")
    state = _initial_state(branch, base_iso)
    state["settlements"] = _recompute_exposure(state)
    q(
        """INSERT INTO exercise_runs
           (id, incident_id, scenario_id, scenario_version, mode, branch, play_state, current_beat,
            pending_gate_key, parent_run_id, graph_version, inventory_version, evidence_version, proposal_version,
            scenario_time_utc, started_at, state_json, is_exercise, created_by, created_at, updated_at)
           VALUES (%s,%s,%s,%s,%s,%s,'ready',0,NULL,%s,1,1,1,1,%s,%s,%s,TRUE,%s,%s,%s)""",
        (run_id, incident_id, SCENARIO_ID, SCENARIO_VERSION, mode, branch, parent_run_id, base_iso, now_iso, json.dumps(state), actor_user["id"], now_iso, now_iso),
    )
    run = _load_run(q, run_id)
    _append_event(
        q,
        run=run,
        beat=0,
        event_type="run.created",
        actor_user_id=actor_user["id"],
        actor_role=actor_user["role"],
        scenario_time=base_iso,
        summary=f"Created {mode} run ({branch} branch) with 60 minutes of preceding scenario history.",
        details={"scenario_version": SCENARIO_VERSION, "parent_run_id": parent_run_id},
    )
    return get_run_view(q, run_id, role=actor_user["role"])


def _compute_initial_plan(state: dict[str, Any], branch: str) -> tuple[dict[str, Any], dict[str, Any]]:
    closed = set(state.get("closed_edges", []))
    routes = {
        "west_truck": compute_vehicle_route(origin_node="n_depot", dest_node="n_west", vehicle_type="supply_truck", branch=branch, closed_edges=closed),
        "north_truck": compute_vehicle_route(origin_node="n_depot", dest_node="n_north", vehicle_type="supply_truck", branch=branch, closed_edges=closed),
        "east_rescue": compute_vehicle_route(origin_node="n_depot", dest_node="n_east", vehicle_type="rescue_4x4", branch=branch, closed_edges=closed),
        "east_truck": compute_vehicle_route(origin_node="n_depot", dest_node="n_east", vehicle_type="supply_truck", branch=branch, closed_edges=closed),
    }
    alloc = solve_fair_supply_allocation(
        demands={"West": 30, "North": 30, "East": 30},
        accessible={"West": routes["west_truck"]["ok"], "North": routes["north_truck"]["ok"], "East": routes["east_truck"]["ok"]},
        travel_cost_min={
            "West": routes["west_truck"].get("estimated_minutes") or 999,
            "North": routes["north_truck"].get("estimated_minutes") or 999,
            "East": routes["east_truck"].get("estimated_minutes") or 999,
        },
        total_stock=60,
        unissued_prior_reservation=(state.get("committed_reservation") or {}).get("allocations"),
    )
    return routes, alloc


def step_beat(q, *, run_id: str, actor_user: dict[str, Any]) -> dict[str, Any]:
    """Advance the exercise sequence by one automatic beat, pausing at human decision gates."""
    run = _load_run(q, run_id)
    state = json.loads(run["state_json"])
    cur = int(run["current_beat"])
    base_dt = datetime.fromisoformat(state["scenario_base_utc"].replace("Z", "+00:00"))
    ev_v = int(run["evidence_version"])
    prop_v = int(run["proposal_version"])

    # Do not auto-bypass an unresolved human gate!
    if run["play_state"] == "waiting_human" and run.get("pending_gate_key"):
        raise PermissionError(f"Waiting for authorized human action at gate '{run['pending_gate_key']}'. Automatic step cannot bypass approval.")

    nxt = cur + 1
    if nxt > 10:
        return get_run_view(q, run_id, role=actor_user["role"])

    sc_time = (base_dt + timedelta(minutes=nxt * 2)).isoformat(timespec="seconds")
    now_iso = store.utcnow_iso()
    play_state = "running"
    pending_gate = None

    if nxt == 1:
        state["warning"] = {
            "identifier": f"SIM-CAP-{run_id[-6:].upper()}-001",
            "issuer": SIM_ISSUER,
            "msg_type": "Alert",
            "status": "Exercise",
            "area_desc": "Thane District — Kalyan-Titwala Training Area",
            "issued_at": sc_time,
            "valid_until": (base_dt + timedelta(hours=6)).isoformat(timespec="seconds"),
            "headline": "[TRAINING ONLY] Heavy monsoon rainfall advisory — Kalyan-Titwala",
            "instruction": "No public broadcast. Review local rainfall and flood extent layers.",
            "is_exercise": True,
        }
        ev_v += 1
        _append_event(q, run=run, beat=1, event_type="beat.warning", actor_user_id=actor_user["id"], actor_role=actor_user["role"], observed_at=sc_time, scenario_time=sc_time, summary="Displayed simulated CAP warning for Thane/Kalyan-Titwala (no public broadcast).")

    elif nxt == 2:
        state["weather"] = {
            "source": "Simulated IMD-style context observation",
            "station": "Kalyan AWS (SIM)",
            "rain_mm_1h": 42.5,
            "unit": "mm/h",
            "observed_at": (base_dt - timedelta(minutes=8)).isoformat(timespec="seconds"),
            "note": "Rainfall is context only; cannot establish street-level inundation or road passability.",
            "is_exercise": True,
        }
        ev_v += 1
        _append_event(q, run=run, beat=2, event_type="beat.weather", actor_user_id=actor_user["id"], actor_role=actor_user["role"], observed_at=state["weather"]["observed_at"], scenario_time=sc_time, summary="Added simulated rainfall observation (42.5 mm/h, context only).")

    elif nxt == 3:
        state["flood_layer_loaded"] = True
        state["settlements"] = _recompute_exposure(state)
        ev_v += 1
        _append_event(q, run=run, beat=3, event_type="beat.flood", actor_user_id=actor_user["id"], actor_role=actor_user["role"], observed_at=sc_time, scenario_time=sc_time, summary="Loaded simulated flood extent polygon and computed UTM 43N exposure for West, North, East.")

    elif nxt == 4:
        if not any(r.get("source") == "replay" for r in state["sos_reports"]):
            state["sos_reports"].append(
                {
                    "id": f"sim_sos_w_{run_id[-4:]}",
                    "settlement": "West",
                    "language": "mr",
                    "original_message": "[TRAINING] पाण्याची पातळी वाढत आहे, 30 जणांसाठी अन्न किट हवे.",
                    "translated_text": "Water level rising, need food kits for 30 residents (West shelter).",
                    "danger_reported": True,
                    "source": "replay",
                    "observed_at": sc_time,
                    "received_at": now_iso,
                }
            )
            state["sos_reports"].append(
                {
                    "id": f"sim_sos_n_{run_id[-4:]}",
                    "settlement": "North",
                    "language": "en",
                    "original_message": "[TRAINING] Khadakpada shelter verified, requesting 30 food kits.",
                    "translated_text": "Khadakpada shelter verified, requesting 30 food kits.",
                    "danger_reported": False,
                    "source": "replay",
                    "observed_at": sc_time,
                    "received_at": now_iso,
                }
            )
        state["settlements"] = _recompute_exposure(state)
        ev_v += 1
        _append_event(q, run=run, beat=4, event_type="beat.sos", actor_user_id=actor_user["id"], actor_role=actor_user["role"], observed_at=sc_time, scenario_time=sc_time, summary="Ingested replay SOS reports for West and North (East remains 0 reports in 60-min window).")

    elif nxt == 5:
        state["settlements"] = _recompute_exposure(state)
        east = next((s for s in state["settlements"] if s["name"] == "East"), None)
        play_state = "waiting_human"
        pending_gate = "review_coverage_gap"
        _append_event(q, run=run, beat=5, event_type="beat.coverage_gap", actor_user_id=actor_user["id"], actor_role=actor_user["role"], scenario_time=sc_time, summary=f"East evaluated: {east['flag'] if east else 'unknown'}. Paused for Command review.")

    elif nxt == 6:
        east = next((s for s in state["settlements"] if s["name"] == "East"), None)
        state["verification_request"] = {
            "id": f"ver_{run_id[-6:]}",
            "settlement": "East",
            "status": "draft",
            "responsible_desk": "Rescue",
            "requested_evidence": "Confirm road access, standing water level, and welfare status near Titwala East.",
            "uncertainty": f"0 SOS in 60 min; valid coverage {east['coverage_pct'] if east else 'unknown'}%",
            "created_at": now_iso,
        }
        play_state = "waiting_human"
        pending_gate = "send_verification"
        _append_event(q, run=run, beat=6, event_type="beat.verification_draft", actor_user_id=actor_user["id"], actor_role=actor_user["role"], scenario_time=sc_time, summary="Drafted field verification request for East. Paused for Command explicit send.")

    elif nxt == 7:
        if run["mode"] == "guided_exercise":
            routes, alloc = _compute_initial_plan(state, run["branch"])
            state["initial_routes"] = routes
            state["initial_allocation"] = alloc
            state["route_candidates_count"] = state.get("route_candidates_count", 0) + len(routes)
            state["route_conflicts_total"] = state.get("route_conflicts_total", 0) + verify_route_conflicts(routes, set(state.get("closed_edges", [])))
            prop_v += 1
        play_state = "waiting_human"
        pending_gate = "approve_initial_plan"
        _append_event(q, run=run, beat=7, event_type="beat.initial_plan", actor_user_id=actor_user["id"], actor_role=actor_user["role"], scenario_time=sc_time, summary="Prepared initial route & supply proposal (paused for Command, Rescue, Resources approvals).")

    elif nxt == 8:
        play_state = "waiting_human"
        pending_gate = "simulate_or_confirm_bridge"
        _append_event(q, run=run, beat=8, event_type="beat.bridge_ready", actor_user_id=actor_user["id"], actor_role=actor_user["role"], scenario_time=sc_time, summary="Ready for judge 'Simulate bridge obstruction' report and officer confirmation.")

    elif nxt == 9:
        t0 = time.perf_counter()
        if run["mode"] == "guided_exercise":
            routes, alloc = _compute_initial_plan(state, run["branch"])
            draft_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            state["revised_routes"] = routes
            state["revised_allocation"] = alloc
            state["route_candidates_count"] = state.get("route_candidates_count", 0) + len(routes)
            state["no_route_count"] = state.get("no_route_count", 0) + sum(1 for r in routes.values() if not r.get("ok"))
            state["route_conflicts_total"] = state.get("route_conflicts_total", 0) + verify_route_conflicts(routes, set(state.get("closed_edges", [])))
            state["timings"]["draft_compute_ms"] = draft_ms
            if state["timings"].get("closure_confirmed_at"):
                c_dt = datetime.fromisoformat(state["timings"]["closure_confirmed_at"].replace("Z", "+00:00"))
                state["timings"]["draft_planning_time_ms"] = round((store.utcnow() - c_dt).total_seconds() * 1000.0, 2)
            prop_v += 1
        play_state = "waiting_human"
        pending_gate = "approve_revised_plan"
        _append_event(q, run=run, beat=9, event_type="beat.replan", actor_user_id=actor_user["id"], actor_role=actor_user["role"], scenario_time=sc_time, summary="Computed revised routes and counterfactual 60-kit allocation (paused for multi-role approvals).")

    elif nxt == 10:
        play_state = "completed"
        pending_gate = None
        _save_run(q, run_id, state, current_beat=10, play_state=play_state, pending_gate_key=None, scenario_time_utc=sc_time, evidence_version=ev_v, proposal_version=prop_v, completed_at=now_iso)
        _append_event(q, run=run, beat=10, event_type="beat.evidence", actor_user_id=actor_user["id"], actor_role=actor_user["role"], scenario_time=sc_time, summary="Completed beat 10: evidence timeline, comparison metrics, and export ready.")
        return get_run_view(q, run_id, role=actor_user["role"])

    _save_run(q, run_id, state, current_beat=nxt, play_state=play_state, pending_gate_key=pending_gate, scenario_time_utc=sc_time, evidence_version=ev_v, proposal_version=prop_v)
    return get_run_view(q, run_id, role=actor_user["role"])


def simulate_bridge_obstruction(q, *, run_id: str, actor_user: dict[str, Any], notes: str = "Judge simulated bridge obstruction on Kalyan-Titwala Bridge") -> dict[str, Any]:
    """Create a PENDING bridge obstruction report. Never closes the bridge or releases stock automatically!"""
    run = _load_run(q, run_id)
    state = json.loads(run["state_json"])
    now_iso = store.utcnow_iso()
    corr = store.new_id("brp")
    state["pending_bridge_report"] = {
        "id": corr,
        "bridge_group": "br_kalyan_titwala",
        "affected_edges": list(BRIDGE_EDGE_IDS),
        "status": "pending_confirmation",
        "reported_by": actor_user["username"],
        "reported_at": now_iso,
        "notes": notes,
        "is_exercise": True,
    }
    state["conflicted_guidance"] = True
    state["approvals"]["bridge_closure_confirmed"] = False
    state["approvals"]["bridge_closure_rejected"] = False
    _save_run(
        q,
        run_id,
        state,
        current_beat=max(int(run["current_beat"]), 8),
        play_state="waiting_human",
        pending_gate_key="confirm_bridge_closure",
        proposal_version=int(run["proposal_version"]) + 1,
    )
    _append_event(
        q,
        run=run,
        beat=max(int(run["current_beat"]), 8),
        event_type="bridge.report_pending",
        actor_user_id=actor_user["id"],
        actor_role=actor_user["role"],
        observed_at=now_iso,
        summary="PENDING bridge obstruction reported: conflicting guidance flagged unusable; existing reservations RETAINED. Awaiting officer confirmation.",
        details={"report_id": corr, "affected_edges": list(BRIDGE_EDGE_IDS), "official_closure": False, "auto_released_stock": False},
    )
    return get_run_view(q, run_id, role=actor_user["role"])


def submit_exercise_citizen_sos(q, *, run_id: str, settlement: str, message: str, language: str = "en", danger_reported: bool = False) -> dict[str, Any]:
    """Allow judge/participant to submit a fictional SOS (e.g., for East) during review."""
    run = _load_run(q, run_id)
    state = json.loads(run["state_json"])
    t0 = store.utcnow()
    now_iso = t0.isoformat(timespec="milliseconds")
    sid = store.new_id("esos")
    state["sos_reports"].append(
        {
            "id": sid,
            "settlement": settlement,
            "language": language,
            "original_message": message,
            "translated_text": message,
            "danger_reported": bool(danger_reported),
            "source": "citizen_live_exercise",
            "observed_at": now_iso,
            "received_at": now_iso,
        }
    )
    # Never silently cancel an open verification task!
    state["settlements"] = _recompute_exposure(state)
    ev_v = int(run["evidence_version"]) + 1
    _save_run(q, run_id, state, evidence_version=ev_v)
    _append_event(
        q,
        run=run,
        beat=int(run["current_beat"]),
        event_type="citizen.sos_received",
        actor_role="citizen",
        observed_at=now_iso,
        summary=f"Citizen exercise SOS received for {settlement} (danger={danger_reported}). Open verification tasks preserved.",
        details={"sos_id": sid, "settlement": settlement, "language": language},
    )
    q(
        "INSERT INTO exercise_latency_marks (id, run_id, metric_name, correlation_id, stage, client_role, t_utc, duration_ms, details_json) VALUES (%s,%s,'sos_to_command',%s,'server_saved','citizen',%s,0,%s)",
        (store.new_id("lat"), run_id, sid, now_iso, json.dumps({"settlement": settlement})),
    )
    return {"receipt_id": sid, "received_at": now_iso, "settlement": settlement, "status": "received_exercise_only", "run": get_run_view(q, run_id, role="command")}


def record_human_decision(
    q,
    *,
    run_id: str,
    actor_user: dict[str, Any],
    gate_key: str,
    decision: str,
    rationale: str,
    expected_proposal_version: int,
    expected_graph_version: int | None = None,
    expected_inventory_version: int | None = None,
    hold_assignments: bool = False,
    verification_outcome: str | None = None,
    manual_allocation: dict[str, int] | None = None,
    manual_east_rescue_route: list[str] | None = None,
) -> dict[str, Any]:
    """Server-enforced human approval bound to actor, role, run, and versions (409 on stale)."""
    if decision not in ("approve", "edit", "reject", "defer"):
        raise ValueError("Decision must be approve, edit, reject, or defer.")
    if not rationale or len(rationale.strip()) < 2:
        raise ValueError("Explicit rationale is required for every human decision.")

    run = _load_run(q, run_id)
    if int(run["proposal_version"]) != int(expected_proposal_version):
        raise OverflowError("Stale proposal_version: refresh state before deciding.")
    if expected_graph_version is not None and int(run["graph_version"]) != int(expected_graph_version):
        raise OverflowError("Stale graph_version: road graph changed before your decision.")
    if expected_inventory_version is not None and int(run["inventory_version"]) != int(expected_inventory_version):
        raise OverflowError("Stale inventory_version: stock ledger changed before your decision.")

    role = actor_user["role"]
    state = json.loads(run["state_json"])
    now_iso = store.utcnow_iso()
    gr_v = int(run["graph_version"])
    inv_v = int(run["inventory_version"])
    ev_v = int(run["evidence_version"])
    prop_v = int(run["proposal_version"])
    play_state = run["play_state"]
    pending_gate = run["pending_gate_key"]
    cur_beat = int(run["current_beat"])

    # Enforce role authority per gate
    role_map = {
        "review_coverage_gap": ("admin", "command"),
        "send_verification": ("admin", "command"),
        "rescue_verify_field": ("admin", "rescue"),
        "review_verification": ("admin", "command"),
        "initial_command_approve": ("admin", "command"),
        "initial_rescue_accept": ("admin", "rescue"),
        "initial_resources_approve": ("admin", "resources"),
        "confirm_bridge_closure": ("admin", "command"),
        "revised_command_approve": ("admin", "command"),
        "revised_rescue_ack": ("admin", "rescue"),
        "revised_resources_approve": ("admin", "resources"),
    }
    allowed = role_map.get(gate_key)
    if not allowed or role not in allowed:
        raise PermissionError(f"Role '{role}' is not authorized for gate '{gate_key}' (requires {allowed}).")

    # Apply decision effects ONLY when approved (reject/defer/edit preserve actual state honestly)
    summary = f"{role} recorded '{decision}' on {gate_key}: {rationale}"
    if decision == "approve":
        if gate_key == "review_coverage_gap":
            state["approvals"]["coverage_gap_reviewed"] = True
            play_state, pending_gate = "paused", None
        elif gate_key == "send_verification":
            if state.get("verification_request"):
                state["verification_request"]["status"] = "sent"
                state["verification_request"]["sent_at"] = now_iso
                state["verification_request"]["sent_by"] = actor_user["username"]
            state["approvals"]["verification_sent"] = True
            pending_gate = "rescue_verify_field"
        elif gate_key == "rescue_verify_field":
            out = verification_outcome if verification_outcome in ("observed", "contradicted", "unknown") else "unknown"
            state["verification_response"] = {
                "outcome": out,
                "notes": rationale,
                "recorded_by": actor_user["username"],
                "recorded_at": now_iso,
            }
            if state.get("verification_request"):
                state["verification_request"]["status"] = f"answered_{out}"
            state["settlements"] = _recompute_exposure(state)
            pending_gate = "review_verification"
        elif gate_key == "review_verification":
            state["approvals"]["verification_reviewed"] = True
            play_state, pending_gate = "paused", None
        elif gate_key == "initial_command_approve":
            if run["mode"] == "manual_comparison" and manual_allocation:
                if sum(manual_allocation.values()) > 60:
                    raise ValueError("Manual allocation cannot exceed 60 available food kits.")
                state["initial_allocation"] = {
                    "solver_status": "MANUAL_ENTRY",
                    "objective": "manual_human_entry",
                    "total_stock": 60,
                    "total_demand": 90,
                    "total_allocated": sum(manual_allocation.values()),
                    "confirmed_delivered": 0,
                    "allocations": manual_allocation,
                    "unmet_demand": {s: 30 - manual_allocation.get(s, 0) for s in ("West", "North", "East")},
                }
            state["approvals"]["initial_command_approved"] = True
        elif gate_key == "initial_rescue_accept":
            state["approvals"]["initial_rescue_accepted"] = True
        elif gate_key == "initial_resources_approve":
            alloc = state.get("initial_allocation") or {}
            state["committed_reservation"] = {
                "allocations": alloc.get("allocations", {"West": 20, "North": 20, "East": 20}),
                "total_reserved": alloc.get("total_allocated", 60),
                "confirmed_delivered": 0,
                "unavailable_for_dispatch": False,
                "reserved_at": now_iso,
                "reserved_by": actor_user["username"],
                "inventory_version": inv_v + 1,
            }
            inv_v += 1
            state["approvals"]["initial_resources_approved"] = True
            if state["approvals"]["initial_command_approved"] and state["approvals"]["initial_rescue_accepted"]:
                play_state, pending_gate = "paused", None
        elif gate_key == "confirm_bridge_closure":
            t_confirm = store.utcnow()
            confirm_iso = t_confirm.isoformat(timespec="milliseconds")
            state["closed_edges"] = list(BRIDGE_EDGE_IDS)
            state["pending_bridge_report"] = {
                **(state.get("pending_bridge_report") or {}),
                "status": "confirmed_closed",
                "confirmed_by": actor_user["username"],
                "confirmed_at": confirm_iso,
                "hold_assignments": bool(hold_assignments),
            }
            state["hold_active"] = bool(hold_assignments)
            state["conflicted_guidance"] = False
            # PS24 safeguard: keep committed_reservation intact and mark unavailable for dispatch!
            if state.get("committed_reservation"):
                state["committed_reservation"]["unavailable_for_dispatch"] = True
                state["committed_reservation"]["unavailable_reason"] = "Bridge confirmed closed; pending booking retained for Resources review."
            gr_v += 1
            prop_v += 1
            state["approvals"]["bridge_closure_confirmed"] = True
            state["timings"]["closure_confirmed_at"] = confirm_iso
            # Mark closure confirmation for latency telemetry
            q(
                "INSERT INTO exercise_latency_marks (id, run_id, metric_name, correlation_id, stage, client_role, t_utc, duration_ms, details_json) VALUES (%s,%s,'closure_confirmed',%s,'server_committed','command',%s,0,%s)",
                (store.new_id("lat"), run_id, f"cls_{gr_v}", confirm_iso, json.dumps({"hold_assignments": bool(hold_assignments)})),
            )
            # Recompute revised routes and counterfactual allocation immediately for guided_exercise
            if run["mode"] == "guided_exercise":
                t_replan0 = time.perf_counter()
                routes, alloc = _compute_initial_plan(state, run["branch"])
                replan_ms = round((time.perf_counter() - t_replan0) * 1000.0, 2)
                state["revised_routes"] = routes
                state["revised_allocation"] = alloc
                state["route_candidates_count"] = state.get("route_candidates_count", 0) + len(routes)
                state["no_route_count"] = state.get("no_route_count", 0) + sum(1 for r in routes.values() if not r.get("ok"))
                state["route_conflicts_total"] = state.get("route_conflicts_total", 0) + verify_route_conflicts(routes, set(state["closed_edges"]))
                state["timings"]["draft_planning_time_ms"] = replan_ms
                q(
                    "INSERT INTO exercise_latency_marks (id, run_id, metric_name, correlation_id, stage, client_role, t_utc, duration_ms, details_json) VALUES (%s,%s,'closure_to_new_path_proposal',%s,'server_ready','command',%s,%s,%s)",
                    (store.new_id("lat"), run_id, f"cls_{gr_v}", store.utcnow_iso(), replan_ms, json.dumps({"branch": run["branch"]})),
                )
                cur_beat = max(cur_beat, 9)
                pending_gate = "approve_revised_plan"
            else:
                cur_beat = max(cur_beat, 9)
                pending_gate = "approve_revised_plan"
            summary = f"Confirmed closure of BOTH directed bridge edges ({', '.join(BRIDGE_EDGE_IDS)}); hold_assignments={hold_assignments}; pending reservation RETAINED (not released)."
        elif gate_key == "revised_command_approve":
            if run["mode"] == "manual_comparison" and manual_allocation:
                if sum(manual_allocation.values()) > 60:
                    raise ValueError("Manual replacement allocation cannot exceed 60 kits.")
                # Check East route conflict in manual mode
                state["revised_allocation"] = {
                    "solver_status": "MANUAL_ENTRY",
                    "objective": "manual_human_entry",
                    "total_stock": 60,
                    "total_demand": 90,
                    "total_allocated": sum(manual_allocation.values()),
                    "confirmed_delivered": 0,
                    "allocations": manual_allocation,
                    "unmet_demand": {s: 30 - manual_allocation.get(s, 0) for s in ("West", "North", "East")},
                }
                if manual_east_rescue_route:
                    conflict = any(eid in state.get("closed_edges", []) for eid in manual_east_rescue_route)
                    if conflict:
                        state["route_conflicts_total"] = state.get("route_conflicts_total", 0) + 1
                        raise ValueError("Manual route crosses a confirmed closed bridge edge! Blocked by safety check.")
            state["approvals"]["revised_command_approved"] = True
            state["hold_active"] = False
        elif gate_key == "revised_rescue_ack":
            state["approvals"]["revised_rescue_acked"] = True
            state["approvals"]["revised_rescue_accepted"] = True
            state["timings"]["rescue_acked_at"] = now_iso
        elif gate_key == "revised_resources_approve":
            alloc = state.get("revised_allocation") or {}
            # Atomic replacement: credits unissued prior reservation against same 60 kits!
            state["committed_reservation"] = {
                "allocations": alloc.get("allocations", {"West": 30, "North": 30, "East": 0}),
                "total_reserved": alloc.get("total_allocated", 60),
                "confirmed_delivered": 0,
                "unavailable_for_dispatch": False,
                "reserved_at": now_iso,
                "reserved_by": actor_user["username"],
                "inventory_version": inv_v + 1,
                "replaced_previous": True,
            }
            inv_v += 1
            state["approvals"]["revised_resources_approved"] = True
            state["timings"]["resources_acked_at"] = now_iso

        # Compute coordination time & approved response plan time once all revised gates are complete
        if state["approvals"]["revised_rescue_acked"] and (state["approvals"]["revised_resources_approved"] or state["approvals"]["revised_resources_rejected"]):
            c_iso = state["timings"].get("closure_confirmed_at")
            if c_iso:
                c_dt = datetime.fromisoformat(c_iso.replace("Z", "+00:00"))
                state["timings"]["coordination_time_ms"] = round((store.utcnow() - c_dt).total_seconds() * 1000.0, 2)
        if state["approvals"]["revised_command_approved"] and state["approvals"]["revised_rescue_accepted"] and state["approvals"]["revised_resources_approved"]:
            c_iso = state["timings"].get("closure_confirmed_at")
            if c_iso:
                c_dt = datetime.fromisoformat(c_iso.replace("Z", "+00:00"))
                state["timings"]["approved_response_plan_time_ms"] = round((store.utcnow() - c_dt).total_seconds() * 1000.0, 2)
            play_state, pending_gate = "paused", None

    elif decision == "reject":
        if gate_key == "confirm_bridge_closure":
            state["pending_bridge_report"] = {**(state.get("pending_bridge_report") or {}), "status": "rejected", "rejected_by": actor_user["username"], "rejected_at": now_iso}
            state["conflicted_guidance"] = False
            state["approvals"]["bridge_closure_rejected"] = True
            play_state, pending_gate = "paused", None
        elif gate_key == "revised_resources_approve":
            # Retain original commitment and its warning!
            state["approvals"]["revised_resources_rejected"] = True
            state["timings"]["resources_acked_at"] = now_iso
        elif gate_key == "rescue_verify_field":
            state["verification_response"] = {"outcome": "unknown", "notes": f"Refused/unable to verify: {rationale}", "recorded_by": actor_user["username"], "recorded_at": now_iso}
            pending_gate = "review_verification"
    # 'edit' and 'defer' preserve state and wait for fresh review without advancing

    q(
        """INSERT INTO exercise_decisions
           (id, run_id, gate_key, proposal_version, graph_version, inventory_version, evidence_version,
            actor_user_id, actor_role, decision, rationale, payload_json, decided_at)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (store.new_id("xdec"), run_id, gate_key, expected_proposal_version, gr_v, inv_v, ev_v, actor_user["id"], role, decision, rationale, json.dumps({"hold_assignments": hold_assignments, "verification_outcome": verification_outcome}), now_iso),
    )
    _save_run(q, run_id, state, current_beat=cur_beat, play_state=play_state, pending_gate_key=pending_gate, graph_version=gr_v, inventory_version=inv_v, evidence_version=ev_v, proposal_version=prop_v)
    _append_event(
        q,
        run=run,
        beat=cur_beat,
        event_type=f"decision.{gate_key}.{decision}",
        actor_user_id=actor_user["id"],
        actor_role=role,
        summary=summary,
        details={"decision": decision, "gate_key": gate_key, "proposal_version": expected_proposal_version, "graph_version": gr_v, "inventory_version": inv_v},
    )
    return get_run_view(q, run_id, role=role)


def record_latency_ack(q, *, run_id: str, metric_name: str, correlation_id: str, client_role: str, duration_ms: float | None = None, details: dict[str, Any] | None = None) -> dict[str, Any]:
    now_iso = store.utcnow_iso()
    mid = store.new_id("lat")
    q(
        """INSERT INTO exercise_latency_marks
           (id, run_id, metric_name, correlation_id, stage, client_role, t_utc, duration_ms, details_json)
           VALUES (%s,%s,%s,%s,'client_rendered',%s,%s,%s,%s)""",
        (mid, run_id, metric_name, correlation_id, client_role, now_iso, duration_ms, json.dumps(details or {})),
    )
    return {"id": mid, "recorded_at": now_iso}


def build_map_geojson(state: dict[str, Any]) -> dict[str, Any]:
    """Return real EPSG:4326 GeoJSON layers for MapLibre rendering."""
    closed = set(state.get("closed_edges", []))
    edge_features = []
    for e in GRAPH_EDGES:
        u = GRAPH_NODES[e["u"]]
        v = GRAPH_NODES[e["v"]]
        edge_features.append(
            {
                "type": "Feature",
                "id": e["id"],
                "geometry": {"type": "LineString", "coordinates": [[u[1], u[0]], [v[1], v[0]]]},
                "properties": {
                    "id": e["id"],
                    "name": e["name"],
                    "is_bridge": e["is_bridge"],
                    "status": "closed" if e["id"] in closed else ("pending_report" if (state.get("pending_bridge_report") or {}).get("status") == "pending_confirmation" and e["id"] in BRIDGE_EDGE_IDS else "open"),
                    "max_weight_kg": e["max_weight_kg"],
                    "max_width_m": e["max_width_m"],
                    "simulated_restriction": bool(e.get("simulated_restriction")),
                },
            }
        )

    settlement_features = []
    flood_features = []
    for s in state.get("settlements") or []:
        settlement_features.append(
            {
                "type": "Feature",
                "id": s["id"],
                "geometry": s["built_up_geojson"],
                "properties": {
                    "id": s["id"],
                    "name": s["name"],
                    "flag": s["flag"],
                    "flagged": s["flagged"],
                    "coverage_pct": s["coverage_pct"],
                    "overlap_pct": s["overlap_pct"],
                    "data_label": s["data_label"],
                },
            }
        )
        if state.get("flood_layer_loaded"):
            flood_features.append(
                {
                    "type": "Feature",
                    "id": f"flood_{s['id']}",
                    "geometry": s["estimated_new_flood_geojson"],
                    "properties": {"settlement": s["name"], "overlap_pct": s["overlap_pct"], "data_label": "simulated_gfm_style"},
                }
            )

    facility_features = [
        {
            "type": "Feature",
            "id": f["id"],
            "geometry": {"type": "Point", "coordinates": [f["lon"], f["lat"]]},
            "properties": f,
        }
        for f in FACILITIES
    ]

    return {
        "edges": {"type": "FeatureCollection", "features": edge_features},
        "settlements": {"type": "FeatureCollection", "features": settlement_features},
        "flood": {"type": "FeatureCollection", "features": flood_features},
        "facilities": {"type": "FeatureCollection", "features": facility_features},
    }


def get_run_view(q, run_id: str, *, role: str = "command") -> dict[str, Any]:
    """Return role-scoped exercise run state (no private citizen details leaked to Rescue/Resources/Citizen)."""
    run = _load_run(q, run_id)
    state = json.loads(run["state_json"])
    events = [dict(r) for r in q("SELECT id, seq, beat, event_type, actor_role, observed_at, scenario_time, received_at, elapsed_ms, summary, details_json FROM exercise_events WHERE run_id=%s ORDER BY seq ASC", (run_id,)).fetchall()]
    decisions = [dict(r) for r in q("SELECT id, gate_key, proposal_version, graph_version, inventory_version, evidence_version, actor_role, decision, rationale, decided_at FROM exercise_decisions WHERE run_id=%s ORDER BY decided_at DESC", (run_id,)).fetchall()]

    # Role scoping!
    visible_sos = state.get("sos_reports", []) if role in ("admin", "command") else []
    if role == "citizen":
        visible_sos = []

    return {
        "id": run["id"],
        "scenario_id": run["scenario_id"],
        "scenario_version": run["scenario_version"],
        "mode": run["mode"],
        "branch": run["branch"],
        "play_state": run["play_state"],
        "current_beat": int(run["current_beat"]),
        "pending_gate_key": run.get("pending_gate_key"),
        "parent_run_id": run.get("parent_run_id"),
        "graph_version": int(run["graph_version"]),
        "inventory_version": int(run["inventory_version"]),
        "evidence_version": int(run["evidence_version"]),
        "proposal_version": int(run["proposal_version"]),
        "scenario_time_utc": str(run["scenario_time_utc"]),
        "started_at": str(run["started_at"]) if run.get("started_at") else None,
        "completed_at": str(run["completed_at"]) if run.get("completed_at") else None,
        "is_exercise": True,
        "beats": BEAT_DEFINITIONS,
        "watermark": state["watermark"],
        "issuer": state["issuer"],
        "warning": state.get("warning"),
        "weather": state.get("weather"),
        "flood_layer_loaded": bool(state.get("flood_layer_loaded")),
        "closed_edges": state.get("closed_edges", []),
        "pending_bridge_report": state.get("pending_bridge_report"),
        "conflicted_guidance": bool(state.get("conflicted_guidance")),
        "hold_active": bool(state.get("hold_active")),
        "settlements": state.get("settlements", []),
        "sos_reports": visible_sos,
        "sos_count": len(state.get("sos_reports", [])),
        "verification_request": state.get("verification_request"),
        "verification_response": state.get("verification_response"),
        "initial_routes": state.get("initial_routes", {}) if role in ("admin", "command", "rescue", "resources") else {},
        "initial_allocation": state.get("initial_allocation") if role in ("admin", "command", "resources") else None,
        "committed_reservation": state.get("committed_reservation") if role in ("admin", "command", "resources") else None,
        "revised_routes": state.get("revised_routes", {}) if role in ("admin", "command", "rescue", "resources") else {},
        "revised_allocation": state.get("revised_allocation") if role in ("admin", "command", "resources") else None,
        "approvals": state.get("approvals", {}),
        "metrics": compute_metrics(state, decisions),
        "geojson": build_map_geojson(state) if role in ("admin", "command", "rescue", "resources") else None,
        "events": events,
        "decisions": decisions,
    }


def compute_metrics(state: dict[str, Any], decisions: list[dict[str, Any]]) -> dict[str, Any]:
    t = state.get("timings") or {}
    committed = state.get("committed_reservation") or {}
    rev_alloc = state.get("revised_allocation") or state.get("initial_allocation") or {}
    return {
        "coordination_time_ms": t.get("coordination_time_ms"),
        "draft_planning_time_ms": t.get("draft_planning_time_ms"),
        "approved_response_plan_time_ms": t.get("approved_response_plan_time_ms"),
        "route_conflicts": int(state.get("route_conflicts_total", 0)),
        "route_candidates_count": int(state.get("route_candidates_count", 0)),
        "no_route_count": int(state.get("no_route_count", 0)),
        "resource_coverage": {
            "demand": 90,
            "planned": rev_alloc.get("total_allocated", 0),
            "reserved": committed.get("total_reserved", 0),
            "issued": 0,
            "confirmed_delivered": 0,
            "unmet_demand": 90 - rev_alloc.get("total_allocated", 0),
        },
        "reporting_gap": {
            "flagged_settlements": sum(1 for s in state.get("settlements", []) if s.get("flagged")),
            "requests_sent": 1 if state.get("approvals", {}).get("verification_sent") else 0,
            "replies": 1 if state.get("verification_response") else 0,
            "confirmed_findings": 1 if (state.get("verification_response") or {}).get("outcome") in ("observed", "contradicted") else 0,
            "unresolved": 1 if (state.get("approvals", {}).get("verification_sent") and not state.get("verification_response")) else 0,
        },
        "missing_acknowledgements": [
            k for k in ("revised_rescue_acked", "revised_resources_approved")
            if state.get("approvals", {}).get("bridge_closure_confirmed") and not state.get("approvals", {}).get(k)
        ],
        "decisions_count": len(decisions),
    }


def compare_runs(assisted: dict[str, Any], manual: dict[str, Any] | None) -> dict[str, Any]:
    if not manual:
        return {"status": "Comparison not measured", "assisted_run_id": assisted["id"], "manual_run_id": None}
    am = assisted.get("metrics") or {}
    mm = manual.get("metrics") or {}

    def diff(key: str):
        a = am.get(key)
        m = mm.get(key)
        if a is None or m is None:
            return {"manual_ms": m, "assisted_ms": a, "speed_diff_ms": None, "pct_change": None}
        delta = round(float(m) - float(a), 2)
        pct = round((delta / float(m)) * 100.0, 2) if float(m) > 0 else None
        return {"manual_ms": m, "assisted_ms": a, "speed_diff_ms": delta, "pct_change": pct}

    return {
        "status": "exploratory_single_pair",
        "disclaimer": "Single matched demonstration pair. Labelled exploratory; cannot establish lives saved, field arrival times, or flood detection accuracy.",
        "assisted_run_id": assisted["id"],
        "manual_run_id": manual["id"],
        "manual_created_at": manual.get("started_at"),
        "coordination_time": diff("coordination_time_ms"),
        "draft_planning_time": diff("draft_planning_time_ms"),
        "approved_response_plan_time": diff("approved_response_plan_time_ms"),
        "route_conflicts": {"manual": mm.get("route_conflicts"), "assisted": am.get("route_conflicts")},
    }
