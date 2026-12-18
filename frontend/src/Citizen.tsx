import { useCallback, useEffect, useRef, useState } from "react";
import {
  Send,
  RefreshCcw,
  MapPin,
  Navigation,
  Trash2,
  CheckCircle2,
  Clock,
  ShieldAlert,
  Wifi,
  WifiOff,
  Download,
  Mic,
  Square,
  Volume2,
  Zap,
} from "lucide-react";
import {
  api,
  clearCitizenDeviceData,
  deleteAudioBlob,
  formatIST,
  loadAudioBlob,
  loadCitizenDrafts,
  loadGeoCache,
  quarantineOldDrillQueue,
  saveAudioBlob,
  saveCitizenDraft,
  saveGeoCache,
  type CitizenDraft,
  type CitizenGeoCache,
} from "./client";
import { MapLibreView } from "./map/MapLibreView";

type Lang = "en" | "mr" | "hi";

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

const T: Record<Lang, Record<string, string>> = {
  en: {
    title: "Request help",
    subtitle: "Offline-first PWA · Pilot desk · No connection to external emergency services.",
    online: "Online",
    offline: "Offline · saving locally to IndexedDB",
    installApp: "Install SOS App",
    lowBw: "Low-bandwidth compact mode",
    lowBwHint: "Skips map tiles and defers voice attachment until requested or bandwidth improves.",
    cachedGeo: "Cached landmarks & shelters",
    syncGeo: "Refresh offline map cache",
    noGeoCache: "No cached geography yet. Connect briefly once to cache verified shelters & landmarks.",
    incidentOpt: "Active incident (optional)",
    incidentAuto: "General / Unassigned Emergency Intake",
    helpType: "Help needed",
    evacuation: "Evacuation / Rescue",
    medical: "Medical emergency",
    supplies: "Food / Water / Supplies",
    road_hazard: "Road / Bridge hazard",
    other: "Other urgent need",
    locMode: "Location method",
    gps: "Device GPS (opt-in)",
    pin: "Drop map pin (online + offline grid)",
    landmark: "Landmark / Cached Place",
    unknown: "Location unknown (send immediately)",
    getGps: "Use current GPS",
    landmarkLabel: "Landmark or area description",
    landmarkPh: "Street, school, bridge, or ward name",
    consent:
      "Privacy notice: Coordinates & voice clips stay private to your tracking secret locally until synced, and are accessible only to authorized Command reviewers (retained up to 30 days).",
    message: "What is happening?",
    messagePh: "Describe the situation in your own words (English, Marathi, or Hindi)",
    voiceLabel: "Voice message (optional · uploaded separately so text SOS never waits)",
    voiceStart: "Record voice note",
    voiceStop: "Stop recording",
    voiceClear: "Discard voice note",
    voiceUnavailable: "Microphone unavailable or permission denied. Text SOS still sends immediately.",
    headcount: "People needing help (leave blank if unknown)",
    danger: "Immediate danger to life reported",
    contact: "Optional contact preference",
    contactPh: "Optional callback number or note",
    extraNeeds: "Additional needs (select any that apply)",
    accessLabel: "Accessibility support needed (optional)",
    accessPh: "e.g. wheelchair, stretcher, medical device, elderly",
    onsetLabel: "When did this situation start? (optional)",
    submit: "Send SOS report",
    saveOffline: "Save SOS offline (PENDING until server confirms)",
    myReports: "My reports & delivery status",
    refresh: "Sync / Retry now",
    clear: "Wipe device data",
    empty: "No reports saved on this device yet.",
    pendingBadge: "PENDING · Unsent on device",
    deliveredBadge: "DELIVERED TO SERVER",
    queuedNote: "Saved in IndexedDB · NOT YET DELIVERED. Will retry automatically when connectivity returns.",
    noAutoDispatch: "Submission stores your request for human review; it does not confirm rescue team dispatch.",
    uploadAudioNow: "Upload deferred voice clip",
  },
  mr: {
    title: "मदतीची विनंती",
    subtitle: "ऑफलाइन-फर्स्ट PWA · पायलट डेस्क · बाह्य आपत्कालीन सेवांशी जोडलेले नाही.",
    online: "ऑनलाइन",
    offline: "ऑफलाइन · डिव्हाइसवर IndexedDB मध्ये सुरक्षित",
    installApp: "SOS अ‍ॅप इन्स्टॉल करा",
    lowBw: "कमी इंटरनेट (Low-bandwidth) मोड",
    lowBwHint: "नकाशा टाइल्स टाळते आणि ऑडिओ फाइल मुख्य मजकूर पोहोचल्यानंतर वेगळी पाठवते.",
    cachedGeo: "ऑफलाइन साठवलेली ठिकाणे व निवारा केंद्रे",
    syncGeo: "ऑफलाइन नकाशा माहिती अद्ययावत करा",
    noGeoCache: "अद्याप ऑफलाइन ठिकाणे साठवलेली नाहीत. एकदा ऑनलाइन येऊन माहिती जतन करा.",
    incidentOpt: "सक्रिय आपत्ती (ऐच्छिक)",
    incidentAuto: "सामान्य / मुख्य कक्ष नोंदणी",
    helpType: "कोणती मदत हवी आहे",
    evacuation: "बचाव / सुरक्षित स्थलांतर",
    medical: "वैद्यकीय आणीबाणी",
    supplies: "अन्न / पाणी / साहित्य",
    road_hazard: "रस्ता / पूल धोका",
    other: "इतर तातडीची गरज",
    locMode: "ठिकाण कळवण्याची पद्धत",
    gps: "GPS वापरून (परवानगीसह)",
    pin: "नकाशावर पिन लावा (ऑफलाइन ग्रिडसह)",
    landmark: "ठिकाणाचा संदर्भ / साठवलेली खूण",
    unknown: "ठिकाण माहिती नाही (त्वरित पाठवा)",
    getGps: "सध्याचे GPS घ्या",
    landmarkLabel: "जवळची खूण किंवा परिसराचे नाव",
    landmarkPh: "रस्ता, शाळा, पूल किंवा वॉर्डचे नाव",
    consent:
      "गोपनीयता सूचना: तुमचे GPS निर्देशांक व ध्वनी संदेश तुमच्या खाजगी ट्रॅकिंग कीद्वारे केवळ अधिकृत कमांड अधिकाऱ्यांसाठी ३० दिवसांपर्यंत सुरक्षित ठेवले जातात.",
    message: "नेमकी परिस्थिती काय आहे?",
    messagePh: "तुमच्या शब्दांत परिस्थिती लिहा (मराठी, हिंदी किंवा इंग्रजी)",
    voiceLabel: "ध्वनी संदेश (ऐच्छिक · मजकूर अहवाल थांबू नये म्हणून वेगळा पाठवला जातो)",
    voiceStart: "आवाज रेकॉर्ड करा",
    voiceStop: "रेकॉर्डिंग थांबवा",
    voiceClear: "रेकॉर्डिंग पुसा",
    voiceUnavailable: "मायक्रोफोन उपलब्ध नाही किंवा परवानगी नाकारली आहे. मजकूर अहवाल त्वरित पाठवता येईल.",
    headcount: "मदतीची गरज असलेले लोक (माहित नसल्यास रिकामे ठेवा)",
    danger: "तातडीचा जीवित धोका आहे",
    contact: "संपर्क पसंती (ऐच्छिक)",
    contactPh: "ऐच्छिक फोन नंबर किंवा टीप",
    extraNeeds: "इतर गरजा (लागू असलेले निवडा)",
    accessLabel: "प्रवेशयोग्यता / विशेष मदत (ऐच्छिक)",
    accessPh: "उदा. व्हीलचेअर, स्ट्रेचर, वृद्ध, औषधोपचार उपकरण",
    onsetLabel: "परिस्थिती केव्हा सुरू झाली? (ऐच्छिक)",
    submit: "मदत संदेश पाठवा",
    saveOffline: "ऑफलाइन जतन करा (सर्व्हर पुष्टीपर्यंत प्रलंबित)",
    myReports: "माझे अहवाल आणि स्थिती",
    refresh: "पुन्हा प्रयत्न / सिंक करा",
    clear: "डिव्हाइस डेटा पुसा",
    empty: "या डिव्हाइसवर अद्याप कोणताही अहवाल जतन केलेला नाही.",
    pendingBadge: "प्रलंबित (PENDING) · अद्याप पोहोचलेला नाही",
    deliveredBadge: "सर्व्हरवर प्राप्त (DELIVERED)",
    queuedNote: "IndexedDB मध्ये सुरक्षित · सर्व्हरची पावती मिळेपर्यंत पोहोचल्याची खात्री नाही. इंटरनेट आल्यावर आपोआप पाठवले जाईल.",
    noAutoDispatch: "अहवाल कमांड रिव्ह्यूसाठी नोंदवला जातो; पथक रवाना झाल्याची ही स्वयंचलित खात्री नाही.",
    uploadAudioNow: "प्रलंबित आवाज फाइल पाठवा",
  },
  hi: {
    title: "सहायता अनुरोध",
    subtitle: "ऑफ़लाइन-फर्स्ट PWA · पायलट डेस्क · बाहरी आपातकालीन सेवाओं से जुड़ा नहीं है।",
    online: "ऑनलाइन",
    offline: "ऑफ़लाइन · डिवाइस पर IndexedDB में सुरक्षित",
    installApp: "SOS ऐप इंस्टॉल करें",
    lowBw: "कम इंटरनेट (Low-bandwidth) मोड",
    lowBwHint: "भारी मानचित्र टाइल्स छोड़ता है और ऑडियो फ़ाइल को मुख्य SOS के बाद अलग से अपलोड करता है।",
    cachedGeo: "ऑफ़लाइन सहेजे गए स्थान और आश्रय केंद्र",
    syncGeo: "ऑफ़लाइन मानचित्र डेटा ताज़ा करें",
    noGeoCache: "अभी कोई ऑफ़लाइन स्थान सहेजा नहीं गया है। एक बार ऑनलाइन होकर सहेजें।",
    incidentOpt: "सक्रिय आपदा (वैकल्पिक)",
    incidentAuto: "सामान्य / मुख्य कक्ष पंजीकरण",
    helpType: "किस सहायता की आवश्यकता है",
    evacuation: "बचाव / सुरक्षित निकासी",
    medical: "चिकित्सा आपातकाल",
    supplies: "भोजन / पानी / सामग्री",
    road_hazard: "सड़क / पुल खतरा",
    other: "अन्य तत्काल आवश्यकता",
    locMode: "स्थान बताने का तरीका",
    gps: "डिवाइस GPS (अनुमति से)",
    pin: "मानचित्र पिन लगाएँ (ऑफ़लाइन ग्रिड सहित)",
    landmark: "स्थान / सहेजा गया लैंडमार्क",
    unknown: "स्थान ज्ञात नहीं (तुरंत भेजें)",
    getGps: "वर्तमान GPS प्राप्त करें",
    landmarkLabel: "नज़दीकी पहचान या क्षेत्र का नाम",
    landmarkPh: "सड़क, स्कूल, पुल या वार्ड का नाम",
    consent:
      "गोपनीयता सूचना: निर्देशांक और ध्वनि संदेश केवल अधिकृत कमांड समीक्षा के लिए (अधिकतम 30 दिन) सुरक्षित रखे जाते हैं।",
    message: "क्या स्थिति है?",
    messagePh: "अपनी भाषा में स्थिति लिखें (हिंदी, मराठी या अंग्रेज़ी)",
    voiceLabel: "आवाज़ संदेश (वैकल्पिक · टेक्स्ट SOS में देरी न हो इसलिए अलग अपलोड होता है)",
    voiceStart: "आवाज़ रिकॉर्ड करें",
    voiceStop: "रिकॉर्डिंग रोकें",
    voiceClear: "रिकॉर्डिंग हटाएँ",
    voiceUnavailable: "माइक्रोफ़ोन उपलब्ध नहीं है। टेक्स्ट SOS बिना रुके तुरंत भेजा जाएगा।",
    headcount: "प्रभावित लोगों की संख्या (अज्ञात होने पर खाली छोड़ें)",
    danger: "तत्काल जान का खतरा है",
    contact: "संपर्क विकल्प (वैकल्पिक)",
    contactPh: "वैकल्पिक फ़ोन नंबर या नोट",
    extraNeeds: "अतिरिक्त आवश्यकताएँ (जो लागू हों चुनें)",
    accessLabel: "सुगम्यता / विशेष सहायता (वैकल्पिक)",
    accessPh: "जैसे व्हीलचेयर, स्ट्रेचर, बुजुर्ग, चिकित्सा सहायता",
    onsetLabel: "यह स्थिति कब शुरू हुई? (वैकल्पिक)",
    submit: "SOS रिपोर्ट भेजें",
    saveOffline: "ऑफ़लाइन सहेजें (सर्वर पुष्टि तक लंबित)",
    myReports: "मेरी रिपोर्ट और डिलीवरी स्थिति",
    refresh: "पुनः प्रयास / सिंक करें",
    clear: "डिवाइस डेटा साफ़ करें",
    empty: "इस डिवाइस पर अभी कोई रिपोर्ट सहेजी नहीं गई है।",
    pendingBadge: "लंबित (PENDING) · डिवाइस पर सहेजी गई",
    deliveredBadge: "सर्वर पर प्राप्त (DELIVERED)",
    queuedNote: "IndexedDB में सहेजा गया · सर्वर पावती मिलने तक डिलीवरी की पुष्टि नहीं है। इंटरनेट आने पर स्वतः भेजा जाएगा।",
    noAutoDispatch: "रिपोर्ट केवल कमांड समीक्षा के लिए दर्ज होती है; यह बचाव दल रवाना होने की स्वचालित पुष्टि नहीं है।",
    uploadAudioNow: "लंबित आवाज़ क्लिप भेजें",
  },
};

