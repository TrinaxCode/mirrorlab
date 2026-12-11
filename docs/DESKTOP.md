# The desktop app

> [English](DESKTOP.md) · [README](../README.md) · [Studio guide](STUDIO.md) · [Packaging](../packaging/README.md)

The desktop app is a window around the same pipeline `mirrorlab cam` runs: a live preview on
the left, every control on the right. Install it from the
[latest release](https://github.com/TrinaxCode/mirrorlab/releases/latest), or run
`mirrorlab desktop` (also `mirrorlab-studio`) from a source install.

![The MirrorLab desktop app](media/desktop-live-en.png)

## Controls

| Section | What it does |
| --- | --- |
| **Turn camera on / off** | Starts or stops capture and the pipeline. Nothing runs while it is off. |
| **Preset** | One-click profiles (*Meeting*, *Stream*, *Privacy*, *Clean*, plus any user-defined profiles from `studio.json`). |
| **Camera** | Picks the capture device by its real OS name, with a refresh button (`↻`). |
| **Background** | None, blur, your own image, green screen or black. |
| **Enhancements** | Auto-framing, studio light, hand gestures. |
| **Privacy** | Cover or uncover the camera, take a snapshot. An open palm held for 1.6 s does the same as *Cover camera*. |
| **Reactions** | Float a thumbs-up, heart, OK or star over the picture. |
| **Output** | *Virtual camera* publishes to the system camera device; *Preview only* just shows the window. On Linux and Windows 11 an output device selector appears underneath when multiple targets are available. |

Keyboard (when the window is focused): `P` cover, `B` next background, `S` snapshot, `Ctrl+Q` quit.
The language (Spanish or English) follows the system and can be switched in the window;
preferences are remembered in `desktop.json`.

## Presets and `studio.json`

The desktop app honours the same `studio.json` / `studio.yaml` configuration file and profiles
as `mirrorlab cam`. When starting the camera, MirrorLab layers settings in this order:

1. Built-in `StudioSettings` defaults
2. Selected preset (*Meeting*, *Stream*, *Privacy*, *Clean*, or a profile defined under
   `"profiles"` in your `studio.json`)
3. Top-level settings from your `studio.json` (resolution, FPS, `blur_strength`, `away_text`, etc.)
4. Current controls in the window

If `studio.json` contains a syntax error or unknown key, the window never fails to open or
start: it shows a toast explaining the problem and falls back to defaults.

## Cameras and output devices

* **Real camera names**: MirrorLab queries camera names on a background thread so the window
  opens immediately (`system_profiler SPCameraDataType -json` on macOS,
  `/sys/class/video4linux/*/name` on Linux with loopback/virtual outputs filtered out, and a
  best-effort PowerShell query on Windows falling back to `Camera N`). Click `↻` next to the
  camera selector after plugging in a USB webcam to re-scan.
* **Linux output device**: when `v4l2loopback` devices are present, an output selector lets you
  pick *Automatic* or a specific `/dev/videoN` loopback device.
* **Windows 11 output device**: when the experimental native virtual camera is registered
  (`mirrorlab-vcam.exe install`), the output selector lets you choose between
  *OBS Virtual Camera* and *MirrorLab native camera (experimental, Windows 11)*.

## Health indicators

While the camera is running, any runtime issues reported by the studio session (lost camera,
unavailable or degraded person segmentation, missing model download, virtual camera errors, or
repeated pipeline errors) appear directly below the preview as coloured severity badges
(`ERROR`, `WARNING`, `INFO`).

Each issue includes a message, a **How to fix** dialog with a copyable fix command when
applicable, and a dismiss button (`×`). If a dismissed problem clears and later recurs, it
reappears automatically.

## System tray and global hotkeys

System tray support and global hotkeys are powered by optional LGPL-3.0 extras:

```bash
pip install "mirrorlab[desktop-extras]"
```

Both libraries (`pystray` and `pynput`) are imported lazily and disabled silently when missing,
on Linux Wayland sessions, or if OS permissions prevent global key hooks. Check **About** in
the window footer to see whether tray and global hotkeys are active or why they are disabled.

* **System tray**: shows a tray icon with *Show / Hide*, *Camera on / off*, *Privacy*, a
  *Presets* submenu, and *Quit*. When the tray is active, closing the window hides it to the
  tray by default instead of stopping the camera (configurable via the *Hide to tray when
  closing* checkbox or `close_to_tray` in `desktop.json`).
* **Global hotkeys**: work even when Zoom, Meet or Teams is focused. Defaults:
  * `Ctrl+Alt+P` — toggle privacy cover
  * `Ctrl+Alt+B` — next background mode
  * `Ctrl+Alt+C` — turn camera on / off

  Customize them in `desktop.json` under `"hotkeys"` (set an action to `""` to unbind it):

  ```json
  {
    "close_to_tray": true,
    "hotkeys": {
      "privacy": "Ctrl+Alt+P",
      "background_next": "Ctrl+Alt+B",
      "camera_toggle": "Ctrl+Alt+C"
    }
  }
  ```

## How it works

`desktop/runner.py` runs a `StudioSession` on a worker thread. The session calls a
`frame_callback` with each processed frame, and the window skips preview conversion whenever
the window is minimised/hidden or the frame has not changed. Frames are scaled with
`cv2.INTER_AREA` within a bounded preview size and drawn into a reused `tk.PhotoImage` (no
Pillow required for the core window). Closing the app hides the window immediately and stops
the camera session on a background thread so the UI never freezes.

## Files

| Path | What it is |
| --- | --- |
| `src/mirrorlab/desktop/window.py` | The Tkinter window, controls, health badges, and preview loop |
| `src/mirrorlab/desktop/runner.py` | The worker thread around `StudioSession` |
| `src/mirrorlab/desktop/devices.py` | Pure helpers for settings layering, presets, devices, health, and preview |
| `src/mirrorlab/desktop/prefs.py` | Preferences, stored as JSON in the user's config folder |
| `src/mirrorlab/desktop/strings.py` | Spanish and English text |
| `src/mirrorlab/desktop/tray.py` | Optional `pystray` system tray integration |
| `src/mirrorlab/desktop/hotkeys.py` | Optional `pynput` global hotkey listener and shortcut parser |
| `src/mirrorlab/desktop/selftest.py` | `--self-test`, used by CI on the frozen app |

## Making the screenshots and GIF

```bash
python scripts/media/record_desktop.py --lang en     # needs a display; writes docs/media/
```

It feeds the app a drawn scene, so the pictures contain nobody's face. Use `--camera 0` to
record with your own webcam.
