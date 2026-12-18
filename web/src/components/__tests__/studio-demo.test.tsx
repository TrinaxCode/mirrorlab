/**
 * Component tests for StudioDemo: Studio layout, tabs, cover message editing,
 * background tiles, enhancement switches and honest Output tab in both locales.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { StudioDemo } from "../StudioDemo";
import { STRINGS } from "../../lib/i18n";

describe("StudioDemo", () => {
  it("renders the desktop Studio layout in English with Look tab active", () => {
    render(<StudioDemo lang="en" />);
    const st = STRINGS.en.studio;

    expect(screen.getByTestId("studio-status-pill")).toHaveTextContent(st.status.off);
    expect(screen.getByRole("tab", { name: st.tabs.look })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: st.tabs.privacy })).toHaveAttribute("aria-selected", "false");
    expect(screen.getByRole("tab", { name: st.tabs.output })).toHaveAttribute("aria-selected", "false");

    // Five background tiles on Look tab.
    for (const label of [
      st.backgrounds.off,
      st.backgrounds.blur,
      st.backgrounds.replace,
      st.backgrounds.green,
      st.backgrounds.black,
    ]) {
      expect(screen.getByRole("button", { name: label })).toBeInTheDocument();
    }

    // Three enhancement switches with descriptions (Meeting preset defaults).
    expect(screen.getByRole("switch", { name: st.enhance.frame })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByText(st.enhance.frameDesc)).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: st.enhance.light })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("switch", { name: st.enhance.gestures })).toHaveAttribute("aria-checked", "true");
  });

  it("applies presets and toggles enhancement switches", async () => {
    const user = userEvent.setup();
    render(<StudioDemo lang="en" />);
    const st = STRINGS.en.studio;

    const presetSelect = screen.getByLabelText(st.sections.preset);
    await user.selectOptions(presetSelect, "stream");
    expect(screen.getByRole("switch", { name: st.enhance.frame })).toHaveAttribute("aria-checked", "false");
    expect(screen.getByRole("switch", { name: st.enhance.light })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("button", { name: st.backgrounds.green })).toHaveAttribute("aria-pressed", "true");

    await user.click(screen.getByRole("switch", { name: st.enhance.frame }));
    expect(screen.getByRole("switch", { name: st.enhance.frame })).toHaveAttribute("aria-checked", "true");
  });

  it("handles Privacy tab cover text, counter, reset, cover button and reactions", async () => {
    const user = userEvent.setup();
    render(<StudioDemo lang="en" />);
    const st = STRINGS.en.studio;

    await user.click(screen.getByRole("tab", { name: st.tabs.privacy }));

    const input = screen.getByLabelText(st.privacy.messageLabel);
    expect(input).toHaveValue("Be right back");
    expect(screen.getByTestId("cover-counter")).toHaveTextContent("13/80");

    await user.clear(input);
    await user.type(input, "Stepping away");
    expect(screen.getByTestId("cover-preview-card")).toHaveTextContent("Stepping away");
    expect(screen.getByTestId("cover-counter")).toHaveTextContent("13/80");

    await user.click(screen.getByRole("button", { name: st.privacy.reset }));
    expect(input).toHaveValue("Be right back");

    const coverBtn = screen.getByRole("button", { name: st.privacy.cover });
    await user.click(coverBtn);
    expect(screen.getByRole("button", { name: st.privacy.uncover })).toBeInTheDocument();

    expect(screen.getByText(st.privacy.hint)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: st.reactions.thumbs_up })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: st.reactions.love })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: st.reactions.ok })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: st.reactions.star })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: st.snapshot })).toBeDisabled();
  });

  it("explains virtual camera limitation honestly on the Output tab in Spanish", async () => {
    const user = userEvent.setup();
    render(<StudioDemo lang="es" />);
    const st = STRINGS.es.studio;

    await user.click(screen.getByRole("tab", { name: st.tabs.output }));

    expect(screen.getByText(st.output.title)).toBeInTheDocument();
    expect(screen.getByText(st.output.body)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Descargar para Windows/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Descargar para macOS/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Descargar para Linux/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: st.output.downloadPage })).toHaveAttribute("href", "/download/");
  });
});
