import type { Area, Incident, IncidentState, MapManifest, Role } from "../client";

export const DEFAULT_STREETS_STYLE_URL = "https://tiles.openfreemap.org/styles/liberty";
export const REGIONAL_KALYAN_VIEWPORT = { lat: 19.27, lon: 73.16, zoom: 11 };

export type MapStyleMode = "streets" | "satellite";

export type BasemapStatus =
  | "liberty"
  | "configured_streets"
  | "satellite"
  | "osm_fallback"
  | "overlays_only"
  | "webgl_unavailable"
  | "offline";

export type MapOperationalMode = "live" | "exercise" | "replay";
export type MapScopeRole = Area | Role;

export type LayerToggles = {
  grid: boolean;
  roads: boolean;
  warnings: boolean;
  stations: boolean;
  routes: boolean;
  operations: boolean;
  assets?: boolean;
  hazardsCandidate?: boolean;
  hazardsVerified?: boolean;
  inspections?: boolean;
  reports?: boolean;
  teams?: boolean;
  depots?: boolean;
  publicAdvisories?: boolean;
  publicClosures?: boolean;
  publicFacilities?: boolean;
  backscatter: boolean;
  waterMask: boolean;
  opacity: number;
};

export const DEFAULT_LAYER_TOGGLES: LayerToggles = {
  grid: true,
  roads: true,
  warnings: true,
  stations: true,
  routes: true,
  operations: true,
  assets: true,
  hazardsCandidate: true,
  hazardsVerified: true,
  inspections: true,
  reports: true,
  teams: true,
  depots: true,
  publicAdvisories: true,
  publicClosures: true,
  publicFacilities: true,
  backscatter: false,
  waterMask: true,
  opacity: 0.6,
};

export type CoverageBinResult = {
  bin: "zero" | "bin_1_10" | "bin_10_30" | "bin_30_60" | "bin_60_plus" | "unknown";
  label: string;
  colorHex: string;
  fillOpacity: number;
  isUnknown: boolean;
  validCoverageFraction: boolean;
};

/**
 * Classifies an assessment grid cell strictly using valid coverage fractions.
 * Never converts probability or flood depth into coverage bins.
 */
export function classifyGridCoverageBin(props: Record<string, unknown>): CoverageBinResult {
  const conf = String(props.confidence_flag || "");
  const validArea = typeof props.valid_area_m2 === "number" ? props.valid_area_m2 : null;
  const rawShare = typeof props.new_water_share === "number" && Number.isFinite(props.new_water_share)
    ? props.new_water_share
    : null;
  // Support 0..100 percentage or [0..1] fraction ONLY if documented, backend computes 0..100 (%)
  if (
    conf === "insufficient_coverage" ||
    rawShare === null ||
    validArea === null ||
    validArea <= 0 ||
    Boolean(props.is_probability_only) ||
    Boolean(props.is_depth_only)
  ) {
    return {
      bin: "unknown",
      label: "Unknown (inadequate observations)",
      colorHex: "#94A3B8",
      fillOpacity: 0.4,
      isUnknown: true,
      validCoverageFraction: false,
    };
  }
  const pct = rawShare > 1 && rawShare <= 100 ? rawShare : rawShare <= 1 && Number(props.new_water_area_m2 ?? 0) > 0 && validArea > 0 ? (Number(props.new_water_area_m2) / validArea) * 100 : rawShare;
  if (pct <= 0) {
    return {
      bin: "zero",
      label: "0% Assessed zero",
      colorHex: "#E2E8F0",
      fillOpacity: 0.25,
      isUnknown: false,
      validCoverageFraction: true,
    };
  }
  if (pct <= 10) {
    return {
      bin: "bin_1_10",
      label: ">0–10%",
      colorHex: "#FEE2E2",
      fillOpacity: 0.65,
      isUnknown: false,
      validCoverageFraction: true,
    };
  }
  if (pct <= 30) {
    return {
      bin: "bin_10_30",
      label: ">10–30%",
      colorHex: "#FCA5A5",
      fillOpacity: 0.68,
      isUnknown: false,
      validCoverageFraction: true,
    };
  }
  if (pct <= 60) {
    return {
      bin: "bin_30_60",
      label: ">30–60%",
      colorHex: "#EF4444",
      fillOpacity: 0.72,
      isUnknown: false,
      validCoverageFraction: true,
    };
  }
  return {
    bin: "bin_60_plus",
    label: ">60%",
    colorHex: "#991B1B",
    fillOpacity: 0.75,
    isUnknown: false,
    validCoverageFraction: true,
  };
}

