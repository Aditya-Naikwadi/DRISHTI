export type Area = "citizen" | "command" | "rescue" | "resources";
export type Role = "admin" | "command" | "rescue" | "resources";

export type EvidenceClass =
  | "reported"
  | "measured"
  | "derived"
  | "model_estimate"
  | "proposed"
  | "human_confirmed";

export type SourceRef = {
  id: string;
  revision: number;
  observedAt: string | null;
  receivedAt: string;
  expiresAt: string | null;
};

export type Finding<T> = {
  value: T | null;
  unit: string | null;
  evidenceClass: EvidenceClass;
  sources: SourceRef[];
  methodVersion: string;
  reasons: string[];
  missing: string[];
};

export type Decision<T> = {
  id: string;
  incidentId: string;
  revision: number;
  computedAt: string;
  state: "pending_review" | "approved" | "held" | "superseded" | "unavailable";
  findings: T;
  policyVersion: string | null;
  validUntil: string | null;
  approvalId: string | null;
};

export const urls: Record<Area, string> = {
  citizen: "Citizen",
  command: "Command",
  rescue: "Rescue",
  resources: "Resources",
};

export function formatIST(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return (
    d.toLocaleString("en-IN", {
      timeZone: "Asia/Kolkata",
      dateStyle: "short",
      timeStyle: "medium",
    }) + " IST"
  );
}

export type AssessmentRecord = {
  id: string;
  incident_id: string;
  revision: number;
  method: string;
  method_version: string;
  status: string;
  classification: string;
  time_start: string;
  time_end: string;
  area_bbox: number[];
  computed_at: string | null;
  covered_km2: number;
  unknown_km2: number;
  new_water_km2: number | null;
  persistent_water_km2: number;
  coverage_pct: number;
  new_water_pct_of_valid: number | null;
  input_ids: Record<string, string[]>;
  input_versions: Record<string, number>;
  missing_inputs: string[];
  conflicts: string[];
  reasons: string[];
  policy_id?: string | null;
  policy_flags: Array<{ code: string; label: string; action: string; evidence_ids: string[] }>;
  reviewer_history: Array<{ actor_user_id: string; actor_role: string; action: string; at: string; revision: number }>;
  questions: {
    q1_hazards: {
      observed_and_reported_count: number;
      active_warning_count: number;
      expired_warning_count: number;
      later_warnings_outside_window: number;
      hazards: Array<Record<string, unknown>>;
    };
    q2_inundation: {
      covered_km2: number;
      unknown_km2: number;
      new_water_km2: number | null;
      persistent_water_km2: number;
      coverage_pct: number;
      new_water_pct_of_valid: number | null;
      method: string;
      classification: string;
      note: string;
    };
    q3_exposure: {
      exposed_buildings_count: number;
      exposed_critical_facilities_count: number;
      exposed_assets_count: number;
      exposed_road_centerline_km: number;
      exposed_routes_count: number;
      exposed_reports_count: number;
      low_report_verification_checks: Array<{ reason: string; recommended_action: string }>;
      population_exposure_estimate?: { total_estimated_people: number; disclosure: string } | null;
    };
    q4_damage: {
      exposed_assets_count: number;
      inspected_assets_count: number;
      confirmed_damaged_assets_count: number;
      inspected_no_damage_count: number;
      reported_unverified_damage_count: number;
      disputed_assets_count: number;
      uninspected_exposed_count: number;
      verified_damaged_road_km: number;
      service_interruption_count: number;
      inspection_coverage_pct: number | null;
      contradictions: Array<{ asset_id: string; asset_name: string; conditions: string[]; note: string }>;
    };
    risk_policy: {
      rating_status: string;
      policy_version?: string | null;
      fired_rules: Array<{ code: string; label: string; action: string; evidence_ids: string[] }>;
      note: string;
    };
  };
  version: number;
};

