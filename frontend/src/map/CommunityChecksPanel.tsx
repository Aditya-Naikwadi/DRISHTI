import { useCallback, useEffect, useMemo, useState } from "react";
import { api, formatIST } from "../client";
import { MapView } from "./MapView";
import { isValidWgs84Pair, type LayerId } from "./layerRegistry";
import { describeOverlookedExplanation } from "../command/commandLogic";

export type CommunityItem = {
  id?: string;
  community_id?: string;
  external_community_id?: string | null;
  name: string;
  population_estimate?: number | null;
  population_total?: number | null;
  population_note?: string;
  population_label?: string;
  estimated_trapped?: null;
  estimated_trapped_display?: string;
  evacuation_status_display?: string;
  latitude?: number;
  longitude?: number;
  geometry?: GeoJSON.Geometry;
  representative_point?: boolean;
  source_name?: string | null;
  state?: string;
  state_label: string;
  classification?: string;
  color_indicator: "red" | "orange" | "purple" | "blue" | "grey" | "teal" | "slate" | "amber";
  exposure_state?: string;
  reporting_state?: string;
  comms_state?: string;
  comms_status?: string;
  contact_state?: string;
  evacuation_state?: string;
  sos_count: number | null;
  total_cells?: number;
  valid_cells?: number;
  flood_cells?: number;
  valid_coverage_pct?: number;
  flooded_fraction?: number | null;
  proximity_m?: number | null;
  raster_observation_age_min?: number | null;
  elapsed_minutes?: number | null;
  heartbeat_age_minutes?: number | null;
  as_of_ist?: string;
  reasons?: string[];
  why_flagged?: string;
  card_text?: string;
  next_action?: string;
  next_verification_step?: string;
  threshold_checks?: Record<string, Record<string, unknown>>;
  evidence_sources?: Record<string, unknown>;
  badge_label?: string;
  last_reporting_ist?: string | null;
  is_demo?: boolean;
  data_mode?: string;
};

type CommunitiesPayload = {
  incident_id: string;
  engine_mode?: "overlooked_6input" | "chiplun_exercise";
  storage_mode?: string;
  estimated_trapped: null;
  as_of_utc?: string;
  as_of_ist?: string;
  evaluated_at?: string;
  evaluated_at_ist?: string;
  exposure_started_ist?: string | null;
  rule_basis?: string;
  policy?: Record<string, unknown>;
  raster_layer?: {
    id: string;
    source: string;
    observed_at: string;
    observed_at_ist: string;
    crs: string;
    bbox_geojson: GeoJSON.Polygon;
  } | null;
  hazards?: Array<{ id: string; geometry: GeoJSON.Geometry }>;
  communities: CommunityItem[];
  summary: Record<string, number>;
};

const COLOR_HEX: Record<string, string> = {
  red: "#dc2626",
  orange: "#ea580c",
  purple: "#7e22ce",
  blue: "#2563eb",
  teal: "#0d9488",
  slate: "#475569",
  amber: "#d97706",
  grey: "#64748b",
};

const BADGE_CLASS: Record<string, string> = {
  red: "bg-rose-100 text-rose-900 border border-rose-300",
  orange: "bg-amber-100 text-amber-950 border border-amber-400",
  purple: "bg-purple-100 text-purple-900 border border-purple-300",
  blue: "bg-sky-100 text-sky-900 border border-sky-300",
  teal: "bg-teal-100 text-teal-900 border border-teal-300",
  slate: "bg-slate-200 text-slate-900 border border-slate-400",
  amber: "bg-yellow-100 text-yellow-900 border border-yellow-400",
  grey: "bg-slate-100 text-slate-700 border border-slate-300",
};

function keyOf(c: CommunityItem): string {
  return String(c.community_id || c.external_community_id || c.id || c.name);
}

