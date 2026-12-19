import type {
  AssessmentRecord,
  CitizenReportItem,
  DuplicateSuggestion,
  Incident,
  IncidentState,
  MapManifest,
  ReplayDataset,
  SourcesStatus,
  TriageQueueItem,
} from "../client";
import { isValidWgs84Pair, type LayerId } from "../map/layerRegistry";

export type CommandKpiMetric = {
  id: "flood_extent" | "unresolved_cases" | "rainfall" | "unfulfilled_supply";
  label: string;
  value: string | number;
  unit?: string;
  definition: string;
  reason?: string;
  source: "verified" | "reported" | "derived" | "unavailable";
  tone: "default" | "urgent" | "warning";
  detailItems?: string[];
};

export function formatRelativeAge(iso?: string | null, nowMs = Date.now()): string {
  if (!iso) return "Age unknown";
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return "Age unknown";
  const diffS = Math.max(0, Math.round((nowMs - ts) / 1000));
  if (diffS < 60) return `${diffS}s old`;
  const diffM = Math.round(diffS / 60);
  if (diffM < 60) return `${diffM}m old`;
  const diffH = Math.floor(diffM / 60);
  const remM = diffM % 60;
  return remM > 0 ? `${diffH}h ${remM}m old` : `${diffH}h old`;
}

export function formatDurationCompact(seconds?: number | null): string {
  if (seconds == null || !Number.isFinite(seconds)) return "Unknown";
  const totalM = Math.max(0, Math.round(seconds / 60));
  if (totalM < 60) return `${totalM}m`;
  const h = Math.floor(totalM / 60);
  const m = totalM % 60;
  return m > 0 ? `${h}h ${m}m` : `${h}h`;
}

function readRainfallNumber(payload?: Record<string, unknown> | null): {
  mm: number | null;
  periodLabel: string;
  temperatureOnly: boolean;
} {
  if (!payload || typeof payload !== "object") {
    return { mm: null, periodLabel: "", temperatureOnly: false };
  }
  const periodLabel = String(payload.period || payload.window || (payload.rainfall_24h_mm != null ? "24h" : payload.rainfall_1h_mm != null ? "1h" : "measured period"));
  for (const key of ["rainfall_1h_mm", "rainfall_mm", "rain_mm", "precipitation_mm", "rainfall_24h_mm"]) {
    const val = payload[key];
    if (typeof val === "number" && Number.isFinite(val)) {
      return { mm: val, periodLabel, temperatureOnly: false };
    }
  }
  const hasTemp =
    typeof payload.temperature_c === "number" ||
    typeof payload.temp_c === "number" ||
    typeof payload.ambient_temp_c === "number";
  return { mm: null, periodLabel: "", temperatureOnly: hasTemp };
}

