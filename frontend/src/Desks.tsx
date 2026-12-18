import { useState } from "react";
import {
  ShieldCheck,
  Navigation,
  PackageCheck,
  Plus,
  AlertTriangle,
  Truck,
  Database,
  CheckCircle2,
  History,
} from "lucide-react";
import {
  api,
  formatIST,
  type AuthUser,
  type CitizenReportItem,
  type IncidentState,
  type InspectPayload,
  type MapManifest,
  type ReplayDataset,
  type SourcesStatus,
} from "./client";
import { MapLibreView, type LayerToggles } from "./map/MapLibreView";
import { AttentionAndInspector, StatusAndLegend } from "./map/LegendAndStatus";
import { RiskDamagePanel } from "./map/RiskDamagePanel";
import { RouteComparisonPanel } from "./map/RouteComparisonPanel";
import { SupplyAllocationPanel } from "./map/SupplyAllocationPanel";
import { TriageQueuePanel } from "./map/TriageQueuePanel";
import { CommunityChecksPanel } from "./map/CommunityChecksPanel";
import { EvaluationDashboardPanel } from "./map/EvaluationDashboardPanel";
import { PlanChangesPanel } from "./map/PlanChangesPanel";
import { SosVerificationPanel } from "./map/SosVerificationPanel";

type RefreshFn = () => Promise<void>;

export function IncidentOnboarding({
  user,
  onCreated,
}: {
  user: AuthUser;
  onCreated: (incidentId: string) => Promise<void>;
}) {
  const [title, setTitle] = useState("");
  const [area, setArea] = useState("");
  const [severity, setSeverity] = useState<"critical" | "high" | "medium" | "low">("high");
  const [lat, setLat] = useState("");
  const [lon, setLon] = useState("");
  const [err, setErr] = useState("");
  const [demoBusy, setDemoBusy] = useState(false);

  if (user.role !== "admin" && user.role !== "command") {
    return (
      <div className="panel">
        <h2>No assigned incidents</h2>
        <div className="notice">
          Your account has no incident memberships yet. Ask an administrator or
          command operator to add you to an incident.
        </div>
      </div>
    );
  }

  return (
    <form
      className="panel max-w-2xl"
      onSubmit={async (e) => {
        e.preventDefault();
        setErr("");
        try {
          const res = await api<{ id: string }>("incidents", {
            body: {
              title,
              area_name: area,
              severity,
              center_lat: lat ? Number(lat) : null,
              center_lon: lon ? Number(lon) : null,
            },
          });
          setTitle("");
          setArea("");
          await onCreated(res.id);
        } catch (ex) {
          setErr(ex instanceof Error ? ex.message : "Failed to create incident");
        }
      }}
    >
      <h2>Create pilot incident</h2>
      <p>
        Start with an empty database by creating an incident record. No mock
        locations or teams exist until authorized staff register them.
      </p>
      {err && <p className="text-rose-800">{err}</p>}
      <div className="grid sm:grid-cols-2 gap-3">
        <label>
          Incident title
          <input required value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Ulhas River Flood Response" />
        </label>
        <label>
          Area / Taluka
          <input required value={area} onChange={(e) => setArea(e.target.value)} placeholder="e.g. Kalyan–Titwala" />
        </label>
      </div>
      <div className="grid sm:grid-cols-3 gap-3">
        <label>
          Severity
          <select value={severity} onChange={(e) => setSeverity(e.target.value as typeof severity)}>
            <option value="critical">Critical</option>
            <option value="high">High</option>
            <option value="medium">Medium</option>
            <option value="low">Low</option>
          </select>
        </label>
        <label>
          Center lat (optional)
          <input type="number" step="any" value={lat} onChange={(e) => setLat(e.target.value)} placeholder="19.239" />
        </label>
        <label>
          Center lon (optional)
          <input type="number" step="any" value={lon} onChange={(e) => setLon(e.target.value)} placeholder="73.130" />
        </label>
      </div>
      <div className="flex flex-wrap gap-2">
        <button className="primary inline-flex items-center gap-2">
          <Plus size={16} />
          Create incident
        </button>
        <button
          type="button"
          disabled={demoBusy}
          onClick={async () => {
            setDemoBusy(true);
            setErr("");
            try {
              const res = await api<{ incident_id: string }>("drishti/exercise/innovations/reset", { method: "POST" });
              await onCreated(res.incident_id);
            } catch (ex) {
              setErr(ex instanceof Error ? ex.message : "Failed to load demonstration scenario");
            } finally {
              setDemoBusy(false);
            }
          }}
        >
          Load Chiplun Demo Scenario
        </button>
      </div>
    </form>
  );
}

