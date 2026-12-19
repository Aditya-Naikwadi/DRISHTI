import type { CitizenGeoCache, PublicAlertFeed, PublicAlertRecord, PublicSiteRecord } from "../client";
import type { LayerId } from "../map/layerRegistry";
import { toGeoJsonPoint } from "./citizenLogic";

export const NDMA_SACHET_URL = "https://sachet.ndma.gov.in/";

export type AlertFilter = "current" | "updated" | "expired" | "cancelled";

export type GroupedAlertThread = {
  officialId: string;
  latest: PublicAlertRecord;
  effectiveStatus: AlertFilter;
  previousVersions: PublicAlertRecord[];
};

export type EvaluatedAlertFeed = {
  state: "ok" | "unavailable" | "disconnected";
  fetchedAt: string | null;
  coverageArea: string;
  reason: string;
  threads: GroupedAlertThread[];
  counts: Record<AlertFilter, number>;
};

export function classifyAlertStatus(alert: PublicAlertRecord, nowMs = Date.now()): AlertFilter {
  if (alert.status === "cancelled") return "cancelled";
  if (alert.status === "expired") return "expired";
  if (alert.expires_at) {
    const exp = Date.parse(alert.expires_at);
    if (!Number.isNaN(exp) && exp <= nowMs) return "expired";
  }
  if (alert.status === "updated") return "updated";
  return "current";
}

export function groupAlertsByOfficialId(
  alerts: PublicAlertRecord[],
  nowMs = Date.now(),
): { threads: GroupedAlertThread[]; counts: Record<AlertFilter, number> } {
  const byOfficial = new Map<string, PublicAlertRecord[]>();
  for (const al of alerts) {
    const key = al.official_id || al.id;
    const list = byOfficial.get(key) || [];
    list.push(al);
    byOfficial.set(key, list);
  }

  const threads: GroupedAlertThread[] = [];
  const counts: Record<AlertFilter, number> = {
    current: 0,
    updated: 0,
    expired: 0,
    cancelled: 0,
  };

  for (const [officialId, group] of byOfficial.entries()) {
    const sorted = [...group].sort((a, b) => {
      const vDiff = (b.version ?? 0) - (a.version ?? 0);
      if (vDiff !== 0) return vDiff;
      return b.issued_at.localeCompare(a.issued_at);
    });
    const latest = sorted[0];
    const effectiveStatus = classifyAlertStatus(latest, nowMs);
    counts[effectiveStatus] += 1;
    threads.push({
      officialId,
      latest,
      effectiveStatus,
      previousVersions: sorted.slice(1),
    });
  }

  threads.sort((a, b) => b.latest.issued_at.localeCompare(a.latest.issued_at));
  return { threads, counts };
}

export function evaluateAlertFeed(
  feed: PublicAlertFeed | null | undefined,
  online: boolean,
  nowMs = Date.now(),
): EvaluatedAlertFeed {
  if (!feed || feed.status === "unavailable") {
    return {
      state: "unavailable",
      fetchedAt: feed?.fetched_at || null,
      coverageArea: feed?.coverage_area || "Configured region",
      reason: feed?.reason || "In-app alerts unavailable (no authorized public CAP/SACHET alert connector active).",
      threads: [],
      counts: { current: 0, updated: 0, expired: 0, cancelled: 0 },
    };
  }

  const { threads, counts } = groupAlertsByOfficialId(feed.alerts || [], nowMs);
  if (feed.status === "error" || !online) {
    return {
      state: threads.length > 0 ? "disconnected" : "unavailable",
      fetchedAt: feed.fetched_at,
      coverageArea: feed.coverage_area || "Configured region",
      reason: feed.reason || (online ? "Alert feed request failed." : "Offline: showing cached alerts only if fetched earlier."),
      threads,
      counts,
    };
  }

  return {
    state: "ok",
    fetchedAt: feed.fetched_at,
    coverageArea: feed.coverage_area || "Configured region",
    reason: "",
    threads,
    counts,
  };
}

export function isVerifiedActiveShelter(site: PublicSiteRecord): boolean {
  if (site.site_type !== "shelter") return false;
  if (site.receiving_authorized !== true) return false;
  if (site.status && ["closed", "unverified", "suspended", "full"].includes(site.status.toLowerCase())) {
    return false;
  }
  return true;
}

