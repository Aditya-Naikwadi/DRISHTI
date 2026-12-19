import type { Area, IncidentState, MapManifest, Role, RouteVersion } from "./client";

export type ConnectionHealth = "connected" | "reconnecting" | "offline" | "unavailable";

export const ALL_GIS_LAYER_NAMES = [
  "grid",
  "roads",
  "warnings",
  "stations",
  "routes",
  "operations",
  "assets",
  "hazards_candidate",
  "hazards_verified",
  "inspections",
] as const;

export type GisLayerName = (typeof ALL_GIS_LAYER_NAMES)[number];

export type OutboxStreamEvent = {
  id: number;
  event_uid?: string;
  event_type: string;
  scope_type: string;
  scope_id: string | null;
  entity_type: string;
  entity_id: string;
  entity_version?: number;
  created_at?: string;
  payload?: Record<string, unknown>;
};

export function makeScopeKey(params: {
  userId?: string;
  role: Role;
  desk: Exclude<Area, "citizen">;
  incidentId: string;
  mode: "live" | "exercise" | "replay";
}): string {
  return `${params.userId || "anon"}:${params.role}:${params.desk}:${params.incidentId || "_none_"}:${params.mode}`;
}

export function eventAppliesToScope(evt: OutboxStreamEvent, activeIncidentId: string): boolean {
  if (!activeIncidentId) {
    return evt.scope_type === "global" || evt.event_type.startsWith("incident.");
  }
  if (evt.scope_type === "global") return true;
  if (evt.scope_type === "incident" && evt.scope_id) {
    return evt.scope_id === activeIncidentId;
  }
  return true;
}

export function isRouteInvalidationEvent(evt: OutboxStreamEvent): boolean {
  const t = evt.event_type.toLowerCase();
  return (
    t === "route.invalidated" ||
    t === "road.closed" ||
    t === "road.flooded" ||
    t === "road.obstructed" ||
    t === "road_observation.recorded" ||
    t === "inspection.verified" ||
    t === "mission.reassess"
  );
}

export function layersAffectedByEvent(evt: OutboxStreamEvent): GisLayerName[] {
  const t = evt.event_type.toLowerCase();
  const ent = (evt.entity_type || "").toLowerCase();
  if (t.includes("water_analysis") || ent === "water_analysis") {
    return ["grid"];
  }
  if (t.includes("road") || ent === "road_edge" || ent === "road_observation") {
    return ["roads", "routes", "operations"];
  }
  if (t.includes("route") || ent === "route_version") {
    return ["routes", "operations", "roads"];
  }
  if (t.includes("hazard") || t.includes("assessment") || ent === "hazard_feature" || ent === "assessment") {
    return ["hazards_candidate", "hazards_verified", "assets", "inspections"];
  }
  if (t.includes("inspection") || t.includes("asset") || ent === "field_inspection" || ent === "asset") {
    return ["assets", "inspections", "routes", "roads"];
  }
  if (t.includes("weather") || t.includes("source") || ent === "source_observation") {
    return ["warnings", "stations"];
  }
  if (
    t.includes("mission") ||
    t.includes("assignment") ||
    t.includes("team") ||
    t.includes("report") ||
    t.includes("depot") ||
    t.includes("reservation") ||
    t.includes("shipment")
  ) {
    return ["operations", "routes"];
  }
  return [...ALL_GIS_LAYER_NAMES];
}

export function diffManifestChangedLayers(
  prev: MapManifest | null,
  next: MapManifest,
): GisLayerName[] {
  if (!prev) return [...ALL_GIS_LAYER_NAMES];
  const changed = new Set<GisLayerName>();

  if (prev.analysis?.id !== next.analysis?.id || prev.analysis?.completed_at !== next.analysis?.completed_at) {
    changed.add("grid");
  }
  if (
    prev.assessment?.id !== next.assessment?.id ||
    prev.assessment?.revision !== next.assessment?.revision
  ) {
    changed.add("assets");
    changed.add("hazards_candidate");
    changed.add("hazards_verified");
    changed.add("inspections");
  }
  if (
    prev.weather_observed_at !== next.weather_observed_at ||
    prev.weather_fetched_at !== next.weather_fetched_at ||
    prev.forecast_issued_at !== next.forecast_issued_at
  ) {
    changed.add("warnings");
    changed.add("stations");
  }

  const prevAttn = prev.attention_now || [];
  const nextAttn = next.attention_now || [];
  const attnChanged = JSON.stringify(prevAttn) !== JSON.stringify(nextAttn);
  if (attnChanged) {
    const allKinds = [...prevAttn, ...nextAttn].map((a) => a.kind);
    if (allKinds.some((k) => k === "blocked_road" || k === "verification_check")) {
      changed.add("roads");
      changed.add("routes");
      changed.add("operations");
    }
    if (allKinds.some((k) => k === "urgent_report")) {
      changed.add("operations");
    }
    if (allKinds.some((k) => k === "new_water")) {
      changed.add("grid");
    }
  }

  // If manifest ETag changed cleanly due to cursor advance without matching the rules above,
  // refresh lightweight operational/routing layers rather than unconditionally fetching grids.
  if (changed.size === 0 && prev.etag !== next.etag) {
    changed.add("roads");
    changed.add("routes");
    changed.add("operations");
  }
  return Array.from(changed);
}

export function detectInvalidatedRoutes(
  prevRoutes: RouteVersion[],
  nextRoutes: RouteVersion[],
): RouteVersion[] {
  const prevValid = new Map<string, RouteVersion>();
  for (const r of prevRoutes) {
    if (r.status === "valid") prevValid.set(r.id, r);
  }
  const withdrawn: RouteVersion[] = [];
  for (const nr of nextRoutes) {
    const old = prevValid.get(nr.id);
    if (old && nr.status !== "valid") {
      withdrawn.push(nr);
    }
  }
  return withdrawn;
}