export function isFloodHazardType(incident?: Incident | null): boolean {
  const raw = (incident as (Incident & { hazard_type?: string }) | null | undefined)?.hazard_type;
  if (!raw) return true;
  return raw.toLowerCase().includes("flood");
}

export type LayerGroupId =
  | "warnings_weather"
  | "imagery_impact"
  | "reports"
  | "access"
  | "teams_resources"
  | "reference";

export const LAYER_GROUPS: ReadonlyArray<{ id: LayerGroupId; label: string; layerIds: readonly LayerId[] }> = [
  { id: "warnings_weather", label: "Warnings and weather", layerIds: ["warnings", "stations"] },
  { id: "imagery_impact", label: "Imagery and impact", layerIds: ["grid", "hazards_candidate", "hazards_verified"] },
  { id: "reports", label: "Reports", layerIds: ["reports"] },
  { id: "access", label: "Access", layerIds: ["roads", "routes"] },
  { id: "teams_resources", label: "Teams and resources", layerIds: ["teams", "operations", "assets", "depots", "inspections"] },
];

export type LayerId =
  | "grid"
  | "hazards_candidate"
  | "hazards_verified"
  | "warnings"
  | "roads"
  | "routes"
  | "stations"
  | "assets"
  | "inspections"
  | "operations"
  | "reports"
  | "teams"
  | "depots"
  | "public_advisories"
  | "public_closures"
  | "public_facilities"
  | "replay"
  | "pin";

export type LayerDefinition = {
  id: LayerId;
  toggleKey?: keyof Omit<LayerToggles, "opacity" | "backscatter" | "waterMask">;
  label: string;
  group: "hazards" | "infrastructure" | "operations" | "reference";
  geometryKind: "polygon" | "line" | "point" | "mixed";
  clustered: boolean;
  roles: readonly MapScopeRole[];
  exerciseOnly?: boolean;
  emptyReason: string;
  color: string;
  legendText: string;
  zOrder: number;
};

