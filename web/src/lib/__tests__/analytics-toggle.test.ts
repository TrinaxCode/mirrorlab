import { fireEvent } from "@testing-library/dom";
import { beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";

import { STORAGE_KEYS } from "../../hooks/useLocalStorage";
import * as analytics from "../analytics";
import { mountAnalyticsToggle } from "../analytics-toggle";

function markup(): HTMLElement {
  document.body.innerHTML = `
    <div data-stats data-on="On" data-off="Off" data-hint="Hint" data-refused="Refused" data-failed="Failed">
      <button role="switch" aria-checked="false" disabled><span data-stats-state>Off</span></button>
      <p data-stats-hint>Hint</p>
    </div>`;
  return document.querySelector<HTMLElement>("[data-stats]")!;
}

const button = () => document.querySelector("button")!;

describe("analytics opt-in", () => {
  let enable: MockInstance<typeof analytics.enableAnalytics>;
  let disable: MockInstance<typeof analytics.disableAnalytics>;

  beforeEach(() => {
    enable = vi.spyOn(analytics, "enableAnalytics").mockResolvedValue(true);
    disable = vi.spyOn(analytics, "disableAnalytics").mockImplementation(() => {});
  });

  it("starts off and loads nothing until asked", () => {
    mountAnalyticsToggle(markup());
    expect(button()).toHaveAttribute("aria-checked", "false");
    expect(button()).toBeEnabled();
    expect(enable).not.toHaveBeenCalled();
  });

  it("turns on, remembers the choice and turns off again", () => {
    mountAnalyticsToggle(markup());
    fireEvent.click(button());
    expect(button()).toHaveAttribute("aria-checked", "true");
    expect(button()).toHaveTextContent("On");
    expect(window.localStorage.getItem(STORAGE_KEYS.analytics)).toBe("true");
    expect(enable).toHaveBeenCalledTimes(1);

    fireEvent.click(button());
    expect(button()).toHaveAttribute("aria-checked", "false");
    expect(window.localStorage.getItem(STORAGE_KEYS.analytics)).toBe("false");
    expect(disable).toHaveBeenCalledTimes(1);
  });

  it("starts statistics on the next page when already granted", () => {
    window.localStorage.setItem(STORAGE_KEYS.analytics, "true");
    mountAnalyticsToggle(markup());
    expect(button()).toHaveAttribute("aria-checked", "true");
    expect(enable).toHaveBeenCalledTimes(1);
  });

  it("says so when the SDK cannot load", async () => {
    enable.mockResolvedValue(false);
    mountAnalyticsToggle(markup());
    fireEvent.click(button());
    await vi.waitFor(() => expect(document.querySelector("p")).toHaveTextContent("Failed"));
  });

  it("is not offered when the browser sends Do Not Track", () => {
    Object.defineProperty(window.navigator, "doNotTrack", { value: "1", configurable: true });
    try {
      window.localStorage.setItem(STORAGE_KEYS.analytics, "true");
      mountAnalyticsToggle(markup());
      expect(button()).toBeDisabled();
      expect(button()).toHaveAttribute("aria-checked", "false");
      expect(document.querySelector("p")).toHaveTextContent("Refused");
      expect(enable).not.toHaveBeenCalled();
    } finally {
      Reflect.deleteProperty(window.navigator, "doNotTrack");
    }
  });
});
