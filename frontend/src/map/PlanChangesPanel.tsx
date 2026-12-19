import { useCallback, useMemo, useEffect, useState } from "react";
import { ApiError, api, formatIST } from "../client";
import { ConfirmDialog } from "../shared";
import { MapView } from "./MapView";
import { isValidWgs84Pair, type LayerId } from "./layerRegistry";
import type { ConnectionHealth } from "../syncStore";

type RouteSummary = {
  edge_ids: string[];
  node_path?: string[];
  distance_m: number;
  estimated_minutes: number | null;
  geometry_geojson: GeoJSON.Geometry;
  turn_list: string[];
};

type MissionPlanItem = {
  mission_id: string;
  title: string;
  location_name: string;
  urgency: string;
  status: string;
  preserved_unaffected: boolean;
  preservation_note: string;
  previous_route_invalid?: boolean;
  team_id: string | null;
  team_name: string;
  previous_team_name: string | null;
  route_available: boolean;
  route_status: string;
  route_reason?: string | null;
  previous_route: RouteSummary | null;
  proposed_route: RouteSummary | null;
  previous_eta_min: number | null;
  updated_eta_min: number | null;
  eta_delta_min?: number | null;
};

type VehiclePos = {
  team_id: string;
  name: string;
  latitude: number;
  longitude: number;
  status: string;
};

type CommanderNotification = {
  id: string;
  plan_id: string | null;
  plan_version: number | null;
  severity: "critical" | "high" | "medium" | "info";
  title: string;
  message: string;
  affected_missions: string[];
  status: "unread" | "acknowledged" | "resolved";
  created_at: string;
  acknowledged_at?: string | null;
};

type RescuePlanVersion = {
  id: string;
  incident_id: string;
  version_num: number;
  input_revision: number;
  status: "proposed" | "approved" | "rejected" | "superseded";
  replan_reason: string;
  previous_version_num: number | null;
  snapshot: {
    mission_plans: MissionPlanItem[];
    blocked_edges: Array<{ edge_id: string; name: string; is_bridge?: boolean; status: string; notes?: string | null }>;
    resource_changes: Array<{ item_name: string; unit: string; previous_free_stock: number; free_stock: number; allocated?: number; demand: number; shortfall: number; changed: boolean }>;
    team_availability: Array<{ id: string; name: string; vehicle_type: string; status: string; assigned_in_plan: boolean }>;
    vehicle_positions?: VehiclePos[];
    overlooked_summary?: Record<string, number> | null;
  };
  diff_summary: {
    input_revision?: number;
    blocked_edge_count: number;
    missions_recomputed: number;
    missions_preserved: number;
    no_route_count: number;
  };
  approved_by?: string | null;
  approved_at?: string | null;
  decision_notes?: string | null;
  is_demo: boolean;
  created_at: string;
};

type PlansPayload = {
  incident_id: string;
  input_revision: number;
  controlled_now_utc?: string | null;
  exposure_started_utc?: string | null;
  plans: RescuePlanVersion[];
  timeline: Array<{ id: string; event_type: string; sub_event_type?: string | null; triggered_replan_version?: number | null; payload: Record<string, unknown>; created_at: string }>;
  hazards: Array<{ id: string; observed_at: string; geometry: GeoJSON.Geometry }>;
  roads?: Array<{ id: string; name: string; is_bridge?: boolean; geometry: GeoJSON.Geometry }>;
  notifications?: CommanderNotification[];
};

