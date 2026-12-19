import { useMemo, useState } from "react";
import { ShieldAlert } from "lucide-react";
import { formatIST, type IncidentState, type InspectPayload, type MapManifest, type Role } from "../client";
import { MapView, type LayerToggles } from "../map/MapView";
import { RiskDamagePanel } from "../map/RiskDamagePanel";
import { classifyGridCoverageBin } from "../map/layerRegistry";
import { SourceBadge } from "../shared";
import { summarizeRiskExposure } from "./commandLogic";

export function RiskDamageView({
  state,
  manifest,
  layers,
  viewport,
  userRole,
  savedCamera,
  onCameraChange,
  onInspect,
  inspected,
  refresh,
  onErr,
  onBackToOverview,
}: {
  state: IncidentState;
  manifest: MapManifest | null;
  layers: Record<string, GeoJSON.FeatureCollection>;
  viewport: { lat: number; lon: number; zoom: number };
  userRole: Role;
  savedCamera: { center: [number, number]; zoom: number; bearing: number; pitch: number } | null;
  onCameraChange: (cam: { center: [number, number]; zoom: number; bearing: number; pitch: number }) => void;
  onInspect: (q: { cellId?: string; edgeId?: string; assetId?: string; hazardId?: string }) => void;
  inspected: InspectPayload | null;
  refresh: () => Promise<void>;
  onErr: (msg: string) => void;
  onBackToOverview: () => void;
}) {
  const [toggles, setToggles] = useState<LayerToggles>({
    grid: true,
    hazardsCandidate: true,
    hazardsVerified: true,
    warnings: true,
    stations: false,
    roads: false,
    routes: false,
    operations: false,
    assets: true,
    inspections: true,
    teams: false,
    depots: false,
    reports: false,
    backscatter: false,
    waterMask: true,
    opacity: 0.7,
  });

  const asmt = manifest?.assessment || null;
  const summary = useMemo(() => summarizeRiskExposure(asmt), [asmt]);
  const gridFeats = layers.grid?.features || [];
  const hasGridGeometry = gridFeats.length > 0;
  const q1 = asmt?.questions?.q1_hazards;
  const q3 = asmt?.questions?.q3_exposure;
  const q4 = asmt?.questions?.q4_damage;
  const isExercise = state.incident.title.includes("[DEMO ONLY]");

  const cellInspection = inspected?.target === "grid_cell" ? inspected.cell : null;
  const cellBin = cellInspection ? classifyGridCoverageBin(cellInspection as unknown as Record<string, unknown>) : null;

  return (
    <div className="space-y-4">
      <section className="panel space-y-3">
        <div className="row">
          <div>
            <h2>Risk &amp; damage assessment · {state.incident.title}</h2>
            <p className="text-sm text-slate-600 m-0">
              Separates forecast warnings, satellite-estimated flood coverage, exposed assets (never marked destroyed automatically), and field-verified inspections.
            </p>
          </div>
          <button type="button" className="text-sm" onClick={onBackToOverview}>
            Back to Command overview
          </button>
        </div>

        {/* 4 Independent Layer Switches */}
        <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-2 text-xs" role="group" aria-label="Risk and damage layer separation">
          <label className="flex items-center gap-2 rounded-lg border border-slate-200 p-2 bg-slate-50 font-medium">
            <input type="checkbox" checked={toggles.warnings} onChange={(e) => setToggles({ ...toggles, warnings: e.target.checked })} />
            <span>1. Forecast hazard warnings ({layers.warnings?.features?.length || 0})</span>
          </label>
          <label className="flex items-center gap-2 rounded-lg border border-slate-200 p-2 bg-slate-50 font-medium">
            <input
              type="checkbox"
              checked={toggles.grid}
              onChange={(e) =>
                setToggles({
                  ...toggles,
                  grid: e.target.checked,
                  hazardsCandidate: e.target.checked,
                  hazardsVerified: e.target.checked,
                })
              }
            />
            <span>2. Satellite-estimated flooding ({gridFeats.length} cells)</span>
          </label>
          <label className="flex items-center gap-2 rounded-lg border border-slate-200 p-2 bg-slate-50 font-medium">
            <input type="checkbox" checked={Boolean(toggles.assets)} onChange={(e) => setToggles({ ...toggles, assets: e.target.checked })} />
            <span>3. Exposed infrastructure ({layers.assets?.features?.length || 0})</span>
          </label>
          <label className="flex items-center gap-2 rounded-lg border border-slate-200 p-2 bg-slate-50 font-medium">
            <input type="checkbox" checked={Boolean(toggles.inspections)} onChange={(e) => setToggles({ ...toggles, inspections: e.target.checked })} />
            <span>4. Field-confirmed damage ({layers.inspections?.features?.length || 0})</span>
          </label>
        </div>
      </section>

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4 items-start">
        <section className="panel xl:col-span-8 space-y-3">
          {!hasGridGeometry && asmt && (
            <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950">
              Numeric assessment summary only: no gridded polygon coverage was produced for this window. Weather warnings never generate flood footprints.
            </div>
          )}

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
            onToggle={setToggles}
            onInspect={onInspect}
            initialCamera={savedCamera}
            onCameraChange={onCameraChange}
            alwaysShowLegend={true}
            heightClass="h-[500px]"
            title="Risk and damage coverage grid map"
          />
        </section>

        <aside className="panel xl:col-span-4 space-y-3 text-xs" aria-label="Assessment evidence summary">
          <div className="row">
            <h3 className="m-0 text-base">Evidence summary</h3>
            <SourceBadge kind={asmt ? "derived" : "unavailable"} label={asmt ? asmt.classification : "No assessment"} />
          </div>

          <dl className="grid grid-cols-2 gap-2 m-0">
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-2">
              <dt className="text-slate-500">Observed area</dt>
              <dd className="font-semibold text-sm text-[#122F40] m-0">
                {summary.observedKm2 != null ? `${summary.observedKm2} km²` : "Unavailable"}
              </dd>
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-2">
              <dt className="text-slate-500">Assessed coverage</dt>
              <dd className="font-semibold text-sm text-[#122F40] m-0">
                {summary.coveragePct != null ? `${summary.coveragePct}%` : "Unavailable"}
              </dd>
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-2">
              <dt className="text-slate-500">Excluded area</dt>
              <dd className="font-semibold text-sm text-[#122F40] m-0">
                {summary.excludedKm2 != null ? `${summary.excludedKm2} km²` : "Unavailable"}
              </dd>
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-2">
              <dt className="text-slate-500">Candidate flooded</dt>
              <dd className="font-semibold text-sm text-[#122F40] m-0">
                {summary.candidateFloodKm2 != null ? `${summary.candidateFloodKm2} km²` : "Unknown"}
              </dd>
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-2">
              <dt className="text-slate-500">Exposed assets (not destroyed)</dt>
              <dd className="font-semibold text-sm text-[#122F40] m-0">{summary.exposedAssetsCount}</dd>
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-2">
              <dt className="text-slate-500">Confirmed inspections</dt>
              <dd className="font-semibold text-sm text-[#122F40] m-0">
                {q4?.inspected_assets_count ?? 0} ({summary.confirmedDamagedCount} damaged)
              </dd>
            </div>
          </dl>

          {asmt && (
            <div className="rounded-lg border border-slate-200 bg-white p-2.5 space-y-1">
              <div><strong>Method:</strong> {asmt.method} ({asmt.method_version})</div>
              <div><strong>Model version:</strong> {manifest?.analysis?.model_version || "Rule / observation composite"}</div>
              <div><strong>Computed (IST):</strong> {formatIST(asmt.computed_at)}</div>
              <div><strong>Warnings in window:</strong> {q1?.active_warning_count ?? 0} active / {q1?.expired_warning_count ?? 0} expired</div>
              <div><strong>Needs field inspection:</strong> {q3?.exposed_assets_count ? Math.max(0, (q3.exposed_assets_count || 0) - (q4?.inspected_assets_count || 0)) : 0} exposed asset(s)</div>
              {asmt.missing_inputs.length > 0 && (
                <div className="text-amber-950 bg-amber-50 border border-amber-200 rounded p-1.5">
                  <strong>Data gaps:</strong> {asmt.missing_inputs.join(" · ")}
                </div>
              )}
            </div>
          )}

          {/* Selected Grid Cell Provenance */}
          <div className="rounded-xl border border-slate-300 bg-slate-50 p-3 space-y-1.5">
            <strong className="text-sm text-[#122F40] block">Selected grid cell / feature</strong>
            {cellInspection && cellBin ? (
              <>
                <div className="flex items-center gap-2">
                  <span className="w-3.5 h-3.5 inline-block border border-slate-500" style={{ background: cellBin.colorHex }} />
                  <strong>{cellBin.label}</strong>
                </div>
                <div>Valid observed area: {cellInspection.valid_area_m2} m²</div>
                <div>New water area: {cellInspection.new_water_area_m2} m²</div>
                <div>Coverage ratio: {Math.round(cellInspection.coverage_ratio * 100)}%</div>
                <div>Persistent water: {cellInspection.has_persistent_water ? "Yes (blue outline)" : "No"}</div>
                <div>Status flag: {cellInspection.confidence_flag}</div>
                {inspected?.analysis && (
                  <div className="text-slate-600">
                    Analysis: {inspected.analysis.model_version} · Captured {formatIST(inspected.analysis.captured_at)}
                  </div>
                )}
              </>
            ) : (q3?.exposed_assets_count ?? 0) > 0 && (q4?.uninspected_exposed_count ?? 0) > 0 ? (
              <div className="text-amber-950 flex items-start gap-1.5">
                <ShieldAlert size={14} className="shrink-0 mt-0.5" aria-hidden="true" />
                <span>
                  {q4?.uninspected_exposed_count} exposed asset(s) remain uninspected. Click a cell or log an inspection below without inferring destruction.
                </span>
              </div>
            ) : (
              <p className="text-slate-600 m-0">
                Click a 250 m coverage cell or asset on the map to view valid area, exclusions, and inspection state.
              </p>
            )}
          </div>
        </aside>
      </div>

      <RiskDamagePanel
        incidentId={state.incident.id}
        latestAssessment={manifest?.assessment}
        hazardsCandidate={layers.hazards_candidate}
        onChanged={refresh}
        onErr={onErr}
      />
    </div>
  );
}