export function computeCommandMetrics(params: {
  state: IncidentState;
  unassigned: CitizenReportItem[];
  manifest: MapManifest | null;
  sources: SourcesStatus | null;
  layers?: Record<string, GeoJSON.FeatureCollection>;
}): {
  metrics: CommandKpiMetric[];
  elevatedHoldReason: string | null;
  heldMissionTitles: string[];
  unmetItems: Array<{ itemName: string; unit: string; unmetQty: number | null }>;
} {
  const { state, unassigned, manifest, sources, layers } = params;

  const heldAssignments = state.assignments.filter((a) => a.status === "held");
  const heldMissionIds = new Set(heldAssignments.map((a) => a.mission_id));
  const invalidatedRoutes = state.routes.filter((r) => r.status !== "valid");
  const heldMissions = state.missions.filter(
    (m) => heldMissionIds.has(m.id) || (m.active_route_id && invalidatedRoutes.some((rv) => rv.id === m.active_route_id)),
  );
  const heldMissionTitles = heldMissions.map((m) => m.title);
  const elevatedHoldReason =
    heldAssignments.length > 0 || heldMissions.length > 0
      ? invalidatedRoutes.find((r) => r.invalidated_reason)?.invalidated_reason ||
        heldAssignments.find((a) => a.notes)?.notes ||
        "Road closure or field check invalidated an assigned mission route. Replanning review required."
      : null;

  // 1. Mapped flood extent
  const asmtExtent = manifest?.assessment?.new_water_km2;
  const anaExtent = manifest?.analysis?.status === "completed" ? manifest.analysis.new_water_km2 : undefined;
  const floodVal = typeof asmtExtent === "number" ? asmtExtent : typeof anaExtent === "number" ? anaExtent : null;
  const floodMetric: CommandKpiMetric =
    floodVal !== null
      ? {
          id: "flood_extent",
          label: "Mapped flood extent",
          value: Number(floodVal.toFixed(2)),
          unit: "km²",
          definition: "Assessed or radar-estimated new water over valid observed area.",
          source: manifest?.assessment ? "derived" : "derived",
          tone: floodVal > 0 ? "warning" : "default",
        }
      : {
          id: "flood_extent",
          label: "Mapped flood extent",
          value: "—",
          unit: "km²",
          definition: "Assessed or radar-estimated new water over valid observed area.",
          reason: manifest?.assessment?.missing_inputs?.[0] || "No valid flood extent analysis available yet",
          source: "unavailable",
          tone: "default",
        };

  // 2. Unresolved people or groups
  const unresolvedIncident = state.reports.filter((r) => r.status !== "resolved");
  const totalUnresolved = unassigned.length + unresolvedIncident.length;
  const urgentUnresolved = [...unassigned, ...unresolvedIncident].filter((r) => r.danger_reported).length;
  const unresolvedMetric: CommandKpiMetric = {
    id: "unresolved_cases",
    label: "Unresolved cases",
    value: totalUnresolved,
    unit: totalUnresolved === 1 ? "case" : "cases",
    definition: "Unassigned intake plus open incident reports awaiting resolution.",
    reason: urgentUnresolved > 0 ? `${urgentUnresolved} immediate danger flagged` : totalUnresolved === 0 ? "No unresolved reports recorded" : undefined,
    source: totalUnresolved > 0 ? "reported" : "derived",
    tone: urgentUnresolved > 0 ? "urgent" : totalUnresolved > 0 ? "warning" : "default",
  };

  // 3. Rainfall over measured period (never reuse temperature!)
  let rainMm: number | null = null;
  let rainPeriod = "";
  let rainSource = "";
  let tempOnlyObserved = false;

  for (const key of ["imd", "open_meteo", "manual_import"]) {
    const prov = sources?.providers?.[key];
    if (!prov || prov.status === "Not configured" || prov.status === "Waiting for data") continue;
    const parsed = readRainfallNumber(prov.payload);
    if (parsed.mm !== null) {
      rainMm = parsed.mm;
      rainPeriod = parsed.periodLabel;
      rainSource = key.toUpperCase();
      break;
    }
    if (parsed.temperatureOnly) tempOnlyObserved = true;
  }

  if (rainMm === null && layers?.stations?.features?.length) {
    for (const f of layers.stations.features) {
      const p = (f.properties || {}) as Record<string, unknown>;
      const parsed = readRainfallNumber(p);
      if (parsed.mm !== null) {
        rainMm = parsed.mm;
        rainPeriod = parsed.periodLabel;
        rainSource = String(p.provider || "Station").toUpperCase();
        break;
      }
      if (parsed.temperatureOnly) tempOnlyObserved = true;
    }
  }

  const rainfallMetric: CommandKpiMetric =
    rainMm !== null
      ? {
          id: "rainfall",
          label: `Rainfall (${rainPeriod})`,
          value: rainMm,
          unit: "mm",
          definition: `Measured rainfall over ${rainPeriod} from ${rainSource}.`,
          source: rainSource.includes("OPEN_METEO") ? "derived" : "verified",
          tone: rainMm >= 35 ? "warning" : "default",
        }
      : {
          id: "rainfall",
          label: "Rainfall",
          value: "—",
          unit: "mm",
          definition: "Measured rainfall over station or authorized observation window.",
          reason: tempOnlyObserved
            ? "Temperature observation only; rainfall reading unavailable"
            : "Rainfall provider unconfigured or awaiting measurement",
          source: "unavailable",
          tone: "default",
        };

  // 4. Unfulfilled supply demand by item
  const reservedOrIssuedByReq = new Map<string, number>();
  for (const res of state.reservations) {
    if (res.status === "released" || res.status === "cancelled") continue;
    reservedOrIssuedByReq.set(res.request_id, (reservedOrIssuedByReq.get(res.request_id) || 0) + res.quantity);
  }
  const unmetByItem = new Map<string, { unit: string; unmetQty: number | null }>();
  for (const req of state.resource_requests) {
    if (req.status === "fulfilled" || req.status === "cancelled" || req.status === "delivered") continue;
    const prev = unmetByItem.get(req.item_name);
    if (req.requested_qty == null) {
      if (!prev) unmetByItem.set(req.item_name, { unit: req.unit, unmetQty: null });
      continue;
    }
    const covered = reservedOrIssuedByReq.get(req.id) || 0;
    const rem = Math.max(0, req.requested_qty - covered);
    if (rem > 0) {
      unmetByItem.set(req.item_name, {
        unit: req.unit,
        unmetQty: (prev?.unmetQty ?? 0) + rem,
      });
    }
  }
  const unmetItems = Array.from(unmetByItem.entries()).map(([itemName, info]) => ({
    itemName,
    unit: info.unit,
    unmetQty: info.unmetQty,
  }));

  const supplyMetric: CommandKpiMetric =
    state.resource_requests.length === 0
      ? {
          id: "unfulfilled_supply",
          label: "Unfulfilled supply demand",
          value: "—",
          unit: "items",
          definition: "Open site relief demand minus active reservations or issued cargo.",
          reason: "No site supply requests recorded in this incident",
          source: "unavailable",
          tone: "default",
        }
      : {
          id: "unfulfilled_supply",
          label: "Unfulfilled supply demand",
          value: unmetItems.length,
          unit: unmetItems.length === 1 ? "item" : "items",
          definition: "Open site relief demand minus active reservations or issued cargo.",
          reason: unmetItems.length === 0 ? "All logged site requests have reservations or deliveries" : undefined,
          source: unmetItems.length > 0 ? "reported" : "verified",
          tone: unmetItems.length > 0 ? "warning" : "default",
          detailItems: unmetItems.map((it) =>
            it.unmetQty == null ? `${it.itemName}: qty unknown` : `${it.itemName}: ${it.unmetQty} ${it.unit}`,
          ),
        };

  return {
    metrics: [floodMetric, unresolvedMetric, rainfallMetric, supplyMetric],
    elevatedHoldReason,
    heldMissionTitles,
    unmetItems,
  };
}