export const LAYER_REGISTRY: readonly LayerDefinition[] = [
  {
    id: "grid",
    toggleKey: "grid",
    label: "Flood estimate cells (250 m)",
    group: "hazards",
    geometryKind: "polygon",
    clustered: false,
    roles: ["admin", "command", "rescue"],
    emptyReason: "Geographic overlay unavailable · No prior satellite flood analysis",
    color: "#FB6A4A",
    legendText: "Graduated new-water share; grey dashed indicates insufficient coverage",
    zOrder: 10,
  },
  {
    id: "hazards_verified",
    toggleKey: "hazardsVerified",
    label: "Verified hazard / flood extent",
    group: "hazards",
    geometryKind: "mixed",
    clustered: false,
    roles: ["admin", "command", "rescue", "resources"],
    emptyReason: "No verified hazard polygons recorded",
    color: "#991B1B",
    legendText: "Human-reviewed flood / hazard polygon",
    zOrder: 20,
  },
  {
    id: "hazards_candidate",
    toggleKey: "hazardsCandidate",
    label: "Candidate water / flood mask",
    group: "hazards",
    geometryKind: "mixed",
    clustered: false,
    roles: ["admin", "command", "rescue"],
    emptyReason: "No unreviewed candidate hazard polygons",
    color: "#EA580C",
    legendText: "Dashed orange · Candidate detection requiring verification",
    zOrder: 30,
  },
  {
    id: "warnings",
    toggleKey: "warnings",
    label: "Official weather warning zones",
    group: "hazards",
    geometryKind: "mixed",
    clustered: false,
    roles: ["admin", "command", "rescue", "resources"],
    emptyReason: "Geographic overlay unavailable · No mapped weather warning geometry",
    color: "#D97706",
    legendText: "Amber line · Active warning footprint",
    zOrder: 40,
  },
  {
    id: "roads",
    toggleKey: "roads",
    label: "Road network & closures",
    group: "infrastructure",
    geometryKind: "line",
    clustered: false,
    roles: ["admin", "command", "rescue", "resources"],
    emptyReason: "Geographic overlay unavailable · No OpenStreetMap road extract imported",
    color: "#111827",
    legendText: "Black/red closed or flooded · Teal passable · Slate unverified",
    zOrder: 50,
  },
  {
    id: "routes",
    toggleKey: "routes",
    label: "Approved rescue & supply routes",
    group: "operations",
    geometryKind: "line",
    clustered: false,
    roles: ["admin", "command", "rescue", "resources"],
    emptyReason: "No verified route geometries active",
    color: "#006B60",
    legendText: "Teal line · Validated route for recorded vehicle & time",
    zOrder: 60,
  },
  {
    id: "replay",
    label: "Isolated replay / exercise polygon",
    group: "reference",
    geometryKind: "mixed",
    clustered: false,
    roles: ["admin", "command", "rescue", "resources"],
    exerciseOnly: true,
    emptyReason: "Inactive outside isolated replay/exercise",
    color: "#FB6A4A",
    legendText: "Exercise / replay overlay only",
    zOrder: 65,
  },
  {
    id: "stations",
    toggleKey: "stations",
    label: "Weather & gauge stations",
    group: "hazards",
    geometryKind: "point",
    clustered: true,
    roles: ["admin", "command", "rescue"],
    emptyReason: "Geographic overlay unavailable · No station coordinates synced",
    color: "#0284C7",
    legendText: "Sky circle (clustered) · AWS / rainfall observation point",
    zOrder: 70,
  },
  {
    id: "assets",
    toggleKey: "assets",
    label: "Exposed assets & facilities",
    group: "infrastructure",
    geometryKind: "point",
    clustered: true,
    roles: ["admin", "command", "resources"],
    emptyReason: "No exposed asset geometry imported",
    color: "#64748B",
    legendText: "Clustered facility / critical infrastructure marker",
    zOrder: 80,
  },
  {
    id: "depots",
    toggleKey: "depots",
    label: "Relief depots & warehouses",
    group: "operations",
    geometryKind: "point",
    clustered: true,
    roles: ["admin", "command", "resources"],
    emptyReason: "Geographic overlay unavailable · No depot coordinates recorded",
    color: "#0F766E",
    legendText: "Teal clustered marker · Authorized supply depot",
    zOrder: 85,
  },
  {
    id: "inspections",
    toggleKey: "inspections",
    label: "Field damage inspections",
    group: "infrastructure",
    geometryKind: "point",
    clustered: true,
    roles: ["admin", "command", "rescue"],
    emptyReason: "No field damage inspections logged",
    color: "#111827",
    legendText: "Dark marker with amber ring · Field-verified inspection",
    zOrder: 90,
  },
  {
    id: "operations",
    toggleKey: "operations",
    label: "Missions, shelters & sites",
    group: "operations",
    geometryKind: "point",
    clustered: true,
    roles: ["admin", "command", "rescue", "resources"],
    emptyReason: "No geocoded operational facilities or missions",
    color: "#1D4ED8",
    legendText: "Clustered operational site, shelter, or mission pin",
    zOrder: 100,
  },
  {
    id: "teams",
    toggleKey: "teams",
    label: "Rescue teams (opt-in GPS)",
    group: "operations",
    geometryKind: "point",
    clustered: true,
    roles: ["admin", "command", "rescue"],
    emptyReason: "No rescue crews sharing opt-in coordinates",
    color: "#0284C7",
    legendText: "Blue clustered marker · Consented live crew fix",
    zOrder: 105,
  },
  {
    id: "reports",
    toggleKey: "reports",
    label: "Verified / geocoded SOS reports",
    group: "operations",
    geometryKind: "point",
    clustered: true,
    roles: ["admin", "command"],
    emptyReason: "No geocoded citizen reports in incident scope",
    color: "#B42318",
    legendText: "Urgency clustered marker · Geocoded emergency report (Command only)",
    zOrder: 110,
  },
  {
    id: "public_advisories",
    toggleKey: "publicAdvisories",
    label: "Public advisory zones",
    group: "hazards",
    geometryKind: "mixed",
    clustered: false,
    roles: ["citizen"],
    emptyReason: "No current impact layer available",
    color: "#D97706",
    legendText: "Approved public warning zone",
    zOrder: 35,
  },
  {
    id: "public_closures",
    toggleKey: "publicClosures",
    label: "Published road closures",
    group: "infrastructure",
    geometryKind: "line",
    clustered: false,
    roles: ["citizen"],
    emptyReason: "No published road closures supplied",
    color: "#B42318",
    legendText: "Published closed road notice",
    zOrder: 55,
  },
  {
    id: "public_facilities",
    toggleKey: "publicFacilities",
    label: "Verified public shelters & sites",
    group: "operations",
    geometryKind: "point",
    clustered: true,
    roles: ["citizen"],
    emptyReason: "No confirmed public facilities synced yet",
    color: "#006B60",
    legendText: "Public shelter or relief facility",
    zOrder: 95,
  },
  {
    id: "pin",
    label: "Selected location pin",
    group: "reference",
    geometryKind: "point",
    clustered: false,
    roles: ["citizen", "admin", "command", "rescue", "resources"],
    emptyReason: "Tap map or choose landmark to set pin",
    color: "#B42318",
    legendText: "Selected reference point",
    zOrder: 120,
  },
];

