/**
 * Unit tests for Studio gesture controller (majority vote, dwell, refractory,
 * release-to-rearm) and pure Studio helpers (cover text clamp, background mode
 * cycling, presets, filename formatting).
 */

import { describe, expect, it } from "vitest";

import {
  MAX_COVER_TEXT,
  STUDIO_BINDINGS,
  STUDIO_DWELL,
  StudioGestureController,
  clampCoverText,
  formatCoverCounter,
  formatImageName,
  nextBackgroundMode,
  normalizeCoverText,
  resolvePresetId,
  usableBackgrounds,
} from "../studio-gestures";

describe("Studio bindings & dwell defaults", () => {
  it("matches the desktop Studio gesture bindings including call_me -> star", () => {
    expect(STUDIO_BINDINGS).toEqual({
      open_palm: "privacy",
      peace: "background_next",
      thumbs_up: "reaction:thumbs_up",
      ily: "reaction:love",
      ok: "reaction:ok",
      call_me: "reaction:star",
    });
    expect(STUDIO_DWELL).toEqual({
      open_palm: 1.6,
      peace: 1.0,
      thumbs_up: 0.6,
      ily: 0.6,
      ok: 0.6,
      call_me: 0.6,
    });
  });
});

describe("StudioGestureController", () => {
  const pose = (name: string, score = 0.9) => [{ name, score }];

  it("requires a continuous dwell before firing open_palm (1.6 s)", () => {
    const controller = new StudioGestureController();
    expect(controller.update(pose("open_palm"), 0.0)).toEqual([]);
    expect(controller.gesture).toBe("open_palm");
    expect(controller.progress).toBeCloseTo(0, 5);

    expect(controller.update(pose("open_palm"), 0.8)).toEqual([]);
    expect(controller.progress).toBeCloseTo(0.5, 5);

    expect(controller.update(pose("open_palm"), 1.59)).toEqual([]);
    expect(controller.progress).toBeLessThan(1);

    const fired = controller.update(pose("open_palm"), 1.6);
    expect(fired).toHaveLength(1);
    expect(fired[0]).toMatchObject({ action: "privacy", gesture: "open_palm" });
    expect(controller.progress).toBe(1);
  });

  it("fires peace (1.0 s) and call_me -> star (0.6 s) on their respective dwells", () => {
    const controller = new StudioGestureController();
    controller.update(pose("peace"), 0.0);
    expect(controller.update(pose("peace"), 0.9)).toEqual([]);
    expect(controller.update(pose("peace"), 1.0)[0]?.action).toBe("background_next");

    // Release and feed enough call_me frames to win the 5-frame majority vote.
    controller.update([], 1.1);
    controller.update([], 1.2);
    controller.update(pose("call_me"), 2.0);
    controller.update(pose("call_me"), 2.02);
    controller.update(pose("call_me"), 2.04); // 3/5 majority achieved here
    expect(controller.update(pose("call_me"), 2.5)).toEqual([]);
    const starEvents = controller.update(pose("call_me"), 2.64);
    expect(starEvents).toHaveLength(1);
    expect(starEvents[0]?.action).toBe("reaction:star");
  });

  it("uses majority vote so a single-frame flicker does not hijack the gesture", () => {
    const controller = new StudioGestureController({ history: 5, dwellOverrides: { peace: 1.0 } });
    // Fill majority window with peace.
    controller.update(pose("peace"), 0.0);
    controller.update(pose("peace"), 0.1);
    controller.update(pose("peace"), 0.2);
    // One stray frame of thumbs_up is outvoted (3 peace vs 1 thumbs_up).
    const events = controller.update(pose("thumbs_up"), 0.3);
    expect(events).toEqual([]);
    expect(controller.gesture).toBe("peace");
    expect(controller.progress).toBeCloseTo(0.3, 5);
  });

  it("resets dwell clock when votes are tied/inconclusive", () => {
    const controller = new StudioGestureController({ history: 4, dwellOverrides: { peace: 0.5 } });
    controller.update(pose("peace"), 0.0);
    controller.update(pose("peace"), 0.1);
    // Two frames of another gesture produce a 2-2 tie -> inconclusive.
    controller.update(pose("ok"), 0.2);
    controller.update(pose("ok"), 0.3);
    expect(controller.progress).toBe(0);
  });

  it("enforces one-shot latch and requires a raw release to re-arm", () => {
    const controller = new StudioGestureController({ refractory: 0.5, dwellOverrides: { ok: 0.6 } });
    controller.update(pose("ok"), 0.0);
    expect(controller.update(pose("ok"), 0.6)).toHaveLength(1);

    // Continuing to hold well past refractory must never re-fire.
    expect(controller.update(pose("ok"), 1.5)).toEqual([]);
    expect(controller.update(pose("ok"), 3.0)).toEqual([]);
    expect(controller.progress).toBe(0);

    // One empty frame releases on raw candidate === "none".
    expect(controller.update([], 3.1)).toEqual([]);
    expect(controller.pending).toBe("");

    // Holding again after release + refractory fires once more.
    controller.update(pose("ok"), 3.2);
    const second = controller.update(pose("ok"), 3.8);
    expect(second).toHaveLength(1);
    expect(second[0]?.action).toBe("reaction:ok");
  });

  it("blocks firing during the refractory window even after release", () => {
    const controller = new StudioGestureController({ refractory: 1.0, dwellOverrides: { ily: 0.2 }, history: 1 });
    controller.update(pose("ily"), 0.0);
    expect(controller.update(pose("ily"), 0.2)).toHaveLength(1);

    // Release and re-hold immediately; 0.5 s is still inside the 1.0 s refractory window.
    controller.update([], 0.3);
    controller.update(pose("ily"), 0.4);
    expect(controller.update(pose("ily"), 0.6)).toEqual([]);

    // Once refractory has passed (now >= 1.2), the still-armed hold fires.
    expect(controller.update(pose("ily"), 1.2)).toHaveLength(1);
  });

  it("returns no events when disabled and clears state on reset()", () => {
    const controller = new StudioGestureController({ enabled: false });
    expect(controller.update(pose("thumbs_up"), 0.0)).toEqual([]);
    expect(controller.update(pose("thumbs_up"), 1.0)).toEqual([]);

    controller.enabled = true;
    controller.update(pose("thumbs_up"), 2.0);
    expect(controller.gesture).toBe("thumbs_up");
    controller.reset();
    expect(controller.gesture).toBe("");
    expect(controller.progress).toBe(0);
    expect(controller.pending).toBe("");
  });

  it("ignores unbound gestures", () => {
    const controller = new StudioGestureController();
    expect(controller.update(pose("spock"), 0.0)).toEqual([]);
    expect(controller.update(pose("spock"), 2.0)).toEqual([]);
    expect(controller.progress).toBe(0);
  });
});