export function classifyIncidentForSwitcher(inc: Incident): {
  mode: "exercise" | "operational";
  hazardType: string;
  lifecycleGroup: "current" | "archived";
} {
  const isEx = inc.title.includes("[DEMO ONLY]") || inc.title.toLowerCase().includes("exercise");
  const rawHazard = (inc as Incident & { hazard_type?: string }).hazard_type || "flood";
  const st = inc.status.toLowerCase();
  const archived = st === "closed" || st === "archived" || st === "resolved";
  return {
    mode: isEx ? "exercise" : "operational",
    hazardType: rawHazard,
    lifecycleGroup: archived ? "archived" : "current",
  };
}

export function filterIncidentsForSwitcher(
  incidents: Incident[],
  query: string,
  lifecycle: "all" | "current" | "archived",
): {
  operational: Incident[];
  exercises: Incident[];
} {
  const q = query.trim().toLowerCase();
  const operational: Incident[] = [];
  const exercises: Incident[] = [];
  for (const inc of incidents) {
    const info = classifyIncidentForSwitcher(inc);
    if (lifecycle !== "all" && info.lifecycleGroup !== lifecycle) continue;
    if (q) {
      const hay = `${inc.title} ${inc.area_name} ${info.hazardType} ${inc.status}`.toLowerCase();
      if (!hay.includes(q)) continue;
    }
    if (info.mode === "exercise") exercises.push(inc);
    else operational.push(inc);
  }
  return { operational, exercises };
}

