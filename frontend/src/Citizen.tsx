import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight,
  Bell,
  Building2,
  Cloud,
  FileText,
  Home,
  Map as MapIcon,
  MapPin,
  Mic,
  MoreHorizontal,
  Send,
  ShieldAlert,
  Square,
  Users,
  Volume2,
} from "lucide-react";
import {
  ApiError,
  api,
  clearCitizenDeviceData,
  clearReceivedHistoryOnly,
  deleteAudioBlob,
  deleteCitizenDraft,
  formatIST,
  isStorageQuotaError,
  loadAudioBlob,
  loadCitizenDrafts,
  loadGeoCache,
  quarantineOldDrillQueue,
  saveAudioBlob,
  saveCitizenDraft,
  saveGeoCache,
  shortLocalRef,
  type CitizenDraft,
  type CitizenGeoCache,
  type TrackReportResponse,
} from "./client";
import type { LocalLandmarkOption } from "./map/MapView";
import { CitizenLocationPicker } from "./citizen/CitizenLocationPicker";
import { CitizenAreaMap } from "./citizen/CitizenAreaMap";
import { CitizenHazardView } from "./citizen/CitizenHazardView";
import { CitizenMoreView } from "./citizen/CitizenMoreView";
import {
  CitizenAlertDetail,
  CitizenAlertsList,
  CitizenShelterDetail,
  CitizenSheltersDirectory,
} from "./citizen/CitizenPublicViews";
import type { AlertFilter } from "./citizen/publicFeedsLogic";
import {
  CitizenOfflineQueue,
  CitizenReceiptDetail,
  CitizenReportsList,
  type ReportsListFilter,
} from "./citizen/CitizenReportViews";
import {
  applyCitizenAccessibilityPrefs,
  buildReportApiBody,
  CITIZEN_TEXT,
  createDraftFromForm,
  deliveryStatusLabel,
  getDeliveryStatus,
  INITIAL_CITIZEN_FORM,
  isPermanentValidationStatus,
  loadCitizenPrefs,
  MAX_REPORT_CHARS,
  mergeTrackResponse,
  rescueStatusSummary,
  saveCitizenPrefs,
  sortReportsPendingFirst,
  validateCitizenForm,
  type CitizenFormDraft,
  type CitizenLang,
  type CitizenPreferences,
  type CitizenSubView,
} from "./citizen/citizenLogic";
import {
  ErrorState,
  LanguagePicker,
  StatusStrip,
} from "./shared";

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
}

