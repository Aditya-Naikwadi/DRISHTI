import { useEffect, useState } from "react";
import { ApiError, api, formatIST } from "../client";
import { ConfirmDialog } from "../shared";
import type { ConnectionHealth } from "../syncStore";

type SupplySummary = {
  lots: Array<{
    id: string;
    depot_name: string;
    item_name: string;
    category: string;
    unit: string;
    pack_size: number;
    pack_unit?: string | null;
    lot_status: string;
    cold_chain_required: boolean;
    cold_chain_verified: boolean;
    expiry_date?: string | null;
    version: number;
    balances: {
      physically_present: number | null;
      reserved: number;
      in_transit: number;
      delivered: number;
      free_stock: number | null;
      usable: boolean;
      exclusion_reason?: string | null;
    };
  }>;
  requests: Array<{
    id: string;
    site_name: string;
    item_name: string;
    category: string;
    unit: string;
    urgency: string;
    status: string;
    version: number;
    balances: {
      approved_qty: number | null;
      remaining_need: number | null;
      committed_units: number;
      delivered_units: number;
      uncommitted_need: number | null;
      stranded_cargo: Array<{ shipment_id: string; qty: number; reason: string }>;
      at_risk_commitments: Array<{ reason: string; qty: number }>;
    };
  }>;
  vehicles: Array<{
    id: string;
    name: string;
    vehicle_type: string;
    max_payload_g?: number | null;
    max_volume_ml?: number | null;
    cold_chain_capable: boolean;
    status: string;
  }>;
  policies: Array<{
    id: string;
    version_num: number;
    name: string;
    status: string;
    approved_at?: string | null;
    rationale?: string | null;
  }>;
  shipments: Array<{
    id: string;
    request_id: string;
    inventory_id: string;
    reserved_qty: number;
    issued_qty: number;
    delivered_qty: number;
    returned_qty: number;
    status: string;
    custody_holder?: string | null;
    updated_at: string;
    version: number;
  }>;
};

type SolveResult = {
  id: string;
  revision: number;
  solver_status: string;
  is_partial: boolean;
  classification: string;
  solve_ms: number;
  solver_version: string;
  policy_approved: boolean;
  proposals: Array<{
    request_id: string;
    site_name: string;
    depot_name: string;
    vehicle_name?: string | null;
    item_name: string;
    unit: string;
    pack_unit?: string | null;
    pack_size: number;
    proposed_packs: number;
    proposed_units: number;
    projected_coverage_bp: number;
    eta_status?: string | null;
  }>;
  shortfalls: Array<{
    request_id: string;
    site_name: string;
    item_name: string;
    unit: string;
    remaining_need: number;
    committed_units: number;
    proposed_units: number;
    unmet_after_proposal: number;
    blocker: string;
  }>;
  baseline_comparison?: {
    lowest_eligible_coverage_bp: number | null;
    total_projected_fill_pct: number | null;
  };
  independent_verification?: { passed: boolean; errors: string[] };
  metrics?: {
    eligible_site_metrics: { lowest_coverage_bp: number | null; coverage_gap_bp: number | null };
    all_site_metrics: { lowest_coverage_bp: number | null; inaccessible_or_blocked_demand: number };
  };
  version: number;
};