export function SourcesPanel({
  sources,
  onImported,
  canImport,
}: {
  sources: SourcesStatus | null;
  onImported: RefreshFn;
  canImport: boolean;
}) {
  const [kind, setKind] = useState<"roads" | "weather" | "warning">("roads");
  const [snapDate, setSnapDate] = useState("");
  const [jsonText, setJsonText] = useState("");
  const [msg, setMsg] = useState("");

  return (
    <section className="panel">
      <div className="row">
        <h2>External sources &amp; model status</h2>
        <span className="chip">
          <Database size={14} />
          {sources?.model.status || "Model unavailable"}
        </span>
      </div>
      {!sources ? (
        <div className="notice">Waiting for source status...</div>
      ) : (
        <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3">
          {Object.entries(sources.providers).map(([name, info]) => (
            <div key={name} className="rounded-xl border border-slate-200 p-3 space-y-1">
              <div className="row">
                <strong className="uppercase text-xs">{name}</strong>
                <span className="chip">{info.status}</span>
              </div>
              {info.observed_at && <small className="block">Observed: {formatIST(info.observed_at)}</small>}
              {info.fetched_at && <small className="block">Fetched: {formatIST(info.fetched_at)}</small>}
              {info.reason && <small className="block text-slate-600">{info.reason}</small>}
              {info.error_message && <small className="block text-rose-700">{info.error_message}</small>}
            </div>
          ))}
        </div>
      )}

      {canImport && (
        <form
          className="space-y-3 border-t border-slate-100 pt-3"
          onSubmit={async (e) => {
            e.preventDefault();
            setMsg("");
            try {
              const payload = JSON.parse(jsonText);
              const res = await api<{ ok: boolean }>("imports/" + kind, {
                body: { snapshot_date: snapDate || null, payload },
              });
              setMsg(res.ok ? `Imported ${kind} observation.` : "Import failed.");
              setJsonText("");
              await onImported();
            } catch (ex) {
              setMsg(ex instanceof Error ? ex.message : "Invalid JSON or payload");
            }
          }}
        >
          <h3>Manual authorized data import</h3>
          <div className="grid sm:grid-cols-3 gap-2">
            <label>
              Source kind
              <select value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
                <option value="roads">OpenStreetMap JSON (roads)</option>
                <option value="weather">1h Rainfall observation JSON</option>
                <option value="warning">District warning JSON</option>
              </select>
            </label>
            {kind === "roads" && (
              <label>
                Snapshot date (YYYY-MM-DD)
                <input required value={snapDate} onChange={(e) => setSnapDate(e.target.value)} placeholder="2026-07-10" />
              </label>
            )}
          </div>
          <label>
            Validated JSON payload
            <textarea
              rows={3}
              required
              value={jsonText}
              onChange={(e) => setJsonText(e.target.value)}
              placeholder='Paste authorized JSON payload here...'
            />
          </label>
          {msg && <p className="text-sm text-teal-800">{msg}</p>}
          <button>Import validated data</button>
        </form>
      )}
    </section>
  );
}

