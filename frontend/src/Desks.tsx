import { useEffect, useState } from "react";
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
  ApiError,
  api,
  formatIST,
  type AuthUser,
  type CitizenReportItem,
  type Incident,
  type IncidentState,
  type InspectPayload,
  type MapManifest,
  type Role,
  type SourcesStatus,
} from "./client";
import type { ConnectionHealth } from "./syncStore";
import { MapView, type LayerToggles } from "./map/MapView";
import { RouteComparisonPanel } from "./map/RouteComparisonPanel";
import { SupplyAllocationPanel } from "./map/SupplyAllocationPanel";
import { CommandOverviewView } from "./command/CommandOverviewView";
import { IncidentSwitcherView } from "./command/IncidentSwitcherView";
import { CommandFullMapView } from "./command/CommandFullMapView";
import { RiskDamageView } from "./command/RiskDamageView";
import { CommandEvidenceView } from "./command/CommandEvidenceView";
import { TriageInboxView } from "./command/TriageInboxView";
import { CaseReviewView } from "./command/CaseReviewView";
import type { OverviewQueueFilter } from "./command/CommandOverviewView";
import type { TriageFilterOptions } from "./command/commandLogic";
import { CommunityChecksPanel } from "./map/CommunityChecksPanel";
import { EvaluationDashboardPanel } from "./map/EvaluationDashboardPanel";
import { PlanChangesPanel } from "./map/PlanChangesPanel";
import { SosVerificationPanel } from "./map/SosVerificationPanel";
import { GuidedExercisePanel } from "./map/GuidedExercisePanel";
import {
  ConfirmDialog,
  DetailSheet,
  DominantDecisionCard,
  EmptyState,
  MapFrame,
  Metric,
  SecondaryDrawer,
  StatusTimeline,
} from "./shared";

