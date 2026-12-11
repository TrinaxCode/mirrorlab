"""Optional global hotkeys for the desktop app (powered by ``pynput``).

``pynput`` is LGPL-3.0 and lives behind the opt-in ``desktop-extras`` extra. It
is imported lazily so default MirrorLab installs remain purely permissive MIT.
When ``pynput`` is missing, on Linux Wayland, or if OS permissions prevent
listening, hotkeys disable themselves silently (logged once) and report their
state to the About dialog.
"""

from __future__ import annotations

import importlib
import os
import platform
import re
from functools import partial
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from ..utils.logging import get_logger
from .prefs import DEFAULT_HOTKEYS

__all__ = [
    "DEFAULT_HOTKEYS",
    "HotkeyManager",
    "is_wayland",
    "normalize_hotkey_map",
    "parse_hotkey",
]

log = get_logger("desktop.hotkeys")

_MODIFIER_ALIASES: Dict[str, str] = {
    "ctrl": "<ctrl>",
    "control": "<ctrl>",
    "alt": "<alt>",
    "option": "<alt>",
    "opt": "<alt>",
    "shift": "<shift>",
    "cmd": "<cmd>",
    "command": "<cmd>",
    "super": "<cmd>",
    "win": "<cmd>",
    "meta": "<cmd>",
}
_MODIFIER_ORDER = ("<ctrl>", "<alt>", "<shift>", "<cmd>")

_SPECIAL_KEYS: Dict[str, str] = {
    "space": "<space>",
    "tab": "<tab>",
    "enter": "<enter>",
    "return": "<enter>",
    "esc": "<esc>",
    "escape": "<esc>",
    "backspace": "<backspace>",
    "delete": "<delete>",
    "del": "<delete>",
    "home": "<home>",
    "end": "<end>",
    "page_up": "<page_up>",
    "pageup": "<page_up>",
    "page_down": "<page_down>",
    "pagedown": "<page_down>",
    "up": "<up>",
    "down": "<down>",
    "left": "<left>",
    "right": "<right>",
}
_FKEY_RE = re.compile(r"^f([1-9]|1[0-9]|2[0-4])$")


