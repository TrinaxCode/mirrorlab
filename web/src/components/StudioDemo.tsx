import { useCallback, useEffect, useId, useRef, useState, useSyncExternalStore } from "react";

import { useCamera } from "../hooks/useCamera";
import { useStudioVision } from "../hooks/useStudioVision";
import { findGesture } from "../lib/gestures";
import { STRINGS, type Lang } from "../lib/i18n";
import { detectPlatform, type PlatformId } from "../lib/platform";
import { routeFor } from "../lib/seo";
import { RELEASES_URL, downloadBlob, snapshotFilename } from "../lib/site";
import {
  MAX_COVER_TEXT,
  PRESET_ORDER,
  REACTION_ICONS,
  STUDIO_BACKGROUNDS,
  STUDIO_PRESETS,
  STUDIO_REACTIONS,
  clampCoverText,
  formatCoverCounter,
  formatImageName,
  nextBackgroundMode,
  resolvePresetId,
  type BackgroundMode,
  type PresetId,
  type ReactionKind,
  type StudioGestureEvent,
} from "../lib/studio-gestures";
import type { VisionStage } from "../lib/vision";
import { CameraPermission } from "./CameraPermission";

type StudioTab = "look" | "privacy" | "output";

const STAGE_PROGRESS: Record<VisionStage, number> = {
  wasm: 15,
  face: 55,
  hands: 90,
  segmenter: 100,
  ready: 100,
};

export interface StudioDemoProps {
  lang: Lang;
  /** Optional external notification hook (e.g. toasts on the /demo page). */
  onNotify?: (toast: { emoji: string; title: string; detail?: string }) => void;
}

/**
 * MirrorLab Studio running directly in the browser: same dark layout,
 * hairline cards, Look/Privacy/Output tabs, background segmentation,
 * editable privacy cover card, floating reactions and desktop gesture bindings.
 */