export type CommandTab =
  | "overview"
  | "incidents"
  | "map"
  | "risk"
  | "evidence"
  | "triage"
  | "case"
  | "coverage"
  | "approvals"
  | "routes"
  | "allocations"
  | "sources"
  | "activity"
  | "performance"
  | "community_checks"
  | "plan_changes"
  | "sos_verification"
  | "ps24_exercise";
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
  incidents = [state.incident],
  unassigned,
  manifest,
  layers,
  live,
  lastSynced,
  sources,
  viewport,
  userRole = "command",
  connectionState = "connected",
  invalidationSeq = 0,
  syncSeq = 0,
  cmdTab: controlledTab,
  onCmdTabChange,
  onOpenResources,
  refresh,
  onSelectIncident,
  onErr,
}: {
  state: IncidentState;
  incidents?: Incident[];
  unassigned: CitizenReportItem[];
  manifest: MapManifest | null;
  layers: Record<string, GeoJSON.FeatureCollection>;
  live: boolean;
  lastSynced: string | null;
  sources: SourcesStatus | null;
  viewport: { lat: number; lon: number; zoom: number };
  userRole?: Role;
  connectionState?: ConnectionHealth;
  invalidationSeq?: number;
  syncSeq?: number;
  cmdTab?: CommandTab;
  onCmdTabChange?: (tab: CommandTab) => void;
  onOpenResources?: () => void;
  refresh: RefreshFn;
  onSelectIncident?: (incidentId: string) => Promise<void>;
  onErr: (msg: string) => void;
}) {
  const [localTab, setLocalTab] = useState<CommandTab>("overview");
  const cmdTab = controlledTab ?? localTab;
  const setCmdTab = (next: CommandTab) => {
    setLocalTab(next);
    onCmdTabChange?.(next);
  };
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
    reports: true,
    teams: true,
    depots: true,
    backscatter: false,
    waterMask: true,
    opacity: 0.65,
  });

  // Shared selection & preserved filters across Command tabs; reset only on incident switch!
  const [selectedCaseId, setSelectedCaseId] = useState<string>("");
  const [selectedFeatureUid, setSelectedFeatureUid] = useState<string>("");
  const [queueFilter, setQueueFilter] = useState<OverviewQueueFilter>("all");
  const [intakeSearch, setIntakeSearch] = useState("");
  const [triageFilters, setTriageFilters] = useState<TriageFilterOptions>({
    search: "",
    dangerOnly: false,
    unreviewedOnly: false,
    uncertainLocationOnly: false,
    keepUrgentDiscoverable: true,
    sortMode: "official",
  });
  const [savedCamera, setSavedCamera] = useState<{
    center: [number, number];
    zoom: number;
    bearing: number;
    pitch: number;
  } | null>(null);
  const [inspected, setInspected] = useState<InspectPayload | null>(null);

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
  const [confirmAction, setConfirmAction] = useState<
    | { kind: "approve_mission"; missionId: string; title: string; version: number }
    | { kind: "assign_team"; missionId: string; missionTitle: string; missionVersion: number; teamId: string; teamName: string }
    | null
  >(null);

  const incId = state.incident.id;

  // Clear incident-scoped selections, sensitive filters, and pending approvals when incident switches
  useEffect(() => {
    setSelectedCaseId("");
    setSelectedFeatureUid("");
    setInspected(null);
    setConfirmAction(null);
    setIntakeSearch("");
    setSavedCamera(null);
    setTriageFilters((prev) => ({ ...prev, search: "" }));
  }, [incId]);

  useEffect(() => {
    if (invalidationSeq > 0) {
      setConfirmAction(null);
    }
  }, [invalidationSeq]);

  async function run(fn: () => Promise<unknown>) {
    onErr("");
    try {
      await fn();
      await refresh();
    } catch (ex) {
      if (ex instanceof ApiError && ex.status === 409) {
        setConfirmAction(null);
        await refresh();
        onErr("Conflict (409): Newer evidence or revision exists on the server. State refreshed; review before retrying.");
        return;
      }
      onErr(ex instanceof Error ? ex.message : "Action failed");
    }
  }

  function inspectFeature(q: { cellId?: string; edgeId?: string; assetId?: string; hazardId?: string }) {
    const param = q.assetId
      ? `asset_id=${encodeURIComponent(q.assetId)}`
      : q.hazardId
        ? `hazard_id=${encodeURIComponent(q.hazardId)}`
        : q.cellId
          ? `cell_id=${encodeURIComponent(q.cellId)}`
          : `edge_id=${encodeURIComponent(q.edgeId || "")}`;
    void api<InspectPayload>(`map/inspect?incident_id=${encodeURIComponent(incId)}&${param}`)
      .then((res) => setInspected(res))
      .catch(() => {});
  }

  const navButtons: ReadonlyArray<{ id: CommandTab; label: string }> = [
    { id: "overview", label: "Overview" },
    { id: "incidents", label: "Incidents" },
    { id: "map", label: "Operations Map" },
    { id: "risk", label: "Risk & Damage" },
    { id: "evidence", label: "Satellite & Weather" },
    { id: "triage", label: `Triage (${unassigned.length + state.reports.length})` },
    { id: "case", label: "Case Review" },
    { id: "coverage", label: "Overlooked" },
    { id: "approvals", label: "Approvals" },
    { id: "routes", label: "Routes & Teams" },
    { id: "allocations", label: "Allocation Review" },
    { id: "sources", label: "Data Health" },
    { id: "activity", label: "Activity" },
    { id: "performance", label: "Performance" },
    { id: "plan_changes", label: "Plan Changes" },
    { id: "sos_verification", label: "SOS Verification" },
    { id: "ps24_exercise", label: "Guided Exercise (PS24)" },
  ];

  const operationsFormsSlot = (
    <div className="space-y-4">
      <div className="grid lg:grid-cols-2 gap-4">
        <form
          className="panel"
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

        <div className="space-y-4">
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
            <h3>Register rescue team ({state.teams.length})</h3>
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
            <h3>Road condition &amp; closure</h3>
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
      </div>
    </div>
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-1.5 items-center border-b border-slate-200 pb-3" role="tablist" aria-label="Command workspace views">
        {navButtons.map((b) => {
          const active = cmdTab === b.id || (b.id === "coverage" && cmdTab === "community_checks");
          return (
            <button
              key={b.id}
              type="button"
              role="tab"
              aria-selected={active}
              className={`min-h-[42px] px-3 text-xs ${active ? "primary" : ""}`}
              onClick={() => setCmdTab(b.id)}
            >
              {b.label}
            </button>
          );
        })}
      </div>

      {cmdTab === "incidents" ? (
        <IncidentSwitcherView
          incidents={incidents}
          activeIncidentId={incId}
          activeState={state}
          activeManifest={manifest}
          onSelectIncident={async (nextId) => {
            if (onSelectIncident) await onSelectIncident(nextId);
          }}
          onBackToOverview={() => setCmdTab("overview")}
        />
      ) : cmdTab === "map" ? (
        <CommandFullMapView
          state={state}
          manifest={manifest}
          layers={layers}
          viewport={viewport}
          userRole={userRole}
          toggles={toggles}
          onToggleLayers={setToggles}
          selectedFeatureUid={selectedFeatureUid}
          onSelectFeature={(uid, feat) => {
            setSelectedFeatureUid(uid);
            if (uid.startsWith("reports:")) {
              setSelectedCaseId(uid.slice("reports:".length));
            } else if (feat?.properties?.id && feat.layerId === "reports") {
              setSelectedCaseId(String(feat.properties.id));
            }
          }}
          savedCamera={savedCamera}
          onCameraChange={setSavedCamera}
          onInspect={inspectFeature}
          inspected={inspected}
          onOpenCase={(rid) => {
            setSelectedCaseId(rid);
            setCmdTab("case");
          }}
          onBackToOverview={() => setCmdTab("overview")}
        />
      ) : cmdTab === "risk" ? (
        <RiskDamageView
          state={state}
          manifest={manifest}
          layers={layers}
          viewport={viewport}
          userRole={userRole}
          savedCamera={savedCamera}
          onCameraChange={setSavedCamera}
          onInspect={inspectFeature}
          inspected={inspected}
          refresh={refresh}
          onErr={onErr}
          onBackToOverview={() => setCmdTab("overview")}
        />
      ) : cmdTab === "evidence" ? (
        <CommandEvidenceView
          state={state}
          manifest={manifest}
          sources={sources}
          layers={layers}
          lastSynced={lastSynced}
          onBackToOverview={() => setCmdTab("overview")}
        />
      ) : cmdTab === "triage" ? (
        <TriageInboxView
          incidentId={incId}
          initialQueue={state.triage_queue}
          incidentReports={state.reports}
          unassignedReports={unassigned}
          selectedCaseId={selectedCaseId}
          filters={triageFilters}
          onFiltersChange={setTriageFilters}
          onOpenCase={(rid) => {
            setSelectedCaseId(rid);
            setCmdTab("case");
          }}
          onChanged={refresh}
          onErr={onErr}
          onBackToOverview={() => setCmdTab("overview")}
        />
      ) : cmdTab === "case" ? (
        <CaseReviewView
          state={state}
          unassigned={unassigned}
          selectedCaseId={selectedCaseId}
          onSelectCaseId={setSelectedCaseId}
          refresh={refresh}
          onErr={onErr}
          onBackToTriage={() => setCmdTab("triage")}
          onBackToOverview={() => setCmdTab("overview")}
        />
      ) : cmdTab === "approvals" ? (
        <div className="space-y-4">
          <div className="row">
            <h2>Verification &amp; mission approvals</h2>
            <button type="button" className="text-sm" onClick={() => setCmdTab("overview")}>
              Back to Command overview
            </button>
          </div>
          {state.verification_queue && state.verification_queue.checks.length > 0 && (
            <section className="panel space-y-2">
              <h3>Missing mission checks</h3>
              {state.verification_queue.checks.map((c) => (
                <div key={c.check_key + c.check_type} className="subrow">
                  <div>
                    <strong className="uppercase text-xs">{c.highest_urgency}</strong> <strong>{c.check_key}</strong> ({c.check_type})
                    <div className="text-xs text-slate-600">{c.description}</div>
                  </div>
                  {c.requirement_ids.length > 0 && (
                    <div className="flex gap-1.5">
                      <button
                        type="button"
                        className="primary text-xs min-h-[36px] px-3"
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
                        type="button"
                        className="warn text-xs min-h-[36px] px-3"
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
                    </div>
                  )}
                </div>
              ))}
            </section>
          )}
          <section className="panel space-y-3">
            <h3>Missions &amp; crew assignment ({state.missions.length})</h3>
            {!state.missions.length ? (
              <EmptyState title="No missions created yet" detail="Create a mission below after verifying an incident report or community need." />
            ) : (
              <div className="grid md:grid-cols-2 gap-3">
                {state.missions.map((m) => {
                  const route = state.routes.find((rv) => rv.id === m.active_route_id);
                  return (
                    <div key={m.id} className="rounded-xl border border-slate-200 p-3 space-y-2 text-xs">
                      <div className="row">
                        <strong className="text-sm text-[#122F40]">{m.title}</strong>
                        <span className="chip capitalize">{m.urgency} · {m.status}</span>
                      </div>
                      <div>{m.location_name} · Vehicle: {m.required_vehicle} · Headcount: {m.verified_headcount ?? "Unknown"}</div>
                      {route && (
                        <div className={route.status !== "valid" ? "text-[#B42318] font-semibold" : "text-slate-700"}>
                          Route v{route.version_num} ({route.status}): {Math.round(route.distance_m)} m
                        </div>
                      )}
                      <div className="flex flex-wrap gap-2">
                        {m.status === "ready" && (
                          <button
                            type="button"
                            className="primary text-xs min-h-[36px]"
                            onClick={() => setConfirmAction({ kind: "approve_mission", missionId: m.id, title: m.title, version: m.version })}
                          >
                            Approve mission
                          </button>
                        )}
                        {m.latitude != null && m.longitude != null && state.incident.center_lat != null && (
                          <button
                            type="button"
                            className="text-xs min-h-[36px]"
                            onClick={() =>
                              void run(() =>
                                api(`missions/${m.id}/compute-route`, {
                                  body: { origin_lat: state.incident.center_lat, origin_lon: state.incident.center_lon },
                                }),
                              )
                            }
                          >
                            Compute route
                          </button>
                        )}
                        {m.status === "approved" &&
                          state.teams
                            .filter((t) => t.status === "available")
                            .map((t) => (
                              <button
                                key={t.id}
                                type="button"
                                className="primary text-xs min-h-[36px]"
                                onClick={() =>
                                  setConfirmAction({
                                    kind: "assign_team",
                                    missionId: m.id,
                                    missionTitle: m.title,
                                    missionVersion: m.version,
                                    teamId: t.id,
                                    teamName: t.name,
                                  })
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
          </section>
          {operationsFormsSlot}
        </div>
      ) : cmdTab === "routes" ? (
        <div className="space-y-4">
          <div className="row">
            <h2>Route &amp; eligible team comparison</h2>
            <button type="button" className="text-sm" onClick={() => setCmdTab("overview")}>
              Back to Command overview
            </button>
          </div>
          <RouteComparisonPanel
            incidentId={incId}
            centerLat={state.incident.center_lat}
            centerLon={state.incident.center_lon}
            connectionState={connectionState}
            invalidationSeq={invalidationSeq}
            onChanged={refresh}
            onErr={onErr}
          />
        </div>
      ) : cmdTab === "allocations" ? (
        <div className="space-y-4">
          <div className="row">
            <h2>Command supply allocation review</h2>
            <button type="button" className="text-sm" onClick={() => setCmdTab("overview")}>
              Back to Command overview
            </button>
          </div>
          <SupplyAllocationPanel
            incidentId={incId}
            depots={state.depots}
            connectionState={connectionState}
            invalidationSeq={invalidationSeq}
            readOnlyCustody={userRole === "command"}
            refresh={refresh}
            onErr={onErr}
          />
        </div>
      ) : cmdTab === "sources" ? (
        <div className="space-y-4">
          <div className="row">
            <h2>Data source health &amp; authorized imports</h2>
            <button type="button" className="text-sm" onClick={() => setCmdTab("overview")}>
              Back to Command overview
            </button>
          </div>
          <SourcesPanel sources={sources} onImported={refresh} canImport={true} />
        </div>
      ) : cmdTab === "activity" ? (
        <section className="panel space-y-3">
          <div className="row">
            <h2>Activity &amp; audit ledger ({state.audit_logs.length})</h2>
            <button type="button" className="text-sm" onClick={() => setCmdTab("overview")}>
              Back to Command overview
            </button>
          </div>
          {!state.audit_logs.length ? (
            <EmptyState title="No audited events recorded yet" detail="Every mission approval, review, road closure, and custody movement writes an immutable entry here." />
          ) : (
            <div className="space-y-2 max-h-[600px] overflow-y-auto text-xs">
              {state.audit_logs.map((log) => (
                <div key={log.id} className="rounded-xl border border-slate-200 bg-slate-50 p-3 flex flex-wrap justify-between gap-2">
                  <div>
                    <strong className="text-[#122F40]">{log.action}</strong> · {log.entity_type} ({log.entity_id})
                    {log.rationale && <div className="text-slate-700 mt-0.5">{log.rationale}</div>}
                  </div>
                  <div className="text-right text-slate-600">
                    <span className="chip">{log.actor_role}</span>
                    <div className="mt-1">{formatIST(log.created_at)}</div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      ) : cmdTab === "performance" ? (
        <div className="space-y-4">
          <div className="row">
            <h2>Coordination, response, fairness &amp; latency evaluation</h2>
            <button type="button" className="text-sm" onClick={() => setCmdTab("overview")}>
              Back to Command overview
            </button>
          </div>
          <EvaluationDashboardPanel
            incidentId={incId}
            missions={state.missions}
            allocationRuns={state.allocation_runs || []}
          />
        </div>
      ) : cmdTab === "coverage" || cmdTab === "community_checks" ? (
        <CommunityChecksPanel
          incidentId={incId}
          incidentCenter={{
            lat: state.incident.center_lat ?? viewport.lat,
            lon: state.incident.center_lon ?? viewport.lon,
            zoom: viewport.zoom,
          }}
          layers={layers}
          live={live}
          syncSeq={syncSeq}
          refresh={refresh}
          onSelectIncident={onSelectIncident}
          onErr={onErr}
        />
      ) : cmdTab === "plan_changes" ? (
        <div className="space-y-5">
          <PlanChangesPanel
            incidentId={incId}
            incidentCenter={{
              lat: state.incident.center_lat ?? viewport.lat,
              lon: state.incident.center_lon ?? viewport.lon,
              zoom: viewport.zoom,
            }}
            live={live}
            syncSeq={syncSeq}
            invalidationSeq={invalidationSeq}
            connectionState={connectionState}
            refresh={refresh}
            onSelectIncident={onSelectIncident}
            onErr={onErr}
          />
          <RouteComparisonPanel
            incidentId={incId}
            centerLat={state.incident.center_lat}
            centerLon={state.incident.center_lon}
            connectionState={connectionState}
            invalidationSeq={invalidationSeq}
            onChanged={refresh}
            onErr={onErr}
          />
        </div>
      ) : cmdTab === "sos_verification" ? (
        <SosVerificationPanel
          incidentId={incId}
          incidentCenter={{
            lat: state.incident.center_lat ?? viewport.lat,
            lon: state.incident.center_lon ?? viewport.lon,
            zoom: viewport.zoom,
          }}
          live={live}
          syncSeq={syncSeq}
          refresh={refresh}
          onSelectIncident={onSelectIncident}
          onErr={onErr}
        />
      ) : cmdTab === "ps24_exercise" ? (
        <GuidedExercisePanel role={userRole} sources={sources} />
      ) : (
        <CommandOverviewView
          state={state}
          unassigned={unassigned}
          manifest={manifest}
          layers={layers}
          live={live}
          connectionState={connectionState}
          lastSynced={lastSynced}
          sources={sources}
          viewport={viewport}
          userRole={userRole}
          toggles={toggles}
          onToggleLayers={setToggles}
          selectedCaseId={selectedCaseId}
          onSelectCase={setSelectedCaseId}
          selectedFeatureUid={selectedFeatureUid}
          onSelectFeature={(uid) => setSelectedFeatureUid(uid)}
          queueFilter={queueFilter}
          onQueueFilterChange={setQueueFilter}
          intakeSearch={intakeSearch}
          onIntakeSearchChange={setIntakeSearch}
          savedCamera={savedCamera}
          onCameraChange={setSavedCamera}
          onNavigateTab={(t) => setCmdTab(t)}
          onOpenCase={(rid) => {
            setSelectedCaseId(rid);
            setCmdTab("case");
          }}
          onOpenResources={() => onOpenResources?.()}
          onClaimReport={(rid) =>
            void run(() =>
              api(`reports/${rid}/review`, {
                body: { incident_id: incId, rationale: "Claimed to active incident", status: "reviewed" },
              }),
            )
          }
          onConfirmCheck={(reqIds) => {
            const allReqs = Object.values(state.mission_requirements).flat();
            const targets = allReqs.filter((r) => reqIds.includes(r.id));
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
          onDenyCheck={(reqIds) => {
            const allReqs = Object.values(state.mission_requirements).flat();
            const targets = allReqs.filter((r) => reqIds.includes(r.id));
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
          onApproveMission={(missionId, title, version) =>
            setConfirmAction({ kind: "approve_mission", missionId, title, version })
          }
          onComputeRoute={(missionId) =>
            void run(() =>
              api(`missions/${missionId}/compute-route`, {
                body: { origin_lat: state.incident.center_lat, origin_lon: state.incident.center_lon },
              }),
            )
          }
          onAssignTeam={(missionId, missionTitle, missionVersion, teamId, teamName) =>
            setConfirmAction({ kind: "assign_team", missionId, missionTitle, missionVersion, teamId, teamName })
          }
          inspectHandler={inspectFeature}
          inspectedSlot={inspected}
          operationsFormsSlot={operationsFormsSlot}
          sourcesAndEvalSlot={
            <div className="space-y-4">
              <SourcesPanel sources={sources} onImported={refresh} canImport={true} />
              <EvaluationDashboardPanel
                incidentId={incId}
                missions={state.missions}
                allocationRuns={state.allocation_runs || []}
              />
            </div>
          }
        />
      )}

      <ConfirmDialog
        open={Boolean(confirmAction)}
        title={
          confirmAction?.kind === "approve_mission"
            ? `Approve mission "${confirmAction.title}"?`
            : confirmAction
              ? `Assign ${confirmAction.teamName} to "${confirmAction.missionTitle}"?`
              : ""
        }
        message={
          connectionState !== "connected"
            ? "Connection is reconnecting or offline. Confirming now will revalidate latest server revision first."
            : "This action writes an audited operational approval using the current mission version."
        }
        confirmLabel={confirmAction?.kind === "approve_mission" ? "Confirm approval" : "Confirm assignment"}
        onCancel={() => setConfirmAction(null)}
        onConfirm={() => {
          if (!confirmAction) return;
          const act = confirmAction;
          setConfirmAction(null);
          if (connectionState !== "connected") {
            void refresh().then(() =>
              onErr("Revalidated state after reconnection. Review the updated card and confirm again before approving."),
            );
            return;
          }
          if (act.kind === "approve_mission") {
            void run(() =>
              api(`missions/${act.missionId}/approve`, {
                body: { version: act.version, rationale: "Human dispatcher approval" },
              }),
            );
          } else {
            void run(() =>
              api(`missions/${act.missionId}/assign`, {
                body: { team_id: act.teamId, mission_version: act.missionVersion },
              }),
            );
          }
        }}
      />
    </div>
  );
}

export function RescueDesk({
  state,
  manifest,
  layers,
  viewport,
  userRole = "rescue",
  connectionState = "connected",
  invalidationSeq = 0,
  refresh,
  onErr,
}: {
  state: IncidentState;
  manifest: MapManifest | null;
  layers: Record<string, GeoJSON.FeatureCollection>;
  viewport: { lat: number; lon: number; zoom: number };
  userRole?: Role;
  connectionState?: ConnectionHealth;
  invalidationSeq?: number;
  refresh: RefreshFn;
  onErr: (msg: string) => void;
}) {
  const [obsEdge, setObsEdge] = useState("");
  const [obsNotes, setObsNotes] = useState("");
  const [obsStatus, setObsStatus] = useState<"obstructed" | "closed" | "flooded" | "passable">("obstructed");
  const [rescueTab, setRescueTab] = useState<"overview" | "tasks" | "route" | "readiness" | "exercise">("overview");
  const [rescueSheetOpen, setRescueSheetOpen] = useState(false);
  const [declineTarget, setDeclineTarget] = useState<{ id: string; version: number } | null>(null);

  useEffect(() => {
    if (invalidationSeq > 0) setDeclineTarget(null);
  }, [invalidationSeq]);

  async function run(fn: () => Promise<unknown>) {
    onErr("");
    try {
      await fn();
      await refresh();
    } catch (ex) {
      if (ex instanceof ApiError && ex.status === 409) {
        setDeclineTarget(null);
        await refresh();
        onErr("Conflict (409): Assignment or route version changed on server. State refreshed.");
        return;
      }
      onErr(ex instanceof Error ? ex.message : "Action failed");
    }
  }

  const heldAsg = state.assignments.find((a) => a.status === "held");
  const pendingAsg = state.assignments.find((a) => a.status === "pending_ack");
  const activeAsg = state.assignments.find((a) => a.status === "accepted");
  const leadAsg = heldAsg || pendingAsg || activeAsg || state.assignments[0];
  const leadRoute = leadAsg ? state.routes.find((r) => r.id === leadAsg.route_version_id) : undefined;
  const heldCount = state.assignments.filter((a) => a.status === "held").length;
  const ackPendingCount = state.assignments.filter((a) => a.status === "pending_ack").length;

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <Metric label="Total assignments" value={state.assignments.length} unit="tasks" source="verified" />
        <Metric
          label="Pending acknowledgement"
          value={ackPendingCount}
          unit="tasks"
          source={ackPendingCount > 0 ? "verified" : "derived"}
          tone={ackPendingCount > 0 ? "warning" : "default"}
        />
        <Metric
          label="Held assignments"
          value={heldCount}
          unit="tasks"
          source={heldCount > 0 ? "verified" : "derived"}
          tone={heldCount > 0 ? "urgent" : "default"}
        />
      </div>

      <DominantDecisionCard
        eyebrow="Assignment authorization status"
        headline={
          !leadAsg
            ? "No assignment active yet"
            : leadAsg.status === "held"
              ? "Assignment HELD — Do not proceed until cleared"
              : leadAsg.status === "pending_ack"
                ? "Assignment APPROVED by Command — Acknowledgement required"
                : leadAsg.status === "accepted"
                  ? "Assignment APPROVED & ACKNOWLEDGED"
                  : `Assignment ${leadAsg.status.toUpperCase()}`
        }
        detail={
          !leadAsg
            ? "Waiting for Command authorization of an incident mission and accessible route."
            : leadAsg.status === "held"
              ? leadRoute?.invalidated_reason || "Route or field check invalidated; navigation is disabled and completion is blocked until Command replans."
              : leadRoute
                ? `Verified route v${leadRoute.version_num} (${leadRoute.status}): ${Math.round(leadRoute.distance_m)} m. ${leadRoute.safety_note}`
                : "No verified route attached yet; confirm field conditions before moving."
        }
        tone={!leadAsg ? "neutral" : leadAsg.status === "held" ? "urgent" : leadAsg.status === "pending_ack" ? "warning" : "ok"}
        primaryLabel={
          leadAsg?.status === "held"
            ? "Acknowledge hold"
            : leadAsg?.status === "pending_ack"
              ? "Acknowledge assignment"
              : leadAsg?.status === "accepted"
                ? "Record verified arrival"
                : undefined
        }
        onPrimaryAction={
          !leadAsg
            ? undefined
            : () => {
                if (leadAsg.status === "held") {
                  void run(() =>
                    api(`assignments/${leadAsg.id}/acknowledge`, {
                      body: { ack_type: "acknowledge_hold", version: leadAsg.version, notes: "Hold acknowledged by rescue crew" },
                    }),
                  );
                } else if (leadAsg.status === "pending_ack") {
                  void run(() =>
                    api(`assignments/${leadAsg.id}/respond`, {
                      body: { action: "acknowledge", version: leadAsg.version },
                    }),
                  );
                } else if (leadAsg.status === "accepted") {
                  void run(() =>
                    api(`assignments/${leadAsg.id}/respond`, {
                      body: { action: "arrive", version: leadAsg.version, notes: "Team confirmed on-site arrival" },
                    }),
                  );
                }
              }
        }
      />

      <div className="flex flex-wrap gap-1.5 border-b border-slate-200 pb-2" role="tablist" aria-label="Rescue workspace sections">
        {(
          [
            ["overview", "Overview & Dispatch"],
            ["tasks", `Assignments (${state.assignments.length})`],
            ["route", "Route & Road Updates"],
            ["readiness", `Readiness & History (${state.teams.length})`],
            ["exercise", "Guided Exercise (PS24)"],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={rescueTab === key}
            className={`min-h-[42px] px-3 text-xs ${rescueTab === key ? "primary" : ""}`}
            onClick={() => setRescueTab(key)}
          >
            {label}
          </button>
        ))}
      </div>

      {heldCount > 0 && (
        <div role="alert" className="rounded-xl border border-[#B42318] bg-rose-50 p-3 text-xs text-[#B42318] font-semibold">
          Navigation and completion disabled for held assignments: invalidated route paths are excluded from the operational map.
        </div>
      )}

      {rescueTab === "exercise" && <GuidedExercisePanel role={userRole} />}

      {(rescueTab === "overview" || rescueTab === "tasks" || rescueTab === "route") && (
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-5">
      <MapFrame title="Route & hazard view">
        <MapView
          viewport={viewport}
          incident={state.incident}
          incidentId={state.incident.id}
          role={userRole}
          mode={state.incident.title.includes("[DEMO ONLY]") ? "exercise" : "live"}
          manifest={manifest}
          layers={layers}
          state={state}
          title="Rescue route & hazard GIS map"
        />
        {leadRoute && (
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs space-y-1">
            <div className="row">
              <strong>
                Lead route v{leadRoute.version_num} ({leadRoute.status})
              </strong>
              <span>{Math.round(leadRoute.distance_m)} m · {leadRoute.estimated_minutes != null ? `${leadRoute.estimated_minutes} min` : "ETA unavailable"}</span>
            </div>
            <div>{leadRoute.invalidated_reason || leadRoute.safety_note}</div>
          </div>
        )}
      </MapFrame>

      <DetailSheet
        title="Assigned rescue tasks"
        subtitle="Acknowledgement, verified arrival & road reporting"
        openMobile={rescueSheetOpen}
        onOpenMobile={() => setRescueSheetOpen(true)}
        onCloseMobile={() => setRescueSheetOpen(false)}
      >
        {state.assignments.length === 0 ? (
          <EmptyState
            title="No assignments active for your rescue team yet"
            detail="Tasks appear here once Command approves a mission route and assigns your crew."
          />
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
                          onClick={() => setDeclineTarget({ id: a.id, version: a.version })}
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
                  status: obsStatus,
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
            Report field road condition
          </h3>
          <div className="grid sm:grid-cols-3 gap-2">
            <input placeholder="Edge ID (if known)" value={obsEdge} onChange={(e) => setObsEdge(e.target.value)} />
            <select aria-label="Road condition status" value={obsStatus} onChange={(e) => setObsStatus(e.target.value as typeof obsStatus)}>
              <option value="obstructed">Obstructed</option>
              <option value="closed">Closed / Impassable</option>
              <option value="flooded">Flooded</option>
              <option value="passable">Passable (report)</option>
            </select>
            <input required placeholder="Field condition notes" value={obsNotes} onChange={(e) => setObsNotes(e.target.value)} />
          </div>
          <button className="warn">Submit road update</button>
        </form>
      </DetailSheet>
      </div>
      )}

      {(rescueTab === "overview" || rescueTab === "readiness") && (
      <div className="space-y-4">
        <section className="panel space-y-3" aria-label="Team readiness and location consent">
          <h3>Team readiness &amp; GPS freshness (30-min routing window)</h3>
          {state.teams.length === 0 ? (
            <EmptyState title="No rescue teams registered" detail="Command registers incident teams and vehicle capabilities." />
          ) : (
            <div className="grid md:grid-cols-2 gap-3 text-xs">
              {state.teams.map((t) => {
                const ageMin = t.last_fix_at ? Math.round((Date.now() - Date.parse(t.last_fix_at)) / 60000) : null;
                const staleFix = ageMin !== null && ageMin > 30;
                return (
                  <div key={t.id} className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-1">
                    <div className="row">
                      <strong className="text-sm text-[#122F40]">{t.name}</strong>
                      <span className="chip capitalize">{t.status}</span>
                    </div>
                    <div>Role: {t.role_type} · Vehicle: {t.vehicle_type} · Capacity: {t.capacity}</div>
                    <div>
                      Opt-in GPS: {t.sharing_consent ? (t.last_fix_at ? `Active (${formatIST(t.last_fix_at)}${staleFix ? " · Stale >30m" : ""})` : "Consented, awaiting fix") : "Off (privacy preserved)"}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>

        <StatusTimeline
          title="Assignment status timeline"
          entries={state.assignments.map((a) => ({
            id: a.id,
            label: state.missions.find((m) => m.id === a.mission_id)?.title || a.mission_id,
            status: a.status.toUpperCase(),
            detail: a.notes || "Awaiting status update",
            at: a.completed_at || a.acknowledged_at || a.assigned_at,
          }))}
        />
      </div>
      )}

      <ConfirmDialog
        open={Boolean(declineTarget)}
        title="Decline this rescue assignment?"
        message="Command will be notified that your team declined this assignment so another eligible crew can be proposed."
        confirmLabel="Decline assignment"
        destructive={true}
        onCancel={() => setDeclineTarget(null)}
        onConfirm={() => {
          if (!declineTarget) return;
          const t = declineTarget;
          setDeclineTarget(null);
          void run(() =>
            api(`assignments/${t.id}/respond`, {
              body: { action: "decline", version: t.version, notes: "Team unavailable" },
            }),
          );
        }}
      />
    </div>
  );
}

export function ResourcesDesk({
  state,
  manifest = null,
  layers = {},
  viewport = { lat: 19.27, lon: 73.16, zoom: 11 },
  userRole = "resources",
  connectionState = "connected",
  invalidationSeq = 0,
  refresh,
  onErr,
}: {
  state: IncidentState;
  manifest?: MapManifest | null;
  layers?: Record<string, GeoJSON.FeatureCollection>;
  viewport?: { lat: number; lon: number; zoom: number };
  userRole?: Role;
  connectionState?: ConnectionHealth;
  invalidationSeq?: number;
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
  const [releaseTarget, setReleaseTarget] = useState<{ id: string; version: number } | null>(null);
  const [resTab, setResTab] = useState<"overview" | "stock" | "requests" | "allocation" | "delivery" | "exercise">("overview");
  const [stockConfirm, setStockConfirm] = useState<{
    kind: "reserve" | "issue" | "deliver";
    title: string;
    preview: string;
    onExecute: () => Promise<unknown>;
  } | null>(null);
  const [allocSheetOpen, setAllocSheetOpen] = useState(false);

  const incId = state.incident.id;

  useEffect(() => {
    if (invalidationSeq > 0) {
      setReleaseTarget(null);
      setStockConfirm(null);
      setProposal(null);
    }
  }, [invalidationSeq]);

  async function run(fn: () => Promise<unknown>) {
    onErr("");
    try {
      await fn();
      await refresh();
    } catch (ex) {
      if (ex instanceof ApiError && ex.status === 409) {
        setReleaseTarget(null);
        setStockConfirm(null);
        await refresh();
        onErr("Conflict (409): Reservation or route version changed on server. Inventory and reservations refreshed.");
        return;
      }
      onErr(ex instanceof Error ? ex.message : "Action failed");
    }
  }

  // Exact per-item unserved demand summary (never mixes units or invents unknown quantities)
  const reservedOrIssuedByReq = new Map<string, number>();
  for (const r of state.reservations) {
    if (r.status === "reserved" || r.status === "issued" || r.status === "delivered") {
      reservedOrIssuedByReq.set(r.request_id, (reservedOrIssuedByReq.get(r.request_id) || 0) + Number(r.quantity));
    }
  }
  const unmetLines: string[] = [];
  let unknownReqCount = 0;
  for (const req of state.resource_requests) {
    if (req.status === "fulfilled" || req.status === "cancelled") continue;
    if (req.requested_qty === null) {
      unknownReqCount += 1;
      continue;
    }
    const covered = reservedOrIssuedByReq.get(req.id) || 0;
    const rem = Math.max(0, req.requested_qty - covered);
    if (rem > 0) unmetLines.push(`${req.site_name}: ${rem} ${req.unit} ${req.item_name}`);
  }

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <Metric label="Depots" value={state.depots.length} unit="sites" source={state.depots.length > 0 ? "verified" : "unavailable"} />
        <Metric label="Inventory lots" value={state.inventories.length} unit="lots" source={state.inventories.length > 0 ? "verified" : "unavailable"} />
        <Metric
          label="Unmet site lines"
          value={unmetLines.length}
          unit="items"
          source={unmetLines.length > 0 ? "derived" : "verified"}
          tone={unmetLines.length > 0 ? "warning" : "default"}
        />
        <Metric label="Reservations" value={state.reservations.length} unit="records" source="verified" />
      </div>

      <DominantDecisionCard
        eyebrow="Unserved emergency supply needs"
        headline={
          unmetLines.length > 0 || unknownReqCount > 0
            ? `${unmetLines.length} unmet site line(s)${unknownReqCount > 0 ? ` · ${unknownReqCount} unknown qty` : ""}`
            : state.resource_requests.length === 0
              ? "No verified site resource requests recorded yet"
              : "All recorded site requests currently have reservations or deliveries"
        }
        detail={
          unmetLines.length > 0
            ? unmetLines.slice(0, 4).join(" · ")
            : unknownReqCount > 0
              ? "Requests with unknown quantity require human verification before OR-Tools allocation."
              : "Record depot receipts and site needs below, then run OR-Tools optimization."
        }
        tone={unmetLines.length > 0 ? "warning" : "neutral"}
        primaryLabel="Compute OR-Tools allocation"
        onPrimaryAction={() =>
          void run(async () => {
            const res = await api<NonNullable<typeof proposal>>(`incidents/${incId}/allocate-proposal`, {
              method: "POST",
            });
            setProposal(res);
          })
        }
      />

      <div className="flex flex-wrap gap-1.5 border-b border-slate-200 pb-2" role="tablist" aria-label="Resources workspace views">
        {(
          [
            ["overview", "Overview"],
            ["stock", `Stock & Depots (${state.depots.length})`],
            ["requests", `Requests & Shortages (${unmetLines.length})`],
            ["allocation", "Fair Allocation"],
            ["delivery", `Custody & Delivery (${state.reservations.length})`],
            ["exercise", "Guided Exercise (PS24)"],
          ] as const
        ).map(([k, lbl]) => (
          <button
            key={k}
            type="button"
            role="tab"
            aria-selected={resTab === k}
            className={`min-h-[42px] px-3 text-xs ${resTab === k ? "primary" : ""}`}
            onClick={() => setResTab(k)}
          >
            {lbl}
          </button>
        ))}
      </div>

      {resTab === "exercise" && <GuidedExercisePanel role={userRole} />}

      {(resTab === "overview" || resTab === "stock" || resTab === "requests" || resTab === "delivery") && (
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-5">
        <section className="panel xl:col-span-8 space-y-5">
          <MapView
            viewport={viewport}
            incident={state.incident}
            incidentId={incId}
            role={userRole}
            mode={state.incident.title.includes("[DEMO ONLY]") ? "exercise" : "live"}
            manifest={manifest}
            layers={layers}
            state={state}
            heightClass="h-[340px]"
            title="Depots, facilities & relief route map"
          />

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

        <DetailSheet
          title="Site requests & allocation"
          subtitle="Request entry, OR-Tools proposal & cargo custody"
          openMobile={allocSheetOpen}
          onOpenMobile={() => setAllocSheetOpen(true)}
          onCloseMobile={() => setAllocSheetOpen(false)}
        >
          <div className="row">
            <h3>Requests &amp; solver</h3>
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
              <h3>OR-Tools allocation proposal (Pending — no stock moved yet)</h3>
              {proposal.proposals.map((p) => {
                const invRow = state.inventories.find((inv) => inv.id === p.inventory_id);
                const availNow =
                  invRow && invRow.quantity !== null
                    ? Math.max(0, invRow.quantity - invRow.reserved_qty - invRow.issued_qty)
                    : null;
                const availAfter = availNow !== null ? Math.max(0, availNow - p.quantity) : null;
                const resNow = invRow?.reserved_qty ?? 0;
                return (
                  <div key={p.request_id + p.inventory_id} className="subrow">
                    <span className="text-sm">
                      {p.depot_name} → <strong>{p.site_name}</strong>: {p.quantity} {p.unit} {p.item_name}
                    </span>
                    <button
                      className="primary text-xs"
                      onClick={() =>
                        setStockConfirm({
                          kind: "reserve",
                          title: `Reserve ${p.quantity} ${p.unit} of ${p.item_name}?`,
                          preview: `${p.depot_name} → ${p.site_name}. Free stock: ${availNow ?? "?"} → ${availAfter ?? "?"} · Reserved: ${resNow} → ${resNow + p.quantity}.`,
                          onExecute: () =>
                            api("reservations", {
                              body: {
                                incident_id: incId,
                                request_id: p.request_id,
                                inventory_id: p.inventory_id,
                                quantity: p.quantity,
                              },
                            }),
                        })
                      }
                    >
                      <PackageCheck size={14} className="inline mr-1" />
                      Reserve
                    </button>
                  </div>
                );
              })}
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
                            setStockConfirm({
                              kind: "issue",
                              title: `Issue ${r.quantity} reserved unit(s) to transit?`,
                              preview: `Moves ${r.quantity} unit(s) from Reserved to Issued / In-transit. Once issued, closure holds preserve custody until handoff or return.`,
                              onExecute: () =>
                                api(`reservations/${r.id}/transition`, {
                                  body: { action: "issue", version: r.version, reason: "Dispatched from depot" },
                                }),
                            })
                          }
                        >
                          Issue
                        </button>
                        <button
                          className="text-sm"
                          onClick={() => setReleaseTarget({ id: r.id, version: r.version })}
                        >
                          Release
                        </button>
                      </>
                    )}
                    {r.status === "issued" && (
                      <button
                        className="primary text-xs"
                        onClick={() =>
                          setStockConfirm({
                            kind: "deliver",
                            title: `Confirm delivery of ${r.quantity} in-transit unit(s)?`,
                            preview: `Records verified receipt at destination site and reduces in-transit balance by ${r.quantity} unit(s).`,
                            onExecute: () =>
                              api(`reservations/${r.id}/transition`, {
                                body: { action: "deliver", version: r.version, reason: "Confirmed delivered at site" },
                              }),
                          })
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
        </DetailSheet>
      </div>
      )}

      {(resTab === "overview" || resTab === "allocation" || resTab === "delivery") && (
      <SupplyAllocationPanel
        incidentId={incId}
        depots={state.depots}
        connectionState={connectionState}
        invalidationSeq={invalidationSeq}
        refresh={refresh}
        onErr={onErr}
      />
      )}

      <ConfirmDialog
        open={Boolean(stockConfirm)}
        title={stockConfirm?.title || ""}
        message={stockConfirm?.preview || ""}
        confirmLabel={stockConfirm?.kind === "issue" ? "Confirm issue" : stockConfirm?.kind === "deliver" ? "Confirm delivery" : "Confirm reservation"}
        onCancel={() => setStockConfirm(null)}
        onConfirm={() => {
          if (!stockConfirm) return;
          const act = stockConfirm;
          setStockConfirm(null);
          void run(act.onExecute);
        }}
      />

      <ConfirmDialog
        open={Boolean(releaseTarget)}
        title="Release this stock reservation?"
        message="Releasing returns reserved units to depot free stock so they can be reallocated to another urgent site."
        confirmLabel="Release reservation"
        destructive={true}
        onCancel={() => setReleaseTarget(null)}
        onConfirm={() => {
          if (!releaseTarget) return;
          const t = releaseTarget;
          setReleaseTarget(null);
          void run(() =>
            api(`reservations/${t.id}/transition`, {
              body: { action: "release", version: t.version, reason: "Released by operator" },
            }),
          );
        }}
      />
    </div>
  );
}
