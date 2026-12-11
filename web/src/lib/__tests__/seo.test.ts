import { describe, expect, it } from "vitest";

import { COPY } from "../../content/site-copy";
import { langFromPath, pathForLang, STRINGS } from "../i18n";
import { PAGES, jsonLd, pageUrl, parseVersion, routeFor, serializeJsonLd } from "../seo";
import { SITE_URL } from "../site";

describe("routing", () => {
  it("keeps Spanish at / and English at /en/", () => {
    expect(routeFor("home", "es")).toBe("/");
    expect(routeFor("home", "en")).toBe("/en/");
    expect(routeFor("download", "es")).toBe("/download/");
    expect(routeFor("download", "en")).toBe("/en/download/");
    expect(pageUrl("guide", "en")).toBe(`${SITE_URL}/en/guide/`);
    expect(pathForLang("en")).toBe("/en/");
    expect(langFromPath("/en/demo/")).toBe("en");
  });
});

describe("version", () => {
  it("reads the package version from version.py", () => {
    expect(parseVersion("__version_info__ = (2, 2, 0)\n")).toBe("2.2.0");
    expect(parseVersion("nothing here")).toBe("");
  });
});

describe.each(["es", "en"] as const)("structured data (%s)", (lang) => {
  const graph = jsonLd(lang, "home", "2.2.0")["@graph"];

  it("describes the app, its author and its questions", () => {
    expect(graph.map((node) => node["@type"])).toEqual(["WebSite", "Person", "SoftwareApplication", "FAQPage"]);
    const app = graph.find((node) => node["@type"] === "SoftwareApplication");
    expect(app?.operatingSystem).toBe("Windows, macOS, Linux");
    expect(app?.softwareVersion).toBe("2.2.0");
    expect(app?.isAccessibleForFree).toBe(true);
    expect(graph.find((node) => node["@type"] === "FAQPage")?.mainEntity).toHaveLength(STRINGS[lang].faq.items.length);
  });

  it("only claims a FAQ on the page that shows it", () => {
    expect(jsonLd(lang, "download", "")["@graph"].map((node) => node["@type"])).not.toContain("FAQPage");
  });

  it("gives every page a title and description that fit search results", () => {
    for (const page of PAGES) {
      expect(COPY[lang].meta[page].title.length).toBeLessThanOrEqual(70);
      expect(COPY[lang].meta[page].description.length).toBeLessThanOrEqual(320);
    }
  });
});

describe("serialisation", () => {
  it("cannot close its own script block", () => {
    expect(serializeJsonLd({ a: "</script>" })).not.toContain("</script>");
  });
});