export type MapListFeature = {
  uid: string;
  layerId: LayerId;
  layerLabel: string;
  title: string;
  subtitle: string;
  source: string;
  observedAt: string | null;
  status: string;
  nextAction: string;
  center: [number, number] | null;
  properties: Record<string, unknown>;
  inspectQuery?: { cellId?: string; edgeId?: string; assetId?: string; hazardId?: string };
};

export type LayerCollectionStat = {
  id: LayerId;
  label: string;
  count: number;
  unlocatedCount: number;
  available: boolean;
  reason: string;
};

export function getConfiguredStreetsStyleUrl(overrideUrl?: string): { url: string; configured: boolean } {
  const custom = overrideUrl?.trim() || import.meta.env.VITE_MAP_STYLE_URL?.trim() || "";
  if (custom) return { url: custom, configured: true };
  return { url: DEFAULT_STREETS_STYLE_URL, configured: false };
}

export function getConfiguredSatelliteStyleUrl(overrideUrl?: string): string | null {
  const raw = overrideUrl?.trim() || import.meta.env.VITE_SATELLITE_STYLE_URL?.trim() || "";
  return raw || null;
}

export function getConfiguredSatelliteCaptureTime(manifest?: MapManifest | null): string | null {
  const fromEnv = import.meta.env.VITE_SATELLITE_CAPTURE_TIME?.trim();
  if (fromEnv) return fromEnv;
  if (manifest?.analysis?.status === "completed" && manifest.analysis.captured_at) {
    return manifest.analysis.captured_at;
  }
  return null;
}

