import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  Compass,
  Crosshair,
  Layers as LayersIcon,
  ListFilter,
  Maximize2,
  Minimize2,
  Minus,
  Plus,
  RotateCcw,
  Satellite,
  Search,
  Map as MapIcon,
  X,
} from "lucide-react";
import { formatIST, type Incident, type IncidentState, type MapManifest } from "../client";
import {
  buildScopedLayerCollections,
  computeIncidentBounds,
  DEFAULT_LAYER_TOGGLES,
  getConfiguredDefaultViewport,
  getConfiguredSatelliteCaptureTime,
  getConfiguredSatelliteStyleUrl,
  getConfiguredStreetsStyleUrl,
  isFloodHazardType,
  isLayerAllowedForRole,
  LAYER_REGISTRY,
  type BasemapStatus,
  type LayerId,
  type LayerToggles,
  type MapListFeature,
  type MapOperationalMode,
  type MapScopeRole,
  type MapStyleMode,
} from "./layerRegistry";

export type { LayerToggles };

type EngineModule = typeof import("./maplibreEngine");
type MapInstance = import("maplibre-gl").Map;

export type LocalLandmarkOption = {
  id: string;
  label: string;
  lat: number;
  lon: number;
  kind?: string;
};

export type MapViewProps = {
  viewport?: { lat: number; lon: number; zoom: number } | null;
  incident?: Incident | null;
  incidentId?: string;
  role?: MapScopeRole;
  mode?: MapOperationalMode;
  manifest?: MapManifest | null;
  layers?: Record<string, GeoJSON.FeatureCollection>;
  extraLayers?: Partial<Record<LayerId, GeoJSON.FeatureCollection>>;
  state?: IncidentState | null;
  toggles?: LayerToggles;
  onToggle?: (next: LayerToggles) => void;
  pin?: { lat: number; lon: number } | null;
  onPickPin?: (lat: number, lon: number) => void;
  onInspect?: (q: { cellId?: string; edgeId?: string; assetId?: string; hazardId?: string }) => void;
  selectedFeatureUid?: string;
  onSelectFeatureUid?: (uid: string, feature: MapListFeature | null) => void;
  onClickEmpty?: (coords: { lat: number; lon: number }) => void;
  initialCamera?: { center: [number, number]; zoom: number; bearing?: number; pitch?: number } | null;
  onCameraChange?: (cam: { center: [number, number]; zoom: number; bearing: number; pitch: number }) => void;
  alwaysShowLegend?: boolean;
  hideBuiltinList?: boolean;
  localLandmarks?: LocalLandmarkOption[];
  replayGeoJson?: GeoJSON.FeatureCollection | null;
  exerciseMode?: boolean;
  schematicSlot?: ReactNode;
  schematicLabel?: string;
  defaultSchematic?: boolean;
  streetsStyleUrl?: string;
  satelliteStyleUrl?: string;
  heightClass?: string;
  compact?: boolean;
  title?: string;
};

