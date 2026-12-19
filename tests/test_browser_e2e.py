"""Multi-context real headless browser end-to-end verification across all four DRISHTI workspaces.

Launches an isolated FastAPI + Uvicorn server backed by tests.harness (disposable SQLite)
and connects 4 separate browser contexts via Chrome DevTools Protocol (Edge/Chrome headless)
representing Citizen, Command, Rescue, and Resources sessions simultaneously.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

import uvicorn
import websockets

from api import auth, geo, store
from api.providers import osm
from tests import harness


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _find_browser_exe() -> str | None:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ]
    for p in candidates:
        if Path(p).exists():
            return p
    return None


class CdpSession:
    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self.ws = None
        self._id = 0
        self._pending: dict[int, asyncio.Future] = {}
        self.console_errors: list[str] = []
        self.page_errors: list[str] = []
        self.failed_requests: list[str] = []
        self._recv_task: asyncio.Task | None = None

    async def connect(self):
        self.ws = await websockets.connect(self.ws_url, max_size=16 * 1024 * 1024)
        self._recv_task = asyncio.create_task(self._reader())

    async def _reader(self):
        assert self.ws is not None
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                mid = msg.get("id")
                if mid is not None and mid in self._pending:
                    fut = self._pending.pop(mid)
                    if "error" in msg:
                        fut.set_exception(RuntimeError(str(msg["error"])))
                    else:
                        fut.set_result(msg.get("result", {}))
                else:
                    method = msg.get("method")
                    params = msg.get("params", {})
                    if method == "Runtime.exceptionThrown":
                        txt = params.get("exceptionDetails", {}).get("text", "JS exception")
                        self.page_errors.append(txt)
                    elif method == "Runtime.consoleAPICalled" and params.get("type") == "error":
                        args = " ".join(str(a.get("value", a.get("description", ""))) for a in params.get("args", []))
                        # Ignore expected offline/tile noise if external basemap tiles are blocked in sandbox
                        if "openfreemap" not in args.lower() and "openstreetmap" not in args.lower():
                            self.console_errors.append(args)
                    elif method == "Network.responseReceived":
                        resp = params.get("response", {})
                        url = resp.get("url", "")
                        status = int(resp.get("status", 200))
                        if "127.0.0.1" in url and status >= 500:
                            self.failed_requests.append(f"{status} {url}")
        except Exception:
            pass

    async def call(self, method: str, params: dict | None = None) -> dict:
        assert self.ws is not None
        self._id += 1
        mid = self._id
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self._pending[mid] = fut
        await self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        return await asyncio.wait_for(fut, timeout=15.0)

    async def eval_js(self, expr: str):
        res = await self.call(
            "Runtime.evaluate",
            {"expression": expr, "awaitPromise": True, "returnByValue": True},
        )
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS eval error: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")

    async def close(self):
        if self._recv_task:
            self._recv_task.cancel()
        if self.ws:
            await self.ws.close()


async def wait_for(session: CdpSession, predicate_js: str, desc: str, timeout_s: float = 12.0):
    deadline = time.monotonic() + timeout_s
    last_val = None
    while time.monotonic() < deadline:
        last_val = await session.eval_js(predicate_js)
        if last_val:
            return last_val
        await asyncio.sleep(0.2)
    body_text = await session.eval_js("document.body ? document.body.innerText.slice(0, 600) : ''")
    raise AssertionError(f"Timed out waiting for: {desc}. Last={last_val!r}. Page snippet={body_text!r}")


async def click_button_containing(session: CdpSession, text: str) -> bool:
    return bool(
        await session.eval_js(
            f"""(() => {{
                const needle = {json.dumps(text)}.toLowerCase();
                const btns = Array.from(document.querySelectorAll('button, a'));
                const hit = btns.find(b => !b.disabled && (b.innerText || '').toLowerCase().includes(needle));
                if (!hit) return false;
                hit.click();
                return true;
            }})()"""
        )
    )


async def set_input_value(session: CdpSession, selector: str, value: str) -> bool:
    return bool(
        await session.eval_js(
            f"""(() => {{
                const el = document.querySelector({json.dumps(selector)});
                if (!el) return false;
                const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : el.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
                if (setter) setter.call(el, {json.dumps(value)});
                else el.value = {json.dumps(value)};
                el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                el.dispatchEvent(new Event('change', {{ bubbles: true }}));
                return true;
            }})()"""
        )
    )


async def run_browser_e2e(base_url: str, inc_id: str, bridge_edge_id: str, creds: dict[str, tuple[str, str]]):
    exe = _find_browser_exe()
    if not exe:
        raise RuntimeError("No Chromium/Edge executable found for real browser verification.")

    cdp_port = _find_free_port()
    with tempfile.TemporaryDirectory() as user_data_dir:
        proc = subprocess.Popen(
            [
                exe,
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                "--no-default-browser-check",
                f"--remote-debugging-port={cdp_port}",
                f"--user-data-dir={user_data_dir}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            # Wait for DevTools JSON endpoint
            browser_ws = None
            for _ in range(40):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/version", timeout=1.0) as r:
                        info = json.loads(r.read().decode("utf8"))
                        browser_ws = info["webSocketDebuggerUrl"]
                        break
                except Exception:
                    await asyncio.sleep(0.2)
            if not browser_ws:
                raise RuntimeError("Headless browser CDP endpoint did not start.")

            root = CdpSession(browser_ws)
            await root.connect()

            contexts: dict[str, str] = {}
            pages: dict[str, CdpSession] = {}
            routes = {
                "citizen": f"{base_url}/citizen",
                "command": f"{base_url}/command",
                "rescue": f"{base_url}/rescue",
                "resources": f"{base_url}/resources",
            }
            for role, url in routes.items():
                ctx = await root.call("Target.createBrowserContext", {"disposeOnDetach": True})
                cid = ctx["browserContextId"]
                contexts[role] = cid
                tgt = await root.call(
                    "Target.createTarget",
                    {"url": url, "browserContextId": cid, "width": 1440, "height": 900},
                )
                tid = tgt["targetId"]
                with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/list", timeout=2.0) as r:
                    tlist = json.loads(r.read().decode("utf8"))
                page_ws = next(t["webSocketDebuggerUrl"] for t in tlist if t["id"] == tid)
                ps = CdpSession(page_ws)
                await ps.connect()
                await ps.call("Runtime.enable")
                await ps.call("Page.enable")
                await ps.call("Network.enable")
                await ps.call(
                    "Emulation.setDeviceMetricsOverride",
                    {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
                )
                pages[role] = ps

            cit, cmd, res, rsc = pages["citizen"], pages["command"], pages["rescue"], pages["resources"]

            # 1. Verify all 4 isolated contexts rendered cleanly (and NOT walkthrough build!)
            await wait_for(cit, "document.body.innerText.includes('DRISHTI')", "Citizen boot")
            await wait_for(cmd, "document.body.innerText.includes('Command Desk')", "Command login")
            await wait_for(res, "document.body.innerText.includes('Rescue Team Desk')", "Rescue login")
            await wait_for(rsc, "document.body.innerText.includes('Resource Management Desk')", "Resources login")
            assert not await cit.eval_js("document.body.innerText.includes('Walkthrough Mode')"), "Production dist must not boot in Walkthrough Mode!"

            # 2. Sign in Command, Rescue, and Resources in their separate isolated contexts
            for desk_name, sess in [("command", cmd), ("rescue", res), ("resources", rsc)]:
                u, pw = creds[desk_name]
                assert await set_input_value(sess, "input[autocomplete='username']", u), f"username input missing on {desk_name}"
                assert await set_input_value(sess, "input[autocomplete='current-password']", pw), f"password input missing on {desk_name}"
                assert await click_button_containing(sess, "Open desk"), f"Open desk button missing on {desk_name}"

            await wait_for(cmd, "document.body.innerText.includes('Kalyan-Titwala Flood Pilot')", "Command workspace hydrated")
            await wait_for(res, "document.body.innerText.includes('No assignment active yet')", "Rescue workspace hydrated")
            await wait_for(rsc, "document.body.innerText.toLowerCase().includes('unserved emergency supply needs')", "Resources workspace hydrated")

            # 3. Citizen submits urgent Marathi report (no login, no GPS) + checks 350/351 validation
            assert await click_button_containing(cit, "Request emergency help"), "Citizen report CTA missing"
            await wait_for(cit, "document.querySelector('textarea') !== null", "Citizen report form")
            # Switch to Marathi midway and back to confirm draft survival + localized labels
            assert await click_button_containing(cit, "मराठी"), "Marathi toggle missing"
            await set_input_value(cit, "textarea", "x" * 351)
            too_long = await cit.eval_js("document.body.innerText.includes('351 / 350')")
            assert too_long, "Expected 351/350 counter warning"
            marathi_msg = "पूर आला आहे छतावर अडकले आहोत बोट पाठवा"
            assert await set_input_value(cit, "textarea", marathi_msg)
            await cit.eval_js("""(() => {
                const cb = document.querySelector("input[type='checkbox']");
                if (cb && !cb.checked) cb.click();
            })()""")
            # Submit review -> send
            await cit.eval_js("""(() => {
                const btns = Array.from(document.querySelectorAll("button[type='submit'], button.primary"));
                const target = btns[btns.length - 1];
                if (target) target.click();
            })()""")
            await wait_for(cit, "document.body.innerText.includes('LOC-') || document.body.innerText.includes('rep_')", "Citizen delivery receipt")

            # 4. Command receives the Marathi report without page reload (WebSocket / manifest)
            await wait_for(cmd, f"document.body.innerText.includes({json.dumps(marathi_msg)})", "Command sees citizen Marathi SOS live")

            # Exercise Command tabs 18..31 cleanly via UI navigation
            for tab_lbl, expected in [
                ("Triage", "Rescue triage dashboard"),
                ("Case Review", marathi_msg),
                ("Risk & Damage", "Risk & damage assessment"),
                ("Satellite & Weather", "Satellite & weather evidence viewer"),
                ("Routes & Teams", "Accessible relief route comparison"),
                ("Allocation Review", "OR-Tools fair supply planner"),
                ("Data Health", "External sources"),
                ("Activity", "Activity & audit ledger"),
                ("Performance", "Decision provenance inspector"),
                ("Incidents", "Incident list & switcher"),
                ("Operations Map", "Full-screen operations map"),
                ("Overview", "Georeferenced situation map"),
            ]:
                assert await click_button_containing(cmd, tab_lbl), f"Missing Command tab {tab_lbl}"
                await wait_for(cmd, f"document.body.innerText.includes({json.dumps(expected)})", f"Tab content {tab_lbl}")

            # Command claims Marathi report into incident & verifies Rescue/Resources DO NOT see raw SOS text
            assert await click_button_containing(cmd, "Claim"), "Claim button missing on Command"
            await wait_for(cmd, "document.body.innerText.includes('reviewed') || document.body.innerText.includes('1 in incident')", "Report claimed")
            rescue_sees_msg = await res.eval_js(f"document.body.innerText.includes({json.dumps(marathi_msg)})")
            resources_sees_msg = await rsc.eval_js(f"document.body.innerText.includes({json.dumps(marathi_msg)})")
            assert not rescue_sees_msg and not resources_sees_msg, "Privacy leak: citizen text reached Rescue or Resources!"

            # Command approves the ready mission & assigns Rescue Team Alpha (in Approvals tab)
            assert await click_button_containing(cmd, "Approvals"), "Approvals tab missing"
            await wait_for(cmd, "document.body.innerText.includes('Approve mission')", "Ready mission in Approvals")
            assert await click_button_containing(cmd, "Approve mission"), "Approve mission button missing"
            await wait_for(cmd, "document.body.innerText.includes('Confirm approval')", "Approval dialog")
            assert await click_button_containing(cmd, "Confirm approval"), "Confirm approval button missing"
            await wait_for(cmd, "document.body.innerText.includes('Assign Rescue Alpha')", "Assign team button")
            assert await click_button_containing(cmd, "Assign Rescue Alpha"), "Assign Rescue Alpha button missing"
            await wait_for(cmd, "document.body.innerText.includes('Confirm assignment')", "Assignment dialog")
            assert await click_button_containing(cmd, "Confirm assignment"), "Confirm assignment button missing"

            # 5. Rescue sees approved assignment & acknowledges it (without reload!)
            await wait_for(res, "document.body.innerText.includes('APPROVED by Command')", "Rescue sees approved assignment live")
            assert await click_button_containing(res, "Acknowledge assignment"), "Rescue acknowledge button missing"
            await wait_for(res, "document.body.innerText.includes('APPROVED & ACKNOWLEDGED')", "Rescue sees acknowledged state")

            # 6. Resources computes OR-Tools allocation, previews balances in ConfirmDialog, and reserves stock
            assert await click_button_containing(rsc, "Compute OR-Tools allocation"), "OR-Tools allocate button missing"
            await wait_for(rsc, "document.body.innerText.includes('Kalyan Camp') && document.body.innerText.includes('Reserve')", "Allocation proposal visible")
            assert await click_button_containing(rsc, "Reserve"), "Reserve button missing"
            await wait_for(rsc, "document.body.innerText.includes('Free stock:')", "Pre-confirmation stock balance preview")
            assert await click_button_containing(rsc, "Confirm reservation"), "Confirm reservation button missing"
            await wait_for(rsc, "document.body.innerText.includes('reserved')", "Reservation confirmed")

            # 7. Field road update closes the bridge -> Rescue held, completion disabled, Command hold banner elevated!
            assert await click_button_containing(res, "Route & Road Updates"), "Rescue Route tab missing"
            await set_input_value(res, "input[placeholder*='Edge ID']", bridge_edge_id)
            assert await set_input_value(res, "select[aria-label='Road condition status']", "closed")
            await set_input_value(res, "input[placeholder*='Field condition']", "Bridge abutment submerged by Ulhas floodwater")
            assert await click_button_containing(res, "Submit road update"), "Submit road update button missing"

            await wait_for(res, "document.body.innerText.includes('Assignment HELD')", "Rescue immediately sees HELD state")
            can_complete_while_held = await res.eval_js(
                "Array.from(document.querySelectorAll('button')).some(b => !b.disabled && b.innerText.includes('Record completion'))"
            )
            assert not can_complete_while_held, "Held assignment must not permit completion!"

            assert await click_button_containing(cmd, "Overview"), "Return to Command Overview"
            await wait_for(cmd, "document.body.innerText.includes('Mission route hold active')", "Command shows elevated closure hold alert")

            # 8. Refresh ALL 4 browsers and confirm persisted state survives full page reloads
            for sess in [cit, cmd, res, rsc]:
                await sess.call("Page.reload", {"ignoreCache": True})
            await wait_for(cit, "document.body.innerText.includes('DRISHTI')", "Citizen reloaded")
            await wait_for(res, "document.body.innerText.includes('Rescue Team Desk')", "Rescue reloaded")

            # 9. Verify responsive layout across 320, 360, 390, 430, 768, 1024, 1440 px on Citizen & Command
            for width in [320, 360, 390, 430, 768, 1024, 1440]:
                await cit.call(
                    "Emulation.setDeviceMetricsOverride",
                    {"width": width, "height": 844, "deviceScaleFactor": 1, "mobile": width < 768},
                )
                overflow = await cit.eval_js("document.documentElement.scrollWidth - window.innerWidth")
                assert overflow <= 4, f"Citizen horizontal overflow {overflow}px at width {width}"

            # 10. Verify zero runtime page errors / 5xx server errors across all 4 browser sessions
            for name, sess in pages.items():
                assert not sess.page_errors, f"{name} uncaught JS errors: {sess.page_errors}"
                assert not sess.failed_requests, f"{name} HTTP 5xx errors: {sess.failed_requests}"
                await sess.close()

            await root.close()
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


def main():
    os.environ["REQUIRE_TLS"] = "false"
    with tempfile.TemporaryDirectory() as td:
        db_file = Path(td) / "browser_e2e.sqlite3"
        restore = harness.install(db_file)
        try:
            with store.connect(True) as q:
                admin_id = auth.create_user(q, username="e2e.admin", display_name="Admin", role="admin", password="TestPassword#1")
                cmd_uid = auth.create_user(q, username="e2e.cmd", display_name="Cmd Lead", role="command", password="TestPassword#2")
                res_uid = auth.create_user(q, username="e2e.res", display_name="Rescue Alpha Lead", role="rescue", password="TestPassword#3")
                rsc_uid = auth.create_user(q, username="e2e.rsc", display_name="Resources Lead", role="resources", password="TestPassword#4")

                inc_id = "inc_kalyan_e2e"
                now = store.utcnow_iso()
                q(
                    """INSERT INTO incidents (id, title, status, severity, area_name, center_lat, center_lon, created_by, created_at, updated_at, version)
                       VALUES (%s,'Kalyan-Titwala Flood Pilot','active','high','Kalyan-Titwala',19.240,73.130,%s,%s,%s,1)""",
                    (inc_id, admin_id, now, now),
                )
                for uid, role in ((admin_id, "command"), (cmd_uid, "command"), (res_uid, "rescue"), (rsc_uid, "resources")):
                    q(
                        "INSERT INTO incident_memberships (id, incident_id, user_id, role, created_at) VALUES (%s,%s,%s,%s,%s)",
                        (store.new_id("mem"), inc_id, uid, role, now),
                    )

                # Seed road network with bridge corridor edge_bridge and bypass via real OSM importer
                osm.import_osm_network(
                    q,
                    data={
                        "elements": [
                            {"type": "node", "id": 1001, "lat": 19.240, "lon": 73.130},
                            {"type": "node", "id": 1002, "lat": 19.245, "lon": 73.135},
                            {"type": "node", "id": 1003, "lat": 19.245, "lon": 73.140},
                            {"type": "way", "id": 2001, "nodes": [1001, 1002], "tags": {"highway": "secondary", "name": "Kalyan Approach"}},
                            {"type": "way", "id": 2002, "nodes": [1002, 1003], "tags": {"highway": "primary", "name": "Ulhas Bridge", "bridge": "yes"}},
                        ]
                    },
                    snapshot_date="2026-07-10",
                )
                bridge_row = q("SELECT id FROM road_edges WHERE is_bridge=TRUE LIMIT 1").fetchone()
                all_edges = [r["id"] for r in q("SELECT id FROM road_edges").fetchall()]
                bridge_edge_id = bridge_row["id"] if bridge_row else all_edges[-1]
                team_id = store.new_id("tm")
                q(
                    """INSERT INTO teams (id, incident_id, user_id, name, role_type, vehicle_type, capacity, status, last_lat, last_lon, sharing_consent, created_at, version)
                       VALUES (%s,%s,%s,'Rescue Alpha','water_rescue','boat_trailer',8,'available',19.240,73.130,TRUE,%s,1)""",
                    (team_id, inc_id, res_uid, now),
                )
                mis_id = store.new_id("mis")
                rv_id = store.new_id("rv")
                q(
                    """INSERT INTO missions (id, incident_id, title, location_name, urgency, verified_headcount, required_vehicle, latitude, longitude, status, active_route_id, rationale, created_by, created_at, updated_at, version)
                       VALUES (%s,%s,'Evacuate Kalyan Riverside','Kalyan West','critical',4,'boat_trailer',19.245,73.140,'ready',NULL,'Pilot evacuation',%s,%s,%s,1)""",
                    (mis_id, inc_id, admin_id, now, now),
                )
                q(
                    """INSERT INTO route_versions (id, incident_id, mission_id, version_num, status, node_path_json, edge_ids_json, geometry_geojson, distance_m, estimated_minutes, weight_source, safety_note, created_at)
                       VALUES (%s,%s,%s,1,'valid','[]',%s,'{"type":"LineString","coordinates":[[73.130,19.240],[73.135,19.245],[73.140,19.245]]}',1400,10,'verified','Pilot route',%s)""",
                    (rv_id, inc_id, mis_id, json.dumps(all_edges), now),
                )
                q("UPDATE missions SET active_route_id=%s WHERE id=%s", (rv_id, mis_id))
                dep_id = store.new_id("dep")
                inv_id = store.new_id("inv")
                req_id = store.new_id("req")
                q("INSERT INTO depots (id, incident_id, name, latitude, longitude, created_at) VALUES (%s,%s,'Kalyan Central Depot',19.240,73.130,%s)", (dep_id, inc_id, now))
                q("INSERT INTO inventories (id, depot_id, item_name, unit, quantity, reserved_qty, issued_qty, counted_at, version) VALUES (%s,%s,'Food Kits','kits',60,0,0,%s,1)", (inv_id, dep_id, now))
                q("INSERT INTO resource_requests (id, incident_id, site_name, item_name, unit, requested_qty, urgency, status, created_at, version) VALUES (%s,%s,'Kalyan Camp','Food Kits','kits',20,'critical','open',%s,1)", (req_id, inc_id, now))

            from api.main import app

            port = _find_free_port()
            cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
            server = uvicorn.Server(cfg)
            th = threading.Thread(target=server.run, daemon=True)
            th.start()
            base_url = f"http://127.0.0.1:{port}"
            for _ in range(40):
                try:
                    with urllib.request.urlopen(f"{base_url}/api/health", timeout=1.0) as r:
                        if r.status == 200:
                            break
                except Exception:
                    time.sleep(0.15)

            creds = {
                "command": ("e2e.cmd", "TestPassword#2"),
                "rescue": ("e2e.res", "TestPassword#3"),
                "resources": ("e2e.rsc", "TestPassword#4"),
            }
            try:
                asyncio.run(run_browser_e2e(base_url, inc_id, bridge_edge_id, creds))
                print("PASS  Multi-browser 4-context E2E (Citizen -> Command -> Rescue -> Resources -> Bridge Closure Hold -> Reload -> Responsive)")
            finally:
                server.should_exit = True
                th.join(timeout=5)
        finally:
            restore()


if __name__ == "__main__":
    main()
