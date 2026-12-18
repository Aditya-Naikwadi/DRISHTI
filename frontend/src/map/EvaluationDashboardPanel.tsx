import { useEffect, useState } from "react";
import { api, formatIST, type Decision, type Finding, type Mission } from "../client";

type PolicyEntry = {
  domain: string;
  source: string;
  owner: string;
  version?: string | null;
  status: string;
  date?: string | null;
  rule: string;
};

type EvalPayload = {
  live_operational: {
    cohort: {
      incident_id: string;
      cutoff_utc: string;
      reports_count: number;
      missions_count: number;
      requests_count: number;
      shipments_count: number;
      missing_due_targets_count: number;
      clock_quality: string;
    };
    better_coordination: {
      duplicate_assignment_rate: number | string;
      missions_with_assignments: number;
      unacknowledged_handoffs: number;
      ownership_gaps: number;
      stale_decisions_rejected: number;
      closure_to_hold_ms_p50: number | string;
      closure_to_hold_ms_p95: number | string;
    };
    faster_response: {
      receipt_to_arrival_median_s: number | string;
      receipt_to_arrival_p90_s: number | string;
      arrived_missions_count: number;
      eligible_missions_count: number;
      unresolved_cases_count: number;
      unresolved_max_wait_s: number;
      receipt_to_first_ack_median_s: number | string;
      review_to_team_accept_median_s: number | string;
    };
    reduced_impact: {
      on_time_fill_rate_pct: number | string;
      due_approved_units: number;
      unmet_unit_hours_by_item: Record<string, number>;
      sites_cut_off: number;
      unserved_urgent_requests: number;
      verified_losses_units: number;
    };
    fairness: {
      eligible_site_fill_rate_min_pp: number | string;
      eligible_site_fill_rate_gap_pp: number | string;
      all_site_fill_rate_min_pp: number | string;
      all_site_fill_rate_gap_pp: number | string;
    };
    technical_reliability: {
      outbox_events_committed: number;
      tile_analysis_p50_ms: number | string;
      tile_analysis_p95_ms: number | string;
      worker_failures: number;
      five_second_poll_disclaimer: string;
    };
  };
};

type ShadowResult = {
  evaluation_run_id: string;
  tab_mode: string;
  shadow_available: boolean;
  paired_differences: {
    comparable: boolean;
    lowest_eligible_coverage_diff_pp?: number | string;
    candidate_coverage_gap_pp?: number | string;
    candidate_baseline_fill_pct?: number | null;
    note?: string;
    outcome_disclaimer?: string;
  };
};

type InspectorResponse = {
  decision: Decision<Record<string, Finding<unknown>>>;
  answers: {
    what_was_observed: string[];
    what_system_calculated: string[];
    what_remains_unknown: string[];
    who_approved_it: string;
    what_change_would_invalidate_it: string[];
  };
};

