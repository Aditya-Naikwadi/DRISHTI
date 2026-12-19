import { useState } from "react";
import {
  AlertTriangle,
  Clock,
  Download,
  Eye,
  RefreshCcw,
  Shield,
  Trash2,
  Type,
  Zap,
} from "lucide-react";
import { formatIST, shortLocalRef, type CitizenDraft } from "../client";
import { ConfirmDialog, LanguagePicker, Metric } from "../shared";
import {
  CITIZEN_TEXT,
  type CitizenLang,
  type CitizenPreferences,
} from "./citizenLogic";

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
}

export function CitizenMoreView({
  prefs,
  onUpdatePrefs,
  rows,
  cachedPlacesCount,
  installPrompt,
  onConsumeInstallPrompt,
  onRefreshGeoCache,
  onOpenQueue,
  onOpenHazards,
  onRemoveIndividualReceipt,
  onClearReceivedOnly,
  onClearAllDeviceData,
}: {
  prefs: CitizenPreferences;
  onUpdatePrefs: (patch: Partial<CitizenPreferences>) => void;
  rows: CitizenDraft[];
  cachedPlacesCount: number;
  installPrompt: BeforeInstallPromptEvent | null;
  onConsumeInstallPrompt: () => void;
  onRefreshGeoCache: () => Promise<void>;
  onOpenQueue: () => void;
  onOpenHazards: () => void;
  onRemoveIndividualReceipt: (idempotencyKey: string) => Promise<void>;
  onClearReceivedOnly: () => Promise<void>;
  onClearAllDeviceData: () => Promise<void>;
}) {
  const t = CITIZEN_TEXT[prefs.lang];
  const pendingRows = rows.filter((r) => !r.report_id);
  const receivedRows = rows.filter((r) => Boolean(r.report_id));

  const [removeOneTarget, setRemoveOneTarget] = useState<CitizenDraft | null>(null);
  const [confirmMode, setConfirmMode] = useState<"received_only" | "all_data" | null>(null);

  return (
    <section className="panel space-y-5" aria-label="Language, accessibility and privacy controls">
      <div className="border-b border-slate-200 pb-3">
        <p className="eyebrow m-0">Citizen settings · Local-only preferences</p>
        <h1 className="text-xl m-0">Language, accessibility &amp; privacy</h1>
      </div>

      {/* Language selector + native review notice */}
      <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <strong className="text-base text-[#122F40]">Interface language</strong>
          <LanguagePicker
            value={prefs.lang}
            onChange={(nextLang: CitizenLang) => onUpdatePrefs({ lang: nextLang })}
            options={[
              ["en", "English"],
              ["mr", "मराठी"],
              ["hi", "हिन्दी"],
            ]}
          />
        </div>
        <p className="text-xs text-slate-700 m-0">
          Changing language preserves any report draft you are currently writing and updates document language tags automatically. Original free-text emergency descriptions are never altered or auto-translated.
        </p>
        {prefs.lang !== "en" && (
          <div className="rounded-lg border border-amber-300 bg-amber-50 p-2.5 text-xs text-amber-950">
            <strong>Native review flag:</strong> {t.translationReviewFlag}.
          </div>
        )}
      </div>

      {/* Accessibility & low-data controls */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3">
        <h2 className="text-base m-0">Display &amp; low-data accessibility</h2>
        <div className="grid sm:grid-cols-2 gap-3 text-sm">
          <label className="flex items-start gap-2.5 rounded-xl border border-slate-200 p-3">
            <input
              type="checkbox"
              checked={prefs.largeText}
              onChange={(e) => onUpdatePrefs({ largeText: e.target.checked })}
              className="mt-1"
            />
            <span>
              <span className="font-semibold inline-flex items-center gap-1.5">
                <Type size={15} aria-hidden="true" />
                <span>Larger text</span>
              </span>
              <small className="block text-xs text-slate-600">Increases base reading size cleanly down to 320 px screens.</small>
            </span>
          </label>

          <label className="flex items-start gap-2.5 rounded-xl border border-slate-200 p-3">
            <input
              type="checkbox"
              checked={prefs.highContrast}
              onChange={(e) => onUpdatePrefs({ highContrast: e.target.checked })}
              className="mt-1"
            />
            <span>
              <span className="font-semibold inline-flex items-center gap-1.5">
                <Eye size={15} aria-hidden="true" />
                <span>High contrast</span>
              </span>
              <small className="block text-xs text-slate-600">Uses crisp black text and strong borders outdoors.</small>
            </span>
          </label>

          <label className="flex items-start gap-2.5 rounded-xl border border-slate-200 p-3">
            <input
              type="checkbox"
              checked={prefs.reducedMotion}
              onChange={(e) => onUpdatePrefs({ reducedMotion: e.target.checked })}
              className="mt-1"
            />
            <span>
              <span className="font-semibold inline-flex items-center gap-1.5">
                <Shield size={15} aria-hidden="true" />
                <span>Reduced motion</span>
              </span>
              <small className="block text-xs text-slate-600">Disables transitions and map easing animations.</small>
            </span>
          </label>

          <label className="flex items-start gap-2.5 rounded-xl border border-slate-200 p-3">
            <input
              type="checkbox"
              checked={prefs.lowDataMode}
              onChange={(e) => onUpdatePrefs({ lowDataMode: e.target.checked })}
              className="mt-1"
            />
            <span>
              <span className="font-semibold inline-flex items-center gap-1.5">
                <Zap size={15} className="text-amber-700" aria-hidden="true" />
                <span>Low-data mode</span>
              </span>
              <small className="block text-xs text-slate-600">Defers street/satellite maps, previews, and media uploads; keeps core SOS active.</small>
            </span>
          </label>
        </div>
      </div>

      {/* Tools, Queue & Cache */}
      <div className="grid sm:grid-cols-3 gap-3">
        <Metric label="Pending in queue" value={pendingRows.length} unit="drafts" source={pendingRows.length > 0 ? "queued" : "derived"} />
        <Metric label="Received history" value={receivedRows.length} unit="receipts" source="verified" />
        <Metric label="Cached places" value={cachedPlacesCount} unit="landmarks" source={cachedPlacesCount > 0 ? "derived" : "unavailable"} />
      </div>

      <div className="flex flex-wrap gap-2">
        <button type="button" onClick={onOpenQueue} className="text-sm inline-flex items-center gap-1.5">
          <Clock size={15} aria-hidden="true" />
          <span>Offline queue ({pendingRows.length})</span>
        </button>
        <button type="button" onClick={onOpenHazards} className="text-sm inline-flex items-center gap-1.5">
          <AlertTriangle size={15} aria-hidden="true" />
          <span>{t.hazardNavLabel}</span>
        </button>
        <button type="button" onClick={() => void onRefreshGeoCache()} className="text-sm inline-flex items-center gap-1.5">
          <RefreshCcw size={15} aria-hidden="true" />
          <span>Refresh cached places</span>
        </button>
        {installPrompt && (
          <button
            type="button"
            onClick={() => {
              void installPrompt.prompt().finally(onConsumeInstallPrompt);
            }}
            className="text-sm inline-flex items-center gap-1.5"
          >
            <Download size={15} aria-hidden="true" />
            <span>Install Citizen PWA</span>
          </button>
        )}
      </div>

      {/* Individual & selective local history removal */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base m-0">Local receipt history controls</h2>
            <small className="text-slate-600 block">
              Deleting local receipts removes private tracking keys from this phone and preserves unsent drafts unless discarded. It cannot cancel a report received at the desk.
            </small>
          </div>
          <div className="flex flex-wrap gap-2">
            {receivedRows.length > 0 && (
              <button type="button" className="text-xs warn" onClick={() => setConfirmMode("received_only")}>
                Clear received history (keep unsent)
              </button>
            )}
            {rows.length > 0 && (
              <button type="button" className="text-xs warn inline-flex items-center gap-1" onClick={() => setConfirmMode("all_data")}>
                <Trash2 size={13} aria-hidden="true" />
                <span>Discard all device data</span>
              </button>
            )}
          </div>
        </div>

        {receivedRows.length > 0 && (
          <div className="space-y-1.5 pt-2 border-t border-slate-100">
            {receivedRows.map((item) => (
              <div key={item.idempotency_key} className="subrow text-xs">
                <span>
                  <code className="mr-1.5">{shortLocalRef(item)}</code>
                  <strong className="capitalize">{item.help_type.replace("_", " ")}</strong> · Saved {formatIST(item.created_at)}
                </span>
                <button
                  type="button"
                  className="text-xs warn min-h-[38px] px-2.5"
                  onClick={() => setRemoveOneTarget(item)}
                >
                  Remove locally
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Storage & About explanation (Zero remote analytics) */}
      <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 space-y-2 text-xs text-slate-700">
        <strong className="text-sm text-[#122F40] block">Storage, privacy &amp; about DRISHTI Citizen</strong>
        <p className="m-0">
          <strong>Local storage only:</strong> Reports, audio clips, and cached places stay in this browser&apos;s IndexedDB for up to 30 days. Language and accessibility preferences stay in <code>localStorage</code> under <code>drishti.citizen.prefs.v1</code>. Zero third-party analytics, tracking pixels, or external AI text calls run in this application.
        </p>
        <p className="m-0">
          <strong>About pilot:</strong> DRISHTI PS24 supervised flood-coordination pilot (Kalyan–Titwala). No automated emergency dispatch or telemetry monitoring runs on this page.
        </p>
      </div>

      <ConfirmDialog
        open={Boolean(removeOneTarget)}
        title={`Remove receipt ${removeOneTarget ? shortLocalRef(removeOneTarget) : ""} from this device?`}
        message="This deletes your local copy and stops future status tracking for this report on this browser. It cannot cancel a request already received by Command, and your unsent drafts stay intact."
        confirmLabel="Remove local receipt"
        destructive={true}
        onCancel={() => setRemoveOneTarget(null)}
        onConfirm={() => {
          if (!removeOneTarget) return;
          const target = removeOneTarget;
          setRemoveOneTarget(null);
          void onRemoveIndividualReceipt(target.idempotency_key);
        }}
      />

      <ConfirmDialog
        open={Boolean(confirmMode)}
        title={
          confirmMode === "received_only"
            ? "Clear received history while keeping unsent drafts?"
            : "Discard all saved reports, drafts, and cached places?"
        }
        message={
          confirmMode === "received_only"
            ? "Only acknowledged report receipts on this browser will be cleared (preventing further receipt polling here). Any unsent or pending reports remain safe in the queue."
            : "All pending drafts, private receipts, voice clips, and cached places stored in this browser will be deleted. Already received server reports cannot be cancelled."
        }
        confirmLabel={confirmMode === "received_only" ? "Clear received history" : "Discard all local data"}
        destructive={true}
        onCancel={() => setConfirmMode(null)}
        onConfirm={() => {
          const m = confirmMode;
          setConfirmMode(null);
          if (m === "received_only") void onClearReceivedOnly();
          else if (m === "all_data") void onClearAllDeviceData();
        }}
      />
    </section>
  );
}
