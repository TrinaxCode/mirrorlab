/** Which desktop installer fits the visitor, if any. */

export type PlatformId = "windows" | "macos" | "linux";

export interface NavigatorHints {
  platform: string;
  userAgent: string;
  maxTouchPoints: number;
}

/** `null` on phones, tablets, ChromeOS and anything unknown: there is no installer for them. */
export function detectPlatform({ platform, userAgent, maxTouchPoints }: NavigatorHints): PlatformId | null {
  const hint = `${platform} ${userAgent}`.toLowerCase();
  if (/android|iphone|ipad|ipod|cros/.test(hint)) return null;
  if (hint.includes("windows") || hint.includes("win32")) return "windows";
  // iPadOS asks for desktop pages as a Mac; only a real Mac has no touch screen.
  if (hint.includes("mac")) return maxTouchPoints > 1 ? null : "macos";
  return hint.includes("linux") ? "linux" : null;
}