export function SupplyAllocationPanel({
  incidentId,
  depots,
  connectionState = "connected",
  invalidationSeq = 0,
  readOnlyCustody = false,
  refresh,
  onErr,
}: {
  incidentId: string;
  depots: Array<{ id: string; name: string }>;
  connectionState?: ConnectionHealth;
  invalidationSeq?: number;
  readOnlyCustody?: boolean;
  refresh: () => Promise<void>;
  onErr: (msg: string) => void;
}) {
  const [summary, setSummary] = useState<SupplySummary | null>(null);
  const [solveResult, setSolveResult] = useState<SolveResult | null>(null);
  const [vehName, setVehName] = useState("");
  const [vehType, setVehType] = useState("truck");
  const [vehPayloadKg, setVehPayloadKg] = useState("1000");
  const [vehCold, setVehCold] = useState(false);
  const [reserveConfirm, setReserveConfirm] = useState<{ id: string; version: number; preview: string } | null>(null);
  const [returnTarget, setReturnTarget] = useState<{ id: string; version: number; inTransit: number } | null>(null);
  const [returnQty, setReturnQty] = useState("1");
  const [returnCond, setReturnCond] = useState<"usable" | "damaged" | "lost">("usable");
  const [returnReason, setReturnReason] = useState("Physical cargo returned to depot");

  async function loadSummary() {
    try {
      const s = await api<SupplySummary>(`incidents/${incidentId}/supply-summary`);
      setSummary(s);
    } catch (ex) {
      onErr(ex instanceof Error ? ex.message : "Failed to load supply summary");
    }
  }

  useEffect(() => {
    void loadSummary();
  }, [incidentId, invalidationSeq]);

  useEffect(() => {
    if (invalidationSeq > 0) {
      setReserveConfirm(null);
      setReturnTarget(null);
      setSolveResult(null);
    }
  }, [invalidationSeq]);

  async function runAction(fn: () => Promise<unknown>) {
    onErr("");
    try {
      await fn();
      await loadSummary();
      await refresh();
    } catch (ex) {
      if (ex instanceof ApiError && ex.status === 409) {
        setReserveConfirm(null);
        await loadSummary();
        await refresh();
        onErr("Conflict (409): Supply or route version changed on server. Reconciled stock and shipments.");
        return;
      }
      onErr(ex instanceof Error ? ex.message : "Action failed");
    }
  }

  const approvedPolicy = summary?.policies.find((p) => p.status === "approved");
  const draftPolicy = summary?.policies.find((p) => p.status === "draft");

  return (
    <div className="space-y-4">
      <div className="grid lg:grid-cols-2 gap-4">
        <section className="panel">
          <div className="row">
            <h2>Vehicles &amp; fairness policy</h2>
            {!approvedPolicy && !draftPolicy && (
              <button
                className="text-xs"
                onClick={() =>
                  void runAction(() =>
                    api("allocations/policies", {
                      body: { incident_id: incidentId, name: "Equity-first lexicographic policy v1" },
                    }),
                  )
                }
              >
                Create fairness policy
              </button>
            )}
          </div>

          <div className="text-xs bg-slate-50 border border-slate-200 rounded p-2 space-y-1">
            <div>
              Active fairness policy:{" "}
              {approvedPolicy ? (
                <strong>
                  v{approvedPolicy.version_num} {approvedPolicy.name} (Approved {formatIST(approvedPolicy.approved_at)})
                </strong>
              ) : draftPolicy ? (
                <span className="text-amber-800">
                  Draft v{draftPolicy.version_num} requires human approval before reserving stock
                </span>
              ) : (
                <span className="text-slate-600">None configured</span>
              )}
            </div>
            {draftPolicy && !approvedPolicy && (
              <button
                className="primary text-xs"
                onClick={() =>
                  void runAction(() =>
                    api(`allocations/policies/${draftPolicy.id}/approve`, {
                      body: { rationale: "Operator approved lexicographic fairness order" },
                    }),
                  )
                }
              >
                Approve draft policy v{draftPolicy.version_num}
              </button>
            )}
          </div>

          <form
            className="grid sm:grid-cols-2 gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              void runAction(() =>
                api(`incidents/${incidentId}/vehicles`, {
                  body: {
                    name: vehName,
                    depot_id: depots[0]?.id || null,
                    vehicle_type: vehType,
                    max_payload_g: vehPayloadKg ? Math.round(Number(vehPayloadKg) * 1000) : null,
                    cold_chain_capable: vehCold,
                  },
                }),
              ).then(() => setVehName(""));
            }}
          >
            <input required placeholder="Vehicle name (e.g. Truck MH-05)" value={vehName} onChange={(e) => setVehName(e.target.value)} />
            <select value={vehType} onChange={(e) => setVehType(e.target.value)}>
              <option value="truck">Truck</option>
              <option value="van">Van</option>
              <option value="ambulance">Ambulance</option>
              <option value="boat_trailer">Boat trailer</option>
            </select>
            <input type="number" min={1} placeholder="Payload limit (kg)" value={vehPayloadKg} onChange={(e) => setVehPayloadKg(e.target.value)} />
            <label className="text-xs flex items-center gap-1">
              <input type="checkbox" checked={vehCold} onChange={(e) => setVehCold(e.target.checked)} />
              Cold-chain equipped
            </label>
            <button className="sm:col-span-2">Register vehicle</button>
          </form>

          {summary && summary.vehicles.length > 0 && (
            <div className="space-y-1 text-xs">
              {summary.vehicles.map((v) => (
                <div key={v.id} className="subrow">
                  <span>
                    <strong>{v.name}</strong> ({v.vehicle_type}) · {v.max_payload_g != null ? `${Math.round(v.max_payload_g / 1000)} kg max` : "Payload unmeasured"}
                    {v.cold_chain_capable ? " · Cold-chain" : ""}
                  </span>
                  <span>{v.status}</span>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="panel">
          <div className="row">
            <h2>OR-Tools fair supply planner</h2>
            <button
              className="primary text-xs"
              onClick={() =>
                void runAction(async () => {
                  const res = await api<SolveResult>("allocations/solve", {
                    body: { incident_id: incidentId, allow_unapproved_preview: !approvedPolicy },
                  });
                  setSolveResult(res);
                })
              }
            >
              Solve fair allocation
            </button>
          </div>

          {!solveResult ? (
            <div className="notice text-xs">
              Compute a capacity- and route-constrained CP-SAT proposal before reserving depot stock.
            </div>
          ) : (
            <div className="space-y-2 text-xs">
              <div className="flex flex-wrap gap-2 items-center">
                <span className="pill">Solver: {solveResult.solver_status}</span>
                <span className="pill">{solveResult.is_partial ? "Partial (review required)" : solveResult.classification}</span>
                <span>{solveResult.solve_ms} ms</span>
                {solveResult.independent_verification && (
                  <span>Check: {solveResult.independent_verification.passed ? "Verified" : "Failed"}</span>
                )}
              </div>

              {solveResult.metrics && (
                <div className="bg-slate-50 border border-slate-200 rounded p-2">
                  Eligible lowest coverage: {solveResult.metrics.eligible_site_metrics.lowest_coverage_bp != null ? `${solveResult.metrics.eligible_site_metrics.lowest_coverage_bp / 100}%` : "N/A"} ·
                  All-site lowest: {solveResult.metrics.all_site_metrics.lowest_coverage_bp != null ? `${solveResult.metrics.all_site_metrics.lowest_coverage_bp / 100}%` : "N/A"} ·
                  Blocked demand: {solveResult.metrics.all_site_metrics.inaccessible_or_blocked_demand}
                  {solveResult.baseline_comparison && (
                    <div>
                      Waiting-order baseline floor:{" "}
                      {solveResult.baseline_comparison.lowest_eligible_coverage_bp != null
                        ? `${solveResult.baseline_comparison.lowest_eligible_coverage_bp / 100}%`
                        : "N/A"}
                    </div>
                  )}
                </div>
              )}

              {solveResult.proposals.map((p, idx) => (
                <div key={idx} className="subrow">
                  <span>
                    {p.depot_name} → <strong>{p.site_name}</strong>: {p.proposed_packs} pack(s) ({p.proposed_units} {p.unit} {p.item_name}) via {p.vehicle_name || "Vehicle"} · Projected coverage {p.projected_coverage_bp / 100}%
                  </span>
                </div>
              ))}

              {solveResult.shortfalls.map((s, idx) => (
                <div key={idx} className="text-amber-800 border-l-2 border-amber-500 pl-2">
                  Unmet: {s.site_name} ({s.item_name}) needs {s.unmet_after_proposal} {s.unit} — {s.blocker}
                </div>
              ))}

              {solveResult.proposals.length > 0 && solveResult.policy_approved && !readOnlyCustody && (
                <button
                  className="primary text-xs"
                  onClick={() =>
                    setReserveConfirm({
                      id: solveResult.id,
                      version: solveResult.version,
                      preview: solveResult.proposals
                        .map((p) => `${p.depot_name} → ${p.site_name}: reserve ${p.proposed_units} ${p.unit} ${p.item_name}`)
                        .join(" · "),
                    })
                  }
                >
                  Approve &amp; reserve all proposed shipments
                </button>
              )}
              {readOnlyCustody && (
                <div className="text-slate-600">
                  Command review mode: reserve, issue, release, and delivery movements execute on the Resources desk.
                </div>
              )}
            </div>
          )}
        </section>
      </div>

      {summary && (
        <section className="panel space-y-3">
          <h2>Explicit stock, demand &amp; shipment custody ledger</h2>
          {summary.requests.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-xs text-left border-collapse">
                <thead>
                  <tr className="border-b border-slate-200 text-slate-600">
                    <th className="py-1 pr-2">Site &amp; item</th>
                    <th className="py-1 pr-2">Approved</th>
                    <th className="py-1 pr-2">Remaining</th>
                    <th className="py-1 pr-2">Committed</th>
                    <th className="py-1 pr-2">Delivered</th>
                    <th className="py-1 pr-2">Uncommitted</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.requests.map((r) => (
                    <tr key={r.id} className="border-b border-slate-100">
                      <td className="py-1 pr-2">
                        <strong>{r.site_name}</strong> · {r.item_name} ({r.urgency})
                      </td>
                      <td className="py-1 pr-2">{r.balances.approved_qty ?? "Unknown"}</td>
                      <td className="py-1 pr-2">{r.balances.remaining_need ?? "Unknown"}</td>
                      <td className="py-1 pr-2">{r.balances.committed_units}</td>
                      <td className="py-1 pr-2">{r.balances.delivered_units}</td>
                      <td className="py-1 pr-2">{r.balances.uncommitted_need ?? "Unknown"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {summary.shipments.length > 0 && (
            <div className="space-y-2">
              <h3>Shipments &amp; custody handoff</h3>
              {summary.shipments.map((sh) => {
                const inTransit = Math.max(0, sh.issued_qty - sh.delivered_qty - sh.returned_qty);
                return (
                  <div key={sh.id} className="subrow text-xs">
                    <span>
                      <strong>{sh.id}</strong> · Reserved: {sh.reserved_qty} · Issued: {sh.issued_qty} · In transit: {inTransit} · Delivered: {sh.delivered_qty} · <strong>{sh.status}</strong>
                    </span>
                    <div className="flex gap-1">
                      {!readOnlyCustody && sh.status === "reserved" && (
                        <>
                          <button
                            className="primary text-xs"
                            onClick={() =>
                              void runAction(() =>
                                api(`shipments/${sh.id}/issue`, {
                                  body: { version: sh.version, custody_holder: "Dispatch driver", idempotency_key: `iss_${sh.id}_${sh.version}` },
                                }),
                              )
                            }
                          >
                            Issue
                          </button>
                          <button
                            className="text-xs"
                            onClick={() =>
                              void runAction(() =>
                                api(`shipments/${sh.id}/release`, {
                                  body: { version: sh.version, reason: "Released unissued shipment" },
                                }),
                              )
                            }
                          >
                            Release
                          </button>
                        </>
                      )}
                      {!readOnlyCustody && inTransit > 0 && (
                        <>
                          <button
                            className="primary text-xs"
                            onClick={() =>
                              void runAction(() =>
                                api(`shipments/${sh.id}/confirm-delivery`, {
                                  body: {
                                    version: sh.version,
                                    delivered_qty: inTransit,
                                    receiver_role: "Site coordinator",
                                    handoff_notes: "Physical receipt confirmed",
                                    idempotency_key: `del_${sh.id}_${sh.version}`,
                                  },
                                }),
                              )
                            }
                          >
                            Confirm delivery ({inTransit})
                          </button>
                          <button
                            className="warn text-xs"
                            onClick={() => {
                              setReturnQty(String(inTransit));
                              setReturnTarget({ id: sh.id, version: sh.version, inTransit });
                            }}
                          >
                            Return cargo
                          </button>
                        </>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      )}

      <ConfirmDialog
        open={Boolean(reserveConfirm)}
        title="Approve and reserve proposed shipments?"
        message={
          connectionState !== "connected"
            ? "Connection is reconnecting or offline. Confirming now reconciles stock and routes first."
            : `Reserving commits depot inventory lots and reduces free stock immediately. Effect: ${reserveConfirm?.preview || "proposed shipments"}`
        }
        confirmLabel="Confirm reservation"
        onCancel={() => setReserveConfirm(null)}
        onConfirm={() => {
          if (!reserveConfirm) return;
          const target = reserveConfirm;
          setReserveConfirm(null);
          if (connectionState !== "connected") {
            void loadSummary().then(refresh).then(() =>
              onErr("Reconciled stock and routes after reconnection. Re-run solver or confirm again."),
            );
            return;
          }
          void runAction(() =>
            api(`allocations/${target.id}/reserve`, {
              body: { version: target.version, rationale: "Operator confirmed reservation from solver proposal" },
            }),
          );
        }}
      />

      {returnTarget && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4"
          role="dialog"
          aria-modal="true"
          aria-label="Record returned in-transit cargo"
        >
          <form
            className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-5 space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              const target = returnTarget;
              setReturnTarget(null);
              void runAction(() =>
                api(`shipments/${target.id}/return`, {
                  body: {
                    version: target.version,
                    returned_qty: Math.max(1, Math.min(target.inTransit, Number(returnQty) || 1)),
                    condition: returnCond,
                    handoff_verified: true,
                    reason: returnReason.trim() || "Cargo returned to depot",
                    transaction_uid: `ret_${target.id}_${target.version}_${Date.now()}`,
                  },
                }),
              );
            }}
          >
            <h3 className="m-0">Return in-transit cargo ({returnTarget.id})</h3>
            <p className="text-xs text-slate-600 m-0">
              In transit: {returnTarget.inTransit} unit(s). Usable returns restore free stock; damaged/lost are quarantined without deleting custody history.
            </p>
            <label className="text-xs">
              Returned quantity (max {returnTarget.inTransit})
              <input type="number" min={1} max={returnTarget.inTransit} value={returnQty} onChange={(e) => setReturnQty(e.target.value)} />
            </label>
            <label className="text-xs">
              Physical condition
              <select value={returnCond} onChange={(e) => setReturnCond(e.target.value as typeof returnCond)}>
                <option value="usable">Usable (restore stock)</option>
                <option value="damaged">Damaged (quarantine)</option>
                <option value="lost">Lost in transit</option>
              </select>
            </label>
            <label className="text-xs">
              Handoff verification note
              <input required value={returnReason} onChange={(e) => setReturnReason(e.target.value)} />
            </label>
            <div className="flex justify-end gap-2 pt-1">
              <button type="button" onClick={() => setReturnTarget(null)}>Cancel</button>
              <button type="submit" className="warn">Confirm physical return</button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
