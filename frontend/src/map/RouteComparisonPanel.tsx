import { useCallback, useEffect, useState } from "react";
import { Navigation, ShieldCheck, AlertOctagon } from "lucide-react";
import { ApiError, api, formatIST } from "../client";
import { ConfirmDialog } from "../shared";
import type { ConnectionHealth } from "../syncStore";

type PlanOption = {
  id: string;
  name: string;
  straight_line_m?: number;
  route: {
    id?: string;
    version_num?: number;
    ok?: boolean;
    distance_m: number;
    estimated_minutes?: number | null;
    eta_status?: string;
    rank_label?: string;
    risk_band_worst?: number;
    exposure_m?: number;
    turn_list?: string[];
    edge_ids?: string[];
    expires_at?: string;
    source_ages?: Record<string, string | null>;
    safety_note?: string;
    shortest_alternative?: {
      label: string;
      distance_m: number;
      risk_band_worst: number;
      exposure_m: number;
      extra_distance_m: number;
      avoided_exposure_m: number;
      turn_list?: string[];
    };
  };
};

type PlanResponse = {
  ok?: boolean;
  options: PlanOption[];
  excluded: Array<{ id: string; name: string; reason: string }>;
};

export function RouteComparisonPanel({
  incidentId,
  centerLat,
  centerLon,
  connectionState = "connected",
  invalidationSeq = 0,
  onChanged,
  onErr,
}: {
  incidentId: string;
  centerLat?: number | null;
  centerLon?: number | null;
  connectionState?: ConnectionHealth;
  invalidationSeq?: number;
  onChanged: () => Promise<void>;
  onErr: (msg: string) => void;
}) {
  const [oLat, setOLat] = useState(centerLat != null ? String(centerLat) : "");
  const [oLon, setOLon] = useState(centerLon != null ? String(centerLon) : "");
  const [dLat, setDLat] = useState("");
  const [dLon, setDLon] = useState("");
  const [targetType, setTargetType] = useState<"point" | "shelter" | "depot" | "teams">("shelter");
  const [mode, setMode] = useState<"road" | "boat">("road");
  const [vehicle, setVehicle] = useState<"any" | "ambulance" | "boat_trailer" | "bus" | "truck">("ambulance");
  const [plan, setPlan] = useState<PlanResponse | null>(null);
  const [metrics, setMetrics] = useState<Record<string, unknown> | null>(null);

  // Explicit road verification control
  const [vEdge, setVEdge] = useState("");
  const [vStatus, setVStatus] = useState<"passable" | "closed" | "flooded">("passable");
  const [vNotes, setVNotes] = useState("");
  const [approveTarget, setApproveTarget] = useState<{ id: string; versionNum: number; name: string } | null>(null);

  const loadMetrics = useCallback(async () => {
    const res = await api<{ route_metrics: Record<string, unknown> }>(`incidents/${encodeURIComponent(incidentId)}/route-metrics`);
    setMetrics(res.route_metrics);
  }, [incidentId]);

  useEffect(() => {
    void loadMetrics().catch(() => {});
  }, [loadMetrics, invalidationSeq]);

  useEffect(() => {
    if (invalidationSeq > 0) {
      setApproveTarget(null);
      setPlan(null);
    }
  }, [invalidationSeq]);

  async function runPlan(e: React.FormEvent) {
    e.preventDefault();
    onErr("");
    try {
      const body: Record<string, unknown> = {
        incident_id: incidentId,
        origin_lat: Number(oLat),
        origin_lon: Number(oLon),
        target_type: targetType,
        mode,
        vehicle_type: vehicle,
      };
      if (targetType === "point") {
        body.dest_lat = Number(dLat);
        body.dest_lon = Number(dLon);
      }
      const res = await api<PlanResponse>("routes/plan", { body });
      setPlan(res);
      await loadMetrics();
    } catch (ex) {
      onErr(ex instanceof Error ? ex.message : "Route planning failed");
    }
  }

  return (
    <section className="panel space-y-4">
      <div className="row">
        <div>
          <h2>Accessible relief route comparison</h2>
          <small className="text-slate-600">
            Excludes closures, incompatible limits, stale GPS, and unconfirmed flooded links before comparing paths. Never promises safety.
          </small>
        </div>
        {metrics && (
          <div className="flex flex-wrap gap-1.5 text-xs">
            <span className="chip">Valid: {String(metrics.valid_routes ?? 0)}</span>
            <span className="chip">Invalidated: {String(metrics.invalidated_routes ?? 0)}</span>
            <span className="chip">Unreachable demand: {String(metrics.unreachable_resource_requests ?? 0)}</span>
          </div>
        )}
      </div>

      <form className="grid sm:grid-cols-3 lg:grid-cols-6 gap-2 items-end" onSubmit={(e) => void runPlan(e)}>
        <label>
          Origin lat
          <input required type="number" step="any" placeholder="Confirmed lat" value={oLat} onChange={(e) => setOLat(e.target.value)} />
        </label>
        <label>
          Origin lon
          <input required type="number" step="any" placeholder="Confirmed lon" value={oLon} onChange={(e) => setOLon(e.target.value)} />
        </label>
        <label>
          Search target
          <select value={targetType} onChange={(e) => setTargetType(e.target.value as typeof targetType)}>
            <option value="shelter">Nearest shelter</option>
            <option value="teams">Nearest eligible team</option>
            <option value="depot">Nearest depot</option>
            <option value="point">Specific coordinate</option>
          </select>
        </label>
        <label>
          Mode
          <select value={mode} onChange={(e) => setMode(e.target.value as typeof mode)}>
            <option value="road">Road network</option>
            <option value="boat">Boat (isolated check)</option>
          </select>
        </label>
        <label>
          Vehicle profile
          <select value={vehicle} onChange={(e) => setVehicle(e.target.value as typeof vehicle)}>
            <option value="ambulance">Ambulance (3.5t)</option>
            <option value="boat_trailer">Boat trailer (4.5t)</option>
            <option value="truck">Truck (10t)</option>
            <option value="bus">Bus (12t)</option>
            <option value="any">Any light vehicle</option>
          </select>
        </label>
        <button className="primary inline-flex items-center justify-center gap-1.5">
          <Navigation size={14} /> Plan route
        </button>

        {targetType === "point" && (
          <>
            <label>
              Dest lat
              <input required type="number" step="any" value={dLat} onChange={(e) => setDLat(e.target.value)} />
            </label>
            <label>
              Dest lon
              <input required type="number" step="any" value={dLon} onChange={(e) => setDLon(e.target.value)} />
            </label>
          </>
        )}
      </form>

      {plan && (
        <div className="space-y-3">
          {!plan.options.length && (
            <div className="rounded-xl border border-rose-300 bg-rose-50 p-3 text-xs text-rose-900">
              <strong className="inline-flex items-center gap-1"><AlertOctagon size={14} /> No verified route</strong>
              {plan.excluded.map((ex) => (
                <div key={ex.id + ex.reason}>{ex.name}: {ex.reason}</div>
              ))}
            </div>
          )}

          {plan.options.map((opt) => (
            <div key={opt.id} className="rounded-xl border border-slate-200 p-3 space-y-2 text-xs">
              <div className="row">
                <strong>{opt.name} · {opt.route.rank_label || "Verified candidate"}</strong>
                <span className="chip">{Math.round(opt.route.distance_m)} m · {opt.route.eta_status || "ETA unavailable"}</span>
              </div>
              <div>
                Worst risk band: {opt.route.risk_band_worst ?? 0} · Elevated exposure: {opt.route.exposure_m ?? 0} m
                {opt.route.expires_at && ` · Valid until ${formatIST(opt.route.expires_at)}`}
              </div>
              {opt.route.shortest_alternative && (
                <div className="rounded-lg bg-amber-50 border border-amber-200 p-2 text-amber-950">
                  <strong>Comparison vs Shortest eligible ({Math.round(opt.route.shortest_alternative.distance_m)} m):</strong>{" "}
                  Lower-risk choice adds +{opt.route.shortest_alternative.extra_distance_m} m to avoid {opt.route.shortest_alternative.avoided_exposure_m} m of elevated-band exposure.
                </div>
              )}
              {opt.route.turn_list && opt.route.turn_list.length > 0 && (
                <details>
                  <summary className="cursor-pointer font-medium">Turn-by-turn segments ({opt.route.turn_list.length})</summary>
                  <ol className="list-decimal pl-5 mt-1 space-y-0.5">
                    {opt.route.turn_list.map((step, i) => <li key={i}>{step}</li>)}
                  </ol>
                </details>
              )}
              <div className="text-slate-500">{opt.route.safety_note}</div>
              {opt.route.id && opt.route.version_num && (
                <button
                  className="primary text-xs inline-flex items-center gap-1"
                  onClick={() =>
                    setApproveTarget({
                      id: opt.route.id!,
                      versionNum: opt.route.version_num!,
                      name: opt.name,
                    })
                  }
                >
                  <ShieldCheck size={12} /> Approve route v{opt.route.version_num}
                </button>
              )}
            </div>
          ))}

          {plan.excluded.length > 0 && plan.options.length > 0 && (
            <div className="text-xs text-slate-600">
              Excluded candidates: {plan.excluded.map((e) => `${e.name} (${e.reason})`).join(" · ")}
            </div>
          )}
        </div>
      )}

      <form
        className="grid sm:grid-cols-4 gap-2 border-t border-slate-100 pt-3 items-end"
        onSubmit={(e) => {
          e.preventDefault();
          onErr("");
          void api(`roads/${encodeURIComponent(vEdge)}/verify`, {
            body: {
              incident_id: incidentId,
              status: vStatus,
              vehicle_class: vehicle,
              observed_at: new Date().toISOString(),
              rationale: vNotes,
            },
          })
            .then(async () => {
              setVEdge("");
              setVNotes("");
              await loadMetrics();
              await onChanged();
            })
            .catch((ex) => onErr(ex instanceof Error ? ex.message : "Verification failed"));
        }}
      >
        <label>
          Edge ID to verify/reopen
          <input required placeholder="edg_..." value={vEdge} onChange={(e) => setVEdge(e.target.value)} />
        </label>
        <label>
          Confirmed inspection status
          <select value={vStatus} onChange={(e) => setVStatus(e.target.value as typeof vStatus)}>
            <option value="passable">Passable (confirmed inspection)</option>
            <option value="closed">Closed</option>
            <option value="flooded">Flooded</option>
          </select>
        </label>
        <label>
          Inspection rationale
          <input required placeholder="Deck elevation / clearance notes" value={vNotes} onChange={(e) => setVNotes(e.target.value)} />
        </label>
        <button>Record road inspection</button>
      </form>

      <ConfirmDialog
        open={Boolean(approveTarget)}
        title={approveTarget ? `Approve route v${approveTarget.versionNum} (${approveTarget.name})?` : ""}
        message={
          connectionState !== "connected"
            ? "Connection is reconnecting or offline. Confirming now revalidates state before adopting any route."
            : "Approving adopts this path for the recorded vehicle and time window. Unverified segments remain excluded and safety is never promised."
        }
        confirmLabel="Approve route"
        onCancel={() => setApproveTarget(null)}
        onConfirm={() => {
          if (!approveTarget) return;
          const target = approveTarget;
          setApproveTarget(null);
          if (connectionState !== "connected") {
            void onChanged().then(() =>
              onErr("Revalidated route and road observations after reconnection. Recompute or confirm before approving."),
            );
            return;
          }
          void api(`routes/${target.id}/approve`, {
            body: { version_num: target.versionNum, rationale: "Approved from route comparison panel" },
          })
            .then(onChanged)
            .catch(async (ex) => {
              if (ex instanceof ApiError && ex.status === 409) {
                setPlan(null);
                await loadMetrics();
                await onChanged();
                onErr("Conflict (409): Route invalidated or superseded by newer road closure. Comparison cleared.");
                return;
              }
              onErr(ex instanceof Error ? ex.message : "Approval failed");
            });
        }}
      />
    </section>
  );
}