function LocalSpatialPlot({
  communities,
  hazards,
  rasterBbox,
  selectedKey,
  onSelect,
}: {
  communities: CommunityItem[];
  hazards: Array<{ id: string; geometry: GeoJSON.Geometry }>;
  rasterBbox?: GeoJSON.Polygon | null;
  selectedKey: string;
  onSelect: (k: string) => void;
}) {
  const pts: Array<[number, number]> = [];
  for (const c of communities) {
    if (c.geometry?.type === "Polygon") {
      for (const p of c.geometry.coordinates[0] || []) pts.push([p[0], p[1]]);
    } else if (c.geometry?.type === "MultiPolygon") {
      for (const poly of c.geometry.coordinates) {
        for (const p of poly[0] || []) pts.push([p[0], p[1]]);
      }
    } else if (c.longitude != null && c.latitude != null) {
      pts.push([c.longitude, c.latitude]);
    }
  }
  if (rasterBbox?.coordinates?.[0]) {
    for (const p of rasterBbox.coordinates[0]) pts.push([p[0], p[1]]);
  }
  for (const h of hazards) {
    if (h.geometry.type === "Polygon") {
      for (const p of h.geometry.coordinates[0] || []) pts.push([p[0], p[1]]);
    }
  }

  const minX = pts.length ? Math.min(...pts.map((p) => p[0])) - 0.002 : 73.518;
  const maxX = pts.length ? Math.max(...pts.map((p) => p[0])) + 0.002 : 74.24;
  const minY = pts.length ? Math.min(...pts.map((p) => p[1])) - 0.002 : 16.69;
  const maxY = pts.length ? Math.max(...pts.map((p) => p[1])) + 0.002 : 17.54;
  const W = 680;
  const H = 290;
  const px = (lon: number) => 34 + ((lon - minX) / Math.max(1e-6, maxX - minX)) * (W - 68);
  const py = (lat: number) => H - 34 - ((lat - minY) / Math.max(1e-6, maxY - minY)) * (H - 68);

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-[290px] bg-slate-50 rounded-xl border border-slate-200" role="img" aria-label="Overlooked settlements and flood mask coverage plot">
      <rect x={0} y={0} width={W} height={H} fill="#f8fafc" />
      <text x={14} y={20} fontSize="11" fill="#475569" fontWeight="600">
        Offline Vector &amp; Raster Coverage Plot (WGS84 Lon/Lat) · Trapped count always Unknown
      </text>
      {rasterBbox?.coordinates?.[0] && (
        <polygon
          points={rasterBbox.coordinates[0].map((p) => `${px(p[0]).toFixed(1)},${py(p[1]).toFixed(1)}`).join(" ")}
          fill="#0284c7"
          fillOpacity={0.07}
          stroke="#0284c7"
          strokeDasharray="5 3"
          strokeWidth={1.5}
        />
      )}
      {hazards.map((h) => {
        if (h.geometry.type !== "Polygon") return null;
        return (
          <polygon
            key={h.id}
            points={(h.geometry.coordinates[0] || []).map((p) => `${px(p[0]).toFixed(1)},${py(p[1]).toFixed(1)}`).join(" ")}
            fill="#fb6a4a"
            fillOpacity={0.25}
            stroke="#b91c1c"
            strokeWidth={1.8}
          />
        );
      })}
      {communities.map((c) => {
        const k = keyOf(c);
        const hex = COLOR_HEX[c.color_indicator] || "#64748b";
        const sel = k === selectedKey;
        if (c.geometry?.type === "Polygon") {
          const ring = c.geometry.coordinates[0] || [];
          const cx = ring.reduce((acc, p) => acc + p[0], 0) / Math.max(1, ring.length);
          const cy = ring.reduce((acc, p) => acc + p[1], 0) / Math.max(1, ring.length);
          return (
            <g key={k} className="cursor-pointer" onClick={() => onSelect(k)}>
              <polygon
                points={ring.map((p) => `${px(p[0]).toFixed(1)},${py(p[1]).toFixed(1)}`).join(" ")}
                fill={hex}
                fillOpacity={0.35}
                stroke={sel ? "#0f172a" : hex}
                strokeWidth={sel ? 3 : 1.8}
              />
              <text x={px(cx)} y={py(cy) + 3} textAnchor="middle" fontSize="10" fontWeight="700" fill="#0f172a">
                {k}
              </text>
            </g>
          );
        }
        if (c.longitude == null || c.latitude == null) return null;
        const cx = px(c.longitude);
        const cy = py(c.latitude);
        return (
          <g key={k} className="cursor-pointer" onClick={() => onSelect(k)}>
            <circle cx={cx} cy={cy} r={sel ? 10 : 7.5} fill={hex} stroke="#ffffff" strokeWidth={2} />
            <text x={cx + 10} y={cy + 3} fontSize="10.5" fontWeight="700" fill="#0f172a">
              {c.name.replace(" [Exercise]", "")} ({c.state_label})
            </text>
          </g>
        );
      })}
    </svg>
  );
}

