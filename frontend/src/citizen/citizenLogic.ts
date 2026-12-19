import type { CitizenDeliveryState, CitizenDraft, TrackReportResponse } from "../client";
import { shortLocalRef } from "../client";

export type CitizenLang = "en" | "mr" | "hi";

export type CitizenSubView =
  | "home"
  | "map"
  | "alerts"
  | "alert_detail"
  | "shelters"
  | "shelter_detail"
  | "hazards"
  | "report"
  | "location"
  | "reports"
  | "detail"
  | "queue"
  | "more";

export type CitizenPreferences = {
  lang: CitizenLang;
  largeText: boolean;
  highContrast: boolean;
  reducedMotion: boolean;
  lowDataMode: boolean;
};

export const CITIZEN_PREFS_STORAGE_KEY = "drishti.citizen.prefs.v1";
export const CITIZEN_HAZARDS_STORAGE_KEY = "drishti.citizen.hazards.v1";

export const DEFAULT_CITIZEN_PREFS: CitizenPreferences = {
  lang: "en",
  largeText: false,
  highContrast: false,
  reducedMotion: false,
  lowDataMode: false,
};

export function loadCitizenPrefs(fallbackLowBw = false): CitizenPreferences {
  if (typeof localStorage === "undefined") {
    return { ...DEFAULT_CITIZEN_PREFS, lowDataMode: fallbackLowBw };
  }
  try {
    const raw = localStorage.getItem(CITIZEN_PREFS_STORAGE_KEY);
    if (!raw) return { ...DEFAULT_CITIZEN_PREFS, lowDataMode: fallbackLowBw };
    const parsed = JSON.parse(raw) as Partial<CitizenPreferences>;
    return {
      lang: parsed.lang === "mr" || parsed.lang === "hi" ? parsed.lang : "en",
      largeText: Boolean(parsed.largeText),
      highContrast: Boolean(parsed.highContrast),
      reducedMotion: Boolean(parsed.reducedMotion),
      lowDataMode: typeof parsed.lowDataMode === "boolean" ? parsed.lowDataMode : fallbackLowBw,
    };
  } catch {
    return { ...DEFAULT_CITIZEN_PREFS, lowDataMode: fallbackLowBw };
  }
}

export function saveCitizenPrefs(prefs: CitizenPreferences): void {
  if (typeof localStorage === "undefined") return;
  try {
    localStorage.setItem(CITIZEN_PREFS_STORAGE_KEY, JSON.stringify(prefs));
  } catch {
    // ignore storage restriction
  }
}

export function applyCitizenAccessibilityPrefs(prefs: CitizenPreferences): void {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  root.lang = prefs.lang;
  root.setAttribute("data-drishti-large-text", prefs.largeText ? "true" : "false");
  root.setAttribute("data-drishti-high-contrast", prefs.highContrast ? "true" : "false");
  root.setAttribute("data-drishti-reduced-motion", prefs.reducedMotion ? "true" : "false");
}

export type CitizenHazardKind = "flooded_road" | "blocked_road" | "damaged_bridge" | "landslide" | "other";

export type CitizenHazardObservation = {
  id: string;
  hazardKind: CitizenHazardKind;
  landmark: string;
  latitude: number | null;
  longitude: number | null;
  observedAt: string;
  description: string;
  personallyObserved: boolean;
  status: "unverified_local_draft";
  createdAt: string;
};

export function loadHazardObservations(): CitizenHazardObservation[] {
  if (typeof localStorage === "undefined") return [];
  try {
    const raw = localStorage.getItem(CITIZEN_HAZARDS_STORAGE_KEY);
    if (!raw) return [];
    const arr = JSON.parse(raw);
    return Array.isArray(arr) ? (arr as CitizenHazardObservation[]) : [];
  } catch {
    return [];
  }
}