export function MapView({
  viewport: viewportProp,
  incident,
  incidentId,
  role = "command",
  mode,
  manifest,
  layers,
  extraLayers,
  state,
  toggles: controlledToggles,
  onToggle,
  pin,
  onPickPin,
  onInspect,
  selectedFeatureUid: controlledSelectedUid,
  onSelectFeatureUid,
  onClickEmpty,
  initialCamera,
  onCameraChange,
  alwaysShowLegend = false,
  hideBuiltinList = false,
  localLandmarks = [],
  replayGeoJson,
  exerciseMode = false,
  schematicSlot,
  schematicLabel = "Exercise schematic (non-geographic)",
  defaultSchematic = false,
  streetsStyleUrl,
  satelliteStyleUrl,
  heightClass = "h-[420px]",
  compact = false,
  title = "Interactive GIS map",
}: MapViewProps) {
  const effectiveViewport = useMemo(() => getConfiguredDefaultViewport(viewportProp), [viewportProp]);
  const effectiveMode: MapOperationalMode = mode || (exerciseMode ? "exercise" : "live");
  const effectiveIncidentId = incidentId || incident?.id || state?.incident.id || "";

  const streetsConfig = useMemo(() => getConfiguredStreetsStyleUrl(streetsStyleUrl), [streetsStyleUrl]);
  const configuredSatelliteUrl = useMemo(() => getConfiguredSatelliteStyleUrl(satelliteStyleUrl), [satelliteStyleUrl]);
  const satelliteCaptureAt = useMemo(() => getConfiguredSatelliteCaptureTime(manifest), [manifest]);

  const [localToggles, setLocalToggles] = useState<LayerToggles>(DEFAULT_LAYER_TOGGLES);
  const activeToggles = controlledToggles || localToggles;
  const updateToggles = useCallback(
    (next: LayerToggles) => {
      if (onToggle) onToggle(next);
      else setLocalToggles(next);
    },
    [onToggle],
  );

  const [styleMode, setStyleMode] = useState<MapStyleMode>("streets");
  const [styleNote, setStyleNote] = useState<string>("");
  const [basemapStatus, setBasemapStatus] = useState<BasemapStatus>(
    typeof navigator !== "undefined" && !navigator.onLine
      ? "offline"
      : streetsConfig.configured
        ? "configured_streets"
        : "liberty",
  );
  const [engineLoaded, setEngineLoaded] = useState(false);
  const [webglError, setWebglError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [layersOpen, setLayersOpen] = useState(false);
  const [legendOpen, setLegendOpen] = useState(alwaysShowLegend);
  const [listOpen, setListOpen] = useState(!compact && !hideBuiltinList);
  const [showSchematic, setShowSchematic] = useState(Boolean(defaultSchematic && schematicSlot));

  const [searchQuery, setSearchQuery] = useState("");
  const [localSelectedUid, setLocalSelectedUid] = useState<string>("");
  const selectedUid = controlledSelectedUid !== undefined ? controlledSelectedUid : localSelectedUid;
  const setSelectedUid = useCallback(
    (uid: string) => {
      setLocalSelectedUid(uid);
    },
    [],
  );
  const [userFix, setUserFix] = useState<{ lat: number; lon: number; accuracy_m: number } | null>(null);
  const [geoStatusMsg, setGeoStatusMsg] = useState<string>("");

  const containerRef = useRef<HTMLDivElement | null>(null);
  const engineRef = useRef<EngineModule | null>(null);
  const mapRef = useRef<MapInstance | null>(null);
  const readyRef = useRef(false);
  const prevCollectionsRef = useRef<Partial<Record<LayerId, GeoJSON.FeatureCollection>>>({});
  const fittedIncidentRef = useRef<string>("");
  const pendingCameraRef = useRef<{ center: [number, number]; zoom: number; bearing: number; pitch: number } | null>(
    null,
  );
  const activeStyleModeRef = useRef<MapStyleMode>(styleMode);
  activeStyleModeRef.current = styleMode;

  const scoped = useMemo(
    () =>
      buildScopedLayerCollections({
        role,
        incidentId: effectiveIncidentId,
        mode: effectiveMode,
        serverLayers: layers,
        state,
        pin,
        replayGeoJson,
        extraLayers,
      }),
    [effectiveIncidentId, effectiveMode, extraLayers, layers, pin, replayGeoJson, role, state],
  );

  const floodHazard = useMemo(() => isFloodHazardType(incident), [incident]);

  const visibleRoleLayers = useMemo(
    () =>
      LAYER_REGISTRY.filter(
        (def) =>
          def.id !== "pin" &&
          (!def.exerciseOnly || effectiveMode !== "live") &&
          (floodHazard || (def.id !== "grid" && def.id !== "hazards_candidate" && def.id !== "hazards_verified")) &&
          isLayerAllowedForRole(def, role),
      ),
    [effectiveMode, floodHazard, role],
  );

  const landmarkItems = useMemo<MapListFeature[]>(
    () =>
      localLandmarks.map((lm) => ({
        uid: `landmark:${lm.id}`,
        layerId: "operations",
        layerLabel: lm.kind || "Local landmark",
        title: lm.label,
        subtitle: "Cached local landmark",
        source: "Local landmark registry",
        observedAt: null,
        status: "Reference",
        nextAction: onPickPin ? "Set citizen report pin at landmark" : "Center map on landmark",
        center: [lm.lon, lm.lat],
        properties: { name: lm.label, kind: lm.kind || "landmark" },
      })),
    [localLandmarks, onPickPin],
  );

  const combinedList = useMemo(() => [...scoped.searchableFeatures, ...landmarkItems], [landmarkItems, scoped.searchableFeatures]);

  const filteredList = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return combinedList;
    return combinedList.filter(
      (item) =>
        item.title.toLowerCase().includes(q) ||
        item.subtitle.toLowerCase().includes(q) ||
        item.layerLabel.toLowerCase().includes(q) ||
        item.status.toLowerCase().includes(q),
    );
  }, [combinedList, searchQuery]);

  const selectedFeature = useMemo(
    () => combinedList.find((item) => item.uid === selectedUid) || null,
    [combinedList, selectedUid],
  );

  const latestRef = useRef({
    collections: scoped.collections,
    toggles: activeToggles,
    selectedFeature,
    userFix,
    onPickPin,
    onInspect,
    onSelectFeatureUid,
    onClickEmpty,
    onCameraChange,
    searchableFeatures: scoped.searchableFeatures,
  });
  latestRef.current = {
    collections: scoped.collections,
    toggles: activeToggles,
    selectedFeature,
    userFix,
    onPickPin,
    onInspect,
    onSelectFeatureUid,
    onClickEmpty,
    onCameraChange,
    searchableFeatures: scoped.searchableFeatures,
  };

  const pushAllDataToMap = useCallback((map: MapInstance, engine: EngineModule, forceSetData = false) => {
    if (!readyRef.current) return;
    const cur = latestRef.current;

    for (const def of LAYER_REGISTRY) {
      const src = map.getSource(def.id) as import("maplibre-gl").GeoJSONSource | undefined;
      const nextFC = cur.collections[def.id] || engine.EMPTY_FC;
      if (src) {
        if (forceSetData) src.setData(nextFC);
        else engine.syncGeoJsonSource(src, prevCollectionsRef.current[def.id], nextFC);
        prevCollectionsRef.current[def.id] = nextFC;
      }
    }

    const selSrc = map.getSource("selected_feature") as import("maplibre-gl").GeoJSONSource | undefined;
    if (selSrc) {
      const center = cur.selectedFeature?.center;
      selSrc.setData(
        center
          ? {
              type: "FeatureCollection",
              features: [{ type: "Feature", id: "sel", geometry: { type: "Point", coordinates: center }, properties: {} }],
            }
          : engine.EMPTY_FC,
      );
    }

    const userSrc = map.getSource("user_location") as import("maplibre-gl").GeoJSONSource | undefined;
    if (userSrc) {
      userSrc.setData(
        cur.userFix
          ? {
              type: "FeatureCollection",
              features: [
                {
                  type: "Feature",
                  id: "usr-loc",
                  geometry: { type: "Point", coordinates: [cur.userFix.lon, cur.userFix.lat] },
                  properties: {},
                },
              ],
            }
          : engine.EMPTY_FC,
      );
    }
  }, []);

  // Lazy-load MapLibre GL JS only when the geographic view is active
  useEffect(() => {
    if (showSchematic) return;
    if (!containerRef.current || mapRef.current) return;

    let cancelled = false;
    let resizeObserver: ResizeObserver | null = null;
    let rafId = 0;

    void import("./maplibreEngine")
      .then((engine) => {
        if (cancelled || !containerRef.current) return;
        engineRef.current = engine;
        setEngineLoaded(true);

        const glCheck = engine.detectWebGLSupport();
        if (!glCheck.ok) {
          setWebglError(glCheck.reason || "WebGL rendering unavailable");
          setBasemapStatus("webgl_unavailable");
          return;
        }

        const isOnline = typeof navigator === "undefined" || navigator.onLine;
        const initialStyle = !isOnline
          ? engine.BLANK_VECTOR_STYLE
          : styleMode === "satellite" && configuredSatelliteUrl
            ? configuredSatelliteUrl
            : streetsConfig.url;

        if (!isOnline) {
          setBasemapStatus("offline");
        } else if (styleMode === "satellite" && configuredSatelliteUrl) {
          setBasemapStatus("satellite");
        } else {
          setBasemapStatus(streetsConfig.configured ? "configured_streets" : "liberty");
        }

        let map: MapInstance;
        try {
          map = new engine.maplibreApi.Map({
            container: containerRef.current,
            center: initialCamera ? initialCamera.center : [effectiveViewport.lon, effectiveViewport.lat],
            zoom: initialCamera ? initialCamera.zoom : effectiveViewport.zoom,
            bearing: initialCamera?.bearing ?? 0,
            pitch: initialCamera?.pitch ?? 0,
            style: initialStyle,
            attributionControl: false,
          });
          if (initialCamera) {
            fittedIncidentRef.current = effectiveIncidentId || "__default__";
          }
        } catch (ex) {
          setWebglError(ex instanceof Error ? ex.message : "Failed to initialize WebGL map");
          setBasemapStatus("webgl_unavailable");
          return;
        }

        map.addControl(
          new engine.maplibreApi.AttributionControl({
            compact: false,
            customAttribution: "OpenFreeMap · OpenMapTiles · © OpenStreetMap contributors",
          }),
          "bottom-right",
        );

        let fallbackStep: "none" | "osm" | "blank" = isOnline ? "none" : "blank";

        map.on("style.load", () => {
          if (cancelled) return;
          engine.attachLayerRegistryToMap(map);
          readyRef.current = true;
          pushAllDataToMap(map, engine, true);
          engine.syncRegistryVisibility(map, latestRef.current.toggles);

          if (pendingCameraRef.current) {
            const cam = pendingCameraRef.current;
            pendingCameraRef.current = null;
            map.jumpTo({
              center: cam.center,
              zoom: cam.zoom,
              bearing: cam.bearing,
              pitch: cam.pitch,
            });
          }
        });

        map.on("error", (ev: { error?: unknown }) => {
          if (cancelled) return;
          const msg = ev.error ? String(ev.error).toLowerCase() : "";

          // Recover cleanly if a configured Satellite style or tile fails
          if (activeStyleModeRef.current === "satellite" && (msg.includes("style") || msg.includes("failed") || msg.includes("tile") || msg.includes("401") || msg.includes("403"))) {
            const c = map.getCenter();
            pendingCameraRef.current = {
              center: [c.lng, c.lat],
              zoom: map.getZoom(),
              bearing: map.getBearing(),
              pitch: map.getPitch(),
            };
            readyRef.current = false;
            setStyleMode("streets");
            setStyleNote("Satellite style failed to load; reverted to Streets.");
            setBasemapStatus(streetsConfig.configured ? "configured_streets" : "liberty");
            map.setStyle(streetsConfig.url);
            return;
          }

          if (fallbackStep === "none" && (msg.includes("openfreemap") || msg.includes("style") || msg.includes("failed to fetch"))) {
            fallbackStep = "osm";
            readyRef.current = false;
            setBasemapStatus("osm_fallback");
            setStyleNote("Primary vector basemap failed; switched to OSM fallback.");
            map.setStyle(engine.FALLBACK_OSM_STYLE);
          } else if (fallbackStep === "osm" && (msg.includes("tile") || msg.includes("failed to fetch") || msg.includes("style"))) {
            fallbackStep = "blank";
            readyRef.current = false;
            setBasemapStatus("overlays_only");
            setStyleNote("Base street tiles unreachable; operational GeoJSON overlays remain active.");
            map.setStyle(engine.BLANK_VECTOR_STYLE);
          }
        });

        map.on("click", (e) => {
          const cur = latestRef.current;
          if (cur.onPickPin) {
            cur.onPickPin(Number(e.lngLat.lat.toFixed(6)), Number(e.lngLat.lng.toFixed(6)));
            return;
          }
          if (!readyRef.current) return;

          const clusterLayers = LAYER_REGISTRY.filter((d) => d.clustered)
            .map((d) => `drishti-${d.id}-clusters`)
            .filter((lid) => Boolean(map.getLayer(lid)));
          if (clusterLayers.length) {
            const clusterHits = map.queryRenderedFeatures(e.point, { layers: clusterLayers });
            const hit = clusterHits[0];
            if (hit && hit.properties?.cluster_id != null) {
              const sourceId = hit.layer.source;
              const src = map.getSource(sourceId) as import("maplibre-gl").GeoJSONSource | undefined;
              const coords = hit.geometry.type === "Point" ? (hit.geometry.coordinates as [number, number]) : null;
              if (src && coords) {
                void src
                  .getClusterExpansionZoom(Number(hit.properties.cluster_id))
                  .then((nextZoom) => {
                    map.easeTo({ center: coords, zoom: nextZoom });
                  })
                  .catch(() => {});
              }
              return;
            }
          }

          const queryLayers = [
            "drishti-public-facilities",
            "drishti-public-closures",
            "drishti-public-advisories-fill",
            "drishti-reports",
            "drishti-teams",
            "drishti-depots",
            "drishti-operations",
            "drishti-assets",
            "drishti-inspections",
            "drishti-stations",
            "drishti-hazards-ver",
            "drishti-hazards-cand",
            "drishti-roads-closed",
            "drishti-roads",
            "drishti-routes",
            "drishti-warnings",
            "drishti-grid-unknown",
            "drishti-grid-fill",
          ].filter((id) => Boolean(map.getLayer(id)));

          if (!queryLayers.length) {
            cur.onClickEmpty?.({ lat: Number(e.lngLat.lat.toFixed(6)), lon: Number(e.lngLat.lng.toFixed(6)) });
            return;
          }
          const hits = map.queryRenderedFeatures(e.point, { layers: queryLayers });
          const top = hits[0];
          if (!top) {
            cur.onClickEmpty?.({ lat: Number(e.lngLat.lat.toFixed(6)), lon: Number(e.lngLat.lng.toFixed(6)) });
            return;
          }

          const uid = top.properties?._drishti_uid ? String(top.properties._drishti_uid) : "";
          if (uid) {
            setSelectedUid(uid);
            const matched = cur.searchableFeatures.find((f) => f.uid === uid) || null;
            cur.onSelectFeatureUid?.(uid, matched);
          }

          if (cur.onInspect) {
            const p = top.properties || {};
            if (p.asset_id) cur.onInspect({ assetId: String(p.asset_id) });
            else if (p.hazard_id) cur.onInspect({ hazardId: String(p.hazard_id) });
            else if (p.edge_id) cur.onInspect({ edgeId: String(p.edge_id) });
            else if (p.cell_id) cur.onInspect({ cellId: String(p.cell_id) });
          }
        });

        map.on("moveend", () => {
          const cur = latestRef.current;
          if (!cur.onCameraChange || cancelled) return;
          const c = map.getCenter();
          cur.onCameraChange({
            center: [Number(c.lng.toFixed(5)), Number(c.lat.toFixed(5))],
            zoom: Number(map.getZoom().toFixed(2)),
            bearing: map.getBearing(),
            pitch: map.getPitch(),
          });
        });

        resizeObserver = new ResizeObserver(() => {
          window.cancelAnimationFrame(rafId);
          rafId = window.requestAnimationFrame(() => {
            mapRef.current?.resize();
          });
        });
        resizeObserver.observe(containerRef.current);

        mapRef.current = map;
      })
      .catch((ex) => {
        if (!cancelled) {
          setWebglError(ex instanceof Error ? ex.message : "Map engine failed to load");
          setBasemapStatus("webgl_unavailable");
        }
      });

    return () => {
      cancelled = true;
      window.cancelAnimationFrame(rafId);
      resizeObserver?.disconnect();
      readyRef.current = false;
      prevCollectionsRef.current = {};
      if (mapRef.current) {
        mapRef.current.remove();
        mapRef.current = null;
      }
    };
  }, [showSchematic, streetsConfig.url, streetsConfig.configured, configuredSatelliteUrl]);

  // Update GeoJSON data sources without touching base style or resetting camera
  useEffect(() => {
    if (mapRef.current && engineRef.current && readyRef.current) {
      pushAllDataToMap(mapRef.current, engineRef.current, false);
    }
  }, [scoped.collections, selectedFeature, userFix, pushAllDataToMap]);

  // Fit validated incident geometry ONLY once when a new incident has bounds (never on 5s ticks)
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !readyRef.current) return;
    const fitKey = effectiveIncidentId || "__default__";
    if (fittedIncidentRef.current === fitKey) return;
    const bounds = computeIncidentBounds(scoped.collections, incident);
    if (bounds) {
      fittedIncidentRef.current = fitKey;
      map.fitBounds(bounds, { padding: 40, maxZoom: 14, duration: 0 });
    }
  }, [effectiveIncidentId, incident, scoped.collections, engineLoaded]);

  // Sync visibility and flood opacity cleanly
  useEffect(() => {
    if (mapRef.current && engineRef.current && readyRef.current) {
      engineRef.current.syncRegistryVisibility(mapRef.current, activeToggles);
    }
  }, [activeToggles]);

  // Resize map cleanly when Expand changes height
  useEffect(() => {
    const id = window.requestAnimationFrame(() => mapRef.current?.resize());
    return () => window.cancelAnimationFrame(id);
  }, [expanded]);

  const handleStyleSwitch = (next: MapStyleMode) => {
    if (next === "satellite" && !configuredSatelliteUrl) {
      setStyleNote("Satellite imagery unavailable (VITE_SATELLITE_STYLE_URL is not configured).");
      return;
    }
    if (next === styleMode) return;
    setStyleNote("");
    setStyleMode(next);

    const map = mapRef.current;
    if (!map) return;
    const c = map.getCenter();
    pendingCameraRef.current = {
      center: [c.lng, c.lat],
      zoom: map.getZoom(),
      bearing: map.getBearing(),
      pitch: map.getPitch(),
    };
    readyRef.current = false;
    if (next === "satellite" && configuredSatelliteUrl) {
      setBasemapStatus("satellite");
      map.setStyle(configuredSatelliteUrl);
    } else {
      setBasemapStatus(streetsConfig.configured ? "configured_streets" : "liberty");
      map.setStyle(streetsConfig.url);
    }
  };

  const handleFitIncident = () => {
    const map = mapRef.current;
    if (!map) return;
    const bounds = computeIncidentBounds(scoped.collections, incident);
    if (bounds) {
      map.fitBounds(bounds, { padding: 40, maxZoom: 14 });
    } else {
      map.easeTo({ center: [effectiveViewport.lon, effectiveViewport.lat], zoom: effectiveViewport.zoom });
    }
  };

  const handleRecenter = () => {
    mapRef.current?.easeTo({ center: [effectiveViewport.lon, effectiveViewport.lat], zoom: effectiveViewport.zoom });
  };

  const handleZoom = (delta: number) => {
    const map = mapRef.current;
    if (!map) return;
    map.easeTo({ zoom: Math.max(2, Math.min(20, map.getZoom() + delta)) });
  };

  const handleLocateMe = () => {
    setGeoStatusMsg("");
    if (typeof navigator === "undefined" || !navigator.geolocation) {
      setGeoStatusMsg("Browser geolocation unavailable.");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const nextFix = {
          lat: Number(pos.coords.latitude.toFixed(6)),
          lon: Number(pos.coords.longitude.toFixed(6)),
          accuracy_m: Math.round(pos.coords.accuracy),
        };
        setUserFix(nextFix);
        setGeoStatusMsg(`Browser GPS centered (±${nextFix.accuracy_m} m, stays in browser).`);
        mapRef.current?.easeTo({ center: [nextFix.lon, nextFix.lat], zoom: Math.max(13, mapRef.current.getZoom()) });
        if (onPickPin) onPickPin(nextFix.lat, nextFix.lon);
      },
      (err) => {
        setGeoStatusMsg(`Location permission denied or unavailable (${err.message}).`);
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 },
    );
  };

  const handleSelectListItem = (item: MapListFeature) => {
    setSelectedUid(item.uid);
    onSelectFeatureUid?.(item.uid, item);
    if (item.inspectQuery && onInspect) onInspect(item.inspectQuery);
    if (onPickPin && item.center && item.layerId === "operations") {
      onPickPin(Number(item.center[1].toFixed(6)), Number(item.center[0].toFixed(6)));
    }
    if (item.center && mapRef.current) {
      mapRef.current.easeTo({ center: item.center, zoom: Math.max(13, mapRef.current.getZoom()) });
    }
  };

  const mapBoxHeight = expanded ? "h-[640px]" : heightClass;

  return (
    <div className="space-y-3" role="region" aria-label={title}>
      {/* Controls Bar (accessible tap + keyboard alternatives) */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Basemap style">
          <button
            type="button"
            className={`min-h-[44px] px-3 text-sm inline-flex items-center gap-1.5 ${styleMode === "streets" && !showSchematic ? "primary" : ""}`}
            aria-pressed={styleMode === "streets" && !showSchematic}
            onClick={() => {
              setShowSchematic(false);
              handleStyleSwitch("streets");
            }}
          >
            <MapIcon size={16} aria-hidden="true" />
            <span>Streets</span>
          </button>
          <button
            type="button"
            className={`min-h-[44px] px-3 text-sm inline-flex items-center gap-1.5 ${styleMode === "satellite" && !showSchematic ? "primary" : ""}`}
            aria-pressed={styleMode === "satellite" && !showSchematic}
            aria-disabled={!configuredSatelliteUrl}
            onClick={() => {
              setShowSchematic(false);
              handleStyleSwitch("satellite");
            }}
          >
            <Satellite size={16} aria-hidden="true" />
            <span>Satellite</span>
          </button>

          {schematicSlot && (
            <button
              type="button"
              className={`min-h-[44px] px-3 text-sm inline-flex items-center gap-1.5 border-amber-300 ${showSchematic ? "bg-amber-100 text-amber-950 border-amber-500" : "bg-amber-50 text-amber-950"}`}
              aria-pressed={showSchematic}
              onClick={() => setShowSchematic((v) => !v)}
            >
              <span>{showSchematic ? "Return to geographic map" : schematicLabel}</span>
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Map navigation and overlay controls">
          <button type="button" className="min-h-[44px] px-2.5 text-sm inline-flex items-center gap-1" aria-label="Zoom in" onClick={() => handleZoom(1)}>
            <Plus size={16} aria-hidden="true" />
            <span className="sr-only sm:not-sr-only">Zoom in</span>
          </button>
          <button type="button" className="min-h-[44px] px-2.5 text-sm inline-flex items-center gap-1" aria-label="Zoom out" onClick={() => handleZoom(-1)}>
            <Minus size={16} aria-hidden="true" />
            <span className="sr-only sm:not-sr-only">Zoom out</span>
          </button>
          <button type="button" className="min-h-[44px] px-3 text-sm inline-flex items-center gap-1" onClick={handleRecenter}>
            <RotateCcw size={15} aria-hidden="true" />
            <span>Recenter</span>
          </button>
          <button type="button" className="min-h-[44px] px-3 text-sm inline-flex items-center gap-1" onClick={handleFitIncident}>
            <Compass size={15} aria-hidden="true" />
            <span>Fit incident</span>
          </button>
          <button type="button" className="min-h-[44px] px-3 text-sm inline-flex items-center gap-1" onClick={handleLocateMe}>
            <Crosshair size={15} aria-hidden="true" />
            <span>Locate me</span>
          </button>
          <button
            type="button"
            className="min-h-[44px] px-3 text-sm inline-flex items-center gap-1"
            aria-expanded={layersOpen}
            onClick={() => setLayersOpen((v) => !v)}
          >
            <LayersIcon size={15} aria-hidden="true" />
            <span>Layers</span>
          </button>
          <button
            type="button"
            className="min-h-[44px] px-3 text-sm inline-flex items-center gap-1"
            aria-expanded={legendOpen}
            onClick={() => setLegendOpen((v) => !v)}
          >
            <span>Legend</span>
          </button>
          {!compact && (
            <button
              type="button"
              className="min-h-[44px] px-3 text-sm inline-flex items-center gap-1"
              aria-expanded={listOpen}
              onClick={() => setListOpen((v) => !v)}
            >
              <ListFilter size={15} aria-hidden="true" />
              <span>List ({combinedList.length})</span>
            </button>
          )}
          <button
            type="button"
            className="min-h-[44px] px-3 text-sm inline-flex items-center gap-1"
            aria-pressed={expanded}
            onClick={() => setExpanded((v) => !v)}
          >
            {expanded ? <Minimize2 size={15} aria-hidden="true" /> : <Maximize2 size={15} aria-hidden="true" />}
            <span>{expanded ? "Restore" : "Expand"}</span>
          </button>
        </div>
      </div>

      {/* Status notices (missing satellite style, capture timestamp, or geolocation feedback) */}
      {!configuredSatelliteUrl && (
        <div className="text-xs text-slate-700 bg-slate-100 border border-slate-200 rounded-lg px-3 py-1.5">
          Satellite imagery unavailable (set <code>VITE_SATELLITE_STYLE_URL</code> to enable licensed imagery; Streets remains active).
        </div>
      )}
      {styleMode === "satellite" && configuredSatelliteUrl && (
        <div className="text-xs text-sky-950 bg-sky-50 border border-sky-200 rounded-lg px-3 py-1.5">
          Satellite basemap reference active ·{" "}
          {satelliteCaptureAt ? `Product captured ${formatIST(satelliteCaptureAt)}` : "Basemap capture time unavailable from style"}
        </div>
      )}
      {styleNote && (
        <div role="status" className="text-xs text-amber-950 bg-amber-50 border border-amber-300 rounded-lg px-3 py-1.5">
          {styleNote}
        </div>
      )}
      {geoStatusMsg && (
        <div role="status" className="text-xs text-slate-800 bg-slate-100 border border-slate-200 rounded-lg px-3 py-1.5">
          {geoStatusMsg}
        </div>
      )}

      {/* Collapsible Layer Registry Controls */}
      {layersOpen && (
        <div className="rounded-xl border border-slate-300 bg-slate-50 p-3.5 space-y-3" role="region" aria-label="Map layer controls">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <strong className="text-sm text-[#122F40]">Authorized map layers ({role} · {effectiveMode})</strong>
            <label className="inline-flex items-center gap-2 text-sm font-medium">
              <span>Overlay opacity</span>
              <input
                type="range"
                min={0.1}
                max={0.9}
                step={0.1}
                value={activeToggles.opacity}
                onChange={(e) => updateToggles({ ...activeToggles, opacity: Number(e.target.value) })}
                className="w-24"
              />
            </label>
          </div>
          <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-2 text-sm">
            {visibleRoleLayers.map((def) => {
              const stat = scoped.stats[def.id];
              const toggleKey = def.toggleKey;
              const checked = toggleKey ? Boolean(activeToggles[toggleKey] ?? true) : true;
              return (
                <label key={def.id} className="flex items-start gap-2 rounded-lg bg-white border border-slate-200 p-2 font-normal">
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={!toggleKey}
                    onChange={(e) => {
                      if (!toggleKey) return;
                      updateToggles({ ...activeToggles, [toggleKey]: e.target.checked });
                    }}
                  />
                  <span className="min-w-0 leading-snug">
                    <span className="font-semibold text-[#122F40] block">{def.label}</span>
                    <small className="text-xs text-slate-600 block">{stat?.reason || def.emptyReason}</small>
                  </span>
                </label>
              );
            })}
          </div>
        </div>
      )}

      {/* Collapsible Accessible Legend */}
      {(legendOpen || alwaysShowLegend) && (
        <div className="rounded-xl border border-slate-300 bg-white p-3.5 space-y-2 text-xs" role="region" aria-label="Map legend">
          <strong className="text-sm text-[#122F40] block">Legend (color + shape + meaning)</strong>
          {!floodHazard && (
            <div className="text-xs text-amber-950 bg-amber-50 border border-amber-300 rounded px-2.5 py-1">
              Flood coverage bins hidden because this incident is recorded as a non-flood hazard.
            </div>
          )}
          {floodHazard && (
            <div className="flex flex-wrap gap-2 items-center pb-1 border-b border-slate-200">
              <span className="font-semibold text-[#122F40]">Estimated new-water coverage:</span>
              <span className="inline-flex items-center gap-1"><span className="w-3 h-3 border border-slate-500 bg-[#E2E8F0] inline-block" /> 0% Assessed zero</span>
              <span className="inline-flex items-center gap-1"><span className="w-3 h-3 border border-slate-400 inline-block" style={{ background: "#FEE2E2" }} /> &gt;0–10%</span>
              <span className="inline-flex items-center gap-1"><span className="w-3 h-3 border border-slate-400 inline-block" style={{ background: "#FCA5A5" }} /> &gt;10–30%</span>
              <span className="inline-flex items-center gap-1"><span className="w-3 h-3 border border-slate-400 inline-block" style={{ background: "#EF4444" }} /> &gt;30–60%</span>
              <span className="inline-flex items-center gap-1"><span className="w-3 h-3 border border-slate-400 inline-block" style={{ background: "#991B1B" }} /> &gt;60%</span>
              <span className="inline-flex items-center gap-1"><span className="w-3 h-3 border border-dashed border-slate-700 bg-slate-300 inline-block" /> Inadequate observations</span>
              <span className="inline-flex items-center gap-1"><span className="w-3 h-3 border-2 border-blue-700 inline-block" /> Persistent water</span>
            </div>
          )}
          <div className="grid sm:grid-cols-2 gap-2">
            {visibleRoleLayers.map((def) => (
              <div key={def.id} className="flex items-center gap-2">
                <span
                  className="w-3.5 h-3.5 shrink-0 inline-block rounded-xs border border-slate-500"
                  style={{ background: def.color }}
                  aria-hidden="true"
                />
                <span>
                  <strong>{def.label}:</strong> {def.legendText}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Map Canvas OR Isolated Exercise Schematic OR WebGL Fallback */}
      {showSchematic && schematicSlot ? (
        <div className="space-y-2 rounded-xl border-2 border-amber-400 bg-amber-50/40 p-3">
          <div className="text-xs font-semibold uppercase tracking-wide text-amber-950">
            {schematicLabel} · Not projected onto geographic streets
          </div>
          {schematicSlot}
        </div>
      ) : webglError ? (
        <div
          role="region"
          aria-label="Map fallback"
          className="rounded-xl border border-amber-300 bg-amber-50 p-4 space-y-2"
        >
          <p className="font-semibold text-[#122F40] m-0">Interactive WebGL canvas unavailable ({webglError}).</p>
          <p className="text-sm text-slate-700 m-0">
            Geographic feature lists, search, inspection, reports, and coordinate/landmark inputs remain usable below.
          </p>
        </div>
      ) : (
        <div className="relative rounded-xl border border-slate-300 bg-slate-100 overflow-hidden">
          {!engineLoaded && (
            <div className="p-4 text-sm text-slate-700">Loading interactive MapLibre map…</div>
          )}
          <div
            ref={containerRef}
            className={`${mapBoxHeight} w-full`}
            aria-label={`Interactive MapLibre map centered near Kalyan–Titwala (${effectiveViewport.lat.toFixed(2)}, ${effectiveViewport.lon.toFixed(2)})`}
          />
          {selectedFeature && (
            <div className="bg-white/95 border-t border-slate-300 px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-xs">
              <span>
                <strong>Selected:</strong> {selectedFeature.title} ({selectedFeature.layerLabel} · {selectedFeature.status})
              </span>
              <button
                type="button"
                className="min-h-[36px] px-2.5 py-1 text-xs"
                onClick={() => {
                  setSelectedUid("");
                  onSelectFeatureUid?.("", null);
                }}
              >
                Clear
              </button>
            </div>
          )}
        </div>
      )}

      {/* Synchronized Local Search + Feature List + Accessible Feature Inspector */}
      {!hideBuiltinList && (listOpen || selectedFeature || searchQuery) && (
        <div className="grid lg:grid-cols-2 gap-3">
          <div className="rounded-xl border border-slate-200 bg-white p-3 space-y-2">
            <label className="text-sm font-semibold text-[#122F40]">
              <span className="inline-flex items-center gap-1.5">
                <Search size={14} aria-hidden="true" />
                <span>Search loaded places &amp; overlays (local only)</span>
              </span>
              <input
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Filter roads, facilities, teams, depots, hazards…"
              />
            </label>
            {filteredList.length === 0 ? (
              <p className="text-xs text-slate-600 m-0">
                Geographic overlay unavailable or no matching features in current incident layers.
              </p>
            ) : (
              <div className="max-h-52 overflow-y-auto space-y-1.5" role="list" aria-label="Synchronized map features">
                {filteredList.slice(0, 60).map((item) => {
                  const isSel = item.uid === selectedUid;
                  return (
                    <button
                      key={item.uid}
                      type="button"
                      onClick={() => handleSelectListItem(item)}
                      className={`w-full text-left rounded-lg border px-3 py-2 text-xs min-h-[44px] ${
                        isSel ? "border-[#006B60] bg-[#E6F2F0]" : "border-slate-200 bg-slate-50 hover:bg-slate-100"
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-1">
                        <strong className="text-[#122F40]">{item.title}</strong>
                        <span className="chip text-[11px]">{item.layerLabel}</span>
                      </div>
                      <div className="text-slate-700">
                        {item.status} · {item.source}
                        {item.observedAt ? ` · ${formatIST(item.observedAt)}` : ""}
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          <div
            role="region"
            aria-label="Selected feature inspector"
            aria-live="polite"
            className="rounded-xl border border-slate-200 bg-white p-3 space-y-2 text-xs"
          >
            <div className="flex items-center justify-between gap-2">
              <strong className="text-sm text-[#122F40]">Feature inspector</strong>
              {selectedFeature && (
                <button
                  type="button"
                  className="min-h-[36px] px-2.5 py-1 text-xs inline-flex items-center gap-1"
                  onClick={() => {
                    setSelectedUid("");
                    onSelectFeatureUid?.("", null);
                  }}
                >
                  <X size={14} aria-hidden="true" />
                  Clear
                </button>
              )}
            </div>
            {!selectedFeature ? (
              <p className="text-slate-600 m-0">
                Select a feature from the map or synchronized list to inspect its source, observed time, status, and next action.
              </p>
            ) : (
              <dl className="space-y-1.5 m-0">
                <div>
                  <dt className="text-slate-500">Feature</dt>
                  <dd className="font-semibold text-[#122F40] m-0">
                    {selectedFeature.title} ({selectedFeature.layerLabel})
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500">Source</dt>
                  <dd className="m-0">{selectedFeature.source}</dd>
                </div>
                <div>
                  <dt className="text-slate-500">Observed time (IST)</dt>
                  <dd className="m-0">{selectedFeature.observedAt ? formatIST(selectedFeature.observedAt) : "Not recorded"}</dd>
                </div>
                <div>
                  <dt className="text-slate-500">Status</dt>
                  <dd className="m-0 font-semibold">{selectedFeature.status}</dd>
                </div>
                <div>
                  <dt className="text-slate-500">Next action</dt>
                  <dd className="m-0">{selectedFeature.nextAction}</dd>
                </div>
                {selectedFeature.center && (
                  <div>
                    <dt className="text-slate-500">Coordinates (WGS84 lon, lat)</dt>
                    <dd className="m-0">
                      <code>
                        {selectedFeature.center[0].toFixed(5)}, {selectedFeature.center[1].toFixed(5)}
                      </code>
                    </dd>
                  </div>
                )}
              </dl>
            )}
          </div>
        </div>
      )}

      {scoped.unlocatedSummary.length > 0 && (
        <div className="text-xs text-slate-700">
          Geographic overlay note: {scoped.unlocatedSummary.join(" · ")}
        </div>
      )}

      {/* Always-visible basemap status & required attribution outside any sheet/modal */}
      <small className="block text-slate-700">
        Center: {effectiveViewport.lat.toFixed(3)}, {effectiveViewport.lon.toFixed(3)} · Basemap:{" "}
        {basemapStatus === "liberty"
          ? "OpenFreeMap Liberty"
          : basemapStatus === "configured_streets"
            ? "Configured streets style"
            : basemapStatus === "satellite"
              ? "Configured satellite reference"
              : basemapStatus === "osm_fallback"
                ? "OSM raster fallback"
                : basemapStatus === "overlays_only"
                  ? "Overlays only (tiles unreachable)"
                  : basemapStatus === "webgl_unavailable"
                    ? "WebGL unavailable (list & controls active)"
                    : "Offline mode (overlays active)"}{" "}
        · Credits: OpenFreeMap · OpenMapTiles · © OpenStreetMap contributors ·{" "}
        {manifest?.analysis.status === "completed"
          ? `${manifest.analysis.label} (captured ${manifest.analysis.captured_at ? formatIST(manifest.analysis.captured_at) : "unknown"})`
          : "No prior satellite flood analysis"}
      </small>
    </div>
  );
}
