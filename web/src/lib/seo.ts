/** URLs and structured data shared by every page. */

import { COPY } from "../content/site-copy";
import { STRINGS, pathForLang, type Lang } from "./i18n";
import { AUTHOR_NAME, AUTHOR_URL, RELEASES_URL, REPO_URL, SITE_NAME, SITE_URL } from "./site";

export const PAGES = ["home", "download", "guide", "demo"] as const;
export type Page = (typeof PAGES)[number];

export const SCREENSHOT = "/screenshots/desktop-app.png";

export function routeFor(page: Page, lang: Lang): string {
  return page === "home" ? pathForLang(lang) : `${pathForLang(lang)}${page}/`;
}

export function pageUrl(page: Page, lang: Lang): string {
  return `${SITE_URL}${routeFor(page, lang)}`;
}

/** The version from `src/mirrorlab/version.py`, so structured data never goes stale. */
export function parseVersion(source: string): string {
  const match = /__version_info__\s*=\s*\((\d+),\s*(\d+),\s*(\d+)\)/.exec(source);
  return match ? `${match[1]}.${match[2]}.${match[3]}` : "";
}

export function jsonLd(lang: Lang, page: Page, version: string): { "@context": string; "@graph": Record<string, unknown>[] } {
  const author = { "@id": `${SITE_URL}/#author` };
  const graph: Record<string, unknown>[] = [
    {
      "@type": "WebSite",
      "@id": `${SITE_URL}/#website`,
      url: `${SITE_URL}/`,
      name: SITE_NAME,
      inLanguage: ["es", "en"],
      publisher: author,
    },
    { "@type": "Person", "@id": `${SITE_URL}/#author`, name: AUTHOR_NAME, url: AUTHOR_URL, sameAs: [AUTHOR_URL] },
    {
      "@type": "SoftwareApplication",
      "@id": `${SITE_URL}/#app`,
      name: SITE_NAME,
      url: pageUrl(page, lang),
      description: COPY[lang].meta.home.description,
      applicationCategory: "MultimediaApplication",
      operatingSystem: "Windows, macOS, Linux",
      ...(version ? { softwareVersion: version } : {}),
      downloadUrl: RELEASES_URL,
      license: "https://opensource.org/licenses/MIT",
      isAccessibleForFree: true,
      inLanguage: lang,
      offers: { "@type": "Offer", price: "0", priceCurrency: "USD" },
      author,
      image: `${SITE_URL}/og-${lang}.png`,
      screenshot: `${SITE_URL}${SCREENSHOT}`,
      sameAs: [REPO_URL],
    },
  ];
  if (page === "home") {
    graph.push({
      "@type": "FAQPage",
      "@id": `${pageUrl(page, lang)}#faq`,
      inLanguage: lang,
      mainEntity: STRINGS[lang].faq.items.map((item) => ({
        "@type": "Question",
        name: item.q,
        acceptedAnswer: { "@type": "Answer", text: item.a },
      })),
    });
  }
  return { "@context": "https://schema.org", "@graph": graph };
}

/** `<` is escaped so a stray "</script>" in the copy can never end the block early. */
export function serializeJsonLd(value: unknown): string {
  return JSON.stringify(value).replace(/</g, "\\u003c");
}