export function saveHazardObservation(item: CitizenHazardObservation): CitizenHazardObservation[] {
  const existing = loadHazardObservations().filter((h) => h.id !== item.id);
  const next = [item, ...existing];
  if (typeof localStorage !== "undefined") {
    localStorage.setItem(CITIZEN_HAZARDS_STORAGE_KEY, JSON.stringify(next));
  }
  return next;
}

export function deleteHazardObservation(id: string): CitizenHazardObservation[] {
  const next = loadHazardObservations().filter((h) => h.id !== id);
  if (typeof localStorage !== "undefined") {
    localStorage.setItem(CITIZEN_HAZARDS_STORAGE_KEY, JSON.stringify(next));
  }
  return next;
}

export type CitizenFormDraft = {
  whoNeedsHelp: "self" | "other" | "unknown";
  incidentId: string;
  helpType: CitizenDraft["help_type"];
  locationMode: CitizenDraft["location_mode"];
  landmark: string;
  coords: { lat: number; lon: number; accuracy_m: number | null; observed_at: string } | null;
  message: string;
  headcount: string;
  dangerReported: boolean;
  contactPref: string;
  additionalNeeds: string[];
  accessSupport: string;
  onsetAt: string;
};

export const MAX_REPORT_CHARS = 1000;

export const INITIAL_CITIZEN_FORM: CitizenFormDraft = {
  whoNeedsHelp: "self",
  incidentId: "",
  helpType: "evacuation",
  locationMode: "landmark",
  landmark: "",
  coords: null,
  message: "",
  headcount: "",
  dangerReported: false,
  contactPref: "",
  additionalNeeds: [],
  accessSupport: "",
  onsetAt: "",
};

/** Single-source WGS84 coordinate order conversions between UI {lat, lon} and GeoJSON [lon, lat]. */
export function toGeoJsonPoint(lat: number, lon: number): [number, number] {
  return [Number(lon.toFixed(6)), Number(lat.toFixed(6))];
}

export function fromGeoJsonPoint(coords: [number, number]): { lat: number; lon: number } {
  return { lat: Number(coords[1].toFixed(6)), lon: Number(coords[0].toFixed(6)) };
}

export function randomHex32(): string {
  const bytes = new Uint8Array(16);
  if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
    crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  }
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function validateCitizenForm(form: CitizenFormDraft): {
  valid: boolean;
  trimmedMessage: string;
  charCount: number;
  errors: string[];
} {
  const trimmed = form.message.trim();
  const errors: string[] = [];
  if (trimmed.length < 1) {
    errors.push("Enter a short description of what happened (at least 1 character).");
  }
  if (trimmed.length > MAX_REPORT_CHARS) {
    errors.push(`Message must be ${MAX_REPORT_CHARS} characters or fewer (${trimmed.length} entered).`);
  }
  if (form.locationMode === "landmark" && !form.landmark.trim()) {
    errors.push("Enter a landmark description, pick a saved place, or choose Unknown location.");
  }
  if ((form.locationMode === "gps" || form.locationMode === "pin") && !form.coords) {
    errors.push("Select a location on the map, capture GPS, or switch to Landmark / Unknown.");
  }
  return {
    valid: errors.length === 0,
    trimmedMessage: trimmed,
    charCount: trimmed.length,
    errors,
  };
}

