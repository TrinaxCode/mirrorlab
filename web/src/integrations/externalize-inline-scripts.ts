/**
 * Astro inlines the island runtime and small scripts. The site's CSP has no
 * 'unsafe-inline' for scripts, so after the build every inline script is moved
 * into a file and referenced from the same place. A classic script with `src`
 * and no `defer` still runs in document order, so behaviour does not change, and
 * there are no hashes in firebase.json to keep in step with Astro releases.
 */

import { createHash } from "node:crypto";
import { mkdir, readFile, readdir, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import type { AstroIntegration } from "astro";

const SCRIPT = /<script\b([^>]*)>([\s\S]*?)<\/script>/gi;
const TYPE = /\btype\s*=\s*["']?([^"'\s>]+)/i;
const EXECUTABLE = new Set(["module", "text/javascript", "application/javascript"]);

export function externalizeInlineScripts(
  html: string,
  base = "/assets/",
): { html: string; files: Map<string, string> } {
  const files = new Map<string, string>();
  const output = html.replace(SCRIPT, (whole: string, attributes: string, code: string) => {
    const type = TYPE.exec(attributes)?.[1]?.toLowerCase();
    // Data blocks (JSON-LD) are never executed, so CSP does not apply to them.
    if (/\ssrc\s*=/i.test(attributes) || (type && !EXECUTABLE.has(type))) return whole;
    const name = `inline-${createHash("sha256").update(code).digest("hex").slice(0, 12)}.js`;
    files.set(name, code);
    return `<script${attributes} src="${base}${name}"></script>`;
  });
  return { html: output, files };
}

export function externalizeInlineScriptsIntegration(): AstroIntegration {
  return {
    name: "mirrorlab-csp",
    hooks: {
      "astro:build:done": async ({ dir }) => {
        const root = fileURLToPath(dir);
        const assets = join(root, "assets");
        await mkdir(assets, { recursive: true });
        for (const entry of await readdir(root, { recursive: true })) {
          if (!entry.endsWith(".html")) continue;
          const path = join(root, entry);
          const { html, files } = externalizeInlineScripts(await readFile(path, "utf8"));
          for (const [name, code] of files) await writeFile(join(assets, name), code);
          await writeFile(path, html);
        }
      },
    },
  };
}