export function getConfiguredDefaultViewport(
  viewportProp?: { lat: number; lon: number; zoom: number } | null,
): { lat: number; lon: number; zoom: number } {
  const envLon = Number(import.meta.env.VITE_MAP_CENTER_LON);
  const envLat = Number(import.meta.env.VITE_MAP_CENTER_LAT);
  const envZoom = Number(import.meta.env.VITE_MAP_ZOOM);
  if (
    Number.isFinite(envLon) &&
    Number.isFinite(envLat) &&
    envLon >= -180 &&
    envLon <= 180 &&
    envLat >= -90 &&
    envLat <= 90
  ) {
    return {
      lon: envLon,
      lat: envLat,
      zoom: Number.isFinite(envZoom) && envZoom >= 2 && envZoom <= 20 ? envZoom : REGIONAL_KALYAN_VIEWPORT.zoom,
    };
  }
  if (
    viewportProp &&
    Number.isFinite(viewportProp.lon) &&
    Number.isFinite(viewportProp.lat) &&
    viewportProp.lon !== 0 &&
    viewportProp.lat !== 0
  ) {
    return viewportProp;
  }
  return REGIONAL_KALYAN_VIEWPORT;
}

export function isValidWgs84Pair(lon: unknown, lat: unknown): boolean {
  if (typeof lon !== "number" || typeof lat !== "number") return false;
  if (!Number.isFinite(lon) || !Number.isFinite(lat)) return false;
  if (Math.abs(lon) > 180 || Math.abs(lat) > 90) return false;
  // Guard against unprojected schematic [0, 0] origins
  if (lon === 0 && lat === 0) return false;
  return true;
}

function geometryValid(geom: GeoJSON.Geometry | null | undefined): boolean {
  if (!geom) return false;
  if (geom.type === "Point") return isValidWgs84Pair(geom.coordinates[0], geom.coordinates[1]);
  if (geom.type === "MultiPoint" || geom.type === "LineString") {
    return geom.coordinates.length > 0 && geom.coordinates.every((c) => isValidWgs84Pair(c[0], c[1]));
  }
  if (geom.type === "MultiLineString" || geom.type === "Polygon") {
    return geom.coordinates.length > 0 && geom.coordinates.every((ring) => ring.length > 0 && ring.every((c) => isValidWgs84Pair(c[0], c[1])));
  }
  if (geom.type === "MultiPolygon") {
    return geom.coordinates.length > 0 && geom.coordinates.every((poly) => poly.every((ring) => ring.every((c) => isValidWgs84Pair(c[0], c[1]))));
  }
  return true;
}

export function geometryCentroid(geom: GeoJSON.Geometry | null | undefined): [number, number] | null {
  if (!geom) return null;
  if (geom.type === "Point") {
    return isValidWgs84Pair(geom.coordinates[0], geom.coordinates[1]) ? [geom.coordinates[0], geom.coordinates[1]] : null;
  }
  const pts: Array<[number, number]> = [];
  const pushCoords = (arr: unknown) => {
    if (!Array.isArray(arr) || arr.length === 0) return;
    if (typeof arr[0] === "number" && typeof arr[1] === "number") {
      if (isValidWgs84Pair(arr[0], arr[1])) pts.push([arr[0], arr[1]]);
    } else {
      for (const child of arr) pushCoords(child);
    }
  };
  if ("coordinates" in geom) pushCoords(geom.coordinates);
  if (!pts.length) return null;
  const lon = pts.reduce((a, p) => a + p[0], 0) / pts.length;
  const lat = pts.reduce((a, p) => a + p[1], 0) / pts.length;
  return [lon, lat];
}