function LocalMissionMapSvg({
  roads,
  hazards,
  activePlan,
}: {
  roads: Array<{ id: string; name: string; is_bridge?: boolean; geometry: GeoJSON.Geometry }>;
  hazards: Array<{ id: string; geometry: GeoJSON.Geometry }>;
  activePlan: RescuePlanVersion | null;
}) {
  const allPts: Array<[number, number]> = [];
  for (const r of roads) {
    if (r.geometry.type === "LineString") {
      for (const p of r.geometry.coordinates) allPts.push([p[0], p[1]]);
    }
  }
  for (const h of hazards) {
    if (h.geometry.type === "Polygon") {
      for (const p of h.geometry.coordinates[0] || []) allPts.push([p[0], p[1]]);
    }
  }
  for (const vp of activePlan?.snapshot.vehicle_positions || []) {
    allPts.push([vp.longitude, vp.latitude]);
  }
  const minX = allPts.length ? Math.min(...allPts.map((p) => p[0])) - 0.002 : 73.515;
  const maxX = allPts.length ? Math.max(...allPts.map((p) => p[0])) + 0.002 : 73.535;
  const minY = allPts.length ? Math.min(...allPts.map((p) => p[1])) - 0.002 : 17.518;
  const maxY = allPts.length ? Math.max(...allPts.map((p) => p[1])) + 0.002 : 17.536;
  const W = 680;
  const H = 270;
  const px = (lon: number) => 30 + ((lon - minX) / Math.max(1e-6, maxX - minX)) * (W - 60);
  const py = (lat: number) => H - 30 - ((lat - minY) / Math.max(1e-6, maxY - minY)) * (H - 60);
  const blockedIds = new Set((activePlan?.snapshot.blocked_edges || []).map((b) => b.edge_id));

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-[270px] bg-slate-50 rounded-xl border border-slate-200" role="img" aria-label="Mission Control vector rescue map">
      <rect x={0} y={0} width={W} height={H} fill="#f8fafc" />
      <text x={14} y={20} fontSize="11" fill="#475569" fontWeight="600">
        Mission Control Map · Vehicles, Closed Bridges &amp; Recomputed Routes
      </text>
      {hazards.map((h) => {
        if (h.geometry.type !== "Polygon") return null;
        const pts = (h.geometry.coordinates[0] || []).map((p) => `${px(p[0]).toFixed(1)},${py(p[1]).toFixed(1)}`).join(" ");
        return <polygon key={h.id} points={pts} fill="#fb6a4a" fillOpacity={0.24} stroke="#b91c1c" strokeWidth={2} />;
      })}
      {roads.map((r) => {
        if (r.geometry.type !== "LineString") return null;
        const coords = r.geometry.coordinates;
        const pStr = coords.map((p) => `${px(p[0]).toFixed(1)},${py(p[1]).toFixed(1)}`).join(" ");
        const isClosed = blockedIds.has(r.id);
        const mx = coords.reduce((a, p) => a + p[0], 0) / Math.max(1, coords.length);
        const my = coords.reduce((a, p) => a + p[1], 0) / Math.max(1, coords.length);
        return (
          <g key={r.id}>
            <polyline
              points={pStr}
              fill="none"
              stroke={isClosed ? "#dc2626" : r.is_bridge ? "#475569" : "#cbd5e1"}
              strokeWidth={isClosed ? 3.5 : r.is_bridge ? 2.5 : 2}
              strokeDasharray={isClosed ? "4 3" : undefined}
            />
            {isClosed && (
              <g>
                <circle cx={px(mx)} cy={py(my)} r={8} fill="#dc2626" stroke="#ffffff" strokeWidth={1.5} />
                <text x={px(mx)} y={py(my) + 3.5} textAnchor="middle" fontSize="10" fontWeight="800" fill="#ffffff">
                  ✕
                </text>
              </g>
            )}
          </g>
        );
      })}
      {activePlan?.snapshot.mission_plans.map((mp) => (
        <g key={mp.mission_id}>
          {mp.previous_route?.geometry_geojson.type === "LineString" && (
            <polyline
              points={mp.previous_route.geometry_geojson.coordinates.map((p) => `${px(p[0]).toFixed(1)},${py(p[1]).toFixed(1)}`).join(" ")}
              fill="none"
              stroke="#64748b"
              strokeWidth={4}
              strokeDasharray="6 4"
            />
          )}
          {mp.proposed_route?.geometry_geojson.type === "LineString" && (
            <polyline
              points={mp.proposed_route.geometry_geojson.coordinates.map((p) => `${px(p[0]).toFixed(1)},${py(p[1]).toFixed(1)}`).join(" ")}
              fill="none"
              stroke="#0284c7"
              strokeWidth={4.5}
            />
          )}
        </g>
      ))}
      {(activePlan?.snapshot.vehicle_positions || []).map((vp) => (
        <g key={vp.team_id}>
          <circle
            cx={px(vp.longitude)}
            cy={py(vp.latitude)}
            r={7}
            fill={vp.status === "offline" ? "#64748b" : "#15803d"}
            stroke="#ffffff"
            strokeWidth={2}
          />
          <text x={px(vp.longitude) + 9} y={py(vp.latitude) + 3} fontSize="10" fontWeight="700" fill="#0f172a">
            {vp.name.replace(" [Exercise]", "")}
          </text>
        </g>
      ))}
    </svg>
  );
}

