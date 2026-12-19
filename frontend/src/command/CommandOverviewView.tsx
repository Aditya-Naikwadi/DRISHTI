import { useMemo, useState, type ReactNode } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Compass,
  Database,
  FileWarning,
  Layers,
  Map as MapIcon,
  Navigation,
  Satellite,
  Search,
  ShieldAlert,
  ShieldCheck,
  Users,
} from "lucide-react";
import {
  formatIST,
  type CitizenReportItem,
  type IncidentState,
  type InspectPayload,
  type MapManifest,
  type Role,
  type SourcesStatus,
} from "../client";
import type { ConnectionHealth } from "../syncStore";
import { MapView, type LayerToggles } from "../map/MapView";
import type { LayerId, MapListFeature } from "../map/layerRegistry";
import { SecondaryDrawer, SourceBadge } from "../shared";
import { computeCommandMetrics, formatDurationCompact } from "./commandLogic";

export type CommandNavTarget =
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
  | "plan_changes"
  | "sos_verification";

export type OverviewQueueFilter = "all" | "urgent" | "unreviewed" | "held";

export function CommandOverviewView({
  state,
  unassigned,
  manifest,
  layers,
  live,
  connectionState,
  lastSynced,
  sources,
  viewport,
  userRole,
  toggles,
  onToggleLayers,
  selectedCaseId,
  onSelectCase,
  selectedFeatureUid,
  onSelectFeature,
  queueFilter,
  onQueueFilterChange,
  intakeSearch,
  onIntakeSearchChange,
  savedCamera,
  onCameraChange,
  onNavigateTab,
  onOpenCase,
  onOpenResources,
  onClaimReport,
  onConfirmCheck,
  onDenyCheck,
  onApproveMission,
  onComputeRoute,
  onAssignTeam,
  inspectHandler,
  inspectedSlot,
  operationsFormsSlot,
  sourcesAndEvalSlot,
}: {
  state: IncidentState;
  unassigned: CitizenReportItem[];
  manifest: MapManifest | null;
  layers: Record<string, GeoJSON.FeatureCollection>;
  live: boolean;
  connectionState: ConnectionHealth;
  lastSynced: string | null;
  sources: SourcesStatus | null;
  viewport: { lat: number; lon: number; zoom: number };
  userRole: Role;
  toggles: LayerToggles;
  onToggleLayers: (next: LayerToggles) => void;
  selectedCaseId: string;
  onSelectCase: (id: string) => void;
  selectedFeatureUid: string;
  onSelectFeature: (uid: string, feat: MapListFeature | null) => void;
  queueFilter: OverviewQueueFilter;
  onQueueFilterChange: (next: OverviewQueueFilter) => void;
  intakeSearch: string;
  onIntakeSearchChange: (q: string) => void;
  savedCamera: { center: [number, number]; zoom: number; bearing: number; pitch: number } | null;
  onCameraChange: (cam: { center: [number, number]; zoom: number; bearing: number; pitch: number }) => void;
  onNavigateTab: (tab: CommandNavTarget) => void;
  onOpenCase: (reportId: string) => void;
  onOpenResources: () => void;
  onClaimReport: (reportId: string) => void;
  onConfirmCheck: (reqIds: string[]) => void;
  onDenyCheck: (reqIds: string[]) => void;
  onApproveMission: (missionId: string, title: string, version: number) => void;
  onComputeRoute: (missionId: string) => void;
  onAssignTeam: (missionId: string, title: string, version: number, teamId: string, teamName: string) => void;
  inspectHandler: (q: { cellId?: string; edgeId?: string; assetId?: string; hazardId?: string }) => void;
  inspectedSlot: InspectPayload | null;
  operationsFormsSlot: ReactNode;
  sourcesAndEvalSlot: ReactNode;
}) {
  const [mobileSurface, setMobileSurface] = useState<"map" | "queue">("map");
  const [showDataDrawer, setShowDataDrawer] = useState(false);
  const [showActivityDrawer, setShowActivityDrawer] = useState(false);
  const [showExercisePlanner, setShowExercisePlanner] = useState(false);

  const isExercise = state.incident.title.includes("[DEMO ONLY]") || state.incident.title.toLowerCase().includes("exercise");

  const { metrics, elevatedHoldReason, heldMissionTitles, unmetItems } = useMemo(
    () => computeCommandMetrics({ state, unassigned, manifest, sources, layers }),
    [layers, manifest, sources, state, unassigned],
  );

  const allReports = useMemo(() => [...unassigned, ...state.reports], [state.reports, unassigned]);
  const pendingIntakeCount = useMemo(
    () => allReports.filter((r) => r.status !== "resolved").length,
    [allReports],
  );

  const responseQueue = useMemo(() => {
    const items: Array<{
      uid: string;
      kind: "report" | "check" | "hold";
      title: string;
      urgencyLabel: string;
      urgencyTone: "urgent" | "warning" | "neutral";
      accessNote: string;
      uncertaintyNote: string;
      reportId?: string;
      missionId?: string;
      mapFeatureUid?: string;
      primaryLabel: string;
      onPrimary: () => void;
    }> = [];

    for (const a of state.assignments.filter((asg) => asg.status === "held")) {
      const m = state.missions.find((mis) => mis.id === a.mission_id);
      const rv = state.routes.find((r) => r.id === a.route_version_id);
      items.push({
        uid: `hold:${a.id}`,
        kind: "hold",
        title: m ? `HELD: ${m.title}` : `Held assignment ${a.id}`,
        urgencyLabel: m?.urgency ? `${m.urgency} · HELD` : "HELD",
        urgencyTone: "urgent",
        accessNote: rv?.invalidated_reason || "Route invalidated; obsolete path cleared from active map",
        uncertaintyNote: a.notes || "Revalidation needed before team movement",
        missionId: m?.id,
        primaryLabel: "Open Team Routing & Replan",
        onPrimary: () => onNavigateTab("plan_changes"),
      });
    }

    for (const r of allReports) {
      if (r.status === "resolved") continue;
      const uncertainLoc = r.location_mode === "unknown" || r.latitude == null || r.longitude == null;
      const waitingStr = r.received_at ? formatIST(r.received_at) : "Time unknown";
      items.push({
        uid: `rep:${r.id}`,
        kind: "report",
        title: `${r.help_type.replace("_", " ")} · ${r.landmark || (r.latitude != null ? "GPS fix" : "Location uncertain")}`,
        urgencyLabel: r.danger_reported ? "Immediate danger reported" : r.human_label || r.status,
        urgencyTone: r.danger_reported ? "urgent" : r.incident_id ? "neutral" : "warning",
        accessNote: r.incident_id ? "Assigned to incident intake" : "Unassigned · Waiting claim or triage",
        uncertaintyNote: [
          uncertainLoc ? "Coordinates missing or unverified" : `±${r.accuracy_m ?? "?"} m`,
          r.ai_label ? `Model suggestion: ${r.ai_label}` : "Model unavailable",
          `Received ${waitingStr}`,
        ].join(" · "),
        reportId: r.id,
        mapFeatureUid: r.latitude != null && r.longitude != null ? `reports:${r.id}` : undefined,
        primaryLabel: "Open Case Review",
        onPrimary: () => onOpenCase(r.id),
      });
    }

    for (const chk of state.verification_queue?.checks || []) {
      items.push({
        uid: `chk:${chk.check_key}`,
        kind: "check",
        title: `Field check: ${chk.check_key}`,
        urgencyLabel: `${chk.highest_urgency} · Unblocks ${chk.newly_eligible_count}`,
        urgencyTone: chk.highest_urgency === "critical" ? "urgent" : "warning",
        accessNote: chk.description,
        uncertaintyNote: `Wait since ${formatDurationCompact((Date.now() - Date.parse(chk.oldest_pending_at)) / 1000)} · ${chk.label}`,
        primaryLabel: "Confirm field check",
        onPrimary: () => onConfirmCheck(chk.requirement_ids),
      });
    }

    return items.filter((it) => {
      if (queueFilter === "urgent") return it.urgencyTone === "urgent";
      if (queueFilter === "unreviewed") return it.kind === "report";
      if (queueFilter === "held") return it.kind === "hold" || it.kind === "check";
      return true;
    });
  }, [allReports, onConfirmCheck, onNavigateTab, onOpenCase, queueFilter, state.assignments, state.missions, state.routes, state.verification_queue]);

  const activeSelection = useMemo(() => {
    if (selectedCaseId) {
      const hit = responseQueue.find((q) => q.reportId === selectedCaseId);
      if (hit) return hit;
    }
    if (selectedFeatureUid) {
      const hit = responseQueue.find((q) => q.mapFeatureUid === selectedFeatureUid);
      if (hit) return hit;
    }
    return responseQueue[0] || null;
  }, [responseQueue, selectedCaseId, selectedFeatureUid]);

  const filteredIntake = useMemo(() => {
    const q = intakeSearch.trim().toLowerCase();
    if (!q) return allReports;
    return allReports.filter((r) =>
      `${r.id} ${r.help_type} ${r.message} ${r.landmark || ""} ${r.status}`.toLowerCase().includes(q),
    );
  }, [allReports, intakeSearch]);

  const readyMission = state.missions.find((m) => m.status === "ready");
  const heldBannerDismissedNote = elevatedHoldReason
    ? `${heldMissionTitles.join(", ") || "Mission"}: ${elevatedHoldReason}`
    : null;

  return (
    <div className="space-y-4">
      {/* Prompt 18 Top Incident Strip: name, region, mode, last update, Data sources & Activity */}
      <section
        aria-label="Incident command summary"
        className="rounded-2xl border border-slate-200 bg-white p-4 flex flex-wrap items-center justify-between gap-3"
      >
        <div className="space-y-1 min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-lg font-semibold text-[#122F40] m-0">{state.incident.title}</h2>
            <SourceBadge
              kind={isExercise ? "exercise" : "verified"}
              label={isExercise ? "Exercise Mode" : "Operational Pilot"}
            />
            <span className="chip">{state.incident.area_name || "Kalyan–Titwala"}</span>
          </div>
          <div className="text-xs text-slate-600 flex flex-wrap gap-3">
            <span>Last confirmed update: <strong>{lastSynced ? formatIST(lastSynced) : "Unavailable"}</strong></span>
            <span>Stream: <strong>{live ? "WebSocket connected" : `Polling (${connectionState})`}</strong></span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className="min-h-[44px] px-3 text-sm inline-flex items-center gap-1.5" onClick={() => onNavigateTab("incidents")}>
            <Layers size={15} aria-hidden="true" />
            <span>Incidents</span>
          </button>
          <button
            type="button"
            className="min-h-[44px] px-3 text-sm inline-flex items-center gap-1.5"
            onClick={() => onNavigateTab("sources")}
          >
            <Database size={15} aria-hidden="true" />
            <span>Data sources</span>
          </button>
          <button
            type="button"
            className="min-h-[44px] px-3 text-sm inline-flex items-center gap-1.5"
            onClick={() => onNavigateTab("activity")}
          >
            <Activity size={15} aria-hidden="true" />
            <span>Activity ({state.audit_logs.length})</span>
          </button>
        </div>
      </section>

      {/* Secondary Module Navigation Strip */}
      <nav aria-label="Command specialist modules" className="flex flex-wrap gap-2">
        <button type="button" className="min-h-[44px] px-3 text-xs inline-flex items-center gap-1.5" onClick={() => onNavigateTab("map")}>
          <MapIcon size={14} aria-hidden="true" /> Full Operations Map
        </button>
        <button type="button" className="min-h-[44px] px-3 text-xs inline-flex items-center gap-1.5" onClick={() => onNavigateTab("risk")}>
          <FileWarning size={14} aria-hidden="true" /> Risk &amp; Damage
        </button>
        <button type="button" className="min-h-[44px] px-3 text-xs inline-flex items-center gap-1.5" onClick={() => onNavigateTab("triage")}>
          <ShieldAlert size={14} aria-hidden="true" /> Rescue Triage ({pendingIntakeCount})
        </button>
        <button type="button" className="min-h-[44px] px-3 text-xs inline-flex items-center gap-1.5" onClick={() => onNavigateTab("coverage")}>
          <Users size={14} aria-hidden="true" /> Overlooked Areas
        </button>
        <button type="button" className="min-h-[44px] px-3 text-xs inline-flex items-center gap-1.5" onClick={() => onNavigateTab("evidence")}>
          <Satellite size={14} aria-hidden="true" /> Satellite &amp; Weather
        </button>
        <button type="button" className="min-h-[44px] px-3 text-xs inline-flex items-center gap-1.5" onClick={() => onNavigateTab("approvals")}>
          <ShieldCheck size={14} aria-hidden="true" /> Verification &amp; Approvals
        </button>
        <button type="button" className="min-h-[44px] px-3 text-xs inline-flex items-center gap-1.5" onClick={() => onNavigateTab("routes")}>
          <Navigation size={14} aria-hidden="true" /> Team Routing
        </button>
        <button type="button" className="min-h-[44px] px-3 text-xs inline-flex items-center gap-1.5" onClick={() => onNavigateTab("allocations")}>
          <span>Resource Review</span>
        </button>
        <button type="button" className="min-h-[44px] px-3 text-xs inline-flex items-center gap-1.5" onClick={() => onNavigateTab("performance")}>
          <span>Performance</span>
        </button>
        <button type="button" className="min-h-[44px] px-3 text-xs inline-flex items-center gap-1.5" onClick={() => onNavigateTab("sos_verification")}>
          <span>SOS Verification</span>
        </button>
        <button type="button" className="min-h-[44px] px-3 text-xs inline-flex items-center gap-1.5" onClick={onOpenResources}>
          <span>Open Resources Desk →</span>
        </button>
      </nav>

      {/* Elevated Closure Hold Alert (MUST appear above metrics when a closure invalidates a mission) */}
      {heldBannerDismissedNote && (
        <div
          role="alert"
          className="rounded-2xl border-2 border-[#B42318] bg-rose-50 p-4 flex flex-wrap items-center justify-between gap-3"
        >
          <div className="flex items-start gap-3 min-w-0">
            <AlertTriangle size={22} className="text-[#B42318] shrink-0 mt-0.5" aria-hidden="true" />
            <div className="space-y-1">
              <div className="text-xs font-bold uppercase tracking-wide text-[#B42318]">
                Mission route hold active · Obsolete path cleared
              </div>
              <p className="text-sm font-medium text-[#122F40] m-0">{heldBannerDismissedNote}</p>
            </div>
          </div>
          <button type="button" className="warn text-sm shrink-0" onClick={() => onNavigateTab("plan_changes")}>
            Review Closure &amp; Replan
          </button>
        </div>
      )}

      {/* Compact 4 Metrics with units, definitions, and em-dash + reason when absent */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3" aria-label="Command key metrics">
        {metrics.map((m) => (
          <div
            key={m.id}
            className={`rounded-xl border p-3.5 space-y-1 min-w-0 ${
              m.tone === "urgent"
                ? "border-rose-300 bg-rose-50"
                : m.tone === "warning"
                  ? "border-amber-300 bg-amber-50"
                  : "border-slate-200 bg-white"
            }`}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm font-medium text-[#122F40] truncate">{m.label}</span>
              <SourceBadge kind={m.source} />
            </div>
            <div className="text-2xl font-semibold text-[#122F40] leading-tight">
              {m.value}
              {m.unit && <span className="ml-1.5 text-sm font-normal text-slate-700">{m.unit}</span>}
            </div>
            <div className="text-xs text-slate-600">{m.reason || m.definition}</div>
            {m.detailItems && m.detailItems.length > 0 && (
              <div className="text-xs text-[#122F40] pt-0.5 truncate" title={m.detailItems.join(" · ")}>
                {m.detailItems.slice(0, 2).join(" · ")}
              </div>
            )}
          </div>
        ))}
      </div>

      {/* Expandable Data Sources & Activity Drawers */}
      {showDataDrawer && sourcesAndEvalSlot}
      {showActivityDrawer && (
        <section className="panel space-y-2" aria-label="Incident activity log">
          <div className="row">
            <h3>Recent verified activity ({state.audit_logs.length})</h3>
            <button type="button" className="min-h-[36px] text-xs px-3" onClick={() => setShowActivityDrawer(false)}>
              Close
            </button>
          </div>
          {!state.audit_logs.length ? (
            <p className="text-sm text-slate-600 m-0">No audited actions recorded yet for this incident.</p>
          ) : (
            <div className="max-h-60 overflow-y-auto space-y-1.5 text-xs">
              {state.audit_logs.slice(0, 30).map((log) => (
                <div key={log.id} className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 flex flex-wrap justify-between gap-2">
                  <div>
                    <strong className="text-[#122F40]">{log.action}</strong> ({log.entity_type}: {log.entity_id})
                    {log.rationale && <span className="text-slate-700"> · {log.rationale}</span>}
                  </div>
                  <span className="text-slate-600">{log.actor_role} · {formatIST(log.created_at)}</span>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      {/* Mobile Map / Queue Toggle */}
      <div className="flex lg:hidden items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white p-2">
        <span className="text-xs font-semibold text-[#122F40] px-2">Primary view</span>
        <div className="flex gap-1.5" role="group" aria-label="Mobile overview surface">
          <button
            type="button"
            className={`min-h-[40px] px-3 text-xs ${mobileSurface === "map" ? "primary" : ""}`}
            aria-pressed={mobileSurface === "map"}
            onClick={() => setMobileSurface("map")}
          >
            Geographic Map
          </button>
          <button
            type="button"
            className={`min-h-[40px] px-3 text-xs ${mobileSurface === "queue" ? "primary" : ""}`}
            aria-pressed={mobileSurface === "queue"}
            onClick={() => setMobileSurface("queue")}
          >
            Queue ({responseQueue.length})
          </button>
        </div>
      </div>

      {/* Main 65 / 35 Desktop Split: Geographic Map (left ~65%) + Queue & Teal Next Action (right ~35%) */}
      <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1.85fr)_minmax(0,1fr)] gap-5 items-start">
        <section className={`panel space-y-3 ${mobileSurface === "queue" ? "hidden lg:block" : ""}`}>
          <div className="row">
            <div>
              <h2 className="m-0">Georeferenced situation map</h2>
              <small className="text-slate-600">
                Reflects only georeferenced incident evidence · Coverage: {state.spatial_exposure.coverage_status}
              </small>
            </div>
            <div className="flex flex-wrap gap-2">
              {isExercise && (
                <button
                  type="button"
                  className="min-h-[40px] px-3 text-xs border-amber-400 bg-amber-50 text-amber-950"
                  aria-pressed={showExercisePlanner}
                  onClick={() => setShowExercisePlanner((v) => !v)}
                >
                  {showExercisePlanner ? "Hide Exercise Schematic" : "Exercise Pickup Map"}
                </button>
              )}
              <button type="button" className="min-h-[40px] px-3 text-xs inline-flex items-center gap-1" onClick={() => onNavigateTab("map")}>
                <Compass size={14} aria-hidden="true" />
                Expand workspace
              </button>
            </div>
          </div>

          <MapView
            viewport={viewport}
            incident={state.incident}
            incidentId={state.incident.id}
            role={userRole}
            mode={isExercise ? "exercise" : "live"}
            manifest={manifest}
            layers={layers}
            state={state}
            toggles={toggles}
            onToggle={onToggleLayers}
            selectedFeatureUid={selectedFeatureUid}
            onSelectFeatureUid={(uid, feat) => {
              onSelectFeature(uid, feat);
              if (uid.startsWith("reports:")) {
                onSelectCase(uid.slice("reports:".length));
              }
            }}
            onInspect={inspectHandler}
            initialCamera={savedCamera}
            onCameraChange={onCameraChange}
            heightClass="h-[520px]"
            compact={true}
            title="Command situation map"
          />

          {isExercise && showExercisePlanner && (
            <div className="rounded-xl border-2 border-amber-400 bg-amber-50 p-3 space-y-2 text-xs">
              <div className="font-bold text-amber-950 uppercase">
                Isolated Exercise Schematic · Two-call planner &amp; fictional pickup sites
              </div>
              <p className="text-amber-950 m-0">
                Fictional exercise pickup sites (School, Mill, East bank, West camp, North camp) stay isolated from real Kalyan–Titwala geography.
              </p>
              <button type="button" className="text-xs px-3 min-h-[36px]" onClick={() => onNavigateTab("plan_changes")}>
                Open Bridge-Closure Drill &amp; Plan Changes
              </button>
            </div>
          )}

          {inspectedSlot && (
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs space-y-1">
              <strong>Inspected {inspectedSlot.target}:</strong> {inspectedSlot.note || inspectedSlot.decision_rule || "Loaded from server"}
              {inspectedSlot.cell && (
                <div>
                  New water share: {inspectedSlot.cell.new_water_share != null ? `${inspectedSlot.cell.new_water_share}%` : "Unknown"} ({inspectedSlot.cell.bin_label})
                </div>
              )}
            </div>
          )}
        </section>

        {/* Right 35%: Filterable Response Queue + High-Contrast Teal Next-Action Panel */}
        <aside className={`space-y-4 ${mobileSurface === "map" ? "hidden lg:block" : ""}`}>
          <section className="panel space-y-3" aria-label="Filterable response queue">
            <div className="row">
              <h2 className="m-0">Response queue ({responseQueue.length})</h2>
              <button type="button" className="min-h-[36px] px-2.5 text-xs" onClick={() => onNavigateTab("triage")}>
                Full Triage
              </button>
            </div>

            <div className="flex flex-wrap gap-1.5" role="group" aria-label="Queue filters">
              {(
                [
                  ["all", "All"],
                  ["urgent", "Urgent"],
                  ["unreviewed", "Reports"],
                  ["held", "Holds & Checks"],
                ] as const
              ).map(([key, lbl]) => (
                <button
                  key={key}
                  type="button"
                  aria-pressed={queueFilter === key}
                  onClick={() => onQueueFilterChange(key)}
                  className={`min-h-[36px] px-2.5 py-1 text-xs ${queueFilter === key ? "primary" : ""}`}
                >
                  {lbl}
                </button>
              ))}
            </div>

            {responseQueue.length === 0 ? (
              <p className="text-sm text-slate-600 m-0">No items match the current queue filter.</p>
            ) : (
              <div className="max-h-[320px] overflow-y-auto space-y-2" role="list">
                {responseQueue.slice(0, 40).map((item) => {
                  const isSel = activeSelection?.uid === item.uid;
                  return (
                    <button
                      key={item.uid}
                      type="button"
                      onClick={() => {
                        if (item.reportId) onSelectCase(item.reportId);
                        if (item.mapFeatureUid) onSelectFeature(item.mapFeatureUid, null);
                      }}
                      className={`w-full text-left rounded-xl border p-3 space-y-1 min-h-[48px] ${
                        isSel
                          ? "border-[#006B60] bg-[#E6F2F0]"
                          : item.urgencyTone === "urgent"
                            ? "border-rose-300 bg-rose-50/70"
                            : "border-slate-200 bg-white hover:bg-slate-50"
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-1">
                        <strong className="text-sm text-[#122F40] capitalize">{item.title}</strong>
                        <span
                          className={`text-[11px] font-semibold px-2 py-0.5 rounded-full ${
                            item.urgencyTone === "urgent"
                              ? "bg-rose-100 text-[#B42318]"
                              : item.urgencyTone === "warning"
                                ? "bg-amber-100 text-amber-950"
                                : "bg-slate-100 text-slate-700"
                          }`}
                        >
                          {item.urgencyLabel}
                        </span>
                      </div>
                      <div className="text-xs text-slate-700">{item.accessNote}</div>
                      <div className="text-xs text-slate-500">{item.uncertaintyNote}</div>
                    </button>
                  );
                })}
              </div>
            )}
          </section>

          {/* High-Contrast Teal Next-Action Panel */}
          <section
            aria-label="Next permitted command action"
            className="rounded-2xl border-2 border-[#006B60] bg-white overflow-hidden shadow-xs"
          >
            <div className="bg-[#006B60] text-white px-4 py-3 flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <ShieldCheck size={18} aria-hidden="true" />
                <span className="text-sm font-bold tracking-wide uppercase">Next permitted action</span>
              </div>
              {readyMission && <span className="text-xs bg-white/15 px-2 py-0.5 rounded">1 mission ready</span>}
            </div>
            <div className="p-4 space-y-2.5 text-sm">
              {!activeSelection ? (
                <>
                  <div className="font-semibold text-[#122F40]">No active selection in queue</div>
                  <p className="text-xs text-slate-600 m-0">
                    Select a report, road hold, or feature to inspect its urgency, access, uncertainty, and approved next step.
                  </p>
                  {readyMission && (
                    <button
                      type="button"
                      className="primary w-full inline-flex items-center justify-center gap-1.5"
                      onClick={() => onApproveMission(readyMission.id, readyMission.title, readyMission.version)}
                    >
                      <span>Approve ready mission: {readyMission.title}</span>
                      <ArrowRight size={16} aria-hidden="true" />
                    </button>
                  )}
                </>
              ) : (
                <>
                  <div>
                    <div className="text-xs text-slate-500">Current selection</div>
                    <div className="font-semibold text-[#122F40] capitalize">{activeSelection.title}</div>
                  </div>
                  <div className="grid grid-cols-2 gap-2 text-xs">
                    <div className="rounded-lg bg-slate-50 p-2 border border-slate-200">
                      <span className="text-slate-500 block">Urgency</span>
                      <strong className="text-[#122F40]">{activeSelection.urgencyLabel}</strong>
                    </div>
                    <div className="rounded-lg bg-slate-50 p-2 border border-slate-200">
                      <span className="text-slate-500 block">Access</span>
                      <strong className="text-[#122F40]">{activeSelection.accessNote}</strong>
                    </div>
                  </div>
                  <div className="text-xs text-amber-950 bg-amber-50 border border-amber-200 rounded-lg p-2">
                    <strong>Uncertainty:</strong> {activeSelection.uncertaintyNote}
                  </div>
                  <button
                    type="button"
                    className="primary w-full inline-flex items-center justify-center gap-1.5"
                    onClick={activeSelection.onPrimary}
                  >
                    <span>{activeSelection.primaryLabel}</span>
                    <ArrowRight size={16} aria-hidden="true" />
                  </button>
                </>
              )}
              {unmetItems.length > 0 && (
                <button type="button" className="w-full text-xs min-h-[40px]" onClick={onOpenResources}>
                  Review {unmetItems.length} unfulfilled supply item(s)
                </button>
              )}
            </div>
          </section>
        </aside>
      </div>

      {/* Searchable Citizen Intake with Sticky Pending Count */}
      <section className="panel space-y-3" aria-label="Searchable citizen intake">
        <div className="sticky top-0 z-10 bg-white pb-2 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="m-0">Citizen intake ledger</h2>
            <span className="chip font-semibold">{pendingIntakeCount} pending / unresolved</span>
          </div>
          <label className="min-w-[240px] flex-1 max-w-sm">
            <span className="sr-only">Search citizen intake</span>
            <div className="flex items-center gap-2">
              <Search size={16} className="text-slate-500 shrink-0" aria-hidden="true" />
              <input
                value={intakeSearch}
                onChange={(e) => onIntakeSearchChange(e.target.value)}
                placeholder="Search landmark, message, help type…"
              />
            </div>
          </label>
        </div>

        {filteredIntake.length === 0 ? (
          <div className="notice">No matching citizen reports in current intake view.</div>
        ) : (
          <div className="space-y-2 max-h-80 overflow-y-auto">
            {filteredIntake.map((r) => (
              <article
                key={r.id}
                className={`rounded-xl border p-3 flex flex-wrap items-start justify-between gap-3 ${
                  selectedCaseId === r.id ? "border-[#006B60] bg-[#E6F2F0]" : "border-slate-200 bg-slate-50"
                }`}
              >
                <div className="space-y-1 min-w-0 flex-1">
                  <div className="flex flex-wrap gap-2 items-center text-xs">
                    <strong className="capitalize text-sm text-[#122F40]">{r.help_type.replace("_", " ")}</strong>
                    <span className="chip">{r.status}</span>
                    {r.danger_reported && <span className="text-xs font-bold text-[#B42318]">IMMEDIATE DANGER</span>}
                    <span className="text-slate-600">{r.ai_label ? `Model suggestion: ${r.ai_label}` : "Model unavailable"}</span>
                  </div>
                  <p className="text-sm text-[#122F40] m-0 break-words">{r.message}</p>
                  <small className="block text-xs text-slate-600">
                    {r.landmark || r.location_mode} · Received {formatIST(r.received_at)}
                  </small>
                </div>
                <div className="flex flex-wrap gap-2 shrink-0">
                  {!r.incident_id && (
                    <button type="button" className="text-xs min-h-[40px] px-3" onClick={() => onClaimReport(r.id)}>
                      Claim
                    </button>
                  )}
                  <button
                    type="button"
                    className="primary text-xs min-h-[40px] px-3"
                    onClick={() => {
                      onSelectCase(r.id);
                      onOpenCase(r.id);
                    }}
                  >
                    Inspect case
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      {/* Missions & Team Assignments + Field Setup preserved cleanly */}
      {state.verification_queue && state.verification_queue.checks.length > 0 && (
        <section id="command-verification-checks" className="panel space-y-2">
          <div className="row">
            <h2>Which road check would help most?</h2>
            <span className="chip">Conditional preview only</span>
          </div>
          <div className="space-y-2">
            {state.verification_queue.checks.map((c) => (
              <div key={c.check_key + c.check_type} className="subrow">
                <div>
                  <strong className="uppercase text-xs">{c.highest_urgency}</strong> <strong>{c.check_key}</strong> ({c.check_type})
                  <div className="text-xs text-slate-600">{c.description}</div>
                </div>
                {c.requirement_ids.length > 0 && (
                  <div className="flex gap-1.5">
                    <button type="button" className="primary text-xs min-h-[36px] px-3" onClick={() => onConfirmCheck(c.requirement_ids)}>
                      Confirm
                    </button>
                    <button type="button" className="warn text-xs min-h-[36px] px-3" onClick={() => onDenyCheck(c.requirement_ids)}>
                      Deny
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      {state.missions.length > 0 && (
        <section className="panel space-y-3">
          <h2>Active missions &amp; assignments ({state.missions.length})</h2>
          <div className="grid md:grid-cols-2 gap-3">
            {state.missions.map((m) => {
              const route = state.routes.find((rv) => rv.id === m.active_route_id);
              const isHeld = route && route.status !== "valid";
              return (
                <div key={m.id} className="rounded-xl border border-slate-200 p-3 space-y-2 text-xs">
                  <div className="row">
                    <strong className="text-sm text-[#122F40]">{m.title}</strong>
                    <span className="chip capitalize">{m.urgency} · {m.status}</span>
                  </div>
                  <div>{m.location_name} · Vehicle: {m.required_vehicle} · Headcount: {m.verified_headcount ?? "Unknown"}</div>
                  {route && (
                    <div className={isHeld ? "text-[#B42318] font-semibold" : "text-slate-700"}>
                      {isHeld
                        ? `Route v${route.version_num} INVALIDATED (${route.invalidated_reason || "Hold active"})`
                        : `Route v${route.version_num} (valid): ${Math.round(route.distance_m)} m`}
                    </div>
                  )}
                  <div className="flex flex-wrap gap-2">
                    {m.status === "ready" && (
                      <button type="button" className="primary text-xs min-h-[36px]" onClick={() => onApproveMission(m.id, m.title, m.version)}>
                        Approve mission
                      </button>
                    )}
                    {m.latitude != null && m.longitude != null && state.incident.center_lat != null && (
                      <button type="button" className="text-xs min-h-[36px]" onClick={() => onComputeRoute(m.id)}>
                        Compute route
                      </button>
                    )}
                    {m.status === "approved" &&
                      state.teams
                        .filter((t) => t.status === "available")
                        .map((t) => (
                          <button key={t.id} type="button" className="primary text-xs min-h-[36px]" onClick={() => onAssignTeam(m.id, m.title, m.version, t.id, t.name)}>
                            Assign {t.name}
                          </button>
                        ))}
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      )}

      <SecondaryDrawer
        title="Secondary mission & field setup"
        subtitle="Create missions, register rescue teams, and log road condition checks."
      >
        {operationsFormsSlot}
      </SecondaryDrawer>
    </div>
  );
}
