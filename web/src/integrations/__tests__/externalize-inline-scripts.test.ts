import { describe, expect, it } from "vitest";

import { externalizeInlineScripts } from "../externalize-inline-scripts";

describe("externalizeInlineScripts", () => {
  it("moves inline code to a file, keeping its position and type", () => {
    const { html, files } = externalizeInlineScripts('<a></a><script>go()</script><script type="module">m()</script>');
    const names = [...files.keys()];
    expect(names).toHaveLength(2);
    expect(files.get(String(names[0]))).toBe("go()");
    expect(html).toBe(
      `<a></a><script src="/assets/${names[0]}"></script><script type="module" src="/assets/${names[1]}"></script>`,
    );
  });

  it("leaves external scripts and data blocks alone", () => {
    const source = '<script src="/a.js"></script><script type="application/ld+json">{"a":1}</script>';
    const { html, files } = externalizeInlineScripts(source);
    expect(html).toBe(source);
    expect(files.size).toBe(0);
  });

  it("names identical code once", () => {
    expect(externalizeInlineScripts("<script>x</script><script>x</script>").files.size).toBe(1);
  });
});