export type MapManifest = {
  etag: string;
  manifest_poll_ms: number;
  server_time: string;
  cursor: number;
  analysis: {
    status: string;
    id: string | null;
    model_version?: string;
    is_experimental?: boolean;
    label?: string;
    captured_at?: string | null;
    completed_at?: string | null;
    new_water_km2?: number;
    persistent_water_km2?: number;
    excluded_km2?: number;
    mask_tile_url?: string;
    backscatter_tile_url?: string;
  };
  assessment?: AssessmentRecord | null;
  pending_job?: { id: string; tile_key: string; queued_at: string; started_at?: string | null } | null;
  weather_observed_at?: string | null;
  weather_fetched_at?: string | null;
  forecast_issued_at?: string | null;
  bins: Array<{ min: number; max: number; color: string; label: string }>;
  layers: Record<string, string>;
  attention_now: Array<{
    kind: string;
    label: string;
    detail: string;
    observed_at: string;
    age_seconds: number | null;
    reason: string;
  }>;
};

export type InspectPayload = {
  target: "grid_cell" | "road_edge" | "asset" | "hazard_feature";
  cell?: {
    id: string;
    cell_size_m: number;
    valid_area_m2: number;
    new_water_area_m2: number;
    coverage_ratio: number;
    new_water_share: number | null;
    bin_label: string;
    has_persistent_water: boolean;
    confidence_flag: string;
  };
  analysis?: {
    id: string;
    model_version: string;
    is_experimental: boolean;
    captured_at: string;
    completed_at: string;
    uncertainty: Record<string, number>;
  };
  edge?: {
    id: string;
    name?: string | null;
    highway_type: string;
    oneway: boolean;
    is_bridge: boolean;
    length_m: number;
    risk_band?: number | null;
  };
  asset?: {
    id: string;
    external_asset_id: string;
    asset_type: string;
    name: string;
    occupancy_status: string;
    criticality: string;
    source_id: string;
  };
  inspections?: Array<{
    id: string;
    observed_condition: string;
    damage_type: string;
    verification_status: string;
    service_interruption: string;
    observed_at: string;
    evidence_notes: string;
    version: number;
  }>;
  hazard?: {
    id: string;
    hazard_type: string;
    source_type: string;
    classification: string;
    review_status: string;
    method: string;
    observed_at: string;
    version: number;
  };
  observations?: Array<{ id: string; status: string; confidence: string; observed_at: string; notes?: string | null }>;
  affected_active_routes?: Array<{ route_version_id: string; mission_id: string; version_num: number }>;
  decision_rule?: string;
  note?: string;
};

export type ReplayDataset = {
  id: string;
  title: string;
  hazard_type: string;
  description: string;
  frames: Array<{
    captured_at: string;
    label: string;
    new_water_km2?: number;
    summary: string;
    geojson?: GeoJSON.FeatureCollection;
  }>;
};

export async function fetchManifest(
  incidentId: string,
  prevEtag: string,
  signal?: AbortSignal,
): Promise<{ unchanged: boolean; manifest?: MapManifest }> {
  const headers: Record<string, string> = {};
  if (memToken) headers.Authorization = `Bearer ${memToken}`;
  if (prevEtag) headers["If-None-Match"] = prevEtag;
  const resp = await fetch(`/api/map/manifest?incident_id=${encodeURIComponent(incidentId)}`, {
    cache: "no-store",
    credentials: "same-origin",
    headers,
    signal,
  });
  if (resp.status === 304) return { unchanged: true };
  if (!resp.ok) throw new Error(`Manifest check failed (${resp.status})`);
  const manifest = (await resp.json()) as MapManifest;
  return { unchanged: false, manifest };
}

export type Health = {
  mode: string;
  notice: string;
  database: string;
  database_error?: string | null;
  model: { status: string; version?: string | null; evaluated?: boolean; metrics?: Record<string, unknown> | null };
  map_viewport: { lat: number; lon: number; zoom: number };
};

export type AuthUser = {
  id: string;
  username: string;
  display_name: string;
  role: Role;
  csrf_token?: string;
};

export type Incident = {
  id: string;
  title: string;
  status: string;
  severity: string;
  area_name: string;
  center_lat?: number | null;
  center_lon?: number | null;
  version: number;
};

export type DuplicateSuggestion = {
  report_id: string;
  distance_m?: number | null;
  hours_apart: number;
  text_similarity: number;
  reason: string;
};

