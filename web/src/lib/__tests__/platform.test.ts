import { describe, expect, it } from "vitest";

import { detectPlatform } from "../platform";

describe("detectPlatform", () => {
  it.each([
    ["Win32", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", 0, "windows"],
    ["MacIntel", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", 0, "macos"],
    ["Linux x86_64", "Mozilla/5.0 (X11; Linux x86_64)", 0, "linux"],
  ])("recognises %s", (platform, userAgent, touch, expected) => {
    expect(detectPlatform({ platform, userAgent, maxTouchPoints: touch })).toBe(expected);
  });

  it.each([
    ["Linux armv8l", "Mozilla/5.0 (Linux; Android 15)", 5],
    ["iPhone", "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)", 5],
    ["MacIntel", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", 5],
    ["Linux x86_64", "Mozilla/5.0 (X11; CrOS x86_64 14541.0.0)", 0],
    ["", "SomeBot/1.0", 0],
  ])("recommends nothing where there is no installer (%s)", (platform, userAgent, touch) => {
    expect(detectPlatform({ platform, userAgent, maxTouchPoints: touch })).toBeNull();
  });
});