export function createDraftFromForm(
  form: CitizenFormDraft,
  opts: {
    lang: CitizenLang;
    lowBandwidth: boolean;
    online: boolean;
    hasAudio?: boolean;
    audioDurationS?: number | null;
    audioSizeBytes?: number | null;
  },
): CitizenDraft {
  const now = new Date();
  const idemp = `c_${randomHex32()}`;
  const secret = `sec_${randomHex32()}${randomHex32().slice(0, 8)}`;
  const trimmedMsg = form.message.trim();
  const trimmedLandmark = form.landmark.trim() || null;
  const hcNum = form.headcount.trim() === "" ? null : Math.max(0, Math.min(10000, Number(form.headcount)));

  return {
    idempotency_key: idemp,
    tracking_secret: secret,
    local_ref: shortLocalRef({ idempotency_key: idemp }),
    incident_id: form.incidentId || null,
    who_needs_help: form.whoNeedsHelp,
    help_type: form.helpType,
    message: trimmedMsg,
    headcount: hcNum !== null && Number.isFinite(hcNum) ? Math.round(hcNum) : null,
    danger_reported: Boolean(form.dangerReported),
    contact_pref: form.contactPref.trim() || null,
    location_mode: form.locationMode,
    landmark: form.locationMode === "unknown" ? null : trimmedLandmark,
    latitude: form.locationMode === "gps" || form.locationMode === "pin" ? (form.coords?.lat ?? null) : null,
    longitude: form.locationMode === "gps" || form.locationMode === "pin" ? (form.coords?.lon ?? null) : null,
    accuracy_m: form.locationMode === "gps" ? (form.coords?.accuracy_m ?? null) : null,
    observed_at: form.locationMode === "gps" || form.locationMode === "pin" ? (form.coords?.observed_at ?? now.toISOString()) : null,
    source_language: opts.lang,
    additional_needs: form.additionalNeeds,
    onset_at: form.onsetAt ? new Date(form.onsetAt).toISOString() : null,
    onset_confidence: form.onsetAt ? "reported" : "unknown",
    accessibility_support: form.accessSupport.trim() || null,
    low_bandwidth: opts.lowBandwidth,
    offline_queued: !opts.online,
    client_queued_at: now.toISOString(),
    retry_count: 0,
    delivery_state: "saved_local",
    payload_locked: false,
    has_audio: Boolean(opts.hasAudio),
    audio_uploaded: false,
    audio_duration_s: opts.audioDurationS ?? null,
    audio_size_bytes: opts.audioSizeBytes ?? null,
    local_state: "queued",
    created_at: now.toISOString(),
    expires_at: new Date(now.getTime() + 30 * 86400 * 1000).toISOString(),
  };
}

/** Exact payload matching /api/reports CitizenReportIn (extra='forbid'). */
export function buildReportApiBody(draft: CitizenDraft): Record<string, unknown> {
  const whoPrefix =
    draft.who_needs_help === "other" && !draft.message.startsWith("[For someone else]")
      ? "[For someone else] "
      : "";
  return {
    idempotency_key: draft.idempotency_key,
    tracking_secret: draft.tracking_secret,
    incident_id: draft.incident_id || null,
    help_type: draft.help_type,
    message: `${whoPrefix}${draft.message}`.slice(0, MAX_REPORT_CHARS),
    headcount: draft.headcount,
    danger_reported: draft.danger_reported,
    contact_pref: draft.contact_pref,
    location_mode: draft.location_mode,
    landmark: draft.location_mode === "unknown" ? null : draft.landmark,
    latitude: draft.location_mode === "gps" || draft.location_mode === "pin" ? draft.latitude : null,
    longitude: draft.location_mode === "gps" || draft.location_mode === "pin" ? draft.longitude : null,
    accuracy_m: draft.location_mode === "gps" ? draft.accuracy_m : null,
    observed_at: draft.location_mode === "gps" || draft.location_mode === "pin" ? draft.observed_at : null,
    submission_channel: "mobile",
    source_language: draft.source_language || "en",
    additional_needs: draft.additional_needs || [],
    onset_at: draft.onset_at || null,
    onset_confidence: draft.onset_at ? "reported" : "unknown",
    accessibility_support: draft.accessibility_support || null,
    low_bandwidth: Boolean(draft.low_bandwidth),
    offline_queued: Boolean(draft.offline_queued),
    client_queued_at: draft.client_queued_at || draft.created_at,
  };
}

export function isPermanentValidationStatus(status?: number): boolean {
  return status === 400 || status === 404 || status === 409 || status === 422;
}