export type CitizenReportItem = {
  id: string;
  incident_id?: string | null;
  help_type: string;
  message: string;
  headcount?: number | null;
  danger_reported: boolean;
  contact_pref?: string | null;
  location_mode: string;
  landmark?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  accuracy_m?: number | null;
  observed_at?: string | null;
  status: string;
  ai_label?: string | null;
  ai_confidence?: number | null;
  ai_reason?: string | null;
  ai_model_version?: string | null;
  human_label?: string | null;
  review_rationale?: string | null;
  received_at: string;
  version: number;
  duplicate_suggestions?: DuplicateSuggestion[];
};

export type Mission = {
  id: string;
  incident_id: string;
  title: string;
  location_name: string;
  urgency: string;
  verified_headcount?: number | null;
  reported_headcount?: number | null;
  required_vehicle: string;
  latitude?: number | null;
  longitude?: number | null;
  status: string;
  active_route_id?: string | null;
  rationale?: string | null;
  created_at: string;
  version: number;
};

export type MissionRequirement = {
  id: string;
  mission_id: string;
  check_key: string;
  check_type: string;
  description: string;
  edge_id?: string | null;
  status: string;
  requested_from_team_id?: string | null;
  notes?: string | null;
  version: number;
};

export type VerificationCheck = {
  check_key: string;
  check_type: string;
  description: string;
  requirement_ids: string[];
  highest_urgency: string;
  newly_eligible_count: number;
  affected_mission_count: number;
  oldest_pending_at: string;
  remaining_blockers_by_mission: Record<string, string[]>;
  label: string;
};

export type VerificationQueue = {
  question: string;
  ordering_explanation: string;
  conditional_preview: boolean;
  cannot_authorize_dispatch: boolean;
  checks: VerificationCheck[];
};

export type Team = {
  id: string;
  name: string;
  role_type: string;
  vehicle_type: string;
  capacity: number;
  status: string;
  user_id?: string | null;
  last_lat?: number | null;
  last_lon?: number | null;
  last_accuracy_m?: number | null;
  last_fix_at?: string | null;
  sharing_consent: boolean;
};

export type Assignment = {
  id: string;
  mission_id: string;
  team_id: string;
  status: string;
  route_version_id?: string | null;
  assigned_at: string;
  acknowledged_at?: string | null;
  completed_at?: string | null;
  notes?: string | null;
  version: number;
};

export type RouteVersion = {
  id: string;
  mission_id: string;
  version_num: number;
  status: string;
  edge_ids_json: string;
  geometry_geojson: string;
  distance_m: number;
  estimated_minutes?: number | null;
  weight_source?: string | null;
  safety_note: string;
  invalidated_reason?: string | null;
};

export type InventoryItem = {
  id: string;
  depot_id: string;
  depot_name: string;
  item_name: string;
  unit: string;
  quantity: number | null;
  reserved_qty: number;
  issued_qty: number;
  expiry_date?: string | null;
  handling_req?: string | null;
  counted_at?: string | null;
};

export type ResourceRequest = {
  id: string;
  site_name: string;
  item_name: string;
  unit: string;
  requested_qty: number | null;
  urgency: string;
  status: string;
  required_edge_id?: string | null;
};

export type Reservation = {
  id: string;
  request_id: string;
  inventory_id: string;
  quantity: number;
  status: string;
  route_version_id?: string | null;
  reserved_at: string;
  version: number;
};