export function StudioDemo({ lang, onNotify }: StudioDemoProps) {
  const strings = STRINGS[lang];
  const st = strings.studio;
  const idPrefix = useId();

  const [tab, setTab] = useState<StudioTab>("look");
  const [background, setBackground] = useState<BackgroundMode>("blur");
  const [framing, setFraming] = useState(true);
  const [light, setLight] = useState(true);
  const [gestures, setGestures] = useState(true);
  const [covered, setCovered] = useState(false);
  const [coverText, setCoverText] = useState<string>(st.privacy.defaultMessage);

  const [bgImageUrl, setBgImageUrl] = useState<string | null>(null);
  const [bgImageName, setBgImageName] = useState<string>("");
  const [bgImageElement, setBgImageElement] = useState<HTMLImageElement | null>(null);
  const detectedPlatform = useSyncExternalStore<PlatformId | null>(
    subscribeNoop,
    getClientPlatform,
    getServerPlatform,
  );

  const videoRef = useRef<HTMLVideoElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const bgImageUrlRef = useRef<string | null>(null);
  const spawnReactionRef = useRef<(kind: ReactionKind) => void>(() => {});
  const captureSnapshotRef = useRef<() => Promise<void>>(() => Promise.resolve());

  const camera = useCamera(videoRef);
  const live = camera.status === "live";
  const starting = camera.status === "starting";
  const hasImage = bgImageElement !== null;

  // Revoke any in-memory local background image URL on unmount.
  useEffect(
    () => () => {
      if (bgImageUrlRef.current) URL.revokeObjectURL(bgImageUrlRef.current);
    },
    [],
  );

  const activePreset = resolvePresetId({ background, framing, light, gestures });

  const applyPreset = useCallback((id: PresetId) => {
    if (id === "custom") return;
    const preset = STUDIO_PRESETS[id];
    setBackground(preset.background);
    setFraming(preset.framing);
    setLight(preset.light);
    setGestures(preset.gestures);
  }, []);

  const handleSelectBackground = useCallback((mode: BackgroundMode) => {
    setBackground(mode);
    if (mode === "replace" && !bgImageUrlRef.current) {
      fileInputRef.current?.click();
    }
  }, []);

  const handlePickImage = useCallback((event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;

    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      if (bgImageUrlRef.current) URL.revokeObjectURL(bgImageUrlRef.current);
      bgImageUrlRef.current = url;
      setBgImageUrl(url);
      setBgImageName(file.name);
      setBgImageElement(img);
      setBackground("replace");
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
    };
    img.src = url;
  }, []);

  const handleRemoveImage = useCallback(() => {
    if (bgImageUrlRef.current) {
      URL.revokeObjectURL(bgImageUrlRef.current);
      bgImageUrlRef.current = null;
    }
    setBgImageUrl(null);
    setBgImageName("");
    setBgImageElement(null);
    setBackground((current) => (current === "replace" ? "off" : current));
  }, []);

  const handleStudioAction = useCallback(
    (event: StudioGestureEvent) => {
      const def = findGesture(event.gesture);
      const label = def ? (lang === "es" ? def.labelEs : def.label) : event.gesture;
      const emoji = def?.emoji ?? "🖐️";

      if (event.action === "privacy") {
        setCovered((prev) => {
          const next = !prev;
          onNotify?.({
            emoji,
            title: label,
            detail: next ? st.status.covered : st.status.live,
          });
          return next;
        });
        return;
      }

      if (event.action === "background_next") {
        setBackground((prev) => {
          const next = nextBackgroundMode(prev, bgImageUrlRef.current !== null);
          onNotify?.({
            emoji,
            title: label,
            detail: st.backgrounds[next],
          });
          return next;
        });
        return;
      }

      if (event.action.startsWith("reaction:")) {
        const kind = event.action.slice("reaction:".length) as ReactionKind;
        if ((STUDIO_REACTIONS as readonly string[]).includes(kind)) {
          spawnReactionRef.current(kind);
          onNotify?.({
            emoji: REACTION_ICONS[kind],
            title: st.reactions[kind],
            detail: label,
          });
        }
      }
    },
    [lang, onNotify, st.backgrounds, st.reactions, st.status.covered, st.status.live],
  );

  const vision = useStudioVision({
    videoRef,
    canvasRef,
    active: live,
    background,
    bgImage: bgImageElement,
    framing,
    light,
    gestures,
    covered,
    coverText,
    onAction: handleStudioAction,
  });

  useEffect(() => {
    spawnReactionRef.current = vision.spawnReaction;
  }, [vision.spawnReaction]);

  const handleSnapshot = useCallback(async () => {
    const blob = await vision.captureSnapshot();
    if (!blob) {
      onNotify?.({ emoji: "⚠️", title: strings.toast.snapshotFailed });
      return;
    }
    const filename = snapshotFilename();
    downloadBlob(blob, filename);
    onNotify?.({ emoji: "📸", title: strings.toast.snapshotSaved, detail: filename });
  }, [onNotify, strings.toast.snapshotFailed, strings.toast.snapshotSaved, vision]);

  useEffect(() => {
    captureSnapshotRef.current = handleSnapshot;
  }, [handleSnapshot]);

  // Desktop shortcuts: P cover, B background, S snapshot (when camera is live).
  useEffect(() => {
    if (!live) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      const key = event.key.toLowerCase();
      if (key === "p") {
        setCovered((prev) => !prev);
      } else if (key === "b") {
        setBackground((prev) => nextBackgroundMode(prev, bgImageUrlRef.current !== null));
      } else if (key === "s") {
        void captureSnapshotRef.current();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [live]);

  const togglePower = useCallback(() => {
    if (live) {
      camera.stop();
      setCovered(false);
    } else if (!starting) {
      void camera.start();
    }
  }, [camera, live, starting]);

  const statusKey = starting ? "starting" : !live ? "off" : covered ? "covered" : "live";
  const statusDotColor =
    statusKey === "live" || statusKey === "starting"
      ? "#ff5b38"
      : statusKey === "covered"
        ? "#8e979e"
        : "#5d666d";

  const loadingModels = live && vision.stage !== null && vision.stage !== "ready" && !vision.modelError;
  const loadProgress = vision.stage ? STAGE_PROGRESS[vision.stage] : 0;

  const handChipGestureDef = vision.status.handChip ? findGesture(vision.status.handChip.gesture) : null;
  const handChipLabel = vision.status.handChip
    ? handChipGestureDef
      ? lang === "es"
        ? handChipGestureDef.labelEs
        : handChipGestureDef.label
      : vision.status.handChip.gesture
    : "";

  const platforms = strings.download.platforms.map((platform) => ({
    ...platform,
    id: platform.id as PlatformId,
    recommended: detectedPlatform === platform.id,
  }));

  return (
    <div
      className="overflow-hidden rounded-xl border border-[#2a3036] bg-[#0f1214] text-[#e8ebe6] shadow-[0_24px_60px_-24px_rgba(0,0,0,0.85)]"
      data-testid="studio-demo"
    >
      <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_25rem]">
        {/* Left column: live preview stage + status bar */}
        <div className="flex min-w-0 flex-col bg-[#0f1214] p-4 sm:p-5">
          <div className="relative flex flex-1 items-center justify-center border border-[#2a3036] bg-[#161a1d] p-2.5">
            <div className="relative aspect-video w-full overflow-hidden bg-[#0f1214]">
              <video
                ref={videoRef}
                className="pointer-events-none absolute inset-0 h-full w-full object-cover opacity-0"
                playsInline
                muted
                autoPlay
                aria-hidden="true"
              />
              <canvas
                ref={canvasRef}
                width={1280}
                height={720}
                className="absolute inset-0 h-full w-full object-contain"
                aria-label={st.previewLabel}
              />

              {!live ? (
                <div className="absolute inset-0 grid place-items-center bg-[#0f1214]/92 p-4 sm:p-6">
                  <CameraPermission
                    strings={strings}
                    error={camera.error}
                    detail={camera.detail}
                    devices={camera.devices}
                    deviceId={camera.deviceId}
                    starting={starting}
                    onStart={() => void camera.start()}
                    onSelectDevice={camera.selectDevice}
                  />
                </div>
              ) : null}

              {loadingModels ? (
                <div className="absolute inset-x-0 top-0 border-b border-[#2a3036] bg-[#0f1214]/90 px-4 py-2.5 backdrop-blur">
                  <div className="flex items-center justify-between text-xs text-[#e8ebe6]">
                    <span>{strings.demo.loadingModels}</span>
                    <span className="tabular-nums text-[#8e979e]">{loadProgress}%</span>
                  </div>
                  <div className="mt-1.5 h-1 overflow-hidden bg-[#2a3036]">
                    <div
                      className="h-full bg-[#ff5b38] transition-[width] duration-300"
                      style={{ width: `${loadProgress}%` }}
                    />
                  </div>
                </div>
              ) : null}

              {vision.modelError ? (
                <div className="absolute inset-x-3 top-3 border border-[#ff5b38]/40 bg-[#161a1d]/95 p-3 text-xs text-[#e8ebe6]">
                  <p className="font-semibold">{strings.vision.errorTitle}</p>
                  <p className="mt-1 text-[#8e979e]">{strings.vision.errorBody}</p>
                  <button
                    type="button"
                    onClick={vision.retryModels}
                    className="mt-2 border border-[#2a3036] bg-[#252b31] px-2.5 py-1 text-xs font-medium text-[#e8ebe6] hover:bg-[#303840]"
                  >
                    {strings.vision.retry}
                  </button>
                </div>
              ) : null}
            </div>
          </div>

          {/* Bottom status bar: pill + hand chip + resolution & fps */}
          <div className="mt-3 flex min-h-[30px] flex-wrap items-center gap-3">
            <span
              className="inline-flex items-center gap-2 border border-[#2a3036] bg-[#1d2226] px-2.5 py-1 text-xs font-semibold tracking-wider text-[#e8ebe6]"
              data-testid="studio-status-pill"
            >
              <span
                className="inline-block h-2.5 w-2.5 rounded-full"
                style={{ backgroundColor: statusDotColor }}
                aria-hidden="true"
              />
              {st.status[statusKey]}
            </span>

            {live && vision.status.handChip ? (
              <span
                className="inline-flex items-center gap-2 border border-[#2a3036] bg-[#1d2226] px-2.5 py-1 text-xs text-[#e8ebe6]"
                data-testid="studio-hand-chip"
              >
                <span>
                  {st.handChip}: {handChipLabel}
                </span>
                <span className="inline-block h-1.5 w-16 overflow-hidden bg-[#0f1214]" aria-hidden="true">
                  <span
                    className="block h-full bg-[#ff5b38]"
                    style={{ width: `${Math.round(vision.status.handChip.progress * 100)}%` }}
                  />
                </span>
              </span>
            ) : null}

            <span className="ml-auto text-xs tabular-nums text-[#8e979e]">
              {live && vision.status.width > 0
                ? `${vision.status.width}x${vision.status.height}  ${Math.round(vision.status.fps)} fps`
                : ""}
            </span>
          </div>
        </div>

        {/* Right column: Studio control panel */}
        <aside className="flex flex-col border-t border-[#2a3036] bg-[#161a1d] p-5 lg:border-t-0 lg:border-l">
          {/* App header */}
          <div className="flex items-center gap-3">
            <StudioLogo />
            <div className="min-w-0">
              <p className="text-lg leading-tight font-bold text-[#e8ebe6]">MirrorLab</p>
              <p className="text-xs text-[#8e979e]">{st.tagline}</p>
            </div>
          </div>

          {/* Primary power button */}
          <button
            type="button"
            onClick={togglePower}
            disabled={starting}
            className={`mt-4 min-h-10 w-full px-4 py-2 text-sm font-semibold transition-colors disabled:cursor-wait disabled:opacity-60 ${
              live
                ? "border border-[#2a3036] bg-[#161a1d] text-[#e8ebe6] hover:bg-[#1d2226]"
                : "bg-[#ff5b38] text-[#0f1214] hover:bg-[#ff6e4f]"
            }`}
          >
            {starting ? st.starting : live ? st.stop : st.start}
          </button>

          {/* Segmented tabs: Look / Privacy / Output */}
          <div
            role="tablist"
            aria-label={st.tabsLabel}
            className="mt-3.5 grid grid-cols-3 gap-[3px] bg-[#0f1214] p-[3px]"
          >
            {(["look", "privacy", "output"] as const).map((key) => {
              const selected = tab === key;
              return (
                <button
                  key={key}
                  type="button"
                  role="tab"
                  id={`${idPrefix}-tab-${key}`}
                  aria-selected={selected}
                  aria-controls={`${idPrefix}-panel-${key}`}
                  onClick={() => setTab(key)}
                  className={`min-h-9 px-2 text-xs font-semibold transition-colors ${
                    selected
                      ? "bg-[#2f363d] text-[#e8ebe6]"
                      : "bg-transparent text-[#8e979e] hover:text-[#e8ebe6]"
                  }`}
                >
                  {st.tabs[key]}
                </button>
              );
            })}
          </div>

          {/* Tab content */}
          <div className="mt-3.5 flex flex-1 flex-col gap-3">
            {tab === "look" ? (
              <div
                role="tabpanel"
                id={`${idPrefix}-panel-look`}
                aria-labelledby={`${idPrefix}-tab-look`}
                className="flex flex-col gap-3"
              >
                {/* PRESET card */}
                <div className="border border-[#2a3036] bg-[#1d2226] p-3.5">
                  <label
                    htmlFor={`${idPrefix}-preset`}
                    className="block text-[11px] font-semibold tracking-wider text-[#8e979e] uppercase"
                  >
                    {st.sections.preset}
                  </label>
                  <select
                    id={`${idPrefix}-preset`}
                    value={activePreset}
                    onChange={(event) => applyPreset(event.target.value as PresetId)}
                    className="mt-2.5 min-h-9 w-full border border-[#2a3036] bg-[#0f1214] px-2.5 text-sm text-[#e8ebe6] focus:border-[#ff5b38] focus:outline-none"
                  >
                    {PRESET_ORDER.map((presetId) => (
                      <option key={presetId} value={presetId}>
                        {st.presets[presetId]}
                      </option>
                    ))}
                  </select>
                </div>

                {/* BACKGROUND card */}
                <div className="border border-[#2a3036] bg-[#1d2226] p-3.5">
                  <p className="text-[11px] font-semibold tracking-wider text-[#8e979e] uppercase">
                    {st.sections.background}
                  </p>
                  <div className="mt-2.5 grid grid-cols-5 gap-2">
                    {STUDIO_BACKGROUNDS.map((mode) => {
                      const selected = background === mode;
                      return (
                        <button
                          key={mode}
                          type="button"
                          aria-pressed={selected}
                          onClick={() => handleSelectBackground(mode)}
                          className="group flex flex-col items-center gap-1.5 text-center"
                        >
                          <span
                            className={`block aspect-[58/40] w-full overflow-hidden border-2 transition-colors ${
                              selected
                                ? "border-[#ff5b38]"
                                : "border-[#2a3036] group-hover:border-[#8e979e]"
                            }`}
                          >
                            <BackgroundTileGraphic mode={mode} imageUrl={bgImageUrl} />
                          </span>
                          <span
                            className={`text-[11px] leading-tight ${
                              selected ? "font-semibold text-[#e8ebe6]" : "text-[#8e979e]"
                            }`}
                          >
                            {st.backgrounds[mode]}
                          </span>
                        </button>
                      );
                    })}
                  </div>

                  {/* Local background image picker */}
                  <div className="mt-3.5 flex items-center gap-3">
                    <button
                      type="button"
                      onClick={() => fileInputRef.current?.click()}
                      aria-label={st.bgImage.pick}
                      className="h-[54px] w-[96px] shrink-0 overflow-hidden border border-[#2a3036] bg-[#0f1214]"
                    >
                      {bgImageUrl ? (
                        <img
                          src={bgImageUrl}
                          alt={bgImageName || st.backgrounds.replace}
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <span className="grid h-full w-full place-items-center text-[#5d666d]">
                          <ImagePlaceholderIcon />
                        </span>
                      )}
                    </button>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-xs text-[#8e979e]">
                        {bgImageName ? formatImageName(bgImageName) : st.bgImage.none}
                      </p>
                      <div className="mt-1.5 grid grid-cols-2 gap-1.5">
                        <button
                          type="button"
                          onClick={() => fileInputRef.current?.click()}
                          className="min-h-8 bg-[#252b31] px-2 text-xs font-medium text-[#e8ebe6] hover:bg-[#303840]"
                        >
                          {st.bgImage.pick}
                        </button>
                        <button
                          type="button"
                          onClick={handleRemoveImage}
                          disabled={!hasImage}
                          className="min-h-8 bg-[#252b31] px-2 text-xs font-medium text-[#e8ebe6] hover:bg-[#303840] disabled:cursor-not-allowed disabled:bg-[#181c20] disabled:text-[#5d666d]"
                        >
                          {st.bgImage.remove}
                        </button>
                      </div>
                    </div>
                    <input
                      ref={fileInputRef}
                      type="file"
                      accept="image/*"
                      onChange={handlePickImage}
                      className="sr-only"
                      aria-label={st.bgImage.pick}
                    />
                  </div>
                </div>

                {/* ENHANCEMENTS card */}
                <div className="border border-[#2a3036] bg-[#1d2226] p-3.5">
                  <p className="text-[11px] font-semibold tracking-wider text-[#8e979e] uppercase">
                    {st.sections.enhance}
                  </p>
                  <div className="mt-2.5 flex flex-col gap-3">
                    <SwitchRow
                      label={st.enhance.frame}
                      description={st.enhance.frameDesc}
                      checked={framing}
                      onToggle={() => setFraming((prev) => !prev)}
                    />
                    <SwitchRow
                      label={st.enhance.light}
                      description={st.enhance.lightDesc}
                      checked={light}
                      onToggle={() => setLight((prev) => !prev)}
                    />
                    <SwitchRow
                      label={st.enhance.gestures}
                      description={st.enhance.gesturesDesc}
                      checked={gestures}
                      onToggle={() => setGestures((prev) => !prev)}
                    />
                  </div>
                </div>
              </div>
            ) : null}

            {tab === "privacy" ? (
              <div
                role="tabpanel"
                id={`${idPrefix}-panel-privacy`}
                aria-labelledby={`${idPrefix}-tab-privacy`}
                className="flex flex-col gap-3"
              >
                {/* PRIVACY card */}
                <div className="border border-[#2a3036] bg-[#1d2226] p-3.5">
                  <p className="text-[11px] font-semibold tracking-wider text-[#8e979e] uppercase">
                    {st.sections.privacy}
                  </p>

                  <div className="mt-2.5 flex items-baseline justify-between gap-2">
                    <label
                      htmlFor={`${idPrefix}-cover-input`}
                      className="text-xs font-semibold text-[#e8ebe6]"
                    >
                      {st.privacy.messageLabel}
                    </label>
                    <span
                      className="text-xs tabular-nums text-[#8e979e]"
                      data-testid="cover-counter"
                    >
                      {formatCoverCounter(coverText, MAX_COVER_TEXT)}
                    </span>
                  </div>

                  <div className="mt-1.5 flex gap-2">
                    <input
                      id={`${idPrefix}-cover-input`}
                      type="text"
                      value={coverText}
                      maxLength={MAX_COVER_TEXT}
                      onChange={(event) => setCoverText(clampCoverText(event.target.value, MAX_COVER_TEXT))}
                      className="min-h-9 min-w-0 flex-1 border border-[#2a3036] bg-[#0f1214] px-2.5 text-sm text-[#e8ebe6] focus:border-[#ff5b38] focus:outline-none"
                    />
                    <button
                      type="button"
                      onClick={() => setCoverText(st.privacy.defaultMessage)}
                      className="min-h-9 shrink-0 bg-[#252b31] px-3 text-xs font-medium text-[#e8ebe6] hover:bg-[#303840]"
                    >
                      {st.privacy.reset}
                    </button>
                  </div>

                  {/* Cover preview card */}
                  <div
                    className="relative mt-3 flex min-h-[82px] items-center justify-center border border-[#2a3036] px-3 py-5 text-center"
                    style={{ background: "linear-gradient(180deg, rgb(42, 38, 38) 0%, rgb(26, 22, 22) 100%)" }}
                    data-testid="cover-preview-card"
                  >
                    <span className="absolute top-1.5 left-2.5 text-[10px] text-[#8e979e]">
                      {st.privacy.previewLabel}
                    </span>
                    <span className="max-w-full break-words text-sm font-semibold text-[#dcd6d6]">
                      {coverText.trim() || "\u00A0"}
                    </span>
                  </div>

                  <button
                    type="button"
                    onClick={() => setCovered((prev) => !prev)}
                    aria-pressed={covered}
                    className={`mt-3 min-h-9 w-full px-3 text-xs font-semibold transition-colors ${
                      covered
                        ? "bg-[#303840] text-[#e8ebe6] hover:bg-[#3a444e]"
                        : "bg-[#252b31] text-[#e8ebe6] hover:bg-[#303840]"
                    }`}
                  >
                    {covered ? st.privacy.uncover : st.privacy.cover}
                  </button>

                  <p className="mt-2.5 text-xs leading-relaxed text-[#8e979e]">{st.privacy.hint}</p>
                </div>

                {/* REACTIONS card */}
                <div className="border border-[#2a3036] bg-[#1d2226] p-3.5">
                  <p className="text-[11px] font-semibold tracking-wider text-[#8e979e] uppercase">
                    {st.sections.reactions}
                  </p>
                  <div className="mt-2.5 grid grid-cols-4 gap-1.5">
                    {STUDIO_REACTIONS.map((kind) => (
                      <button
                        key={kind}
                        type="button"
                        onClick={() => {
                          if (!live || covered) return;
                          vision.spawnReaction(kind);
                        }}
                        disabled={!live || covered}
                        className="flex min-h-12 flex-col items-center justify-center gap-0.5 bg-[#252b31] px-1 py-1.5 text-[11px] font-medium text-[#e8ebe6] hover:bg-[#303840] disabled:cursor-not-allowed disabled:bg-[#181c20] disabled:text-[#5d666d]"
                      >
                        <span aria-hidden="true" className="text-sm leading-none">
                          {REACTION_ICONS[kind]}
                        </span>
                        <span>{st.reactions[kind]}</span>
                      </button>
                    ))}
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleSnapshot()}
                    disabled={!live}
                    className="mt-2.5 min-h-9 w-full bg-[#252b31] px-3 text-xs font-medium text-[#e8ebe6] hover:bg-[#303840] disabled:cursor-not-allowed disabled:bg-[#181c20] disabled:text-[#5d666d]"
                  >
                    {st.snapshot}
                  </button>
                </div>
              </div>
            ) : null}

            {tab === "output" ? (
              <div
                role="tabpanel"
                id={`${idPrefix}-panel-output`}
                aria-labelledby={`${idPrefix}-tab-output`}
                className="flex flex-col gap-3"
              >
                {live && camera.devices.length > 1 ? (
                  <div className="border border-[#2a3036] bg-[#1d2226] p-3.5">
                    <label
                      htmlFor={`${idPrefix}-camera`}
                      className="block text-[11px] font-semibold tracking-wider text-[#8e979e] uppercase"
                    >
                      {st.sections.camera}
                    </label>
                    <select
                      id={`${idPrefix}-camera`}
                      value={camera.deviceId ?? ""}
                      onChange={(event) => camera.selectDevice(event.target.value)}
                      className="mt-2.5 min-h-9 w-full border border-[#2a3036] bg-[#0f1214] px-2.5 text-sm text-[#e8ebe6] focus:border-[#ff5b38] focus:outline-none"
                    >
                      {camera.devices.map((device) => (
                        <option key={device.deviceId} value={device.deviceId}>
                          {device.label}
                        </option>
                      ))}
                    </select>
                  </div>
                ) : null}

                <div className="border border-[#2a3036] bg-[#1d2226] p-3.5">
                  <p className="text-[11px] font-semibold tracking-wider text-[#8e979e] uppercase">
                    {st.sections.output}
                  </p>
                  <p className="mt-2 inline-block border border-[#2a3036] bg-[#0f1214] px-2 py-0.5 text-[11px] font-medium text-[#86efc0]">
                    {st.output.badge}
                  </p>
                  <h3 className="mt-2.5 text-sm font-semibold text-[#e8ebe6]">{st.output.title}</h3>
                  <p className="mt-1.5 text-xs leading-relaxed text-[#8e979e]">{st.output.body}</p>

                  <div className="mt-3.5 flex flex-col gap-2">
                    {platforms.map((platform) => (
                      <a
                        key={platform.id}
                        href={RELEASES_URL}
                        rel="noreferrer noopener"
                        data-download={platform.id}
                        className={`flex min-h-9 items-center justify-between px-3 py-2 text-xs font-semibold transition-colors ${
                          platform.recommended
                            ? "bg-[#ff5b38] text-[#0f1214] hover:bg-[#ff6e4f]"
                            : "bg-[#252b31] text-[#e8ebe6] hover:bg-[#303840]"
                        }`}
                      >
                        <span>{strings.download.cta.replace("{os}", platform.name)}</span>
                        <span
                          className={`text-[11px] font-normal ${
                            platform.recommended ? "text-[#0f1214]/80" : "text-[#8e979e]"
                          }`}
                        >
                          {platform.recommended ? st.output.detected : platform.file}
                        </span>
                      </a>
                    ))}
                  </div>

                  <p className="mt-3 text-xs">
                    <a className="link text-[#e8ebe6]" href={routeFor("download", lang)}>
                      {st.output.downloadPage}
                    </a>
                  </p>
                </div>
              </div>
            ) : null}
          </div>

          {/* Panel footer */}
          <div className="mt-4 border-t border-[#2a3036] pt-3 text-[11px] text-[#8e979e]">
            <p>{st.footer.localNote}</p>
            <p className="mt-1">{st.footer.shortcuts}</p>
          </div>
        </aside>
      </div>
    </div>
  );
}

