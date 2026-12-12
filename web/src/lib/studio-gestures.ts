/**
 * Studio browser demo logic: bindings, presets, cover text helpers,
 * background cycling, and a direct port of `mirrorlab/actions.py`'s
 * `GestureController` (majority vote, dwell, refractory, release-to-rearm).
 */

export const STUDIO_COLORS = {
  bg: "#0f1214",
  panel: "#161a1d",
  raised: "#1d2226",
  buttonBg: "#252b31",
  buttonActive: "#303840",
  disabledBg: "#181c20",
  disabledInk: "#5d666d",
  line: "#2a3036",
  ink: "#e8ebe6",
  soft: "#8e979e",
  tally: "#ff5b38",
  onTally: "#0f1214",
  signal: "#86efc0",
} as const;

export const STUDIO_BACKGROUNDS = ["off", "blur", "replace", "green", "black"] as const;
export type BackgroundMode = (typeof STUDIO_BACKGROUNDS)[number];

export const STUDIO_REACTIONS = ["thumbs_up", "love", "ok", "star"] as const;
export type ReactionKind = (typeof STUDIO_REACTIONS)[number];

export const REACTION_ICONS: Record<ReactionKind, string> = {
  thumbs_up: "👍",
  love: "❤️",
  ok: "👌",
  star: "⭐",
};

export const MAX_COVER_TEXT = 80;

export type StudioAction =
  | "privacy"
  | "background_next"
  | "reaction:thumbs_up"
  | "reaction:love"
  | "reaction:ok"
  | "reaction:star";

/** Gesture -> Studio action, matching the desktop app. */
export const STUDIO_BINDINGS: Readonly<Record<string, StudioAction>> = {
  open_palm: "privacy",
  peace: "background_next",
  thumbs_up: "reaction:thumbs_up",
  ily: "reaction:love",
  ok: "reaction:ok",
  call_me: "reaction:star",
};

/** Per-gesture hold time in seconds before the action fires. */
export const STUDIO_DWELL: Readonly<Record<string, number>> = {
  open_palm: 1.6,
  peace: 1.0,
  thumbs_up: 0.6,
  ily: 0.6,
  ok: 0.6,
  call_me: 0.6,
};

export type PresetId = "custom" | "meeting" | "stream" | "privacy" | "clean";

export interface StudioLookConfig {
  background: BackgroundMode;
  framing: boolean;
  light: boolean;
  gestures: boolean;
}

export const STUDIO_PRESETS: Readonly<Record<Exclude<PresetId, "custom">, StudioLookConfig>> = {
  meeting: { background: "blur", framing: true, light: true, gestures: true },
  stream: { background: "green", framing: false, light: true, gestures: true },
  privacy: { background: "blur", framing: false, light: false, gestures: true },
  clean: { background: "off", framing: false, light: false, gestures: false },
};

export const PRESET_ORDER: readonly PresetId[] = ["custom", "meeting", "stream", "privacy", "clean"];

/** Return the built-in preset matching `config`, or `"custom"` when none matches. */
export function resolvePresetId(config: StudioLookConfig): PresetId {
  for (const id of ["meeting", "stream", "privacy", "clean"] as const) {
    const preset = STUDIO_PRESETS[id];
    if (
      preset.background === config.background &&
      preset.framing === config.framing &&
      preset.light === config.light &&
      preset.gestures === config.gestures
    ) {
      return id;
    }
  }
  return "custom";
}

// --------------------------------------------------------------------------- //
// Background mode helpers
// --------------------------------------------------------------------------- //

/** Modes reachable when cycling with a gesture or keyboard shortcut. */
export function usableBackgrounds(hasImage: boolean): readonly BackgroundMode[] {
  return hasImage ? STUDIO_BACKGROUNDS : STUDIO_BACKGROUNDS.filter((mode) => mode !== "replace");
}

/** Cycle to the next usable background mode, matching `StudioState._apply("background_next")`. */
export function nextBackgroundMode(current: BackgroundMode, hasImage: boolean): BackgroundMode {
  const modes = usableBackgrounds(hasImage);
  const index = modes.indexOf(current);
  return modes[(index + 1) % modes.length];
}

