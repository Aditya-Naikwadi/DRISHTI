import { useMemo, useState } from "react";
import { Layers, ListFilter, SlidersHorizontal, X } from "lucide-react";
import { formatIST, type IncidentState, type InspectPayload, type MapManifest, type Role } from "../client";
import { MapView, type LayerToggles } from "../map/MapView";
import {
  buildScopedLayerCollections,
  isFloodHazardType,
  isLayerAllowedForRole,
  LAYER_GROUPS,
  LAYER_REGISTRY,
  type MapListFeature,
} from "../map/layerRegistry";
import { SourceBadge } from "../shared";
import { classifyEvidenceProvenance, formatRelativeAge } from "./commandLogic";

export function CommandFullMapView({
  state,
  manifest,
  layers,
  viewport,
  userRole,
  toggles,
  onToggleLayers,
  selectedFeatureUid,
  onSelectFeature,
  savedCamera,
  onCameraChange,
  onInspect,
  inspected,
  onOpenCase,
  onBackToOverview,
}: {
  state: IncidentState;
  manifest: MapManifest | null;
  layers: Record<string, GeoJSON.FeatureCollection>;
  viewport: { lat: number; lon: number; zoom: number };
  userRole: Role;
  toggles: LayerToggles;
  onToggleLayers: (next: LayerToggles) => void;
  selectedFeatureUid: string;
  onSelectFeature: (uid: string, feat: MapListFeature | null) => void;
  savedCamera: { center: [number, number]; zoom: number; bearing: number; pitch: number } | null;
  onCameraChange: (cam: { center: [number, number]; zoom: number; bearing: number; pitch: number }) => void;
  onInspect: (q: { cellId?: string; edgeId?: string; assetId?: string; hazardId?: string }) => void;
  inspected: InspectPayload | null;
  onOpenCase: (reportId: string) => void;
  onBackToOverview: () => void;
}) {
  const isExercise = state.incident.title.includes("[DEMO ONLY]");
  const floodHazard = isFloodHazardType(state.incident);
  const [blankCoord, setBlankCoord] = useState<{ lat: number; lon: number } | null>(null);
  const [queueQuery, setQueueQuery] = useState("");
  const [mobileSheetOpen, setMobileSheetOpen] = useState(false);
  const [mobileTab, setMobileTab] = useState<"layers" | "inspector" | "queue">("layers");

  const scoped = useMemo(
    () =>
      buildScopedLayerCollections({
        role: userRole,
        incidentId: state.incident.id,
        mode: isExercise ? "exercise" : "live",
        serverLayers: layers,
        state,
      }),
    [isExercise, layers, state, userRole],
  );

  const selectedFeature = useMemo(
    () => scoped.searchableFeatures.find((f) => f.uid === selectedFeatureUid) || null,
    [scoped.searchableFeatures, selectedFeatureUid],
  );

  const unresolvedReports = useMemo(
    () => state.reports.filter((r) => r.status !== "resolved"),
    [state.reports],
  );

  const filteredFeatures = useMemo(() => {
    const q = queueQuery.trim().toLowerCase();
    if (!q) return scoped.searchableFeatures;
    return scoped.searchableFeatures.filter((f) =>
      `${f.title} ${f.subtitle} ${f.layerLabel} ${f.status}`.toLowerCase().includes(q),
    );
  }, [queueQuery, scoped.searchableFeatures]);

  function layerTimeInfo(layerId: string): { observedAt: string | null } {
    if (layerId === "grid" || layerId === "hazards_candidate" || layerId === "hazards_verified") {
      return { observedAt: manifest?.analysis?.captured_at || null };
    }
    if (layerId === "warnings" || layerId === "stations") {
      return { observedAt: manifest?.weather_observed_at || null };
    }
    const feats = scoped.collections[layerId as keyof typeof scoped.collections]?.features || [];
    for (const f of feats) {
      const p = (f.properties || {}) as Record<string, unknown>;
      if (typeof p.observed_at === "string") return { observedAt: p.observed_at };
      if (typeof p.obs_time === "string") return { observedAt: p.obs_time };
    }
    return { observedAt: null };
  }

  const layerControlsContent = (
    <div className="space-y-3 text-xs">
      <div className="flex items-center justify-between gap-2">
        <strong className="text-sm text-[#122F40]">Grouped layers</strong>
        <label className="inline-flex items-center gap-1.5 font-normal">
          <span>Opacity</span>
          <input
            type="range"
            min={0.1}
            max={0.9}
            step={0.1}
            value={toggles.opacity}
            onChange={(e) => onToggleLayers({ ...toggles, opacity: Number(e.target.value) })}
            className="w-20"
          />
        </label>
      </div>

      {LAYER_GROUPS.map((grp) => {
        const defs = grp.layerIds
          .map((id) => LAYER_REGISTRY.find((d) => d.id === id))
          .filter((d): d is NonNullable<typeof d> => Boolean(d))
          .filter((d) => isLayerAllowedForRole(d, userRole))
          .filter((d) => floodHazard || (d.id !== "grid" && d.id !== "hazards_candidate" && d.id !== "hazards_verified"));
        if (!defs.length) return null;

        return (
          <div key={grp.id} className="space-y-1.5 border-t border-slate-200 pt-2">
            <div className="font-bold text-[#122F40] uppercase tracking-wide text-[11px]">{grp.label}</div>
            {defs.map((def) => {
              const stat = scoped.stats[def.id];
              const tk = def.toggleKey;
              const hasAuthorizedData = stat.count > 0;
              const checked = tk ? Boolean(toggles[tk] ?? true) && hasAuthorizedData : hasAuthorizedData;
              const tInfo = layerTimeInfo(def.id);
              return (
                <label
                  key={def.id}
                  className={`flex items-start gap-2 rounded-lg border p-2 font-normal ${
                    hasAuthorizedData ? "bg-white border-slate-200" : "bg-slate-50 border-slate-200 opacity-75"
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={!hasAuthorizedData || !tk}
                    onChange={(e) => {
                      if (!tk) return;
                      onToggleLayers({ ...toggles, [tk]: e.target.checked });
                    }}
                  />
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="font-semibold text-[#122F40]">{def.label}</div>
                    <div className="text-slate-600">{stat.reason}</div>
                    {tInfo.observedAt && (
                      <div className="text-slate-500">
                        Observed {formatIST(tInfo.observedAt)} ({formatRelativeAge(tInfo.observedAt)})
                      </div>
                    )}
                  </div>
                </label>
              );
            })}
          </div>
        );
      })}
    </div>
  );

  const inspectorAndQueueContent = (
    <div className="space-y-4 text-xs">
      <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-2">
        <div className="row">
          <strong className="text-sm text-[#122F40]">Evidence inspector</strong>
          {(selectedFeature || blankCoord) && (
            <button
              type="button"
              className="min-h-[32px] px-2 text-xs"
              onClick={() => {
                onSelectFeature("", null);
                setBlankCoord(null);
              }}
            >
              Clear
            </button>
          )}
        </div>

        {selectedFeature ? (
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-1.5">
              <strong className="text-sm text-[#122F40]">{selectedFeature.title}</strong>
              <SourceBadge
                kind={
                  classifyEvidenceProvenance(selectedFeature.layerId, selectedFeature.properties) === "Confirmed"
                    ? "verified"
                    : classifyEvidenceProvenance(selectedFeature.layerId, selectedFeature.properties) === "Reported"
                      ? "reported"
                      : "derived"
                }
                label={classifyEvidenceProvenance(selectedFeature.layerId, selectedFeature.properties)}
              />
            </div>
            <div>Layer: {selectedFeature.layerLabel}</div>
            <div>Source: {selectedFeature.source}</div>
            <div>
              Observed: {selectedFeature.observedAt ? `${formatIST(selectedFeature.observedAt)} (${formatRelativeAge(selectedFeature.observedAt)})` : "Time unknown"}
            </div>
            <div>Status: <strong>{selectedFeature.status}</strong></div>
            <div>Next action: {selectedFeature.nextAction}</div>
            {inspected?.affected_active_routes && inspected.affected_active_routes.length > 0 && (
              <div className="text-[#B42318] font-semibold">
                Affects {inspected.affected_active_routes.length} active route(s)
              </div>
            )}
            {selectedFeature.layerId === "reports" && typeof selectedFeature.properties.id === "string" && (
              <button
                type="button"
                className="primary w-full text-xs min-h-[40px]"
                onClick={() => onOpenCase(String(selectedFeature.properties.id))}
              >
                Open Case Review
              </button>
            )}
          </div>
        ) : blankCoord ? (
          <div className="space-y-1">
            <strong>Coordinates only (blank geography)</strong>
            <div>
              <code>{blankCoord.lat.toFixed(5)}, {blankCoord.lon.toFixed(5)}</code>
            </div>
            <p className="text-slate-600 m-0">
              No incident or report is created by clicking empty map geography.
            </p>
          </div>
        ) : (
          <p className="text-slate-600 m-0">
            Select any feature, cluster, or queue item below to inspect provenance, age, and status.
          </p>
        )}
      </div>

      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <strong className="text-sm text-[#122F40]">Synchronized list ({filteredFeatures.length})</strong>
          <span className="chip">{unresolvedReports.length} unresolved SOS</span>
        </div>
        <input
          value={queueQuery}
          onChange={(e) => setQueueQuery(e.target.value)}
          placeholder="Search loaded map features…"
        />
        <div className="max-h-72 overflow-y-auto space-y-1.5" role="list">
          {filteredFeatures.slice(0, 80).map((f) => {
            const active = f.uid === selectedFeatureUid;
            return (
              <button
                key={f.uid}
                type="button"
                onClick={() => {
                  setBlankCoord(null);
                  onSelectFeature(f.uid, f);
                  if (f.inspectQuery) onInspect(f.inspectQuery);
                }}
                className={`w-full text-left rounded-lg border p-2 min-h-[44px] ${
                  active ? "border-[#006B60] bg-[#E6F2F0]" : "border-slate-200 bg-white hover:bg-slate-50"
                }`}
              >
                <div className="flex items-center justify-between gap-1">
                  <strong className="text-[#122F40] truncate">{f.title}</strong>
                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 shrink-0">
                    {classifyEvidenceProvenance(f.layerId, f.properties)}
                  </span>
                </div>
                <div className="text-slate-600 truncate">{f.layerLabel} · {f.status}</div>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="m-0">Full-screen operations map · {state.incident.title}</h2>
          <small className="text-slate-600">
            Camera, zoom, and feature selection remain synchronized across Command screens.
          </small>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className="lg:hidden inline-flex items-center gap-1.5 text-sm"
            onClick={() => setMobileSheetOpen(true)}
          >
            <SlidersHorizontal size={16} aria-hidden="true" />
            Layers / Inspector / List
          </button>
          <button type="button" className="text-sm" onClick={onBackToOverview}>
            Return to Command overview
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
        <aside className="hidden lg:block lg:col-span-3 panel max-h-[780px] overflow-y-auto" aria-label="Operations map layers">
          {layerControlsContent}
        </aside>

        <section className="lg:col-span-6 panel space-y-3">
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
              setBlankCoord(null);
              onSelectFeature(uid, feat);
            }}
            onClickEmpty={(coords) => {
              onSelectFeature("", null);
              setBlankCoord(coords);
            }}
            onInspect={onInspect}
            initialCamera={savedCamera}
            onCameraChange={onCameraChange}
            alwaysShowLegend={true}
            hideBuiltinList={true}
            heightClass="h-[640px]"
            title="Full-screen Command operations GIS map"
          />
        </section>

        <aside className="hidden lg:block lg:col-span-3 panel max-h-[780px] overflow-y-auto" aria-label="Operations feature inspector and queue">
          {inspectorAndQueueContent}
        </aside>
      </div>

      {mobileSheetOpen && (
        <div
          className="lg:hidden fixed inset-0 z-50 flex items-end bg-slate-950/60"
          role="presentation"
          onClick={(e) => {
            if (e.target === e.currentTarget) setMobileSheetOpen(false);
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Map controls sheet"
            className="w-full max-h-[85vh] overflow-y-auto rounded-t-2xl bg-white p-4 space-y-3 bottom-safe"
          >
            <div className="row border-b border-slate-200 pb-2">
              <div className="flex gap-1.5">
                <button type="button" className={`min-h-[38px] px-2.5 text-xs ${mobileTab === "layers" ? "primary" : ""}`} onClick={() => setMobileTab("layers")}>
                  <Layers size={13} className="inline mr-1" /> Layers
                </button>
                <button type="button" className={`min-h-[38px] px-2.5 text-xs ${mobileTab === "inspector" ? "primary" : ""}`} onClick={() => setMobileTab("inspector")}>
                  Inspector
                </button>
                <button type="button" className={`min-h-[38px] px-2.5 text-xs ${mobileTab === "queue" ? "primary" : ""}`} onClick={() => setMobileTab("queue")}>
                  <ListFilter size={13} className="inline mr-1" /> List
                </button>
              </div>
              <button type="button" className="min-h-[38px] px-2.5 text-xs" onClick={() => setMobileSheetOpen(false)}>
                <X size={16} /> Close
              </button>
            </div>
            {mobileTab === "layers" ? layerControlsContent : inspectorAndQueueContent}
          </div>
        </div>
      )}
    </div>
  );
}
