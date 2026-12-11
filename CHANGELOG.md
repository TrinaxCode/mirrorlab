# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

> [English](CHANGELOG.md) · [README](README.md) · [Español](README.es.md) · [Roadmap](ROADMAP.md) · [Contributing](CONTRIBUTING.md)

## [Unreleased]

## [3.0.0] - 2026-12-11

### Added

- **Desktop app features** (`src/mirrorlab/desktop/`, `docs/DESKTOP.md`):
  - One-click **Presets** (*Meeting*, *Stream*, *Privacy*, *Clean*, plus user-defined profiles
    from `studio.json`), layering defaults → preset → `studio.json` → live controls, with a
    toast fallback on invalid config instead of failing to open.
  - **Real OS camera names** queried on a background thread (`system_profiler` on macOS,
    `/sys/class/video4linux/*/name` on Linux with loopback outputs filtered out, and a
    best-effort PowerShell query on Windows), plus a refresh (`↻`) button.
  - **Output device selector** on Linux (`v4l2loopback` `/dev/videoN` or Automatic) and Windows
    11 (*OBS Virtual Camera* vs the experimental *MirrorLab native camera*).
  - **Inline runtime health badges** (`ERROR`, `WARNING`, `INFO`) below the preview with dismiss
    support and a **How to fix** dialog offering copyable fix commands.
  - **Optional system tray and global hotkeys** via `pip install "mirrorlab[desktop-extras]"`
    (`pystray` and `pynput`, LGPL-3.0, lazily imported and silently disabled when absent or on
    Linux Wayland): tray menu with show/hide, camera toggle, privacy, presets submenu and
    close-to-tray preference, plus configurable global shortcuts (`Ctrl+Alt+P`, `Ctrl+Alt+B`,
    `Ctrl+Alt+C`).
- **Experimental native Windows 11 virtual camera** (`native/windows-vcam/`,
  `src/mirrorlab/studio/mfcam.py`): MIT-licensed C++ COM in-process Media Foundation source
  using `MFCreateVirtualCamera` (RGB32 and NV12 at 1280×720 and 640×480, 30 fps) fed over
  service-owned shared memory with no OBS or GPL dependency. Built in CI for x64 and ARM64
  (`.github/workflows/windows-vcam.yml`); not yet signed or hardware-validated on Windows.
- **Mask quality & public benchmark** (`docs/BENCHMARK.md`, `scripts/bench_mask.py`):
  - Opt-in **Selfie Multiclass** segmentation model (`segmentation_model="multiclass"`,
    Apache-2.0, downloaded on demand with SHA-256 verification and automatic fallback to
    `selfie`).
  - Reproducible CPU benchmark script (`scripts/bench_mask.py`) comparing `selfie` vs
    `multiclass` across `raw`, `legacy`, `guided` and `guided+temporal` refinement modes
    (latency p50/p95, IoU, Boundary F1, flicker).
- **Website (Astro)** (`web/`): dedicated multi-page static site in Spanish (`/`) and English
  (`/en/`) with a landing page, OS-detecting download page, per-OS install guide, interactive
  browser demo as a React island, and `/sitemap.xml` → `/sitemap-index.xml` redirect.
- **Packaging & distribution manifests** (`packaging/`): Homebrew Cask
  (`packaging/homebrew/mirrorlab.rb`), winget 1.6.0 (`packaging/winget/`), and Flathub
  (`packaging/flatpak/`) manifest templates with `packaging/scripts/update_manifests.py`, plus
  `packaging/scripts/read_version.py` for AST version parsing without importing the package.
- **CI & release hardening**: `mypy --follow-imports=silent src/mirrorlab/studio` in
  `.github/workflows/ci.yml`; frozen `vcam` backend import check in
  `mirrorlab desktop --self-test` and `packaging/gui_smoke.py`; single-version-source and exact
  artifact completeness verification in `.github/workflows/release.yml`; release build
  provenance (`gh attestation verify`).