export function CommunityChecksPanel({
  incidentId,
  incidentCenter,
  live = false,
  syncSeq = 0,
  refresh,
  onSelectIncident,
  onErr,
}: {
  incidentId: string;
  incidentCenter: { lat: number; lon: number; zoom: number };
  layers?: Record<string, GeoJSON.FeatureCollection>;
  live?: boolean;
  syncSeq?: number;
  refresh: () => Promise<void>;
  onSelectIncident?: (incId: string) => Promise<void>;
  onErr: (msg: string) => void;
}) {
  const [data, setData] = useState<CommunitiesPayload | null>(null);
  const [selectedKey, setSelectedKey] = useState<string>("");
  const [stateFilter, setStateFilter] = useState<string>("");
  const [sortBy, setSortBy] = useState<"name" | "state" | "flood" | "pop">("state");
  const [sortAsc, setSortAsc] = useState(true);
  const [busy, setBusy] = useState(false);

  const [uploadType, setUploadType] = useState<"flood_raster" | "settlements_geojson" | "sos_reports" | "team_observations" | "comms_status" | "evacuations">("settlements_geojson");
  const [uploadObsAt, setUploadObsAt] = useState("2026-07-20T03:00:00Z");
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadStatus, setUploadStatus] = useState("");
  const [localNotes, setLocalNotes] = useState<Record<string, { note: string; checkedAt: string }>>(() => {
    try {
      return JSON.parse(localStorage.getItem("drishti.coverage.notes.v1") || "{}") as Record<string, { note: string; checkedAt: string }>;
    } catch {
      return {};
    }
  });
  const [noteDraft, setNoteDraft] = useState("");

  const loadCommunities = useCallback(async () => {
    try {
      const qs = stateFilter ? `?state=${encodeURIComponent(stateFilter)}` : "";
      const res = await api<CommunitiesPayload>(`drishti/incidents/${incidentId}/communities${qs}`);
      setData(res);
    } catch (ex) {
      onErr(ex instanceof Error ? ex.message : "Failed to load overlooked communities");
    }
  }, [incidentId, stateFilter, onErr]);

  useEffect(() => {
    void loadCommunities();
  }, [loadCommunities, syncSeq]);

  useEffect(() => {
    if (live) return;
    let active = true;
    const timer = window.setInterval(() => {
      if (active && document.visibilityState === "visible" && navigator.onLine) void loadCommunities();
    }, 5000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [live, loadCommunities]);

  const communityExtraLayers = useMemo<Partial<Record<LayerId, GeoJSON.FeatureCollection>>>(() => {
    const communityFeatures: GeoJSON.Feature[] = [];
    for (const c of data?.communities || []) {
      const k = keyOf(c);
      const isEastCampExercise =
        Boolean(c.is_demo) ||
        c.data_mode === "exercise" ||
        c.name.toLowerCase().includes("east camp");
      // Keep East camp & unverified exercise markers off the real geographic map unless separately georeferenced live data
      if (isEastCampExercise) continue;

      if (c.geometry) {
        communityFeatures.push({
          type: "Feature",
          id: k,
          geometry: c.geometry,
          properties: {
            id: k,
            name: c.name,
            kind: "shelter",
            status: c.state_label,
            source: c.source_name || "Community registry",
            observed_at: c.last_reporting_ist || null,
            next_action: c.next_action || c.next_verification_step || "Review",
          },
        });
      } else if (isValidWgs84Pair(c.longitude, c.latitude) && !c.representative_point) {
        communityFeatures.push({
          type: "Feature",
          id: k,
          geometry: { type: "Point", coordinates: [Number(c.longitude), Number(c.latitude)] },
          properties: {
            id: k,
            name: c.name,
            kind: "shelter",
            status: c.state_label,
            source: c.source_name || "Community point",
            observed_at: c.last_reporting_ist || null,
            next_action: c.next_action || c.next_verification_step || "Review",
          },
        });
      }
    }
    const hazardFeatures: GeoJSON.Feature[] = (data?.hazards || []).map((h) => ({
      type: "Feature",
      id: h.id,
      geometry: h.geometry,
      properties: {
        id: h.id,
        hazard_type: "flood",
        review_status: "reviewed",
        source_type: "flood_observation",
      },
    }));
    return {
      operations: { type: "FeatureCollection", features: communityFeatures },
      hazards_verified: { type: "FeatureCollection", features: hazardFeatures },
    };
  }, [data?.communities, data?.hazards]);

  const sorted = useMemo(() => {
    const list = [...(data?.communities || [])];
    list.sort((a, b) => {
      let cmp = 0;
      if (sortBy === "name") cmp = a.name.localeCompare(b.name);
      else if (sortBy === "state") cmp = a.state_label.localeCompare(b.state_label);
      else if (sortBy === "flood") cmp = (a.flood_cells ?? -1) - (b.flood_cells ?? -1);
      else if (sortBy === "pop") cmp = ((a.population_total ?? a.population_estimate ?? -1) - (b.population_total ?? b.population_estimate ?? -1));
      return sortAsc ? cmp : -cmp;
    });
    return list;
  }, [data?.communities, sortBy, sortAsc]);

  const selected =
    data?.communities.find((c) => keyOf(c) === selectedKey) ||
    data?.communities.find((c) => c.state === "check_contact") ||
    data?.communities[0] ||
    null;

  const isOverlooked = data?.engine_mode === "overlooked_6input";

  async function runAction(fn: () => Promise<unknown>) {
    setBusy(true);
    onErr("");
    try {
      await fn();
      await loadCommunities();
      await refresh();
    } catch (ex) {
      onErr(ex instanceof Error ? ex.message : "Action failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      <section className="panel space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h2>Potentially overlooked communities &amp; checks</h2>
            <span className="px-2 py-0.5 rounded bg-amber-100 text-amber-950 text-xs font-semibold border border-amber-300">
              Exercise / Replay only
            </span>
            {data?.storage_mode && <span className="chip">{data.storage_mode}</span>}
          </div>
          <div className="flex flex-wrap gap-2 text-xs">
            <button
              type="button"
              className="primary"
              disabled={busy}
              onClick={() =>
                void runAction(async () => {
                  const res = await api<{ incident_id: string }>("drishti/exercise/kolhapur/reset", { method: "POST" });
                  setStateFilter("");
                  setSelectedKey("");
                  if (onSelectIncident) await onSelectIncident(res.incident_id);
                })
              }
            >
              Load Kolhapur Offline Replay
            </button>
          </div>
        </div>

        <div className="text-xs text-slate-600">
          {data?.rule_basis || "Rule-based decision support only · Trapped count always Unknown"} · As of:{" "}
          <strong>{data?.as_of_ist || data?.evaluated_at_ist || formatIST(data?.evaluated_at)}</strong>
        </div>

        {data?.summary && (
          <div className="flex flex-wrap gap-2 text-xs">
            <button type="button" className={!stateFilter ? "primary" : ""} onClick={() => setStateFilter("")}>
              All ({data.summary.total ?? data.communities.length})
            </button>
            <button type="button" className={stateFilter === "check_contact" ? "primary" : ""} onClick={() => setStateFilter("check_contact")}>
              Check contact: {data.summary.check_contact ?? 0}
            </button>
            <button type="button" className={stateFilter === "reporting_unavailable" ? "primary" : ""} onClick={() => setStateFilter("reporting_unavailable")}>
              Reporting unavailable: {data.summary.reporting_unavailable ?? 0}
            </button>
            <button type="button" className={stateFilter === "sos_received" ? "primary" : ""} onClick={() => setStateFilter("sos_received")}>
              Active assistance (SOS): {data.summary.sos_received ?? 0}
            </button>
            <button type="button" className={stateFilter === "exposure_unknown" ? "primary" : ""} onClick={() => setStateFilter("exposure_unknown")}>
              Unknown exposure: {data.summary.exposure_unknown ?? 0}
            </button>
            <span className="pill">Contact verified: {data.summary.contact_verified ?? 0}</span>
            <span className="pill">Evacuation recorded: {data.summary.evacuation_recorded ?? 0}</span>
            <span className="pill">Below threshold: {data.summary.below_demo_threshold ?? 0}</span>
            <span className="pill">People trapped: Unknown</span>
          </div>
        )}

        <div className="flex flex-wrap gap-2 text-[11px]">
          <span className={`px-2 py-0.5 rounded ${BADGE_CLASS.orange}`}>Check contact</span>
          <span className={`px-2 py-0.5 rounded ${BADGE_CLASS.red}`}>SOS received</span>
          <span className={`px-2 py-0.5 rounded ${BADGE_CLASS.purple}`}>Reporting unavailable</span>
          <span className={`px-2 py-0.5 rounded ${BADGE_CLASS.blue}`}>Contact verified / Monitoring</span>
          <span className={`px-2 py-0.5 rounded ${BADGE_CLASS.teal}`}>Evacuation recorded</span>
          <span className={`px-2 py-0.5 rounded ${BADGE_CLASS.grey}`}>Exposure unknown</span>
          <span className={`px-2 py-0.5 rounded ${BADGE_CLASS.slate}`}>Below threshold (never safe)</span>
        </div>

        <MapView
          viewport={incidentCenter}
          incidentId={incidentId}
          role="command"
          mode={isOverlooked ? "replay" : "exercise"}
          extraLayers={communityExtraLayers}
          heightClass="h-[320px]"
          title="Overlooked communities GIS map"
          onSelectFeatureUid={(uid) => {
            const rawKey = uid.split(":").slice(1).join(":");
            if (rawKey) setSelectedKey(rawKey);
          }}
          schematicLabel="Exercise schematic (non-geographic)"
          schematicSlot={
            <LocalSpatialPlot
              communities={data?.communities || []}
              hazards={data?.hazards || []}
              rasterBbox={data?.raster_layer?.bbox_geojson || null}
              selectedKey={selected ? keyOf(selected) : ""}
              onSelect={setSelectedKey}
            />
          }
        />

        {selected && (
          <div className="bg-amber-50/60 border border-amber-300 rounded-xl p-4 text-xs space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="font-bold text-sm text-slate-900">
                {selected.name}{" "}
                <span className={`ml-1 px-2 py-0.5 rounded-full text-xs ${BADGE_CLASS[selected.color_indicator]}`}>
                  {selected.state_label}
                </span>
              </div>
              {selected.representative_point && <span className="chip">Representative point proximity only</span>}
            </div>

            <div className="whitespace-pre-line text-slate-800 bg-white rounded-lg p-3 border border-amber-200">
              {selected.card_text || selected.why_flagged}
            </div>

            {(() => {
              const feedHealthy = typeof navigator === "undefined" ? true : navigator.onLine;
              const exp = describeOverlookedExplanation({
                state: selected.state,
                reportingState: selected.reporting_state,
                commsState: selected.comms_state || selected.comms_status,
                evacuationState: selected.evacuation_state,
                sosCount: selected.sos_count,
                feedConnected: feedHealthy,
              });
              return (
                <div className="rounded-lg bg-slate-50 border border-slate-200 p-3 space-y-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <strong>Reporting &amp; coverage interpretation: {exp.coverageBadge}</strong>
                    {selected.name.toLowerCase().includes("east camp") && (
                      <span className="chip">Exercise example kept off live geographic map</span>
                    )}
                  </div>
                  <p className="text-slate-700 m-0">{exp.explanation}</p>
                </div>
              );
            })()}

            <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-2 bg-white rounded-lg p-3 border border-slate-200">
              <div>
                <div className="text-slate-500">Settlement population (Total only)</div>
                <strong>{selected.population_label || selected.population_note || `${selected.population_total ?? selected.population_estimate ?? "Unknown"}`}</strong>
                <div className="text-[11px] text-slate-500">Source: {selected.source_name || "Unspecified source"} · Never a casualty estimate</div>
              </div>
              <div>
                <div className="text-slate-500">People trapped</div>
                <strong>Unknown</strong>
              </div>
              <div>
                <div className="text-slate-500">Evacuation status</div>
                <strong>{selected.evacuation_status_display || selected.evacuation_state || "Unknown"}</strong>
              </div>
              <div>
                <div className="text-slate-500">Verification workflow &amp; target</div>
                <strong>{selected.next_action || selected.next_verification_step || "Review"}</strong>
                <div className="text-[11px] text-slate-500">Check applies only to {selected.name}</div>
              </div>
            </div>

            <div className="bg-white rounded-lg p-3 border border-slate-200 space-y-1">
              <strong>Why flagged · 6-source spatial &amp; temporal evidence:</strong>
              {selected.reasons?.map((r, i) => (
                <div key={i}>• {r}</div>
              ))}
              {!selected.reasons && selected.why_flagged && <div>• {selected.why_flagged}</div>}
              {isOverlooked && (
                <div className="grid sm:grid-cols-3 gap-2 pt-2 text-slate-700 border-t border-slate-100 mt-2">
                  <div>
                    Flood cells: <strong>{selected.flood_cells ?? 0}</strong> / Valid:{" "}
                    <strong>{selected.valid_cells ?? 0}</strong> / Total: <strong>{selected.total_cells ?? 0}</strong> ({selected.valid_coverage_pct ?? 0}%)
                  </div>
                  <div>
                    Raster observed: <strong>{data?.raster_layer?.observed_at_ist || "Unavailable"}</strong> ({selected.raster_observation_age_min ?? "N/A"} min old)
                  </div>
                  <div>
                    Local comms: <strong>{selected.comms_state || selected.comms_status}</strong> · SOS feed: <strong>{selected.reporting_state}</strong> (SOS: {selected.sos_count === null ? "Unknown" : selected.sos_count})
                  </div>
                  {selected.proximity_m != null && (
                    <div>Nearest flood pixel distance: <strong>{selected.proximity_m} m</strong> (proximity only)</div>
                  )}
                </div>
              )}
            </div>

            {isOverlooked && (
              <div className="flex flex-wrap gap-2 pt-1">
                <button
                  type="button"
                  className="warn"
                  disabled={busy}
                  onClick={() =>
                    void runAction(() =>
                      api(`drishti/incidents/${incidentId}/evidence`, {
                        body: {
                          evidence_type: "sos_reports",
                          data_mode: "replay",
                          payload: {
                            source: "exercise_operator_control",
                            event_id: `ex_sos_${keyOf(selected)}_${Date.now()}`,
                            community_id: keyOf(selected),
                            status: "open",
                            observed_at: data?.as_of_utc || new Date().toISOString(),
                          },
                        },
                      }),
                    )
                  }
                >
                  New SOS
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    void runAction(() =>
                      api(`drishti/incidents/${incidentId}/evidence`, {
                        body: {
                          evidence_type: "comms_status",
                          data_mode: "replay",
                          payload: {
                            record_id: `ex_loss_${keyOf(selected)}_${Date.now()}`,
                            community_id: keyOf(selected),
                            local_connectivity: "outage",
                            feed_health: "failed",
                            heartbeat_at: "2026-07-20T04:05:00Z",
                            observed_at: data?.as_of_utc || new Date().toISOString(),
                          },
                        },
                      }),
                    )
                  }
                >
                  Simulate loss of reporting
                </button>
                <button
                  type="button"
                  className="primary"
                  disabled={busy}
                  onClick={() =>
                    void runAction(() =>
                      api(`drishti/incidents/${incidentId}/checks`, {
                        body: {
                          check_kind: "team_observation",
                          community_id: keyOf(selected),
                          data_mode: "replay",
                          scope: "community_wide",
                          outcome: "contact_confirmed",
                          notes: "Coordinator recorded community-wide field confirmation",
                          observed_at: data?.as_of_utc,
                        },
                      }),
                    )
                  }
                >
                  Record field contact
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    void runAction(() =>
                      api(`drishti/incidents/${incidentId}/checks`, {
                        body: {
                          check_kind: "evacuation",
                          community_id: keyOf(selected),
                          data_mode: "replay",
                          scope: "partial",
                          evac_status: "partial",
                          recorded_count: 320,
                          observed_at: data?.as_of_utc,
                        },
                      }),
                    )
                  }
                >
                  Partial evacuation
                </button>
                <button
                  type="button"
                  className="primary"
                  disabled={busy}
                  onClick={() =>
                    void runAction(() =>
                      api(`drishti/incidents/${incidentId}/checks`, {
                        body: {
                          check_kind: "evacuation",
                          community_id: keyOf(selected),
                          data_mode: "replay",
                          scope: "community_wide",
                          evac_status: "complete",
                          recorded_count: selected.population_total || undefined,
                          observed_at: data?.as_of_utc,
                        },
                      }),
                    )
                  }
                >
                  Full evacuation
                </button>
              </div>
            )}

            {/* Local Unsent Checklist / Verification Note (fallback or personal tracking per community) */}
            <div className="rounded-lg border border-slate-200 bg-white p-3 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <strong>Local field checklist note · Unsent ({selected.name})</strong>
                {localNotes[keyOf(selected)] && (
                  <span className="chip">Saved locally {formatIST(localNotes[keyOf(selected)].checkedAt)}</span>
                )}
              </div>
              {localNotes[keyOf(selected)] && (
                <div className="text-slate-700 bg-slate-50 rounded p-2 border border-slate-200">
                  {localNotes[keyOf(selected)].note}
                </div>
              )}
              <div className="flex flex-wrap gap-2">
                <input
                  value={noteDraft}
                  onChange={(e) => setNoteDraft(e.target.value)}
                  placeholder="Add local contact verification note (kept unsent in browser)…"
                  className="flex-1 min-w-[200px]"
                />
                <button
                  type="button"
                  className="min-h-[40px] px-3 text-xs"
                  disabled={!noteDraft.trim()}
                  onClick={() => {
                    const k = keyOf(selected);
                    const next = {
                      ...localNotes,
                      [k]: { note: noteDraft.trim(), checkedAt: new Date().toISOString() },
                    };
                    setLocalNotes(next);
                    localStorage.setItem("drishti.coverage.notes.v1", JSON.stringify(next));
                    setNoteDraft("");
                  }}
                >
                  Save local note (unsent)
                </button>
              </div>
            </div>
          </div>
        )}
      </section>

      <section className="panel space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2>Settlement &amp; community queue ({sorted.length})</h2>
          <div className="flex flex-wrap gap-1 text-xs">
            {(["state", "name", "flood", "pop"] as const).map((k) => (
              <button
                key={k}
                type="button"
                className={sortBy === k ? "primary" : ""}
                onClick={() => {
                  if (sortBy === k) setSortAsc((v) => !v);
                  else {
                    setSortBy(k);
                    setSortAsc(true);
                  }
                }}
              >
                Sort: {k} {sortBy === k ? (sortAsc ? "↑" : "↓") : ""}
              </button>
            ))}
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-xs text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-200 text-slate-600">
                <th className="py-2 pr-2">Settlement</th>
                <th className="py-2 pr-2">Recommendation</th>
                <th className="py-2 pr-2">Flood / Valid / Total cells</th>
                <th className="py-2 pr-2">Comms / SOS feed</th>
                <th className="py-2 pr-2">Pop. total (Trapped)</th>
                <th className="py-2 pr-2">Next action</th>
              </tr>
            </thead>
            <tbody>
              {sorted.map((c) => {
                const k = keyOf(c);
                return (
                  <tr
                    key={k}
                    onClick={() => setSelectedKey(k)}
                    className={`border-b border-slate-100 cursor-pointer hover:bg-slate-50 ${selected && keyOf(selected) === k ? "bg-amber-50" : ""}`}
                  >
                    <td className="py-2 pr-2 font-semibold">{c.name}</td>
                    <td className="py-2 pr-2">
                      <span className={`px-2 py-0.5 rounded-full font-semibold ${BADGE_CLASS[c.color_indicator]}`}>
                        {c.state_label}
                      </span>
                    </td>
                    <td className="py-2 pr-2">
                      {c.flood_cells ?? 0} / {c.valid_cells ?? 0} / {c.total_cells ?? 0} ({c.valid_coverage_pct ?? 0}%)
                    </td>
                    <td className="py-2 pr-2">
                      {c.comms_state || c.comms_status} / {c.reporting_state || "healthy"} (SOS: {c.sos_count === null ? "Unknown" : c.sos_count})
                    </td>
                    <td className="py-2 pr-2">
                      {c.population_total ?? c.population_estimate ?? "Unknown"} (Trapped: Unknown)
                    </td>
                    <td className="py-2 pr-2">{c.next_action || c.next_verification_step}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel space-y-2 text-xs">
        <h2>Authorised local evidence upload (.tif flood mask / .geojson settlements / .json feeds)</h2>
        <div className="grid sm:grid-cols-4 gap-2 items-center">
          <select value={uploadType} onChange={(e) => setUploadType(e.target.value as typeof uploadType)}>
            <option value="settlements_geojson">Settlements (.geojson)</option>
            <option value="flood_raster">Classified Flood GeoTIFF (.tif)</option>
            <option value="sos_reports">Emergency SOS JSON (.json)</option>
            <option value="team_observations">Team Observations (.json)</option>
            <option value="comms_status">Communications &amp; Feed (.json)</option>
            <option value="evacuations">Evacuation Records (.json)</option>
          </select>
          <input value={uploadObsAt} onChange={(e) => setUploadObsAt(e.target.value)} placeholder="Observed UTC (ISO)" />
          <input type="file" onChange={(e) => setUploadFile(e.target.files?.[0] || null)} />
          <button
            type="button"
            className="primary"
            disabled={busy || !uploadFile}
            onClick={() => {
              if (!uploadFile) return;
              const fd = new FormData();
              fd.append("evidence_type", uploadType);
              fd.append("data_mode", "exercise");
              fd.append("observed_at", uploadObsAt);
              fd.append("file", uploadFile);
              void runAction(async () => {
                await api(`drishti/incidents/${incidentId}/evidence/upload`, { method: "POST", body: fd });
                setUploadStatus(`Uploaded & reassessed ${uploadFile.name}`);
                setUploadFile(null);
              });
            }}
          >
            Validate &amp; Upload
          </button>
        </div>
        {uploadStatus && <div className="text-emerald-700 font-semibold">{uploadStatus}</div>}
      </section>
    </div>
  );
}