function normalizeCollection(
  layerId: LayerId,
  raw: GeoJSON.FeatureCollection | undefined,
): GeoJSON.FeatureCollection {
  if (!raw?.features?.length) return { type: "FeatureCollection", features: [] };
  const seenIds = new Set<string>();
  const out: GeoJSON.Feature[] = [];
  raw.features.forEach((f, idx) => {
    if (!f || f.type !== "Feature" || !geometryValid(f.geometry)) return;
    const props = { ...(f.properties || {}) };
    const candidateId =
      f.id ??
      props._drishti_uid ??
      props.asset_id ??
      props.hazard_id ??
      props.edge_id ??
      props.cell_id ??
      props.inspection_id ??
      props.id ??
      `${layerId}_${idx}`;
    let uid = `${layerId}:${String(candidateId)}`;
    while (seenIds.has(uid)) {
      uid = `${uid}_${idx}`;
    }
    seenIds.add(uid);
    props._drishti_uid = uid;
    props._layer_id = layerId;
    if (layerId === "grid") {
      const bin = classifyGridCoverageBin(props);
      props._grid_color = bin.colorHex;
      props._grid_opacity = bin.fillOpacity;
      props._grid_bin_label = bin.label;
      props._grid_is_unknown = bin.isUnknown;
      props._grid_valid_fraction = bin.validCoverageFraction;
    }
    out.push({
      type: "Feature",
      id: uid,
      geometry: f.geometry,
      properties: props,
    });
  });
  return { type: "FeatureCollection", features: out };
}

export function isLayerAllowedForRole(def: LayerDefinition, role: MapScopeRole): boolean {
  return def.roles.includes(role);
}

