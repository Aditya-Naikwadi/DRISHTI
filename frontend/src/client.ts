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
      day: "2-digit",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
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

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly retryAfterMs?: number;

  constructor(message: string, status: number, code = "request_failed", retryAfterMs?: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.retryAfterMs = retryAfterMs;
  }
}

export function parseRetryAfterMs(headerVal: string | null): number | undefined {
  if (!headerVal) return undefined;
  const sec = Number(headerVal.trim());
  if (Number.isFinite(sec) && sec > 0) return Math.min(120000, Math.round(sec * 1000));
  const at = Date.parse(headerVal);
  if (!Number.isNaN(at)) {
    const diff = at - Date.now();
    if (diff > 0) return Math.min(120000, diff);
  }
  return undefined;
}

export async function fetchManifest(
  incidentId: string,
  prevEtag: string,
  signal?: AbortSignal,
): Promise<{ unchanged: boolean; manifest?: MapManifest; serverTime?: string | null }> {
  const headers: Record<string, string> = {};
  if (memToken) headers.Authorization = `Bearer ${memToken}`;
  if (prevEtag) headers["If-None-Match"] = prevEtag;
  const resp = await fetch(`/api/map/manifest?incident_id=${encodeURIComponent(incidentId)}`, {
    cache: "no-store",
    credentials: "same-origin",
    headers,
    signal,
  });
  const dateHdr = resp.headers.get("Date");
  const hdrIso = dateHdr && !Number.isNaN(Date.parse(dateHdr)) ? new Date(Date.parse(dateHdr)).toISOString() : null;
  if (resp.status === 304) return { unchanged: true, serverTime: hdrIso };
  if (resp.status === 401 || resp.status === 403) {
    throw new ApiError("Session expired", resp.status, "session_expired");
  }
  if (!resp.ok) {
    const retryAfterMs = parseRetryAfterMs(resp.headers.get("Retry-After"));
    const code =
      resp.status === 429
        ? "rate_limited"
        : resp.status >= 500
          ? "unreachable"
          : "request_failed";
    throw new ApiError(`Manifest check failed (${resp.status})`, resp.status, code, retryAfterMs);
  }
  const manifest = (await resp.json()) as MapManifest;
  return { unchanged: false, manifest, serverTime: manifest.server_time || hdrIso };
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

export async function api<T>(
  path: string,
  options: { method?: string; body?: unknown; formData?: FormData; signal?: AbortSignal } = {},
): Promise<T> {
  const method = options.method || (options.body !== undefined || options.formData ? "POST" : "GET");
  const headers: Record<string, string> = {};
  if (memToken) headers.Authorization = `Bearer ${memToken}`;
  if (memCsrf && method !== "GET") headers["X-CSRF-Token"] = memCsrf;
  if (options.body !== undefined) headers["Content-Type"] = "application/json";

  const controller = new AbortController();
  const timer = globalThis.setTimeout(() => controller.abort(new DOMException("Request timed out", "TimeoutError")), 15000);
  const onExternalAbort = () => controller.abort(options.signal?.reason);
  if (options.signal) {
    if (options.signal.aborted) {
      controller.abort(options.signal.reason);
    } else {
      options.signal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }

  try {
    const response = await fetch("/api/" + path, {
      cache: "no-store",
      credentials: "same-origin",
      method,
      headers,
      body: options.formData ? options.formData : options.body !== undefined ? JSON.stringify(options.body) : undefined,
      signal: controller.signal,
    });
    const text = await response.text();
    let data: Record<string, unknown> = {};
    try {
      data = text ? (JSON.parse(text) as Record<string, unknown>) : {};
    } catch {
      data = {};
    }
    if (!response.ok) {
      const retryAfterMs = parseRetryAfterMs(response.headers.get("Retry-After"));
      const code =
        response.status === 401
          ? "unauthorized"
          : response.status === 403
            ? "forbidden"
            : response.status === 409
              ? "conflict"
              : response.status === 429
                ? "rate_limited"
                : response.status >= 500
                  ? "unreachable"
                  : "request_failed";
      throw new ApiError(
        typeof data.detail === "string" ? data.detail : `Request failed (${response.status})`,
        response.status,
        code,
        retryAfterMs,
      );
    }
    return data as T;
  } finally {
    globalThis.clearTimeout(timer);
    if (options.signal) {
      options.signal.removeEventListener("abort", onExternalAbort);
    }
  }
}

// --- IndexedDB Citizen Queue & Old Exercise Quarantine ---

export type CitizenDeliveryState = "saved_local" | "unconfirmed" | "received" | "rejected";

export type TrackReportResponse = {
  id: string;
  help_type: string;
  status: "received" | "reviewed" | "linked" | "resolved";
  citizen_stage?: string | null;
  received_at: string;
  acknowledged_at?: string | null;
  reviewed_at?: string | null;
  mission_status: string | null;
  assignment_status: string | null;
  held_reason?: string | null;
  version: number;
};

export type CitizenDraft = {
  idempotency_key: string;
  tracking_secret: string;
  local_ref?: string;
  incident_id?: string | null;
  who_needs_help?: "self" | "other" | "unknown";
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
  rejected_reason?: string | null;
  payload_locked?: boolean;
  delivery_state?: CitizenDeliveryState;
  has_audio?: boolean;
  audio_uploaded?: boolean;
  audio_duration_s?: number | null;
  audio_size_bytes?: number | null;
  audio_error?: string | null;
  local_state: "queued" | "sending" | "received" | "reviewed" | "linked" | "resolved";
  citizen_stage?: string | null;
  report_id?: string;
  acknowledged_at?: string | null;
  reviewed_at?: string | null;
  mission_status?: string | null;
  assignment_status?: string | null;
  held_reason?: string | null;
  last_checked_at?: string | null;
  received_at?: string;
  created_at: string;
  expires_at: string;
};

export function shortLocalRef(draft: Pick<CitizenDraft, "idempotency_key" | "local_ref" | "report_id">): string {
  if (draft.report_id) return draft.report_id;
  if (draft.local_ref) return draft.local_ref;
  const tail = draft.idempotency_key.replace(/[^a-zA-Z0-9]/g, "").slice(-6).toUpperCase();
  return `LOC-${tail || "DRAFT"}`;
}

export function migrateCitizenDraft(raw: Partial<CitizenDraft> & Pick<CitizenDraft, "idempotency_key" | "tracking_secret">): CitizenDraft {
  const createdAt = raw.created_at || new Date().toISOString();
  const expiresAt = raw.expires_at || new Date(Date.now() + 30 * 86400 * 1000).toISOString();
  let deliveryState: CitizenDeliveryState = raw.delivery_state || "saved_local";
  if (!raw.delivery_state) {
    if (raw.report_id) deliveryState = "received";
    else if (raw.rejected_reason) deliveryState = "rejected";
    else if (raw.local_state === "sending" || (raw.retry_count ?? 0) > 0) deliveryState = "unconfirmed";
    else deliveryState = "saved_local";
  }
  return {
    idempotency_key: raw.idempotency_key,
    tracking_secret: raw.tracking_secret,
    local_ref: raw.local_ref || shortLocalRef({ idempotency_key: raw.idempotency_key, report_id: raw.report_id }),
    incident_id: raw.incident_id ?? null,
    who_needs_help: raw.who_needs_help || "self",
    help_type: raw.help_type || "evacuation",
    message: raw.message || "",
    headcount: raw.headcount ?? null,
    danger_reported: Boolean(raw.danger_reported),
    contact_pref: raw.contact_pref ?? null,
    location_mode: raw.location_mode || "landmark",
    landmark: raw.landmark ?? null,
    latitude: raw.latitude ?? null,
    longitude: raw.longitude ?? null,
    accuracy_m: raw.accuracy_m ?? null,
    observed_at: raw.observed_at ?? null,
    source_language: raw.source_language || "en",
    additional_needs: Array.isArray(raw.additional_needs) ? raw.additional_needs : [],
    onset_at: raw.onset_at ?? null,
    onset_confidence: raw.onset_confidence || "unknown",
    accessibility_support: raw.accessibility_support ?? null,
    low_bandwidth: Boolean(raw.low_bandwidth),
    offline_queued: Boolean(raw.offline_queued),
    client_queued_at: raw.client_queued_at ?? createdAt,
    retry_count: raw.retry_count ?? 0,
    last_attempt_at: raw.last_attempt_at ?? null,
    next_retry_at: raw.next_retry_at ?? null,
    last_error: raw.last_error ?? null,
    rejected_reason: raw.rejected_reason ?? null,
    payload_locked: Boolean(raw.payload_locked || deliveryState === "unconfirmed" || Boolean(raw.report_id)),
    delivery_state: deliveryState,
    has_audio: Boolean(raw.has_audio),
    audio_uploaded: Boolean(raw.audio_uploaded),
    audio_duration_s: raw.audio_duration_s ?? null,
    audio_size_bytes: raw.audio_size_bytes ?? null,
    audio_error: raw.audio_error ?? null,
    local_state: raw.local_state || (raw.report_id ? "received" : "queued"),
    citizen_stage: raw.citizen_stage ?? null,
    report_id: raw.report_id,
    acknowledged_at: raw.acknowledged_at ?? null,
    reviewed_at: raw.reviewed_at ?? null,
    mission_status: raw.mission_status ?? null,
    assignment_status: raw.assignment_status ?? null,
    held_reason: raw.held_reason ?? null,
    last_checked_at: raw.last_checked_at ?? null,
    received_at: raw.received_at,
    created_at: createdAt,
    expires_at: expiresAt,
  };
}

export function isStorageQuotaError(err: unknown): boolean {
  const msg = err instanceof Error ? err.message.toLowerCase() : String(err).toLowerCase();
  return msg.includes("quota") || msg.includes("storage") || (err instanceof DOMException && err.name === "QuotaExceededError");
}

export type PublicAlertRecord = {
  id: string;
  official_id: string;
  version?: number;
  supersedes_id?: string | null;
  superseded_by_id?: string | null;
  status: "current" | "updated" | "expired" | "cancelled";
  issuer: string;
  authority?: string | null;
  hazard_type: string;
  affected_area: string;
  district?: string | null;
  severity: string;
  severity_words?: string;
  issued_at: string;
  expires_at: string | null;
  source: string;
  source_language?: string | null;
  headline: string;
  message: string;
  instructions?: string | null;
  translated_text?: string | null;
  translation_source?: string | null;
  original_url?: string | null;
  boundary_geojson?: GeoJSON.Geometry | null;
  boundary_scope?: "district" | "local" | null;
  fetched_at?: string | null;
};

export type PublicAlertFeed = {
  status: "ok" | "unavailable" | "error";
  fetched_at: string | null;
  coverage_area: string;
  reason?: string | null;
  alerts: PublicAlertRecord[];
};

export type PublicSiteRecord = {
  id: string;
  incident_id: string;
  name: string;
  site_type: string;
  latitude: number;
  longitude: number;
  receiving_authorized?: boolean;
  status?: string | null;
  capacity?: number | null;
  available_places?: number | null;
  services?: string[];
  accessibility?: string[];
  address?: string | null;
  landmark?: string | null;
  verified_at?: string | null;
  public_contact?: string | null;
  contact_source?: string | null;
  travel_route_eligible?: boolean | null;
  eligible_distance_m?: number | null;
  eligible_route_geojson?: GeoJSON.Geometry | null;
  access_notes?: string | null;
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
  sites: PublicSiteRecord[];
  communities: Array<{
    incident_id: string;
    community_id: string;
    name: string;
    centroid_lat: number;
    centroid_lon: number;
  }>;
  privacy_notice?: string;
  weather?: {
    source: string;
    place: string;
    summary: string;
    unit: string;
    value: number | string;
    observed_at: string;
  } | null;
  alerts_available?: boolean;
  alerts_feed?: PublicAlertFeed | null;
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

const DB_NAME = `drishti.pilot.queue.${typeof location !== "undefined" ? location.host : "local"}`;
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
      const rawItems = (req.result as Array<Partial<CitizenDraft> & Pick<CitizenDraft, "idempotency_key" | "tracking_secret">>);
      const items: CitizenDraft[] = [];
      for (const raw of rawItems) {
        const migrated = migrateCitizenDraft(raw);
        if (new Date(migrated.expires_at).getTime() <= now) {
          store.delete(migrated.idempotency_key);
          continue;
        }
        items.push(migrated);
      }
      items.sort((a, b) => b.created_at.localeCompare(a.created_at));
      resolve(items);
    };
    req.onerror = () => reject(req.error);
  });
}

export async function saveCitizenDraft(draft: CitizenDraft): Promise<void> {
  const db = await openQueueDb();
  const normalized = migrateCitizenDraft(draft);
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE, "readwrite");
    tx.objectStore(STORE).put(normalized);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

export async function deleteCitizenDraft(idempotency_key: string): Promise<void> {
  const db = await openQueueDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction([STORE, AUDIO_STORE], "readwrite");
    tx.objectStore(STORE).delete(idempotency_key);
    tx.objectStore(AUDIO_STORE).delete(idempotency_key);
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

export async function clearReceivedHistoryOnly(): Promise<number> {
  const db = await openQueueDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction([STORE, AUDIO_STORE], "readwrite");
    const store = tx.objectStore(STORE);
    const req = store.getAll();
    let deleted = 0;
    req.onsuccess = () => {
      for (const item of req.result as CitizenDraft[]) {
        if (item.report_id) {
          store.delete(item.idempotency_key);
          tx.objectStore(AUDIO_STORE).delete(item.idempotency_key);
          deleted += 1;
        }
      }
    };
    tx.oncomplete = () => resolve(deleted);
    tx.onerror = () => reject(tx.error);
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