- **Community files**: `GOVERNANCE.md`, `SUPPORT.md`, `.github/CODEOWNERS`, Dependabot for pip,
  npm and Actions, `.editorconfig`, decision records in `docs/adr/`, `docs/RELEASING.md` and
  `docs/TRANSLATING.md`, plus contribution licence terms and desktop/web guidance in
  `CONTRIBUTING.md`.

### Changed

- **Website migrated to Astro** (`web/`): rebuilt from a Vite SPA into a static Astro site
  shipping JavaScript only for the demo React island, OS detection on the download page and the
  opt-in analytics switch; structured data now reads the app version directly from
  `src/mirrorlab/version.py`; studio palette with tally red and lens blue accents.
- **Person mask refinement** (`src/mirrorlab/detectors/segmentation.py`,
  `src/mirrorlab/studio/background.py`): replaced hard-thresholded `legacy` refinement with
  soft probability preservation, multi-person blob pruning (`min_blob_ratio=0.15`), core-only
  hole closing, a fast luminance-guided filter (`cv2.boxFilter`, no `opencv-contrib`
  dependency), and motion-adaptive temporal smoothing.
- **Desktop preview & shutdown** (`src/mirrorlab/desktop/window.py`): skips preview conversion
  when the window is minimised/hidden or the frame is unchanged, bounds preview scaling with
  `cv2.INTER_AREA` into a reused `tk.PhotoImage`, and stops the camera session on a background
  thread so closing the window never freezes the UI.
- GitHub Discussions are enabled and the repository homepage points to the Firebase site.

### Fixed

- **Studio reliability & error isolation** (`src/mirrorlab/studio/session.py`,
  `src/mirrorlab/studio/state.py`): per-frame pipeline exceptions no longer stop the virtual
  camera output; camera reopen runs on a background thread with exponential backoff so a hung
  driver cannot block output; setup failures cleanly release the camera; recurring runtime
  problems are surfaced through `StudioState.health` with rate-limited logging.
- **Linux `v4l2loopback` detection** (`src/mirrorlab/studio/vcam.py`): `_loopback_devices` now
  detects devices created with the documented `card_label="MirrorLab"` command and checks sysfs
  for the `v4l2loopback` driver in addition to generic loopback/dummy/virtual names.
- **Windows native virtual camera Frame Server interfaces** (`native/windows-vcam/`): linked KS
  GUIDs via `ksguid.lib`, published positive top-down RGB32 strides, and implemented source and
  stream service, KS and allocator-control interfaces.
- **Web unit tests under Node 26** (`web/src/test/setup.ts`): added an in-memory `Storage`
  fallback when Node shadows jsdom's `localStorage`.

### Security

- **Fail-closed stale segmentation masks** (`src/mirrorlab/detectors/segmentation.py`): bounded
  fallback reuse to at most 5 consecutive failed frames or 0.5 s (`STALE_MASK_MAX_FAILURES`,
  `STALE_MASK_MAX_AGE`) before returning `None`, ensuring background effects fail closed
  (whole-frame blur) rather than reusing a stale mask indefinitely.
- **Strict CSP without inline scripts on the Astro site**
  (`web/src/integrations/externalize-inline-scripts.ts`): Astro-emitted inline scripts are
  externalised into `dist/assets/` at build time so `firebase.json` keeps inline script
  execution disabled.
