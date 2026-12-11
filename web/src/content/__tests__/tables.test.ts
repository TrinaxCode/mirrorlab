import { describe, expect, it } from "vitest";

import { STRINGS } from "../../lib/i18n";
import { COPY } from "../site-copy";

/** Every key path of a nested table, with array positions. */
function paths(value: unknown, prefix = ""): string[] {
  if (value === null || typeof value !== "object") return [prefix];
  return Object.entries(value).flatMap(([key, child]) => paths(child, `${prefix}.${key}`));
}

describe.each([
  ["interface strings", STRINGS],
  ["page copy", COPY],
])("%s", (_name, table) => {
  it("has an English key for every Spanish key, and the reverse", () => {
    expect(paths(table.en).sort()).toEqual(paths(table.es).sort());
  });
});
