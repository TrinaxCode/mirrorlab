"""Optional system tray icon for the desktop app (powered by ``pystray``).

``pystray`` is LGPL-3.0 and lives behind the opt-in ``desktop-extras`` extra. It
is imported lazily so default MirrorLab installs stay purely permissive MIT.
Every tray menu callback is marshalled onto the Tk thread through ``dispatch``
(``root.after``), and on macOS the icon starts via ``run_detached()`` so it
cooperates with Tk's run loop.
"""

from __future__ import annotations

import platform
import threading
from functools import partial
from pathlib import Path
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Tuple

from ..utils.logging import get_logger
from .hotkeys import import_optional, is_wayland

__all__ = ["TrayController"]

log = get_logger("desktop.tray")


def _load_tray_image(pil_image: Any, icon_path: Optional[Path]) -> Any:
    if icon_path is not None and icon_path.is_file():
        try:
            return pil_image.open(str(icon_path))
        except Exception:
            pass
    # Small dark square fallback when the bundled PNG is unavailable.
    return pil_image.new("RGBA", (64, 64), (15, 18, 20, 255))


class TrayController:
    """Manages an optional system tray icon and marshals actions onto Tk."""

    def __init__(
        self,
        *,
        dispatch: Callable[[Callable[[], None]], None],
        on_toggle_window: Callable[[], None],
        on_toggle_camera: Callable[[], None],
        on_toggle_privacy: Callable[[], None],
        on_select_preset: Callable[[str], None],
        on_quit: Callable[[], None],
        presets_provider: Callable[[], Sequence[Tuple[str, str]]],
        labels_provider: Callable[[], Mapping[str, str]],
        icon_path: Optional[Path] = None,
        system: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
        importer: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self._dispatch = dispatch
        self._on_toggle_window = on_toggle_window
        self._on_toggle_camera = on_toggle_camera
        self._on_toggle_privacy = on_toggle_privacy
        self._on_select_preset = on_select_preset
        self._on_quit = on_quit
        self._presets_provider = presets_provider
        self._labels_provider = labels_provider
        self._icon_path = icon_path
        self._system = system or platform.system()
        self._env = env
        self._importer = importer or import_optional
        self._pystray: Any = None
        self._icon: Any = None
        self._thread: Optional[threading.Thread] = None
        self._logged_once = False
        self.active = False
        self.state = "disabled"
        self.detail = ""

    def _log_disable(self, message: str, *args: Any) -> None:
        if not self._logged_once:
            self._logged_once = True
            log.info(message, *args)

    def _wrap(self, callback: Callable[[], None]) -> Callable[..., None]:
        def handler(_icon: Any = None, _item: Any = None) -> None:
            try:
                self._dispatch(callback)
            except Exception as exc:  # pragma: no cover - root already destroyed
                log.debug("tray dispatch ignored: %s", exc)

        return handler

    def _build_menu(self, pystray: Any) -> Any:
        labels: Dict[str, str] = dict(self._labels_provider())
        presets = list(self._presets_provider())
        preset_items = [
            pystray.MenuItem(label, self._wrap(partial(self._on_select_preset, preset_key)))
            for preset_key, label in presets
        ]
        items = [
            pystray.MenuItem(
                labels.get("show_hide", "Show / Hide"),
                self._wrap(self._on_toggle_window),
                default=True,
            ),
            pystray.MenuItem(
                labels.get("camera", "Camera on / off"),
                self._wrap(self._on_toggle_camera),
            ),
            pystray.MenuItem(
                labels.get("privacy", "Privacy"),
                self._wrap(self._on_toggle_privacy),
            ),
        ]
        if preset_items:
            items.append(pystray.MenuItem(labels.get("presets", "Presets"), pystray.Menu(*preset_items)))
        separator = getattr(pystray.Menu, "SEPARATOR", None)
        if separator is not None:
            items.append(separator)
        items.append(pystray.MenuItem(labels.get("quit", "Quit"), self._wrap(self._on_quit)))
        return pystray.Menu(*items)

    def start(self) -> bool:
        """Start the tray icon. Never raises; returns ``True`` when active."""
        self.stop()
        if is_wayland(system=self._system, env=self._env):
            self.state = "wayland"
            self.detail = "Linux Wayland"
            self._log_disable("System tray disabled on Linux Wayland.")
            return False

        try:
            pystray = self._importer("pystray")
            pil_image = self._importer("PIL.Image")
        except ImportError:
            self.state = "missing"
            self.detail = "pystray not installed"
            self._log_disable(
                'System tray unavailable: install optional extra pip install "mirrorlab[desktop-extras]".'
            )
            return False
        except Exception as exc:  # e.g. Xlib/display errors on Linux
            self.state = "failed"
            self.detail = f"{type(exc).__name__}: {exc}"
            self._log_disable("System tray disabled (%s: %s).", type(exc).__name__, exc)
            return False

        try:
            image = _load_tray_image(pil_image, self._icon_path)
            menu = self._build_menu(pystray)
            icon = pystray.Icon("mirrorlab", image, "MirrorLab Studio", menu)
            if self._system == "Darwin" or hasattr(icon, "run_detached"):
                icon.run_detached()
            else:
                self._thread = threading.Thread(target=icon.run, name="mirrorlab-tray", daemon=True)
                self._thread.start()
        except Exception as exc:
            self.state = "failed"
            self.detail = str(exc)
            self._log_disable("System tray disabled (%s: %s).", type(exc).__name__, exc)
            return False

        self._pystray = pystray
        self._icon = icon
        self.active = True
        self.state = "active"
        self.detail = ""
        return True

    def refresh_menu(self) -> None:
        """Rebuild the tray menu after a language change or preset refresh."""
        icon = self._icon
        pystray = self._pystray
        if icon is None or pystray is None or not self.active:
            return
        try:
            icon.menu = self._build_menu(pystray)
            if hasattr(icon, "update_menu"):
                icon.update_menu()
        except Exception as exc:  # pragma: no cover - platform backend quirk
            log.debug("tray menu refresh failed: %s", exc)

    def stop(self) -> None:
        """Remove the tray icon safely (idempotent)."""
        icon, self._icon = self._icon, None
        self._pystray = None
        self.active = False
        if icon is not None:
            try:
                icon.stop()
            except Exception as exc:  # pragma: no cover - platform teardown quirk
                log.debug("tray stop failed: %s", exc)
