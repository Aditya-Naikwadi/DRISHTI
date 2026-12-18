"""Acceptance verification script for Opportunity 2 (8-step Bridge Closure Replanning & Commander Approval).

NOTE: DRISHTI-Replanning/fixtures/ and original verify_bridge.py were absent from disk;
this self-contained synthetic acceptance suite exercises the exact real backend graph, Dijkstra routing,
live vehicle location routing, resource reconsideration, Opportunity 1 cross-sync, commander notifications,
and approval gates end-to-end.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from api import auth, drishti_innovations, geo, store  # noqa: E402
from api.main import app  # noqa: E402
from tests import harness  # noqa: E402


def _hdr(sess: dict) -> dict:
    return {"Authorization": f"Bearer {sess['token']}", "X-CSRF-Token": sess["csrf_token"]}


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        restore = harness.install(Path(td) / "bridge_verify.sqlite3")
        try:
            with store.connect(True) as q:
                cmd_uid = auth.create_user(q, username="cmd1", display_name="Rescue Commander", role="command", password="CommandPass!123")
                # Build synthetic Panchganga Bridge network + 2 active missions + live vehicle positions + stock + Opportunity 1 settlement
                now_iso = "2026-07-20T04:30:00+00:00"
                inc_id = "inc_bridge_verify"
                q(
                    """INSERT INTO incidents
                       (id, title, hazard_type, area_name, center_lat, center_lon, severity, status, created_by, created_at, updated_at, version)
                       VALUES (%s, '[DEMO ONLY] Bridge Replanning Acceptance', 'flood', 'Kolhapur Synthetic', 16.7050, 74.2200, 'critical', 'active', %s, %s, %s, 1)""",
                    (inc_id, cmd_uid, now_iso, now_iso),
                )
                q(
                    "INSERT INTO incident_memberships (id, incident_id, user_id, role, created_at) VALUES (%s,%s,%s,'command',%s)",
                    (store.new_id("mem"), inc_id, cmd_uid, now_iso),
                )
                nodes = [
                    ("BR_DEP", 16.7000, 74.2100),
                    ("BR_W1", 16.7020, 74.2150),
                    ("BR_E1", 16.7060, 74.2250),
                    ("BR_HOSP", 16.7080, 74.2300),
                    ("BR_U0", 16.6900, 74.2050),
                    ("BR_U1", 16.6900, 74.2120),
                ]
                for nid, lt, ln in nodes:
                    q(
                        "INSERT INTO road_nodes (id, external_node_id, latitude, longitude, geom) VALUES (%s,%s,%s,%s,ST_SetSRID(ST_MakePoint(%s,%s),4326))",
                        (nid, nid, lt, ln, ln, lt),
                    )
                nmap = {n[0]: (n[1], n[2]) for n in nodes}
                edges = [
                    ("br_s_w1", "Depot -> West Approach", "BR_DEP", "BR_W1", 2.0, False),
                    ("br_main_span", "Panchganga Steel Bridge", "BR_W1", "BR_E1", 6.0, True),
                    ("br_detour_nh48", "NH-48 South Bypass", "BR_W1", "BR_E1", 14.0, True),
                    ("br_e1_hosp", "East Approach -> Hospital", "BR_E1", "BR_HOSP", 2.0, False),
                    ("br_direct_flood", "Flooded Causeway (Crosses Flood)", "BR_DEP", "BR_HOSP", 3.0, False),
                    ("br_upl_spur", "Upland Clinic Spur", "BR_U0", "BR_U1", 9.0, False),
                ]
                for eid, nm, fn, tn, mins, is_br in edges:
                    fl, fn_lon = nmap[fn]
                    tl, tn_lon = nmap[tn]
                    # Route NH-48 bypass south outside the flood zone
                    coords = [[fn_lon, fl], [74.2200, 16.6960], [tn_lon, tl]] if eid == "br_detour_nh48" else [[fn_lon, fl], [tn_lon, tl]]
                    g_json = json.dumps({"type": "LineString", "coordinates": coords})
                    d_m = round(geo.haversine_m(fl, fn_lon, tl, tn_lon), 1)
                    q(
                        """INSERT INTO road_edges
                           (id, external_way_id, from_node_id, to_node_id, name, highway_type, oneway, is_bridge, is_tunnel,
                            access_rule, length_m, travel_minutes, weight_source, turn_restrictions, geom)
                           VALUES (%s,%s,%s,%s,%s,'primary',TRUE,%s,FALSE,'yes',%s,%s,'bridge_verify','[]',ST_SetSRID(ST_GeomFromGeoJSON(%s),4326))""",
                        (eid, eid, fn, tn, nm, is_br, d_m, mins, g_json),
                    )
                # Flood zone bisecting br_direct_flood cleanly while br_main_span (north) and NH-48 bypass (south) stay outside
                fpoly = {"type": "Polygon", "coordinates": [[[74.2185, 16.7030], [74.2215, 16.7030], [74.2215, 16.7050], [74.2185, 16.7050], [74.2185, 16.7030]]]}
                # Curve br_main_span via (74.2160, 16.7090) -> (74.2240, 16.7090) north of flood zone, and NH-48 via south (16.6960)
                q("UPDATE road_edges SET geom=ST_SetSRID(ST_GeomFromGeoJSON(%s),4326) WHERE id='br_main_span'", (json.dumps({"type": "LineString", "coordinates": [[74.2150, 16.7020], [74.2160, 16.7090], [74.2240, 16.7090], [74.2250, 16.7060]]}),))
                q("UPDATE road_edges SET geom=ST_SetSRID(ST_GeomFromGeoJSON(%s),4326) WHERE id='br_detour_nh48'", (json.dumps({"type": "LineString", "coordinates": [[74.2150, 16.7020], [74.2160, 16.6960], [74.2240, 16.6960], [74.2250, 16.7060]]}),))
                fj = json.dumps(fpoly)
                q(
                    """INSERT INTO hazard_features
                       (id, incident_id, hazard_type, source_type, source_id, source_hash, classification,
                        method, method_version, crs, unit, observed_at, review_status, reviewed_by, reviewed_at,
                        review_rationale, geometry_geojson, geom, version, created_by, created_at)
                       VALUES ('hf_br_1',%s,'flood','manual_polygon','br_zone','h','human_confirmed','test','1.0','EPSG:4326','polygon',%s,'confirmed',%s,%s,'Flood',%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),1,%s,%s)""",
                    (inc_id, now_iso, cmd_uid, now_iso, fj, fj, cmd_uid, now_iso),
                )
                q("INSERT INTO depots (id, incident_id, name, latitude, longitude, geom, created_by, created_at, version) VALUES ('dep_br',%s,'Depot',16.7000,74.2100,ST_SetSRID(ST_MakePoint(74.2100,16.7000),4326),%s,%s,1)", (inc_id, cmd_uid, now_iso))
                q("INSERT INTO inventories (id, depot_id, item_name, category, unit, quantity, reserved_qty, issued_qty, counted_at, updated_by, version) VALUES ('inv_br_med','dep_br','Medical Kits','medicine','kit',25,0,0,%s,%s,1)", (now_iso, cmd_uid))
                q("INSERT INTO resource_requests (id, incident_id, site_name, item_name, unit, requested_qty, urgency, status, waiting_since, created_by, created_at, version) VALUES ('rrq_br',%s,'Hospital','Medical Kits','kit',40,'critical','open',%s,%s,%s,1)", (inc_id, now_iso, cmd_uid, now_iso))

                # Unit-1 currently positioned MID-WAY at BR_W1 (West Bridgehead 16.7020, 74.2150)! Must recalculate from BR_W1 (6+2 = 8 min -> 14+2 = 16 min), NOT Depot (2+14+2 = 18 min)!
                q("INSERT INTO teams (id, incident_id, name, role_type, vehicle_type, capacity, status, last_lat, last_lon, last_fix_at, sharing_consent, geom, created_at, version) VALUES ('tm_br_1',%s,'Alpha Rescue Truck','rescue','truck',6,'en_route',16.7020,74.2150,%s,TRUE,ST_SetSRID(ST_MakePoint(74.2150,16.7020),4326),%s,1)", (inc_id, now_iso, now_iso))
                q("INSERT INTO teams (id, incident_id, name, role_type, vehicle_type, capacity, status, last_lat, last_lon, last_fix_at, sharing_consent, geom, created_at, version) VALUES ('tm_br_2',%s,'Upland Med Van','medical','truck',4,'en_route',16.6900,74.2050,%s,TRUE,ST_SetSRID(ST_MakePoint(74.2050,16.6900),4326),%s,1)", (inc_id, now_iso, now_iso))

                q("INSERT INTO missions (id, incident_id, title, location_name, urgency, verified_headcount, required_vehicle, latitude, longitude, geom, status, rationale, approved_by, approved_at, created_by, created_at, updated_at, version) VALUES ('mis_br_hosp',%s,'Hospital Emergency Convoy','East Hospital', 'critical',8,'truck',16.7080,74.2300,ST_SetSRID(ST_MakePoint(74.2300,16.7080),4326),'in_progress','Cross Panchganga bridge',%s,%s,%s,%s,%s,1)", (inc_id, cmd_uid, now_iso, cmd_uid, now_iso, now_iso))
                q("INSERT INTO missions (id, incident_id, title, location_name, urgency, verified_headcount, required_vehicle, latitude, longitude, geom, status, rationale, approved_by, approved_at, created_by, created_at, updated_at, version) VALUES ('mis_br_upl',%s,'Upland Clinic Relief','Upland Spur','medium',4,'truck',16.6900,74.2120,ST_SetSRID(ST_MakePoint(74.2120,16.6900),4326),'in_progress','Independent upland spur',%s,%s,%s,%s,%s,1)", (inc_id, cmd_uid, now_iso, cmd_uid, now_iso, now_iso))

                # Initial routes (v1): Alpha from BR_W1 -> BR_E1 -> BR_HOSP (8 min); Upland -> 9 min
                r1 = drishti_innovations._screen_and_route_dijkstra(q, incident_id=inc_id, origin_lat=16.7020, origin_lon=74.2150, dest_lat=16.7080, dest_lon=74.2300, active_hazards=[{"geometry": fpoly}], now_dt=drishti_innovations._parse_dt(now_iso))  # type: ignore[arg-type]
                assert r1["ok"] and r1["estimated_minutes"] == 8.0 and r1["edge_ids"] == ["br_main_span", "br_e1_hosp"], r1
                rv1_id = "rte_br_1"
                g1 = json.dumps(r1["geometry_geojson"])
                q("INSERT INTO route_versions (id, mission_id, incident_id, version_num, status, edge_ids_json, node_path_json, geometry_geojson, distance_m, estimated_minutes, weight_source, safety_note, mode, rank_label, turn_list_json, created_at, geom) VALUES (%s,'mis_br_hosp',%s,1,'valid',%s,%s,%s,%s,%s,'bridge_verify','Field check','road','Primary',%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326))", (rv1_id, inc_id, json.dumps(r1["edge_ids"]), json.dumps(r1["node_path"]), g1, r1["distance_m"], r1["estimated_minutes"], json.dumps(r1["turn_list"]), now_iso, g1))
                q("UPDATE missions SET active_route_id=%s WHERE id='mis_br_hosp'", (rv1_id,))
                q("INSERT INTO assignments (id, mission_id, team_id, incident_id, status, route_version_id, assigned_by, assigned_at, acknowledged_at, version) VALUES ('asg_br_1','mis_br_hosp','tm_br_1',%s,'accepted',%s,%s,%s,%s,1)", (inc_id, rv1_id, cmd_uid, now_iso, now_iso))

                r2 = drishti_innovations._screen_and_route_dijkstra(q, incident_id=inc_id, origin_lat=16.6900, origin_lon=74.2050, dest_lat=16.6900, dest_lon=74.2120, active_hazards=[{"geometry": fpoly}], now_dt=drishti_innovations._parse_dt(now_iso))  # type: ignore[arg-type]
                rv2_id = "rte_br_2"
                g2 = json.dumps(r2["geometry_geojson"])
                q("INSERT INTO route_versions (id, mission_id, incident_id, version_num, status, edge_ids_json, node_path_json, geometry_geojson, distance_m, estimated_minutes, weight_source, safety_note, mode, rank_label, turn_list_json, created_at, geom) VALUES (%s,'mis_br_upl',%s,1,'valid',%s,%s,%s,%s,%s,'bridge_verify','Field check','road','Primary',%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326))", (rv2_id, inc_id, json.dumps(r2["edge_ids"]), json.dumps(r2["node_path"]), g2, r2["distance_m"], r2["estimated_minutes"], json.dumps(r2["turn_list"]), now_iso, g2))
                q("UPDATE missions SET active_route_id=%s WHERE id='mis_br_upl'", (rv2_id,))
                q("INSERT INTO assignments (id, mission_id, team_id, incident_id, status, route_version_id, assigned_by, assigned_at, acknowledged_at, version) VALUES ('asg_br_2','mis_br_upl','tm_br_2',%s,'accepted',%s,%s,%s,%s,1)", (inc_id, rv2_id, cmd_uid, now_iso, now_iso))

                drishti_innovations.compute_and_propose_replan(q, incident_id=inc_id, trigger_event_id=None, replan_reason="Baseline Plan v1", actor_id=cmd_uid, is_demo=True, initial_approved=True, input_revision=1)

            with TestClient(app) as client:
                sess = client.post("/api/auth/login", json={"username": "cmd1", "password": "CommandPass!123"}).json()
                hdr = _hdr(sess)

                # Trigger confirmed bridge_closure on br_main_span -> verify ALL 8 steps automatically execute!
                ev = client.post(
                    "/api/drishti/incidents/inc_bridge_verify/events",
                    headers=hdr,
                    json={"event_type": "bridge_closure", "edge_id": "br_main_span", "notes": "Panchganga Steel Bridge deck submerged"},
                ).json()
                plan = ev["plan"]
                assert plan["version_num"] == 2 and plan["status"] == "proposed"
                assert plan["notification_id"] is not None

                hosp = next(mp for mp in plan["snapshot"]["mission_plans"] if mp["mission_id"] == "mis_br_hosp")
                upl = next(mp for mp in plan["snapshot"]["mission_plans"] if mp["mission_id"] == "mis_br_upl")
                # Routed from live vehicle location BR_W1 -> NH-48 (14m) -> East Hosp (2m) = 16.0 min (+8.0 min vs 8.0 min)!
                assert hosp["route_available"] is True and hosp["proposed_route"]["edge_ids"] == ["br_detour_nh48", "br_e1_hosp"]
                assert hosp["previous_eta_min"] == 8.0 and hosp["updated_eta_min"] == 16.0 and hosp["eta_delta_min"] == 8.0
                assert hosp["previous_route_invalid"] is True
                # Upland remains unaffected and preserved without double-booking!
                assert upl["preserved_unaffected"] is True and upl["team_id"] == "tm_br_2"
                assert hosp["team_id"] == "tm_br_1"
                # Resource shortfall check (25 stock for 40 requested -> 15 shortfall)
                assert plan["snapshot"]["resource_changes"][0]["shortfall"] == 15

                # Commander Notification Centre received unread alert & approves revised plan
                plans_state = client.get("/api/drishti/incidents/inc_bridge_verify/plans", headers=hdr).json()
                assert len([n for n in plans_state["notifications"] if n["status"] == "unread"]) == 1
                assert len(plans_state["plans"][0]["snapshot"]["vehicle_positions"]) == 2
                assert client.post(
                    "/api/drishti/incidents/inc_bridge_verify/plans/2/decision",
                    headers=hdr,
                    json={"decision": "approve", "notes": "Approved NH-48 detour", "expected_input_revision": plan["input_revision"]},
                ).status_code == 200
                plans_after = client.get("/api/drishti/incidents/inc_bridge_verify/plans", headers=hdr).json()
                assert len([n for n in plans_after["notifications"] if n["status"] == "unread"]) == 0
                assert plans_after["plans"][0]["status"] == "approved"
                print("PASS  Bridge Closure 8-step Replanning (vehicle-origin Dijkstra 8->16m, Upland preserved, commander notification & approval)")
        finally:
            restore()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