export function classifyEvidenceProvenance(
  layerId: LayerId,
  properties: Record<string, unknown>,
): "Confirmed" | "Reported" | "Estimated" {
  const cls = String(properties.classification || properties.obs_confidence || properties.verification_status || "").toLowerCase();
  if (
    cls.includes("confirmed") ||
    cls.includes("human_confirmed") ||
    cls.includes("verified") ||
    layerId === "hazards_verified" ||
    layerId === "routes" ||
    layerId === "inspections" ||
    layerId === "depots"
  ) {
    return "Confirmed";
  }
  if (cls.includes("reported") || layerId === "reports") {
    return "Reported";
  }
  return "Estimated";
}

export type WeatherFreshness = "fresh" | "stale" | "unknown_freshness" | "unavailable";

export function evaluateWeatherFreshness(
  info: { status?: string; observed_at?: string | null; valid_until?: string | null } | undefined,
  nowMs = Date.now(),
): {
  state: WeatherFreshness;
  label: string;
} {
  if (!info || info.status === "Not configured" || info.status === "Waiting for data" || info.status === "error") {
    return { state: "unavailable", label: info?.status || "Unavailable" };
  }
  if (info.status === "stale") {
    return { state: "stale", label: "Stale per validity policy" };
  }
  if (!info.valid_until) {
    return { state: "unknown_freshness", label: "Freshness unknown (no expiry rule supplied)" };
  }
  const expMs = Date.parse(info.valid_until);
  if (Number.isNaN(expMs)) {
    return { state: "unknown_freshness", label: "Freshness unknown (unparseable validity time)" };
  }
  if (expMs <= nowMs) {
    return { state: "stale", label: "Stale (validity window elapsed)" };
  }
  return { state: "fresh", label: "Within validity window" };
}

export function extractRainfallTimeSeries(
  sources: SourcesStatus | null,
): { points: Array<{ label: string; mm: number; source: string }>; reason: string } {
  if (!sources) {
    return { points: [], reason: "Weather sources not loaded yet." };
  }
  const points: Array<{ label: string; mm: number; source: string }> = [];
  let sawTempOnly = false;
  for (const [name, prov] of Object.entries(sources.providers)) {
    if (!prov.payload) continue;
    const rawSeries =
      (Array.isArray(prov.payload.series) && prov.payload.series) ||
      (Array.isArray(prov.payload.rainfall_series) && prov.payload.rainfall_series) ||
      (Array.isArray(prov.payload.hourly) && prov.payload.hourly) ||
      null;
    if (rawSeries) {
      for (const entry of rawSeries) {
        if (!entry || typeof entry !== "object") continue;
        const rec = entry as Record<string, unknown>;
        const rain = rec.rainfall_mm ?? rec.rain_mm ?? rec.precipitation_mm;
        if (typeof rain === "number" && Number.isFinite(rain)) {
          points.push({
            label: String(rec.at || rec.time || rec.label || points.length + 1),
            mm: rain,
            source: name.toUpperCase(),
          });
        } else if (typeof rec.temperature_c === "number" || typeof rec.temp_c === "number") {
          sawTempOnly = true;
        }
      }
    } else if (
      (typeof prov.payload.temperature_c === "number" || typeof prov.payload.temp_c === "number") &&
      prov.payload.rainfall_mm == null &&
      prov.payload.rainfall_1h_mm == null &&
      prov.payload.precipitation_mm == null
    ) {
      sawTempOnly = true;
    }
  }
  if (points.length > 0) {
    return { points, reason: "" };
  }
  return {
    points: [],
    reason: sawTempOnly
      ? "Temperature-only observations present; rainfall time series unavailable (never substituted)."
      : "No multi-step rainfall time series supplied by weather providers.",
  };
}

