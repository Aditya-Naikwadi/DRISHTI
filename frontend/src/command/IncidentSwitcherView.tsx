import { useEffect, useMemo, useRef, useState } from "react";
import { CheckCircle2, History, Layers, Search } from "lucide-react";
import { api, formatIST, type Incident, type IncidentState, type MapManifest, type ReplayDataset } from "../client";
import { isFloodHazardType } from "../map/layerRegistry";
import { EmptyState, SourceBadge } from "../shared";
import { classifyIncidentForSwitcher, filterIncidentsForSwitcher } from "./commandLogic";

export function IncidentSwitcherView({
  incidents,
  activeIncidentId,
  activeState,
  activeManifest,
  onSelectIncident,
  onBackToOverview,
}: {
  incidents: Incident[];
  activeIncidentId: string;
  activeState: IncidentState;
  activeManifest: MapManifest | null;
  onSelectIncident: (incidentId: string) => Promise<void>;
  onBackToOverview: () => void;
}) {
  const [query, setQuery] = useState("");
  const [lifecycle, setLifecycle] = useState<"all" | "current" | "archived">("all");
  const [focusedId, setFocusedId] = useState(activeIncidentId);
  const [switchingId, setSwitchingId] = useState<string | null>(null);
  const [switchErr, setSwitchErr] = useState("");
  const [replays, setReplays] = useState<ReplayDataset[] | null>(null);
  const [replayErr, setReplayErr] = useState("");
  const switchEpochRef = useRef(0);

  useEffect(() => {
    setFocusedId(activeIncidentId);
  }, [activeIncidentId]);

  const { operational, exercises } = useMemo(
    () => filterIncidentsForSwitcher(incidents, query, lifecycle),
    [incidents, lifecycle, query],
  );
  const orderedIds = useMemo(() => [...operational, ...exercises].map((i) => i.id), [exercises, operational]);

  async function handleChoose(id: string) {
    if (!id || id === activeIncidentId) {
      onBackToOverview();
      return;
    }
    const myEpoch = ++switchEpochRef.current;
    setSwitchingId(id);
    setSwitchErr("");
    try {
      await onSelectIncident(id);
      if (switchEpochRef.current === myEpoch) {
        onBackToOverview();
      }
    } catch (ex) {
      if (switchEpochRef.current === myEpoch) {
        setSwitchErr(ex instanceof Error ? ex.message : "Failed to switch incident");
      }
    } finally {
      if (switchEpochRef.current === myEpoch) {
        setSwitchingId(null);
      }
    }
  }

  function renderIncidentCard(inc: Incident) {
    const info = classifyIncidentForSwitcher(inc);
    const isActive = inc.id === activeIncidentId;
    const isFocused = inc.id === focusedId;
    const floodHazard = isFloodHazardType(inc);

    const lastObs =
      isActive
        ? activeManifest?.analysis?.captured_at ||
          activeManifest?.weather_observed_at ||
          activeState.reports[0]?.received_at ||
          null
        : null;

    return (
      <button
        key={inc.id}
        type="button"
        role="option"
        aria-selected={isActive}
        data-incident-id={inc.id}
        disabled={switchingId !== null}
        onFocus={() => setFocusedId(inc.id)}
        onClick={() => void handleChoose(inc.id)}
        className={`w-full text-left rounded-xl border p-4 space-y-2 transition-colors ${
          isActive
            ? "border-[#006B60] bg-[#E6F2F0]"
            : isFocused
              ? "border-[#122F40] bg-slate-50"
              : "border-slate-200 bg-white hover:bg-slate-50"
        }`}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <strong className="text-base text-[#122F40]">{inc.title}</strong>
            <SourceBadge
              kind={info.mode === "exercise" ? "exercise" : "verified"}
              label={info.mode === "exercise" ? "Exercise" : "Operational"}
            />
            <span className="chip capitalize">Hazard: {info.hazardType}</span>
            <span className="chip capitalize">Lifecycle: {inc.status}</span>
          </div>
          {isActive && (
            <span className="inline-flex items-center gap-1 text-xs font-semibold text-[#006B60]">
              <CheckCircle2 size={14} aria-hidden="true" />
              Active selection
            </span>
          )}
        </div>

        <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-2 text-xs text-slate-700">
          <div>
            <span className="text-slate-500 block">Region / Area</span>
            <strong className="text-[#122F40]">{inc.area_name || "Unconfigured region"}</strong>
          </div>
          <div>
            <span className="text-slate-500 block">Reports in scope</span>
            <strong className="text-[#122F40]">
              {isActive ? `${activeState.reports.length} incident report(s)` : "Load incident to read count"}
            </strong>
          </div>
          <div>
            <span className="text-slate-500 block">Last observation</span>
            <strong className="text-[#122F40]">{lastObs ? formatIST(lastObs) : isActive ? "None recorded" : "—"}</strong>
          </div>
          <div>
            <span className="text-slate-500 block">Data coverage</span>
            <strong className="text-[#122F40]">
              {isActive ? activeState.spatial_exposure.coverage_status : "Load incident to inspect"}
            </strong>
          </div>
        </div>

        {info.mode === "exercise" && (
          <div className="text-xs text-amber-950">
            Exercise version: rev {inc.version} · Isolated from live dispatch.
          </div>
        )}
        {!floodHazard && (
          <div className="text-xs text-slate-600">
            Non-flood hazard record: flood coverage bins remain disabled on map views.
          </div>
        )}
      </button>
    );
  }

  return (
    <div className="space-y-4">
      <section className="panel space-y-4">
        <div className="row">
          <div>
            <h2>Incident list &amp; switcher</h2>
            <p className="text-sm text-slate-600 m-0">
              Switching clears previous subscriptions, sensitive filters, selection, and pending confirmation dialogs while preserving display preferences.
            </p>
          </div>
          <button type="button" className="text-sm" onClick={onBackToOverview}>
            Back to Command overview
          </button>
        </div>

        {switchErr && (
          <div role="alert" className="rounded-xl border border-[#B42318] bg-rose-50 p-3 text-sm text-[#B42318]">
            {switchErr}
          </div>
        )}

        <div className="flex flex-wrap items-center gap-3">
          <label className="flex-1 min-w-[240px]">
            <span className="sr-only">Search authorized incidents</span>
            <div className="flex items-center gap-2">
              <Search size={16} className="text-slate-500 shrink-0" aria-hidden="true" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search incident name, region, hazard, or status…"
              />
            </div>
          </label>
          <div className="flex flex-wrap gap-1.5" role="group" aria-label="Lifecycle filter">
            {(
              [
                ["all", "All"],
                ["current", "Current"],
                ["archived", "Archived"],
              ] as const
            ).map(([k, lbl]) => (
              <button
                key={k}
                type="button"
                aria-pressed={lifecycle === k}
                className={`min-h-[40px] px-3 text-xs ${lifecycle === k ? "primary" : ""}`}
                onClick={() => setLifecycle(k)}
              >
                {lbl}
              </button>
            ))}
          </div>
          <button
            type="button"
            className="min-h-[40px] px-3 text-xs inline-flex items-center gap-1.5"
            onClick={() => {
              setReplayErr("");
              void api<{ replays: ReplayDataset[] }>("replay")
                .then((res) => setReplays(res.replays))
                .catch((ex) => setReplayErr(ex instanceof Error ? ex.message : "Unable to query replay archive"));
            }}
          >
            <History size={14} aria-hidden="true" />
            Check Historical Replays
          </button>
        </div>

        <div
          role="listbox"
          aria-label="Authorized incidents list"
          tabIndex={0}
          onKeyDown={(e) => {
            if (!orderedIds.length) return;
            const idx = orderedIds.indexOf(focusedId);
            if (e.key === "ArrowDown") {
              e.preventDefault();
              setFocusedId(orderedIds[(idx + 1) % orderedIds.length]);
            } else if (e.key === "ArrowUp") {
              e.preventDefault();
              setFocusedId(orderedIds[(idx - 1 + orderedIds.length) % orderedIds.length]);
            } else if (e.key === "Enter" && focusedId) {
              e.preventDefault();
              void handleChoose(focusedId);
            }
          }}
          className="space-y-4 outline-none"
        >
          <div className="space-y-2">
            <h3 className="text-sm font-semibold text-[#122F40] flex items-center gap-1.5">
              <Layers size={15} className="text-[#006B60]" aria-hidden="true" />
              Operational Incidents ({operational.length})
            </h3>
            {operational.length === 0 ? (
              <EmptyState
                title="No operational incidents in this filter"
                detail="Only authorized operational incidents appear here. No fictional history is generated."
              />
            ) : (
              <div className="space-y-2">{operational.map(renderIncidentCard)}</div>
            )}
          </div>

          <div className="space-y-2 border-t border-slate-200 pt-3">
            <h3 className="text-sm font-semibold text-amber-950">
              Isolated Exercises ({exercises.length})
            </h3>
            {exercises.length === 0 ? (
              <p className="text-xs text-slate-600 m-0">No exercise incidents match the current filter.</p>
            ) : (
              <div className="space-y-2">{exercises.map(renderIncidentCard)}</div>
            )}
          </div>
        </div>

        {replayErr && <div className="text-xs text-[#B42318]">{replayErr}</div>}
        {replays !== null && (
          <div className="space-y-2 border-t border-slate-200 pt-3">
            <h3 className="text-sm font-semibold text-[#122F40]">Historical Replays ({replays.length})</h3>
            {replays.length === 0 ? (
              <p className="text-xs text-slate-600 m-0">No archived historical replay datasets installed on this server.</p>
            ) : (
              <div className="space-y-2 text-xs">
                {replays.map((rp) => (
                  <div key={rp.id} className="rounded-xl border border-slate-200 bg-slate-50 p-3">
                    <strong>{rp.title}</strong> · {rp.hazard_type} · {rp.frames.length} frame(s)
                    <div className="text-slate-600">{rp.description}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
