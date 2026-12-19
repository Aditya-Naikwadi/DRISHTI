import * as maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { LAYER_REGISTRY, type LayerId, type LayerToggles } from "./layerRegistry";

if (typeof maplibregl.setWorkerUrl === "function") {
  maplibregl.setWorkerUrl("/assets/maplibre-gl-worker.mjs");
}

export type { maplibregl };
export const maplibreApi = maplibregl;

export const EMPTY_FC: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };

export const FALLBACK_OSM_STYLE: maplibregl.StyleSpecification = {
  version: 8,
  glyphs: "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf",
  sources: {
    osm: {
      type: "raster",
      tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
      tileSize: 256,
      attribution: "OpenFreeMap · OpenMapTiles · © OpenStreetMap contributors",
    },
  },
  layers: [{ id: "osm-base", type: "raster", source: "osm" }],
};

export const BLANK_VECTOR_STYLE: maplibregl.StyleSpecification = {
  version: 8,
  sources: {},
  layers: [],
};

export function detectWebGLSupport(): { ok: boolean; reason?: string } {
  if (typeof document === "undefined") return { ok: false, reason: "Document unavailable" };
  try {
    const canvas = document.createElement("canvas");
    const gl =
      canvas.getContext("webgl2", { failIfMajorPerformanceCaveat: false }) ||
      canvas.getContext("webgl", { failIfMajorPerformanceCaveat: false }) ||
      canvas.getContext("experimental-webgl");
    if (!gl) {
      return { ok: false, reason: "WebGL context blocked or unsupported by browser" };
    }
    return { ok: true };
  } catch (ex) {
    return { ok: false, reason: ex instanceof Error ? ex.message : "WebGL initialization failed" };
  }
}

export function extractUniqueIds(fc: GeoJSON.FeatureCollection): Set<string | number> | null {
  const seen = new Set<string | number>();
  for (const f of fc.features) {
    const rawId = f.id ?? (f.properties?._drishti_uid as string | number | undefined);
    if (typeof rawId !== "string" && typeof rawId !== "number") return null;
    if (rawId === "" || seen.has(rawId)) return null;
    seen.add(rawId);
  }
  return seen;
}

export function syncGeoJsonSource(
  src: maplibregl.GeoJSONSource | undefined,
  prevFC: GeoJSON.FeatureCollection | undefined,
  nextFC: GeoJSON.FeatureCollection,
): void {
  if (!src) return;
  const shouldIncremental =
    Boolean(prevFC) &&
    typeof src.updateData === "function" &&
    (nextFC.features.length >= 100 || (prevFC?.features.length ?? 0) >= 100);

  if (shouldIncremental && prevFC) {
    const prevIds = extractUniqueIds(prevFC);
    const nextIds = extractUniqueIds(nextFC);
    if (prevIds && nextIds) {
      const prevMap = new Map<string | number, GeoJSON.Feature>();
      prevFC.features.forEach((f) => {
        const fid = (f.id ?? f.properties?._drishti_uid) as string | number;
        prevMap.set(fid, f);
      });

      const remove: Array<string | number> = [];
      for (const fid of prevIds) {
        if (!nextIds.has(fid)) remove.push(fid);
      }
      const add: GeoJSON.Feature[] = [];
      const update: maplibregl.GeoJSONFeatureDiff[] = [];

      for (const feat of nextFC.features) {
        const fid = (feat.id ?? feat.properties?._drishti_uid) as string | number;
        const old = prevMap.get(fid);
        if (!old) {
          add.push(feat);
        } else if (JSON.stringify(old) !== JSON.stringify(feat)) {
          const props = Object.entries(feat.properties || {}).map(([key, value]) => ({ key, value }));
          update.push({
            id: fid,
            newGeometry: feat.geometry,
            removeAllProperties: true,
            addOrUpdateProperties: props,
          });
        }
      }

      if (remove.length === 0 && add.length === 0 && update.length === 0) return;
      void src.updateData({ remove, add, update }).catch(() => {
        src.setData(nextFC);
      });
      return;
    }
  }

  src.setData(nextFC);
}

const CLUSTER_COLORS: Record<string, string> = {
  stations: "#0284C7",
  assets: "#475569",
  depots: "#006B60",
  inspections: "#111827",
  operations: "#1D4ED8",
  teams: "#0284C7",
  reports: "#B42318",
  public_facilities: "#006B60",
};