function randomHex32(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(32)), (x) =>
    x.toString(16).padStart(2, "0"),
  ).join("");
}

function OfflinePinGrid({
  viewport,
  geoCache,
  pin,
  onPick,
}: {
  viewport: { lat: number; lon: number; zoom: number };
  geoCache: CitizenGeoCache | null;
  pin: { lat: number; lon: number } | null;
  onPick: (lat: number, lon: number, label?: string) => void;
}) {
  const minLon = viewport.lon - 0.05;
  const maxLon = viewport.lon + 0.05;
  const minLat = viewport.lat - 0.04;
  const maxLat = viewport.lat + 0.04;
  const W = 520;
  const H = 220;
  const px = (lon: number) => 24 + ((lon - minLon) / (maxLon - minLon)) * (W - 48);
  const py = (lat: number) => H - 24 - ((lat - minLat) / (maxLat - minLat)) * (H - 48);

  return (
    <div className="space-y-1">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="w-full h-52 rounded-xl border border-slate-300 bg-slate-50 cursor-crosshair touch-none"
        role="img"
        aria-label="Offline coordinate selector over cached landmarks"
        onClick={(e) => {
          const rect = e.currentTarget.getBoundingClientRect();
          const xNorm = Math.max(0, Math.min(1, ((e.clientX - rect.left) / rect.width) * W));
          const yNorm = Math.max(0, Math.min(1, ((e.clientY - rect.top) / rect.height) * H));
          const lon = minLon + ((xNorm - 24) / (W - 48)) * (maxLon - minLon);
          const lat = maxLat - ((yNorm - 24) / (H - 48)) * (maxLat - minLat);
          onPick(Number(lat.toFixed(6)), Number(lon.toFixed(6)));
        }}
      >
        <rect x={0} y={0} width={W} height={H} fill="#f8fafc" />
        {[0.25, 0.5, 0.75].map((f) => (
          <g key={f}>
            <line x1={W * f} y1={16} x2={W * f} y2={H - 16} stroke="#e2e8f0" strokeDasharray="3 3" />
            <line x1={16} y1={H * f} x2={W - 16} y2={H * f} stroke="#e2e8f0" strokeDasharray="3 3" />
          </g>
        ))}
        <text x={14} y={18} fontSize="11" fill="#334155" fontWeight="600">
          Offline / Low-Bandwidth Pin Grid (tap anywhere to drop GPS pin)
        </text>
        {(geoCache?.sites || []).map((s) => (
          <g key={s.id}>
            <circle cx={px(s.longitude)} cy={py(s.latitude)} r={5} fill="#0f766e" />
            <text x={px(s.longitude) + 7} y={py(s.latitude) + 3} fontSize="10" fill="#0f172a">
              {s.name}
            </text>
          </g>
        ))}
        {(geoCache?.communities || []).map((c) => (
          <g key={c.community_id}>
            <rect x={px(c.centroid_lon) - 4} y={py(c.centroid_lat) - 4} width={8} height={8} fill="#0284c7" />
            <text x={px(c.centroid_lon) + 7} y={py(c.centroid_lat) + 3} fontSize="10" fill="#0369a1">
              {c.name}
            </text>
          </g>
        ))}
        {pin && (
          <g>
            <circle cx={px(pin.lon)} cy={py(pin.lat)} r={7} fill="#e11d48" stroke="#ffffff" strokeWidth={2} />
            <text x={px(pin.lon) + 9} y={py(pin.lat) + 3} fontSize="10" fill="#9f1239" fontWeight="700">
              Selected Pin
            </text>
          </g>
        )}
      </svg>
    </div>
  );
}