export function getDeliveryStatus(draft: CitizenDraft): CitizenDeliveryState {
  if (draft.report_id) return "received";
  if (draft.delivery_state) return draft.delivery_state;
  if (draft.rejected_reason) return "rejected";
  if (draft.local_state === "sending" || (draft.retry_count ?? 0) > 0) return "unconfirmed";
  return "saved_local";
}

export function deliveryStatusLabel(state: CitizenDeliveryState): string {
  switch (state) {
    case "received":
      return "Received";
    case "unconfirmed":
      return "Delivery unconfirmed";
    case "rejected":
      return "Rejected";
    default:
      return "Saved on this device";
  }
}

export function rescueStatusSummary(draft: CitizenDraft): {
  label: string;
  tone: "neutral" | "warning" | "urgent" | "ok";
  detail: string;
} {
  if (!draft.report_id) {
    return {
      label: "Not sent to desk yet",
      tone: "warning",
      detail: "Pending server acknowledgement; no desk review can start until delivery is confirmed.",
    };
  }
  const asg = draft.assignment_status;
  const mis = draft.mission_status;
  if (draft.local_state === "resolved" || asg === "completed") {
    return {
      label: "Completed",
      tone: "ok",
      detail: "Rescue task marked completed by the desk.",
    };
  }
  if (asg === "held" || mis === "held") {
    return {
      label: "Assignment held",
      tone: "urgent",
      detail:
        draft.held_reason ||
        "Active assignment is currently held due to road closure or pending safety check. Team is not travelling until cleared.",
    };
  }
  if (asg === "accepted") {
    return {
      label: "Accepted by team",
      tone: "ok",
      detail: "An assigned rescue crew acknowledged this mission.",
    };
  }
  if (asg === "pending_ack") {
    return {
      label: "Approved · Awaiting team acknowledgement",
      tone: "warning",
      detail: "Desk proposed/approved an assignment; waiting for crew acknowledgement.",
    };
  }
  if (mis === "approved") {
    return {
      label: "Approved · Waiting for team assignment",
      tone: "neutral",
      detail: "Mission approved by desk; awaiting available team.",
    };
  }
  if (draft.reviewed_at || draft.local_state === "reviewed" || draft.local_state === "linked") {
    return {
      label: "Reviewed · Waiting for assignment",
      tone: "neutral",
      detail: "Desk received and reviewed this report.",
    };
  }
  return {
    label: "Waiting for assignment",
    tone: "neutral",
    detail: "Received at desk; awaiting operator review and prioritization.",
  };
}

export function sortReportsPendingFirst(items: CitizenDraft[]): CitizenDraft[] {
  return [...items].sort((a, b) => {
    const aPending = a.report_id ? 1 : 0;
    const bPending = b.report_id ? 1 : 0;
    if (aPending !== bPending) return aPending - bPending;
    return b.created_at.localeCompare(a.created_at);
  });
}

export function privacySafeLocationLabel(draft: CitizenDraft): string {
  if (draft.location_mode === "landmark") return draft.landmark ? "Landmark entered" : "Landmark missing";
  if (draft.location_mode === "pin") return "Map pin selected";
  if (draft.location_mode === "gps") return "GPS coordinates attached";
  return "Location unknown";
}

export function mergeTrackResponse(draft: CitizenDraft, trk: TrackReportResponse, checkedAtIso: string): CitizenDraft {
  return {
    ...draft,
    report_id: trk.id || draft.report_id,
    delivery_state: "received",
    payload_locked: true,
    local_state: trk.status,
    citizen_stage: trk.citizen_stage || trk.status,
    received_at: trk.received_at || draft.received_at,
    acknowledged_at: trk.acknowledged_at ?? draft.acknowledged_at ?? null,
    reviewed_at: trk.reviewed_at ?? draft.reviewed_at ?? null,
    mission_status: trk.mission_status,
    assignment_status: trk.assignment_status,
    held_reason: trk.held_reason ?? draft.held_reason ?? null,
    last_checked_at: checkedAtIso,
  };
}