export type TriageQueueItem = {
  id: string;
  incident_id?: string | null;
  help_type: string;
  additional_needs: string[];
  message: string;
  translated_text?: string | null;
  translation_source?: string | null;
  source_language: string;
  submission_channel: string;
  accessibility_support?: string | null;
  headcount?: number | null;
  danger_reported: boolean;
  location_mode: string;
  landmark?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  accuracy_m?: number | null;
  onset_at?: string | null;
  status: string;
  received_at: string;
  waiting_started_at: string;
  waiting_seconds: number;
  acknowledged_at?: string | null;
  reopened_count: number;
  is_overdue: boolean;
  overdue_status: string;
  ai_label?: string | null;
  ai_confidence?: number | null;
  version: number;
  queue_reason: string;
  group?: { group_id: string; title: string; member_count: number; earliest_credible_at: string; strongest_danger_reported: boolean } | null;
  duplicate_suggestions?: DuplicateSuggestion[];
  attention_required: { flag: boolean; reason: string; acknowledged: boolean; escalated_owner_id?: string | null };
  confirmed_rescue_priority: {
    priority?: string | null;
    label: string;
    reason?: string | null;
    reviewed_at?: string | null;
    next_review_at?: string | null;
    second_review_required: boolean;
  };
  evidence_status: { state: string; missing_info: string[]; corroborating_count: number; classification: string };
  operational_feasibility: { status: string; mission_id?: string | null; mission_status?: string | null; missing_checks: string[]; escalated_owner_id?: string | null };
};

export type TriageQueuePayload = {
  incident_id?: string | null;
  sla_policy_version?: string | null;
  counts: {
    total_unresolved: number;
    unassessed_count: number;
    reviewed_count: number;
    immediate_alert_count: number;
    awaiting_contact_count: number;
    unlocated_count: number;
    overdue_count: number;
    held_count: number;
  };
  immediate_alerts: TriageQueueItem[];
  unassessed: { items: TriageQueueItem[]; next_cursor?: string | null; total: number };
  reviewed: { items: TriageQueueItem[]; next_cursor?: string | null; total: number };
};

export type TriageMetricsPayload = {
  incident_id: string;
  queue_metrics: {
    sample_count: number;
    receipt_to_ack_median_s: number | null;
    receipt_to_ack_p90_s: number | null;
    receipt_to_review_median_s: number | null;
    receipt_to_review_p90_s: number | null;
    oldest_unreviewed_age_s: number | null;
    unreviewed_count: number;
    unlocated_count: number;
    held_count: number;
    duplicate_groups_count: number;
    false_merge_splits_count: number;
    missed_urgent_flags_count: number;
    by_language_parity: Record<string, { sample_count: number; suppressed?: boolean; median_review_s: number | null; reason?: string }>;
  };
};

export type IncidentState = {
  incident: Incident;
  cursor: number;
  reports: CitizenReportItem[];
  triage_queue?: TriageQueuePayload | null;
  missions: Mission[];
  mission_requirements: Record<string, MissionRequirement[]>;
  verification_queue: VerificationQueue | null;
  teams: Team[];
  assignments: Assignment[];
  routes: RouteVersion[];
  road_observations: Array<{ id: string; edge_id?: string | null; status: string; confidence: string; observed_at: string; notes?: string | null }>;
  sites: Array<{ id: string; name: string; site_type: string }>;
  depots: Array<{ id: string; name: string; latitude?: number | null; longitude?: number | null }>;
  inventories: InventoryItem[];
  resource_requests: ResourceRequest[];
  reservations: Reservation[];
  vehicles?: Array<{ id: string; name: string; vehicle_type: string; max_payload_g?: number | null; max_volume_ml?: number | null; cold_chain_capable: boolean; status: string }>;
  shipments?: Array<{ id: string; request_id: string; inventory_id: string; reserved_qty: number; issued_qty: number; delivered_qty: number; returned_qty: number; status: string; custody_holder?: string | null; version: number }>;
  allocation_policies?: Array<{ id: string; version_num: number; name: string; status: string; policy_json: string; approved_at?: string | null }>;
  allocation_runs?: Array<{ id: string; revision: number; solver_status: string; is_partial: boolean; classification: string; status: string; solve_ms?: number | null; computed_at: string; version: number }>;
  spatial_exposure: { coverage_status: string; exposed_reports: unknown[]; exposed_missions: unknown[]; exposed_routes: unknown[] };
  audit_logs: Array<{ id: string; actor_role: string; action: string; entity_type: string; entity_id: string; rationale?: string | null; created_at: string }>;
};

