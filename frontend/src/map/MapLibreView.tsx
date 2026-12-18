import { useEffect, useRef, useState } from "react";
import * as maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import type { MapManifest } from "../client";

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
  backscatter: boolean;
  waterMask: boolean;
  opacity: number;
};

type Props = {
  viewport: { lat: number; lon: number; zoom: number };
  manifest?: MapManifest | null;
  layers?: Record<string, GeoJSON.FeatureCollection>;
  toggles?: LayerToggles;
  pin?: { lat: number; lon: number } | null;
  onPickPin?: (lat: number, lon: number) => void;
  onInspect?: (q: { cellId?: string; edgeId?: string; assetId?: string; hazardId?: string }) => void;
  replayGeoJson?: GeoJSON.FeatureCollection | null;
  heightClass?: string;
};

const EMPTY_FC: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };

export function MapLibreView({
  viewport,
  manifest,
  layers,
  toggles,
  pin,
  onPickPin,
  onInspect,
  replayGeoJson,
  heightClass = "h-[420px]",
}: Props) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const readyRef = useRef(false);
  const [tileErr, setTileErr] = useState(false);

  const onPickRef = useRef(onPickPin);
  onPickRef.current = onPickPin;
  const onInspectRef = useRef(onInspect);
  onInspectRef.current = onInspect;

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;
    const map = new maplibregl.Map({
      container: containerRef.current,
      center: [viewport.lon, viewport.lat],
      zoom: viewport.zoom,
      style: {
        version: 8,
        sources: {
          osm: {
            type: "raster",
            tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
            tileSize: 256,
            attribution: "&copy; OpenStreetMap contributors",
          },
        },
        layers: [{ id: "osm-base", type: "raster", source: "osm" }],
      },
    });
    map.addControl(new maplibregl.NavigationControl(), "top-right");

    map.on("error", (ev: { error?: unknown }) => {
      if (ev.error && String(ev.error).includes("tile")) setTileErr(true);
    });

    map.on("load", () => {
      readyRef.current = true;
      for (const id of [
        "grid",
        "hazards_candidate",
        "hazards_verified",
        "warnings",
        "roads",
        "routes",
        "stations",
        "assets",
        "inspections",
        "operations",
        "pin",
        "replay",
      ]) {
        map.addSource(id, { type: "geojson", data: EMPTY_FC });
      }

      map.addLayer({
        id: "drishti-grid-fill",
        type: "fill",
        source: "grid",
        paint: {
          "fill-color": [
            "case",
            ["==", ["get", "confidence_flag"], "insufficient_coverage"],
            "#94a3b8",
            ["==", ["get", "color_hex"], "transparent"],
            "rgba(0,0,0,0)",
            ["coalesce", ["get", "color_hex"], "rgba(0,0,0,0)"],
          ],
          "fill-opacity": [
            "case",
            ["==", ["get", "confidence_flag"], "insufficient_coverage"],
            0.35,
            ["==", ["get", "color_hex"], "transparent"],
            0.0,
            0.6,
          ],
        },
      });
      map.addLayer({
        id: "drishti-grid-outline",
        type: "line",
        source: "grid",
        paint: {
          "line-color": [
            "case",
            ["==", ["get", "has_persistent_water"], true],
            "#1d4ed8",
            ["==", ["get", "confidence_flag"], "insufficient_coverage"],
            "#475569",
            "#94a3b8",
          ],
          "line-width": ["case", ["==", ["get", "has_persistent_water"], true], 1.8, 0.6],
          "line-dasharray": [2, 2],
        },
      });

      map.addLayer({
        id: "drishti-warnings",
        type: "line",
        source: "warnings",
        paint: { "line-color": "#d97706", "line-width": 3 },
      });

      map.addLayer({
        id: "drishti-roads",
        type: "line",
        source: "roads",
        paint: {
          "line-color": [
            "match",
            ["get", "obs_status"],
            "closed", "#111827",
            "flooded", "#b42338",
            "obstructed", "#b42338",
            "inspection_required", "#d97706",
            "passable", "#0f766e",
            "#475569",
          ],
          "line-width": ["match", ["get", "obs_status"], "closed", 4, "flooded", 4, 2.5],
        },
      });

      map.addLayer({
        id: "drishti-routes",
        type: "line",
        source: "routes",
        paint: { "line-color": "#007462", "line-width": 5, "line-opacity": 0.9 },
      });

      map.addLayer({
        id: "drishti-stations",
        type: "circle",
        source: "stations",
        paint: { "circle-radius": 6, "circle-color": "#0284c7", "circle-stroke-color": "#fff", "circle-stroke-width": 2 },
      });

      map.addLayer({
        id: "drishti-operations",
        type: "circle",
        source: "operations",
        paint: {
          "circle-radius": 7,
          "circle-color": [
            "match",
            ["get", "kind"],
            "mission", "#dc2626",
            "team", "#0284c7",
            "shelter", "#007462",
            "#334155",
          ],
          "circle-stroke-color": "#fff",
          "circle-stroke-width": 2,
        },
      });

      map.addLayer({
        id: "drishti-hazards-cand",
        type: "line",
        source: "hazards_candidate",
        paint: { "line-color": "#ea580c", "line-width": 2.5, "line-dasharray": [3, 2] },
      });

      map.addLayer({
        id: "drishti-hazards-ver",
        type: "fill",
        source: "hazards_verified",
        paint: { "fill-color": "#991b1b", "fill-opacity": 0.35, "fill-outline-color": "#7f1d1d" },
      });

      map.addLayer({
        id: "drishti-assets",
        type: "circle",
        source: "assets",
        paint: {
          "circle-radius": 6,
          "circle-color": [
            "match",
            ["get", "condition"],
            "verified_partial_damage", "#dc2626",
            "verified_destruction", "#7f1d1d",
            "inspected_no_damage", "#0f766e",
            "reported_damage", "#d97706",
            "disputed", "#9333ea",
            "#64748b",
          ],
          "circle-stroke-color": "#fff",
          "circle-stroke-width": 1.5,
        },
      });

      map.addLayer({
        id: "drishti-inspections",
        type: "circle",
        source: "inspections",
        paint: { "circle-radius": 4, "circle-color": "#111827", "circle-stroke-color": "#fde047", "circle-stroke-width": 1.5 },
      });

      map.addLayer({
        id: "drishti-replay",
        type: "fill",
        source: "replay",
        paint: { "fill-color": "#FB6A4A", "fill-opacity": 0.45, "fill-outline-color": "#A50F15" },
      });

      map.addLayer({
        id: "drishti-pin",
        type: "circle",
        source: "pin",
        paint: { "circle-radius": 8, "circle-color": "#dc2626", "circle-stroke-color": "#fff", "circle-stroke-width": 2 },
      });

      map.on("click", (e: maplibregl.MapMouseEvent) => {
        if (onPickRef.current) {
          onPickRef.current(Number(e.lngLat.lat.toFixed(6)), Number(e.lngLat.lng.toFixed(6)));
          return;
        }
        if (onInspectRef.current) {
          const hits = map.queryRenderedFeatures(e.point, {
            layers: ["drishti-assets", "drishti-inspections", "drishti-hazards-ver", "drishti-hazards-cand", "drishti-roads", "drishti-grid-fill"],
          });
          const ast = hits.find((f: maplibregl.MapGeoJSONFeature) => f.layer.id === "drishti-assets" || f.layer.id === "drishti-inspections");
          const haz = hits.find((f: maplibregl.MapGeoJSONFeature) => f.layer.id === "drishti-hazards-ver" || f.layer.id === "drishti-hazards-cand");
          const road = hits.find((f: maplibregl.MapGeoJSONFeature) => f.layer.id === "drishti-roads");
          const cell = hits.find((f: maplibregl.MapGeoJSONFeature) => f.layer.id === "drishti-grid-fill");
          if (ast?.properties?.asset_id) {
            onInspectRef.current({ assetId: String(ast.properties.asset_id) });
          } else if (haz?.properties?.hazard_id) {
            onInspectRef.current({ hazardId: String(haz.properties.hazard_id) });
          } else if (road?.properties?.edge_id) {
            onInspectRef.current({ edgeId: String(road.properties.edge_id) });
          } else if (cell?.properties?.cell_id) {
            onInspectRef.current({ cellId: String(cell.properties.cell_id) });
          }
        }
      });
    });

    return () => {
      readyRef.current = false;
      map.remove();
      mapRef.current = null;
    };
  }, [viewport.lat, viewport.lon, viewport.zoom]);

  // Preserve camera while syncing GeoJSON data updates
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !readyRef.current) return;
    if (layers) {
      for (const [k, fc] of Object.entries(layers)) {
        const src = map.getSource(k) as maplibregl.GeoJSONSource | undefined;
        if (src) src.setData(fc);
      }
    }
    const pinSrc = map.getSource("pin") as maplibregl.GeoJSONSource | undefined;
    if (pinSrc) {
      pinSrc.setData(
        pin
          ? {
              type: "FeatureCollection",
              features: [{ type: "Feature", geometry: { type: "Point", coordinates: [pin.lon, pin.lat] }, properties: {} }],
            }
          : EMPTY_FC,
      );
    }
    const repSrc = map.getSource("replay") as maplibregl.GeoJSONSource | undefined;
    if (repSrc) repSrc.setData(replayGeoJson || EMPTY_FC);
  }, [layers, pin, replayGeoJson]);

  // Toggle visibility without resetting camera
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !readyRef.current || !toggles) return;
    const vis = (b: boolean) => (b ? "visible" : "none");
    const setVis = (id: string, on: boolean) => {
      if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", vis(on));
    };
    setVis("drishti-grid-fill", toggles.grid);
    setVis("drishti-grid-outline", toggles.grid);
    setVis("drishti-roads", toggles.roads);
    setVis("drishti-warnings", toggles.warnings);
    setVis("drishti-stations", toggles.stations);
    setVis("drishti-routes", toggles.routes);
    setVis("drishti-operations", toggles.operations);
    setVis("drishti-assets", toggles.assets ?? true);
    setVis("drishti-hazards-cand", toggles.hazardsCandidate ?? true);
    setVis("drishti-hazards-ver", toggles.hazardsVerified ?? true);
    setVis("drishti-inspections", toggles.inspections ?? true);
    if (map.getLayer("drishti-grid-fill")) {
      map.setPaintProperty("drishti-grid-fill", "fill-opacity", [
        "case",
        ["==", ["get", "color_hex"], "transparent"],
        0.0,
        toggles.opacity,
      ]);
    }
  }, [toggles]);

  return (
    <div className="space-y-1.5">
      <div
        ref={containerRef}
        className={`${heightClass} w-full rounded-xl border border-slate-200 bg-slate-100`}
        aria-label="MapLibre georeferenced flood response map"
      />
      <small className="block text-slate-600">
        Initial camera: Kalyan–Titwala ({viewport.lat.toFixed(3)}, {viewport.lon.toFixed(3)}) ·{" "}
        {manifest?.analysis.status === "completed"
          ? `${manifest.analysis.label} (captured ${manifest.analysis.captured_at || "unknown"})`
          : "No prior satellite analysis"}
        {tileErr && " · Base map tiles unreachable offline; vector overlays active"}
      </small>
    </div>
  );
}
