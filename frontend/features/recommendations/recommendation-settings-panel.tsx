"use client";

import { X } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";

import { ApiTransportError } from "../../shared/api/core";
import { Dialog } from "../../shared/ui/overlay-primitives";
import {
  exportRecommendationData,
  type RecommendationSettings,
  restoreRecommendation,
  updateRecommendationSettings,
} from "./recommendations-api";

interface PanelProps {
  settings: RecommendationSettings;
  onChange: (next: RecommendationSettings) => void;
  onClose: () => void;
}

function download(data: Awaited<ReturnType<typeof exportRecommendationData>>) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  const link = document.createElement("a");
  link.download = "recipe-lab-recommendations.json";
  link.href = URL.createObjectURL(blob);
  try {
    link.click();
  } finally {
    window.setTimeout(() => URL.revokeObjectURL(link.href), 1_000);
  }
}

export function RecommendationSettingsPanel({ settings, onChange, onClose }: PanelProps) {
  const id = useId();
  // The draft belongs to the version the member reviewed when opening this dialog.
  const [revision] = useState(settings.revision);
  const [conflict, setConflict] = useState(false);
  const stale = conflict || revision !== settings.revision;
  const [personalized, setPersonalized] = useState(settings.personalized);
  const [trackDisplays, setTrackDisplays] = useState(settings.track_displays);
  const [contribute, setContribute] = useState(settings.contribute);
  const [pending, setPending] = useState<"save" | "restore" | "export" | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const active = useRef<AbortController | null>(null);
  const hiddenSummary = useRef<HTMLElement>(null);
  const dirty = personalized !== settings.personalized || trackDisplays !== settings.track_displays ||
    contribute !== settings.contribute;
  const writing = pending === "save" || pending === "restore";

  useEffect(() => () => active.current?.abort(), []);

  async function run(action: "save" | "restore" | "export", recipeId?: string) {
    if (active.current || stale) return;
    const controller = new AbortController();
    const { signal } = controller;
    active.current = controller;
    setError("");
    setNotice("");
    setPending(action);
    try {
      if (action === "save") {
        const result = await updateRecommendationSettings(
          { personalized, contribute, track_displays: trackDisplays }, revision, signal,
        );
        if (signal.aborted) return;
        onChange(result);
        onClose();
      } else if (action === "restore" && recipeId) {
        await restoreRecommendation(recipeId, revision, signal);
        if (signal.aborted) return;
        hiddenSummary.current?.focus();
        onChange({ ...settings, hidden: settings.hidden.filter((item) => item.recipe_id !== recipeId) });
        setNotice("Recipe removed from your hidden list.");
      } else if (action === "export") {
        const data = await exportRecommendationData(revision, signal);
        if (signal.aborted) return;
        download(data);
        setNotice("Your download is ready.");
      }
    } catch (cause) {
      if (signal.aborted) return;
      if (cause instanceof ApiTransportError && cause.status === 412) {
        setConflict(true);
      } else {
        setError(action === "export"
          ? "We couldn’t download your data. Please try again."
          : "We couldn’t confirm the change. Please try again.");
      }
    } finally {
      active.current = null;
      if (!signal.aborted) setPending(null);
    }
  }

  return (
    <Dialog
      open
      aria-labelledby={id}
      backdropClassName="recommendation-settings-backdrop"
      className="recommendation-settings"
      dismissible={!writing}
      onOpenChange={(open) => { if (!open) onClose(); }}
    >
      <header>
        <h2 id={id}>For you settings</h2>
        <button
          className="button button--quiet"
          aria-label="Close settings"
          type="button"
          disabled={writing}
          onClick={onClose}
        >
          <X size={18} aria-hidden="true" />
        </button>
      </header>
      <p>This local experiment uses test accounts. All choices are optional.</p>
      <form onSubmit={(event) => {
        event.preventDefault();
        if (dirty) void run("save");
      }}>
        <div className="recommendation-settings__choice">
          <label>
            <input
              type="checkbox"
              data-dialog-initial-focus
              aria-describedby={`${id}-personalized`}
              checked={personalized}
              disabled={stale || !!pending}
              onChange={(e) => {
                setPersonalized(e.target.checked);
                if (!e.target.checked) setTrackDisplays(false);
              }}
            />
            Personalize recipe suggestions
          </label>
          <p id={`${id}-personalized`}>
            Use my saves, ratings, views and adaptations in For you and the research preview.
            I can hide suggestions without display tracking.
          </p>
        </div>
        <div className="recommendation-settings__choice">
          <label>
            <input
              type="checkbox"
              aria-describedby={`${id}-displays`}
              checked={trackDisplays}
              disabled={stale || !!pending || !personalized ||
                (!settings.collection_enabled && !trackDisplays)}
              onChange={(e) => setTrackDisplays(e.target.checked)}
            />
            Track recipe displays
          </label>
          <p id={`${id}-displays`}>
            {settings.collection_enabled
              ? "Estimate which Featured and For you cards I saw. Keep these records for 30 days. Requires personalization."
              : "Display tracking is unavailable. No new displays are recorded."}
            {!settings.collection_enabled && trackDisplays && " Uncheck to withdraw permission."}
          </p>
        </div>
        <div className="recommendation-settings__choice">
          <label>
            <input
              type="checkbox"
              aria-describedby={`${id}-contribute`}
              checked={contribute}
              disabled={stale || !!pending}
              onChange={(e) => setContribute(e.target.checked)}
            />
            Help improve suggestions for everyone
          </label>
          <p id={`${id}-contribute`}>
            Allow my activity to contribute to future shared models. This choice is separate
            from personalization and doesn’t start training.
          </p>
        </div>
        <button
          className="button button--primary"
          type="submit"
          aria-disabled={!dirty || stale || !!pending}
          aria-busy={pending === "save"}
        >
          Save changes
        </button>
      </form>
      <details>
        <summary ref={hiddenSummary}>Hidden recipes ({settings.hidden.length})</summary>
        {settings.hidden.length === 0 ? (
          <p>No hidden recipes.</p>
        ) : (
          <ul>
            {settings.hidden.map(({ recipe_id, title }, index) => {
              const name = title ?? `Unavailable recipe ${index + 1}`;
              return (
                <li key={recipe_id}>
                  <span>{name}</span>
                  <button
                    type="button"
                    className="button button--quiet"
                    aria-label={`Restore ${name}`}
                    aria-disabled={stale || !!pending}
                    onClick={() => void run("restore", recipe_id)}
                  >
                    Restore
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </details>
      <button
        type="button"
        className="button button--secondary"
        aria-describedby={`${id}-download`}
        aria-disabled={stale || !!pending}
        aria-busy={pending === "export"}
        onClick={() => void run("export")}
      >
        Download my data
      </button>
      <p id={`${id}-download`}>Includes saved choices, hidden recipes and recent display records.</p>
      <p role="status">
        {pending ? (pending === "export" ? "Preparing download…" : "Saving…") : notice}
      </p>
      {stale ? (
        <p role="alert">Your settings or session changed. Reload this page before making more changes.</p>
      ) : error && <p role="alert">{error}</p>}
    </Dialog>
  );
}