export function layerIdsForSource(id: LayerId): string[] {
  switch (id) {
    case "grid":
      return ["drishti-grid-fill", "drishti-grid-unknown", "drishti-grid-outline", "drishti-grid-labels"];
    case "hazards_candidate":
      return ["drishti-hazards-cand"];
    case "hazards_verified":
      return ["drishti-hazards-ver"];
    case "warnings":
      return ["drishti-warnings"];
    case "roads":
      return ["drishti-roads", "drishti-roads-closed"];
    case "routes":
      return ["drishti-routes"];
    case "replay":
      return ["drishti-replay"];
    case "public_advisories":
      return ["drishti-public-advisories-fill", "drishti-public-advisories-line"];
    case "public_closures":
      return ["drishti-public-closures"];
    case "pin":
      return ["drishti-pin"];
    default:
      return [`drishti-${id}`, `drishti-${id}-clusters`, `drishti-${id}-cluster-count`];
  }
}

export function attachLayerRegistryToMap(map: maplibregl.Map): void {
  const hasGlyphs = Boolean(map.getStyle()?.glyphs);

  if (!map.hasImage("drishti-unknown-hatch") && typeof document !== "undefined") {
    const canvas = document.createElement("canvas");
    canvas.width = 16;
    canvas.height = 16;
    const ctx = canvas.getContext("2d");
    if (ctx) {
      ctx.fillStyle = "rgba(148, 163, 184, 0.16)";
      ctx.fillRect(0, 0, 16, 16);
      ctx.strokeStyle = "#475569";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(-4, 12);
      ctx.lineTo(12, -4);
      ctx.moveTo(0, 16);
      ctx.lineTo(16, 0);
      ctx.moveTo(4, 20);
      ctx.lineTo(20, 4);
      ctx.stroke();
      const imgData = ctx.getImageData(0, 0, 16, 16);
      map.addImage("drishti-unknown-hatch", imgData);
    }
  }

  for (const def of LAYER_REGISTRY) {
    if (!map.getSource(def.id)) {
      if (def.clustered) {
        map.addSource(def.id, {
          type: "geojson",
          data: EMPTY_FC,
          promoteId: "_drishti_uid",
          cluster: true,
          clusterMaxZoom: 13,
          clusterRadius: 42,
        });
      } else {
        map.addSource(def.id, {
          type: "geojson",
          data: EMPTY_FC,
          promoteId: "_drishti_uid",
        });
      }
    }
  }

  for (const aux of ["selected_feature", "user_location"]) {
    if (!map.getSource(aux)) {
      map.addSource(aux, { type: "geojson", data: EMPTY_FC });
    }
  }

  if (!map.getLayer("drishti-grid-fill")) {
    map.addLayer({
      id: "drishti-grid-fill",
      type: "fill",
      source: "grid",
      filter: ["!=", ["get", "_grid_is_unknown"], true],
      paint: {
        "fill-color": ["coalesce", ["get", "_grid_color"], ["get", "color_hex"], "#E2E8F0"],
        "fill-opacity": ["coalesce", ["get", "_grid_opacity"], 0.6],
      },
    });
  }

  if (!map.getLayer("drishti-grid-unknown")) {
    map.addLayer({
      id: "drishti-grid-unknown",
      type: "fill",
      source: "grid",
      filter: ["==", ["get", "_grid_is_unknown"], true],
      paint: {
        ...(map.hasImage("drishti-unknown-hatch")
          ? { "fill-pattern": "drishti-unknown-hatch", "fill-opacity": 0.75 }
          : { "fill-color": "#94a3b8", "fill-opacity": 0.38 }),
      },
    });
  }

  if (!map.getLayer("drishti-grid-outline")) {
    map.addLayer({
      id: "drishti-grid-outline",
      type: "line",
      source: "grid",
      paint: {
        "line-color": [
          "case",
          ["==", ["get", "has_persistent_water"], true],
          "#1d4ed8",
          ["==", ["get", "_grid_is_unknown"], true],
          "#475569",
          ["==", ["get", "_grid_bin_label"], "0% Assessed zero"],
          "#64748b",
          "#94a3b8",
        ],
        "line-width": ["case", ["==", ["get", "has_persistent_water"], true], 2.2, 0.9],
        "line-dasharray": [2, 2],
      },
    });
  }

  if (hasGlyphs && !map.getLayer("drishti-grid-labels")) {
    map.addLayer({
      id: "drishti-grid-labels",
      type: "symbol",
      source: "grid",
      minzoom: 12.5,
      layout: {
        "text-field": ["coalesce", ["get", "_grid_bin_label"], ["get", "bin_label"], ""],
        "text-size": 10,
        "text-font": ["Noto Sans Bold"],
        "text-allow-overlap": false,
      },
      paint: {
        "text-color": "#122F40",
        "text-halo-color": "#ffffff",
        "text-halo-width": 1.2,
      },
    });
  }

  if (!map.getLayer("drishti-hazards-ver")) {
    map.addLayer({
      id: "drishti-hazards-ver",
      type: "fill",
      source: "hazards_verified",
      paint: { "fill-color": "#991b1b", "fill-opacity": 0.35, "fill-outline-color": "#7f1d1d" },
    });
  }

  if (!map.getLayer("drishti-hazards-cand")) {
    map.addLayer({
      id: "drishti-hazards-cand",
      type: "line",
      source: "hazards_candidate",
      paint: { "line-color": "#ea580c", "line-width": 2.5, "line-dasharray": [3, 2] },
    });
  }

  if (!map.getLayer("drishti-warnings")) {
    map.addLayer({
      id: "drishti-warnings",
      type: "line",
      source: "warnings",
      paint: { "line-color": "#d97706", "line-width": 3 },
    });
  }

  if (!map.getLayer("drishti-roads")) {
    map.addLayer({
      id: "drishti-roads",
      type: "line",
      source: "roads",
      filter: ["!", ["in", ["get", "obs_status"], ["literal", ["closed", "flooded", "obstructed"]]]],
      paint: {
        "line-color": [
          "match",
          ["get", "obs_status"],
          "inspection_required", "#d97706",
          "passable", "#006B60",
          "#475569",
        ],
        "line-width": 2.5,
      },
    });
  }

  if (!map.getLayer("drishti-roads-closed")) {
    map.addLayer({
      id: "drishti-roads-closed",
      type: "line",
      source: "roads",
      filter: ["in", ["get", "obs_status"], ["literal", ["closed", "flooded", "obstructed"]]],
      paint: {
        "line-color": [
          "match",
          ["get", "obs_status"],
          "closed", "#111827",
          "#B42318",
        ],
        "line-width": 4.2,
        "line-dasharray": [3, 2],
      },
    });
  }

  if (!map.getLayer("drishti-routes")) {
    map.addLayer({
      id: "drishti-routes",
      type: "line",
      source: "routes",
      paint: { "line-color": "#006B60", "line-width": 5, "line-opacity": 0.9 },
    });
  }

  if (!map.getLayer("drishti-replay")) {
    map.addLayer({
      id: "drishti-replay",
      type: "fill",
      source: "replay",
      paint: { "fill-color": "#FB6A4A", "fill-opacity": 0.42, "fill-outline-color": "#A50F15" },
    });
  }

  if (!map.getLayer("drishti-public-advisories-fill")) {
    map.addLayer({
      id: "drishti-public-advisories-fill",
      type: "fill",
      source: "public_advisories",
      paint: { "fill-color": "#D97706", "fill-opacity": 0.18 },
    });
  }

  if (!map.getLayer("drishti-public-advisories-line")) {
    map.addLayer({
      id: "drishti-public-advisories-line",
      type: "line",
      source: "public_advisories",
      paint: { "line-color": "#B45309", "line-width": 2.5 },
    });
  }

  if (!map.getLayer("drishti-public-closures")) {
    map.addLayer({
      id: "drishti-public-closures",
      type: "line",
      source: "public_closures",
      paint: { "line-color": "#B42318", "line-width": 4, "line-dasharray": [3, 2] },
    });
  }

  const addClusteredPointLayers = (
    id: LayerId,
    pointColorExpression: maplibregl.DataDrivenPropertyValueSpecification<string>,
    strokeColorExpression: maplibregl.DataDrivenPropertyValueSpecification<string> = "#ffffff",
  ) => {
    const clusterLayerId = `drishti-${id}-clusters`;
    const countLayerId = `drishti-${id}-cluster-count`;
    const pointLayerId = `drishti-${id}`;
    const clusterFill = CLUSTER_COLORS[id] || "#334155";

    if (!map.getLayer(clusterLayerId)) {
      map.addLayer({
        id: clusterLayerId,
        type: "circle",
        source: id,
        filter: ["has", "point_count"],
        paint: {
          "circle-color": clusterFill,
          "circle-radius": ["step", ["get", "point_count"], 14, 10, 18, 30, 22],
          "circle-stroke-width": 2,
          "circle-stroke-color": "#ffffff",
        },
      });
    }

    if (hasGlyphs && !map.getLayer(countLayerId)) {
      map.addLayer({
        id: countLayerId,
        type: "symbol",
        source: id,
        filter: ["has", "point_count"],
        layout: {
          "text-field": ["get", "point_count_abbreviated"],
          "text-size": 12,
          "text-font": ["Noto Sans Bold"],
        },
        paint: {
          "text-color": "#ffffff",
        },
      });
    }

    if (!map.getLayer(pointLayerId)) {
      map.addLayer({
        id: pointLayerId,
        type: "circle",
        source: id,
        filter: ["!", ["has", "point_count"]],
        paint: {
          "circle-radius": 7,
          "circle-color": pointColorExpression,
          "circle-stroke-color": strokeColorExpression,
          "circle-stroke-width": 2,
        },
      });
    }
  };

  addClusteredPointLayers("stations", "#0284c7");
  addClusteredPointLayers("assets", [
    "match",
    ["get", "condition"],
    "verified_partial_damage", "#dc2626",
    "verified_destruction", "#7f1d1d",
    "inspected_no_damage", "#0f766e",
    "reported_damage", "#d97706",
    "disputed", "#9333ea",
    "#64748b",
  ]);
  addClusteredPointLayers("depots", "#006B60");
  addClusteredPointLayers("inspections", "#111827", "#fde047");
  addClusteredPointLayers("operations", [
    "match",
    ["get", "kind"],
    "mission", "#B42318",
    "team", "#0284c7",
    "shelter", "#006B60",
    "depot", "#0f766e",
    "#334155",
  ]);
  addClusteredPointLayers("teams", "#0284c7");
  addClusteredPointLayers("reports", [
    "case",
    ["==", ["get", "danger_reported"], true],
    "#B42318",
    "#D97706",
  ]);
  addClusteredPointLayers("public_facilities", [
    "case",
    ["==", ["get", "receiving_authorized"], true],
    "#006B60",
    "#64748B",
  ]);

  if (!map.getLayer("drishti-selected-ring")) {
    map.addLayer({
      id: "drishti-selected-ring",
      type: "circle",
      source: "selected_feature",
      paint: {
        "circle-radius": 13,
        "circle-color": "rgba(0,0,0,0)",
        "circle-stroke-color": "#122F40",
        "circle-stroke-width": 3,
      },
    });
  }

  if (!map.getLayer("drishti-user-location")) {
    map.addLayer({
      id: "drishti-user-location",
      type: "circle",
      source: "user_location",
      paint: {
        "circle-radius": 7,
        "circle-color": "#0284C7",
        "circle-stroke-color": "#ffffff",
        "circle-stroke-width": 2.5,
      },
    });
  }

  if (!map.getLayer("drishti-pin")) {
    map.addLayer({
      id: "drishti-pin",
      type: "circle",
      source: "pin",
      paint: {
        "circle-radius": 8.5,
        "circle-color": "#B42318",
        "circle-stroke-color": "#ffffff",
        "circle-stroke-width": 2.5,
      },
    });
  }
}

export function syncRegistryVisibility(map: maplibregl.Map, toggles: LayerToggles): void {
  const vis = (b: boolean) => (b ? "visible" : "none");
  const setVis = (id: string, on: boolean) => {
    if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", vis(on));
  };

  for (const def of LAYER_REGISTRY) {
    const enabled = def.toggleKey ? (toggles[def.toggleKey] ?? true) : true;
    for (const mapLayerId of layerIdsForSource(def.id)) {
      setVis(mapLayerId, Boolean(enabled));
    }
  }

  if (map.getLayer("drishti-grid-fill")) {
    map.setPaintProperty("drishti-grid-fill", "fill-opacity", [
      "case",
      ["==", ["get", "_grid_bin_label"], "0% Assessed zero"],
      Math.min(0.35, toggles.opacity),
      toggles.opacity,
    ]);
  }
}