export function PlanChangesPanel({
  incidentId,
  incidentCenter,
  live = false,
  syncSeq = 0,
  invalidationSeq = 0,
  connectionState = "connected",
  refresh,
  onSelectIncident,
  onErr,
}: {
  incidentId: string;
  incidentCenter: { lat: number; lon: number; zoom: number };
  live?: boolean;
  syncSeq?: number;
  invalidationSeq?: number;
  connectionState?: ConnectionHealth;
  refresh: () => Promise<void>;
  onSelectIncident?: (incId: string) => Promise<void>;
  onErr: (msg: string) => void;
}) {
  const [data, setData] = useState<PlansPayload | null>(null);
  const [selectedVer, setSelectedVer] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [planDecisionConfirm, setPlanDecisionConfirm] = useState<{
    decision: "approve" | "reject";
    versionNum: number;
    expectedInputRevision: number;
  } | null>(null);

  const loadPlans = useCallback(async () => {
    try {
      const res = await api<PlansPayload>(`drishti/incidents/${incidentId}/plans`);
      setData(res);
    } catch (ex) {
      onErr(ex instanceof Error ? ex.message : "Failed to load Mission Control plans");
    }
  }, [incidentId, onErr]);

  useEffect(() => {
    void loadPlans();
  }, [loadPlans, syncSeq]);

  useEffect(() => {
    if (invalidationSeq > 0) setPlanDecisionConfirm(null);
  }, [invalidationSeq]);

  useEffect(() => {
    if (live) return;
    let active = true;
    const timer = window.setInterval(() => {
      if (active && document.visibilityState === "visible" && navigator.onLine) void loadPlans();
    }, 5000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [live, loadPlans]);

  const activePlan =
    data?.plans.find((p) => p.version_num === selectedVer) || data?.plans[0] || null;
  const bridgeEdge = data?.roads?.find((r) => r.is_bridge) || data?.roads?.find((r) => r.id === "edge_ch_n1n2");
  const unreadNotifs = (data?.notifications || []).filter((n) => n.status === "unread");

  const planExtraLayers = useMemo<Partial<Record<LayerId, GeoJSON.FeatureCollection>>>(() => {
    const blockedIds = new Set((activePlan?.snapshot.blocked_edges || []).map((b) => b.edge_id));
    const roadFeatures: GeoJSON.Feature[] = (data?.roads || []).map((r) => ({
      type: "Feature",
      id: r.id,
      geometry: r.geometry,
      properties: {
        edge_id: r.id,
        name: r.name,
        obs_status: blockedIds.has(r.id) ? "closed" : "passable",
        is_bridge: r.is_bridge,
      },
    }));
    const hazardFeatures: GeoJSON.Feature[] = (data?.hazards || []).map((h) => ({
      type: "Feature",
      id: h.id,
      geometry: h.geometry,
      properties: { id: h.id, hazard_type: "flood", review_status: "reviewed" },
    }));
    const routeFeatures: GeoJSON.Feature[] = [];
    for (const mp of activePlan?.snapshot.mission_plans || []) {
      if (mp.proposed_route?.geometry_geojson) {
        routeFeatures.push({
          type: "Feature",
          id: `${mp.mission_id}_proposed`,
          geometry: mp.proposed_route.geometry_geojson,
          properties: {
            id: mp.mission_id,
            name: `${mp.title} (proposed route)`,
            status: mp.route_status,
            source: "Dijkstra replanning engine",
          },
        });
      }
    }
    const teamFeatures: GeoJSON.Feature[] = (activePlan?.snapshot.vehicle_positions || [])
      .filter((vp) => isValidWgs84Pair(vp.longitude, vp.latitude))
      .map((vp) => ({
        type: "Feature",
        id: vp.team_id,
        geometry: { type: "Point", coordinates: [vp.longitude, vp.latitude] },
        properties: {
          id: vp.team_id,
          name: vp.name,
          kind: "team",
          status: vp.status,
          source: "Fleet telemetry",
        },
      }));
    return {
      roads: { type: "FeatureCollection", features: roadFeatures },
      hazards_verified: { type: "FeatureCollection", features: hazardFeatures },
      routes: { type: "FeatureCollection", features: routeFeatures },
      teams: { type: "FeatureCollection", features: teamFeatures },
    };
  }, [activePlan, data?.hazards, data?.roads]);

  async function triggerSim(body: Record<string, unknown>) {
    setBusy(true);
    onErr("");
    try {
      await api(`drishti/incidents/${incidentId}/events`, { body });
      setSelectedVer(null);
      await loadPlans();
      await refresh();
    } catch (ex) {
      onErr(ex instanceof Error ? ex.message : "Replanning trigger failed");
    } finally {
      setBusy(false);
    }
  }

  async function resetDemo() {
    setBusy(true);
    onErr("");
    try {
      const res = await api<{ incident_id: string }>("drishti/exercise/innovations/reset", { method: "POST" });
      setSelectedVer(null);
      if (onSelectIncident) await onSelectIncident(res.incident_id);
      await loadPlans();
      await refresh();
    } catch (ex) {
      onErr(ex instanceof Error ? ex.message : "Reset failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      {unreadNotifs.length > 0 && (
        <section className="panel bg-rose-50 border-rose-300 space-y-2">
          <div className="row">
            <h2 className="text-rose-900">Commander Notification Centre ({unreadNotifs.length} pending review)</h2>
          </div>
          {unreadNotifs.map((n) => (
            <div key={n.id} className="flex flex-wrap items-center justify-between gap-2 bg-white border border-rose-200 rounded p-2 text-xs">
              <div>
                <span className="px-2 py-0.5 rounded bg-rose-100 text-rose-900 font-semibold mr-2">{n.severity}</span>
                <strong>{n.title}:</strong> {n.message} · <span className="text-slate-500">{formatIST(n.created_at)}</span>
              </div>
              <button
                type="button"
                className="text-xs"
                onClick={() =>
                  void api(`drishti/incidents/${incidentId}/notifications/${n.id}/ack`, { method: "POST" })
                    .then(() => loadPlans())
                    .catch((ex) => onErr(ex instanceof Error ? ex.message : "Ack failed"))
                }
              >
                Acknowledge alert
              </button>
            </div>
          ))}
        </section>
      )}

      <section className="panel space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h2>Mission Control · Automatic Rescue Replanning</h2>
            <span className="px-2 py-0.5 rounded bg-amber-100 text-amber-950 text-xs font-semibold border border-amber-300">
              Exercise only
            </span>
            <span className="text-xs text-slate-600">
              Rev {data?.input_revision ?? 1} · Automatic recalculation without manual dispatch
            </span>
          </div>
          <div className="flex gap-2">
            <button type="button" className="text-xs" disabled={busy} onClick={() => void resetDemo()}>
              Reset Simulation
            </button>
          </div>
        </div>

        <div className="flex flex-wrap gap-2 text-xs">
          <button type="button" className="warn" disabled={busy} onClick={() => void triggerSim({ event_type: "bridge_closure", edge_id: bridgeEdge?.id || "edge_ch_n1n2", notes: "Confirmed bridge closure triggered replanning" })}>
            Close Bridge
          </button>
          <button type="button" disabled={busy} onClick={() => void triggerSim({ event_type: "road_reopened", edge_id: bridgeEdge?.id || "edge_ch_n1n2", notes: "Bridge reopened for commander proposal review" })}>
            Reopen Bridge
          </button>
          <button type="button" className="warn" disabled={busy} onClick={() => void triggerSim({ event_type: "flood_expansion", notes: "Simulated flood boundary expansion" })}>
            Simulate Flood Expansion
          </button>
          <button type="button" disabled={busy} onClick={() => void triggerSim({ event_type: "new_sos", community_id: "com_ch_A", notes: "Add Emergency SOS (connected with Community Checks)" })}>
            Add Emergency SOS
          </button>
          <button type="button" disabled={busy} onClick={() => void triggerSim({ event_type: "resource_shortage", new_quantity: 20, notes: "Simulated depot resource shortage" })}>
            Simulate Resource Shortage
          </button>
          <button type="button" disabled={busy} onClick={() => void triggerSim({ event_type: "team_unavailable", notes: "Vehicle / team marked unavailable" })}>
            Mark Vehicle Unavailable
          </button>
        </div>

        <div className="flex flex-wrap gap-3 text-xs text-slate-700">
          <span>--- Grey dashed: Previous route</span>
          <span className="text-sky-700 font-semibold">━━ Solid blue: Proposed alternative route</span>
          <span className="text-rose-700 font-semibold">✕ Red: Closed bridge</span>
          <span className="text-emerald-700 font-semibold">● Green: Vehicle position</span>
        </div>

        <MapView
          viewport={incidentCenter}
          incidentId={incidentId}
          role="command"
          mode="exercise"
          extraLayers={planExtraLayers}
          heightClass="h-[300px]"
          title="Mission replanning GIS map"
          schematicLabel="Exercise schematic (non-geographic)"
          schematicSlot={<LocalMissionMapSvg roads={data?.roads || []} hazards={data?.hazards || []} activePlan={activePlan} />}
        />
      </section>

      {!activePlan ? (
        <div className="panel notice text-xs">
          No active rescue plan versions yet. Click Reset Simulation to initialize the bridge replanning exercise.
        </div>
      ) : (
        <div className="grid lg:grid-cols-3 gap-4">
          <section className="panel lg:col-span-2 space-y-3">
            <div className="row">
              <div>
                <h2>
                  Plan v{activePlan.version_num} ({activePlan.status}) · rev {activePlan.input_revision} {activePlan.is_demo ? "· Exercise only" : ""}
                </h2>
                <small className="text-slate-600">Replanning reason: {activePlan.replan_reason}</small>
              </div>
              <select className="text-xs max-w-[170px]" value={activePlan.version_num} onChange={(e) => setSelectedVer(Number(e.target.value))}>
                {data?.plans.map((p) => (
                  <option key={p.id} value={p.version_num}>
                    v{p.version_num} ({p.status}, rev {p.input_revision})
                  </option>
                ))}
              </select>
            </div>

            {activePlan.status === "proposed" && (
              <div className="flex flex-wrap gap-2 bg-amber-50 border border-amber-300 rounded-lg p-2 text-xs items-center justify-between">
                <span>Commander approval required before adopting revised assignments (unverified routes remain excluded until checked).</span>
                <div className="flex gap-2">
                  <button
                    type="button"
                    className="primary"
                    disabled={busy}
                    onClick={() =>
                      setPlanDecisionConfirm({
                        decision: "approve",
                        versionNum: activePlan.version_num,
                        expectedInputRevision: activePlan.input_revision,
                      })
                    }
                  >
                    Approve Revised Plan
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      setPlanDecisionConfirm({
                        decision: "reject",
                        versionNum: activePlan.version_num,
                        expectedInputRevision: activePlan.input_revision,
                      })
                    }
                  >
                    Reject Revision
                  </button>
                </div>
              </div>
            )}

            {activePlan.snapshot.blocked_edges.length > 0 && (
              <div className="bg-rose-50 border border-rose-200 rounded p-2 text-xs text-rose-900">
                <strong>Closed bridges &amp; excluded roads:</strong>{" "}
                {activePlan.snapshot.blocked_edges.map((b) => `${b.is_bridge ? "[BRIDGE] " : ""}${b.name} (${b.status})`).join(", ")}
              </div>
            )}

            <div className="space-y-2">
              {activePlan.snapshot.mission_plans.map((mp) => (
                <div key={mp.mission_id} className="border border-slate-200 rounded-lg p-3 text-xs space-y-1">
                  <div className="row">
                    <strong>{mp.title}</strong>
                    <div className="flex gap-1">
                      {mp.previous_route_invalid && <span className="px-2 py-0.5 rounded bg-rose-100 text-rose-900 font-semibold">Previous route invalidated</span>}
                      <span className="pill">{mp.preserved_unaffected ? "Unaffected · Preserved" : "Affected · Recomputed"}</span>
                    </div>
                  </div>
                  <div className="grid sm:grid-cols-2 gap-2">
                    <div className="bg-slate-50 rounded p-2">
                      <div><strong>Previous route:</strong> {mp.previous_route?.turn_list?.join(" → ") || (mp.previous_route ? `${mp.previous_route.distance_m} m` : "None")}</div>
                      <div>Previous ETA: {mp.previous_eta_min != null ? `${mp.previous_eta_min} min` : "ETA unavailable"}</div>
                      <div>Previous unit: {mp.previous_team_name || mp.team_name}</div>
                    </div>
                    <div className="bg-sky-50 rounded p-2">
                      <div>
                        <strong>Proposed route (from vehicle):</strong>{" "}
                        {mp.route_available && mp.proposed_route ? mp.proposed_route.turn_list.join(" → ") : "No verified route available"}
                      </div>
                      <div>
                        Revised ETA: {mp.updated_eta_min != null ? `${mp.updated_eta_min} min` : "ETA unavailable"}{" "}
                        {mp.eta_delta_min != null && mp.eta_delta_min !== 0 ? `(${mp.eta_delta_min > 0 ? `+${mp.eta_delta_min}` : mp.eta_delta_min} min)` : ""}
                      </div>
                      <div>Assigned unit: {mp.team_name}</div>
                    </div>
                  </div>
                  {!mp.route_available && (
                    <div className="text-rose-800 font-semibold">{mp.route_status}: {mp.route_reason}</div>
                  )}
                </div>
              ))}
            </div>

            {activePlan.snapshot.resource_changes.length > 0 && (
              <div className="border-t border-slate-200 pt-2 text-xs">
                <strong>Resource distribution &amp; shortfalls (population never converted to demand)</strong>
                <div className="grid sm:grid-cols-2 gap-2 mt-1">
                  {activePlan.snapshot.resource_changes.map((rc) => (
                    <div key={rc.item_name} className="bg-slate-50 rounded p-2 flex justify-between">
                      <span>{rc.item_name} ({rc.unit}): Stock {rc.free_stock} · Req {rc.demand}</span>
                      <strong className={rc.shortfall > 0 ? "text-rose-700" : "text-emerald-700"}>
                        {rc.shortfall > 0 ? `${rc.shortfall} shortfall` : "Covered"}
                      </strong>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </section>

          <aside className="panel space-y-3 text-xs">
            <h2>Vehicles &amp; Team Availability</h2>
            <div className="space-y-1">
              {activePlan.snapshot.team_availability.map((t) => (
                <div key={t.id} className="flex justify-between border-b border-slate-100 py-1">
                  <span>{t.name}</span>
                  <span className="pill">{t.status} · {t.assigned_in_plan ? "Assigned" : "Standby"}</span>
                </div>
              ))}
            </div>

            <h2>Notification &amp; Activity Timeline</h2>
            <div className="space-y-2 max-h-[300px] overflow-y-auto">
              {(data?.notifications || []).slice(0, 5).map((n) => (
                <div key={n.id} className="bg-amber-50 rounded p-2 border border-amber-200">
                  <div className="font-semibold">[Alert · {n.status}] {n.title}</div>
                  <div className="text-slate-600">{formatIST(n.created_at)}</div>
                </div>
              ))}
              {data?.timeline.map((ev) => (
                <div key={ev.id} className="bg-slate-50 rounded p-2 border border-slate-100">
                  <div className="font-semibold">
                    {ev.sub_event_type || ev.event_type} {ev.triggered_replan_version ? `→ Plan v${ev.triggered_replan_version}` : ""}
                  </div>
                  <div className="text-slate-600">{formatIST(ev.created_at)}</div>
                </div>
              ))}
            </div>
          </aside>
        </div>
      )}

      <ConfirmDialog
        open={Boolean(planDecisionConfirm)}
        title={
          planDecisionConfirm?.decision === "approve"
            ? `Approve revised plan v${planDecisionConfirm.versionNum}?`
            : planDecisionConfirm
              ? `Reject proposed plan v${planDecisionConfirm.versionNum}?`
              : ""
        }
        message={
          connectionState !== "connected"
            ? "Connection is reconnecting or offline. Confirming now revalidates latest plan revision before acting."
            : "This decision uses expected input revision checking so stale approvals return conflict instead of overwriting newer changes."
        }
        confirmLabel={planDecisionConfirm?.decision === "approve" ? "Approve plan" : "Reject plan"}
        destructive={planDecisionConfirm?.decision === "reject"}
        onCancel={() => setPlanDecisionConfirm(null)}
        onConfirm={() => {
          if (!planDecisionConfirm) return;
          const target = planDecisionConfirm;
          setPlanDecisionConfirm(null);
          if (connectionState !== "connected") {
            void loadPlans().then(refresh).then(() =>
              onErr("Revalidated plan revision after reconnection. Review and confirm again before adopting."),
            );
            return;
          }
          void api(`drishti/incidents/${incidentId}/plans/${target.versionNum}/decision`, {
            body: {
              decision: target.decision,
              notes:
                target.decision === "approve"
                  ? "Commander approved revised assignments and routes"
                  : "Commander rejected proposed revision",
              expected_input_revision: target.expectedInputRevision,
            },
          })
            .then(async () => {
              await loadPlans();
              await refresh();
            })
            .catch(async (ex) => {
              if (ex instanceof ApiError && ex.status === 409) {
                await loadPlans();
                await refresh();
                onErr("Conflict (409): Plan input revision changed while reviewing. Plans refreshed.");
                return;
              }
              onErr(ex instanceof Error ? ex.message : "Plan decision failed");
            });
        }}
      />
    </div>
  );
}
