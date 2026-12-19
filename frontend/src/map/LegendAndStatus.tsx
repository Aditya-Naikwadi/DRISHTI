import { formatIST, type InspectPayload, type MapManifest, type ReplayDataset } from "../client";
import type { LayerToggles } from "./MapLibreView";

export function StatusAndLegend({
  manifest,
  layers,
  live,
  lastSynced,
  toggles,
  onToggle,
}: {
  manifest: MapManifest | null;
  layers?: Record<string, GeoJSON.FeatureCollection>;
  live: boolean;
  lastSynced: string | null;
  toggles: LayerToggles;
  onToggle: (next: LayerToggles) => void;
}) {
  const layerNote = (key: string, emptyReason: string) => {
    const fc = layers?.[key];
    if (!fc) return "Unavailable (not loaded)";
    return fc.features.length > 0 ? `${fc.features.length} feature(s)` : emptyReason;
  };
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2 text-sm">
        <span className="chip">{live ? "WS Live" : "Polling (5s manifest)"}</span>
        <span className="chip">Synced: {formatIST(lastSynced)}</span>
        <span className="chip">
          Scene captured:{" "}
          {manifest?.analysis.captured_at ? formatIST(manifest.analysis.captured_at) : "No prior analysis"}
        </span>
        <span className="chip">
          Analysis completed:{" "}
          {manifest?.analysis.completed_at ? formatIST(manifest.analysis.completed_at) : "—"}
        </span>
        <span className="chip">
          Weather observed:{" "}
          {manifest?.weather_observed_at ? formatIST(manifest.weather_observed_at) : "Provider not configured"}
        </span>
      </div>

      <div className="rounded-xl border border-slate-300 p-3 space-y-2.5 bg-slate-50">
        <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-2.5 text-sm">
          <label className="flex items-center gap-2 font-medium">
            <input
              type="checkbox"
              checked={toggles.grid}
              onChange={(e) => onToggle({ ...toggles, grid: e.target.checked })}
            />
            <span>Estimated new-water (250 m) · <small>{layerNote("grid", "No prior satellite analysis")}</small></span>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={toggles.roads}
              onChange={(e) => onToggle({ ...toggles, roads: e.target.checked })}
            />
            <span>Roads &amp; closures · <small>{layerNote("roads", "No road extract imported")}</small></span>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={toggles.warnings}
              onChange={(e) => onToggle({ ...toggles, warnings: e.target.checked })}
            />
            <span>Warnings · <small>{layerNote("warnings", "No weather warnings active")}</small></span>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={toggles.stations}
              onChange={(e) => onToggle({ ...toggles, stations: e.target.checked })}
            />
            <span>Stations · <small>{layerNote("stations", "No weather stations synced")}</small></span>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={toggles.routes}
              onChange={(e) => onToggle({ ...toggles, routes: e.target.checked })}
            />
            <span>Approved routes · <small>{layerNote("routes", "None active")}</small></span>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={toggles.operations}
              onChange={(e) => onToggle({ ...toggles, operations: e.target.checked })}
            />
            <span>Operations · <small>{layerNote("operations", "None recorded")}</small></span>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={toggles.hazardsCandidate ?? true}
              onChange={(e) => onToggle({ ...toggles, hazardsCandidate: e.target.checked })}
            />
            <span>Candidate water · <small>{layerNote("hazards_candidate", "None active")}</small></span>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={toggles.hazardsVerified ?? true}
              onChange={(e) => onToggle({ ...toggles, hazardsVerified: e.target.checked })}
            />
            <span>Verified inundation · <small>{layerNote("hazards_verified", "None verified")}</small></span>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={toggles.assets ?? true}
              onChange={(e) => onToggle({ ...toggles, assets: e.target.checked })}
            />
            <span>Exposed assets · <small>{layerNote("assets", "No assets imported")}</small></span>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={toggles.inspections ?? true}
              onChange={(e) => onToggle({ ...toggles, inspections: e.target.checked })}
            />
            <span>Inspected damage · <small>{layerNote("inspections", "No inspections yet")}</small></span>
          </label>
          <label className="flex items-center gap-2">
            Opacity
            <input
              type="range"
              min={0.1}
              max={0.9}
              step={0.1}
              value={toggles.opacity}
              onChange={(e) => onToggle({ ...toggles, opacity: Number(e.target.value) })}
              className="w-24"
            />
          </label>
        </div>

        <div className="flex flex-wrap gap-3 text-xs items-center pt-1 border-t border-slate-200">
          <span className="font-semibold">Estimated new-water coverage:</span>
          <span className="inline-flex items-center gap-1">
            <span className="w-3 h-3 border border-slate-400 bg-[#E2E8F0] inline-block" /> 0% Assessed zero (not "safe")
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="w-3 h-3 inline-block border border-slate-300" style={{ background: "#FEE2E2" }} /> &gt;0–10%
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="w-3 h-3 inline-block border border-slate-300" style={{ background: "#FCA5A5" }} /> &gt;10–30%
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="w-3 h-3 inline-block border border-slate-300" style={{ background: "#EF4444" }} /> &gt;30–60%
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="w-3 h-3 inline-block border border-slate-300" style={{ background: "#991B1B" }} /> &gt;60%
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="w-3 h-3 bg-slate-400 inline-block border border-dashed border-slate-700" /> Inadequate observations
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="w-3 h-3 border-2 border-blue-700 inline-block" /> Persistent water
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="w-3 h-3 border-2 border-amber-600 inline-block" /> Active warning
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="w-3 h-3 bg-slate-900 inline-block" /> Confirmed closure
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="w-3 h-3 border-2 border-dashed border-orange-600 inline-block" /> Candidate polygon
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="w-3 h-3 bg-red-800 inline-block" /> Verified damage / flood
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="w-3 h-3 bg-teal-700 rounded-full inline-block" /> Inspected no damage
          </span>
        </div>
      </div>
    </div>
  );
}