describe("cover text helpers", () => {
  it("clamps cover text to 80 characters and cleans control characters", () => {
    const long = "a".repeat(120);
    expect(clampCoverText(long)).toHaveLength(MAX_COVER_TEXT);
    expect(clampCoverText("Line 1\nLine\t2\x00!")).toBe("Line 1 Line 2!");
    // Preserves trailing space while typing.
    expect(clampCoverText("Be right ")).toBe("Be right ");
  });

  it("normalises whitespace and formats the character counter", () => {
    expect(normalizeCoverText("  Vuelvo   enseguida \n ")).toBe("Vuelvo enseguida");
    expect(formatCoverCounter("Be right back")).toBe("13/80");
    expect(formatCoverCounter("")).toBe("0/80");
  });

  it("shortens long image filenames while keeping the extension", () => {
    expect(formatImageName("office.jpg")).toBe("office.jpg");
    const elided = formatImageName("my-very-long-home-office-background-photo.jpeg", 20);
    expect(elided.length).toBeLessThanOrEqual(20);
    expect(elided.endsWith(".jpeg")).toBe(true);
    expect(elided).toContain("…");
  });
});

describe("background mode cycling & presets", () => {
  it("skips replace when no local image is selected", () => {
    expect(usableBackgrounds(false)).toEqual(["off", "blur", "green", "black"]);
    expect(nextBackgroundMode("off", false)).toBe("blur");
    expect(nextBackgroundMode("blur", false)).toBe("green");
    expect(nextBackgroundMode("green", false)).toBe("black");
    expect(nextBackgroundMode("black", false)).toBe("off");
  });

  it("includes replace in the cycle when an image is loaded", () => {
    expect(usableBackgrounds(true)).toEqual(["off", "blur", "replace", "green", "black"]);
    expect(nextBackgroundMode("blur", true)).toBe("replace");
    expect(nextBackgroundMode("replace", true)).toBe("green");
  });

  it("resolves built-in presets and falls back to custom", () => {
    expect(resolvePresetId({ background: "blur", framing: true, light: true, gestures: true })).toBe("meeting");
    expect(resolvePresetId({ background: "green", framing: false, light: true, gestures: true })).toBe("stream");
    expect(resolvePresetId({ background: "blur", framing: false, light: false, gestures: true })).toBe("privacy");
    expect(resolvePresetId({ background: "off", framing: false, light: false, gestures: false })).toBe("clean");
    expect(resolvePresetId({ background: "black", framing: true, light: false, gestures: true })).toBe("custom");
  });
});