def is_wayland(
    *,
    system: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    """Whether we are running inside a Linux Wayland session."""
    target = system or platform.system()
    if target != "Linux":
        return False
    environ = os.environ if env is None else env
    return environ.get("XDG_SESSION_TYPE", "").strip().lower() == "wayland" or bool(
        environ.get("WAYLAND_DISPLAY", "").strip()
    )


def parse_hotkey(spec: str) -> str:
    """Parse a human shortcut like ``Ctrl+Alt+P`` into ``pynput`` ``GlobalHotKeys`` syntax.

    Raises:
        ValueError: when the shortcut is empty, malformed, has an unknown key, or
            lacks a modifier on a regular character key.
    """
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("hotkey must be a non-empty string")

    raw_parts = [part.strip() for part in spec.split("+")]
    if any(not part for part in raw_parts):
        raise ValueError(f"invalid hotkey syntax: {spec!r}")

    modifiers: List[str] = []
    keys: List[str] = []
    for part in raw_parts:
        token = part.lower()
        if token in _MODIFIER_ALIASES:
            canonical = _MODIFIER_ALIASES[token]
            if canonical in modifiers:
                raise ValueError(f"duplicate modifier in hotkey: {spec!r}")
            modifiers.append(canonical)
        elif token in _SPECIAL_KEYS:
            keys.append(_SPECIAL_KEYS[token])
        elif _FKEY_RE.match(token):
            keys.append(f"<{token}>")
        elif len(token) == 1 and token.isprintable() and not token.isspace():
            keys.append(token)
        else:
            raise ValueError(f"unknown key {part!r} in hotkey {spec!r}")

    if len(keys) != 1:
        raise ValueError(f"hotkey must specify exactly one key: {spec!r}")

    main_key = keys[0]
    is_fkey = bool(_FKEY_RE.match(main_key.strip("<>")))
    if not modifiers and not is_fkey:
        raise ValueError(
            f"global hotkey must include a modifier (e.g. Ctrl+Alt+{main_key.upper()}): {spec!r}"
        )

    ordered_mods = [mod for mod in _MODIFIER_ORDER if mod in modifiers]
    return "+".join([*ordered_mods, main_key])


def normalize_hotkey_map(mapping: Mapping[str, str]) -> Tuple[Dict[str, str], Dict[str, str]]:
    """Convert ``{action: spec}`` into ``({pynput_combo: action}, {action: error})``."""
    parsed: Dict[str, str] = {}
    errors: Dict[str, str] = {}
    for action, spec in mapping.items():
        if not spec or not spec.strip():
            continue
        try:
            combo = parse_hotkey(spec)
        except ValueError as exc:
            errors[action] = str(exc)
            continue
        parsed[combo] = action
    return parsed, errors


class HotkeyManager:
    """Listens for global hotkeys and marshals every action onto the Tk thread."""

    def __init__(
        self,
        *,
        bindings: Mapping[str, str],
        on_action: Callable[[str], None],
        dispatch: Callable[[Callable[[], None]], None],
        system: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
        importer: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self._bindings = dict(bindings)
        self._on_action = on_action
        self._dispatch = dispatch
        self._system = system or platform.system()
        self._env = env
        self._importer = importer or importlib.import_module
        self._listener: Any = None
        self._logged_once = False
        self.active = False
        self.state = "disabled"
        self.detail = ""
        self.active_bindings: Dict[str, str] = {}

    def _log_disable(self, message: str, *args: Any) -> None:
        if not self._logged_once:
            self._logged_once = True
            log.info(message, *args)

    def start(self) -> bool:
        """Start listening in the background. Never raises; returns ``True`` when active."""
        self.stop()
        if is_wayland(system=self._system, env=self._env):
            self.state = "wayland"
            self.detail = "Linux Wayland"
            self._log_disable("Global hotkeys disabled on Linux Wayland.")
            return False

        combos, errors = normalize_hotkey_map(self._bindings)
        for action, err in errors.items():
            log.warning("Ignoring invalid global hotkey for %s: %s", action, err)
        if not combos:
            self.state = "disabled"
            self.detail = ""
            return False

        try:
            keyboard = self._importer("pynput.keyboard")
        except ImportError:
            self.state = "missing"
            self.detail = "pynput not installed"
            self._log_disable(
                'Global hotkeys unavailable: install optional extra pip install "mirrorlab[desktop-extras]".'
            )
            return False

        callbacks: Dict[str, Callable[[], None]] = {}
        for combo, action in combos.items():
            callbacks[combo] = self._make_callback(action)

        try:
            listener = keyboard.GlobalHotKeys(callbacks)
            listener.start()
        except Exception as exc:
            self.state = "failed"
            self.detail = str(exc)
            self._log_disable("Global hotkeys disabled (%s: %s).", type(exc).__name__, exc)
            return False

        self._listener = listener
        self.active = True
        self.state = "active"
        self.detail = ", ".join(
            f"{action}={spec}" for action, spec in self._bindings.items() if spec and spec.strip()
        )
        self.active_bindings = dict(combos)
        return True

    def _make_callback(self, action: str) -> Callable[[], None]:
        run_action = partial(self._on_action, action)

        def fire() -> None:
            try:
                self._dispatch(run_action)
            except Exception as exc:  # pragma: no cover - root already destroyed
                log.debug("hotkey dispatch ignored: %s", exc)

        return fire

    def stop(self) -> None:
        """Stop the global hotkey listener safely (idempotent)."""
        listener, self._listener = self._listener, None
        self.active = False
        self.active_bindings = {}
        if listener is not None:
            try:
                listener.stop()
            except Exception as exc:  # pragma: no cover - platform teardown quirk
                log.debug("hotkey listener stop failed: %s", exc)