// --------------------------------------------------------------------------- //
// Cover text & image name helpers (ported from `desktop/ui_helpers.py`)
// --------------------------------------------------------------------------- //

/**
 * Keep typed cover text single-line, free of control characters, and at most
 * `maxLen` characters while preserving trailing spaces while typing.
 */
export function clampCoverText(text: string, maxLen = MAX_COVER_TEXT): string {
  const limit = Math.max(0, Math.floor(maxLen));
  let cleaned = "";
  for (const ch of text) {
    const code = ch.charCodeAt(0);
    if (ch === "\r" || ch === "\n" || ch === "\t") {
      cleaned += " ";
    } else if (code >= 0x20 && code !== 0x7f) {
      cleaned += ch;
    }
  }
  return Array.from(cleaned).slice(0, limit).join("");
}

/** Collapse runs of whitespace and clamp to `maxLen` characters. */
export function normalizeCoverText(text: string, maxLen = MAX_COVER_TEXT): string {
  const limit = Math.max(0, Math.floor(maxLen));
  const collapsed = clampCoverText(text, text.length).trim().replace(/\s+/g, " ");
  return Array.from(collapsed).slice(0, limit).join("");
}

/** Compact `n/80` counter matching the desktop privacy panel. */
export function formatCoverCounter(text: string, maxLen = MAX_COVER_TEXT): string {
  return `${Array.from(text).length}/${Math.max(0, Math.floor(maxLen))}`;
}

/** Shorten a long local file name while keeping its extension readable. */
export function formatImageName(name: string, maxChars = 28): string {
  const trimmed = name.trim();
  if (!trimmed) return "";
  const limit = Math.max(6, Math.floor(maxChars));
  if (trimmed.length <= limit) return trimmed;
  const dot = trimmed.lastIndexOf(".");
  if (dot > 0 && trimmed.length - dot < limit - 3) {
    const suffix = trimmed.slice(dot);
    const keep = limit - suffix.length - 1;
    return `${trimmed.slice(0, keep)}…${suffix}`;
  }
  return `${trimmed.slice(0, limit - 1)}…`;
}

// --------------------------------------------------------------------------- //
// GestureController (ported from `src/mirrorlab/actions.py`)
// --------------------------------------------------------------------------- //

export interface GestureCandidate {
  name: string;
  score: number;
}

export interface StudioGestureEvent {
  action: string;
  gesture: string;
  score: number;
  timestamp: number;
}

export interface GestureControllerOptions {
  bindings?: Readonly<Record<string, string>>;
  /** Default hold time in seconds when a gesture has no override. */
  dwell?: number;
  /** Per-gesture hold time overrides in seconds. */
  dwellOverrides?: Readonly<Record<string, number>>;
  /** Seconds to ignore a gesture after it fires. */
  refractory?: number;
  /** Number of frames in the majority-vote sliding window. */
  history?: number;
  /** Master switch. */
  enabled?: boolean;
}

interface DwellState {
  name: string;
  started: number;
  progress: number;
  armed: boolean;
}

/**
 * Turns a stream of per-frame gesture matches into intentional, debounced actions:
 *
 * 1. Majority vote over the last `history` frames removes single-frame misreads.
 * 2. Dwell requires holding the pose continuously for `dwell` seconds.
 * 3. Refractory period prevents rapid re-triggers after firing.
 * 4. Release on the raw frame re-arms the one-shot latch.
 */
export class StudioGestureController {
  readonly bindings: Record<string, string>;
  readonly dwell: number;
  readonly dwellOverrides: Record<string, number>;
  readonly refractory: number;
  readonly historyLimit: number;
  enabled: boolean;

  private votes: string[] = [];
  private dwellState: DwellState = { name: "", started: 0, progress: 0, armed: false };
  private readonly lastFire = new Map<string, number>();
  private held = "";
  private lastProgress = 0;
  private lastGesture = "";