export function buildScopedLayerCollections(params: {
  role: MapScopeRole;
  incidentId?: string;
  mode: MapOperationalMode;
  serverLayers?: Record<string, GeoJSON.FeatureCollection>;
  state?: IncidentState | null;
  pin?: { lat: number; lon: number } | null;
  replayGeoJson?: GeoJSON.FeatureCollection | null;
  extraLayers?: Partial<Record<LayerId, GeoJSON.FeatureCollection>>;
}): {
  collections: Record<LayerId, GeoJSON.FeatureCollection>;
  stats: Record<LayerId, LayerCollectionStat>;
  searchableFeatures: MapListFeature[];
  unlocatedSummary: string[];
} {
  const { role, incidentId, mode, serverLayers, state, pin, replayGeoJson, extraLayers } = params;
  const collections = {} as Record<LayerId, GeoJSON.FeatureCollection>;
  const stats = {} as Record<LayerId, LayerCollectionStat>;
  const searchableFeatures: MapListFeature[] = [];
  const unlocatedSummary: string[] = [];

  for (const def of LAYER_REGISTRY) {
    const allowed = isLayerAllowedForRole(def, role);
    if (!allowed) {
      collections[def.id] = { type: "FeatureCollection", features: [] };
      stats[def.id] = {
        id: def.id,
        label: def.label,
        count: 0,
        unlocatedCount: 0,
        available: false,
        reason: "Restricted for this role",
      };
      continue;
    }

    if (def.exerciseOnly && mode === "live") {
      collections[def.id] = { type: "FeatureCollection", features: [] };
      stats[def.id] = {
        id: def.id,
        label: def.label,
        count: 0,
        unlocatedCount: 0,
        available: false,
        reason: "Isolated from live operations",
      };
      continue;
    }

    let rawFC: GeoJSON.FeatureCollection | undefined = extraLayers?.[def.id] || serverLayers?.[def.id];
    let unlocatedCount = 0;

    if (!rawFC && state && (!incidentId || state.incident.id === incidentId)) {
      if (def.id === "reports" && (role === "admin" || role === "command")) {
        const feats: GeoJSON.Feature[] = [];
        for (const r of state.reports) {
          if (isValidWgs84Pair(r.longitude, r.latitude)) {
            feats.push({
              type: "Feature",
              id: r.id,
              geometry: { type: "Point", coordinates: [Number(r.longitude), Number(r.latitude)] },
              properties: {
                id: r.id,
                title: `${r.help_type.replace("_", " ")} (${r.status})`,
                landmark: r.landmark || "GPS report",
                status: r.status,
                danger_reported: r.danger_reported,
                observed_at: r.received_at,
                source: `Citizen SOS (${r.location_mode})`,
                next_action: r.status === "submitted" ? "Review and verify report" : "Coordinate response",
              },
            });
          } else {
            unlocatedCount += 1;
          }
        }
        rawFC = { type: "FeatureCollection", features: feats };
      } else if (def.id === "teams" && (role === "admin" || role === "command" || role === "rescue")) {
        const feats: GeoJSON.Feature[] = [];
        for (const t of state.teams) {
          if (t.sharing_consent && isValidWgs84Pair(t.last_lon, t.last_lat)) {
            feats.push({
              type: "Feature",
              id: t.id,
              geometry: { type: "Point", coordinates: [Number(t.last_lon), Number(t.last_lat)] },
              properties: {
                id: t.id,
                name: t.name,
                status: t.status,
                observed_at: t.last_fix_at,
                source: "Opt-in crew GPS",
                next_action: t.status === "available" ? "Eligible for mission assignment" : "Track active mission",
              },
            });
          } else {
            unlocatedCount += 1;
          }
        }
        rawFC = { type: "FeatureCollection", features: feats };
      } else if (def.id === "depots" && (role === "admin" || role === "command" || role === "resources")) {
        const feats: GeoJSON.Feature[] = [];
        for (const d of state.depots) {
          if (isValidWgs84Pair(d.longitude, d.latitude)) {
            const lots = state.inventories.filter((inv) => inv.depot_id === d.id);
            feats.push({
              type: "Feature",
              id: d.id,
              geometry: { type: "Point", coordinates: [Number(d.longitude), Number(d.latitude)] },
              properties: {
                id: d.id,
                name: d.name,
                status: `${lots.length} stock lot(s)`,
                observed_at: lots[0]?.counted_at || null,
                source: "Depot registry",
                next_action: "Check stock levels and reserve for approved site requests",
              },
            });
          } else {
            unlocatedCount += 1;
          }
        }
        rawFC = { type: "FeatureCollection", features: feats };
      }
    }

    if (def.id === "pin") {
      rawFC =
        pin && isValidWgs84Pair(pin.lon, pin.lat)
          ? {
              type: "FeatureCollection",
              features: [
                {
                  type: "Feature",
                  id: "selected-pin",
                  geometry: { type: "Point", coordinates: [pin.lon, pin.lat] },
                  properties: {
                    name: "Selected reference pin",
                    status: "User selected",
                    source: "Map pin / GPS",
                    next_action: "Confirm pin or clear selection",
                  },
                },
              ],
            }
          : { type: "FeatureCollection", features: [] };
    }

    if (def.id === "replay") {
      rawFC = (mode === "exercise" || mode === "replay") && replayGeoJson ? replayGeoJson : { type: "FeatureCollection", features: [] };
    }

    const invalidRouteIds = new Set<string>(
      (state?.routes || []).filter((rv) => rv.status !== "valid").map((rv) => rv.id),
    );
    if (def.id === "routes" && rawFC && invalidRouteIds.size > 0) {
      rawFC = {
        ...rawFC,
        features: rawFC.features.filter((f) => {
          const rid = String(f.properties?.route_version_id || f.properties?.id || f.id || "");
          const stVal = String(f.properties?.status || "");
          return !invalidRouteIds.has(rid) && stVal !== "invalidated" && stVal !== "withdrawn";
        }),
      };
    }

    const normalized = normalizeCollection(def.id, rawFC);
    collections[def.id] = normalized;
    const count = normalized.features.length;
    stats[def.id] = {
      id: def.id,
      label: def.label,
      count,
      unlocatedCount,
      available: count > 0,
      reason:
        count > 0
          ? `${count} mapped${unlocatedCount > 0 ? ` · ${unlocatedCount} without coordinates` : ""}`
          : unlocatedCount > 0
            ? `Geographic overlay unavailable · ${unlocatedCount} record(s) have no GPS coordinates`
            : def.emptyReason,
    };

    if (unlocatedCount > 0) {
      unlocatedSummary.push(`${def.label}: ${unlocatedCount} record(s) without coordinates`);
    }

    if (def.id === "pin" || def.id === "grid") continue;

    for (const feat of normalized.features) {
      const p = (feat.properties || {}) as Record<string, unknown>;
      const uid = String(p._drishti_uid || feat.id || "");
      const title = String(
        p.name || p.title || p.landmark || p.asset_name || p.hazard_type || p.rank_label || p.highway_type || def.label,
      );
      const subtitle = String(
        p.asset_type || p.kind || p.observation_type || p.source_type || p.highway_type || def.label,
      );
      const source = String(p.source || p.provider || p.method || p.source_id || "Incident store");
      const observedAt =
        typeof p.observed_at === "string"
          ? p.observed_at
          : typeof p.last_fix_at === "string"
            ? p.last_fix_at
            : typeof p.obs_time === "string"
              ? p.obs_time
              : null;
      const status = String(
        p.obs_status || p.verification_status || p.review_status || p.condition || p.status || "Recorded",
      );
      const nextAction = String(
        p.next_action ||
          (def.id === "hazards_candidate"
            ? "Inspect and verify or supersede candidate water"
            : def.id === "roads" && (status === "closed" || status === "flooded" || status === "obstructed")
              ? "Keep excluded from active routes until field inspection clears"
              : def.id === "assets" && status === "uninspected"
                ? "Assign field damage inspection"
                : "Inspect provenance and status"),
      );
      const inspectQuery =
        p.asset_id
          ? { assetId: String(p.asset_id) }
          : p.hazard_id
            ? { hazardId: String(p.hazard_id) }
            : p.edge_id
              ? { edgeId: String(p.edge_id) }
              : p.cell_id
                ? { cellId: String(p.cell_id) }
                : undefined;

      searchableFeatures.push({
        uid,
        layerId: def.id,
        layerLabel: def.label,
        title,
        subtitle,
        source,
        observedAt,
        status,
        nextAction,
        center: geometryCentroid(feat.geometry),
        properties: p,
        inspectQuery,
      });
    }
  }

  return { collections, stats, searchableFeatures, unlocatedSummary };
}