export const CITIZEN_TEXT: Record<
  CitizenLang,
  {
    homeTitle: string;
    drillHeroCta: string;
    liveHeroCta: string;
    forSomeoneElseCta: string;
    resumeTitle: string;
    newReportCta: string;
    tabs: { home: string; map: string; reports: string; more: string };
    reportTitle: string;
    whoNeedsHelp: string;
    whoSelf: string;
    whoOther: string;
    whoUnknown: string;
    helpType: string;
    helpLabels: Record<CitizenDraft["help_type"], string>;
    locationLabel: string;
    openPicker: string;
    whatHappened: string;
    whatHappenedPh: string;
    dangerFlag: string;
    dangerNoteUnchecked: string;
    sendLive: string;
    sendDrill: string;
    saveRetry: string;
    reviewHeading: string;
    noAutoDispatch: string;
    pendingEmpty: string;
    offlineBanner: string;
    deliveryLabels: Record<CitizenDeliveryState, string>;
    permissionErrors: {
      gpsDenied: string;
      gpsUnavailable: string;
      micDenied: string;
      storageQuota: string;
    };
    hazardNavLabel: string;
    alertsNavLabel: string;
    sheltersNavLabel: string;
    translationReviewFlag: string;
  }
> = {
  en: {
    homeTitle: "Citizen emergency home",
    drillHeroCta: "Report a drill emergency",
    liveHeroCta: "Request emergency help",
    forSomeoneElseCta: "Report for someone else",
    resumeTitle: "Active / pending report on this device",
    newReportCta: "Start a new report",
    tabs: { home: "Home", map: "Map", reports: "My reports", more: "More" },
    reportTitle: "Emergency report & send review",
    whoNeedsHelp: "Who needs help?",
    whoSelf: "Myself / people with me",
    whoOther: "Someone else (bystander reporting)",
    whoUnknown: "Unknown",
    helpType: "What kind of help is needed?",
    helpLabels: {
      evacuation: "Evacuation / trapped",
      medical: "Medical emergency",
      supplies: "Food / water / medicine",
      road_hazard: "Road or bridge hazard",
      other: "Other urgent need",
    },
    locationLabel: "Incident location (where help is needed)",
    openPicker: "Choose on map or use GPS",
    whatHappened: "What happened?",
    whatHappenedPh: "Describe situation in Marathi, Hindi, or English (e.g. ground floor flooded near temple)",
    dangerFlag: "Immediate danger reported",
    dangerNoteUnchecked: "Leaving this unchecked records 'not reported' — never an all-clear.",
    sendLive: "Send report",
    sendDrill: "Send drill report",
    saveRetry: "Save for retry",
    reviewHeading: "Review what will be sent",
    noAutoDispatch: "Submission logs a request for desk review; it is not automatic dispatch.",
    pendingEmpty: "No saved reports on this device yet.",
    offlineBanner: "Offline · Saved on device until this open app confirms server delivery.",
    deliveryLabels: {
      saved_local: "Saved on this device",
      unconfirmed: "Delivery unconfirmed",
      received: "Received",
      rejected: "Rejected",
    },
    permissionErrors: {
      gpsDenied: "Location permission denied or timed out. Location stays optional — enter a landmark or mark Unknown.",
      gpsUnavailable: "Device GPS is unavailable in this browser. Choose Landmark, Map pin, or Unknown.",
      micDenied: "Microphone unavailable or permission denied. Text reporting works without audio.",
      storageQuota: "Device storage is full or restricted. Keep this tab open until submission confirms.",
    },
    hazardNavLabel: "Road / infrastructure hazard",
    alertsNavLabel: "Alerts",
    sheltersNavLabel: "Shelters",
    translationReviewFlag: "Local translation dictionary",
  },
  mr: {
    homeTitle: "नागरी आणीबाणी मुख्य पान",
    drillHeroCta: "सराव आणीबाणी नोंदवा (Drill)",
    liveHeroCta: "तातडीची मदत मागा",
    forSomeoneElseCta: "इतरांसाठी मदत नोंदवा",
    resumeTitle: "या डिव्हाइसवरील प्रलंबित / सक्रिय नोंद",
    newReportCta: "नवीन अहवाल नोंदवा",
    tabs: { home: "मुख्य", map: "नकाशा", reports: "माझे अहवाल", more: "अधिक" },
    reportTitle: "आणीबाणी अहवाल व तपासणी",
    whoNeedsHelp: "मदत कोणाला हवी आहे?",
    whoSelf: "मला / माझ्यासोबतच्या लोकांना",
    whoOther: "इतर कोणाला तरी (दुसऱ्यासाठी नोंद)",
    whoUnknown: "माहित नाही",
    helpType: "कोणती मदत हवी आहे?",
    helpLabels: {
      evacuation: "बचाव / अडकलेले लोक",
      medical: "वैद्यकीय आणीबाणी",
      supplies: "अन्न / पाणी / औषधे",
      road_hazard: "रस्ता किंवा पूल धोका",
      other: "इतर तातडीची मदत",
    },
    locationLabel: "घटनेचे ठिकाण (मदत कोठे हवी आहे)",
    openPicker: "नकाशावर निवडा किंवा GPS वापरा",
    whatHappened: "काय झाले आहे?",
    whatHappenedPh: "मराठी, हिंदी किंवा इंग्रजीत परिस्थिती लिहा",
    dangerFlag: "तात्काळ जीवाला धोका नोंदवला",
    dangerNoteUnchecked: "निवड न केल्यास 'धोका नोंदवलेला नाही' असे जतन होते, सर्व सुरक्षित असा अर्थ नाही.",
    sendLive: "अहवाल पाठवा",
    sendDrill: "सराव अहवाल पाठवा",
    saveRetry: "पुन्हा पाठवण्यासाठी जतन करा",
    reviewHeading: "काय पाठवले जाईल ते तपासा",
    noAutoDispatch: "अहवाल कमांड तपासणीसाठी नोंदवला जातो; पथक आपोआप रवाना होत नाही.",
    pendingEmpty: "या डिव्हाइसवर अद्याप कोणतेही अहवाल नाहीत.",
    offlineBanner: "ऑफलाइन · सर्व्हर पुष्टी मिळेपर्यंत डिव्हाइसवर सुरक्षित.",
    deliveryLabels: {
      saved_local: "डिव्हाइसवर जतन",
      unconfirmed: "वितरण अस्पष्ट",
      received: "सर्व्हरवर प्राप्त",
      rejected: "नाकारले",
    },
    permissionErrors: {
      gpsDenied: "स्थान परवानगी नाकारली किंवा वेळ संपली. खूण लिहा किंवा ठिकाण अज्ञात निवडा.",
      gpsUnavailable: "या ब्राउझरमध्ये GPS उपलब्ध नाही. खूण किंवा नकाशा पिन वापरा.",
      micDenied: "मायक्रोफोन उपलब्ध नाही किंवा परवानगी नाकारली. मजकूर अहवाल सुरू राहील.",
      storageQuota: "डिव्हाइस स्टोरेज भरले आहे किंवा मर्यादित आहे. पुष्टी होईपर्यंत पान उघडे ठेवा.",
    },
    hazardNavLabel: "रस्ता / पूल धोका",
    alertsNavLabel: "इशारे",
    sheltersNavLabel: "निवारा केंद्रे",
    translationReviewFlag: "मराठी तात्काळ मजकूर वापरण्यापूर्वी स्थानिक तज्ज्ञ तपासणी आवश्यक",
  },
  hi: {
    homeTitle: "नागरिक आपातकालीन मुख्य पृष्ठ",
    drillHeroCta: "ड्रिल आपातकाल रिपोर्ट करें",
    liveHeroCta: "आपातकालीन सहायता माँगें",
    forSomeoneElseCta: "किसी और के लिए रिपोर्ट करें",
    resumeTitle: "इस डिवाइस पर लंबित / सक्रिय रिपोर्ट",
    newReportCta: "नई रिपोर्ट शुरू करें",
    tabs: { home: "होम", map: "मानचित्र", reports: "मेरी रिपोर्ट", more: "अधिक" },
    reportTitle: "आपातकालीन रिपोर्ट और समीक्षा",
    whoNeedsHelp: "मदद किसे चाहिए?",
    whoSelf: "मुझे / मेरे साथ मौजूद लोगों को",
    whoOther: "किसी और को (अन्य व्यक्ति की रिपोर्ट)",
    whoUnknown: "पता नहीं",
    helpType: "किस प्रकार की सहायता चाहिए?",
    helpLabels: {
      evacuation: "बचाव / फँसे हुए लोग",
      medical: "चिकित्सा आपातकाल",
      supplies: "भोजन / पानी / दवाइयाँ",
      road_hazard: "सड़क या पुल खतरा",
      other: "अन्य तत्काल सहायता",
    },
    locationLabel: "घटना का स्थान (जहाँ मदद चाहिए)",
    openPicker: "मानचित्र पर चुनें या GPS लें",
    whatHappened: "क्या हुआ है?",
    whatHappenedPh: "मराठी, हिंदी या अंग्रेज़ी में स्थिति लिखें",
    dangerFlag: "तत्काल जीवन संकट रिपोर्ट किया गया",
    dangerNoteUnchecked: "अनचेक रहने पर 'संकट रिपोर्ट नहीं किया' दर्ज होगा, सब सुरक्षित होने की पुष्टि नहीं।",
    sendLive: "रिपोर्ट भेजें",
    sendDrill: "ड्रिल रिपोर्ट भेजें",
    saveRetry: "पुनः प्रयास के लिए सहेजें",
    reviewHeading: "भेजी जाने वाली जानकारी जाँचें",
    noAutoDispatch: "रिपोर्ट केवल डेस्क समीक्षा के लिए दर्ज होती है; टीम स्वचालित रवाना नहीं होती।",
    pendingEmpty: "इस डिवाइस पर अभी कोई रिपोर्ट सहेजी नहीं गई है।",
    offlineBanner: "ऑफ़लाइन · सर्वर पुष्टि तक इसी डिवाइस में सुरक्षित।",
    deliveryLabels: {
      saved_local: "डिवाइस पर सहेजा गया",
      unconfirmed: "पुष्टि लंबित",
      received: "प्राप्त (सर्वर)",
      rejected: "अस्वीकृत",
    },
    permissionErrors: {
      gpsDenied: "स्थान अनुमति अस्वीकृत या समय समाप्त। लैंडमार्क लिखें या स्थान अज्ञात चुनें।",
      gpsUnavailable: "इस ब्राउज़र में GPS उपलब्ध नहीं है। लैंडमार्क या मानचित्र पिन चुनें।",
      micDenied: "माइक्रोफ़ोन उपलब्ध नहीं या अनुमति अस्वीकृत। टेक्स्ट रिपोर्ट बिना ऑडियो चलेगी।",
      storageQuota: "डिवाइस स्टोरेज भरा है या प्रतिबंधित है। पुष्टि होने तक टैब खुला रखें।",
    },
    hazardNavLabel: "सड़क / पुल खतरा",
    alertsNavLabel: "चेतावनियाँ",
    sheltersNavLabel: "आश्रय केंद्र",
    translationReviewFlag: "हिन्दी आपातकालीन शब्दावली को लाइव उपयोग से पहले स्थानीय समीक्षा आवश्यक",
  },
};