export type TriageFilterOptions = {
  search: string;
  dangerOnly: boolean;
  unreviewedOnly: boolean;
  uncertainLocationOnly: boolean;
  keepUrgentDiscoverable: boolean;
  sortMode: "official" | "waiting_longest" | "urgent_first";
};

export function isUncertainLocation(item: Pick<TriageQueueItem, "location_mode" | "latitude" | "longitude" | "accuracy_m">): boolean {
  if (item.location_mode === "unknown") return true;
  if (!isValidWgs84Pair(item.longitude, item.latitude)) return true;
  return item.accuracy_m != null && item.accuracy_m > 250;
}

export function filterAndSortTriageItems(
  items: TriageQueueItem[],
  opts: TriageFilterOptions,
): TriageQueueItem[] {
  const q = opts.search.trim().toLowerCase();
  const indexed = items.map((item, idx) => ({ item, idx }));
  const filtered = indexed.filter(({ item }) => {
    const isUrgentUnreviewed = item.danger_reported && !item.confirmed_rescue_priority.reviewed_at;
    if (opts.keepUrgentDiscoverable && isUrgentUnreviewed && !q && !opts.dangerOnly && !opts.uncertainLocationOnly) {
      return true;
    }
    if (opts.dangerOnly && !item.danger_reported) return false;
    if (opts.unreviewedOnly && Boolean(item.confirmed_rescue_priority.reviewed_at)) {
      if (!(opts.keepUrgentDiscoverable && isUrgentUnreviewed)) return false;
    }
    if (opts.uncertainLocationOnly && !isUncertainLocation(item)) return false;
    if (q) {
      const hay = `${item.id} ${item.help_type} ${item.message} ${item.translated_text || ""} ${item.landmark || ""} ${item.status} ${item.confirmed_rescue_priority.label}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  if (opts.sortMode === "official") {
    return filtered.sort((a, b) => a.idx - b.idx).map((x) => x.item);
  }
  if (opts.sortMode === "waiting_longest") {
    return filtered
      .sort((a, b) => b.item.waiting_seconds - a.item.waiting_seconds || a.idx - b.idx)
      .map((x) => x.item);
  }
  return filtered
    .sort((a, b) => {
      const aScore = a.item.danger_reported ? 1 : 0;
      const bScore = b.item.danger_reported ? 1 : 0;
      return bScore - aScore || b.item.waiting_seconds - a.item.waiting_seconds || a.idx - b.idx;
    })
    .map((x) => x.item);
}

export function buildDuplicateComparison(
  primary: TriageQueueItem | CitizenReportItem,
  candidate: TriageQueueItem | CitizenReportItem | undefined,
  suggestion: DuplicateSuggestion,
): {
  candidateId: string;
  candidateMessage: string;
  differences: string[];
  distanceLabel: string;
  timeDeltaLabel: string;
  reason: string;
} {
  const differences: string[] = [];
  if (!candidate) {
    differences.push("Original duplicate text not included in this incident slice");
  } else {
    if (candidate.help_type !== primary.help_type) {
      differences.push(`Need differs: ${primary.help_type} vs ${candidate.help_type}`);
    }
    if ((candidate.landmark || "") !== (primary.landmark || "")) {
      differences.push(`Landmark differs: "${primary.landmark || "None"}" vs "${candidate.landmark || "None"}"`);
    }
    if ((candidate.headcount ?? null) !== (primary.headcount ?? null)) {
      differences.push(`Headcount differs: ${primary.headcount ?? "Unknown"} vs ${candidate.headcount ?? "Unknown"}`);
    }
    if (candidate.danger_reported !== primary.danger_reported) {
      differences.push(`Danger flag differs: ${primary.danger_reported ? "Danger reported" : "Unchecked"} vs ${candidate.danger_reported ? "Danger reported" : "Unchecked"}`);
    }
    if (differences.length === 0) {
      differences.push("Text and metadata match closely, but separate receipt timestamps remain independent");
    }
  }
  return {
    candidateId: suggestion.report_id,
    candidateMessage: candidate?.message || "(Full candidate message outside current report slice)",
    differences,
    distanceLabel: suggestion.distance_m != null ? `${Math.round(suggestion.distance_m)} m apart` : "Distance unknown (missing coordinates)",
    timeDeltaLabel: `${suggestion.hours_apart}h apart`,
    reason: suggestion.reason,
  };
}

export function summarizeRiskExposure(asmt: AssessmentRecord | null | undefined): {
  hasGeometryGrid: boolean;
  observedKm2: number | null;
  coveragePct: number | null;
  excludedKm2: number | null;
  candidateFloodKm2: number | null;
  exposedAssetsCount: number;
  confirmedDamagedCount: number;
} {
  if (!asmt) {
    return {
      hasGeometryGrid: false,
      observedKm2: null,
      coveragePct: null,
      excludedKm2: null,
      candidateFloodKm2: null,
      exposedAssetsCount: 0,
      confirmedDamagedCount: 0,
    };
  }
  return {
    hasGeometryGrid: (asmt.covered_km2 ?? 0) > 0,
    observedKm2: asmt.covered_km2 ?? null,
    coveragePct: asmt.coverage_pct ?? null,
    excludedKm2: asmt.unknown_km2 ?? null,
    candidateFloodKm2: asmt.new_water_km2 ?? null,
    exposedAssetsCount: asmt.questions?.q3_exposure?.exposed_assets_count ?? 0,
    confirmedDamagedCount: asmt.questions?.q4_damage?.confirmed_damaged_assets_count ?? 0,
  };
}

export function describeOverlookedExplanation(params: {
  state?: string;
  reportingState?: string;
  commsState?: string;
  evacuationState?: string;
  sosCount: number | null;
  feedConnected: boolean;
  feedCapped?: boolean;
}): {
  coverageBadge: string;
  explanation: string;
} {
  const { state, reportingState, commsState, evacuationState, sosCount, feedConnected, feedCapped } = params;
  if (!feedConnected || reportingState === "unavailable" || reportingState === "failed" || reportingState === "stale" || state === "reporting_unavailable") {
    return {
      coverageBadge: "Reporting coverage unknown",
      explanation: `Reporting feed or local communications (${commsState || reportingState || "unavailable"}) cannot verify absence of distress calls. Never treat missing data as zero people needing help.`,
    };
  }
  if (evacuationState === "complete" || evacuationState === "partial" || state === "evacuation_recorded") {
    return {
      coverageBadge: "Evacuation record present",
      explanation: `Authorized field or evacuation record shows ${evacuationState || "recorded"} evacuation. Verify remaining residents separately before clearing.`,
    };
  }
  if (feedCapped && (sosCount === 0 || sosCount === null)) {
    return {
      coverageBadge: "No matching reports in this view",
      explanation: "The loaded report slice is capped and shows no matching reports for this area; verify full reporting feed before assuming zero SOS.",
    };
  }
  if (sosCount === 0) {
    return {
      coverageBadge: "Healthy feed · Zero SOS matched",
      explanation: "Reporting feed is healthy within the observation window with zero matched SOS reports despite flood/exposure evidence. Dispatch welfare/contact verification without inferring casualty counts.",
    };
  }
  return {
    coverageBadge: `${sosCount ?? 0} SOS report(s) matched`,
    explanation: "Active assistance requests exist inside this community footprint.",
  };
}