interface SwitchRowProps {
  label: string;
  description: string;
  checked: boolean;
  onToggle: () => void;
}

function SwitchRow({ label, description, checked, onToggle }: SwitchRowProps) {
  return (
    <div className="flex items-center justify-between gap-3">
      <div className="min-w-0">
        <p className="text-xs font-semibold text-[#e8ebe6]">{label}</p>
        <p className="text-[11px] text-[#8e979e]">{description}</p>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        onClick={onToggle}
        className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
          checked ? "bg-[#ff5b38]" : "bg-[#2a3036]"
        }`}
      >
        <span
          className={`inline-block h-[18px] w-[18px] rounded-full bg-[#e8ebe6] transition-transform ${
            checked ? "translate-x-[23px]" : "translate-x-[3px]"
          }`}
        />
      </button>
    </div>
  );
}

function subscribeNoop(): () => void {
  return () => {};
}

function getClientPlatform(): PlatformId | null {
  return detectPlatform(navigator);
}

function getServerPlatform(): PlatformId | null {
  return null;
}

function StudioLogo() {
  return (
    <svg viewBox="0 0 34 34" className="h-[34px] w-[34px] shrink-0" aria-hidden="true">
      <rect width="34" height="34" rx="8" fill="#0f1214" />
      <circle cx="17" cy="17" r="9.5" fill="none" stroke="#e8ebe6" strokeWidth="2.2" />
      <circle cx="17" cy="17" r="3.2" fill="#e8ebe6" />
      <circle cx="27" cy="7" r="3" fill="#ff5b38" />
    </svg>
  );
}

function ImagePlaceholderIcon() {
  return (
    <svg viewBox="0 0 48 30" className="h-7 w-11" aria-hidden="true">
      <rect x="2" y="2" width="44" height="26" rx="2" fill="none" stroke="currentColor" strokeWidth="1.5" />
      <polygon points="8,24 19,12 29,24" fill="currentColor" opacity="0.7" />
      <polygon points="22,24 31,15 40,24" fill="currentColor" opacity="0.45" />
      <circle cx="34" cy="9" r="2.8" fill="currentColor" />
    </svg>
  );
}

function BackgroundTileGraphic({ mode, imageUrl }: { mode: BackgroundMode; imageUrl: string | null }) {
  if (mode === "replace" && imageUrl) {
    return <img src={imageUrl} alt="" className="h-full w-full object-cover" />;
  }
  const palette: Record<BackgroundMode, { bg: string; figure: string }> = {
    off: { bg: "#2b3238", figure: "#68737c" },
    blur: { bg: "#34404a", figure: "#9aa5ad" },
    replace: { bg: "#222a30", figure: "#4d5a64" },
    green: { bg: "#00b140", figure: "#00802d" },
    black: { bg: "#000000", figure: "#2a2f33" },
  };
  const pal = palette[mode];

  if (mode === "replace") {
    return (
      <svg viewBox="0 0 58 40" className="h-full w-full" aria-hidden="true">
        <rect width="58" height="40" fill={pal.bg} />
        <polygon points="6,36 22,18 34,36" fill={pal.figure} />
        <polygon points="26,36 40,23 56,36" fill="#6a767f" />
        <circle cx="47" cy="13" r="5" fill="#8e979e" />
      </svg>
    );
  }

  return (
    <svg viewBox="0 0 58 40" className="h-full w-full" aria-hidden="true">
      <rect width="58" height="40" fill={pal.bg} />
      {mode === "blur" ? (
        <>
          <circle cx="15" cy="14" r="12" fill="#42505b" />
          <circle cx="46" cy="10" r="11" fill="#566673" />
          <circle cx="50" cy="34" r="12" fill="#3a4852" />
        </>
      ) : null}
      <circle cx="29" cy="15" r="7" fill={pal.figure} />
      <ellipse cx="29" cy="40" rx="17" ry="15" fill={pal.figure} />
    </svg>
  );
}
