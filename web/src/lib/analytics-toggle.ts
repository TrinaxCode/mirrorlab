/** The footer's opt-in switch, without a framework: it ships on every page. */

import { STORAGE_KEYS } from "../hooks/useLocalStorage";
import { disableAnalytics, enableAnalytics, trackingRefused } from "./analytics";

function readConsent(): boolean {
  try {
    return window.localStorage.getItem(STORAGE_KEYS.analytics) === "true";
  } catch {
    return false;
  }
}

function writeConsent(granted: boolean): void {
  try {
    window.localStorage.setItem(STORAGE_KEYS.analytics, String(granted));
  } catch {
    // Storage blocked: the choice lasts for this page only.
  }
}

/** `root` is the `[data-stats]` block; its data attributes carry the translated texts. */
export function mountAnalyticsToggle(root: HTMLElement): void {
  const button = root.querySelector<HTMLButtonElement>('[role="switch"]');
  const state = root.querySelector<HTMLElement>("[data-stats-state]");
  const hint = root.querySelector<HTMLElement>("[data-stats-hint]");
  if (!button || !state || !hint) return;

  const text = (key: string) => root.dataset[key] ?? "";
  const refused = trackingRefused();
  let granted = !refused && readConsent();

  const render = () => {
    button.setAttribute("aria-checked", String(granted));
    state.textContent = text(granted ? "on" : "off");
    hint.textContent = text(refused ? "refused" : "hint");
  };
  const start = () => {
    void enableAnalytics().then((ok) => {
      if (!ok && granted) hint.textContent = text("failed");
    });
  };

  button.disabled = refused;
  render();
  if (granted) start();
  button.addEventListener("click", () => {
    if (refused) return;
    granted = !granted;
    writeConsent(granted);
    render();
    if (granted) start();
    else disableAnalytics();
  });
}