export type NormalizedDirectoryEntry = {
  id: string;
  incidentId: string;
  name: string;
  facilityType: string;
  verifiedShelter: boolean;
  statusLabel: string;
  address: string;
  landmark: string;
  services: string[];
  accessibility: string[];
  capacity: number | null;
  availablePlaces: number | null;
  verifiedAt: string | null;
  publicContact: string | null;
  contactSource: string | null;
  latitude: number | null;
  longitude: number | null;
  straightLineKm: number | null;
  travelRouteEligible: boolean;
  eligibleDistanceM: number | null;
  eligibleRouteGeoJson: GeoJSON.Geometry | null;
  accessLabel: string;
};

export function haversineKm(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const R = 6371;
  const toRad = (deg: number) => (deg * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLon = toRad(lon2 - lon1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) ** 2;
  const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
  return Number((R * c).toFixed(2));
}

export function normalizeDirectoryEntries(
  geoCache: CitizenGeoCache | null,
  referenceCoords?: { lat: number; lon: number } | null,
): NormalizedDirectoryEntry[] {
  if (!geoCache) return [];
  const entries: NormalizedDirectoryEntry[] = [];

  for (const s of geoCache.sites || []) {
    const verified = isVerifiedActiveShelter(s);
    const straight =
      referenceCoords && Number.isFinite(s.latitude) && Number.isFinite(s.longitude)
        ? haversineKm(referenceCoords.lat, referenceCoords.lon, s.latitude, s.longitude)
        : null;
    const eligible = Boolean(verified && s.travel_route_eligible && s.eligible_distance_m != null);

    entries.push({
      id: s.id,
      incidentId: s.incident_id,
      name: s.name,
      facilityType: s.site_type,
      verifiedShelter: verified,
      statusLabel: verified
        ? "Verified active shelter"
        : `Unverified / ${s.site_type} reference point only`,
      address: s.address || "Address not provided by public feed",
      landmark: s.landmark || "No separate landmark provided",
      services: Array.isArray(s.services) ? s.services : [],
      accessibility: Array.isArray(s.accessibility) ? s.accessibility : [],
      capacity: typeof s.capacity === "number" ? s.capacity : null,
      availablePlaces: typeof s.available_places === "number" ? s.available_places : null,
      verifiedAt: s.verified_at || geoCache.cached_at || null,
      publicContact: s.public_contact || null,
      contactSource: s.contact_source || null,
      latitude: Number.isFinite(s.latitude) ? s.latitude : null,
      longitude: Number.isFinite(s.longitude) ? s.longitude : null,
      straightLineKm: straight,
      travelRouteEligible: eligible,
      eligibleDistanceM: eligible ? (s.eligible_distance_m ?? null) : null,
      eligibleRouteGeoJson: eligible ? (s.eligible_route_geojson ?? null) : null,
      accessLabel: eligible
        ? `Eligible route verified (${Math.round(s.eligible_distance_m || 0)} m)`
        : "Access not verified",
    });
  }

  for (const c of geoCache.communities || []) {
    const straight =
      referenceCoords && Number.isFinite(c.centroid_lat) && Number.isFinite(c.centroid_lon)
        ? haversineKm(referenceCoords.lat, referenceCoords.lon, c.centroid_lat, c.centroid_lon)
        : null;
    entries.push({
      id: `landmark_${c.community_id}`,
      incidentId: c.incident_id,
      name: c.name,
      facilityType: "unverified_landmark",
      verifiedShelter: false,
      statusLabel: "Reference landmark only (NOT an active shelter)",
      address: "Settlement centroid only",
      landmark: c.name,
      services: [],
      accessibility: [],
      capacity: null,
      availablePlaces: null,
      verifiedAt: null,
      publicContact: null,
      contactSource: null,
      latitude: Number.isFinite(c.centroid_lat) ? c.centroid_lat : null,
      longitude: Number.isFinite(c.centroid_lon) ? c.centroid_lon : null,
      straightLineKm: straight,
      travelRouteEligible: false,
      eligibleDistanceM: null,
      eligibleRouteGeoJson: null,
      accessLabel: "Access not verified",
    });
  }

  // Only verified eligible travel entries rank ahead when supplied; otherwise keep verified shelters before landmarks, alphabetical
  entries.sort((a, b) => {
    if (a.travelRouteEligible && b.travelRouteEligible) {
      return (a.eligibleDistanceM ?? Infinity) - (b.eligibleDistanceM ?? Infinity);
    }
    if (a.travelRouteEligible !== b.travelRouteEligible) return a.travelRouteEligible ? -1 : 1;
    if (a.verifiedShelter !== b.verifiedShelter) return a.verifiedShelter ? -1 : 1;
    return a.name.localeCompare(b.name);
  });

  return entries;
}

export function filterDirectoryEntries(
  entries: NormalizedDirectoryEntry[],
  filters: {
    query?: string;
    facilityType?: string;
    accessibility?: string;
    service?: string;
    verifiedOnly?: boolean;
  },
): NormalizedDirectoryEntry[] {
  const q = (filters.query || "").trim().toLowerCase();
  return entries.filter((e) => {
    if (filters.verifiedOnly && !e.verifiedShelter) return false;
    if (filters.facilityType && filters.facilityType !== "all" && e.facilityType !== filters.facilityType) return false;
    if (filters.accessibility && !e.accessibility.some((a) => a.toLowerCase().includes(filters.accessibility!.toLowerCase()))) {
      return false;
    }
    if (filters.service && !e.services.some((s) => s.toLowerCase().includes(filters.service!.toLowerCase()))) {
      return false;
    }
    if (
      q &&
      !e.name.toLowerCase().includes(q) &&
      !e.landmark.toLowerCase().includes(q) &&
      !e.address.toLowerCase().includes(q)
    ) {
      return false;
    }
    return true;
  });
}

export function buildPublicMapLayers(
  geoCache: CitizenGeoCache | null,
  evaluatedAlerts: EvaluatedAlertFeed,
): {
  extraLayers: Partial<Record<LayerId, GeoJSON.FeatureCollection>>;
  hasHazardLayer: boolean;
} {
  const facilityFeatures: GeoJSON.Feature[] = [];
  for (const s of geoCache?.sites || []) {
    if (!Number.isFinite(s.latitude) || !Number.isFinite(s.longitude)) continue;
    const verified = isVerifiedActiveShelter(s);
    facilityFeatures.push({
      type: "Feature",
      id: s.id,
      geometry: { type: "Point", coordinates: toGeoJsonPoint(s.latitude, s.longitude) },
      properties: {
        id: s.id,
        name: s.name,
        kind: s.site_type,
        receiving_authorized: verified,
        status: verified ? "Verified active shelter" : `Reference facility (${s.site_type})`,
        observed_at: s.verified_at || geoCache?.cached_at || null,
        source: "Public geo-cache directory",
        limitations: "Facility status does not imply approach road safety.",
        next_action: verified ? "Inspect shelter details and public services" : "Unverified point only — not an active shelter",
      },
    });
  }

  const advisoryFeatures: GeoJSON.Feature[] = [];
  for (const th of evaluatedAlerts.threads) {
    if ((th.effectiveStatus === "current" || th.effectiveStatus === "updated") && th.latest.boundary_geojson) {
      advisoryFeatures.push({
        type: "Feature",
        id: th.latest.id,
        geometry: th.latest.boundary_geojson,
        properties: {
          id: th.latest.id,
          name: `${th.latest.hazard_type}: ${th.latest.affected_area}`,
          status: th.latest.severity_words || th.latest.severity,
          observed_at: th.latest.issued_at,
          valid_until: th.latest.expires_at,
          source: th.latest.issuer,
          limitations: th.latest.boundary_scope === "district" ? "District-scale warning boundary only" : "Public advisory boundary",
          next_action: "Open Official alerts for full instructions",
        },
      });
    }
  }

  return {
    extraLayers: {
      public_facilities: { type: "FeatureCollection", features: facilityFeatures },
      public_advisories: { type: "FeatureCollection", features: advisoryFeatures },
      public_closures: { type: "FeatureCollection", features: [] },
    },
    hasHazardLayer: advisoryFeatures.length > 0,
  };
}
