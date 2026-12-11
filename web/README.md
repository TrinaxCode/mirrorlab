# MirrorLab website

The site at <https://mirrorlabapp.web.app>: a static [Astro](https://astro.build) build with the
browser demo as a React island. Needs Node 22.23.4 or later.

## Develop

```bash
npm install
npm run dev        # local server
npm test           # unit tests (jsdom, no camera, no network)
npm run lint
npm run typecheck  # astro check
npm run build      # typecheck + static build into dist/
npm run preview
```

## Where things live

| Path | Content |
| --- | --- |
| `src/content/site-copy.ts` | Page copy, Spanish and English |
| `src/lib/i18n.ts` | Strings shared with the demo (FAQ, gestures, downloads, install steps) |
| `src/views/` | One component per page; takes `lang` |
| `src/pages/` | Routes: Spanish at `/`, English at `/en/` |
| `src/layouts/Base.astro` | Head, SEO tags, JSON-LD, header and footer |
| `src/components/` | React components of the demo island |
| `src/components/site/` | Static header and footer |
| `public/screenshots/` | Desktop app media (from `../docs/media`; the web GIFs drop its loading frame) |

A test fails if a Spanish key has no English counterpart, or the reverse. The version in the
structured data is read from `../src/mirrorlab/version.py`.

## Content Security Policy

`firebase.json` does not allow inline scripts. After each build,
`src/integrations/externalize-inline-scripts.ts` moves the ones Astro emits (island runtime,
small page scripts) into `dist/assets/`. JSON-LD stays inline: it is data and never runs.

JavaScript ships only for the demo, operating system detection on the download page and the
opt-in statistics switch. The language switch is a plain link. Firebase is not requested until a
visitor turns statistics on.