export function applyOptimisticRouteWithdrawal(
  prevState: IncidentState | null,
  prevRouteLayer: GeoJSON.FeatureCollection | undefined,
  evt: OutboxStreamEvent,
): {
  nextState: IncidentState | null;
  nextRouteLayer: GeoJSON.FeatureCollection | undefined;
  withdrawnIds: string[];
  reason: string | null;
} {
  if (!isRouteInvalidationEvent(evt) || !prevState) {
    return { nextState: prevState, nextRouteLayer: prevRouteLayer, withdrawnIds: [], reason: null };
  }

  const p = evt.payload || {};
  const explicitRouteIds = new Set<string>(
    Array.isArray(p.invalidated_route_ids) ? p.invalidated_route_ids.map(String) : [],
  );
  if (evt.entity_type === "route_version" && evt.entity_id) {
    explicitRouteIds.add(evt.entity_id);
  }
  const closedEdgeId =
    typeof p.edge_id === "string"
      ? p.edge_id
      : evt.entity_type === "road_edge"
        ? evt.entity_id
        : "";

  const withdrawnIds: string[] = [];
  const nextRoutes = prevState.routes.map((rv) => {
    if (rv.status !== "valid") return rv;
    let affected = explicitRouteIds.has(rv.id);
    if (!affected && closedEdgeId) {
      try {
        const edges = JSON.parse(rv.edge_ids_json || "[]") as unknown[];
        if (edges.map(String).includes(closedEdgeId)) affected = true;
      } catch {
        // ignore invalid json
      }
    }
    if (!affected && (evt.event_type === "road.closed" || evt.event_type === "inspection.verified") && !closedEdgeId && explicitRouteIds.size === 0) {
      return rv;
    }
    if (!affected) return rv;
    withdrawnIds.push(rv.id);
    return {
      ...rv,
      status: "invalidated",
      invalidated_reason: String(p.reason || evt.event_type || "Route invalidated by field evidence"),
    };
  });

  if (withdrawnIds.length === 0) {
    return { nextState: prevState, nextRouteLayer: prevRouteLayer, withdrawnIds: [], reason: null };
  }

  const withdrawnSet = new Set(withdrawnIds);
  const nextAssignments = prevState.assignments.map((a) =>
    a.route_version_id && withdrawnSet.has(a.route_version_id) && a.status !== "completed"
      ? { ...a, status: "held", notes: "Held pending route revalidation" }
      : a,
  );

  const nextRouteLayer = prevRouteLayer
    ? {
        ...prevRouteLayer,
        features: prevRouteLayer.features.filter((f) => {
          const fid = String(f.id ?? f.properties?.id ?? "");
          return !withdrawnSet.has(fid);
        }),
      }
    : prevRouteLayer;

  return {
    nextState: {
      ...prevState,
      routes: nextRoutes,
      assignments: nextAssignments,
    },
    nextRouteLayer,
    withdrawnIds,
    reason: String(p.reason || "Route withdrawn due to new road/field update; revalidating assignments and reservations."),
  };
}

export function computeBackoffDelayMs(attempt: number, baseMs = 5000, retryAfterMs?: number): number {
  const exp = Math.min(60000, baseMs * Math.pow(2, Math.max(0, Math.min(attempt, 4))));
  if (retryAfterMs && Number.isFinite(retryAfterMs) && retryAfterMs > exp) {
    return Math.min(120000, retryAfterMs);
  }
  return exp;
}

export class CoalescedRevisionTracker {
  private highestEventId = 0;
  private scopeCursors = new Map<string, number>();

  resetAll(): void {
    this.highestEventId = 0;
    this.scopeCursors.clear();
  }

  acceptStreamEvents(events: OutboxStreamEvent[], activeIncidentId: string): {
    accepted: OutboxStreamEvent[];
    maxEventId: number;
    hasNewRevision: boolean;
    affectedLayers: GisLayerName[];
    routeInvalidation: OutboxStreamEvent | null;
  } {
    let maxEventId = this.highestEventId;
    const accepted: OutboxStreamEvent[] = [];
    const layerSet = new Set<GisLayerName>();
    let routeInvalidation: OutboxStreamEvent | null = null;

    for (const evt of events) {
      if (typeof evt.id !== "number" || evt.id <= this.highestEventId) {
        continue; // duplicate or older outbox revision ignored
      }
      if (evt.id > maxEventId) maxEventId = evt.id;
      if (!eventAppliesToScope(evt, activeIncidentId)) continue;
      accepted.push(evt);
      for (const l of layersAffectedByEvent(evt)) layerSet.add(l);
      if (isRouteInvalidationEvent(evt)) routeInvalidation = evt;
    }

    if (maxEventId > this.highestEventId) {
      this.highestEventId = maxEventId;
    }

    return {
      accepted,
      maxEventId: this.highestEventId,
      hasNewRevision: accepted.length > 0,
      affectedLayers: Array.from(layerSet),
      routeInvalidation,
    };
  }

  shouldAcceptSnapshot(scopeKey: string, cursor: number): boolean {
    const prev = this.scopeCursors.get(scopeKey) ?? -1;
    if (cursor < prev) return false;
    this.scopeCursors.set(scopeKey, cursor);
    return true;
  }

  getCursor(): number {
    return this.highestEventId;
  }

  bumpCursor(nextCursor: number): void {
    if (nextCursor > this.highestEventId) {
      this.highestEventId = nextCursor;
    }
  }
}
