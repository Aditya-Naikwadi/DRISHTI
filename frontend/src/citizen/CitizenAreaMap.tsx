import { useMemo, useState } from "react";
import { AlertTriangle, FileWarning, List, Map as MapIcon, X } from "lucide-react";
import { formatIST, type CitizenGeoCache } from "../client";
import type { MapListFeature } from "../map/layerRegistry";
import { MapView, type LocalLandmarkOption } from "../map/MapView";
import { EmptyState } from "../shared";
import {
  buildPublicMapLayers,
  evaluateAlertFeed,
} from "./publicFeedsLogic";

export function CitizenAreaMap({
  geoCache,
  viewport,
  online,
  lowBandwidth,
  walkthroughActive,
  initialFocusId,
  onReportIssue,
  onOpenAlerts,
  onOpenShelters,
}: {
  geoCache: CitizenGeoCache | null;
  viewport: { lat: number; lon: number; zoom: number };
  online: boolean;
  lowBandwidth: boolean;
  walkthroughActive: boolean;
  initialFocusId?: string | null;
  onReportIssue: (prefill?: { landmark?: string; lat?: number; lon?: number }) => void;
  onOpenAlerts: () => void;
  onOpenShelters: () => void;
}) {
  const [viewMode, setViewMode] = useState<"map" | "list">("map");
  const [selectedFeature, setSelectedFeature] = useState<MapListFeature | null>(null);
  const [sheetOpen, setSheetOpen] = useState(false);

  const evaluatedAlerts = useMemo(
    () => evaluateAlertFeed(geoCache?.alerts_feed, online),
    [geoCache?.alerts_feed, online],
  );

  const { extraLayers, hasHazardLayer } = useMemo(
    () => buildPublicMapLayers(geoCache, evaluatedAlerts),
    [evaluatedAlerts, geoCache],
  );

  const publicLandmarks = useMemo<LocalLandmarkOption[]>(
    () => [
      ...(geoCache?.sites || []).map((s) => ({
        id: s.id,
        label: s.name,
        lat: s.latitude,
        lon: s.longitude,
        kind: s.receiving_authorized ? `${s.site_type} (verified)` : `${s.site_type} (reference)`,
      })),
      ...(geoCache?.communities || []).map((c) => ({
        id: c.community_id,
        label: c.name,
        lat: c.centroid_lat,
        lon: c.centroid_lon,
        kind: "Area landmark",
      })),
    ],
    [geoCache],
  );

  const focusedPin = useMemo(() => {
    if (!initialFocusId || !geoCache?.sites) return null;
    const hit = geoCache.sites.find((s) => s.id === initialFocusId);
    return hit ? { lat: hit.latitude, lon: hit.longitude } : null;
  }, [geoCache?.sites, initialFocusId]);

  const facilityFeatures = extraLayers.public_facilities?.features || [];
  const advisoryFeatures = extraLayers.public_advisories?.features || [];

  return (
    <section className="panel space-y-4" aria-label="Citizen public area map">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 pb-3">
        <div>
          <p className="eyebrow m-0">Public geographic map · Kalyan–Titwala</p>
          <h1 className="text-xl m-0">Public area map &amp; verified facilities</h1>
          <small className="text-slate-700 block">
            Shows approved public facilities and advisory layers only. Private SOS reports, phone notes, and rescue crew locations are never exposed here.
          </small>
        </div>
        <div className="flex flex-wrap gap-2">
          <div className="inline-flex rounded-xl border border-slate-300 overflow-hidden" role="group" aria-label="Area view mode">
            <button
              type="button"
              className={`min-h-[44px] px-3 rounded-none border-0 text-sm inline-flex items-center gap-1.5 ${viewMode === "map" ? "primary" : ""}`}
              aria-pressed={viewMode === "map"}
              onClick={() => setViewMode("map")}
            >
              <MapIcon size={15} aria-hidden="true" />
              <span>Map</span>
            </button>
            <button
              type="button"
              className={`min-h-[44px] px-3 rounded-none border-0 text-sm inline-flex items-center gap-1.5 ${viewMode === "list" ? "primary" : ""}`}
              aria-pressed={viewMode === "list"}
              onClick={() => setViewMode("list")}
            >
              <List size={15} aria-hidden="true" />
              <span>List ({facilityFeatures.length + advisoryFeatures.length})</span>
            </button>
          </div>
          <button
            type="button"
            className="primary text-sm inline-flex items-center gap-1.5"
            onClick={() =>
              onReportIssue(
                selectedFeature
                  ? {
                      landmark: selectedFeature.title,
                      lat: selectedFeature.center?.[1],
                      lon: selectedFeature.center?.[0],
                    }
                  : undefined,
              )
            }
          >
            <FileWarning size={15} aria-hidden="true" />
            <span>Report an issue</span>
          </button>
        </div>
      </div>

      {!hasHazardLayer && (
        <div role="status" className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-sm text-[#122F40] flex flex-wrap items-center justify-between gap-2">
          <span>
            <strong>No current impact layer available.</strong> Street map and public facilities remain active.
          </span>
          <div className="flex flex-wrap gap-2">
            <button type="button" className="text-xs min-h-[38px] px-3" onClick={onOpenAlerts}>
              Official alerts
            </button>
            <button type="button" className="text-xs min-h-[38px] px-3" onClick={onOpenShelters}>
              Shelter directory
            </button>
          </div>
        </div>
      )}

      {walkthroughActive && (
        <div className="rounded-xl border-2 border-amber-400 bg-amber-50 p-3 text-sm text-amber-950 flex items-center gap-2">
          <AlertTriangle size={16} className="shrink-0 text-amber-800" aria-hidden="true" />
          <span>
            <strong>Illustrated drill practice active:</strong> exercise scenarios are strictly isolated from live public operations.
          </span>
        </div>
      )}

      {viewMode === "map" ? (
        online && !lowBandwidth ? (
          <MapView
            viewport={geoCache?.viewport || viewport}
            role="citizen"
            mode={walkthroughActive ? "exercise" : "live"}
            extraLayers={extraLayers}
            pin={focusedPin}
            localLandmarks={publicLandmarks}
            heightClass="h-[420px]"
            title="Public Citizen Area Map"
            onSelectFeatureUid={(_uid, feat) => {
              setSelectedFeature(feat);
              if (feat) setSheetOpen(true);
            }}
            schematicSlot={
              walkthroughActive ? (
                <div className="rounded-xl border border-amber-300 bg-white p-4 text-sm text-[#122F40] space-y-1">
                  <strong>Isolated Exercise Practice Mode</strong>
                  <p className="m-0 text-slate-700">
                    Fictional drill grids are excluded from this real-world Kalyan–Titwala street view so practice nodes never masquerade as real streets.
                  </p>
                </div>
              ) : undefined
            }
          />
        ) : (
          <EmptyState
            title="Interactive basemap tiles paused"
            detail={
              lowBandwidth
                ? "Low-bandwidth mode is on. Switch to List view above or disable Low-bandwidth under More."
                : "Offline: street tiles are unreachable, but public list data and emergency reporting remain available."
            }
            actionLabel="Switch to List view"
            onAction={() => setViewMode("list")}
          />
        )
      ) : (
        <div className="space-y-3" role="list" aria-label="Public map items">
          {facilityFeatures.length === 0 && advisoryFeatures.length === 0 ? (
            <EmptyState
              title="No mapped public facilities or advisory zones cached"
              detail="Sync cached places online or switch to the official alerts / reporting views."
              actionLabel="Report an issue manually"
              onAction={() => onReportIssue()}
            />
          ) : (
            [...advisoryFeatures, ...facilityFeatures].map((f, idx) => {
              const p = (f.properties || {}) as Record<string, unknown>;
              const title = String(p.name || "Public item");
              const status = String(p.status || "Listed");
              const source = String(p.source || "Public geo-cache");
              const obs = typeof p.observed_at === "string" ? p.observed_at : null;
              const coords = f.geometry.type === "Point" ? (f.geometry.coordinates as [number, number]) : null;
              return (
                <article
                  key={String(f.id || idx)}
                  className="rounded-xl border border-slate-200 bg-white p-3.5 flex flex-wrap items-center justify-between gap-2"
                >
                  <div className="space-y-0.5 text-sm">
                    <strong className="text-[#122F40]">{title}</strong>
                    <div className="text-xs text-slate-700">
                      {status} · Source: {source}
                      {obs ? ` · Confirmed: ${formatIST(obs)}` : ""}
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      className="text-xs min-h-[40px] px-3"
                      onClick={() => {
                        setSelectedFeature({
                          uid: String(f.id || idx),
                          layerId: "public_facilities",
                          layerLabel: "Public feature",
                          title,
                          subtitle: status,
                          source,
                          observedAt: obs,
                          status,
                          nextAction: String(p.next_action || "Inspect"),
                          center: coords,
                          properties: p,
                        });
                        setSheetOpen(true);
                      }}
                    >
                      Details
                    </button>
                    <button
                      type="button"
                      className="primary text-xs min-h-[40px] px-3"
                      onClick={() =>
                        onReportIssue({
                          landmark: title,
                          lat: coords?.[1],
                          lon: coords?.[0],
                        })
                      }
                    >
                      Report issue here
                    </button>
                  </div>
                </article>
              );
            })
          )}
        </div>
      )}

      {/* Selected Place Detail Bottom Sheet / Card */}
      {sheetOpen && selectedFeature && (
        <div
          role="region"
          aria-label="Selected place details"
          className="rounded-2xl border-2 border-[#006B60] bg-[#E6F2F0]/40 p-4 space-y-2.5"
        >
          <div className="flex items-start justify-between gap-2">
            <div>
              <p className="eyebrow m-0">{selectedFeature.layerLabel}</p>
              <h2 className="text-lg m-0">{selectedFeature.title}</h2>
            </div>
            <button
              type="button"
              onClick={() => setSheetOpen(false)}
              className="min-h-[40px] px-2.5 text-xs inline-flex items-center gap-1"
            >
              <X size={14} aria-hidden="true" />
              <span>Close</span>
            </button>
          </div>
          <dl className="grid sm:grid-cols-2 gap-2 text-xs m-0">
            <div>
              <dt className="text-slate-600">Source</dt>
              <dd className="font-medium m-0">{selectedFeature.source}</dd>
            </div>
            <div>
              <dt className="text-slate-600">Observed / verified time</dt>
              <dd className="font-medium m-0">
                {selectedFeature.observedAt ? formatIST(selectedFeature.observedAt) : "Not timestamped"}
              </dd>
            </div>
            <div>
              <dt className="text-slate-600">Current status / validity</dt>
              <dd className="font-medium m-0">
                {selectedFeature.status}
                {typeof selectedFeature.properties.valid_until === "string"
                  ? ` (until ${formatIST(selectedFeature.properties.valid_until)})`
                  : ""}
              </dd>
            </div>
            <div>
              <dt className="text-slate-600">Limitations</dt>
              <dd className="font-medium m-0">
                {String(
                  selectedFeature.properties.limitations ||
                    "Public map location does not verify road passability or rescue arrival time.",
                )}
              </dd>
            </div>
          </dl>
          <div className="flex flex-wrap gap-2 pt-1">
            <button
              type="button"
              className="primary text-sm"
              onClick={() =>
                onReportIssue({
                  landmark: selectedFeature.title,
                  lat: selectedFeature.center?.[1],
                  lon: selectedFeature.center?.[0],
                })
              }
            >
              Report an issue at this location
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
