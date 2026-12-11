import react from "@astrojs/react";
import sitemap from "@astrojs/sitemap";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "astro/config";

import { externalizeInlineScriptsIntegration } from "./src/integrations/externalize-inline-scripts";
import { SITE_URL } from "./src/lib/site";

export default defineConfig({
  site: SITE_URL,
  trailingSlash: "always",
  // `assets/` is what firebase.json serves with an immutable cache.
  build: { format: "directory", assets: "assets" },
  integrations: [
    react(),
    sitemap({ i18n: { defaultLocale: "es", locales: { es: "es", en: "en" } } }),
    externalizeInlineScriptsIntegration(),
  ],
  vite: {
    plugins: [tailwindcss()],
    // Nothing inlined as a script or `data:` URL: the CSP allows neither.
    build: { assetsInlineLimit: 0, chunkSizeWarningLimit: 1024 },
  },
});