- **Shared-memory trust boundary documented** (`native/windows-vcam/PROTOCOL.md`,
  `native/windows-vcam/README.md`): documented the `Global\` shared-memory ACL and multi-user
  machine limitations for the experimental Windows 11 native virtual camera.

## [2.2.0] - 2026-11-02

### Added

- **MirrorLab desktop app for Windows, macOS and Linux** (`mirrorlab desktop`, `mirrorlab-studio`):
  a window with a live preview and every control (camera, background, framing, light, gestures,
  privacy shutter, reactions, snapshots, virtual-camera output), in Spanish and English, with
  preferences remembered between runs. It is built on Tkinter, so it adds no GUI dependency.
- **Installers**, built by `.github/workflows/release.yml` on every `v*` tag: a `.deb` and a
  `.tar.gz` for Linux, a setup `.exe` and a portable `.zip` for Windows, and a `.dmg` for macOS
  (Apple silicon, ad-hoc signed, not notarised), with a `SHA256SUMS.txt`. Each build runs a
  self-test of the packaged app and a GUI smoke test before it is published.
- `mirrorlab desktop --self-test FILE`, a machine-readable check of the frozen app.
- `StudioSession` accepts a `frame_callback`, which the desktop app uses to show the preview.
- Web: a **Download** section (platform detection, checksums link, GPL note), a **FAQ**, and a
  screenshot of the desktop app.
- Web: SEO. Per-language `<title>`, description, canonical, `hreflang`, Open Graph and Twitter
  cards, JSON-LD (`SoftwareApplication`, `WebSite`, `Person`, `FAQPage`), a `<noscript>` summary,
  `sitemap.xml`, `llms.txt`, `humans.txt`, `security.txt`, a web manifest and icons. Spanish
  lives at `/` and English at `/en/`.
- Web: opt-in Firebase Analytics. It is off until the visitor accepts, loads only after that,
  and honours Do Not Track and Global Privacy Control.
- Media for the repository: screenshots and an animated GIF of the desktop app in both
  languages, recorded by `scripts/media/record_desktop.py` from a drawn scene (no real faces).
- Web: a snapshot tray. Snapshots taken with a gesture are kept in the page until you press
  Download.

- Model downloads are verified against a pinned SHA-256 before they enter the cache. A mismatch
  discards the file instead of caching it; `MIRRORLAB_MODEL_VERIFY=0` skips the check.
- Web: `robots.txt`.

### Changed

- Web: MediaPipe now loads only when the camera is turned on. The initial JavaScript went from
  505 kB to 358 kB (gzip 157 kB to 113 kB).
- Web: the hero animation no longer re-rasterises its blurred background on every frame. Lighthouse
  (mobile profile): performance 68 to 96, total blocking time 1.9 s to 170 ms, accessibility 100,
  SEO 100.
- **The website moved from Vercel to Firebase Hosting** (<https://mirrorlabapp.web.app>), with
  security headers (CSP, HSTS, `Permissions-Policy`) set in `firebase.json`. The deploy workflow
  skips with a notice when `FIREBASE_SERVICE_ACCOUNT` is not set, instead of failing.
- The packaged binaries bundle `pyvirtualcam` (GPL-2.0), so the downloads are distributed under
  GPL-2.0. The source code in the repository is still MIT.
- Web: the landing page was redesigned around the virtual camera (animated hero, features,
  gesture hold times, install steps for Linux, macOS and Windows, a privacy summary), with a
  light and a dark theme and a single self-hosted font.
- Web: the demo's picture, controls, filters and stats use the same design system.

### Fixed

- Web: a thumbs up or a swipe up used to download a PNG every time it was recognised, so a
  casual gesture could trigger a stream of downloads. Gestures now only add to the tray, at
  most once every four seconds; the button and the `S` key still download immediately.
- Web: the page overflowed horizontally on phones because of the camera canvas's intrinsic width.

## [2.1.0] - 2026-10-26

MirrorLab Studio: the project now leads with a virtual camera for video calls. The
filter and AR playground is unchanged and lives on as `mirrorlab play`.

### Added

- **`mirrorlab cam`**, a virtual camera that Zoom, Meet, Teams, Discord and OBS can select.
  Background `blur` / `replace` / `green` / `black` with a temporally smoothed person mask,
  face-anchored **auto-framing** with a deadzone and zoom limit, **studio light** metered on
  the face rather than the whole frame, and a **privacy shutter** (on demand, by gesture, or
  automatically after `--away-after` seconds with nobody in frame).
- **Reactions**: thumbs up, heart and ok float over the picture for the other people on the call.
- **`mirrorlab ctl`** controls a running session from another terminal or a hotkey, over a
  loopback-only (127.0.0.1) control port.
- **Profiles** (`--profile meeting`, and others) and a validated `StudioSettings` layer.
- **`vcam` extra** (`pip install "mirrorlab[vcam]"`). `pyvirtualcam` is GPL-2.0, so it is opt-in
  and not part of `all`.
- `mirrorlab doctor` reports whether a virtual camera is available and prints the exact fix.
- `--input` accepts a still image (`StillImageSource`) for reproducible runs and benchmarks,
  and `--report` prints per-stage latency percentiles.
- Per-gesture hold times (`dwell_overrides`) in the gesture action engine.
- Documentation: `docs/STUDIO.md` and `docs/PLAYGROUND.md`.

### Changed

- `mirrorlab` with no arguments prints a short welcome instead of starting the playground;
  `mirrorlab run` still works as an alias of `mirrorlab play`.
- Webcams are asked for MJPEG first (except on AVFoundation), which is what lets most USB
  cameras reach 30 fps at 720p.
- The hand model can search for a hand every Nth frame while none is visible
  (`hand_idle_stride`), which saves CPU in the studio.
- README, package description and keywords describe the virtual camera.

### Removed

- The `legacy/` folder (the 1.x prototype). It remains in the git history and in the
  2.0.0 release.

### Fixed

- Returning to the frame after the away cover: the first frame skipped the background stage but
  was already fading in, so the real room showed through unblurred. The away state is now
  evaluated before the stages run.
- The control port's advertisement file no longer lives in a predictable shared `/tmp` path
  when `XDG_RUNTIME_DIR` is unset (it is under `~/.cache/mirrorlab`), the directory is checked
  to be a real directory you own, the file is never written through a symlink, and
  `mirrorlab ctl` refuses an advertisement that other users could read or that names a host other
  than 127.0.0.1.
- The face-warp effect now passes `float32` maps to `cv2.remap` explicitly instead of relying on
  the dtype of the arrays it computed.

## [2.0.0] - 2026-01-15

The rewrite. 1.x was a single-file Haar-cascade demo that showed a reaction image for each
of five expressions; 2.0 is a package with a real perception pipeline, a filter library, an
AR effect system and a browser build. The prototype is kept in `legacy/` for reference and
is no longer installed, imported or supported.

### Rewritten

- **Single file → modular package.** `face_expression_detector.py` became
  `src/mirrorlab/`, split into nine layers: `camera`, `detectors`, `expressions`, `gestures`,
  `filters`, `effects`, `render`, `recording`, `utils`. The old script is preserved in
  `legacy/` and excluded from the distribution.
- **MediaPipe Solutions → MediaPipe Tasks.** The prototype called `mp.solutions.face_mesh`.
  MediaPipe 1.0 removed that namespace entirely, so the primary backend is now the Tasks API
  (`mediapipe.tasks.python.vision`): 478 landmarks, 52 blendshape channels and a 4×4 facial
  transformation matrix. The legacy Solutions backend is still probed as a fallback rung,
  which is why the tested pin is `mediapipe>=0.10.9,<0.11`.
- **Haar cascades → a five-rung backend ladder.** `tasks` → `solutions` → OpenCV YuNet
  (5 landmarks, 230 KB ONNX) → OpenCV Haar (bounding box only) → `none`. The application
  degrades instead of refusing to start, which also means "no MediaPipe" is a supported
  configuration.
- **Five ratio heuristics → 18 expressions.** Expression recognition now reads muscle
  activation from blendshapes rather than mouth-width ratios, with a documented geometric
  fallback for backends that provide landmarks but no blendshapes.
- **Reaction images → 15 procedural AR effects.** Face overlays anchor to the eye line
  (inter-ocular distance for scale, eye-line angle for roll) and are drawn with OpenCV
  primitives instead of composited from PNG assets, so nothing binary ships and every
  overlay is resolution-independent.
- **One camera path → cross-platform capture.** Per-OS backend priority
  (AVFoundation / DSHOW→MSMF / V4L2), a threaded drop-latest capture slot, video-file input,
  and a deterministic synthetic source for CI.
- **A local script → a browser demo.** `web/` is a Vite + React playground running the same
  classifier logic in TypeScript with WebAssembly vision models, deployed at
  <https://mirrorlab-demo.vercel.app>.

### Added

- **54 video filters** across six categories (`basic`, `color`, `artistic`, `stylize`,
  `glitch`, `utility`), all chainable with `--filter cartoon+vignette+glitch`.
- **10 curated presets** (`cinema`, `anime`, `noir`, `retro80s`, `broken`, `toon`, `ghost`,
  `studio`, `paper`, `vhs`), cycleable at runtime.
- **Hand tracking and 22 gestures** from 21 landmarks: 21 static poses matched by
  declarative geometric rules, plus swipes, a wave and a circle detected from trajectory.
  Every measurement is normalised by `hand_scale()`, so thresholds work at any distance.
- **Gesture-driven control** with an explicit dwell state machine: majority vote → 0.6 s
  hold → refractory period → release, with the hold drawn as an on-screen confirmation ring.
- **Air drawing** (`--air-draw`, or point with your index finger): a persistent canvas
  driven by the index tip with its own One-Euro pen filter, pinch to erase, open palm to
  clear.
- **A real CLI** with twelve subcommands: `run`, `demo`, `doctor`, `filters`, `gestures`,
  `expressions`, `effects`, `models`, `benchmark`, `config`, `cameras`, `gallery`.
- **A benchmark command** that measures every filter and prints median ms/frame.
- **Recording** to MP4 with a bounded drop-oldest encoder queue, plus a simultaneous GIF
  export at 12 fps / 640 px for sharing.
- **Layered configuration**: defaults → config file (`mirrorlab.json` / `.yaml`) →
  `MIRRORLAB_*` environment variables → CLI flags, resolved into a frozen, validated
  `Config`. Unknown keys are a hard error instead of a silent no-op.
- **Model cache management** (`mirrorlab models --status` / `--download`) with a per-user
  cache, atomic downloads, and `MIRRORLAB_MODELS` for air-gapped installs. Models are
  downloaded on first run and never committed or redistributed.
- **Smoothing stack**: One-Euro filters per landmark per coordinate (Casiez et al., CHI
  2012), an EMA per expression score, and a 7-frame majority vote before a label is
  reported.
- **Person segmentation** (`--segment`) powering background blur, background replace and a
  privacy filter, with `refine_mask` doing largest-blob selection, morphological closing and
  edge feathering.
- **Four HUD themes** (`aurora`, `magma`, `mono`, `candy`) and a resolution-independent HUD
  that scales every size from `height / 720`.
- **Per-frame statistics CSV** (`--stats-csv`) and a session summary printed on exit.
- **Documentation set**: README (English and Spanish), architecture, filters, gestures,
  expressions, cross-platform notes, FAQ, this changelog, a roadmap, contribution and
  security policies, and third-party licence inventory.

### Changed

- `Config` is a **frozen dataclass**. Settings are resolved once and never mutated
  mid-session; `with_overrides()` returns a modified copy.
- Timestamps handed to MediaPipe are now **strictly increasing**, enforced by
  `_TimestampGuard`, because VIDEO mode misbehaves on duplicate stamps.
- Model selection is driven by **capability probes**, not version strings: the code asks
  whether the Tasks API exists, whether `cv2.FaceDetectorYN` exists, and whether the Haar
  cascades are present.
- The HUD keeps labels **text-only** because OpenCV's Hershey fonts cannot render emoji;
  `_emoji_safe()` documents that decision in code.
- Effects that react to expressions (`DogEffect` scales the tongue with `jawOpen`;
  `BlushEffect` scales intensity with `mouthSmile`) replaced the prototype's static
  per-expression images.
- Filter metadata is the interface: every filter declares `name`, bilingual labels, emoji,
  category, cost and `needs_mask`, and the CLI, HUD and website all read the same registry.

### Fixed

- **Windows cameras that open but never deliver pixels.** `_open_raw` performs a one-frame
  read as the acceptance test, because DSHOW will happily report an open device that
  produces nothing.
- **Capture latency growth.** A single-slot buffer replaces any queueing, so a detector
  slower than the camera drops stale frames instead of accumulating delay until the preview
  feels like a laggy mirror.
- **Left/right hand filter cross-talk.** The landmark smoother keys hand tracks by
  handedness (`index + 2` for right hands, `+ 100` for world landmarks) so a left hand never
  inherits the right hand's filter state when detection order swaps.
- **Rebuilding remap tables every frame.** `vignette`, `fisheye`, `crt` and `bg_replace`
  cache their maps and backgrounds per frame size.
- **"The window does not close on macOS."** Four `cv2.waitKey(1)` pumps after
  `destroyAllWindows()` let Cocoa finish the teardown, so the process stops looking hung.
- **"Unknown filter" typos.** `build_filter` now raises with `difflib` close matches, and
  `Config.from_mapping` rejects unknown keys with a pointer to `mirrorlab config --list`.
- **The OK sign was unreachable.** A generic `pinch` always outscored it, so
  `classify_gesture` now applies an explicit tie-break in favour of `ok` when the other
  fingers are raised.
- **Expression flicker.** Scores are smoothed with an EMA and a winner requires 4 of the
  last 7 frames, so a blink no longer takes over the label.

### Removed

- `mp.solutions` as the primary detection path.
- The prototype's Haar-cascade smile detector and its five-expression set.
- The `images/` reaction-image display pipeline and the `config.json` schema that drove it.
  The 18 expressions are now reported by the classifier; visual reactions are AR effects.
- The `install_dependencies.sh` / `run.sh` shell wrappers, replaced by
  `pip install -e ".[dev]"` and the `mirrorlab` console script.
- Committed model binaries. Every `.task` / `.tflite` / `.onnx` file is downloaded into a
  user cache at runtime.

### Known limitations

- Virtual-camera output is **not** in 2.0. `pyvirtualcam` is GPLv2, so it can only ever be
  an optional extra; see the [roadmap](ROADMAP.md).
- `blink` has a working blendshape scorer but is excluded from `_PRIORITY`, so it is a raw
  signal rather than a reported expression.
- There is no `tongueOut` blendshape channel in MediaPipe, so no tongue expression exists.
- `push` / `pull` are declared in `GestureTracker.SWIPES` but no code path emits them.
- `--air-draw`, `--reactions`, `model_complexity` and `log_level` are accepted by the CLI and
  config but are not yet wired into the running application.

## [1.0.0] - 2024

The original prototype (removed from the tree in 2.1.0; see the git history).

### Added

- Haar-cascade face and smile detection on a webcam feed.
- Five recognised states — `smile`, `surprised`, `tongue`, `peace`, `neutral` — each mapped
  to a reaction image.
- Optional landmark display via an experimental `mp.solutions.face_mesh` variant
  (`legacy/advanced_detector.py`).
- A `config.json` with the image directory, display size and confidence thresholds.
- Spanish-language documentation, example images and setup scripts.

[Unreleased]: https://github.com/TrinaxCode/mirrorlab/compare/v3.0.0...HEAD
[3.0.0]: https://github.com/TrinaxCode/mirrorlab/compare/v2.2.0...v3.0.0
[2.2.0]: https://github.com/TrinaxCode/mirrorlab/compare/v2.1.0...v2.2.0
[2.1.0]: https://github.com/TrinaxCode/mirrorlab/releases/tag/v2.1.0
[2.0.0]: https://github.com/TrinaxCode/mirrorlab/releases/tag/v2.0.0
[1.0.0]: https://github.com/TrinaxCode/mirrorlab/releases/tag/v1.0.0