export function CommandDesk({
  state,
  unassigned,
  manifest,
  layers,
  live,
  lastSynced,
  sources,
  viewport,
  refresh,
  onSelectIncident,
  onErr,
}: {
  state: IncidentState;
  unassigned: CitizenReportItem[];
  manifest: MapManifest | null;
  layers: Record<string, GeoJSON.FeatureCollection>;
  live: boolean;
  lastSynced: string | null;
  sources: SourcesStatus | null;
  viewport: { lat: number; lon: number; zoom: number };
  refresh: RefreshFn;
  onSelectIncident?: (incidentId: string) => Promise<void>;
  onErr: (msg: string) => void;
}) {
  const [cmdTab, setCmdTab] = useState<"overview" | "community_checks" | "plan_changes" | "sos_verification">("overview");
  const [toggles, setToggles] = useState<LayerToggles>({
    grid: true,
    roads: true,
    warnings: true,
    stations: true,
    routes: true,
    operations: true,
    assets: true,
    hazardsCandidate: true,
    hazardsVerified: true,
    inspections: true,
    backscatter: false,
    waterMask: true,
    opacity: 0.6,
  });
  const [inspected, setInspected] = useState<InspectPayload | null>(null);
  const [replays, setReplays] = useState<ReplayDataset[]>([]);
  const [activeReplay, setActiveReplay] = useState<ReplayDataset | null>(null);
  const [replayIdx, setReplayIdx] = useState(0);
  const [mTitle, setMTitle] = useState("");
  const [mLoc, setMLoc] = useState("");
  const [mUrg, setMUrg] = useState<"critical" | "high" | "medium" | "low">("critical");
  const [mHead, setMHead] = useState("");
  const [mVeh, setMVeh] = useState<"any" | "ambulance" | "boat_trailer" | "bus" | "truck">("boat_trailer");
  const [mRat, setMRat] = useState("");
  const [mLat, setMLat] = useState("");
  const [mLon, setMLon] = useState("");
  const [reqKey, setReqKey] = useState("");
  const [reqDesc, setReqDesc] = useState("");

  const [tName, setTName] = useState("");
  const [tRole, setTRole] = useState("water_rescue");
  const [tVeh, setTVeh] = useState<"any" | "ambulance" | "boat_trailer" | "bus" | "truck">("boat_trailer");
  const [tCap, setTCap] = useState("10");

  const [obsEdge, setObsEdge] = useState("");
  const [obsStatus, setObsStatus] = useState<"closed" | "flooded" | "obstructed" | "passable">("flooded");
  const [obsNotes, setObsNotes] = useState("");

  const incId = state.incident.id;

  async function run(fn: () => Promise<unknown>) {
    onErr("");
    try {
      await fn();
      await refresh();
    } catch (ex) {
      onErr(ex instanceof Error ? ex.message : "Action failed");
    }
  }

  const vq = state.verification_queue;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap gap-2 items-center border-b border-slate-200 pb-3">
        <button
          type="button"
          className={cmdTab === "overview" ? "primary text-xs" : "text-xs"}
          onClick={() => setCmdTab("overview")}
        >
          Operations Overview
        </button>
        <button
          type="button"
          className={cmdTab === "community_checks" ? "primary text-xs" : "text-xs"}
          onClick={() => setCmdTab("community_checks")}
        >
          Community checks
        </button>
        <button
          type="button"
          className={cmdTab === "plan_changes" ? "primary text-xs" : "text-xs"}
          onClick={() => setCmdTab("plan_changes")}
        >
          Plan changes
        </button>
        <button
          type="button"
          className={cmdTab === "sos_verification" ? "primary text-xs" : "text-xs"}
          onClick={() => setCmdTab("sos_verification")}
        >
          SOS Verification
        </button>
        {state.incident.title.includes("[DEMO ONLY]") && (
          <span className="text-xs px-2 py-1 rounded bg-amber-100 text-amber-950 font-semibold">
            Exercise only · Chiplun flood simulation
          </span>
        )}
      </div>

      {cmdTab === "community_checks" ? (
        <CommunityChecksPanel
          incidentId={incId}
          incidentCenter={{
            lat: state.incident.center_lat ?? viewport.lat,
            lon: state.incident.center_lon ?? viewport.lon,
            zoom: viewport.zoom,
          }}
          layers={layers}
          refresh={refresh}
          onSelectIncident={onSelectIncident}
          onErr={onErr}
        />
      ) : cmdTab === "plan_changes" ? (
        <PlanChangesPanel
          incidentId={incId}
          incidentCenter={{
            lat: state.incident.center_lat ?? viewport.lat,
            lon: state.incident.center_lon ?? viewport.lon,
            zoom: viewport.zoom,
          }}
          refresh={refresh}
          onSelectIncident={onSelectIncident}
          onErr={onErr}
        />
      ) : cmdTab === "sos_verification" ? (
        <SosVerificationPanel
          incidentId={incId}
          incidentCenter={{
            lat: state.incident.center_lat ?? viewport.lat,
            lon: state.incident.center_lon ?? viewport.lon,
            zoom: viewport.zoom,
          }}
          refresh={refresh}
          onSelectIncident={onSelectIncident}
          onErr={onErr}
        />
      ) : (
        <>
      <section className="panel">
        <div className="row">
          <h2>Live GIS situation map</h2>
          <div className="flex gap-2 items-center">
            <span className="chip">{state.spatial_exposure.coverage_status}</span>
            <button
              type="button"
              className="text-xs inline-flex items-center gap-1"
              onClick={async () => {
                const res = await api<{ replays: ReplayDataset[] }>("replay");
                setReplays(res.replays);
                if (res.replays[0]) {
                  setActiveReplay(res.replays[0]);
                  setReplayIdx(0);
                } else {
                  onErr("No archived historical replay datasets loaded.");
                }
              }}
            >
              <History size={14} />
              Historical replay
            </button>
          </div>
        </div>
        <StatusAndLegend
          manifest={manifest}
          live={live}
          lastSynced={lastSynced}
          toggles={toggles}
          onToggle={setToggles}
        />
        <MapLibreView
          viewport={viewport}
          manifest={manifest}
          layers={layers}
          toggles={toggles}
          replayGeoJson={activeReplay?.frames[replayIdx]?.geojson || null}
          onInspect={(q) => {
            const param = q.assetId
              ? `asset_id=${encodeURIComponent(q.assetId)}`
              : q.hazardId
                ? `hazard_id=${encodeURIComponent(q.hazardId)}`
                : q.cellId
                  ? `cell_id=${encodeURIComponent(q.cellId)}`
                  : `edge_id=${encodeURIComponent(q.edgeId || "")}`;
            void api<InspectPayload>(`map/inspect?incident_id=${encodeURIComponent(incId)}&${param}`)
              .then(setInspected)
              .catch(() => {});
          }}
        />
        {replays.length > 1 && activeReplay && (
          <div className="flex gap-2 text-xs">
            {replays.map((rp) => (
              <button
                key={rp.id}
                className={rp.id === activeReplay.id ? "primary text-xs" : "text-xs"}
                onClick={() => {
                  setActiveReplay(rp);
                  setReplayIdx(0);
                }}
              >
                {rp.title}
              </button>
            ))}
          </div>
        )}
      </section>

      <AttentionAndInspector
        manifest={manifest}
        inspected={inspected}
        replay={activeReplay}
        replayIdx={replayIdx}
        onSelectReplayIdx={setReplayIdx}
        onExitReplay={() => setActiveReplay(null)}
      />

      <RiskDamagePanel
        incidentId={incId}
        latestAssessment={manifest?.assessment}
        hazardsCandidate={layers.hazards_candidate}
        onChanged={refresh}
        onErr={onErr}
      />

      <TriageQueuePanel
        incidentId={incId}
        initialQueue={state.triage_queue}
        onChanged={refresh}
        onErr={onErr}
      />

      <RouteComparisonPanel
        incidentId={incId}
        centerLat={state.incident.center_lat}
        centerLon={state.incident.center_lon}
        onChanged={refresh}
        onErr={onErr}
      />

      <section className="panel">
        <div className="row">
          <h2>Which road check would help most?</h2>
          <span className="chip">Conditional preview only</span>
        </div>
          {vq && (
            <>
              <p className="font-medium text-ink">{vq.question}</p>
              <small>{vq.ordering_explanation}</small>
              {!vq.checks.length ? (
                <div className="notice">No missing verification checks on pending missions.</div>
              ) : (
                <div className="space-y-2">
                  {vq.checks.map((c) => (
                    <div key={c.check_key + c.check_type} className="subrow">
                      <div>
                        <strong className="uppercase text-xs">{c.highest_urgency}</strong>{" "}
                        <strong>{c.check_key}</strong> ({c.check_type})
                        <div className="text-xs text-slate-600">{c.description}</div>
                        <small>
                          Unblocks {c.newly_eligible_count} mission(s) · {c.affected_mission_count} affected · {c.label}
                        </small>
                      </div>
                      <div className="flex gap-1">
                        {c.requirement_ids.length > 0 && (
                          <>
                            <button
                              className="primary text-xs"
                              onClick={() => {
                                const allReqs = Object.values(state.mission_requirements).flat();
                                const targets = allReqs.filter((r) => c.requirement_ids.includes(r.id));
                                if (!targets.length) return;
                                void run(() =>
                                  Promise.all(
                                    targets.map((reqObj) =>
                                      api(`requirements/${reqObj.id}/verify`, {
                                        body: { status: "confirmed", version: reqObj.version, notes: "Verified by Command" },
                                      }),
                                    ),
                                  ),
                                );
                              }}
                            >
                              Confirm
                            </button>
                            <button
                              className="warn text-xs"
                              onClick={() => {
                                const allReqs = Object.values(state.mission_requirements).flat();
                                const targets = allReqs.filter((r) => c.requirement_ids.includes(r.id));
                                if (!targets.length) return;
                                void run(() =>
                                  Promise.all(
                                    targets.map((reqObj) =>
                                      api(`requirements/${reqObj.id}/verify`, {
                                        body: { status: "denied", version: reqObj.version, notes: "Denied by Command" },
                                      }),
                                    ),
                                  ),
                                );
                              }}
                            >
                              Deny
                            </button>
                          </>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
      </section>

      <div className="grid lg:grid-cols-2 gap-5">
        <section className="panel">
          <div className="row">
            <h2>Unassigned &amp; incident reports</h2>
            <span className="chip">
              {unassigned.length} unassigned · {state.reports.length} in incident
            </span>
          </div>
          {[...unassigned, ...state.reports].length === 0 ? (
            <div className="notice">No citizen reports received yet.</div>
          ) : (
            <div className="space-y-3 max-h-[28rem] overflow-auto">
              {[...unassigned, ...state.reports].map((r) => (
                <article key={r.id} className="subrow items-start">
                  <div className="space-y-1 min-w-0">
                    <div className="flex flex-wrap gap-2 items-center">
                      <strong className="capitalize">{r.help_type.replace("_", " ")}</strong>
                      <span className="chip">{r.status}</span>
                      {r.danger_reported && (
                        <span className="text-xs font-bold text-rose-800">IMMEDIATE DANGER</span>
                      )}
                      <span className="chip">
                        {r.ai_label ? `AI: ${r.ai_label} (${Math.round((r.ai_confidence || 0) * 100)}%)` : "Model unavailable"}
                      </span>
                    </div>
                    <p className="break-words">{r.message}</p>
                    <small className="block">
                      Location: {r.location_mode}
                      {r.landmark ? ` · ${r.landmark}` : ""}
                      {r.latitude != null ? ` (${r.latitude}, ${r.longitude}${r.accuracy_m != null ? ` ±${r.accuracy_m}m` : ""})` : ""}
                      {" · "}Received {formatIST(r.received_at)}
                    </small>
                    {r.duplicate_suggestions && r.duplicate_suggestions.length > 0 && (
                      <div className="text-xs text-amber-800">
                        Possible duplicate of {r.duplicate_suggestions[0].report_id} ({r.duplicate_suggestions[0].reason})
                      </div>
                    )}
                  </div>
                  {!r.incident_id && (
                    <button
                      className="primary text-xs shrink-0"
                      onClick={() =>
                        void run(() =>
                          api(`reports/${r.id}/review`, {
                            body: {
                              incident_id: incId,
                              rationale: "Assigned to active incident by reviewer",
                              status: "reviewed",
                            },
                          }),
                        )
                      }
                    >
                      Claim to incident
                    </button>
                  )}
                </article>
              ))}
            </div>
          )}
        </section>

        <section className="panel">
          <h2>Missions &amp; team assignments</h2>
          {state.missions.length === 0 ? (
            <div className="notice">No missions created in this incident yet.</div>
          ) : (
            <div className="space-y-3">
              {state.missions.map((m) => {
                const route = state.routes.find((rv) => rv.id === m.active_route_id);
                return (
                  <div key={m.id} className="rounded-xl border border-slate-200 p-3 space-y-2">
                    <div className="row">
                      <strong>{m.title}</strong>
                      <span className="chip capitalize">{m.urgency} · {m.status}</span>
                    </div>
                    <small className="block">
                      {m.location_name} · Verified headcount: {m.verified_headcount ?? "Unknown"} · Vehicle: {m.required_vehicle}
                    </small>
                    {route && (
                      <div className="notice text-xs">
                        Route v{route.version_num} ({route.status}): {Math.round(route.distance_m)} m
                        {route.estimated_minutes != null ? ` · ${route.estimated_minutes} min` : " · Time unavailable"}
                        <div>{route.safety_note}</div>
                      </div>
                    )}
                    <div className="flex flex-wrap gap-2">
                      {m.status === "ready" && (
                        <button
                          className="primary text-xs"
                          onClick={() =>
                            void run(() =>
                              api(`missions/${m.id}/approve`, {
                                body: { version: m.version, rationale: "Human dispatcher approval" },
                              }),
                            )
                          }
                        >
                          <ShieldCheck size={14} className="inline mr-1" />
                          Approve mission
                        </button>
                      )}
                      {m.latitude != null && m.longitude != null && state.incident.center_lat != null && state.incident.center_lon != null && (
                        <button
                          className="text-xs"
                          onClick={() =>
                            void run(() =>
                              api(`missions/${m.id}/compute-route`, {
                                body: {
                                  origin_lat: state.incident.center_lat,
                                  origin_lon: state.incident.center_lon,
                                },
                              }),
                            )
                          }
                        >
                          <Navigation size={14} className="inline mr-1" />
                          Compute route
                        </button>
                      )}
                      {m.status === "approved" &&
                        state.teams
                          .filter((t) => t.status === "available")
                          .map((t) => (
                            <button
                              key={t.id}
                              className="primary text-xs"
                              onClick={() =>
                                void run(() =>
                                  api(`missions/${m.id}/assign`, {
                                    body: { team_id: t.id, mission_version: m.version },
                                  }),
                                )
                              }
                            >
                              Assign {t.name}
                            </button>
                          ))}
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          <form
            className="space-y-2 border-t border-slate-100 pt-3"
            onSubmit={(e) => {
              e.preventDefault();
              void run(() =>
                api(`incidents/${incId}/missions`, {
                  body: {
                    title: mTitle,
                    location_name: mLoc,
                    urgency: mUrg,
                    verified_headcount: mHead ? Number(mHead) : null,
                    required_vehicle: mVeh,
                    latitude: mLat ? Number(mLat) : null,
                    longitude: mLon ? Number(mLon) : null,
                    rationale: mRat,
                    requirements: reqKey.trim()
                      ? [{ check_key: reqKey.trim().toLowerCase(), check_type: "field_check", description: reqDesc.trim() || reqKey.trim() }]
                      : [],
                  },
                }),
              ).then(() => {
                setMTitle("");
                setMLoc("");
                setMRat("");
                setReqKey("");
                setReqDesc("");
              });
            }}
          >
            <h3>Create mission</h3>
            <div className="grid sm:grid-cols-2 gap-2">
              <input required placeholder="Mission title" value={mTitle} onChange={(e) => setMTitle(e.target.value)} />
              <input required placeholder="Location name" value={mLoc} onChange={(e) => setMLoc(e.target.value)} />
              <select value={mUrg} onChange={(e) => setMUrg(e.target.value as typeof mUrg)}>
                <option value="critical">Critical</option>
                <option value="high">High</option>
                <option value="medium">Medium</option>
                <option value="low">Low</option>
              </select>
              <select value={mVeh} onChange={(e) => setMVeh(e.target.value as typeof mVeh)}>
                <option value="any">Any vehicle</option>
                <option value="boat_trailer">Boat trailer</option>
                <option value="ambulance">Ambulance</option>
                <option value="bus">Bus</option>
                <option value="truck">Truck</option>
              </select>
              <input type="number" min={0} placeholder="Verified headcount (opt.)" value={mHead} onChange={(e) => setMHead(e.target.value)} />
              <input required placeholder="Decision rationale" value={mRat} onChange={(e) => setMRat(e.target.value)} />
              <input type="number" step="any" placeholder="Lat (opt.)" value={mLat} onChange={(e) => setMLat(e.target.value)} />
              <input type="number" step="any" placeholder="Lon (opt.)" value={mLon} onChange={(e) => setMLon(e.target.value)} />
              <input placeholder="Check ID (opt. e.g. bridge)" value={reqKey} onChange={(e) => setReqKey(e.target.value)} />
              <input placeholder="Check prompt (opt.)" value={reqDesc} onChange={(e) => setReqDesc(e.target.value)} />
            </div>
            <button className="primary">Create mission</button>
          </form>
        </section>
      </div>

      <div className="grid lg:grid-cols-2 gap-5">
        <form
          className="panel"
          onSubmit={(e) => {
            e.preventDefault();
            void run(() =>
              api(`incidents/${incId}/teams`, {
                body: { name: tName, role_type: tRole, vehicle_type: tVeh, capacity: Number(tCap) || 1 },
              }),
            ).then(() => setTName(""));
          }}
        >
          <h2>Register rescue team ({state.teams.length})</h2>
          <div className="grid sm:grid-cols-2 gap-2">
            <input required placeholder="Team name" value={tName} onChange={(e) => setTName(e.target.value)} />
            <input required placeholder="Role type" value={tRole} onChange={(e) => setTRole(e.target.value)} />
            <select value={tVeh} onChange={(e) => setTVeh(e.target.value as typeof tVeh)}>
              <option value="boat_trailer">Boat trailer</option>
              <option value="ambulance">Ambulance</option>
              <option value="bus">Bus</option>
              <option value="truck">Truck</option>
              <option value="any">Any</option>
            </select>
            <input required type="number" min={1} placeholder="Capacity" value={tCap} onChange={(e) => setTCap(e.target.value)} />
          </div>
          <button>Register team</button>
        </form>

        <form
          className="panel"
          onSubmit={(e) => {
            e.preventDefault();
            void run(() =>
              api("road-observations", {
                body: {
                  edge_id: obsEdge.trim() || null,
                  incident_id: incId,
                  status: obsStatus,
                  confidence: "confirmed",
                  observed_at: new Date().toISOString(),
                  notes: obsNotes,
                },
              }),
            ).then(() => setObsNotes(""));
          }}
        >
          <h2>Road condition &amp; closure</h2>
          <div className="grid sm:grid-cols-3 gap-2">
            <input placeholder="Edge ID (optional)" value={obsEdge} onChange={(e) => setObsEdge(e.target.value)} />
            <select value={obsStatus} onChange={(e) => setObsStatus(e.target.value as typeof obsStatus)}>
              <option value="flooded">Flooded</option>
              <option value="closed">Closed</option>
              <option value="obstructed">Obstructed</option>
              <option value="passable">Passable (confirmed)</option>
            </select>
            <input required placeholder="Field notes" value={obsNotes} onChange={(e) => setObsNotes(e.target.value)} />
          </div>
          <button className="warn">Record road observation</button>
        </form>
      </div>

      <SourcesPanel sources={sources} onImported={refresh} canImport={true} />

      <EvaluationDashboardPanel
        incidentId={incId}
        missions={state.missions}
        allocationRuns={state.allocation_runs || []}
      />
        </>
      )}
    </div>
  );
}

export function RescueDesk({
  state,
  manifest,
  layers,
  viewport,
  refresh,
  onErr,
}: {
  state: IncidentState;
  manifest: MapManifest | null;
  layers: Record<string, GeoJSON.FeatureCollection>;
  viewport: { lat: number; lon: number; zoom: number };
  refresh: RefreshFn;
  onErr: (msg: string) => void;
}) {
  const [obsEdge, setObsEdge] = useState("");
  const [obsNotes, setObsNotes] = useState("");

  async function run(fn: () => Promise<unknown>) {
    onErr("");
    try {
      await fn();
      await refresh();
    } catch (ex) {
      onErr(ex instanceof Error ? ex.message : "Action failed");
    }
  }

  return (
    <div className="grid lg:grid-cols-2 gap-5">
      <section className="panel">
        <h2>Assigned rescue tasks</h2>
        {state.assignments.length === 0 ? (
          <div className="notice">No assignments active for your rescue team yet.</div>
        ) : (
          <div className="space-y-3">
            {state.assignments.map((a) => {
              const mission = state.missions.find((m) => m.id === a.mission_id);
              const route = state.routes.find((r) => r.id === a.route_version_id);
              const team = state.teams.find((t) => t.id === a.team_id);
              return (
                <article key={a.id} className="rounded-xl border border-slate-200 p-3 space-y-2">
                  <div className="row">
                    <strong>{mission?.title || a.mission_id}</strong>
                    <span className="chip capitalize">{a.status}</span>
                  </div>
                  {mission && (
                    <small className="block">
                      {mission.location_name} · Urgency: {mission.urgency} · Assigned {formatIST(a.assigned_at)}
                    </small>
                  )}
                  {route ? (
                    <div className="notice text-xs">
                      Route v{route.version_num} ({route.status}): {Math.round(route.distance_m)} m
                      {route.estimated_minutes != null ? ` · ${route.estimated_minutes} min` : " · Time unavailable"}
                      <div>{route.safety_note}</div>
                    </div>
                  ) : (
                    <div className="notice text-xs">No verified route attached.</div>
                  )}
                  <div className="flex flex-wrap gap-2">
                    {a.status === "pending_ack" && (
                      <>
                        <button
                          className="primary"
                          onClick={() =>
                            void run(() =>
                              api(`assignments/${a.id}/respond`, {
                                body: { action: "acknowledge", version: a.version },
                              }),
                            )
                          }
                        >
                          Acknowledge
                        </button>
                        <button
                          onClick={() =>
                            void run(() =>
                              api(`assignments/${a.id}/respond`, {
                                body: { action: "decline", version: a.version, notes: "Team unavailable" },
                              }),
                            )
                          }
                        >
                          Decline
                        </button>
                      </>
                    )}
                    {a.status === "held" && (
                      <button
                        className="warn"
                        onClick={() =>
                          void run(() =>
                            api(`assignments/${a.id}/acknowledge`, {
                              body: { ack_type: "acknowledge_hold", version: a.version, notes: "Hold acknowledged by rescue crew" },
                            }),
                          )
                        }
                      >
                        Acknowledge hold
                      </button>
                    )}
                    {a.status === "accepted" && (
                      <>
                        <button
                          onClick={() =>
                            void run(() =>
                              api(`assignments/${a.id}/respond`, {
                                body: { action: "arrive", version: a.version, notes: "Team confirmed on-site arrival" },
                              }),
                            )
                          }
                        >
                          Record verified arrival
                        </button>
                        <button
                          className="primary"
                          onClick={() =>
                            void run(() =>
                              api(`assignments/${a.id}/respond`, {
                                body: { action: "complete", version: a.version },
                              }),
                            )
                          }
                        >
                          <CheckCircle2 size={15} className="inline mr-1" />
                          Record completion
                        </button>
                        <button
                          className="warn"
                          onClick={() =>
                            void run(() =>
                              api(`assignments/${a.id}/respond`, {
                                body: { action: "reassess", version: a.version, notes: "Field conditions changed" },
                              }),
                            )
                          }
                        >
                          Request reassessment
                        </button>
                        {team && (
                          <button
                            onClick={() => {
                              navigator.geolocation?.getCurrentPosition((pos) => {
                                void run(() =>
                                  api(`teams/${team.id}/location`, {
                                    body: {
                                      sharing_consent: true,
                                      latitude: pos.coords.latitude,
                                      longitude: pos.coords.longitude,
                                      accuracy_m: Math.round(pos.coords.accuracy),
                                      observed_at: new Date(pos.timestamp).toISOString(),
                                    },
                                  }),
                                );
                              });
                            }}
                          >
                            Share live GPS (opt-in)
                          </button>
                        )}
                        {team?.sharing_consent && (
                          <button
                            onClick={() =>
                              void run(() =>
                                api(`teams/${team.id}/location`, {
                                  body: { sharing_consent: false },
                                }),
                              )
                            }
                          >
                            Stop sharing location
                          </button>
                        )}
                      </>
                    )}
                  </div>
                </article>
              );
            })}
          </div>
        )}

        <form
          className="space-y-2 border-t border-slate-100 pt-3"
          onSubmit={(e) => {
            e.preventDefault();
            void run(() =>
              api("road-observations", {
                body: {
                  edge_id: obsEdge.trim() || null,
                  incident_id: state.incident.id,
                  status: "obstructed",
                  confidence: "reported",
                  observed_at: new Date().toISOString(),
                  notes: obsNotes,
                },
              }),
            ).then(() => setObsNotes(""));
          }}
        >
          <h3>
            <AlertTriangle size={15} className="inline mr-1" />
            Report road obstruction
          </h3>
          <div className="grid sm:grid-cols-2 gap-2">
            <input placeholder="Edge ID (if known)" value={obsEdge} onChange={(e) => setObsEdge(e.target.value)} />
            <input required placeholder="Obstruction description" value={obsNotes} onChange={(e) => setObsNotes(e.target.value)} />
          </div>
          <button className="warn">Report obstruction</button>
        </form>
      </section>

      <section className="panel">
        <h2>Route &amp; hazard view</h2>
        <MapLibreView viewport={viewport} manifest={manifest} layers={layers} />
      </section>
    </div>
  );
}

export function ResourcesDesk({
  state,
  refresh,
  onErr,
}: {
  state: IncidentState;
  refresh: RefreshFn;
  onErr: (msg: string) => void;
}) {
  const [depName, setDepName] = useState("");
  const [invDepot, setInvDepot] = useState(state.depots[0]?.id || "");
  const [invItem, setInvItem] = useState("");
  const [invUnit, setInvUnit] = useState("units");
  const [invQty, setInvQty] = useState("");
  const [invExp, setInvExp] = useState("");

  const [reqSite, setReqSite] = useState("");
  const [reqItem, setReqItem] = useState("");
  const [reqUnit, setReqUnit] = useState("units");
  const [reqQty, setReqQty] = useState("");
  const [reqUrg, setReqUrg] = useState<"critical" | "high" | "medium" | "low">("high");
  const [proposal, setProposal] = useState<{
    proposals: Array<{ request_id: string; site_name: string; inventory_id: string; depot_name: string; item_name: string; unit: string; quantity: number }>;
    blocked_requests: Array<{ site_name: string; item_name: string; reason: string }>;
  } | null>(null);

  const incId = state.incident.id;

  async function run(fn: () => Promise<unknown>) {
    onErr("");
    try {
      await fn();
      await refresh();
    } catch (ex) {
      onErr(ex instanceof Error ? ex.message : "Action failed");
    }
  }

  return (
    <div className="space-y-5">
      <div className="grid lg:grid-cols-2 gap-5">
        <section className="panel">
          <h2>Depots &amp; inventory</h2>
          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              void run(() => api(`incidents/${incId}/depots`, { body: { name: depName } })).then(() =>
                setDepName(""),
              );
            }}
          >
            <input required placeholder="New depot name" value={depName} onChange={(e) => setDepName(e.target.value)} />
            <button className="shrink-0">Add depot</button>
          </form>

          {state.depots.length > 0 && (
            <form
              className="grid sm:grid-cols-2 gap-2 border-t border-slate-100 pt-3"
              onSubmit={(e) => {
                e.preventDefault();
                const did = invDepot || state.depots[0].id;
                void run(() =>
                  api(`depots/${did}/inventory`, {
                    body: {
                      item_name: invItem,
                      unit: invUnit,
                      quantity: invQty === "" ? null : Number(invQty),
                      expiry_date: invExp || null,
                    },
                  }),
                ).then(() => {
                  setInvItem("");
                  setInvQty("");
                });
              }}
            >
              <select value={invDepot || state.depots[0].id} onChange={(e) => setInvDepot(e.target.value)}>
                {state.depots.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
              <input required placeholder="Item name" value={invItem} onChange={(e) => setInvItem(e.target.value)} />
              <input required placeholder="Unit (box, L, pcs)" value={invUnit} onChange={(e) => setInvUnit(e.target.value)} />
              <input type="number" min={0} placeholder="Qty (blank = Unknown)" value={invQty} onChange={(e) => setInvQty(e.target.value)} />
              <input type="date" value={invExp} onChange={(e) => setInvExp(e.target.value)} />
              <button className="primary">Record stock</button>
            </form>
          )}

          {!state.inventories.length ? (
            <div className="notice">No depot inventory recorded yet.</div>
          ) : (
            <div className="space-y-2">
              {state.inventories.map((i) => {
                const avail =
                  i.quantity === null
                    ? null
                    : Math.max(0, i.quantity - i.reserved_qty - i.issued_qty);
                return (
                  <div key={i.id} className="subrow">
                    <div>
                      <strong>{i.item_name}</strong> ({i.depot_name})
                      <small className="block">
                        {i.quantity === null
                          ? "Quantity: Unknown (uncounted)"
                          : `Available: ${avail} ${i.unit} · Reserved: ${i.reserved_qty} · Issued: ${i.issued_qty}`}
                        {i.expiry_date ? ` · Exp: ${i.expiry_date}` : ""}
                      </small>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>

        <section className="panel">
          <div className="row">
            <h2>Site requests &amp; reservations</h2>
            <button
              onClick={() =>
                void run(async () => {
                  const res = await api<NonNullable<typeof proposal>>(`incidents/${incId}/allocate-proposal`, {
                    method: "POST",
                  });
                  setProposal(res);
                })
              }
            >
              <Truck size={15} className="inline mr-1" />
              Compute allocation
            </button>
          </div>

          <form
            className="grid sm:grid-cols-2 gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              void run(() =>
                api(`incidents/${incId}/requests`, {
                  body: {
                    site_name: reqSite,
                    item_name: reqItem,
                    unit: reqUnit,
                    requested_qty: reqQty === "" ? null : Number(reqQty),
                    urgency: reqUrg,
                  },
                }),
              ).then(() => {
                setReqSite("");
                setReqItem("");
                setReqQty("");
              });
            }}
          >
            <input required placeholder="Destination site" value={reqSite} onChange={(e) => setReqSite(e.target.value)} />
            <input required placeholder="Requested item" value={reqItem} onChange={(e) => setReqItem(e.target.value)} />
            <input required placeholder="Unit" value={reqUnit} onChange={(e) => setReqUnit(e.target.value)} />
            <input type="number" min={0} placeholder="Requested qty" value={reqQty} onChange={(e) => setReqQty(e.target.value)} />
            <select value={reqUrg} onChange={(e) => setReqUrg(e.target.value as typeof reqUrg)}>
              <option value="critical">Critical</option>
              <option value="high">High</option>
              <option value="medium">Medium</option>
              <option value="low">Low</option>
            </select>
            <button>Add request</button>
          </form>

          {proposal && (
            <div className="space-y-2 border-t border-slate-100 pt-3">
              <h3>OR-Tools allocation proposal</h3>
              {proposal.proposals.map((p) => (
                <div key={p.request_id + p.inventory_id} className="subrow">
                  <span className="text-sm">
                    {p.depot_name} → <strong>{p.site_name}</strong>: {p.quantity} {p.unit} {p.item_name}
                  </span>
                  <button
                    className="primary text-xs"
                    onClick={() =>
                      void run(() =>
                        api("reservations", {
                          body: {
                            incident_id: incId,
                            request_id: p.request_id,
                            inventory_id: p.inventory_id,
                            quantity: p.quantity,
                          },
                        }),
                      )
                    }
                  >
                    <PackageCheck size={14} className="inline mr-1" />
                    Reserve
                  </button>
                </div>
              ))}
              {proposal.blocked_requests.map((b, idx) => (
                <div key={idx} className="text-xs text-amber-800">
                  Blocked: {b.site_name} ({b.item_name}) — {b.reason}
                </div>
              ))}
            </div>
          )}

          {state.reservations.length > 0 && (
            <div className="space-y-2 border-t border-slate-100 pt-3">
              <h3>Reservations &amp; cargo tracking</h3>
              {state.reservations.map((r) => (
                <div key={r.id} className="subrow">
                  <span className="text-sm">
                    {r.quantity} units · <strong>{r.status}</strong> ({formatIST(r.reserved_at)})
                  </span>
                  <div className="flex gap-1">
                    {r.status === "reserved" && (
                      <>
                        <button
                          className="primary text-xs"
                          onClick={() =>
                            void run(() =>
                              api(`reservations/${r.id}/transition`, {
                                body: { action: "issue", version: r.version, reason: "Dispatched from depot" },
                              }),
                            )
                          }
                        >
                          Issue
                        </button>
                        <button
                          className="text-xs"
                          onClick={() =>
                            void run(() =>
                              api(`reservations/${r.id}/transition`, {
                                body: { action: "release", version: r.version, reason: "Released by operator" },
                              }),
                            )
                          }
                        >
                          Release
                        </button>
                      </>
                    )}
                    {r.status === "issued" && (
                      <button
                        className="primary text-xs"
                        onClick={() =>
                          void run(() =>
                            api(`reservations/${r.id}/transition`, {
                              body: { action: "deliver", version: r.version, reason: "Confirmed delivered at site" },
                            }),
                          )
                        }
                      >
                        Confirm delivery
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>

      <SupplyAllocationPanel incidentId={incId} depots={state.depots} refresh={refresh} onErr={onErr} />
    </div>
  );
}