export type SpatialPayload = {
  road_edges: Array<{ id: string; name?: string | null; highway_type: string; oneway: boolean; length_m: number; geometry: GeoJSON.Geometry | null }>;
  hazards: Array<{ id: string; provider: string; observation_type: string; status: string; observed_at?: string | null; valid_until?: string | null; payload: Record<string, unknown>; geometry: GeoJSON.Geometry | null }>;
  routes: Array<{ id: string; mission_id: string; version_num: number; status: string; geometry_geojson: string; distance_m: number; estimated_minutes?: number | null; safety_note: string }>;
  exposure: { coverage_status: string };
};

export type SourcesStatus = {
  providers: Record<string, { status: string; observed_at?: string | null; fetched_at?: string | null; reason?: string; error_message?: string | null; payload?: Record<string, unknown> }>;
  worker_jobs: Array<{ job_key: string; provider: string; status: string; attempts: number; next_run_at: string; last_error?: string | null }>;
  model: Health["model"];
};

let memToken = "";
let memCsrf = "";

export function setAuthCredentials(token: string, csrf: string) {
  memToken = token;
  memCsrf = csrf;
}

export function getAuthToken(): string {
  return memToken;
}

export async function api<T>(path: string, options: { method?: string; body?: unknown; formData?: FormData } = {}): Promise<T> {
  const method = options.method || (options.body !== undefined || options.formData ? "POST" : "GET");
  const headers: Record<string, string> = {};
  if (memToken) headers.Authorization = `Bearer ${memToken}`;
  if (memCsrf && method !== "GET") headers["X-CSRF-Token"] = memCsrf;
  if (options.body !== undefined) headers["Content-Type"] = "application/json";

  const response = await fetch("/api/" + path, {
    cache: "no-store",
    credentials: "same-origin",
    method,
    headers,
    body: options.formData ? options.formData : options.body !== undefined ? JSON.stringify(options.body) : undefined,
    signal: AbortSignal.timeout(15000),
  });
  const text = await response.text();
  let data: Record<string, unknown> = {};
  try {
    data = text ? (JSON.parse(text) as Record<string, unknown>) : {};
  } catch {
    data = {};
  }
  if (!response.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : `Request failed (${response.status})`);
  }
  return data as T;
}

// --- IndexedDB Citizen Queue & Old Exercise Quarantine ---

export type CitizenDraft = {
  idempotency_key: string;
  tracking_secret: string;
  incident_id?: string | null;
  help_type: "evacuation" | "medical" | "supplies" | "road_hazard" | "other";
  message: string;
  headcount: number | null;
  danger_reported: boolean;
  contact_pref: string | null;
  location_mode: "gps" | "pin" | "landmark" | "unknown";
  landmark: string | null;
  latitude: number | null;
  longitude: number | null;
  accuracy_m: number | null;
  observed_at: string | null;
  source_language?: "en" | "mr" | "hi";
  additional_needs?: string[];
  onset_at?: string | null;
  onset_confidence?: "reported" | "approximate" | "unknown";
  accessibility_support?: string | null;
  low_bandwidth?: boolean;
  offline_queued?: boolean;
  client_queued_at?: string | null;
  retry_count?: number;
  last_attempt_at?: string | null;
  next_retry_at?: string | null;
  last_error?: string | null;
  has_audio?: boolean;
  audio_uploaded?: boolean;
  audio_duration_s?: number | null;
  audio_size_bytes?: number | null;
  audio_error?: string | null;
  local_state: "queued" | "sending" | "received" | "reviewed" | "linked" | "resolved";
  citizen_stage?: string | null;
  report_id?: string;
  mission_status?: string | null;
  assignment_status?: string | null;
  received_at?: string;
  created_at: string;
  expires_at: string;
};

export type CitizenGeoCache = {
  cached_at: string;
  viewport: { lat: number; lon: number; zoom: number };
  incidents: Array<{
    id: string;
    title: string;
    severity: string;
    area_name: string;
    center_lat: number | null;
    center_lon: number | null;
  }>;
  sites: Array<{
    id: string;
    incident_id: string;
    name: string;
    site_type: string;
    latitude: number;
    longitude: number;
    receiving_authorized?: boolean;
  }>;
  communities: Array<{
    incident_id: string;
    community_id: string;
    name: string;
    centroid_lat: number;
    centroid_lon: number;
  }>;
  privacy_notice?: string;
};

