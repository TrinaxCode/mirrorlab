# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller recipe for MirrorLab Studio on Windows, macOS and Linux.

Build from the repository root (the same command on every system):

    pip install ".[vcam,packaging]"
    pyinstaller --noconfirm --clean packaging/mirrorlab.spec

The result is ``dist/MirrorLab/`` (and ``dist/MirrorLab.app`` on macOS). The
installers in ``packaging/`` wrap that folder; see packaging/README.md.
"""

import importlib.util
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files

ROOT = Path(SPECPATH).resolve().parent  # noqa: F821 - provided by PyInstaller
ICONS = ROOT / "packaging" / "icons"


def _read_app_version(version_file: Path) -> str:
    helper_path = ROOT / "packaging" / "scripts" / "read_version.py"
    spec = importlib.util.spec_from_file_location("_mirrorlab_read_version", helper_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load version helper from {helper_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return str(module.read_version(version_file))


APP_VERSION = _read_app_version(ROOT / "src" / "mirrorlab" / "version.py")

mp_datas, mp_binaries, mp_hidden = collect_all("mediapipe")
datas = list(mp_datas) + list(collect_data_files("mirrorlab"))
binaries = list(mp_binaries)
hiddenimports = list(mp_hidden)

# pyvirtualcam is optional (GPL-2.0 extra): skip only when it is not installed;
# if installed, collection errors must fail the build rather than ship a broken bundle.
if importlib.util.find_spec("pyvirtualcam") is not None:
    vcam_datas, vcam_binaries, vcam_hidden = collect_all("pyvirtualcam")
    datas += vcam_datas
    binaries += vcam_binaries
    hiddenimports += vcam_hidden

# Tray icon and global hotkeys (LGPL-3.0 `desktop-extras`) are optional too: the app
# disables those features at runtime when they are missing.
for optional in ("pystray", "pynput"):
    if importlib.util.find_spec(optional) is not None:
        opt_datas, opt_binaries, opt_hidden = collect_all(optional)
        datas += opt_datas
        binaries += opt_binaries
        hiddenimports += opt_hidden

# Things that get pulled in transitively but that the app never uses.
excludes = ["pytest", "IPython", "notebook", "scipy", "pandas", "PyQt5", "PyQt6", "PySide2", "PySide6"]

if sys.platform == "win32":
    icon = str(ICONS / "mirrorlab.ico")
elif sys.platform == "darwin":
    icon = str(ICONS / "mirrorlab.icns")
else:
    icon = None

analysis = Analysis(  # noqa: F821
    [str(ROOT / "packaging" / "desktop_entry.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
archive = PYZ(analysis.pure)  # noqa: F821

executable = EXE(  # noqa: F821
    archive,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="MirrorLab",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=icon,
)

bundle = COLLECT(  # noqa: F821
    executable,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name="MirrorLab",
)

if sys.platform == "darwin":
    app = BUNDLE(  # noqa: F821
        bundle,
        name="MirrorLab.app",
        icon=str(ICONS / "mirrorlab.icns"),
        bundle_identifier="io.github.trinaxcode.mirrorlab",
        info_plist={
            "CFBundleName": "MirrorLab",
            "CFBundleDisplayName": "MirrorLab",
            "CFBundleShortVersionString": APP_VERSION,
            "CFBundleVersion": APP_VERSION,
            "NSHighResolutionCapable": True,
            "LSApplicationCategoryType": "public.app-category.video",
            "NSCameraUsageDescription": "MirrorLab reads your camera to apply background, framing and light effects. Video never leaves your computer.",
            "NSHumanReadableCopyright": "MIT © 2026 TrinaxCode",
        },
    )