export function Citizen({
  viewport,
  walkthroughActive = false,
  subView = "home",
  onSubViewChange,
}: {
  viewport: { lat: number; lon: number; zoom: number };
  walkthroughActive?: boolean;
  subView?: CitizenSubView;
  onSubViewChange?: (sv: CitizenSubView) => void;
}) {
  const [prefs, setPrefs] = useState<CitizenPreferences>(() => {
    const lowNet =
      typeof navigator !== "undefined" &&
      Boolean(
        (navigator as Navigator & { connection?: { saveData?: boolean; effectiveType?: string } }).connection?.saveData ||
          (navigator as Navigator & { connection?: { effectiveType?: string } }).connection?.effectiveType === "2g" ||
          (navigator as Navigator & { connection?: { effectiveType?: string } }).connection?.effectiveType === "slow-2g",
      );
    return loadCitizenPrefs(lowNet);
  });
  const lang = prefs.lang;
  const lowBw = prefs.lowDataMode;
  const t = CITIZEN_TEXT[lang];

  const updatePrefs = useCallback((patch: Partial<CitizenPreferences>) => {
    setPrefs((prev) => {
      const next = { ...prev, ...patch };
      saveCitizenPrefs(next);
      applyCitizenAccessibilityPrefs(next);
      return next;
    });
  }, []);

  const setLang = useCallback((nextLang: CitizenLang) => updatePrefs({ lang: nextLang }), [updatePrefs]);

  useEffect(() => {
    applyCitizenAccessibilityPrefs(prefs);
  }, [prefs]);

  const [online, setOnline] = useState<boolean>(typeof navigator !== "undefined" ? navigator.onLine : true);
  const [wsConnected, setWsConnected] = useState(false);
  const [installPrompt, setInstallPrompt] = useState<BeforeInstallPromptEvent | null>(null);
  const [geoCache, setGeoCache] = useState<CitizenGeoCache | null>(null);

  const [rows, setRows] = useState<CitizenDraft[]>([]);
  const [quarantinedCount, setQuarantinedCount] = useState(0);
  const [storageError, setStorageError] = useState("");
  const [note, setNote] = useState("");

  // Persistent form state survives language changes & location picker roundtrips
  const [form, setForm] = useState<CitizenFormDraft>(INITIAL_CITIZEN_FORM);
  const [editingDraftKey, setEditingDraftKey] = useState<string | null>(null);
  const [showMoreDetails, setShowMoreDetails] = useState(false);
  const [submitErrors, setSubmitErrors] = useState<string[]>([]);
  const [recentAckId, setRecentAckId] = useState<string | null>(null);

  // Reports list filter & detail selection (never stored in URL!)
  const [listFilter, setListFilter] = useState<ReportsListFilter>("all");
  const [selectedDetailKey, setSelectedDetailKey] = useState<string>("");
  const [alertFilter, setAlertFilter] = useState<AlertFilter>("current");
  const [selectedOfficialAlertId, setSelectedOfficialAlertId] = useState<string>("");
  const [selectedAlertVersionId, setSelectedAlertVersionId] = useState<string>("");
  const [selectedShelterId, setSelectedShelterId] = useState<string>("");
  const [mapFocusFacilityId, setMapFocusFacilityId] = useState<string | null>(null);
  const reportsScrollRef = useRef<number>(0);

  // Voice recording state (requested only when user taps record)
  const [recording, setRecording] = useState(false);
  const [recordSec, setRecordSec] = useState(0);
  const [voiceDraft, setVoiceDraft] = useState<{ blob: Blob; mime_type: string; duration_s: number; url: string } | null>(null);
  const [voiceErr, setVoiceErr] = useState("");
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<BlobPart[]>([]);
  const recordTimerRef = useRef<number | null>(null);

  const [busy, setBusy] = useState(false);
  const [retryingKeys, setRetryingKeys] = useState<Set<string>>(new Set());

  const rowsRef = useRef<CitizenDraft[]>([]);
  const inFlightKeysRef = useRef<Set<string>>(new Set());
  const batchSyncLockRef = useRef(false);
  const submitTapGuardRef = useRef(false);
  const lowBwRef = useRef(lowBw);
  lowBwRef.current = lowBw;

  const navigateView = useCallback(
    (next: CitizenSubView) => {
      if (subView === "reports" && next === "detail") {
        reportsScrollRef.current = window.scrollY;
      }
      onSubViewChange?.(next);
    },
    [onSubViewChange, subView],
  );

  useEffect(() => {
    if (subView === "reports" && reportsScrollRef.current > 0) {
      window.scrollTo({ top: reportsScrollRef.current, behavior: "auto" });
    }
  }, [subView]);

  const refreshFromIdb = useCallback(async () => {
    try {
      const items = await loadCitizenDrafts();
      rowsRef.current = items;
      setRows(items);
      setStorageError("");
    } catch (ex) {
      setStorageError(
        isStorageQuotaError(ex)
          ? "Browser IndexedDB storage is full or unavailable."
          : ex instanceof Error
            ? ex.message
            : "Local IndexedDB unavailable.",
      );
    }
  }, []);

  const persistDraftSafe = useCallback(
    async (draft: CitizenDraft) => {
      try {
        await saveCitizenDraft(draft);
        await refreshFromIdb();
      } catch (ex) {
        setStorageError(
          isStorageQuotaError(ex)
            ? "Device storage quota exceeded; draft may not survive reload."
            : ex instanceof Error
              ? ex.message
              : "Could not save draft locally.",
        );
        // Keep in-memory fallback so user never silently loses report data
        const nextRows = [draft, ...rowsRef.current.filter((r) => r.idempotency_key !== draft.idempotency_key)];
        rowsRef.current = nextRows;
        setRows(nextRows);
      }
    },
    [refreshFromIdb],
  );

  const refreshGeoCache = useCallback(async () => {
    try {
      const cached = await loadGeoCache();
      if (cached) setGeoCache(cached);
    } catch {
      // ignore read failure
    }
    if (!navigator.onLine) return;
    try {
      const fresh = await api<CitizenGeoCache>("citizen/geo-cache");
      await saveGeoCache(fresh).catch(() => {});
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
      await deleteAudioBlob(item.idempotency_key).catch(() => {});
      await persistDraftSafe({
        ...item,
        audio_uploaded: true,
        audio_error: null,
      });
    },
    [persistDraftSafe],
  );

  const sendOrTrackSingle = useCallback(
    async (targetKey: string, options?: { forceAudio?: boolean }): Promise<{ ok: boolean; error?: string }> => {
      if (inFlightKeysRef.current.has(targetKey)) {
        return { ok: false, error: "Request already in progress for this receipt." };
      }
      const item = rowsRef.current.find((r) => r.idempotency_key === targetKey);
      if (!item) return { ok: false, error: "Draft not found." };
      if (!navigator.onLine) return { ok: false, error: "Device is offline." };

      inFlightKeysRef.current.add(targetKey);
      setRetryingKeys(new Set(inFlightKeysRef.current));
      try {
        if (!item.report_id) {
          if (getDeliveryStatus(item) === "rejected") {
            return { ok: false, error: item.rejected_reason || "Rejected by validation." };
          }
          const attemptNum = Number(item.retry_count || 0) + 1;
          const lockedSnapshot: CitizenDraft = {
            ...item,
            local_state: "sending",
            delivery_state: "unconfirmed",
            payload_locked: true,
            retry_count: attemptNum,
            last_attempt_at: new Date().toISOString(),
          };
          await persistDraftSafe(lockedSnapshot);

          try {
            const res = await api<{ id: string; status: string; received_at: string }>("reports", {
              body: buildReportApiBody(lockedSnapshot),
            });
            const acknowledged: CitizenDraft = {
              ...lockedSnapshot,
              local_state: "received",
              delivery_state: "received",
              citizen_stage: "received",
              payload_locked: true,
              report_id: res.id,
              received_at: res.received_at,
              last_checked_at: res.received_at,
              last_error: null,
              rejected_reason: null,
              next_retry_at: null,
            };
            await persistDraftSafe(acknowledged);
            if (acknowledged.has_audio && (!lowBwRef.current || options?.forceAudio)) {
              try {
                await uploadSingleAudio(acknowledged);
              } catch (audEx) {
                await persistDraftSafe({
                  ...acknowledged,
                  audio_error: audEx instanceof Error ? audEx.message : "Voice upload deferred",
                });
              }
            }
            return { ok: true };
          } catch (sendEx) {
            if (sendEx instanceof ApiError && isPermanentValidationStatus(sendEx.status)) {
              const rejected: CitizenDraft = {
                ...lockedSnapshot,
                local_state: "queued",
                delivery_state: "rejected",
                payload_locked: false,
                rejected_reason: sendEx.message,
                last_error: sendEx.message,
                next_retry_at: null,
              };
              await persistDraftSafe(rejected);
              return { ok: false, error: sendEx.message };
            }
            const backoffSec = Math.min(300, 5 * Math.pow(2, Math.min(6, attemptNum - 1)));
            const errMsg = sendEx instanceof Error ? sendEx.message : "Connection lost during send";
            await persistDraftSafe({
              ...lockedSnapshot,
              local_state: "queued",
              delivery_state: "unconfirmed",
              payload_locked: true,
              last_error: errMsg,
              next_retry_at: new Date(Date.now() + backoffSec * 1000).toISOString(),
            });
            return { ok: false, error: errMsg };
          }
        } else {
          if (item.has_audio && !item.audio_uploaded && (!lowBwRef.current || options?.forceAudio)) {
            await uploadSingleAudio(item).catch(() => {});
          }
          try {
            const trk = await api<TrackReportResponse>("track", {
              body: { tracking_secret: item.tracking_secret },
            });
            await persistDraftSafe(mergeTrackResponse(item, trk, new Date().toISOString()));
            return { ok: true };
          } catch (trkEx) {
            const errMsg = trkEx instanceof Error ? trkEx.message : "Status refresh unavailable";
            return { ok: false, error: errMsg };
          }
        }
      } finally {
        inFlightKeysRef.current.delete(targetKey);
        setRetryingKeys(new Set(inFlightKeysRef.current));
      }
    },
    [persistDraftSafe, uploadSingleAudio],
  );

  const syncEligibleQueue = useCallback(async () => {
    if (batchSyncLockRef.current) return;
    if (!navigator.onLine) {
      setNote(t.offlineBanner);
      return;
    }
    batchSyncLockRef.current = true;
    setBusy(true);
    try {
      // Unsent/unconfirmed first; skip rejected permanent errors so valid items are never starved
      const ordered = sortReportsPendingFirst(rowsRef.current).filter(
        (d) => getDeliveryStatus(d) !== "rejected",
      );
      for (const item of ordered) {
        if (!navigator.onLine) break;
        await sendOrTrackSingle(item.idempotency_key);
      }
    } finally {
      batchSyncLockRef.current = false;
      setBusy(false);
    }
  }, [sendOrTrackSingle, t.offlineBanner]);

  const syncQueueRef = useRef(syncEligibleQueue);
  syncQueueRef.current = syncEligibleQueue;

  const activeCitizenSecret =
    rows.find((r) => Boolean(r.report_id) && r.local_state !== "resolved")?.tracking_secret || "";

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
    const onOffline = () => {
      setOnline(false);
      setWsConnected(false);
    };
    const onBip = (e: Event) => {
      e.preventDefault();
      setInstallPrompt(e as BeforeInstallPromptEvent);
    };
    const onSwMsg = (e: MessageEvent) => {
      if (e.data?.type === "SYNC_SOS_QUEUE") void syncQueueRef.current();
    };

    const timer = window.setInterval(() => {
      if (navigator.onLine && document.visibilityState === "visible" && rowsRef.current.length > 0) {
        void syncQueueRef.current();
      }
    }, 15000);

    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    window.addEventListener("beforeinstallprompt", onBip);
    navigator.serviceWorker?.addEventListener("message", onSwMsg);

    return () => {
      window.clearInterval(timer);
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
      window.removeEventListener("beforeinstallprompt", onBip);
      navigator.serviceWorker?.removeEventListener("message", onSwMsg);
    };
  }, [refreshFromIdb, refreshGeoCache]);

  // Single private citizen receipt WebSocket when tracking an unresolved server receipt
  useEffect(() => {
    if (!online || !activeCitizenSecret) {
      setWsConnected(false);
      return;
    }
    let stopped = false;
    let ws: WebSocket | null = null;
    let retryTimer: number | null = null;
    let attempt = 0;

    const connect = () => {
      if (stopped || !navigator.onLine) return;
      const proto = location.protocol === "https:" ? "wss://" : "ws://";
      ws = new WebSocket(`${proto}${location.host}/api/ws/citizen`);
      ws.onopen = () => {
        if (stopped) {
          ws?.close();
          return;
        }
        attempt = 0;
        setWsConnected(true);
        ws?.send(JSON.stringify({ tracking_secret: activeCitizenSecret }));
      };
      ws.onmessage = () => {
        if (!stopped) void syncQueueRef.current();
      };
      ws.onclose = () => {
        setWsConnected(false);
        if (stopped || !navigator.onLine) return;
        const delay = Math.min(30000, 2000 * 2 ** Math.min(attempt++, 4));
        retryTimer = window.setTimeout(connect, delay);
      };
    };

    connect();
    return () => {
      stopped = true;
      setWsConnected(false);
      if (retryTimer !== null) window.clearTimeout(retryTimer);
      if (ws) {
        ws.onclose = null;
        ws.close();
      }
    };
  }, [online, activeCitizenSecret]);

  async function toggleVoiceRecording() {
    setVoiceErr("");
    if (recording && recorderRef.current) {
      recorderRef.current.stop();
      setRecording(false);
      if (recordTimerRef.current) clearInterval(recordTimerRef.current);
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setVoiceErr("Microphone unavailable in this browser. Text emergency report works without audio.");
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
      setVoiceErr("Microphone permission denied or unavailable. Text report continues without audio.");
    }
  }

  async function handleSubmitReport(e: React.FormEvent) {
    e.preventDefault();
    if (submitTapGuardRef.current || busy) return;
    const validation = validateCitizenForm(form);
    if (!validation.valid) {
      setSubmitErrors(validation.errors);
      return;
    }

    submitTapGuardRef.current = true;
    setBusy(true);
    setSubmitErrors([]);
    setNote("");
    try {
      let draft: CitizenDraft;
      if (editingDraftKey) {
        const existing = rowsRef.current.find((r) => r.idempotency_key === editingDraftKey);
        const fresh = createDraftFromForm(form, {
          lang,
          lowBandwidth: lowBw,
          online,
          hasAudio: Boolean(voiceDraft),
          audioDurationS: voiceDraft?.duration_s ?? null,
          audioSizeBytes: voiceDraft?.blob.size ?? null,
        });
        draft = existing && !existing.payload_locked
          ? {
              ...fresh,
              idempotency_key: existing.idempotency_key,
              tracking_secret: existing.tracking_secret,
              local_ref: existing.local_ref,
              created_at: existing.created_at,
            }
          : fresh;
      } else {
        draft = createDraftFromForm(form, {
          lang,
          lowBandwidth: lowBw,
          online,
          hasAudio: Boolean(voiceDraft),
          audioDurationS: voiceDraft?.duration_s ?? null,
          audioSizeBytes: voiceDraft?.blob.size ?? null,
        });
      }

      if (voiceDraft) {
        await saveAudioBlob({
          idempotency_key: draft.idempotency_key,
          blob: voiceDraft.blob,
          mime_type: voiceDraft.mime_type,
          duration_s: voiceDraft.duration_s,
          size_bytes: voiceDraft.blob.size,
          created_at: new Date().toISOString(),
        }).catch(() => {});
        URL.revokeObjectURL(voiceDraft.url);
        setVoiceDraft(null);
      }

      await persistDraftSafe(draft);

      let deliveryRes: { ok: boolean; error?: string } = { ok: false };
      if (online) {
        deliveryRes = await sendOrTrackSingle(draft.idempotency_key);
      }

      // Reset form only after safe local save + send attempt (or keep editable if permanent validation error? We preserve in queue!)
      setForm(INITIAL_CITIZEN_FORM);
      setEditingDraftKey(null);
      setSelectedDetailKey(draft.idempotency_key);

      if (deliveryRes.ok) {
        setRecentAckId(draft.idempotency_key);
        navigateView("detail");
      } else if (!online) {
        setNote("Saved locally on this device for retry once online.");
        navigateView("queue");
      } else {
        setNote(deliveryRes.error || "Saved for retry in Offline queue.");
        navigateView("queue");
      }
    } finally {
      submitTapGuardRef.current = false;
      setBusy(false);
    }
  }

  const orderedRows = useMemo(() => sortReportsPendingFirst(rows), [rows]);
  const pendingRows = useMemo(() => orderedRows.filter((r) => !r.report_id), [orderedRows]);
  const resumeReport = pendingRows[0] || orderedRows.find((r) => r.local_state !== "resolved") || null;

  const cachedLandmarks: LocalLandmarkOption[] = useMemo(
    () => [
      ...(geoCache?.sites || []).map((s) => ({
        id: s.id,
        label: s.name,
        lat: s.latitude,
        lon: s.longitude,
        kind: s.site_type,
      })),
      ...(geoCache?.communities || []).map((c) => ({
        id: c.community_id,
        label: c.name,
        lat: c.centroid_lat,
        lon: c.centroid_lon,
        kind: "Settlement",
      })),
    ],
    [geoCache],
  );

  const selectedDetailDraft = rows.find((r) => r.idempotency_key === selectedDetailKey) || rows[0] || null;
  const lastConfirmedReportAt = rows.find((r) => Boolean(r.received_at))?.received_at || geoCache?.cached_at || null;
  const validationState = useMemo(() => validateCitizenForm(form), [form]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <LanguagePicker
          value={lang}
          onChange={setLang}
          options={[
            ["en", "English"],
            ["mr", "मराठी"],
            ["hi", "हिन्दी"],
          ]}
        />
        <nav className="flex flex-wrap gap-1.5" aria-label="Citizen sections">
          {(
            [
              ["home", t.tabs.home, Home],
              ["map", t.tabs.map, MapIcon],
              ["alerts", "Alerts", Bell],
              ["shelters", "Shelters", Building2],
              ["reports", `${t.tabs.reports} (${rows.length})`, FileText],
              ["more", t.tabs.more, MoreHorizontal],
            ] as const
          ).map(([id, label, Icon]) => {
            const active =
              subView === id ||
              (id === "alerts" && subView === "alert_detail") ||
              (id === "shelters" && subView === "shelter_detail") ||
              (id === "reports" && (subView === "detail" || subView === "queue")) ||
              (id === "home" && (subView === "report" || subView === "location"));
            return (
              <button
                key={id}
                type="button"
                aria-current={active ? "page" : undefined}
                onClick={() => navigateView(id)}
                className={`min-h-[48px] px-3 text-sm inline-flex items-center gap-1.5 ${active ? "primary" : ""}`}
              >
                <Icon size={16} aria-hidden="true" />
                <span>{label}</span>
              </button>
            );
          })}
        </nav>
      </div>

      <StatusStrip
        exerciseActive={walkthroughActive}
        exerciseLabel="Exercise Mode · Drill Practice"
        lastConfirmedAt={lastConfirmedReportAt}
        connectionState={!online ? "offline" : activeCitizenSecret ? (wsConnected ? "connected" : "reconnecting") : "connected"}
        staleWarning={!online && Boolean(lastConfirmedReportAt)}
        toast={note || undefined}
        onDismissToast={() => setNote("")}
      />

      {storageError && (
        <ErrorState message={`Local storage notice: ${storageError}`} onDismiss={() => setStorageError("")} />
      )}

      {quarantinedCount > 0 && (
        <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950">
          {quarantinedCount} legacy exercise draft(s) were isolated under <code>drishti.quarantine.drafts.v1</code> and will not be replayed.
        </div>
      )}

      {subView === "home" && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
          {/* Primary One-Handed Action Column */}
          <div className="lg:col-span-7 space-y-4">
            <section className="panel border-2 border-[#006B60] space-y-4">
              <div className="space-y-1">
                <p className="eyebrow m-0">{walkthroughActive ? "Exercise practice" : "Citizen emergency intake"}</p>
                <h1 className="text-2xl m-0">{t.homeTitle}</h1>
                <p className="text-sm text-slate-700 m-0">
                  {t.noAutoDispatch}
                </p>
              </div>

              <div className="grid sm:grid-cols-2 gap-3">
                <button
                  type="button"
                  className="primary min-h-[56px] w-full text-base justify-between inline-flex items-center px-4"
                  onClick={() => {
                    setForm((prev) => ({ ...prev, whoNeedsHelp: "self" }));
                    navigateView("report");
                  }}
                >
                  <span>{walkthroughActive ? t.drillHeroCta : t.liveHeroCta}</span>
                  <ArrowRight size={18} aria-hidden="true" />
                </button>
                <button
                  type="button"
                  className="min-h-[56px] w-full text-base justify-between inline-flex items-center px-4"
                  onClick={() => {
                    setForm((prev) => ({ ...prev, whoNeedsHelp: "other" }));
                    navigateView("report");
                  }}
                >
                  <span className="inline-flex items-center gap-2">
                    <Users size={17} aria-hidden="true" />
                    <span>{t.forSomeoneElseCta}</span>
                  </span>
                  <ArrowRight size={18} aria-hidden="true" />
                </button>
              </div>
            </section>

            {resumeReport && (
              <section className="panel space-y-3" aria-label="Resume existing report">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="text-base m-0">{t.resumeTitle}</h2>
                  <span className="text-xs font-mono bg-slate-100 px-2 py-0.5 rounded">
                    {shortLocalRef(resumeReport)}
                  </span>
                </div>
                <div className="text-sm text-slate-700">
                  Delivery: <strong>{deliveryStatusLabel(getDeliveryStatus(resumeReport))}</strong> · Task:{" "}
                  <strong>{rescueStatusSummary(resumeReport).label}</strong> · Saved {formatIST(resumeReport.created_at)}
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    className="text-sm"
                    onClick={() => {
                      setSelectedDetailKey(resumeReport.idempotency_key);
                      navigateView("detail");
                    }}
                  >
                    Open status &amp; timeline
                  </button>
                  <button
                    type="button"
                    className="primary text-sm"
                    onClick={() => {
                      setForm(INITIAL_CITIZEN_FORM);
                      setEditingDraftKey(null);
                      navigateView("report");
                    }}
                  >
                    {t.newReportCta}
                  </button>
                </div>
              </section>
            )}
          </div>

          {/* Area Summaries & Real-Data Status Column */}
          <div className="lg:col-span-5 space-y-4">
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-1 gap-3">
              <div className="panel space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <h2 className="text-base m-0">Area alerts</h2>
                  <button type="button" className="text-xs min-h-[36px] px-2.5" onClick={() => navigateView("alerts")}>
                    Open alerts
                  </button>
                </div>
                {geoCache?.incidents?.length ? (
                  <ul className="text-sm text-[#122F40] space-y-1 list-disc pl-4 m-0">
                    {geoCache.incidents.slice(0, 3).map((inc) => (
                      <li key={inc.id}>
                        <strong>{inc.area_name}</strong>: {inc.title} ({inc.severity})
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-sm text-amber-950 m-0">
                    Alert feed unavailable (never treat missing alerts as an all-clear).
                  </p>
                )}
              </div>

              <div className="panel space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <h2 className="text-base m-0">Shelters &amp; sites</h2>
                  <button type="button" className="text-xs min-h-[36px] px-2.5" onClick={() => navigateView("shelters")}>
                    Open directory
                  </button>
                </div>
                {geoCache?.sites?.length ? (
                  <div className="text-sm text-[#122F40]">
                    {geoCache.sites.length} site(s) cached: {geoCache.sites.slice(0, 3).map((s) => s.name).join(", ")}
                    <div className="text-xs text-slate-600 mt-1">Cached {formatIST(geoCache.cached_at)}</div>
                  </div>
                ) : (
                  <p className="text-sm text-slate-700 m-0">No verified shelter list synced yet.</p>
                )}
              </div>

              <div className="panel space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <h2 className="text-base m-0">Road hazards</h2>
                  <button type="button" className="text-xs min-h-[36px] px-2.5" onClick={() => navigateView("hazards")}>
                    Report hazard
                  </button>
                </div>
                <p className="text-sm text-slate-700 m-0">
                  Public road-hazard summaries require staff field verification and are unavailable on public intake.
                </p>
              </div>

              <div className="panel space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <h2 className="text-base m-0">Pending uploads</h2>
                  <span className="chip">{pendingRows.length} waiting</span>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button type="button" className="text-sm" onClick={() => navigateView("queue")}>
                    Open offline queue
                  </button>
                  <button type="button" className="text-sm" onClick={() => navigateView("reports")}>
                    My reports ({rows.length})
                  </button>
                </div>
              </div>

              {geoCache?.weather && (
                <div className="panel space-y-1">
                  <div className="flex items-center gap-1.5 text-sm font-semibold text-[#122F40]">
                    <Cloud size={16} aria-hidden="true" />
                    <span>Local weather ({geoCache.weather.place})</span>
                  </div>
                  <p className="text-sm m-0">
                    {geoCache.weather.summary}: {geoCache.weather.value} {geoCache.weather.unit} · {geoCache.weather.source} ({formatIST(geoCache.weather.observed_at)})
                  </p>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {subView === "map" && (
        <CitizenAreaMap
          geoCache={geoCache}
          viewport={viewport}
          online={online}
          lowBandwidth={lowBw}
          walkthroughActive={walkthroughActive}
          initialFocusId={mapFocusFacilityId}
          onOpenAlerts={() => navigateView("alerts")}
          onOpenShelters={() => navigateView("shelters")}
          onReportIssue={(prefill) => {
            if (prefill?.landmark || (prefill?.lat != null && prefill?.lon != null)) {
              setForm((prev) => ({
                ...prev,
                helpType: "road_hazard",
                landmark: prefill.landmark || prev.landmark,
                locationMode: prefill.lat != null && prefill.lon != null ? "pin" : "landmark",
                coords:
                  prefill.lat != null && prefill.lon != null
                    ? {
                        lat: prefill.lat,
                        lon: prefill.lon,
                        accuracy_m: null,
                        observed_at: new Date().toISOString(),
                      }
                    : prev.coords,
              }));
            }
            navigateView("report");
          }}
        />
      )}

      {subView === "alerts" && (
        <CitizenAlertsList
          feed={geoCache?.alerts_feed}
          online={online}
          filter={alertFilter}
          onFilterChange={setAlertFilter}
          onOpenDetail={(officialId, alertId) => {
            setSelectedOfficialAlertId(officialId);
            setSelectedAlertVersionId(alertId || "");
            navigateView("alert_detail");
          }}
          onRefresh={refreshGeoCache}
        />
      )}

      {subView === "alert_detail" && (
        <CitizenAlertDetail
          feed={geoCache?.alerts_feed}
          online={online}
          officialId={selectedOfficialAlertId}
          selectedAlertId={selectedAlertVersionId}
          viewport={geoCache?.viewport || viewport}
          onSelectVersion={(alertId) => setSelectedAlertVersionId(alertId)}
          onBack={() => navigateView("alerts")}
        />
      )}

      {subView === "shelters" && (
        <CitizenSheltersDirectory
          geoCache={geoCache}
          viewport={viewport}
          online={online}
          lowBandwidth={lowBw}
          onOpenDetail={(siteId) => {
            setSelectedShelterId(siteId);
            navigateView("shelter_detail");
          }}
          onOpenReport={(lm) => {
            if (lm) {
              setForm((prev) => ({ ...prev, landmark: lm, locationMode: "landmark" }));
            }
            navigateView("report");
          }}
        />
      )}

      {subView === "shelter_detail" && (
        <CitizenShelterDetail
          geoCache={geoCache}
          facilityId={selectedShelterId}
          online={online}
          lowBandwidth={lowBw}
          onBack={() => navigateView("shelters")}
          onViewOnAreaMap={(id) => {
            setMapFocusFacilityId(id);
            navigateView("map");
          }}
          onReportProblem={(lm, lat, lon) => {
            setForm((prev) => ({
              ...prev,
              helpType: "road_hazard",
              landmark: lm,
              locationMode: lat != null && lon != null ? "pin" : "landmark",
              coords:
                lat != null && lon != null
                  ? { lat, lon, accuracy_m: null, observed_at: new Date().toISOString() }
                  : null,
            }));
            navigateView("report");
          }}
        />
      )}

      {subView === "report" && (
        <form className="panel max-w-2xl mx-auto space-y-4" onSubmit={handleSubmitReport} noValidate>
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-3">
            <div>
              <p className="eyebrow m-0">{walkthroughActive ? "Drill practice report" : "Emergency request"}</p>
              <h1 className="text-xl m-0">{t.reportTitle}</h1>
            </div>
            <button type="button" className="text-sm" onClick={() => navigateView("home")}>
              Back
            </button>
          </div>

          {recentAckId && (
            <div className="rounded-xl border border-teal-300 bg-[#E6F2F0] p-3 text-sm text-[#122F40]">
              Prior report saved/acknowledged cleanly. Submitting below creates a separate independent request.
            </div>
          )}

          {geoCache && geoCache.incidents.length > 0 && (
            <label>
              <span>Active incident area (optional)</span>
              <select
                value={form.incidentId}
                onChange={(e) => setForm((f) => ({ ...f, incidentId: e.target.value }))}
              >
                <option value="">General Command Intake (auto-assign)</option>
                {geoCache.incidents.map((inc) => (
                  <option key={inc.id} value={inc.id}>
                    {inc.area_name}: {inc.title} ({inc.severity})
                  </option>
                ))}
              </select>
            </label>
          )}

          <fieldset className="space-y-2 border-0 p-0 m-0">
            <legend className="text-base font-medium text-[#122F40]">{t.whoNeedsHelp}</legend>
            <div className="grid sm:grid-cols-3 gap-2">
              {(
                [
                  ["self", t.whoSelf],
                  ["other", t.whoOther],
                  ["unknown", t.whoUnknown],
                ] as const
              ).map(([code, label]) => (
                <button
                  key={code}
                  type="button"
                  aria-pressed={form.whoNeedsHelp === code}
                  onClick={() => setForm((f) => ({ ...f, whoNeedsHelp: code }))}
                  className={`min-h-[48px] text-sm px-3 text-left ${form.whoNeedsHelp === code ? "primary" : ""}`}
                >
                  {label}
                </button>
              ))}
            </div>
          </fieldset>

          <label>
            <span>{t.helpType}</span>
            <select
              value={form.helpType}
              onChange={(e) => setForm((f) => ({ ...f, helpType: e.target.value as CitizenDraft["help_type"] }))}
            >
              {(["evacuation", "medical", "supplies", "road_hazard", "other"] as const).map((k) => (
                <option key={k} value={k}>
                  {t.helpLabels[k]}
                </option>
              ))}
            </select>
          </label>

          {/* Location summary first (Landmark input + Open Location Picker + Unknown) */}
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-medium text-[#122F40]">{t.locationLabel}</span>
              <button
                type="button"
                className="text-sm inline-flex items-center gap-1.5"
                onClick={() => navigateView("location")}
              >
                <MapPin size={15} aria-hidden="true" />
                <span>{t.openPicker}</span>
              </button>
            </div>

            {form.locationMode !== "unknown" && (
              <label className="text-sm">
                <span>Landmark or area description {form.locationMode === "landmark" ? "(required unless unknown/pin)" : "(optional note)"}</span>
                <input
                  maxLength={200}
                  placeholder="Road, ward, school, temple, or shop name"
                  value={form.landmark}
                  onChange={(e) => setForm((f) => ({ ...f, landmark: e.target.value }))}
                />
              </label>
            )}

            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="chip">
                Selected mode: {form.locationMode}
                {form.coords ? ` (${form.coords.lat}, ${form.coords.lon}${form.coords.accuracy_m != null ? ` ±${form.coords.accuracy_m}m` : ""})` : ""}
              </span>
              <button
                type="button"
                className={`min-h-[40px] px-3 text-xs ${form.locationMode === "unknown" ? "primary" : ""}`}
                onClick={() =>
                  setForm((f) => ({
                    ...f,
                    locationMode: f.locationMode === "unknown" ? "landmark" : "unknown",
                    coords: f.locationMode === "unknown" ? f.coords : null,
                  }))
                }
              >
                {form.locationMode === "unknown" ? "Unknown location selected (tap to enter landmark)" : "Mark location as Unknown"}
              </button>
            </div>
          </div>

          <label>
            <div className="flex items-center justify-between gap-2">
              <span>{t.whatHappened}</span>
              <small
                className={
                  validationState.charCount > MAX_REPORT_CHARS ? "text-[#B42318] font-semibold" : "text-slate-600"
                }
              >
                {validationState.charCount} / {MAX_REPORT_CHARS}
              </small>
            </div>
            <textarea
              required
              rows={3}
              placeholder={t.whatHappenedPh}
              value={form.message}
              onChange={(e) => {
                setSubmitErrors([]);
                setForm((f) => ({ ...f, message: e.target.value }));
              }}
            />
          </label>

          <div className="space-y-1">
            <label className="flex items-start gap-2.5 rounded-xl border border-rose-200 bg-rose-50/70 p-3">
              <input
                type="checkbox"
                checked={form.dangerReported}
                onChange={(e) => setForm((f) => ({ ...f, dangerReported: e.target.checked }))}
                className="mt-1"
              />
              <span>
                <span className="inline-flex items-center gap-1.5 font-semibold text-[#B42318]">
                  <ShieldAlert size={16} aria-hidden="true" />
                  <span>{t.dangerFlag}</span>
                </span>
                <small className="block text-xs text-slate-700 mt-0.5">{t.dangerNoteUnchecked}</small>
              </span>
            </label>
          </div>

          <div>
            <button
              type="button"
              className="text-sm"
              aria-expanded={showMoreDetails}
              onClick={() => setShowMoreDetails((v) => !v)}
            >
              {showMoreDetails ? "Hide optional details" : "Add optional details (headcount, needs, voice)"}
            </button>

            {showMoreDetails && (
              <div className="mt-3 rounded-xl border border-slate-200 bg-slate-50 p-3.5 space-y-3">
                <div className="grid sm:grid-cols-2 gap-3">
                  <label className="text-sm">
                    <span>People needing help (leave blank for Unknown)</span>
                    <input
                      type="number"
                      min={0}
                      max={10000}
                      placeholder="Unknown"
                      value={form.headcount}
                      onChange={(e) => setForm((f) => ({ ...f, headcount: e.target.value }))}
                    />
                  </label>
                  <label className="text-sm">
                    <span>Optional callback contact</span>
                    <input
                      maxLength={200}
                      placeholder="Phone or neighbor note (optional)"
                      value={form.contactPref}
                      onChange={(e) => setForm((f) => ({ ...f, contactPref: e.target.value }))}
                    />
                  </label>
                </div>

                <div className="space-y-1 text-xs">
                  <span className="font-semibold text-slate-700">Additional needs</span>
                  <div className="flex flex-wrap gap-2">
                    {(["evacuation", "medical_request", "food", "water", "shelter", "blocked_access"] as const).map((nc) => (
                      <label key={nc} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs">
                        <input
                          type="checkbox"
                          checked={form.additionalNeeds.includes(nc)}
                          onChange={(e) =>
                            setForm((f) => ({
                              ...f,
                              additionalNeeds: e.target.checked
                                ? [...f.additionalNeeds, nc]
                                : f.additionalNeeds.filter((x) => x !== nc),
                            }))
                          }
                        />
                        <span>{nc.replace("_", " ")}</span>
                      </label>
                    ))}
                  </div>
                </div>

                <div className="grid sm:grid-cols-2 gap-3">
                  <label className="text-sm">
                    <span>Accessibility or mobility need</span>
                    <input
                      maxLength={200}
                      placeholder="Wheelchair, infant, oxygen, elderly"
                      value={form.accessSupport}
                      onChange={(e) => setForm((f) => ({ ...f, accessSupport: e.target.value }))}
                    />
                  </label>
                  <label className="text-sm">
                    <span>When did this start? (optional)</span>
                    <input
                      type="datetime-local"
                      value={form.onsetAt}
                      onChange={(e) => setForm((f) => ({ ...f, onsetAt: e.target.value }))}
                    />
                  </label>
                </div>

                <div className="space-y-2 border-t border-slate-200 pt-2">
                  <div className="text-xs font-semibold text-slate-700">
                    Optional voice clip (uploaded separately so text report is never delayed)
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => void toggleVoiceRecording()}
                      className={`inline-flex items-center gap-1.5 text-sm ${recording ? "warn" : ""}`}
                    >
                      {recording ? <Square size={14} /> : <Mic size={14} />}
                      <span>{recording ? `Stop (${recordSec}s / 60s)` : "Record voice clip"}</span>
                    </button>
                    {voiceDraft && (
                      <>
                        <span className="chip inline-flex items-center gap-1 text-xs">
                          <Volume2 size={13} />
                          {voiceDraft.duration_s}s ({(voiceDraft.blob.size / 1024).toFixed(1)} KB)
                        </span>
                        <button
                          type="button"
                          className="text-xs"
                          onClick={() => {
                            URL.revokeObjectURL(voiceDraft.url);
                            setVoiceDraft(null);
                          }}
                        >
                          Remove clip
                        </button>
                      </>
                    )}
                  </div>
                  {voiceDraft && <audio controls className="w-full h-8" src={voiceDraft.url} />}
                  {voiceErr && <div className="text-xs text-amber-900">{voiceErr}</div>}
                </div>
              </div>
            )}
          </div>

          {/* Explicit Send Review Card */}
          <div className="rounded-xl border border-slate-300 bg-slate-50 p-3.5 space-y-1.5 text-xs">
            <strong className="text-sm text-[#122F40] block">{t.reviewHeading}</strong>
            <div>Help type: <strong>{t.helpLabels[form.helpType]}</strong> · Who: <strong>{form.whoNeedsHelp}</strong></div>
            <div>
              Location: <strong>{form.locationMode}</strong>
              {form.locationMode !== "unknown" && form.landmark ? ` (${form.landmark})` : ""}
              {form.coords ? ` · ${form.coords.lat}, ${form.coords.lon}` : ""}
            </div>
            <div>
              Immediate danger: <strong>{form.dangerReported ? "Reported" : "Not reported"}</strong> · Characters:{" "}
              <strong>{validationState.charCount}</strong> / {MAX_REPORT_CHARS}
            </div>
          </div>

          {submitErrors.length > 0 && (
            <ErrorState message={submitErrors.join(" ")} onDismiss={() => setSubmitErrors([])} />
          )}

          <button
            type="submit"
            disabled={busy || !validationState.valid}
            className="primary w-full min-h-[52px] inline-flex items-center justify-center gap-2 text-base"
          >
            <Send size={17} aria-hidden="true" />
            <span>
              {busy
                ? "Submitting…"
                : !online
                  ? t.saveRetry
                  : walkthroughActive
                    ? t.sendDrill
                    : t.sendLive}
            </span>
          </button>
          <p className="text-xs text-slate-600 text-center m-0">{t.noAutoDispatch}</p>
        </form>
      )}

      {subView === "location" && (
        <CitizenLocationPicker
          form={form}
          geoCache={geoCache}
          viewport={geoCache?.viewport || viewport}
          online={online}
          lowBandwidth={lowBw}
          walkthroughActive={walkthroughActive}
          onApply={(picked) => {
            setForm((prev) => ({
              ...prev,
              locationMode: picked.locationMode,
              landmark: picked.landmark,
              coords: picked.coords,
            }));
            navigateView("report");
          }}
          onCancel={() => navigateView("report")}
        />
      )}

      {subView === "reports" && (
        <CitizenReportsList
          rows={rows}
          filter={listFilter}
          onFilterChange={setListFilter}
          onOpenDetail={(key) => {
            setSelectedDetailKey(key);
            navigateView("detail");
          }}
          onNewReport={() => {
            setForm(INITIAL_CITIZEN_FORM);
            setEditingDraftKey(null);
            navigateView("report");
          }}
          onRetryDraft={(key) => void sendOrTrackSingle(key)}
          onOpenQueue={() => navigateView("queue")}
          busy={busy}
        />
      )}

      {subView === "detail" && (
        <CitizenReceiptDetail
          draft={selectedDetailDraft}
          online={online}
          busy={busy}
          onBack={() => navigateView("reports")}
          onRefreshStatus={(key) => sendOrTrackSingle(key, { forceAudio: true })}
          onRetrySend={(key) => void sendOrTrackSingle(key)}
          onRemoveLocal={async (key) => {
            await deleteCitizenDraft(key).catch(() => {});
            await refreshFromIdb();
            navigateView("reports");
          }}
        />
      )}

      {subView === "queue" && (
        <CitizenOfflineQueue
          rows={rows}
          online={online}
          busy={busy}
          retryingKeys={retryingKeys}
          storageError={storageError}
          onBack={() => navigateView("reports")}
          onRetryAll={() => void syncEligibleQueue()}
          onRetryOne={(key) => void sendOrTrackSingle(key)}
          onEditDraft={(draft, asNewCopy) => {
            setForm({
              whoNeedsHelp: draft.who_needs_help || "self",
              incidentId: draft.incident_id || "",
              helpType: draft.help_type,
              locationMode: draft.location_mode,
              landmark: draft.landmark || "",
              coords:
                draft.latitude != null && draft.longitude != null
                  ? {
                      lat: draft.latitude,
                      lon: draft.longitude,
                      accuracy_m: draft.accuracy_m ?? null,
                      observed_at: draft.observed_at || draft.created_at,
                    }
                  : null,
              message: draft.message,
              headcount: draft.headcount != null ? String(draft.headcount) : "",
              dangerReported: draft.danger_reported,
              contactPref: draft.contact_pref || "",
              additionalNeeds: draft.additional_needs || [],
              accessSupport: draft.accessibility_support || "",
              onsetAt: draft.onset_at ? draft.onset_at.slice(0, 16) : "",
            });
            setEditingDraftKey(asNewCopy ? null : draft.idempotency_key);
            navigateView("report");
          }}
          onDiscardOne={async (key) => {
            await deleteCitizenDraft(key).catch(() => {});
            await refreshFromIdb();
          }}
        />
      )}

      {subView === "hazards" && (
        <CitizenHazardView
          onBack={() => navigateView("home")}
          onTransferToEmergencyReport={(prefill) => {
            setForm((prev) => ({
              ...prev,
              helpType: "road_hazard",
              landmark: prefill.landmark || prev.landmark,
              locationMode: prefill.lat != null && prefill.lon != null ? "pin" : "landmark",
              coords:
                prefill.lat != null && prefill.lon != null
                  ? { lat: prefill.lat, lon: prefill.lon, accuracy_m: null, observed_at: new Date().toISOString() }
                  : prev.coords,
              message: prefill.description || prev.message,
            }));
            navigateView("report");
          }}
        />
      )}

      {subView === "more" && (
        <CitizenMoreView
          prefs={prefs}
          onUpdatePrefs={updatePrefs}
          rows={rows}
          cachedPlacesCount={cachedLandmarks.length}
          installPrompt={installPrompt}
          onConsumeInstallPrompt={() => setInstallPrompt(null)}
          onRefreshGeoCache={refreshGeoCache}
          onOpenQueue={() => navigateView("queue")}
          onOpenHazards={() => navigateView("hazards")}
          onRemoveIndividualReceipt={async (key) => {
            await deleteCitizenDraft(key).catch(() => {});
            await refreshFromIdb();
            setNote("Local receipt removed from this browser. Unsent drafts and server records were unchanged.");
          }}
          onClearReceivedOnly={async () => {
            const count = await clearReceivedHistoryOnly().catch(() => 0);
            await refreshFromIdb();
            setNote(`Removed ${count} received receipt(s) locally while preserving unsent queue drafts.`);
          }}
          onClearAllDeviceData={async () => {
            await clearCitizenDeviceData().catch(() => {});
            await refreshFromIdb();
            setGeoCache(null);
            setNote("All local browser drafts and cached places cleared.");
          }}
        />
      )}
    </div>
  );
}