export type StoredAudioRecord = {
  idempotency_key: string;
  blob: Blob;
  mime_type: string;
  duration_s: number | null;
  size_bytes: number;
  created_at: string;
};

export function quarantineOldDrillQueue(): number {
  const legacyKey = "drishti.drafts.v1";
  const raw = localStorage.getItem(legacyKey);
  if (!raw) return 0;
  try {
    const parsed = JSON.parse(raw);
    const count = Array.isArray(parsed) ? parsed.length : 1;
    localStorage.setItem("drishti.quarantine.drafts.v1", raw);
    localStorage.removeItem(legacyKey);
    return count;
  } catch {
    localStorage.removeItem(legacyKey);
    return 0;
  }
}

const DB_NAME = `drishti.pilot.queue.${location.host}`;
const STORE = "drafts";
const AUDIO_STORE = "audio_blobs";
const GEO_STORE = "geo_cache";

function openQueueDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 2);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE)) {
        db.createObjectStore(STORE, { keyPath: "idempotency_key" });
      }
      if (!db.objectStoreNames.contains(AUDIO_STORE)) {
        db.createObjectStore(AUDIO_STORE, { keyPath: "idempotency_key" });
      }
      if (!db.objectStoreNames.contains(GEO_STORE)) {
        db.createObjectStore(GEO_STORE, { keyPath: "key" });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

export async function loadCitizenDrafts(): Promise<CitizenDraft[]> {
  const db = await openQueueDb();
  const now = Date.now();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE, "readwrite");
    const store = tx.objectStore(STORE);
    const req = store.getAll();
    req.onsuccess = () => {
      const items = (req.result as CitizenDraft[]).filter((d) => {
        if (new Date(d.expires_at).getTime() <= now) {
          store.delete(d.idempotency_key);
          return false;
        }
        return true;
      });
      items.sort((a, b) => b.created_at.localeCompare(a.created_at));
      resolve(items);
    };
    req.onerror = () => reject(req.error);
  });
}

export async function saveCitizenDraft(draft: CitizenDraft): Promise<void> {
  const db = await openQueueDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE, "readwrite");
    tx.objectStore(STORE).put(draft);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

export async function saveAudioBlob(rec: StoredAudioRecord): Promise<void> {
  const db = await openQueueDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(AUDIO_STORE, "readwrite");
    tx.objectStore(AUDIO_STORE).put(rec);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

export async function loadAudioBlob(idempotency_key: string): Promise<StoredAudioRecord | null> {
  const db = await openQueueDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(AUDIO_STORE, "readonly");
    const req = tx.objectStore(AUDIO_STORE).get(idempotency_key);
    req.onsuccess = () => resolve((req.result as StoredAudioRecord) || null);
    req.onerror = () => reject(req.error);
  });
}

export async function deleteAudioBlob(idempotency_key: string): Promise<void> {
  const db = await openQueueDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(AUDIO_STORE, "readwrite");
    tx.objectStore(AUDIO_STORE).delete(idempotency_key);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

export async function saveGeoCache(payload: CitizenGeoCache): Promise<void> {
  const db = await openQueueDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(GEO_STORE, "readwrite");
    tx.objectStore(GEO_STORE).put({ key: "latest", payload, cached_at: payload.cached_at });
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

export async function loadGeoCache(): Promise<CitizenGeoCache | null> {
  const db = await openQueueDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(GEO_STORE, "readonly");
    const req = tx.objectStore(GEO_STORE).get("latest");
    req.onsuccess = () => {
      const row = req.result as { payload?: CitizenGeoCache } | undefined;
      resolve(row?.payload || null);
    };
    req.onerror = () => reject(req.error);
  });
}

export async function clearCitizenDeviceData(): Promise<void> {
  const db = await openQueueDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction([STORE, AUDIO_STORE, GEO_STORE], "readwrite");
    tx.objectStore(STORE).clear();
    tx.objectStore(AUDIO_STORE).clear();
    tx.objectStore(GEO_STORE).clear();
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}
