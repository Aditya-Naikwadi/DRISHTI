import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Download,
  Flag,
  Play,
  Pause,
  RefreshCw,
  Route,
  ShieldAlert,
  StepForward,
  Timer,
} from "lucide-react";
import { ApiError, api, formatIST, type Role, type SourcesStatus } from "../client";
import { SourceBadge } from "../shared";

type BeatDef = {
  beat: number;
  key: string;
  title: string;
  human_required: boolean;
  gate_key?: string;
  actor: string;
  description: string;
};

type SettlementExp = {
  id: string;
  name: string;
  display_name: string;
  crs_calculation: string;
  built_up_m2: number;
  eligible_built_up_m2: number;
  valid_observed_m2: number;
  new_flood_m2: number;
  coverage_pct: number | null;
  overlap_pct: number | null;
  numerator_denominator_coverage: string;
  numerator_denominator_overlap: string;
  sos_count_prev_60m: number;
  recent_field_check: boolean;
  intake_healthy: boolean;
  reporting_window_complete: boolean;
  flag: string;
  flagged: boolean;
  reason: string;
};

type RouteInfo = {
  ok: boolean;
  status: string;
  vehicle_type: string;
  edges: string[];
  edge_names?: string[];
  distance_m: number | null;
  estimated_minutes: number | null;
  uses_bridge?: boolean;
  simulated_restriction?: boolean;
  note?: string;
};

type AllocInfo = {
  solver_status: string;
  objective: string;
  total_stock: number;
  total_demand: number;
  total_allocated: number;
  confirmed_delivered: number;
  allocations: Record<string, number>;
  unmet_demand: Record<string, number>;
  min_reachable_coverage_pct?: number | null;
  all_site_coverage_pct?: number | null;
  credit_from_unissued?: number;
  delta_from_prior?: Record<string, number>;
  note?: string;
};

type RunView = {
  id: string;
  scenario_id: string;
  scenario_version: string;
  mode: "guided_exercise" | "manual_comparison";
  branch: "detour" | "no_route";
  play_state: string;
  current_beat: number;
  pending_gate_key: string | null;
  graph_version: number;
  inventory_version: number;
  evidence_version: number;
  proposal_version: number;
  scenario_time_utc: string;
  started_at: string | null;
  watermark: string;
  issuer: string;
  warning: Record<string, unknown> | null;
  weather: Record<string, unknown> | null;
  flood_layer_loaded: boolean;
  closed_edges: string[];
  pending_bridge_report: Record<string, unknown> | null;
  conflicted_guidance: boolean;
  hold_active: boolean;
  settlements: SettlementExp[];
  sos_count: number;
  verification_request: Record<string, unknown> | null;
  verification_response: Record<string, unknown> | null;
  initial_routes: Record<string, RouteInfo>;
  initial_allocation: AllocInfo | null;
  committed_reservation: {
    allocations: Record<string, number>;
    total_reserved: number;
    confirmed_delivered: number;
    unavailable_for_dispatch: boolean;
    unavailable_reason?: string;
    replaced_previous?: boolean;
  } | null;
  revised_routes: Record<string, RouteInfo>;
  revised_allocation: AllocInfo | null;
  approvals: Record<string, boolean>;
  beats: BeatDef[];
  metrics: {
    coordination_time_ms: number | null;
    draft_planning_time_ms: number | null;
    approved_response_plan_time_ms: number | null;
    route_conflicts: number;
    route_candidates_count: number;
    no_route_count: number;
    missing_acknowledgements: string[];
    resource_coverage: {
      demand: number;
      planned: number;
      reserved: number;
      issued: number;
      confirmed_delivered: number;
      unmet_demand: number;
    };
    reporting_gap: {
      flagged_settlements: number;
      requests_sent: number;
      replies: number;
      confirmed_findings: number;
      unresolved: number;
    };
  };
  events: Array<{
    id: string;
    seq: number;
    beat: number;
    event_type: string;
    actor_role: string | null;
    observed_at: string | null;
    scenario_time: string;
    received_at: string;
    elapsed_ms: number;
    summary: string;
  }>;
  decisions: Array<{
    id: string;
    gate_key: string;
    proposal_version: number;
    actor_role: string;
    decision: string;
    rationale: string;
    decided_at: string;
  }>;
};

type PreflightRes = {
  ok: boolean;
  branch: string;
  checks: Array<{ key: string; label: string; ok: boolean; detail: string }>;
};