export function EvaluationDashboardPanel({
  incidentId,
  missions,
  allocationRuns,
}: {
  incidentId: string;
  missions: Mission[];
  allocationRuns: Array<{ id: string; revision: number; solver_status: string; status: string }>;
}) {
  const [tab, setTab] = useState<"live" | "shadow" | "policies">("live");
  const [evalData, setEvalData] = useState<EvalPayload | null>(null);
  const [shadow, setShadow] = useState<ShadowResult | null>(null);
  const [policies, setPolicies] = useState<PolicyEntry[]>([]);
  const [inspectTarget, setInspectTarget] = useState("");
  const [inspectKind, setInspectKind] = useState<"mission" | "allocation">("mission");
  const [inspector, setInspector] = useState<InspectorResponse | null>(null);
  const [err, setErr] = useState("");

  async function loadAll() {
    setErr("");
    try {
      const [ev, pol] = await Promise.all([
        api<EvalPayload>(`incidents/${incidentId}/evaluation`),
        api<{ policies: PolicyEntry[] }>(`incidents/${incidentId}/policies`),
      ]);
      setEvalData(ev);
      setPolicies(pol.policies);
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "Failed to load evaluation metrics");
    }
  }

  useEffect(() => {
    void loadAll();
  }, [incidentId, missions.length, allocationRuns.length]);

  useEffect(() => {
    const id = inspectTarget || (inspectKind === "mission" ? missions[0]?.id : allocationRuns[0]?.id) || "";
    if (!id) {
      setInspector(null);
      return;
    }
    void api<InspectorResponse>(`incidents/${incidentId}/decision-inspector/${inspectKind}/${id}`)
      .then(setInspector)
      .catch(() => setInspector(null));
  }, [incidentId, inspectKind, inspectTarget, missions.length, allocationRuns.length]);

  const live = evalData?.live_operational;

  return (
    <div className="space-y-4">
      <section className="panel space-y-3">
        <div className="row">
          <h2>Decision provenance inspector</h2>
          <div className="flex gap-2 items-center text-xs">
            <select
              value={inspectKind}
              onChange={(e) => {
                setInspectKind(e.target.value as "mission" | "allocation");
                setInspectTarget("");
              }}
            >
              <option value="mission">Mission</option>
              <option value="allocation">Allocation run</option>
            </select>
            <select value={inspectTarget} onChange={(e) => setInspectTarget(e.target.value)}>
              <option value="">Latest</option>
              {inspectKind === "mission"
                ? missions.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.title} ({m.status})
                    </option>
                  ))
                : allocationRuns.map((a) => (
                    <option key={a.id} value={a.id}>
                      Rev {a.revision} ({a.solver_status}/{a.status})
                    </option>
                  ))}
            </select>
          </div>
        </div>

        {!inspector ? (
          <div className="notice text-xs">Select or create a mission or allocation run to inspect provenance.</div>
        ) : (
          <div className="grid md:grid-cols-2 gap-3 text-xs bg-slate-50 border border-slate-200 rounded p-3">
            <div>
              <strong>State:</strong> {inspector.decision.state} · Rev {inspector.decision.revision} ·{" "}
              {formatIST(inspector.decision.computedAt)}
              <div className="mt-2">
                <strong>What was observed?</strong>
                <ul className="list-disc ml-4">
                  {inspector.answers.what_was_observed.map((x, idx) => (
                    <li key={idx}>{x}</li>
                  ))}
                </ul>
              </div>
              <div className="mt-2">
                <strong>What did the system calculate?</strong>
                <ul className="list-disc ml-4">
                  {inspector.answers.what_system_calculated.map((x, idx) => (
                    <li key={idx}>{x}</li>
                  ))}
                </ul>
              </div>
            </div>
            <div>
              <div>
                <strong>What remains unknown?</strong>
                <ul className="list-disc ml-4 text-amber-800">
                  {inspector.answers.what_remains_unknown.map((x, idx) => (
                    <li key={idx}>{x}</li>
                  ))}
                </ul>
              </div>
              <div className="mt-2">
                <strong>Who approved it?</strong>
                <p>{inspector.answers.who_approved_it}</p>
              </div>
              <div className="mt-2">
                <strong>What change would invalidate it?</strong>
                <ul className="list-disc ml-4">
                  {inspector.answers.what_change_would_invalidate_it.map((x, idx) => (
                    <li key={idx}>{x}</li>
                  ))}
                </ul>
              </div>
            </div>
          </div>
        )}
      </section>

      <section className="panel space-y-3">
        <div className="row">
          <h2>Connected results &amp; policy registry</h2>
          <div className="flex gap-1 text-xs">
            <button className={tab === "live" ? "primary" : ""} onClick={() => setTab("live")}>
              Live operational cohort
            </button>
            <button className={tab === "shadow" ? "primary" : ""} onClick={() => setTab("shadow")}>
              Shadow baseline comparison
            </button>
            <button className={tab === "policies" ? "primary" : ""} onClick={() => setTab("policies")}>
              Policy versions ({policies.length})
            </button>
          </div>
        </div>
        {err && <div className="text-xs text-red-700">{err}</div>}

        {tab === "live" && live && (
          <div className="space-y-2 text-xs">
            <div className="bg-slate-50 border border-slate-200 rounded p-2">
              UTC cutoff: {live.cohort.cutoff_utc} · Reports: {live.cohort.reports_count} · Missions:{" "}
              {live.cohort.missions_count} · Requests: {live.cohort.requests_count} · Missing due targets:{" "}
              {live.cohort.missing_due_targets_count}
            </div>
            <div className="grid md:grid-cols-3 gap-2">
              <div className="border border-slate-200 rounded p-2">
                <strong>Coordination</strong>
                <div>Duplicate assignment rate: {String(live.better_coordination.duplicate_assignment_rate)}</div>
                <div>Unacked handoffs: {live.better_coordination.unacknowledged_handoffs}</div>
                <div>Stale rejections: {live.better_coordination.stale_decisions_rejected}</div>
                <div>Closure-to-hold p95: {String(live.better_coordination.closure_to_hold_ms_p95)} ms</div>
              </div>
              <div className="border border-slate-200 rounded p-2">
                <strong>Response (Arrivals != Receipts)</strong>
                <div>Receipt-to-arrival p50: {String(live.faster_response.receipt_to_arrival_median_s)} s</div>
                <div>Verified arrivals: {live.faster_response.arrived_missions_count}/{live.faster_response.eligible_missions_count}</div>
                <div>Receipt-to-ack p50: {String(live.faster_response.receipt_to_first_ack_median_s)} s</div>
                <div>Unresolved cases: {live.faster_response.unresolved_cases_count}</div>
              </div>
              <div className="border border-slate-200 rounded p-2">
                <strong>Impact &amp; fairness</strong>
                <div>On-time fill rate: {String(live.reduced_impact.on_time_fill_rate_pct)}</div>
                <div>Cut-off sites: {live.reduced_impact.sites_cut_off} · Losses: {live.reduced_impact.verified_losses_units}</div>
                <div>Eligible fill gap: {String(live.fairness.eligible_site_fill_rate_gap_pp)} pp</div>
                <div>All-site min fill: {String(live.fairness.all_site_fill_rate_min_pp)} pp</div>
              </div>
            </div>
            <div className="text-slate-600">{live.technical_reliability.five_second_poll_disclaimer}</div>
          </div>
        )}

        {tab === "shadow" && (
          <div className="space-y-2 text-xs">
            <button
              className="primary text-xs"
              onClick={() =>
                void api<ShadowResult>(`incidents/${incidentId}/evaluation/compare-baseline`, { method: "POST" })
                  .then(setShadow)
                  .catch((ex) => setErr(ex instanceof Error ? ex.message : "Shadow comparison failed"))
              }
            >
              Run read-only shadow comparison vs waiting-order baseline
            </button>
            {shadow && (
              <div className="bg-slate-50 border border-slate-200 rounded p-2 space-y-1">
                <div>Run ID: {shadow.evaluation_run_id} ({shadow.tab_mode})</div>
                {shadow.paired_differences.comparable ? (
                  <div>
                    Lowest eligible floor diff (candidate minus baseline):{" "}
                    <strong>{String(shadow.paired_differences.lowest_eligible_coverage_diff_pp)} pp</strong> · Baseline fill:{" "}
                    {shadow.paired_differences.candidate_baseline_fill_pct}%
                  </div>
                ) : (
                  <div>{shadow.paired_differences.note || "Insufficient comparable requests to run baseline diff."}</div>
                )}
                <div className="text-slate-600">{shadow.paired_differences.outcome_disclaimer}</div>
              </div>
            )}
          </div>
        )}

        {tab === "policies" && (
          <div className="space-y-2 text-xs">
            {policies.map((p, idx) => (
              <div key={idx} className="subrow">
                <div>
                  <strong>{p.domain}</strong> · Version: {p.version || "None"} · Status: <strong>{p.status}</strong>
                  <small className="block text-slate-600">
                    Owner: {p.owner} · Source: {p.source} · {p.rule}
                  </small>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