export function AttentionAndInspector({
  manifest,
  inspected,
  replay,
  replayIdx,
  onSelectReplayIdx,
  onExitReplay,
}: {
  manifest: MapManifest | null;
  inspected: InspectPayload | null;
  replay: ReplayDataset | null;
  replayIdx: number;
  onSelectReplayIdx: (idx: number) => void;
  onExitReplay: () => void;
}) {
  return (
    <div className="grid lg:grid-cols-2 gap-4">
      <section className="panel">
        <div className="row">
          <h2>What needs attention now?</h2>
          <span className="chip">Source-separated</span>
        </div>
        {!manifest?.attention_now.length ? (
          <div className="notice">No active flood, warning, blocked-road, or urgent-report items flagged.</div>
        ) : (
          <div className="space-y-2 max-h-60 overflow-auto">
            {manifest.attention_now.map((item, idx) => (
              <div key={idx} className="subrow">
                <div>
                  <strong>{item.label}</strong> · {item.detail}
                  <div className="text-xs text-slate-600">{item.reason}</div>
                  <small>
                    Observed: {formatIST(item.observed_at)}
                    {item.age_seconds != null ? ` (${Math.round(item.age_seconds / 60)} min old)` : ""}
                  </small>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="panel">
        <div className="row">
          <h2>Map inspector</h2>
          <span className="chip">Click road or 250 m cell</span>
        </div>
        {replay && (
          <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 space-y-2">
            <div className="row">
              <strong className="text-xs uppercase text-amber-900">
                Read-only Historical Replay · Operational controls disabled
              </strong>
              <button className="text-xs" onClick={onExitReplay}>
                Exit replay
              </button>
            </div>
            <div className="text-xs">
              Frame {replayIdx + 1}/{replay.frames.length}: {replay.frames[replayIdx]?.label} (captured{" "}
              {formatIST(replay.frames[replayIdx]?.captured_at)})
            </div>
            <input
              type="range"
              min={0}
              max={Math.max(0, replay.frames.length - 1)}
              value={replayIdx}
              onChange={(e) => onSelectReplayIdx(Number(e.target.value))}
            />
          </div>
        )}
        {!inspected ? (
          <div className="notice">
            Click a 250 m grid cell or road segment on the map to inspect measurements, coverage, uncertainty, and affected routes.
          </div>
        ) : inspected.target === "grid_cell" && inspected.cell ? (
          <div className="space-y-1 text-sm">
            <div>
              <strong>{inspected.cell.bin_label}</strong> ({inspected.cell.cell_size_m} m cell)
            </div>
            <div>
              Valid coverage: {Math.round(inspected.cell.coverage_ratio * 100)}% ({inspected.cell.valid_area_m2} m²) · New water:{" "}
              {inspected.cell.new_water_share != null ? `${inspected.cell.new_water_share}% (${inspected.cell.new_water_area_m2} m²)` : "Unknown"}
            </div>
            <small className="block">
              Model: {inspected.analysis?.model_version} · Captured: {formatIST(inspected.analysis?.captured_at)}
            </small>
            <small className="block text-slate-600">{inspected.note}</small>
          </div>
        ) : inspected.edge ? (
          <div className="space-y-1 text-sm">
            <div>
              <strong>{inspected.edge.name || inspected.edge.highway_type}</strong> (ID: <code>{inspected.edge.id}</code>)
            </div>
            <div>
              Length: {inspected.edge.length_m} m · {inspected.edge.oneway ? "One-way" : "Two-way"}
              {inspected.edge.is_bridge ? " · Bridge" : ""}
            </div>
            <div>Affected active routes: {inspected.affected_active_routes?.length || 0}</div>
            <small className="block text-slate-600">{inspected.decision_rule}</small>
          </div>
        ) : inspected.target === "asset" && inspected.asset ? (
          <div className="space-y-1 text-sm">
            <div>
              <strong>{inspected.asset.name}</strong> ({inspected.asset.asset_type} · <code>{inspected.asset.external_asset_id}</code>)
            </div>
            <div>
              Occupancy: {inspected.asset.occupancy_status} · Criticality: {inspected.asset.criticality} · Source: {inspected.asset.source_id}
            </div>
            <div>Recorded field inspections: {inspected.inspections?.length || 0}</div>
            {inspected.inspections?.slice(0, 3).map((ins) => (
              <div key={ins.id} className="text-xs border-t border-slate-100 pt-1">
                {ins.observed_condition} ({ins.verification_status}) · {formatIST(ins.observed_at)} · {ins.evidence_notes}
              </div>
            ))}
            <small className="block text-slate-600">{inspected.note}</small>
          </div>
        ) : inspected.target === "hazard_feature" && inspected.hazard ? (
          <div className="space-y-1 text-sm">
            <div>
              <strong>{inspected.hazard.hazard_type}</strong> ({inspected.hazard.source_type} · {inspected.hazard.classification})
            </div>
            <div>
              Review: {inspected.hazard.review_status} · Method: {inspected.hazard.method} · v{inspected.hazard.version}
            </div>
            <small className="block">Observed: {formatIST(inspected.hazard.observed_at)}</small>
            <small className="block text-slate-600">{inspected.note}</small>
          </div>
        ) : null}
      </section>
    </div>
  );
}