export function Citizen({ viewport }: { viewport: { lat: number; lon: number; zoom: number } }) {
  const [lang, setLang] = useState<Lang>("en");
  const t = T[lang];

  const [online, setOnline] = useState<boolean>(typeof navigator !== "undefined" ? navigator.onLine : true);
  const [lowBw, setLowBw] = useState<boolean>(() => {
    const nav = navigator as Navigator & { connection?: { saveData?: boolean; effectiveType?: string } };
    return Boolean(nav.connection?.saveData || nav.connection?.effectiveType === "2g" || nav.connection?.effectiveType === "slow-2g");
  });
  const [installPrompt, setInstallPrompt] = useState<BeforeInstallPromptEvent | null>(null);
  const [geoCache, setGeoCache] = useState<CitizenGeoCache | null>(null);
  const [selectedIncidentId, setSelectedIncidentId] = useState("");

  const [rows, setRows] = useState<CitizenDraft[]>([]);
  const [quarantinedCount, setQuarantinedCount] = useState(0);
  const [helpType, setHelpType] = useState<CitizenDraft["help_type"]>("evacuation");
  const [locMode, setLocMode] = useState<CitizenDraft["location_mode"]>("landmark");
  const [landmark, setLandmark] = useState("");
  const [coords, setCoords] = useState<{ lat: number; lon: number; accuracy_m: number | null; observed_at: string } | null>(null);
  const [locError, setLocError] = useState("");
  const [message, setMessage] = useState("");
  const [headcount, setHeadcount] = useState("");
  const [danger, setDanger] = useState(false);
  const [contactPref, setContactPref] = useState("");
  const [extraNeeds, setExtraNeeds] = useState<string[]>([]);
  const [accessSupport, setAccessSupport] = useState("");
  const [onsetAt, setOnsetAt] = useState("");

  // Voice recording state (stored in IndexedDB and uploaded separately after SOS receipt)
  const [recording, setRecording] = useState(false);
  const [recordSec, setRecordSec] = useState(0);
  const [voiceDraft, setVoiceDraft] = useState<{ blob: Blob; mime_type: string; duration_s: number; url: string } | null>(null);
  const [voiceErr, setVoiceErr] = useState("");
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<BlobPart[]>([]);
  const recordTimerRef = useRef<number | null>(null);

  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const rowsRef = useRef<CitizenDraft[]>([]);
  const lockRef = useRef(false);
  const lastSubmitSignatureRef = useRef<{ sig: string; at: number } | null>(null);

  const refreshFromIdb = useCallback(async () => {
    const items = await loadCitizenDrafts();
    rowsRef.current = items;
    setRows(items);
  }, []);

  const refreshGeoCache = useCallback(async () => {
    const cached = await loadGeoCache();
    if (cached) setGeoCache(cached);
    if (!navigator.onLine) return;
    try {
      const fresh = await api<CitizenGeoCache>("citizen/geo-cache");
      await saveGeoCache(fresh);
      setGeoCache(fresh);
    } catch {
      // Keep last cached geo silently when offline
    }
  }, []);

  const uploadSingleAudio = useCallback(
    async (item: CitizenDraft) => {
      if (!item.report_id || item.audio_uploaded) return;
      const rec = await loadAudioBlob(item.idempotency_key);
      if (!rec) return;
      const fd = new FormData();
      fd.append("tracking_secret", item.tracking_secret);
      fd.append("idempotency_key", `aud_${item.idempotency_key}`);
      if (rec.duration_s != null) fd.append("duration_s", String(rec.duration_s));
      fd.append("file", rec.blob, `sos-voice.${rec.mime_type.includes("ogg") ? "ogg" : "webm"}`);
      await api(`reports/${encodeURIComponent(item.report_id)}/audio`, { formData: fd });
      await deleteAudioBlob(item.idempotency_key);
      await saveCitizenDraft({
        ...item,
        audio_uploaded: true,
        audio_error: null,
      });
      await refreshFromIdb();
    },
    [refreshFromIdb],
  );

  const lowBwRef = useRef(lowBw);
  lowBwRef.current = lowBw;

  const syncQueue = useCallback(
    async (added?: CitizenDraft, options?: { forceAudio?: boolean }) => {
      if (lockRef.current) return;
      lockRef.current = true;
      setBusy(true);
      setNote("");
      try {
        if (added) {
          await saveCitizenDraft(added);
          await refreshFromIdb();
        }
        if (!navigator.onLine) {
          setNote(T[lang].offline);
          return;
        }
        const ordered = [...rowsRef.current].sort((a, b) => Number(!!a.report_id) - Number(!!b.report_id));
        for (const item of ordered) {
          if (!item.report_id) {
            const attemptNum = Number(item.retry_count || 0) + 1;
            const sending: CitizenDraft = {
              ...item,
              local_state: "sending",
              retry_count: attemptNum,
              last_attempt_at: new Date().toISOString(),
            };
            await saveCitizenDraft(sending);
            await refreshFromIdb();
            try {
              const res = await api<{ id: string; status: string; received_at: string }>("reports", {
                body: {
                  idempotency_key: item.idempotency_key,
                  tracking_secret: item.tracking_secret,
                  incident_id: item.incident_id || null,
                  help_type: item.help_type,
                  message: item.message,
                  headcount: item.headcount,
                  danger_reported: item.danger_reported,
                  contact_pref: item.contact_pref,
                  location_mode: item.location_mode,
                  landmark: item.landmark,
                  latitude: item.latitude,
                  longitude: item.longitude,
                  accuracy_m: item.accuracy_m,
                  observed_at: item.observed_at,
                  submission_channel: "mobile",
                  source_language: item.source_language || "en",
                  additional_needs: item.additional_needs || [],
                  onset_at: item.onset_at || null,
                  onset_confidence: item.onset_at ? "reported" : "unknown",
                  accessibility_support: item.accessibility_support || null,
                  low_bandwidth: Boolean(item.low_bandwidth),
                  offline_queued: Boolean(item.offline_queued),
                  client_queued_at: item.client_queued_at || item.created_at,
                },
              });
              const updated: CitizenDraft = {
                ...sending,
                local_state: "received",
                citizen_stage: "received",
                report_id: res.id,
                received_at: res.received_at,
                last_error: null,
                next_retry_at: null,
              };
              await saveCitizenDraft(updated);
              await refreshFromIdb();
              if (updated.has_audio && (!lowBwRef.current || options?.forceAudio)) {
                try {
                  await uploadSingleAudio(updated);
                } catch (audEx) {
                  await saveCitizenDraft({
                    ...updated,
                    audio_error: audEx instanceof Error ? audEx.message : "Voice upload deferred",
                  });
                  await refreshFromIdb();
                }
              }
            } catch (sendEx) {
              const backoffSec = Math.min(300, 5 * Math.pow(2, Math.min(6, attemptNum - 1)));
              await saveCitizenDraft({
                ...sending,
                local_state: "queued",
                last_error: sendEx instanceof Error ? sendEx.message : "Network unavailable",
                next_retry_at: new Date(Date.now() + backoffSec * 1000).toISOString(),
              });
              await refreshFromIdb();
              throw sendEx;
            }
          } else {
            if (item.has_audio && !item.audio_uploaded && (!lowBwRef.current || options?.forceAudio)) {
              try {
                await uploadSingleAudio(item);
              } catch (audEx) {
                await saveCitizenDraft({
                  ...item,
                  audio_error: audEx instanceof Error ? audEx.message : "Voice upload deferred",
                });
              }
            }
            const trk = await api<{
              id: string;
              status: CitizenDraft["local_state"];
              citizen_stage?: string | null;
              mission_status: string | null;
              assignment_status: string | null;
            }>("track", { body: { tracking_secret: item.tracking_secret } });
            await saveCitizenDraft({
              ...item,
              local_state: trk.status,
              citizen_stage: trk.citizen_stage || trk.status,
              mission_status: trk.mission_status,
              assignment_status: trk.assignment_status,
            });
            await refreshFromIdb();
          }
        }
      } catch (e) {
        setNote(e instanceof Error ? e.message : "Network unavailable. Pending reports remain saved on this device.");
        for (const item of rowsRef.current) {
          if (item.local_state === "sending") {
            await saveCitizenDraft({ ...item, local_state: "queued" });
          }
        }
        await refreshFromIdb();
      } finally {
        lockRef.current = false;
        setBusy(false);
      }
    },
    [lang, refreshFromIdb, uploadSingleAudio],
  );

  const syncQueueRef = useRef(syncQueue);
  syncQueueRef.current = syncQueue;

  useEffect(() => {
    const qCount = quarantineOldDrillQueue();
    if (qCount > 0) setQuarantinedCount(qCount);
    void refreshGeoCache();
    void refreshFromIdb().then(() => {
      if (navigator.onLine && rowsRef.current.length > 0) void syncQueueRef.current();
    });

    const onOnline = () => {
      setOnline(true);
      void refreshGeoCache();
      void syncQueueRef.current();
    };
    const onOffline = () => setOnline(false);
    const onBip = (e: Event) => {
      e.preventDefault();
      setInstallPrompt(e as BeforeInstallPromptEvent);
    };
    const onSwMsg = (e: MessageEvent) => {
      if (e.data?.type === "SYNC_SOS_QUEUE") void syncQueueRef.current();
    };

    const timer = setInterval(() => {
      if (navigator.onLine && rowsRef.current.length > 0) void syncQueueRef.current();
    }, 15000);

    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    window.addEventListener("beforeinstallprompt", onBip);
    navigator.serviceWorker?.addEventListener("message", onSwMsg);

    let ws: WebSocket | null = null;
    const latestWithId = rowsRef.current.find((r) => r.report_id && r.local_state !== "resolved");
    if (latestWithId?.tracking_secret && navigator.onLine) {
      const proto = location.protocol === "https:" ? "wss://" : "ws://";
      ws = new WebSocket(`${proto}${location.host}/api/ws/citizen`);
      ws.onopen = () => {
        ws?.send(JSON.stringify({ tracking_secret: latestWithId.tracking_secret }));
      };
      ws.onmessage = () => {
        void syncQueueRef.current();
      };
    }

    return () => {
      clearInterval(timer);
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
      window.removeEventListener("beforeinstallprompt", onBip);
      navigator.serviceWorker?.removeEventListener("message", onSwMsg);
      ws?.close();
    };
  }, [refreshFromIdb, refreshGeoCache]);

  function requestGps() {
    setLocError("");
    if (!navigator.geolocation) {
      setLocError("Geolocation is unavailable in this browser. Choose map pin, landmark, or unknown.");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setCoords({
          lat: Number(pos.coords.latitude.toFixed(6)),
          lon: Number(pos.coords.longitude.toFixed(6)),
          accuracy_m: Math.round(pos.coords.accuracy),
          observed_at: new Date(pos.timestamp).toISOString(),
        });
      },
      (err) => {
        setLocError(`Location unavailable (${err.message}). Submit with landmark or location unknown.`);
      },
      { enableHighAccuracy: true, timeout: 8000, maximumAge: 60000 },
    );
  }

  async function toggleVoiceRecording() {
    setVoiceErr("");
    if (recording && recorderRef.current) {
      recorderRef.current.stop();
      setRecording(false);
      if (recordTimerRef.current) clearInterval(recordTimerRef.current);
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setVoiceErr(t.voiceUnavailable);
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
        ? "audio/webm;codecs=opus"
        : MediaRecorder.isTypeSupported("audio/ogg")
          ? "audio/ogg"
          : "audio/webm";
      const rec = new MediaRecorder(stream, { mimeType: mime, audioBitsPerSecond: 24000 });
      chunksRef.current = [];
      const started = Date.now();
      setRecordSec(0);
      rec.ondataavailable = (ev) => {
        if (ev.data.size > 0) chunksRef.current.push(ev.data);
      };
      rec.onstop = () => {
        stream.getTracks().forEach((tr) => tr.stop());
        const dur = Math.max(0.5, (Date.now() - started) / 1000);
        const blob = new Blob(chunksRef.current, { type: mime.split(";")[0] });
        if (voiceDraft?.url) URL.revokeObjectURL(voiceDraft.url);
        setVoiceDraft({
          blob,
          mime_type: mime.split(";")[0],
          duration_s: Number(dur.toFixed(1)),
          url: URL.createObjectURL(blob),
        });
      };
      rec.start(500);
      recorderRef.current = rec;
      setRecording(true);
      recordTimerRef.current = window.setInterval(() => {
        const s = Math.floor((Date.now() - started) / 1000);
        setRecordSec(s);
        if (s >= 60) {
          rec.stop();
          setRecording(false);
          if (recordTimerRef.current) clearInterval(recordTimerRef.current);
        }
      }, 500);
    } catch {
      setVoiceErr(t.voiceUnavailable);
    }
  }

  const canSubmit =
    Boolean(message.trim()) &&
    (locMode === "unknown" ||
      (locMode === "landmark" && Boolean(landmark.trim())) ||
      ((locMode === "gps" || locMode === "pin") && coords !== null));

  const pendingCount = rows.filter((r) => !r.report_id).length;
  const effectiveViewport = geoCache?.viewport || viewport;
  const cachedPlaces = [
    ...(geoCache?.communities || []).map((c) => ({
      key: `com_${c.community_id}`,
      label: `${c.name} (Community)`,
      lat: c.centroid_lat,
      lon: c.centroid_lon,
      incId: c.incident_id,
    })),
    ...(geoCache?.sites || []).map((s) => ({
      key: `site_${s.id}`,
      label: `${s.name} (${s.site_type})`,
      lat: s.latitude,
      lon: s.longitude,
      incId: s.incident_id,
    })),
  ];

  return (
    <div className="space-y-4">
      <div className="panel space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span
              className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold ${
                online ? "bg-emerald-100 text-emerald-900" : "bg-amber-100 text-amber-950"
              }`}
            >
              {online ? <Wifi size={14} /> : <WifiOff size={14} />}
              {online ? t.online : t.offline}
            </span>
            {pendingCount > 0 && (
              <span className="inline-flex items-center gap-1 rounded-full px-3 py-1 text-xs font-semibold bg-rose-100 text-rose-900">
                <Clock size={13} />
                {pendingCount} {t.pendingBadge}
              </span>
            )}
            <label className="inline-flex items-center gap-1.5 text-xs bg-slate-100 px-2.5 py-1 rounded-full cursor-pointer">
              <input type="checkbox" checked={lowBw} onChange={(e) => setLowBw(e.target.checked)} />
              <Zap size={13} />
              {t.lowBw}
            </label>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {installPrompt && (
              <button
                type="button"
                className="primary inline-flex items-center gap-1.5 text-xs"
                onClick={() => {
                  void installPrompt.prompt();
                  void installPrompt.userChoice.then(() => setInstallPrompt(null));
                }}
              >
                <Download size={14} />
                {t.installApp}
              </button>
            )}
            <div className="flex gap-1.5" role="group" aria-label="Language selection">
              {(
                [
                  ["en", "English"],
                  ["mr", "मराठी"],
                  ["hi", "हिन्दी"],
                ] as const
              ).map(([code, label]) => (
                <button
                  key={code}
                  type="button"
                  className={lang === code ? "primary text-xs" : "text-xs"}
                  onClick={() => setLang(code)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
        </div>
        {lowBw && <div className="text-xs text-slate-600">{t.lowBwHint}</div>}
        {quarantinedCount > 0 && (
          <div className="chip">Quarantined {quarantinedCount} legacy exercise draft(s) — never replayed</div>
        )}
      </div>

      <div className="grid md:grid-cols-2 gap-5">
        <form
          className="panel space-y-3"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!canSubmit) return;
            const sig = `${helpType}|${locMode}|${landmark.trim()}|${message.trim()}`;
            const prev = lastSubmitSignatureRef.current;
            if (prev && prev.sig === sig && Date.now() - prev.at < 8000) {
              setNote("Duplicate tap ignored — this SOS is already saved in your queue.");
              return;
            }
            lastSubmitSignatureRef.current = { sig, at: Date.now() };

            const now = new Date();
            const exp = new Date(now.getTime() + 30 * 86400 * 1000);
            const idem = randomHex32();
            const hasAudio = Boolean(voiceDraft);
            if (voiceDraft) {
              await saveAudioBlob({
                idempotency_key: idem,
                blob: voiceDraft.blob,
                mime_type: voiceDraft.mime_type,
                duration_s: voiceDraft.duration_s,
                size_bytes: voiceDraft.blob.size,
                created_at: now.toISOString(),
              });
            }
            const draft: CitizenDraft = {
              idempotency_key: idem,
              tracking_secret: randomHex32(),
              incident_id: selectedIncidentId || null,
              help_type: helpType,
              message: message.trim(),
              headcount: headcount.trim() === "" ? null : Math.max(0, Number(headcount)),
              danger_reported: danger,
              contact_pref: contactPref.trim() || null,
              location_mode: locMode,
              landmark: locMode === "landmark" || locMode === "pin" ? landmark.trim() || null : null,
              latitude: locMode === "gps" || locMode === "pin" ? coords?.lat ?? null : null,
              longitude: locMode === "gps" || locMode === "pin" ? coords?.lon ?? null : null,
              accuracy_m: locMode === "gps" ? coords?.accuracy_m ?? null : null,
              observed_at: locMode === "gps" || locMode === "pin" ? coords?.observed_at ?? now.toISOString() : null,
              source_language: lang,
              additional_needs: extraNeeds,
              onset_at: onsetAt ? new Date(onsetAt).toISOString() : null,
              onset_confidence: onsetAt ? "reported" : "unknown",
              accessibility_support: accessSupport.trim() || null,
              low_bandwidth: lowBw,
              offline_queued: !navigator.onLine,
              client_queued_at: now.toISOString(),
              retry_count: 0,
              has_audio: hasAudio,
              audio_uploaded: false,
              audio_duration_s: voiceDraft?.duration_s ?? null,
              audio_size_bytes: voiceDraft?.blob.size ?? null,
              local_state: "queued",
              created_at: now.toISOString(),
              expires_at: exp.toISOString(),
            };

            if ("serviceWorker" in navigator) {
              navigator.serviceWorker.ready
                .then((reg) => {
                  const syncReg = reg as ServiceWorkerRegistration & {
                    sync?: { register: (tag: string) => Promise<void> };
                  };
                  return syncReg.sync?.register("drishti-sos-sync");
                })
                .catch(() => {});
            }

            setMessage("");
            setHeadcount("");
            setDanger(false);
            setContactPref("");
            setExtraNeeds([]);
            setAccessSupport("");
            setOnsetAt("");
            if (voiceDraft?.url) URL.revokeObjectURL(voiceDraft.url);
            setVoiceDraft(null);
            await syncQueue(draft);
          }}
        >
          <div className="row">
            <h2>{t.title}</h2>
            <span className="chip">Pilot · Non-dispatch</span>
          </div>
          <p className="text-xs text-slate-600">{t.subtitle}</p>

          {(geoCache?.incidents || []).length > 0 && (
            <label>
              {t.incidentOpt}
              <select value={selectedIncidentId} onChange={(e) => setSelectedIncidentId(e.target.value)}>
                <option value="">{t.incidentAuto}</option>
                {(geoCache?.incidents || []).map((inc) => (
                  <option key={inc.id} value={inc.id}>
                    {inc.title} ({inc.area_name} · {inc.severity})
                  </option>
                ))}
              </select>
            </label>
          )}

          <label>
            {t.helpType}
            <select value={helpType} onChange={(e) => setHelpType(e.target.value as CitizenDraft["help_type"])}>
              <option value="evacuation">{t.evacuation}</option>
              <option value="medical">{t.medical}</option>
              <option value="supplies">{t.supplies}</option>
              <option value="road_hazard">{t.road_hazard}</option>
              <option value="other">{t.other}</option>
            </select>
          </label>

          <label>
            <span className="flex items-center gap-2">
              <MapPin size={16} />
              {t.locMode}
            </span>
            <select
              value={locMode}
              onChange={(e) => {
                setLocMode(e.target.value as CitizenDraft["location_mode"]);
                setLocError("");
                setCoords(null);
              }}
            >
              <option value="landmark">{t.landmark}</option>
              <option value="gps">{t.gps}</option>
              <option value="pin">{t.pin}</option>
              <option value="unknown">{t.unknown}</option>
            </select>
          </label>

          {locMode === "gps" && (
            <div className="space-y-2">
              <button type="button" onClick={requestGps} className="inline-flex items-center gap-2">
                <Navigation size={15} />
                {t.getGps}
              </button>
              {coords && (
                <div className="notice">
                  GPS fix: {coords.lat}, {coords.lon} (±{coords.accuracy_m ?? "?"} m at {formatIST(coords.observed_at)})
                </div>
              )}
              {locError && (
                <p role="alert" className="text-amber-800 text-xs">
                  {locError}
                </p>
              )}
            </div>
          )}

          {locMode === "pin" && (
            <div className="space-y-2">
              {online && !lowBw ? (
                <MapLibreView
                  viewport={effectiveViewport}
                  pin={coords ? { lat: coords.lat, lon: coords.lon } : null}
                  onPickPin={(lat, lon) => setCoords({ lat, lon, accuracy_m: null, observed_at: new Date().toISOString() })}
                  heightClass="h-56"
                />
              ) : (
                <OfflinePinGrid
                  viewport={effectiveViewport}
                  geoCache={geoCache}
                  pin={coords ? { lat: coords.lat, lon: coords.lon } : null}
                  onPick={(lat, lon) => setCoords({ lat, lon, accuracy_m: null, observed_at: new Date().toISOString() })}
                />
              )}
              <div className="notice">
                {coords
                  ? `Pinned: ${coords.lat}, ${coords.lon} (${formatIST(coords.observed_at)})`
                  : "Tap the map to place a pin. Missing pins are never guessed."}
              </div>
            </div>
          )}

          {(locMode === "landmark" || locMode === "pin") && (
            <div className="space-y-2">
              <label>
                {t.landmarkLabel}
                <input
                  required={locMode === "landmark"}
                  maxLength={200}
                  placeholder={t.landmarkPh}
                  value={landmark}
                  onChange={(e) => setLandmark(e.target.value)}
                />
              </label>
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-2.5 space-y-1.5 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-slate-700">
                    {t.cachedGeo} {geoCache?.cached_at ? `(${formatIST(geoCache.cached_at)})` : ""}
                  </span>
                  <button type="button" onClick={() => void refreshGeoCache()} className="text-xs px-2 py-0.5">
                    {t.syncGeo}
                  </button>
                </div>
                {cachedPlaces.length === 0 ? (
                  <div className="text-slate-500">{t.noGeoCache}</div>
                ) : (
                  <div className="flex flex-wrap gap-1.5">
                    {cachedPlaces.slice(0, 8).map((p) => (
                      <button
                        key={p.key}
                        type="button"
                        className="text-xs px-2 py-1 rounded-lg border border-slate-300 bg-white hover:bg-slate-100"
                        onClick={() => {
                          setLandmark(p.label);
                          if (p.incId && !selectedIncidentId) setSelectedIncidentId(p.incId);
                          if (locMode === "pin") {
                            setCoords({ lat: p.lat, lon: p.lon, accuracy_m: null, observed_at: new Date().toISOString() });
                          }
                        }}
                      >
                        {p.label}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}

          {(locMode === "gps" || locMode === "pin") && coords && (
            <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">{t.consent}</div>
          )}

          <label>
            {t.message}
            <textarea
              required
              rows={3}
              maxLength={1000}
              placeholder={t.messagePh}
              value={message}
              onChange={(e) => setMessage(e.target.value)}
            />
          </label>

          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-2 text-xs">
            <div className="font-semibold text-slate-800">{t.voiceLabel}</div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => void toggleVoiceRecording()}
                className={`inline-flex items-center gap-1.5 ${recording ? "warn" : ""}`}
              >
                {recording ? <Square size={14} /> : <Mic size={14} />}
                {recording ? `${t.voiceStop} (${recordSec}s / 60s)` : t.voiceStart}
              </button>
              {voiceDraft && (
                <>
                  <span className="chip inline-flex items-center gap-1">
                    <Volume2 size={13} />
                    {voiceDraft.duration_s}s ({(voiceDraft.blob.size / 1024).toFixed(1)} KB)
                  </span>
                  <button
                    type="button"
                    onClick={() => {
                      URL.revokeObjectURL(voiceDraft.url);
                      setVoiceDraft(null);
                    }}
                  >
                    {t.voiceClear}
                  </button>
                </>
              )}
            </div>
            {voiceDraft && <audio controls className="w-full h-8" src={voiceDraft.url} />}
            {voiceErr && <div className="text-amber-800">{voiceErr}</div>}
          </div>

          <div className="grid sm:grid-cols-2 gap-3">
            <label>
              {t.headcount}
              <input
                type="number"
                min={0}
                max={10000}
                placeholder="Unknown"
                value={headcount}
                onChange={(e) => setHeadcount(e.target.value)}
              />
            </label>
            <label>
              {t.contact}
              <input maxLength={200} placeholder={t.contactPh} value={contactPref} onChange={(e) => setContactPref(e.target.value)} />
            </label>
          </div>

          <div className="space-y-1">
            <span className="text-xs font-medium text-slate-700">{t.extraNeeds}</span>
            <div className="flex flex-wrap gap-2 text-xs">
              {(["evacuation", "medical_request", "food", "water", "shelter", "blocked_access"] as const).map((nc) => (
                <label key={nc} className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1">
                  <input
                    type="checkbox"
                    checked={extraNeeds.includes(nc)}
                    onChange={(e) =>
                      setExtraNeeds((prev) => (e.target.checked ? [...prev, nc] : prev.filter((x) => x !== nc)))
                    }
                  />
                  {nc.replace("_", " ")}
                </label>
              ))}
            </div>
          </div>

          <div className="grid sm:grid-cols-2 gap-3">
            <label>
              {t.accessLabel}
              <input maxLength={200} placeholder={t.accessPh} value={accessSupport} onChange={(e) => setAccessSupport(e.target.value)} />
            </label>
            <label>
              {t.onsetLabel}
              <input type="datetime-local" value={onsetAt} onChange={(e) => setOnsetAt(e.target.value)} />
            </label>
          </div>

          <label className="flex items-center gap-2">
            <input type="checkbox" checked={danger} onChange={(e) => setDanger(e.target.checked)} />
            <span className="inline-flex items-center gap-1.5 text-rose-800 font-semibold">
              <ShieldAlert size={15} />
              {t.danger}
            </span>
          </label>

          <button className="primary flex items-center justify-center w-full gap-2" disabled={busy || !canSubmit}>
            <Send size={16} />
            {online ? t.submit : t.saveOffline}
          </button>
          <div className="text-xs text-slate-500 text-center">{t.noAutoDispatch}</div>
        </form>

        <section className="panel space-y-3">
          <div className="row">
            <h2>{t.myReports}</h2>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => void syncQueue()}
                disabled={busy}
                className="inline-flex gap-1.5 items-center text-xs"
              >
                <RefreshCcw size={14} />
                {t.refresh}
              </button>
              {rows.length > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    void clearCitizenDeviceData().then(refreshFromIdb);
                  }}
                  className="inline-flex gap-1.5 items-center text-xs warn"
                >
                  <Trash2 size={14} />
                  {t.clear}
                </button>
              )}
            </div>
          </div>
          {note && (
            <p role="alert" className="text-amber-800 text-xs">
              {note}
            </p>
          )}
          {!rows.length ? (
            <div className="notice">{t.empty}</div>
          ) : (
            <div className="space-y-3" aria-live="polite">
              {rows.map((r) => (
                <article key={r.idempotency_key} className="border-t border-slate-100 pt-3 space-y-1.5 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <strong className="capitalize text-sm">{r.help_type.replace("_", " ")}</strong>
                    <span
                      className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 font-semibold ${
                        r.report_id ? "bg-emerald-100 text-emerald-900" : "bg-amber-100 text-amber-950"
                      }`}
                    >
                      {r.report_id ? <CheckCircle2 size={13} /> : <Clock size={13} />}
                      {r.report_id ? `${t.deliveredBadge} (${r.citizen_stage || r.local_state})` : t.pendingBadge}
                    </span>
                  </div>
                  <p className="break-words text-sm text-slate-900">{r.message}</p>
                  {r.landmark && <div className="text-slate-600">Landmark: {r.landmark}</div>}
                  {!r.report_id && (
                    <div className="notice space-y-1">
                      <div>{t.queuedNote}</div>
                      <div className="text-slate-600">
                        Attempts: {r.retry_count || 0}
                        {r.last_error ? ` · Last error: ${r.last_error}` : ""}
                        {r.next_retry_at ? ` · Next retry: ${formatIST(r.next_retry_at)}` : ""}
                      </div>
                    </div>
                  )}
                  {r.report_id && (
                    <div className="notice space-y-1">
                      <div>
                        Report ID: <code>{r.report_id}</code> · Stage: <strong>{r.citizen_stage || r.local_state}</strong> · Received:{" "}
                        {formatIST(r.received_at)}
                      </div>
                      {(r.mission_status || r.assignment_status) && (
                        <div>
                          {r.mission_status ? `Mission: ${r.mission_status}` : ""}
                          {r.assignment_status ? ` · Assignment: ${r.assignment_status} (subject to human verification)` : ""}
                        </div>
                      )}
                      {r.has_audio && (
                        <div className="flex flex-wrap items-center gap-2 pt-1">
                          <span className="chip">
                            Voice note: {r.audio_uploaded ? "Uploaded to server" : "Pending separate upload"}
                          </span>
                          {!r.audio_uploaded && online && (
                            <button
                              type="button"
                              className="text-xs px-2 py-0.5"
                              onClick={() => void uploadSingleAudio(r)}
                            >
                              {t.uploadAudioNow}
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  )}
                </article>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