type BenchRes = {
  trials_requested: number;
  failures: number;
  cold_start_ms: number;
  cache_status: string;
  graph_nodes: number;
  graph_edges: number;
  hardware: string;
  route_replan: { n: number; p50_ms: number | null; p95_ms: number | null; max_ms: number | null; method?: string };
  combined_route_and_allocation: { n: number; p50_ms: number | null; p95_ms: number | null; max_ms: number | null; method?: string };
  exploratory: boolean;
};

type CompareRes = {
  status: string;
  disclaimer?: string;
  assisted_run_id?: string;
  manual_run_id?: string | null;
  coordination_time?: { manual_ms: number | null; assisted_ms: number | null; speed_diff_ms: number | null; pct_change: number | null };
  draft_planning_time?: { manual_ms: number | null; assisted_ms: number | null; speed_diff_ms: number | null; pct_change: number | null };
  approved_response_plan_time?: { manual_ms: number | null; assisted_ms: number | null; speed_diff_ms: number | null; pct_change: number | null };
};

export function GuidedExercisePanel({
  role,
  sources,
}: {
  role: Role;
  sources?: SourcesStatus | null;
}) {
  const [opMode, setOpMode] = useState<"guided_exercise" | "live_monitor">("guided_exercise");
  const [branch, setBranch] = useState<"detour" | "no_route">("detour");
  const [runMode, setRunMode] = useState<"guided_exercise" | "manual_comparison">("guided_exercise");
  const [runs, setRuns] = useState<Array<{ id: string; mode: string; branch: string; current_beat: number; play_state: string; created_at: string }>>([]);
  const [run, setRun] = useState<RunView | null>(null);
  const [preflight, setPreflight] = useState<PreflightRes | null>(null);
  const [bench, setBench] = useState<BenchRes | null>(null);
  const [compare, setCompare] = useState<CompareRes | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [autoPlaying, setAutoPlaying] = useState(false);
  const [decisionChoice, setDecisionChoice] = useState<"" | "approve" | "edit" | "reject" | "defer">("");
  const [decisionGate, setDecisionGate] = useState("review_coverage_gap");
  const [decisionNote, setDecisionNote] = useState("");
  const [holdChecked, setHoldChecked] = useState(true);
  const [verifyOutcome, setVerifyOutcome] = useState<"observed" | "contradicted" | "unknown">("observed");
  const [manualWest, setManualWest] = useState(20);
  const [manualNorth, setManualNorth] = useState(20);
  const [manualEast, setManualEast] = useState(20);

  const isCommand = role === "admin" || role === "command";

  const loadRuns = useCallback(async () => {
    try {
      const r = await api<{ runs: typeof runs }>("exercise/runs");
      setRuns(r.runs || []);
      if (!run && r.runs && r.runs.length > 0) {
        const latest = await api<RunView>(`exercise/runs/${r.runs[0].id}`);
        setRun(latest);
      }
    } catch {
      // ignore initial empty state
    }
  }, [run]);

  const refreshRun = useCallback(async (rid?: string) => {
    const id = rid || run?.id;
    if (!id) return;
    try {
      const view = await api<RunView>(`exercise/runs/${id}`);
      setRun(view);
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "Failed to refresh run.");
    }
  }, [run?.id]);

  useEffect(() => {
    void loadRuns();
  }, []);

  useEffect(() => {
    if (!run?.id) return;
    const iv = window.setInterval(() => {
      void refreshRun(run.id);
    }, 5000);
    return () => window.clearInterval(iv);
  }, [run?.id, refreshRun]);

  // Suggest next relevant gate for current role without preselecting approval choice
  useEffect(() => {
    if (!run) return;
    if (role === "rescue") {
      if (run.pending_gate_key === "rescue_verify_field") setDecisionGate("rescue_verify_field");
      else if (run.approvals.bridge_closure_confirmed && !run.approvals.revised_rescue_acked) setDecisionGate("revised_rescue_ack");
      else if (run.initial_allocation && !run.approvals.initial_rescue_accepted) setDecisionGate("initial_rescue_accept");
    } else if (role === "resources") {
      if (run.approvals.bridge_closure_confirmed && !run.approvals.revised_resources_approved) setDecisionGate("revised_resources_approve");
      else if (run.initial_allocation && !run.approvals.initial_resources_approved) setDecisionGate("initial_resources_approve");
    } else if (isCommand) {
      if (run.pending_gate_key === "confirm_bridge_closure") setDecisionGate("confirm_bridge_closure");
      else if (run.pending_gate_key === "review_coverage_gap") setDecisionGate("review_coverage_gap");
      else if (run.pending_gate_key === "send_verification") setDecisionGate("send_verification");
      else if (run.pending_gate_key === "review_verification") setDecisionGate("review_verification");
      else if (run.approvals.bridge_closure_confirmed && !run.approvals.revised_command_approved) setDecisionGate("revised_command_approve");
      else if (run.initial_allocation && !run.approvals.initial_command_approved) setDecisionGate("initial_command_approve");
    }
    setDecisionChoice("");
  }, [run?.id, run?.pending_gate_key, run?.proposal_version, role, isCommand]);

  // Auto-play pauses cleanly at every human gate
  useEffect(() => {
    if (!autoPlaying || !run || !isCommand) return;
    if (run.play_state === "waiting_human" || run.play_state === "completed" || run.current_beat >= 10) {
      setAutoPlaying(false);
      return;
    }
    const tm = window.setTimeout(() => {
      void stepOnce();
    }, 900);
    return () => window.clearTimeout(tm);
  }, [autoPlaying, run?.id, run?.current_beat, run?.play_state, isCommand]);

  async function exec(fn: () => Promise<void>) {
    setErr("");
    setBusy(true);
    try {
      await fn();
    } catch (ex) {
      if (ex instanceof ApiError && ex.status === 409) {
        setErr(`Conflict (409): ${ex.message} Refreshing latest state.`);
        if (run?.id) await refreshRun(run.id);
      } else {
        setErr(ex instanceof Error ? ex.message : "Operation failed.");
      }
    } finally {
      setBusy(false);
    }
  }

  async function startNewRun(parentId?: string) {
    await exec(async () => {
      const created = await api<RunView>("exercise/runs", {
        method: "POST",
        body: { mode: runMode, branch, parent_run_id: parentId || null },
      });
      setRun(created);
      setAutoPlaying(false);
      const r = await api<{ runs: typeof runs }>("exercise/runs");
      setRuns(r.runs || []);
    });
  }

  async function stepOnce() {
    if (!run) return;
    await exec(async () => {
      const next = await api<RunView>(`exercise/runs/${run.id}/step`, { method: "POST" });
      setRun(next);
    });
  }

  async function runPreflightCheck() {
    await exec(async () => {
      const p = await api<PreflightRes>(`exercise/preflight?branch=${branch}`);
      setPreflight(p);
    });
  }

  async function simulateBridge() {
    if (!run) return;
    await exec(async () => {
      const next = await api<RunView>(`exercise/runs/${run.id}/bridge-obstruction`, {
        method: "POST",
        body: { notes: "Judge simulated obstruction on Kalyan-Titwala Bridge (both directions pending officer review)" },
      });
      setRun(next);
    });
  }

  async function testEastSos() {
    if (!run) return;
    await exec(async () => {
      const res = await api<{ receipt_id: string; run: RunView }>(`exercise/runs/${run.id}/citizen-sos`, {
        method: "POST",
        body: {
          settlement: "East",
          language: "mr",
          message: "[JUDGE TEST] टिटवाळा पूर्व भागात पाणी भरले आहे, मदतीची गरज आहे.",
          danger_reported: true,
        },
      });
      setRun(res.run);
      // Correlated render acknowledgement back to server
      await api(`exercise/runs/${run.id}/latency-ack`, {
        method: "POST",
        body: { metric_name: "sos_to_command", correlation_id: res.receipt_id, details: { source: "command_ui" } },
      });
    });
  }

  async function submitDecision() {
    if (!run || !decisionChoice) {
      setErr("Select Approve, Edit, Reject, or Defer explicitly. Nothing is preselected.");
      return;
    }
    if (!decisionNote.trim()) {
      setErr("Enter an explicit rationale for this human decision.");
      return;
    }
    await exec(async () => {
      const next = await api<RunView>(`exercise/runs/${run.id}/decide`, {
        method: "POST",
        body: {
          gate_key: decisionGate,
          decision: decisionChoice,
          rationale: decisionNote.trim(),
          expected_proposal_version: run.proposal_version,
          expected_graph_version: run.graph_version,
          expected_inventory_version: run.inventory_version,
          hold_assignments: holdChecked,
          verification_outcome: verifyOutcome,
          manual_allocation: run.mode === "manual_comparison" ? { West: manualWest, North: manualNorth, East: manualEast } : undefined,
        },
      });
      setRun(next);
      setDecisionNote("");
      setDecisionChoice("");
    });
  }

  async function runBench() {
    await exec(async () => {
      const b = await api<BenchRes>(`exercise/benchmark?trials=30&branch=${branch}`, { method: "POST" });
      setBench(b);
    });
  }

  async function loadCompare() {
    if (!run) return;
    await exec(async () => {
      const c = await api<CompareRes>(`exercise/runs/${run.id}/compare`);
      setCompare(c);
    });
  }

  function downloadExport(fmt: "json" | "csv") {
    if (!run) return;
    window.open(`/api/exercise/runs/${run.id}/export?format=${fmt}`, "_blank", "noopener,noreferrer");
  }

  const providers = sources?.providers || {};

  return (
    <div className="space-y-4">
      {/* Mode Switcher & Persistent Watermark */}
      <div className={`rounded-xl border-2 p-3.5 flex flex-wrap items-center justify-between gap-3 ${opMode === "guided_exercise" ? "border-amber-400 bg-amber-50" : "border-teal-400 bg-teal-50"}`}>
        <div className="space-y-0.5">
          <div className="flex flex-wrap items-center gap-2">
            <SourceBadge kind={opMode === "guided_exercise" ? "exercise" : "verified"} label={opMode === "guided_exercise" ? "GUIDED EXERCISE · TRAINING ONLY" : "LIVE MONITOR · READ-ONLY"} />
            <span className="text-xs font-semibold text-slate-700">Kalyan–Titwala, Thane District (Maharashtra)</span>
          </div>
          <p className="text-xs text-slate-700">
            {opMode === "guided_exercise"
              ? "Isolated from emergency services, public messaging, and live inventory. Human approvals never time out or auto-click."
              : "Read-only feed status. Displays no active alert, source unavailable, stale, and outside coverage as distinct states. Never injects exercise data."}
          </p>
        </div>
        <div className="flex flex-wrap gap-1.5">
          <button type="button" className={opMode === "live_monitor" ? "primary text-xs px-3" : "text-xs px-3"} onClick={() => setOpMode("live_monitor")}>
            Live monitor
          </button>
          <button type="button" className={opMode === "guided_exercise" ? "primary text-xs px-3" : "text-xs px-3"} onClick={() => setOpMode("guided_exercise")}>
            Guided exercise
          </button>
        </div>
      </div>

      {err && (
        <div role="alert" className="rounded-xl border border-rose-300 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-900 flex items-center gap-2">
          <AlertTriangle size={16} />
          <span>{err}</span>
        </div>
      )}

      {/* Source Freshness Strip */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-2.5">
        {(["sachet", "imd", "sentinel1", "osm"] as const).map((k) => {
          const p = (providers as Record<string, { status?: string; live_state?: string; reason?: string; observed_at?: string | null; fetched_at?: string | null }>)[k];
          const label = k === "sachet" ? "NDMA SACHET (CAP/RSS)" : k === "imd" ? "IMD Weather" : k === "sentinel1" ? "Copernicus GFM / S1" : "OSM Road Graph";
          const st = p?.live_state || p?.status || "source_unavailable";
          const ok = st === "ok";
          return (
            <div key={k} className="rounded-xl border border-slate-200 bg-white p-2.5 text-xs space-y-1">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-[#122F40]">{label}</span>
                <SourceBadge kind={ok ? "verified" : "unavailable"} label={st} />
              </div>
              <div className="text-slate-600 truncate" title={p?.reason || ""}>{p?.reason || (p?.observed_at ? `Observed ${formatIST(p.observed_at)}` : "Awaiting authorized feed")}</div>
            </div>
          );
        })}
      </div>

      {opMode === "live_monitor" ? (
        <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-2 text-sm">
          <h3 className="font-semibold text-[#122F40]">Live monitor (read-only)</h3>
          <p className="text-slate-700">
            Zero simulated alerts or exercise geometry appear here. Configure <code>SACHET_ENABLED=true</code> (valid Maharashtra RSS/XML URL), <code>IMD_ENABLED=true</code>, and <code>COPERNICUS_ENABLED=true</code> in <code>.env</code> for live authorized ingestion.
          </p>
        </div>
      ) : (
        <>
          {/* Exercise Controls */}
          <div className="rounded-xl border border-slate-200 bg-white p-3.5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <select className="text-xs border border-slate-300 rounded-lg px-2 py-1.5" value={runMode} onChange={(e) => setRunMode(e.target.value as typeof runMode)}>
                  <option value="guided_exercise">Assisted exercise</option>
                  <option value="manual_comparison">Manual comparison</option>
                </select>
                <select className="text-xs border border-slate-300 rounded-lg px-2 py-1.5" value={branch} onChange={(e) => setBranch(e.target.value as typeof branch)}>
                  <option value="detour">Branch: Rescue detour / truck blocked</option>
                  <option value="no_route">Branch: No-route outcome</option>
                </select>
                {isCommand && (
                  <>
                    <button type="button" className="text-xs px-3" disabled={busy} onClick={runPreflightCheck}>
                      <CheckCircle2 size={14} className="inline mr-1" />Preflight
                    </button>
                    <button type="button" className="primary text-xs px-3" disabled={busy} onClick={() => startNewRun()}>
                      <Play size={14} className="inline mr-1" />Start guided exercise
                    </button>
                    {run && (
                      <>
                        <button type="button" className="text-xs px-3" disabled={busy || run.play_state === "waiting_human"} onClick={stepOnce}>
                          <StepForward size={14} className="inline mr-1" />Step
                        </button>
                        <button type="button" className="text-xs px-3" disabled={busy} onClick={() => setAutoPlaying((v) => !v)}>
                          {autoPlaying ? <><Pause size={14} className="inline mr-1" />Pause</> : <><Play size={14} className="inline mr-1" />Auto-play</>}
                        </button>
                        <button type="button" className="text-xs px-3" disabled={busy} onClick={() => startNewRun(run.id)}>
                          <RefreshCw size={14} className="inline mr-1" />Restart as new run
                        </button>
                      </>
                    )}
                  </>
                )}
              </div>
              {runs.length > 0 && (
                <select
                  className="text-xs border border-slate-300 rounded-lg px-2 py-1.5"
                  value={run?.id || ""}
                  onChange={(e) => e.target.value && void refreshRun(e.target.value)}
                >
                  {runs.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.id.slice(-8)} · {r.mode === "manual_comparison" ? "manual" : "assisted"} · {r.branch} · beat {r.current_beat}/10
                    </option>
                  ))}
                </select>
              )}
            </div>

            {/* Judge Controls */}
            {run && (
              <div className="flex flex-wrap items-center gap-2 border-t border-slate-200 pt-2.5">
                <span className="text-xs font-semibold text-slate-600">Judge controls:</span>
                <button type="button" className="warn text-xs px-3" disabled={busy} onClick={simulateBridge}>
                  <ShieldAlert size={14} className="inline mr-1" />Simulate bridge obstruction
                </button>
                <button type="button" className="text-xs px-3" disabled={busy} onClick={testEastSos}>
                  <Flag size={14} className="inline mr-1" />Test East SOS arrival
                </button>
                {isCommand && (
                  <button type="button" className="text-xs px-3" disabled={busy} onClick={() => exec(async () => {
                    const next = await api<RunView>(`exercise/runs/${run.id}/toggle-reporting-window`, {
                      method: "POST",
                      body: { reporting_window_complete: !run.settlements[0]?.reporting_window_complete, intake_healthy: true },
                    });
                    setRun(next);
                  })}>
                    Toggle incomplete reporting window
                  </button>
                )}
                <button type="button" className="text-xs px-3" onClick={() => downloadExport("json")}>
                  <Download size={14} className="inline mr-1" />Export JSON
                </button>
                <button type="button" className="text-xs px-3" onClick={() => downloadExport("csv")}>
                  Export CSV
                </button>
              </div>
            )}
          </div>

          {/* Preflight Result */}
          {preflight && (
            <div className="rounded-xl border border-slate-200 bg-white p-3 space-y-2">
              <div className="flex items-center justify-between text-xs font-semibold text-[#122F40]">
                <span>Preflight check ({preflight.branch} branch)</span>
                <SourceBadge kind={preflight.ok ? "verified" : "unavailable"} label={preflight.ok ? "All checks passed" : "Check failed"} />
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-1.5 text-xs">
                {preflight.checks.map((c) => (
                  <div key={c.key} className={`rounded border px-2 py-1 ${c.ok ? "border-teal-200 bg-teal-50/50" : "border-rose-300 bg-rose-50"}`}>
                    <strong>{c.ok ? "PASS" : "FAIL"}</strong> {c.label}: <span className="text-slate-600">{c.detail}</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {run && (
            <>
              {/* 10-Beat Timeline */}
              <div className="rounded-xl border border-slate-200 bg-white p-3.5 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <span className="font-semibold text-[#122F40]">
                    Run {run.id} · Beat {run.current_beat}/10 · State: <code>{run.play_state}</code> · graph v{run.graph_version} · inv v{run.inventory_version} · prop v{run.proposal_version}
                  </span>
                  <span className="text-slate-600">Scenario time: {formatIST(run.scenario_time_utc)}</span>
                </div>
                <div className="grid grid-cols-2 md:grid-cols-5 gap-1.5">
                  {run.beats.map((b) => {
                    const done = run.current_beat > b.beat;
                    const active = run.current_beat === b.beat;
                    return (
                      <div key={b.beat} className={`rounded-lg border p-2 text-xs ${active ? "border-[#006B60] bg-teal-50" : done ? "border-slate-300 bg-slate-50" : "border-slate-200 bg-white opacity-70"}`}>
                        <div className="font-semibold text-[#122F40]">{b.beat}. {b.title}</div>
                        <div className="text-[11px] text-slate-600">{b.human_required ? `Human: ${b.actor}` : "Automatic"}</div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Conflicted Guidance / Pending Bridge Banner */}
              {run.conflicted_guidance && (
                <div role="alert" className="rounded-xl border-2 border-[#B42318] bg-rose-50 p-3.5 text-sm text-rose-950 space-y-1">
                  <div className="font-semibold">CONFLICTED GUIDANCE · PENDING BRIDGE OBSTRUCTION REPORT</div>
                  <div>Previous routes crossing <code>br_kalyan_titwala_e</code> / <code>br_kalyan_titwala_w</code> are unusable for navigation. The bridge is NOT officially closed and pending reservations are RETAINED until an authorized officer confirms.</div>
                </div>
              )}

              {/* Settlement Exposure & Coverage Gap */}
              {run.settlements.length > 0 && (
                <div className="rounded-xl border border-slate-200 bg-white p-3.5 space-y-2">
                  <h3 className="text-sm font-semibold text-[#122F40]">Settlement exposure (projected UTM 43N / EPSG:32643)</h3>
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5 text-xs">
                    {run.settlements.map((s) => (
                      <div key={s.id} className={`rounded-xl border p-3 space-y-1 ${s.flagged ? "border-amber-400 bg-amber-50" : "border-slate-200 bg-slate-50"}`}>
                        <div className="flex items-center justify-between">
                          <span className="font-semibold text-sm text-[#122F40]">{s.name}</span>
                          <SourceBadge kind={s.flagged ? "unavailable" : "derived"} label={s.flagged ? "Verification suggested" : s.flag} />
                        </div>
                        <div className="text-slate-800 font-medium">{s.flag}</div>
                        <div className="text-slate-600">Valid coverage: <strong>{s.coverage_pct ?? "Unknown"}%</strong> ({s.numerator_denominator_coverage})</div>
                        <div className="text-slate-600">Flood overlap: <strong>{s.overlap_pct ?? "Unknown"}%</strong> ({s.numerator_denominator_overlap})</div>
                        <div className="text-slate-600">SOS (prev 60m): <strong>{s.sos_count_prev_60m}</strong></div>
                        <div className="text-[11px] text-slate-600">{s.reason}</div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Human Decision Gate (Never preselected) */}
              <div className="rounded-xl border-2 border-slate-300 bg-white p-3.5 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-[#122F40]">Human approval gate ({role.toUpperCase()} desk)</h3>
                  <span className="text-xs text-slate-600">Bound to prop v{run.proposal_version} · graph v{run.graph_version} · inv v{run.inventory_version}</span>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-2 text-xs">
                  <select className="border border-slate-300 rounded-lg px-2 py-1.5" value={decisionGate} onChange={(e) => setDecisionGate(e.target.value)}>
                    <option value="review_coverage_gap">Command: Review East coverage gap</option>
                    <option value="send_verification">Command: Send verification request</option>
                    <option value="rescue_verify_field">Rescue: Record field verification</option>
                    <option value="review_verification">Command: Review verification response</option>
                    <option value="initial_command_approve">Command: Approve initial plan</option>
                    <option value="initial_rescue_accept">Rescue: Accept initial assignment</option>
                    <option value="initial_resources_approve">Resources: Approve initial reservation</option>
                    <option value="confirm_bridge_closure">Command: Confirm/reject bridge closure</option>
                    <option value="revised_command_approve">Command: Approve revised plan</option>
                    <option value="revised_rescue_ack">Rescue: Acknowledge & accept revised plan</option>
                    <option value="revised_resources_approve">Resources: Approve/reject replacement booking</option>
                  </select>
                  <select className="border border-slate-300 rounded-lg px-2 py-1.5" value={decisionChoice} onChange={(e) => setDecisionChoice(e.target.value as typeof decisionChoice)}>
                    <option value="">-- Select action (not preselected) --</option>
                    <option value="approve">Approve / Confirm</option>
                    <option value="edit">Edit and review again</option>
                    <option value="reject">Reject with reason</option>
                    <option value="defer">Defer</option>
                  </select>
                  <input className="border border-slate-300 rounded-lg px-2 py-1.5" placeholder="Required rationale" value={decisionNote} onChange={(e) => setDecisionNote(e.target.value)} />
                </div>
                {decisionGate === "confirm_bridge_closure" && (
                  <label className="flex items-center gap-2 text-xs text-slate-700">
                    <input type="checkbox" checked={holdChecked} onChange={(e) => setHoldChecked(e.target.checked)} />
                    Explicitly hold affected assignments on closure confirmation (pending kit bookings remain retained, not released).
                  </label>
                )}
                {decisionGate === "rescue_verify_field" && (
                  <select className="text-xs border border-slate-300 rounded-lg px-2 py-1.5" value={verifyOutcome} onChange={(e) => setVerifyOutcome(e.target.value as typeof verifyOutcome)}>
                    <option value="observed">Observed</option>
                    <option value="contradicted">Contradicted</option>
                    <option value="unknown">Unknown</option>
                  </select>
                )}
                {run.mode === "manual_comparison" && (decisionGate === "initial_command_approve" || decisionGate === "revised_command_approve") && (
                  <div className="flex flex-wrap gap-2 text-xs items-center">
                    <span>Manual 60-kit split:</span>
                    <label>West <input type="number" className="w-14 border rounded px-1" value={manualWest} onChange={(e) => setManualWest(Number(e.target.value))} /></label>
                    <label>North <input type="number" className="w-14 border rounded px-1" value={manualNorth} onChange={(e) => setManualNorth(Number(e.target.value))} /></label>
                    <label>East <input type="number" className="w-14 border rounded px-1" value={manualEast} onChange={(e) => setManualEast(Number(e.target.value))} /></label>
                  </div>
                )}
                <button type="button" className="primary text-xs px-4" disabled={busy || !decisionChoice} onClick={submitDecision}>
                  Record human decision
                </button>
              </div>

              {/* Before / After Route & 60-Kit Allocation */}
              {(run.initial_allocation || Object.keys(run.initial_routes || {}).length > 0 || run.revised_allocation) && (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
                  <div className="rounded-xl border border-slate-200 bg-white p-3.5 space-y-2">
                    <div className="font-semibold text-sm text-[#122F40] flex items-center gap-1.5"><Route size={15} />Route comparison (active vs revised)</div>
                    {Object.entries(Object.keys(run.revised_routes || {}).length > 0 ? run.revised_routes : run.initial_routes || {}).map(([k, r]) => (
                      <div key={k} className={`rounded-lg border p-2 ${r.ok ? "border-teal-200 bg-teal-50/40" : "border-rose-300 bg-rose-50"}`}>
                        <div className="font-semibold">{k}: {r.status}</div>
                        {r.ok ? (
                          <div className="text-slate-600">{r.distance_m} m · {r.estimated_minutes} min · {r.edge_names?.join(" → ")} {r.simulated_restriction ? "(simulated vehicle limit)" : ""}</div>
                        ) : (
                          <div className="text-rose-800">{r.note}</div>
                        )}
                      </div>
                    ))}
                  </div>
                  <div className="rounded-xl border border-slate-200 bg-white p-3.5 space-y-2">
                    <div className="font-semibold text-sm text-[#122F40]">60-kit food allocation ledger (OR-Tools CP-SAT)</div>
                    {run.committed_reservation && (
                      <div className={`rounded-lg border p-2 ${run.committed_reservation.unavailable_for_dispatch ? "border-amber-400 bg-amber-50" : "border-teal-300 bg-teal-50"}`}>
                        <div className="font-semibold">
                          Committed booking: {JSON.stringify(run.committed_reservation.allocations)} (confirmed delivered: {run.committed_reservation.confirmed_delivered})
                        </div>
                        {run.committed_reservation.unavailable_for_dispatch && (
                          <div className="text-amber-900">{run.committed_reservation.unavailable_reason}</div>
                        )}
                      </div>
                    )}
                    {run.initial_allocation && (
                      <div className="rounded-lg border border-slate-200 bg-slate-50 p-2">
                        Initial draft ({run.initial_allocation.solver_status}): {JSON.stringify(run.initial_allocation.allocations)} · unmet: {JSON.stringify(run.initial_allocation.unmet_demand)}
                      </div>
                    )}
                    {run.revised_allocation && (
                      <div className="rounded-lg border border-sky-300 bg-sky-50 p-2">
                        Revised counterfactual ({run.revised_allocation.solver_status}): {JSON.stringify(run.revised_allocation.allocations)} · unmet: {JSON.stringify(run.revised_allocation.unmet_demand)} · credit from unissued: {run.revised_allocation.credit_from_unissued ?? 0}
                      </div>
                    )}
                    <div className="text-[11px] text-slate-600">Medicine, water, and hygiene kits remain labelled planning-only until ledgers/units are tested.</div>
                  </div>
                </div>
              )}

              {/* Metrics, Benchmark & Manual Comparison */}
              <div className="rounded-xl border border-slate-200 bg-white p-3.5 space-y-2.5 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="font-semibold text-sm text-[#122F40] flex items-center gap-1.5"><Timer size={15} />Metrics, latency benchmark & manual comparison</div>
                  <div className="flex gap-2">
                    {isCommand && <button type="button" className="text-xs px-2.5" disabled={busy} onClick={runBench}><Activity size={13} className="inline mr-1" />Run n=30 benchmark</button>}
                    <button type="button" className="text-xs px-2.5" disabled={busy} onClick={loadCompare}>Compare vs manual</button>
                  </div>
                </div>
                <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
                  <div className="rounded border p-2">Draft plan: <strong>{run.metrics.draft_planning_time_ms ?? "—"} ms</strong></div>
                  <div className="rounded border p-2">Coordination: <strong>{run.metrics.coordination_time_ms ?? "—"} ms</strong></div>
                  <div className="rounded border p-2">Approved plan: <strong>{run.metrics.approved_response_plan_time_ms ?? "—"} ms</strong></div>
                  <div className="rounded border p-2">Route conflicts: <strong>{run.metrics.route_conflicts}</strong> / {run.metrics.route_candidates_count}</div>
                </div>
                {bench && (
                  <div className="rounded border border-teal-200 bg-teal-50/40 p-2">
                    Warm-run benchmark (n={bench.route_replan.n}, cold start {bench.cold_start_ms} ms, failures={bench.failures}, {bench.cache_status}, {bench.hardware}):
                    route p50={bench.route_replan.p50_ms} ms / p95={bench.route_replan.p95_ms} ms ({bench.route_replan.method});
                    combined p50={bench.combined_route_and_allocation.p50_ms} ms / p95={bench.combined_route_and_allocation.p95_ms} ms.
                  </div>
                )}
                {compare && (
                  <div className="rounded border border-slate-200 bg-slate-50 p-2">
                    Comparison status: <strong>{compare.status}</strong>
                    {compare.manual_run_id ? ` (manual=${compare.manual_run_id}, diff coord=${compare.coordination_time?.speed_diff_ms ?? "—"} ms / ${compare.coordination_time?.pct_change ?? "—"}%)` : ""}
                    {compare.disclaimer && <div className="text-[11px] text-slate-600">{compare.disclaimer}</div>}
                  </div>
                )}
              </div>

              {/* Chronological Event Timeline (4 distinct timestamps) */}
              <div className="rounded-xl border border-slate-200 bg-white p-3.5 space-y-2 text-xs">
                <div className="font-semibold text-sm text-[#122F40]">Chronological event log (anonymized, preserved across restarts)</div>
                <div className="max-h-56 overflow-y-auto divide-y divide-slate-100">
                  {run.events.map((e) => (
                    <div key={e.id} className="py-1.5 flex flex-wrap justify-between gap-2">
                      <div>
                        <strong>#{e.seq} [B{e.beat}]</strong> {e.summary} <span className="text-slate-500">({e.actor_role || "system"})</span>
                      </div>
                      <div className="text-[11px] text-slate-500 tabular-nums">
                        obs:{e.observed_at ? e.observed_at.slice(11, 19) : "—"} · sc:{e.scenario_time.slice(11, 19)} · rx:{e.received_at.slice(11, 19)} · +{Math.round(e.elapsed_ms)}ms
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </>
          )}
        </>
      )}
    </div>
  );
}
