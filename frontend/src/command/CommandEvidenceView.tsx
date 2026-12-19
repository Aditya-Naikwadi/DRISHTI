import { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, RefreshCw, Satellite, CloudRain } from "lucide-react";
import { api, formatIST, type IncidentState, type MapManifest, type ReplayDataset, type SourcesStatus } from "../client";
import { getConfiguredSatelliteStyleUrl } from "../map/layerRegistry";
import { SourceBadge } from "../shared";
import { evaluateWeatherFreshness, extractRainfallTimeSeries, formatRelativeAge } from "./commandLogic";

export function CommandEvidenceView({
  state,
  manifest,
  sources,
  layers,
  lastSynced,
  onBackToOverview,
}: {
  state: IncidentState;
  manifest: MapManifest | null;
  sources: SourcesStatus | null;
  layers: Record<string, GeoJSON.FeatureCollection>;
  lastSynced: string | null;
  onBackToOverview: () => void;
}) {
  const [replays, setReplays] = useState<ReplayDataset[]>([]);
  const [activeSceneIdx, setActiveSceneIdx] = useState(0);
  const [snapshotMode, setSnapshotMode] = useState<"before" | "after">("after");
  const [splitPct, setSplitPct] = useState(50);
  const [overlayOpacity, setOverlayOpacity] = useState(0.75);

  const [beforeImgUrl, setBeforeImgUrl] = useState<string | null>(null);
  const [afterImgUrl, setAfterImgUrl] = useState<string | null>(null);
  const [tileLoading, setTileLoading] = useState(false);
  const [tileErr, setTileErr] = useState("");
  const tileReqSeqRef = useRef(0);

  const satelliteStyleConfigured = Boolean(getConfiguredSatelliteStyleUrl());
  const analysis = manifest?.analysis;
  const hasAnalysisScene = Boolean(analysis?.id && analysis.status === "completed");

  useEffect(() => {
    const ctrl = new AbortController();
    void api<{ replays: ReplayDataset[] }>("replay", { signal: ctrl.signal })
      .then((res) => setReplays(res.replays || []))
      .catch(() => {});
    return () => ctrl.abort();
  }, [state.incident.id]);

  // Progressive tile loading with strict race guard & AbortController cancellation
  useEffect(() => {
    const reqSeq = ++tileReqSeqRef.current;
    const ctrl = new AbortController();
    let prevBefore: string | null = null;
    let prevAfter: string | null = null;

    if (!hasAnalysisScene || !analysis?.id) {
      setBeforeImgUrl(null);
      setAfterImgUrl(null);
      setTileErr("");
      setTileLoading(false);
      return;
    }

    setTileLoading(true);
    setTileErr("");

    // Standard Mercator zoom 11 tile covering Kalyan-Titwala (~73.16E, 19.27N) or fallback 11/1440/910
    const tileZ = 11;
    const tileX = 1440;
    const tileY = 910;
    const beforeUrl = `/api/map/tiles/${encodeURIComponent(analysis.id)}/${tileZ}/${tileX}/${tileY}.png?layer=backscatter`;
    const afterUrl = `/api/map/tiles/${encodeURIComponent(analysis.id)}/${tileZ}/${tileX}/${tileY}.png?layer=water_mask`;

    void Promise.all([
      fetch(beforeUrl, { signal: ctrl.signal, credentials: "same-origin" }).then((r) => (r.ok ? r.blob() : null)),
      fetch(afterUrl, { signal: ctrl.signal, credentials: "same-origin" }).then((r) => (r.ok ? r.blob() : null)),
    ])
      .then(([bBlob, aBlob]) => {
        if (ctrl.signal.aborted || tileReqSeqRef.current !== reqSeq) return;
        if (bBlob) {
          prevBefore = URL.createObjectURL(bBlob);
          setBeforeImgUrl(prevBefore);
        } else {
          setBeforeImgUrl(null);
        }
        if (aBlob) {
          prevAfter = URL.createObjectURL(aBlob);
          setAfterImgUrl(prevAfter);
        } else {
          setAfterImgUrl(null);
        }
      })
      .catch((ex) => {
        if (ctrl.signal.aborted || tileReqSeqRef.current !== reqSeq) return;
        setTileErr(ex instanceof Error ? ex.message : "Tile preview fetch failed");
      })
      .finally(() => {
        if (!ctrl.signal.aborted && tileReqSeqRef.current === reqSeq) {
          setTileLoading(false);
        }
      });

    return () => {
      ctrl.abort();
      if (prevBefore) URL.revokeObjectURL(prevBefore);
      if (prevAfter) URL.revokeObjectURL(prevAfter);
    };
  }, [analysis?.id, hasAnalysisScene, activeSceneIdx]);

  const replayFrames = replays[0]?.frames || [];
  const totalScenesCount = (hasAnalysisScene ? 1 : 0) + replayFrames.length;
  const singleSceneOnly = totalScenesCount <= 1 && !hasAnalysisScene;
  const activeFrame = replayFrames[activeSceneIdx] || null;

  const rainfallSeries = useMemo(() => extractRainfallTimeSeries(sources), [sources]);
  const warningFeatures = layers.warnings?.features || [];
  const stationFeatures = layers.stations?.features || [];

  return (
    <div className="space-y-5">
      <section className="panel space-y-3">
        <div className="row">
          <div>
            <h2>Satellite &amp; weather evidence viewer</h2>
            <p className="text-sm text-slate-600 m-0">
              Separates reference basemaps, radar observations, processed flood masks, official warnings, and station measurements.
            </p>
          </div>
          <button type="button" className="text-sm" onClick={onBackToOverview}>
            Back to Command overview
          </button>
        </div>

        <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700 flex flex-wrap items-center justify-between gap-2">
          <span>
            <strong>Refresh clock disclaimer:</strong> 5-second manifest polling detects server analysis updates. It does not mean a satellite images this location every 5 seconds.
          </span>
          <span className="chip">Dashboard synced: {lastSynced ? formatIST(lastSynced) : "Unavailable"}</span>
        </div>

        {/* Source Layer Separation */}
        <div className="grid md:grid-cols-3 gap-3 text-xs">
          <div className="rounded-xl border border-slate-200 p-3 space-y-1">
            <div className="row">
              <strong>1. Reference satellite basemap</strong>
              <SourceBadge kind={satelliteStyleConfigured ? "verified" : "unavailable"} label={satelliteStyleConfigured ? "Configured" : "Not configured"} />
            </div>
            <p className="text-slate-600 m-0">
              {satelliteStyleConfigured
                ? "Reference style configured; not an incident-specific flood measurement."
                : "VITE_SATELLITE_STYLE_URL not set; street basemap handles geographic reference."}
            </p>
          </div>

          <div className="rounded-xl border border-slate-200 p-3 space-y-1">
            <div className="row">
              <strong>2. Incident radar observation</strong>
              <SourceBadge kind={hasAnalysisScene ? "reported" : "unavailable"} label={hasAnalysisScene ? "Captured" : "None"} />
            </div>
            <div>Sensor: {hasAnalysisScene ? "Sentinel-1 SAR (VV + VH)" : "Not available"}</div>
            <div>Captured (IST): {analysis?.captured_at ? formatIST(analysis.captured_at) : "Unavailable"}</div>
            <div>Excluded area: {analysis?.excluded_km2 != null ? `${analysis.excluded_km2} km²` : "—"}</div>
          </div>

          <div className="rounded-xl border border-slate-200 p-3 space-y-1">
            <div className="row">
              <strong>3. Processed flood mask</strong>
              <SourceBadge kind={hasAnalysisScene ? "derived" : "unavailable"} label={analysis?.status || "Unavailable"} />
            </div>
            <div>Model: {analysis?.model_version || "None"}</div>
            <div>Processed (IST): {analysis?.completed_at ? formatIST(analysis.completed_at) : "Unavailable"}</div>
            <div>Received (IST): {lastSynced ? formatIST(lastSynced) : "Unavailable"}</div>
          </div>
        </div>
      </section>

      {/* Before / After Imagery & Mask Comparison */}
      <section className="panel space-y-4">
        <div className="row">
          <div className="flex items-center gap-2">
            <Satellite size={18} className="text-[#006B60]" aria-hidden="true" />
            <h3 className="m-0">Co-registered before / after inspection</h3>
          </div>
          {replayFrames.length > 0 && (
            <div className="flex flex-wrap gap-1.5" role="group" aria-label="Switch dated replay frame">
              {replayFrames.map((fr, idx) => (
                <button
                  key={idx}
                  type="button"
                  className={`min-h-[36px] px-2.5 text-xs ${activeSceneIdx === idx ? "primary" : ""}`}
                  onClick={() => setActiveSceneIdx(idx)}
                >
                  {fr.label}
                </button>
              ))}
            </div>
          )}
        </div>

        {!hasAnalysisScene && replayFrames.length === 0 ? (
          <div className="notice text-sm">
            Single-scene / no-raster state: no aligned radar image tiles or multi-date replay frames are currently loaded for this incident.
          </div>
        ) : (
          <div className="space-y-3">
            {singleSceneOnly && (
              <div className="rounded-lg border border-amber-300 bg-amber-50 p-2.5 text-xs text-amber-950">
                Single-scene mode: only one replay observation frame exists; before/after pair requires two co-registered dates.
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-3 text-xs bg-slate-50 border border-slate-200 rounded-xl p-3">
              <div className="flex gap-2" role="group" aria-label="Snapshot selector">
                <button
                  type="button"
                  aria-pressed={snapshotMode === "before"}
                  className={`min-h-[40px] px-3 ${snapshotMode === "before" ? "primary" : ""}`}
                  onClick={() => {
                    setSnapshotMode("before");
                    setSplitPct(0);
                  }}
                >
                  Before / Reference Backscatter
                </button>
                <button
                  type="button"
                  aria-pressed={snapshotMode === "after"}
                  className={`min-h-[40px] px-3 ${snapshotMode === "after" ? "primary" : ""}`}
                  onClick={() => {
                    setSnapshotMode("after");
                    setSplitPct(100);
                  }}
                >
                  After / Processed Flood Mask
                </button>
              </div>

              <label className="inline-flex items-center gap-2 font-normal">
                <span>Comparison slider ({splitPct}%)</span>
                <input
                  type="range"
                  min={0}
                  max={100}
                  value={splitPct}
                  aria-label="Before and after comparison split percentage"
                  onChange={(e) => setSplitPct(Number(e.target.value))}
                  className="w-32"
                />
              </label>

              <label className="inline-flex items-center gap-2 font-normal">
                <span>Mask opacity ({Math.round(overlayOpacity * 100)}%)</span>
                <input
                  type="range"
                  min={0.1}
                  max={1}
                  step={0.05}
                  value={overlayOpacity}
                  onChange={(e) => setOverlayOpacity(Number(e.target.value))}
                  className="w-24"
                />
              </label>
            </div>

            {tileLoading ? (
              <div className="rounded-xl border border-slate-200 p-6 text-center text-sm text-slate-600 inline-flex items-center gap-2 w-full justify-center">
                <RefreshCw size={16} className="animate-spin" aria-hidden="true" />
                Loading aligned raster tile progressively…
              </div>
            ) : beforeImgUrl || afterImgUrl ? (
              <div className="relative h-64 w-full max-w-xl mx-auto rounded-xl border border-slate-300 bg-slate-900 overflow-hidden">
                {beforeImgUrl && (
                  <img
                    src={beforeImgUrl}
                    alt="Reference radar backscatter tile"
                    className="absolute inset-0 w-full h-full object-contain"
                  />
                )}
                {afterImgUrl && (
                  <img
                    src={afterImgUrl}
                    alt="Processed new-water mask tile"
                    className="absolute inset-0 w-full h-full object-contain"
                    style={{
                      opacity: overlayOpacity,
                      clipPath: `inset(0 ${Math.max(0, 100 - splitPct)}% 0 0)`,
                    }}
                  />
                )}
              </div>
            ) : (
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs space-y-1">
                <strong>Numeric radar / replay summary (raster tile image absent)</strong>
                {tileErr && <div className="text-amber-800">{tileErr}</div>}
                {analysis?.new_water_km2 != null && (
                  <div>
                    New water: <strong>{analysis.new_water_km2} km²</strong> · Persistent water:{" "}
                    <strong>{analysis.persistent_water_km2 ?? 0} km²</strong> · Excluded: <strong>{analysis.excluded_km2 ?? 0} km²</strong>
                  </div>
                )}
                {activeFrame && (
                  <div>
                    {activeFrame.label}: {activeFrame.summary} ({formatIST(activeFrame.captured_at)})
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </section>

      {/* Official SACHET Warnings vs Weather Readings vs Rainfall Trend */}
      <div className="grid lg:grid-cols-2 gap-4">
        <section className="panel space-y-3" aria-label="Official hazard warnings">
          <div className="row">
            <h3 className="m-0 flex items-center gap-2">
              <AlertTriangle size={16} className="text-amber-700" aria-hidden="true" />
              Official Warnings (SACHET / District Advisories)
            </h3>
            <span className="chip">{warningFeatures.length} geometry feature(s)</span>
          </div>
          {warningFeatures.length === 0 ? (
            <div className="notice text-xs">
              No active mapped SACHET or district warning geometries received for this incident. Warnings remain separate from station rainfall readings.
            </div>
          ) : (
            <div className="space-y-2 text-xs max-h-60 overflow-y-auto">
              {warningFeatures.map((wf, idx) => {
                const p = (wf.properties || {}) as Record<string, unknown>;
                const fresh = evaluateWeatherFreshness({
                  status: String(p.status || "ok"),
                  observed_at: p.observed_at ? String(p.observed_at) : null,
                  valid_until: p.valid_until ? String(p.valid_until) : null,
                });
                return (
                  <div key={String(wf.id || idx)} className="rounded-xl border border-amber-300 bg-amber-50 p-3 space-y-1">
                    <div className="row">
                      <strong>{String(p.headline || p.provider || "Warning notice")}</strong>
                      <span className="chip">{fresh.label}</span>
                    </div>
                    <div>Source: {String(p.provider || "Official warning feed")}</div>
                    <div>Issued: {formatIST(p.observed_at ? String(p.observed_at) : null)} · Valid until: {formatIST(p.valid_until ? String(p.valid_until) : null)}</div>
                  </div>
                );
              })}
            </div>
          )}
        </section>

        <section className="panel space-y-3" aria-label="Weather observations and rainfall time series">
          <div className="row">
            <h3 className="m-0 flex items-center gap-2">
              <CloudRain size={16} className="text-[#0284C7]" aria-hidden="true" />
              Weather Providers &amp; Station Gauges
            </h3>
            <span className="chip">{stationFeatures.length} station(s)</span>
          </div>

          <div className="space-y-2 text-xs">
            {sources ? (
              Object.entries(sources.providers).map(([name, info]) => {
                const fresh = evaluateWeatherFreshness(info);
                const p = info.payload || {};
                const rainVal = p.rainfall_1h_mm ?? p.rainfall_mm ?? p.precipitation_mm ?? p.rainfall_24h_mm;
                const tempVal = p.temperature_c ?? p.temp_c;
                return (
                  <div key={name} className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-1">
                    <div className="row">
                      <strong className="uppercase">{name}</strong>
                      <span className="chip">{fresh.label}</span>
                    </div>
                    <div>
                      Measured: {formatIST(info.observed_at)} ({formatRelativeAge(info.observed_at)}) · Received: {formatIST(info.fetched_at)}
                    </div>
                    <div>
                      {rainVal != null ? `Rainfall: ${String(rainVal)} mm` : tempVal != null ? `Temperature: ${String(tempVal)} °C (no rainfall field)` : info.reason || info.status}
                    </div>
                  </div>
                );
              })
            ) : (
              <div className="notice text-xs">Weather source telemetry unavailable.</div>
            )}
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-3 space-y-2 text-xs">
            <strong>Rainfall Trend (Series-gated)</strong>
            {rainfallSeries.points.length === 0 ? (
              <p className="text-slate-600 m-0">{rainfallSeries.reason}</p>
            ) : (
              <div className="space-y-1">
                {rainfallSeries.points.map((pt, idx) => (
                  <div key={idx} className="flex items-center gap-2">
                    <span className="w-24 truncate text-slate-600">{pt.label}</span>
                    <div className="flex-1 h-3 bg-slate-100 rounded overflow-hidden">
                      <div className="h-full bg-[#0284C7]" style={{ width: `${Math.min(100, pt.mm * 2)}%` }} />
                    </div>
                    <span className="w-14 text-right font-semibold">{pt.mm} mm</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