  constructor(options: GestureControllerOptions = {}) {
    this.bindings = { ...(options.bindings ?? STUDIO_BINDINGS) };
    this.dwell = Math.max(0, options.dwell ?? 0.6);
    this.dwellOverrides = {};
    const overrides = options.dwellOverrides ?? STUDIO_DWELL;
    for (const [key, value] of Object.entries(overrides)) {
      this.dwellOverrides[key] = Math.max(0, value);
    }
    this.refractory = Math.max(0, options.refractory ?? 0.9);
    this.historyLimit = Math.max(1, Math.floor(options.history ?? 5));
    this.enabled = options.enabled ?? true;
  }

  /** Progress in `0..1` for the gesture currently being held. */
  get progress(): number {
    return this.lastProgress;
  }

  /** Stable gesture name currently detected, or `""` when none. */
  get gesture(): string {
    return this.lastGesture;
  }

  /** Gesture currently tracked by the dwell timer, or `""`. */
  get pending(): string {
    return this.held;
  }

  /** Feed this frame's static gesture matches; returns actions that fired. */
  update(matches: readonly GestureCandidate[], timestampSec?: number): StudioGestureEvent[] {
    if (!this.enabled) return [];
    const now = timestampSec ?? performance.now() / 1000;
    const events: StudioGestureEvent[] = [];

    let best: GestureCandidate | null = null;
    for (const match of matches) {
      if (!best || match.score > best.score) best = match;
    }
    const candidate = best && best.name !== "none" ? best.name : "none";

    this.votes.push(candidate);
    if (this.votes.length > this.historyLimit) {
      this.votes.shift();
    }
    const stable = this.majority();

    // Release on the raw frame so a one-shot latch can re-arm immediately once
    // the hand leaves the pose, without waiting for the vote window to drain.
    if (candidate === "none") {
      this.resetDwell();
      this.held = "";
      this.lastProgress = 0;
      this.lastGesture = "";
      return events;
    }

    if (stable === "none") {
      // Inconclusive vote: restart the dwell clock so only a continuous hold fires.
      this.dwellState.started = now;
      this.lastProgress = 0;
      return events;
    }

    this.lastGesture = stable;
    const binding = this.bindings[stable];

    if (stable !== this.held) {
      this.held = stable;
      this.resetDwell();
      this.dwellState.name = stable;
      this.dwellState.started = now;
      this.dwellState.armed = true;
      this.lastProgress = 0;
    }

    if (!binding || !this.dwellState.armed) {
      this.lastProgress = 0;
      return events;
    }

    const hold = this.dwellOverrides[stable] ?? this.dwell;
    const elapsed = now - this.dwellState.started;
    this.dwellState.progress =
      hold <= 0 || elapsed >= hold - 1e-9 ? 1 : Math.min(1, Math.max(0, elapsed / hold));
    this.lastProgress = this.dwellState.progress;

    if (this.dwellState.progress >= 1 && this.ready(stable, now)) {
      this.lastFire.set(stable, now);
      this.dwellState.armed = false;
      events.push({
        action: binding,
        gesture: stable,
        score: best?.score ?? 0,
        timestamp: now,
      });
    }

    return events;
  }

  reset(): void {
    this.votes = [];
    this.resetDwell();
    this.held = "";
    this.lastProgress = 0;
    this.lastGesture = "";
  }

  private resetDwell(): void {
    this.dwellState.name = "";
    this.dwellState.started = 0;
    this.dwellState.progress = 0;
    this.dwellState.armed = false;
  }

  private majority(): string {
    if (this.votes.length === 0) return "none";
    const counts = new Map<string, number>();
    let top = "none";
    let topCount = 0;
    for (const vote of this.votes) {
      const next = (counts.get(vote) ?? 0) + 1;
      counts.set(vote, next);
      if (next > topCount) {
        top = vote;
        topCount = next;
      }
    }
    return topCount * 2 > this.votes.length ? top : "none";
  }

  private ready(gesture: string, now: number): boolean {
    const previous = this.lastFire.get(gesture);
    return previous === undefined || now - previous >= this.refractory;
  }
}
