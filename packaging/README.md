# Packaging the desktop app

MirrorLab's desktop app is frozen with [PyInstaller](https://pyinstaller.org) and wrapped in
one installer per system. CI does all of this on every `v*` tag
([`.github/workflows/release.yml`](../.github/workflows/release.yml)); the steps below are the
same ones, for building on your own machine.

PyInstaller cannot cross-compile: build on the system you are targeting.

| System | Output | Tooling |
| --- | --- | --- |
| Linux | `mirrorlab_<version>_amd64.deb`, `MirrorLab-<version>-linux-x86_64.tar.gz` | `dpkg-deb` |
| Windows | `MirrorLab-<version>-windows-setup.exe`, `MirrorLab-<version>-windows-portable.zip` | [Inno Setup 6](https://jrsoftware.org/isinfo.php) |
| macOS | `MirrorLab-<version>-macos-arm64.dmg` | `hdiutil`, `codesign` (ad-hoc) |

## Build

```bash
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install ".[vcam,packaging]"
pyinstaller --noconfirm --clean packaging/mirrorlab.spec    # -> dist/MirrorLab (and MirrorLab.app on macOS)
```

Then check the frozen app before you wrap it:

```bash
dist/MirrorLab/MirrorLab --self-test self-test.json          # imports, vcam backends, models, 20 frames; exit 0 = healthy
python packaging/gui_smoke.py dist/MirrorLab/MirrorLab --self-test-report self-test.json
```

On macOS, ad-hoc sign the outer bundle with `codesign --force --sign - dist/MirrorLab.app`
before running both checks against `dist/MirrorLab.app/Contents/MacOS/MirrorLab`. Build
the DMG from that same bundle without re-signing it.

Package it:

```bash
packaging/linux/build.sh 3.0.0 dist       # .deb + .tar.gz
packaging/macos/build.sh 3.0.0 dist       # .dmg
iscc /DAppVersion=3.0.0 packaging\windows\mirrorlab.iss     # setup .exe
```

`src/mirrorlab/version.py` is the single source of truth for the release version. `mirrorlab.spec`
parses it directly (without importing `mirrorlab`) to populate the macOS `Info.plist`, and
`release.yml` refuses any mismatch.

## Release checks

Before a GitHub release is created, CI enforces the following gates:

1. **Single version source & tag verification.** `packaging/scripts/read_version.py` parses
   `src/mirrorlab/version.py` via AST and verifies it matches `mirrorlab.__version__` and the
   pushed `v<version>` tag. After PyInstaller runs, CI verifies that the frozen executable's
   `self-test.json` `"version"` field (and `Info.plist` on macOS) matches `version.py` and the tag.
2. **Required vs optional collection.** `mirrorlab.spec` requires `mediapipe` collection to
   succeed (errors are never swallowed) and treats only `pyvirtualcam` as optional when it is
   not installed.
3. **Frozen self-test & vcam import check.** `MirrorLab --self-test self-test.json` verifies
   core imports, the bundled window icon, 20 end-to-end synthetic frames, and a `vcam` check
   that imports `pyvirtualcam` (when bundled) and lists its registered backends without opening
   a device. `packaging/gui_smoke.py` asserts that the frozen `vcam` check succeeded and then
   opens the window to confirm the first rendered frame.
4. **Exact artifact completeness.** Each OS job checks that its exact expected installer files
   exist and are non-empty; the `publish` job checks all five installers (`windows-setup.exe`,
   `windows-portable.zip`, `macos-arm64.dmg`, `amd64.deb`, `linux-x86_64.tar.gz`) and a
   non-empty `SHA256SUMS.txt`. CI uploads to a draft, verifies the exact asset set (including
   the store manifest ZIP), then publishes. It will not replace assets on a public release.
5. **Continuous integration.** `.github/workflows/ci.yml` runs `ruff`, `black`, `pytest`, and
   `mypy --follow-imports=silent src/mirrorlab/studio` (Linux, Python 3.12).

## Distribution manifests

Templates for Homebrew Cask, winget and Flathub live under `packaging/` with `SHA256_*`
placeholders. CI fills and validates every template against the release version and
`SHA256SUMS.txt` before publishing `store-manifests-<version>.zip`. The templates in Git
keep their placeholders; CI does not commit the rendered manifests. To render them locally:

```bash
python packaging/scripts/update_manifests.py \
  --version 3.0.0 \
  --checksums path/to/SHA256SUMS.txt \
  --release-date "$(date -u +%F)"
```

### Homebrew Cask (`packaging/homebrew/mirrorlab.rb`)

Targets the Apple silicon `.dmg` (`MirrorLab-<version>-macos-arm64.dmg`).

1. Update the cask with `update_manifests.py`.
2. Copy `packaging/homebrew/mirrorlab.rb` into a fork of `Homebrew/homebrew-cask` at
   `Casks/m/mirrorlab.rb` (or publish it in your own tap under `Casks/mirrorlab.rb`).
3. Validate locally on macOS:

   ```bash
   brew audit --cask --new --strict mirrorlab
   brew style --fix mirrorlab
   ```

4. Open a pull request against `Homebrew/homebrew-cask` with the title `mirrorlab <version>`.

### winget (`packaging/winget/TrinaxCode.MirrorLab.*.yaml`)

Uses winget multi-file manifest schema `1.6.0` for the Inno Setup installer
(`MirrorLab-<version>-windows-setup.exe`).

1. Update the three YAML files with `update_manifests.py`.
2. Copy them into a fork of `microsoft/winget-pkgs` at
   `manifests/t/TrinaxCode/MirrorLab/<version>/`.
3. Validate on Windows:

   ```powershell
   winget validate --manifest manifests\t\TrinaxCode\MirrorLab\<version>
   ```

4. Open a pull request against `microsoft/winget-pkgs`.

### Flathub (`packaging/flatpak/`)

Uses `io.github.trinaxcode.MirrorLab.yml`, `io.github.trinaxcode.MirrorLab.metainfo.xml`
(referencing screenshots in `docs/media/`), and reuses `packaging/linux/mirrorlab.desktop`
and `packaging/icons/`.

For Flathub review: `--device=all` is needed for virtual-camera **output**. MirrorLab's
v4l2loopback backend must open the host's dynamically numbered `/dev/videoN` node for
writing. The camera portal provides capture streams, not writable V4L2 output devices.
The host must still load v4l2loopback and grant the user permission to write to that device.

1. Update the manifest and AppStream release entry with `update_manifests.py`.
2. Validate locally on Linux:

   ```bash
   appstreamcli validate --pedantic packaging/flatpak/io.github.trinaxcode.MirrorLab.metainfo.xml
   flatpak-builder --force-clean --user --install-deps-from=flathub build-dir \
     packaging/flatpak/io.github.trinaxcode.MirrorLab.yml
   ```

3. For a Flathub submission PR against `flathub/flathub` (`new-pr` branch), copy
   `io.github.trinaxcode.MirrorLab.yml`, `io.github.trinaxcode.MirrorLab.metainfo.xml`,
   `packaging/linux/mirrorlab.desktop`, and `packaging/icons/mirrorlab-{512.png,svg}` into the
   submission repository (adjusting the relative `../linux/` and `../icons/` paths if flattened).

## Layout

| Path | What it is |
| --- | --- |
| `mirrorlab.spec` | The PyInstaller recipe (requires MediaPipe, optionally bundles pyvirtualcam, reads version from `src/mirrorlab/version.py`) |
| `desktop_entry.py` | The frozen entry point |
| `gui_smoke.py` | Verifies the frozen `vcam` self-test check, starts the app and waits for the first preview frame |
| `scripts/read_version.py` | AST parser for `src/mirrorlab/version.py` (no package import) |
| `scripts/update_manifests.py` | Fills version and SHA-256 digests from `SHA256SUMS.txt` into Homebrew, winget and Flathub manifests |
| `homebrew/mirrorlab.rb` | Homebrew Cask template (macOS arm64 `.dmg`) |
| `winget/` | winget 1.6.0 manifest templates (`TrinaxCode.MirrorLab`) |
| `flatpak/` | Flathub manifest and AppStream metainfo (`io.github.trinaxcode.MirrorLab`) |
| `icons/` | The icon as SVG, PNG, `.ico` and `.icns` |
| `linux/` | `build.sh` and the shared `.desktop` launcher |
| `macos/build.sh` | The `.dmg` |
| `windows/mirrorlab.iss` | The Inno Setup script |

## Things to know

- **Licence.** The bundle includes `pyvirtualcam` (GPL-2.0), so the binaries are GPL-2.0. The
  source in the repository stays MIT. See [THIRD_PARTY_LICENSES.md](../THIRD_PARTY_LICENSES.md).
- **macOS is not notarised.** The app is ad-hoc signed so Apple silicon will run it, but
  notarisation needs a paid Apple Developer ID. The first launch is right-click, *Open*.
- **Windows is not code-signed**, so SmartScreen may warn on first run.
- **Models are not bundled.** They are downloaded on first use, verified against a pinned
  SHA-256, and cached in the user's data folder.
- **A virtual camera driver is still a separate install** (v4l2loopback on Linux, OBS on
  Windows and macOS). The app detects a missing driver and says what to install.