export function computeIncidentBounds(
  collections: Partial<Record<LayerId, GeoJSON.FeatureCollection>>,
  incident?: Incident | null,
): [[number, number], [number, number]] | null {
  let minLon = Infinity;
  let minLat = Infinity;
  let maxLon = -Infinity;
  let maxLat = -Infinity;
  let count = 0;

  const visitCoords = (arr: unknown) => {
    if (!Array.isArray(arr) || arr.length === 0) return;
    if (typeof arr[0] === "number" && typeof arr[1] === "number") {
      if (isValidWgs84Pair(arr[0], arr[1])) {
        minLon = Math.min(minLon, arr[0]);
        maxLon = Math.max(maxLon, arr[0]);
        minLat = Math.min(minLat, arr[1]);
        maxLat = Math.max(maxLat, arr[1]);
        count += 1;
      }
    } else {
      for (const child of arr) visitCoords(child);
    }
  };

  for (const [id, fc] of Object.entries(collections)) {
    if (id === "pin" || !fc?.features?.length) continue;
    for (const f of fc.features) {
      if (f.geometry && "coordinates" in f.geometry) {
        visitCoords(f.geometry.coordinates);
      }
    }
  }

  if (count === 0 && incident && isValidWgs84Pair(incident.center_lon, incident.center_lat)) {
    const lon = Number(incident.center_lon);
    const lat = Number(incident.center_lat);
    return [
      [lon - 0.03, lat - 0.025],
      [lon + 0.03, lat + 0.025],
    ];
  }

  if (count === 0 || !Number.isFinite(minLon)) return null;
  if (maxLon - minLon < 0.004) {
    minLon -= 0.005;
    maxLon += 0.005;
  }
  if (maxLat - minLat < 0.004) {
    minLat -= 0.005;
    maxLat += 0.005;
  }
  return [
    [minLon, minLat],
    [maxLon, maxLat],
  ];
}
