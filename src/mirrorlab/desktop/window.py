"""The MirrorLab Studio window: a live preview and the controls around it.

Everything the window does to the camera goes through :class:`StudioRunner`, the
same action vocabulary that gestures and ``mirrorlab ctl`` use, so what a button
does and what a hand gesture does can never drift apart.

The look follows the website: near-black "screens" and one accent, the red of a
camera's tally light.
"""

from __future__ import annotations

import contextlib
import platform
import sys
import threading
import webbrowser
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple

from ..camera import camera_names
from ..studio.settings import StudioSettings
from ..studio.state import HealthIssue
from ..studio.vcam import VCamStatus, probe
from ..version import __version__
from .devices import (
    BUILTIN_PRESETS,
    CameraOption,
    OutputOption,
    available_presets,
    build_camera_options,
    build_output_options,
    format_health_badge,
    frame_to_ppm,
    reconcile_dismissed,
    resolve_output_sink,
    resolve_preset_controls,
    resolve_studio_settings,
    should_render_preview,
    shutdown_runner_async,
    visible_health_issues,
)
from .hotkeys import HotkeyManager
from .prefs import DesktopPrefs
from .runner import StudioRunner
from .strings import detect_language, translate
from .tray import TrayController

if TYPE_CHECKING:
    import tkinter as tk
    from tkinter import ttk

__all__ = ["AUTHOR_URL", "REPO_URL", "WEB_URL", "MirrorLabWindow", "frame_to_ppm"]

REPO_URL = "https://github.com/TrinaxCode/mirrorlab"
AUTHOR_URL = "https://github.com/TrinaxCode"
WEB_URL = "https://mirrorlabapp.web.app"

BG = "#0f1214"
PANEL = "#161a1d"
RAISED = "#1d2226"
LINE = "#2a3036"
INK = "#e8ebe6"
SOFT = "#8e979e"
TALLY = "#ff5b38"
ON_TALLY = "#0f1214"
SIGNAL = "#86efc0"

PREVIEW_INTERVAL_MS = 33
STATUS_INTERVAL_MS = 150
PANEL_WIDTH = 380
BACKGROUNDS = ("off", "blur", "replace", "green", "black")
REACTIONS = ("thumbs_up", "love", "ok", "star")

#: Alias exposed for tests verifying non-blocking shutdown.
_shutdown_async = shutdown_runner_async


def _load_tk() -> Tuple[Any, Any, Any, Any]:
    import tkinter as tk_mod
    from tkinter import filedialog as filedialog_mod
    from tkinter import messagebox as messagebox_mod
    from tkinter import ttk as ttk_mod

    return tk_mod, ttk_mod, filedialog_mod, messagebox_mod


def _icon_path() -> Optional[Path]:
    path = Path(__file__).resolve().parent / "assets" / "icon.png"
    return path if path.is_file() else None


class MirrorLabWindow:
    """Builds the window and keeps it in step with the running session."""

    def __init__(
        self,
        root: "tk.Tk",
        prefs: Optional[DesktopPrefs] = None,
        runner: Optional[StudioRunner] = None,
        vcam_probe: Callable[[], VCamStatus] = probe,
        camera_probe: Callable[[], Dict[int, str]] = camera_names,
        snapshot_dir: Optional[Path] = None,
        source: "int | str | Path | None" = None,
        synthetic: bool = False,
        ready_file: Optional[Path] = None,
        settings_path: Optional[Path] = None,
        enable_tray: bool = True,
        enable_hotkeys: bool = True,
    ) -> None:
        self._tk, self._ttk, self._filedialog, self._messagebox = _load_tk()
        self.root = root
        self._source = source
        self._synthetic = synthetic
        self._ready_file = ready_file
        self._settings_path = settings_path
        self._system = platform.system()
        self.prefs = prefs or DesktopPrefs.load()
        if self.prefs.output == "native":
            self.prefs.output = "vcam"
            self.prefs.output_device = "native"
        self.runner = runner or StudioRunner()
        self._probe = vcam_probe
        self._camera_probe = camera_probe
        self.snapshot_dir = snapshot_dir or (Path.home() / "Pictures" / "MirrorLab")
        self.lang = self.prefs.language or detect_language()

        self._texts: List[Tuple[Callable[..., object], str, Dict[str, object]]] = []
        self._photo: Optional[Any] = None
        self._photo_size: Tuple[int, int] = (0, 0)
        self._canvas_image_id: Optional[int] = None
        self._last_sequence = -1
        self._last_canvas_size: Tuple[int, int] = (0, 0)
        self._wanted = False  # the user asked for the camera to be on
        self._restart_pending = False
        self._closing = False
        self._destroyed = False
        self._hidden = False
        self._vcam: Optional[VCamStatus] = None
        self._detected_cameras: Dict[int, str] = {}
        self._camera_options: List[CameraOption] = []
        self._output_options: List[OutputOption] = []
        self._preset_keys: List[str] = []
        self._dismissed_health: Dict[str, Tuple[str, str]] = {}
        self._rendered_health: Optional[Tuple[HealthIssue, ...]] = None
        self._rendered_health_lang = ""
        self._toast_job: Optional[str] = None
        self._preview_job: Optional[str] = None
        self._status_job: Optional[str] = None
        self._probing_devices = False

        tk_mod = self._tk
        self.preset_var = tk_mod.StringVar()
        self.bg_var = tk_mod.StringVar(value=self.prefs.background)
        self.frame_var = tk_mod.BooleanVar(value=self.prefs.auto_frame)
        self.light_var = tk_mod.BooleanVar(value=self.prefs.studio_light)
        self.gesture_var = tk_mod.BooleanVar(value=self.prefs.gesture_control)
        self.output_var = tk_mod.StringVar(value=self.prefs.output)
        self.output_device_var = tk_mod.StringVar()
        self.camera_var = tk_mod.StringVar()
        self.close_to_tray_var = tk_mod.BooleanVar(value=self.prefs.close_to_tray)

        self._tray = TrayController(
            dispatch=self._dispatch,
            on_toggle_window=self.toggle_window_visibility,
            on_toggle_camera=self.toggle_camera,
            on_toggle_privacy=self.toggle_privacy,
            on_select_preset=self.select_preset,
            on_quit=self.close,
            presets_provider=self._tray_preset_items,
            labels_provider=self._tray_labels,
            icon_path=_icon_path(),
            system=self._system,
        )
        self._hotkeys = HotkeyManager(
            bindings=self.prefs.hotkeys,
            on_action=self._handle_hotkey_action,
            dispatch=self._dispatch,
            system=self._system,
        )

        self._configure_root()
        self._build_styles()
        self._build_layout()
        self._configure_preset_choices()
        self._apply_language()
        self._bind_keys()
        if enable_tray:
            self._tray.start()
        if enable_hotkeys:
            self._hotkeys.start()
        self._update_tray_controls()
        self.refresh_devices()
        self.root.protocol("WM_DELETE_WINDOW", self._on_delete_window)
        self._preview_job = self.root.after(PREVIEW_INTERVAL_MS, self._tick_preview)
        self._status_job = self.root.after(STATUS_INTERVAL_MS, self._tick_status)

    # ------------------------------------------------------------------ #
    # thread marshalling & text helpers
    # ------------------------------------------------------------------ #
    def _dispatch(self, callback: Callable[[], None]) -> None:
        """Schedule ``callback`` on the Tk thread safely from any worker thread."""
        if self._destroyed:
            return
        with contextlib.suppress(RuntimeError, self._tk.TclError):
            self.root.after(0, callback)

    def t(self, key: str, **values: object) -> str:
        return translate(self.lang, key, **values)

    def _bind_text(self, widget: Any, key: str, **values: object) -> None:
        """Set ``widget``'s text and remember how, so a language switch can redo it."""
        setter: Callable[..., object] = lambda text, w=widget: w.configure(text=text)  # noqa: E731
        self._texts.append((setter, key, values))
        setter(self.t(key, **values))

    def _apply_language(self) -> None:
        for setter, key, values in self._texts:
            setter(self.t(key, **values))
        self.root.title(self.t("app.title"))
        self._configure_preset_choices(notify_error=False)
        self._configure_camera_choices()
        self._configure_output_device_choices()
        self._update_vcam_label()
        self._refresh_health(force=True)
        self._refresh_status()
        self._tray.refresh_menu()

    # ------------------------------------------------------------------ #
    # construction
    # ------------------------------------------------------------------ #
    def _configure_root(self) -> None:
        self.root.title(self.t("app.title"))
        self.root.configure(background=BG)
        self.root.minsize(940, 640)
        self.root.geometry("1140x720")
        icon = _icon_path()
        if icon is not None:
            try:
                self._icon = self._tk.PhotoImage(file=str(icon))
                self.root.iconphoto(True, self._icon)
            except self._tk.TclError:
                pass

    def _build_styles(self) -> None:
        style = self._ttk.Style(self.root)
        style.theme_use("clam")
        base = ("TkDefaultFont", 10)
        style.configure(".", background=PANEL, foreground=INK, font=base, borderwidth=0, focuscolor=TALLY)
        style.configure("TFrame", background=PANEL)
        style.configure("Screen.TFrame", background=BG)
        style.configure("Health.TFrame", background=RAISED)
        style.configure("TLabel", background=PANEL, foreground=INK)
        style.configure("Soft.TLabel", foreground=SOFT)
        style.configure("Section.TLabel", foreground=SOFT, font=("TkDefaultFont", 8, "bold"))
        style.configure("Title.TLabel", font=("TkDefaultFont", 17, "bold"))
        style.configure("Screen.TLabel", background=BG, foreground=INK)
        style.configure("ScreenSoft.TLabel", background=BG, foreground=SOFT)
        style.configure("Health.TLabel", background=RAISED, foreground=INK, font=("TkDefaultFont", 9))
        style.configure(
            "HealthLink.TLabel", background=RAISED, foreground=TALLY, font=("TkDefaultFont", 9, "underline")
        )
        style.configure("Link.TLabel", foreground=SOFT, font=("TkDefaultFont", 9, "underline"))
        style.configure("Tray.TCheckbutton", background=PANEL, foreground=SOFT, font=("TkDefaultFont", 9))
        style.map("Tray.TCheckbutton", background=[("active", PANEL)], foreground=[("active", INK)])

        style.configure(
            "Primary.TButton",
            background=TALLY,
            foreground=ON_TALLY,
            font=("TkDefaultFont", 11, "bold"),
            padding=(14, 10),
            relief="flat",
        )
        style.map(
            "Primary.TButton",
            background=[("disabled", LINE), ("active", "#ff7455")],
            foreground=[("disabled", SOFT)],
        )
        style.configure(
            "Stop.TButton",
            background=RAISED,
            foreground=INK,
            font=("TkDefaultFont", 11, "bold"),
            padding=(14, 10),
        )
        style.map("Stop.TButton", background=[("active", LINE)])
        style.configure("Quiet.TButton", background=RAISED, foreground=INK, padding=(10, 6), relief="flat")
        style.map(
            "Quiet.TButton",
            background=[("disabled", RAISED), ("active", LINE)],
            foreground=[("disabled", "#5d666d")],
        )

        style.configure(
            "Seg.Toolbutton",
            background=RAISED,
            foreground=INK,
            padding=(8, 6),
            anchor="center",
            relief="flat",
        )
        style.map(
            "Seg.Toolbutton",
            background=[("selected", TALLY), ("disabled", RAISED), ("active", LINE)],
            foreground=[("selected", ON_TALLY), ("disabled", "#5d666d")],
        )
        style.configure(
            "TCombobox",
            fieldbackground=RAISED,
            background=RAISED,
            foreground=INK,
            arrowcolor=INK,
            bordercolor=LINE,
            lightcolor=RAISED,
            darkcolor=RAISED,
            padding=5,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", RAISED)],
            foreground=[("readonly", INK)],
            bordercolor=[("focus", TALLY)],
        )
        self.root.option_add("*TCombobox*Listbox.background", RAISED)
        self.root.option_add("*TCombobox*Listbox.foreground", INK)
        self.root.option_add("*TCombobox*Listbox.selectBackground", TALLY)
        self.root.option_add("*TCombobox*Listbox.selectForeground", ON_TALLY)

    def _build_layout(self) -> None:
        tk_mod = self._tk
        ttk_mod = self._ttk
        self.root.columnconfigure(0, weight=1)
        self.root.columnconfigure(1, weight=0)
        self.root.rowconfigure(0, weight=1)

        # -- left: the picture + status + health ------------------------- #
        stage = ttk_mod.Frame(self.root, style="Screen.TFrame", padding=(18, 18, 12, 14))
        stage.grid(row=0, column=0, sticky="nsew")
        stage.columnconfigure(0, weight=1)
        stage.rowconfigure(0, weight=1)

        self.canvas = tk_mod.Canvas(stage, background="#000000", highlightthickness=0, bd=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.canvas.bind("<Configure>", lambda _event: self._draw_idle())

        bar = ttk_mod.Frame(stage, style="Screen.TFrame", padding=(2, 10, 2, 0))
        bar.grid(row=1, column=0, sticky="ew")
        bar.columnconfigure(1, weight=1)
        self.dot = tk_mod.Canvas(bar, width=12, height=12, background=BG, highlightthickness=0)
        self.dot.grid(row=0, column=0, padx=(0, 8))
        self.dot_item = self.dot.create_oval(1, 1, 11, 11, fill=SOFT, outline="")
        self.state_label = ttk_mod.Label(bar, style="Screen.TLabel", font=("TkDefaultFont", 10, "bold"))
        self.state_label.grid(row=0, column=1, sticky="w")
        self.fps_label = ttk_mod.Label(bar, style="ScreenSoft.TLabel")
        self.fps_label.grid(row=0, column=2, sticky="e")

        self.health_frame = ttk_mod.Frame(stage, style="Screen.TFrame")
        self.health_frame.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        self.health_frame.columnconfigure(0, weight=1)
        self.health_frame.grid_remove()

        self.toast = ttk_mod.Label(stage, style="ScreenSoft.TLabel", anchor="w")
        self.toast.grid(row=3, column=0, sticky="ew", pady=(4, 0))

        # -- right: the controls ----------------------------------------- #
        panel = ttk_mod.Frame(self.root, padding=(20, 16, 20, 12), width=PANEL_WIDTH)
        panel.grid(row=0, column=1, sticky="ns")
        panel.grid_propagate(False)
        panel.columnconfigure(0, weight=1)

        head = ttk_mod.Frame(panel)
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(1, weight=1)
        self.logo = tk_mod.Canvas(head, width=34, height=34, background=PANEL, highlightthickness=0)
        self.logo.grid(row=0, column=0, rowspan=2, padx=(0, 10))
        self._draw_logo()
        ttk_mod.Label(head, text="MirrorLab", style="Title.TLabel").grid(row=0, column=1, sticky="w")
        self.tagline = ttk_mod.Label(head, style="Soft.TLabel", wraplength=PANEL_WIDTH - 90)
        self.tagline.grid(row=1, column=1, sticky="w")
        self._bind_text(self.tagline, "app.tagline")

        self.power = ttk_mod.Button(panel, style="Primary.TButton", command=self.toggle_camera)
        self.power.grid(row=1, column=0, sticky="ew", pady=(12, 10))

        row = 2
        row = self._section(panel, row, "section.preset")
        self.preset_box = ttk_mod.Combobox(panel, textvariable=self.preset_var, state="readonly")
        self.preset_box.grid(row=row, column=0, sticky="ew", pady=(0, 8))
        self.preset_box.bind("<<ComboboxSelected>>", self._on_preset_change)
        row += 1

        row = self._section(panel, row, "section.camera")
        cam_row = ttk_mod.Frame(panel)
        cam_row.grid(row=row, column=0, sticky="ew", pady=(0, 8))
        cam_row.columnconfigure(0, weight=1)
        self.camera_box = ttk_mod.Combobox(cam_row, textvariable=self.camera_var, state="readonly")
        self.camera_box.grid(row=0, column=0, sticky="ew")
        self.camera_box.bind("<<ComboboxSelected>>", self._on_camera_change)
        self.refresh_button = ttk_mod.Button(
            cam_row, style="Quiet.TButton", width=3, text="↻", command=self.refresh_devices
        )
        self.refresh_button.grid(row=0, column=1, padx=(6, 0))
        row += 1

        row = self._section(panel, row, "section.background")
        modes = ttk_mod.Frame(panel)
        modes.grid(row=row, column=0, sticky="ew")
        self.bg_buttons: Dict[str, Any] = {}
        for column, mode in enumerate(BACKGROUNDS):
            modes.columnconfigure(column, weight=1, uniform="bg")
            button = ttk_mod.Radiobutton(
                modes,
                style="Seg.Toolbutton",
                variable=self.bg_var,
                value=mode,
                command=self._on_background_change,
            )
            button.grid(row=0, column=column, sticky="ew", padx=(0 if column == 0 else 2, 0))
            self._bind_text(button, f"bg.{mode}")
            self.bg_buttons[mode] = button
        row += 1
        self.image_label = ttk_mod.Label(panel, style="Soft.TLabel", cursor="hand2")
        self.image_label.grid(row=row, column=0, sticky="w", pady=(3, 0))
        self.image_label.bind("<Button-1>", lambda _event: self.pick_image())
        row += 1

        row = self._section(panel, row, "section.enhance", pad=8)
        toggles = ttk_mod.Frame(panel)
        toggles.grid(row=row, column=0, sticky="ew")
        for column, (variable, key, handler) in enumerate(
            (
                (self.frame_var, "enhance.frame", self._on_frame_change),
                (self.light_var, "enhance.light", self._on_light_change),
                (self.gesture_var, "enhance.gestures", self._on_gesture_change),
            )
        ):
            toggles.columnconfigure(column, weight=1, uniform="toggle")
            check = ttk_mod.Checkbutton(toggles, style="Seg.Toolbutton", variable=variable, command=handler)
            check.grid(row=0, column=column, sticky="ew", padx=(0 if column == 0 else 2, 0))
            self._bind_text(check, key)
        row += 1

        row = self._section(panel, row, "section.privacy", pad=8)
        actions = ttk_mod.Frame(panel)
        actions.grid(row=row, column=0, sticky="ew")
        actions.columnconfigure(0, weight=3, uniform="act")
        actions.columnconfigure(1, weight=2, uniform="act")
        self.privacy_button = ttk_mod.Button(actions, style="Quiet.TButton", command=self.toggle_privacy)
        self.privacy_button.grid(row=0, column=0, sticky="ew")
        self.snapshot_button = ttk_mod.Button(actions, style="Quiet.TButton", command=self.snapshot)
        self.snapshot_button.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        self._bind_text(self.snapshot_button, "snapshot")
        row += 1
        hint = ttk_mod.Label(panel, style="Soft.TLabel", font=("TkDefaultFont", 8))
        hint.grid(row=row, column=0, sticky="w", pady=(3, 0))
        self._bind_text(hint, "privacy.hint")
        row += 1

        row = self._section(panel, row, "section.reactions", pad=8)
        reactions = ttk_mod.Frame(panel)
        reactions.grid(row=row, column=0, sticky="ew")
        self.reaction_buttons: List[Any] = []
        for column, name in enumerate(REACTIONS):
            reactions.columnconfigure(column, weight=1, uniform="react")
            reaction = ttk_mod.Button(reactions, style="Quiet.TButton", command=partial(self.react, name))
            reaction.grid(row=0, column=column, sticky="ew", padx=(0 if column == 0 else 2, 0))
            self._bind_text(reaction, f"react.{name}")
            self.reaction_buttons.append(reaction)
        row += 1

        row = self._section(panel, row, "section.output", pad=8)
        outputs = ttk_mod.Frame(panel)
        outputs.grid(row=row, column=0, sticky="ew")
        for column, (value, key) in enumerate((("vcam", "output.vcam"), ("none", "output.none"))):
            outputs.columnconfigure(column, weight=1, uniform="out")
            radio = ttk_mod.Radiobutton(
                outputs,
                style="Seg.Toolbutton",
                variable=self.output_var,
                value=value,
                command=self._on_output_change,
            )
            radio.grid(row=0, column=column, sticky="ew", padx=(0 if column == 0 else 2, 0))
            self._bind_text(radio, key)
        row += 1

        self.output_device_frame = ttk_mod.Frame(panel)
        self.output_device_frame.grid(row=row, column=0, sticky="ew", pady=(5, 0))
        self.output_device_frame.columnconfigure(0, weight=1)
        self.output_device_box = ttk_mod.Combobox(
            self.output_device_frame, textvariable=self.output_device_var, state="readonly"
        )
        self.output_device_box.grid(row=0, column=0, sticky="ew")
        self.output_device_box.bind("<<ComboboxSelected>>", self._on_output_device_change)
        self.output_device_frame.grid_remove()
        row += 1

        status = ttk_mod.Frame(panel)
        status.grid(row=row, column=0, sticky="ew", pady=(4, 0))
        status.columnconfigure(0, weight=1)
        self.vcam_label = ttk_mod.Label(status, style="Soft.TLabel")
        self.vcam_label.grid(row=0, column=0, sticky="w")
        self.vcam_fix = ttk_mod.Label(status, style="Link.TLabel", cursor="hand2")
        self.vcam_fix.grid(row=0, column=1, sticky="e")
        self.vcam_fix.bind("<Button-1>", lambda _event: self.show_vcam_help())
        self._bind_text(self.vcam_fix, "vcam.fix")
        row += 1

        self.tray_close_check = ttk_mod.Checkbutton(
            panel,
            style="Tray.TCheckbutton",
            variable=self.close_to_tray_var,
            command=self._on_close_to_tray_change,
        )
        self.tray_close_check.grid(row=row, column=0, sticky="w", pady=(6, 0))
        self._bind_text(self.tray_close_check, "tray.close_to_tray")
        self.tray_close_check.grid_remove()
        row += 1

        panel.rowconfigure(row, weight=1)
        row += 1
        foot = ttk_mod.Frame(panel)
        foot.grid(row=row, column=0, sticky="ew", pady=(8, 0))
        foot.columnconfigure(0, weight=1)
        created = ttk_mod.Label(foot, style="Link.TLabel", cursor="hand2")
        created.grid(row=0, column=0, sticky="w")
        created.bind("<Button-1>", lambda _event: webbrowser.open(AUTHOR_URL))
        self._bind_text(created, "footer.created")
        about = ttk_mod.Label(foot, style="Link.TLabel", cursor="hand2")
        about.grid(row=0, column=1, sticky="e", padx=(0, 10))
        about.bind("<Button-1>", lambda _event: self.show_about())
        self._bind_text(about, "about")
        self.lang_button = ttk_mod.Label(foot, style="Link.TLabel", cursor="hand2")
        self.lang_button.grid(row=0, column=2, sticky="e")
        self.lang_button.bind("<Button-1>", lambda _event: self.toggle_language())
        shortcuts = ttk_mod.Label(foot, style="Soft.TLabel", font=("TkDefaultFont", 8))
        shortcuts.grid(row=1, column=0, columnspan=3, sticky="w", pady=(3, 0))
        self._bind_text(shortcuts, "shortcuts")

    def _section(self, panel: "ttk.Frame", row: int, key: str, pad: int = 0) -> int:
        label = self._ttk.Label(panel, style="Section.TLabel")
        label.grid(row=row, column=0, sticky="w", pady=(pad, 4))
        self._texts.append((lambda text, w=label: w.configure(text=text.upper()), key, {}))
        label.configure(text=self.t(key).upper())
        return row + 1

    def _draw_logo(self) -> None:
        self.logo.create_rectangle(1, 1, 33, 33, fill=BG, outline="")
        self.logo.create_oval(7, 7, 27, 27, outline=INK, width=2)
        self.logo.create_oval(14, 14, 20, 20, fill=INK, outline="")
        self.logo.create_oval(24, 3, 31, 10, fill=TALLY, outline="")

    def _bind_keys(self) -> None:
        tk_mod, ttk_mod = self._tk, self._ttk

        def fire(callback: Callable[[], None]) -> Callable[[Any], Optional[str]]:
            def handler(event: Any) -> Optional[str]:
                if isinstance(event.widget, (ttk_mod.Combobox, tk_mod.Entry, ttk_mod.Entry)):
                    return None
                callback()
                return "break"

            return handler

        self.root.bind("<KeyPress-p>", fire(self.toggle_privacy))
        self.root.bind("<KeyPress-b>", fire(self.next_background))
        self.root.bind("<KeyPress-s>", fire(self.snapshot))
        self.root.bind("<Control-q>", lambda _event: self.close())

    # ------------------------------------------------------------------ #
    # presets, cameras, and output device probing
    # ------------------------------------------------------------------ #
    def _preset_label(self, key: str) -> str:
        if not key:
            return self.t("preset.custom")
        if key in BUILTIN_PRESETS:
            return self.t(f"preset.{key}")
        return key

    def _configure_preset_choices(self, *, notify_error: bool = True) -> None:
        presets, error = available_presets(settings_path=self._settings_path)
        self._preset_keys = ["", *presets]
        if self.prefs.preset and self.prefs.preset not in self._preset_keys:
            self._preset_keys.append(self.prefs.preset)
        labels = [self._preset_label(key) for key in self._preset_keys]
        self.preset_box.configure(values=labels)
        current = self.prefs.preset if self.prefs.preset in self._preset_keys else ""
        self.preset_var.set(self._preset_label(current))
        if error and notify_error:
            self.show_toast(self.t("settings.invalid", error=error), seconds=6.0)

    def _tray_preset_items(self) -> List[Tuple[str, str]]:
        return [(key, self._preset_label(key)) for key in self._preset_keys if key]

    def _tray_labels(self) -> Dict[str, str]:
        return {
            "show_hide": self.t("tray.show_hide"),
            "camera": self.t("tray.camera"),
            "privacy": self.t("tray.privacy"),
            "presets": self.t("tray.presets"),
            "quit": self.t("tray.quit"),
        }

    def _configure_camera_choices(self) -> None:
        self._camera_options = build_camera_options(
            self._detected_cameras,
            selected_index=self.prefs.camera,
            fallback_fmt=lambda n: self.t("camera.n", n=n),
        )
        labels = [opt.label for opt in self._camera_options]
        self.camera_box.configure(values=labels)
        selected = next(
            (opt.label for opt in self._camera_options if opt.index == self.prefs.camera),
            labels[0] if labels else "",
        )
        self.camera_var.set(selected)
        self.lang_button.configure(text="EN" if self.lang == "es" else "ES")

    def _configure_output_device_choices(self) -> None:
        self._output_options = build_output_options(
            self._system,
            self._vcam,
            auto_label=self.t("output.device.auto"),
            obs_label=self.t("output.device.obs"),
            native_label=self.t("output.device.native"),
        )
        if not self._output_options or self.output_var.get() == "none":
            self.output_device_frame.grid_remove()
            return
        labels = [opt.label for opt in self._output_options]
        self.output_device_box.configure(values=labels)
        matched = next(
            (opt for opt in self._output_options if opt.key == self.prefs.output_device),
            self._output_options[0],
        )
        self.prefs.output_device = matched.key
        self.output_device_var.set(matched.label)
        self.output_device_frame.grid()

    def refresh_devices(self) -> None:
        """Probe cameras and virtual camera devices on a background thread."""
        if self._probing_devices or self._closing:
            return
        self._probing_devices = True
        self.refresh_button.configure(state="disabled")

        def worker() -> None:
            detected: Dict[int, str] = {}
            status: Optional[VCamStatus] = None
            with contextlib.suppress(Exception):
                detected = dict(self._camera_probe())
            with contextlib.suppress(Exception):
                status = self._probe()
            self._dispatch(lambda: self._on_devices_probed(detected, status))

        threading.Thread(target=worker, name="mirrorlab-device-probe", daemon=True).start()

    def _on_devices_probed(self, detected: Dict[int, str], status: Optional[VCamStatus]) -> None:
        self._probing_devices = False
        if self._closing or self._destroyed:
            return
        self.refresh_button.configure(state="normal")
        self._detected_cameras = detected
        self._vcam = status
        self._configure_camera_choices()
        self._configure_output_device_choices()
        self._update_vcam_label()

    def _update_vcam_label(self) -> None:
        status = self._vcam
        wanted = self.output_var.get() != "none"
        if status is None or not wanted:
            self.vcam_label.configure(text="")
            self.vcam_fix.grid_remove()
            return
        if status.ready:
            self.vcam_label.configure(text="✓ " + self.t("vcam.ready"), foreground=SIGNAL)
            self.vcam_fix.grid_remove()
        else:
            self.vcam_label.configure(text="⚠ " + self.t("vcam.missing"), foreground=TALLY)
            self.vcam_fix.grid()

    def _update_tray_controls(self) -> None:
        if self._tray.active:
            self.tray_close_check.grid()
        else:
            self.tray_close_check.grid_remove()

    # ------------------------------------------------------------------ #
    # health badges in the status area
    # ------------------------------------------------------------------ #
    def _refresh_health(self, *, force: bool = False) -> None:
        issues = self.runner.health()
        self._dismissed_health = reconcile_dismissed(issues, self._dismissed_health)
        visible = tuple(visible_health_issues(issues, self._dismissed_health))
        if not force and visible == self._rendered_health and self._rendered_health_lang == self.lang:
            return
        self._rendered_health = visible
        self._rendered_health_lang = self.lang

        for child in self.health_frame.winfo_children():
            child.destroy()

        if not visible:
            self.health_frame.grid_remove()
            return

        tk_mod, ttk_mod = self._tk, self._ttk
        for row_idx, issue in enumerate(visible):
            formatted = format_health_badge(issue, lang=self.lang)
            row = ttk_mod.Frame(self.health_frame, style="Health.TFrame", padding=(8, 5))
            row.grid(row=row_idx, column=0, sticky="ew", pady=(0 if row_idx == 0 else 4, 0))
            row.columnconfigure(1, weight=1)

            badge = tk_mod.Label(
                row,
                text=formatted.badge,
                background=formatted.color,
                foreground=ON_TALLY,
                font=("TkDefaultFont", 8, "bold"),
                padx=6,
                pady=1,
            )
            badge.grid(row=0, column=0, padx=(0, 8), sticky="w")

            msg = ttk_mod.Label(row, text=formatted.message, style="Health.TLabel", wraplength=420)
            msg.grid(row=0, column=1, sticky="w")

            col = 2
            if formatted.fix:
                fix_link = ttk_mod.Label(
                    row, text=self.t("health.fix"), style="HealthLink.TLabel", cursor="hand2"
                )
                fix_link.grid(row=0, column=col, padx=(8, 0), sticky="e")
                fix_link.bind("<Button-1>", lambda _e, item=issue: self.show_health_fix(item))
                col += 1

            dismiss = ttk_mod.Label(row, text="×", style="Health.TLabel", cursor="hand2")
            dismiss.grid(row=0, column=col, padx=(8, 0), sticky="e")
            dismiss.bind("<Button-1>", lambda _e, item=issue: self.dismiss_health_issue(item))

        self.health_frame.grid()

    def dismiss_health_issue(self, issue: HealthIssue) -> None:
        self._dismissed_health[issue.code] = (issue.severity, issue.message)
        self._refresh_health(force=True)

    def show_health_fix(self, issue: HealthIssue) -> None:
        tk_mod, ttk_mod = self._tk, self._ttk
        dialog = tk_mod.Toplevel(self.root)
        dialog.title(self.t("health.fix.title"))
        dialog.configure(background=PANEL)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        body = ttk_mod.Frame(dialog, padding=20)
        body.pack(fill="both", expand=True)
        ttk_mod.Label(body, text=issue.message, wraplength=460).pack(anchor="w")
        if issue.fix:
            row = ttk_mod.Frame(body)
            row.pack(fill="x", pady=(12, 0))
            entry = tk_mod.Entry(
                row,
                background=RAISED,
                foreground=INK,
                relief="flat",
                readonlybackground=RAISED,
                insertbackground=INK,
                highlightthickness=1,
                highlightbackground=LINE,
                width=58,
            )
            entry.insert(0, issue.fix)
            entry.configure(state="readonly")
            entry.pack(side="left", fill="x", expand=True, ipady=5)
            ttk_mod.Button(
                row,
                text=self.t("vcam.fix.copy"),
                style="Quiet.TButton",
                command=partial(self._copy, issue.fix),
            ).pack(side="left", padx=(8, 0))
        ttk_mod.Button(
            body, text=self.t("vcam.fix.close"), style="Quiet.TButton", command=dialog.destroy
        ).pack(anchor="e", pady=(18, 0))

    # ------------------------------------------------------------------ #
    # dialogs
    # ------------------------------------------------------------------ #
    def show_vcam_help(self) -> None:
        tk_mod, ttk_mod = self._tk, self._ttk
        status = self._vcam
        dialog = tk_mod.Toplevel(self.root)
        dialog.title(self.t("vcam.fix.title"))
        dialog.configure(background=PANEL)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        body = ttk_mod.Frame(dialog, padding=20)
        body.pack(fill="both", expand=True)
        ttk_mod.Label(body, text=self.t("vcam.fix.intro"), wraplength=460).pack(anchor="w")
        fixes = list(status.fixes) if status is not None else []
        details = list(status.details) if status is not None else []
        if not fixes:
            ttk_mod.Label(body, text=self.t("vcam.fix.none"), style="Soft.TLabel").pack(
                anchor="w", pady=(12, 0)
            )
        for line in details:
            ttk_mod.Label(body, text=line, style="Soft.TLabel", wraplength=460).pack(anchor="w", pady=(8, 0))
        for fix in fixes:
            row = ttk_mod.Frame(body)
            row.pack(fill="x", pady=(10, 0))
            entry = tk_mod.Entry(
                row,
                background=RAISED,
                foreground=INK,
                relief="flat",
                readonlybackground=RAISED,
                insertbackground=INK,
                highlightthickness=1,
                highlightbackground=LINE,
                width=58,
            )
            entry.insert(0, fix)
            entry.configure(state="readonly")
            entry.pack(side="left", fill="x", expand=True, ipady=5)
            ttk_mod.Button(
                row,
                text=self.t("vcam.fix.copy"),
                style="Quiet.TButton",
                command=partial(self._copy, fix),
            ).pack(side="left", padx=(8, 0))
        ttk_mod.Button(
            body, text=self.t("vcam.fix.close"), style="Quiet.TButton", command=dialog.destroy
        ).pack(anchor="e", pady=(18, 0))

    def _copy(self, text: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def _format_extra_state(self, state: str, detail: str) -> str:
        if state == "active":
            return f"{self.t('extras.active')} ({detail})" if detail else self.t("extras.active")
        if state == "missing":
            return self.t("extras.missing")
        if state == "wayland":
            return self.t("extras.wayland")
        if state == "failed":
            return self.t("extras.failed", detail=detail or "error")
        return self.t("extras.disabled")

    def show_about(self) -> None:
        tk_mod, ttk_mod = self._tk, self._ttk
        dialog = tk_mod.Toplevel(self.root)
        dialog.title(self.t("about"))
        dialog.configure(background=PANEL)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        body = ttk_mod.Frame(dialog, padding=24)
        body.pack(fill="both", expand=True)
        ttk_mod.Label(body, text=f"MirrorLab {__version__}", style="Title.TLabel").pack(anchor="w")
        ttk_mod.Label(body, text=self.t("about.body"), wraplength=420, justify="left").pack(
            anchor="w", pady=(10, 0)
        )
        tray_text = self._format_extra_state(self._tray.state, self._tray.detail)
        hotkeys_text = self._format_extra_state(self._hotkeys.state, self._hotkeys.detail)
        ttk_mod.Label(
            body, text=self.t("about.tray", state=tray_text), style="Soft.TLabel", wraplength=420
        ).pack(anchor="w", pady=(12, 0))
        ttk_mod.Label(
            body, text=self.t("about.hotkeys", state=hotkeys_text), style="Soft.TLabel", wraplength=420
        ).pack(anchor="w", pady=(2, 0))
        ttk_mod.Label(body, text=self.t("about.created"), font=("TkDefaultFont", 10, "bold")).pack(
            anchor="w", pady=(14, 0)
        )
        ttk_mod.Label(body, text=self.t("about.license"), style="Soft.TLabel").pack(anchor="w")
        links = ttk_mod.Frame(body)
        links.pack(anchor="w", pady=(14, 0))
        for key, url in (("about.repo", REPO_URL), ("about.web", WEB_URL)):
            ttk_mod.Button(
                links, text=self.t(key), style="Quiet.TButton", command=partial(webbrowser.open, url)
            ).pack(side="left", padx=(0, 8))
        ttk_mod.Button(
            body, text=self.t("vcam.fix.close"), style="Quiet.TButton", command=dialog.destroy
        ).pack(anchor="e", pady=(18, 0))

    # ------------------------------------------------------------------ #
    # actions
    # ------------------------------------------------------------------ #
    def build_settings(self) -> StudioSettings:
        controls: Dict[str, object] = {
            "background": self.bg_var.get(),
            "auto_frame": bool(self.frame_var.get()),
            "studio_light": bool(self.light_var.get()),
            "gesture_control": bool(self.gesture_var.get()),
        }
        if self.prefs.background_image:
            controls["background_image"] = self.prefs.background_image
        if self.prefs.cover_text:
            controls["away_text"] = self.prefs.cover_text
        settings, error = resolve_studio_settings(
            controls,
            preset=self.prefs.preset,
            settings_path=self._settings_path,
            default_away_text=self.t("privacy.away"),
        )
        if error:
            self.show_toast(self.t("settings.invalid", error=error), seconds=6.0)
        return settings

    def select_preset(self, preset_key: str) -> None:
        """Apply a built-in or user-defined preset in one click."""
        self.prefs.preset = preset_key
        if preset_key in self._preset_keys:
            self.preset_var.set(self._preset_label(preset_key))
        if preset_key:
            controls, error = resolve_preset_controls(preset_key, settings_path=self._settings_path)
            if error:
                self.show_toast(self.t("settings.invalid", error=error), seconds=6.0)
            # A preset is authoritative: an empty image clears a previously chosen one.
            # A manual pick made afterwards is an explicit override until the next preset.
            self.prefs.background_image = str(controls.get("background_image") or "")
            bg = str(controls.get("background", "blur"))
            if bg == "replace" and not self.prefs.background_image:
                bg = "blur"
            self.bg_var.set(bg)
            self.frame_var.set(bool(controls.get("auto_frame", False)))
            self.light_var.set(bool(controls.get("studio_light", False)))
            self.gesture_var.set(bool(controls.get("gesture_control", True)))
            self.prefs.background = bg
            self.prefs.auto_frame = bool(self.frame_var.get())
            self.prefs.studio_light = bool(self.light_var.get())
            self.prefs.gesture_control = bool(self.gesture_var.get())
            self._update_image_label()
            self.show_toast(self.t("preset.applied", name=self._preset_label(preset_key)), seconds=3.0)
        self._save_prefs()
        self.restart_if_running()

    def _handle_hotkey_action(self, action: str) -> None:
        if action == "privacy":
            self.toggle_privacy()
        elif action == "background_next":
            self.next_background()
        elif action == "camera_toggle":
            self.toggle_camera()

    def toggle_window_visibility(self) -> None:
        if self._hidden:
            self.show_window()
        else:
            self.hide_window()

    def hide_window(self) -> None:
        self._hidden = True
        with contextlib.suppress(self._tk.TclError):
            self.root.withdraw()

    def show_window(self) -> None:
        self._hidden = False
        with contextlib.suppress(self._tk.TclError):
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()

    def toggle_camera(self) -> None:
        if self._wanted or self.runner.running:
            self.stop_camera()
        else:
            self.start_camera()

    def start_camera(self) -> None:
        if self.runner.running:
            return
        self._save_prefs()
        settings = self.build_settings()
        sink_kind, sink_device = resolve_output_sink(self.output_var.get(), self.prefs.output_device)
        self._wanted = True
        self._last_sequence = -1
        self._photo = None
        self._photo_size = (0, 0)
        self._canvas_image_id = None
        self.runner.start(
            settings,
            camera=self.prefs.camera,
            output=sink_kind,
            output_device=sink_device,
            snapshot_dir=self.snapshot_dir,
            source=self._source,
            synthetic=self._synthetic,
        )
        self._draw_idle()
        self._refresh_status()

    def stop_camera(self) -> None:
        self._wanted = False
        self._restart_pending = False
        self.runner.request_stop()
        self._refresh_status()

    def restart_if_running(self) -> None:
        """Settings the running session cannot change take effect on a fresh one."""
        if self._wanted:
            self.runner.request_stop()
            self._restart_pending = True

    def toggle_privacy(self) -> None:
        self.runner.apply("privacy")

    def next_background(self) -> None:
        if self.runner.running:
            self.runner.apply("background_next")
            current = str(self.runner.state().get("background", self.bg_var.get()))
            self.bg_var.set(current)
        else:
            usable = [m for m in BACKGROUNDS if m != "replace" or self.prefs.background_image]
            index = usable.index(self.bg_var.get()) if self.bg_var.get() in usable else -1
            self.bg_var.set(usable[(index + 1) % len(usable)])
            self._on_background_change()

    def react(self, name: str) -> None:
        self.runner.apply(f"reaction:{name}")

    def snapshot(self) -> None:
        if self.runner.apply("snapshot").ok:
            self.show_toast(self.t("snapshot.saved", path=self.snapshot_dir))

    def pick_image(self) -> None:
        path = self._filedialog.askopenfilename(
            parent=self.root,
            title=self.t("bg.pick"),
            filetypes=[(self.t("bg.filetypes"), "*.jpg *.jpeg *.png *.webp *.bmp")],
        )
        if not path:
            return
        self.prefs.background_image = path
        self.bg_var.set("replace")
        self._on_background_change()
        self.restart_if_running()

    def toggle_language(self) -> None:
        self.lang = "en" if self.lang == "es" else "es"
        self.prefs.language = self.lang
        self._apply_language()
        self._save_prefs()

    def show_toast(self, message: str, seconds: float = 4.0) -> None:
        if self._destroyed:
            return
        self.toast.configure(text=message)
        if self._toast_job is not None:
            with contextlib.suppress(self._tk.TclError):
                self.root.after_cancel(self._toast_job)
        self._toast_job = self.root.after(int(seconds * 1000), lambda: self.toast.configure(text=""))

    # -- widget callbacks ------------------------------------------------ #
    def _on_preset_change(self, _event: object = None) -> None:
        index = self.preset_box.current()
        if 0 <= index < len(self._preset_keys):
            self.select_preset(self._preset_keys[index])

    def _on_background_change(self) -> None:
        mode = self.bg_var.get()
        if mode == "replace" and not self.prefs.background_image:
            self.bg_var.set(self.prefs.background if self.prefs.background != "replace" else "blur")
            self.pick_image()
            return
        self.prefs.background = mode
        self._update_image_label()
        if self.runner.running:
            self.runner.apply(f"background:{mode}")
        self._save_prefs()

    def _update_image_label(self) -> None:
        image = self.prefs.background_image
        if self.bg_var.get() == "replace" and image:
            self.image_label.configure(text=self.t("bg.picked", name=Path(image).name))
        elif self.bg_var.get() == "replace":
            self.image_label.configure(text=self.t("bg.pick"))
        else:
            self.image_label.configure(text="")

    def _on_frame_change(self) -> None:
        self.prefs.auto_frame = bool(self.frame_var.get())
        self.runner.apply("framing:on" if self.prefs.auto_frame else "framing:off")
        self._save_prefs()

    def _on_light_change(self) -> None:
        self.prefs.studio_light = bool(self.light_var.get())
        self.runner.apply("light:on" if self.prefs.studio_light else "light:off")
        self._save_prefs()

    def _on_gesture_change(self) -> None:
        self.prefs.gesture_control = bool(self.gesture_var.get())
        self._save_prefs()
        self.restart_if_running()

    def _on_output_change(self) -> None:
        self.prefs.output = self.output_var.get()
        self._configure_output_device_choices()
        self._update_vcam_label()
        self._save_prefs()
        self.restart_if_running()

    def _on_output_device_change(self, _event: object = None) -> None:
        index = self.output_device_box.current()
        if 0 <= index < len(self._output_options):
            self.prefs.output_device = self._output_options[index].key
            self._save_prefs()
            self.restart_if_running()

    def _on_camera_change(self, _event: object = None) -> None:
        index = self.camera_box.current()
        if 0 <= index < len(self._camera_options):
            self.prefs.camera = self._camera_options[index].index
            self._save_prefs()
            self.restart_if_running()

    def _on_close_to_tray_change(self) -> None:
        self.prefs.close_to_tray = bool(self.close_to_tray_var.get())
        self._save_prefs()

    def _save_prefs(self) -> None:
        self.prefs.background = self.bg_var.get()
        self.prefs.output = self.output_var.get()
        self.prefs.close_to_tray = bool(self.close_to_tray_var.get())
        self.prefs.save()

    # ------------------------------------------------------------------ #
    # drawing and timers
    # ------------------------------------------------------------------ #
    def _canvas_size(self) -> Tuple[int, int]:
        return max(2, self.canvas.winfo_width()), max(2, self.canvas.winfo_height())

    def _is_preview_visible(self) -> bool:
        if self._closing or self._destroyed or self._hidden:
            return False
        try:
            if self.root.state() in {"iconic", "withdrawn"}:
                return False
            return bool(self.canvas.winfo_viewable())
        except self._tk.TclError:
            return False

    def _draw_idle(self) -> None:
        if self.runner.has_frame and self.runner.running:
            return
        width, height = self._canvas_size()
        self.canvas.delete("all")
        self._photo = None
        self._photo_size = (0, 0)
        self._canvas_image_id = None
        if self._wanted:
            title, body = self.t("starting"), self.t("starting.models")
        else:
            title, body = self.t("idle.title"), self.t("idle.body")
        self.canvas.create_text(
            width / 2,
            height / 2 - 16,
            text=title,
            fill=INK,
            font=("TkDefaultFont", 20, "bold"),
            width=max(80, width - 40),
            justify="center",
        )
        self.canvas.create_text(
            width / 2,
            height / 2 + 22,
            text=body,
            fill=SOFT,
            font=("TkDefaultFont", 11),
            width=min(520, width - 60),
            justify="center",
        )

    def _render_frame(self, ppm: bytes, new_width: int, new_height: int, cx: int, cy: int) -> None:
        """Update the preview canvas, reusing one ``PhotoImage`` and canvas item where possible."""
        reused = False
        if self._photo is not None and self._photo_size == (new_width, new_height):
            try:
                self._photo.configure(data=ppm)
                reused = True
            except self._tk.TclError:
                reused = False

        if not reused:
            self._photo = self._tk.PhotoImage(data=ppm, format="PPM")
            self._photo_size = (new_width, new_height)

        if self._canvas_image_id is None:
            self.canvas.delete("all")
            self._canvas_image_id = self.canvas.create_image(cx, cy, image=self._photo)
        else:
            if not reused:
                self.canvas.itemconfigure(self._canvas_image_id, image=self._photo)
            self.canvas.coords(self._canvas_image_id, cx, cy)

    def _tick_preview(self) -> None:
        if self._closing or self._destroyed:
            return
        try:
            sequence, frame = self.runner.latest_frame()
            canvas_size = self._canvas_size()
            if frame is not None and should_render_preview(
                running=self.runner.running,
                has_frame=True,
                visible=self._is_preview_visible(),
                sequence=sequence,
                last_sequence=self._last_sequence,
                canvas_size=canvas_size,
                last_canvas_size=self._last_canvas_size,
            ):
                self._last_sequence = sequence
                self._last_canvas_size = canvas_size
                width, height = canvas_size
                ppm, new_w, new_h = frame_to_ppm(frame, width, height)
                self._render_frame(ppm, new_w, new_h, width // 2, height // 2)
                self._signal_ready()
        finally:
            if not self._closing and not self._destroyed:
                self._preview_job = self.root.after(PREVIEW_INTERVAL_MS, self._tick_preview)

    def _signal_ready(self) -> None:
        """Write the ``--ready-file`` once the first frame is on screen (used by the release smoke test)."""
        if self._ready_file is None:
            return
        with contextlib.suppress(OSError):
            self._ready_file.write_text("ok", encoding="utf-8")
        self._ready_file = None

    def _tick_status(self) -> None:
        if self._closing or self._destroyed:
            return
        try:
            self._follow_session()
            self._refresh_status()
            self._refresh_health()
        finally:
            if not self._closing and not self._destroyed:
                self._status_job = self.root.after(STATUS_INTERVAL_MS, self._tick_status)

    def _follow_session(self) -> None:
        """Notice that a session ended: report why, or start the requested restart."""
        if self.runner.running:
            return
        if self._restart_pending:
            self._restart_pending = False
            self.start_camera()
            return
        if self._wanted:
            self._wanted = False
            message = self.runner.error
            if message:
                hint = self.t("error.output") if self.runner.error_kind == "output" else ""
                self._messagebox.showerror(
                    self.t("error.title"), f"{message}\n\n{hint}".strip(), parent=self.root
                )
            self._draw_idle()
        elif self._photo is not None:
            self._draw_idle()  # the session ended: replace the last picture with the idle card

    def _refresh_status(self) -> None:
        running = self.runner.running
        covered = bool(self.runner.state().get("privacy")) if running else False
        live = running and self.runner.has_frame

        if running and not self._wanted:
            self.power.configure(text=self.t("stopping"), style="Stop.TButton", state="disabled")
        elif running or self._wanted:
            starting = not live
            self.power.configure(
                text=self.t("starting") if starting else self.t("stop"), style="Stop.TButton", state="normal"
            )
        else:
            self.power.configure(text=self.t("start"), style="Primary.TButton", state="normal")

        if not running:
            state, colour = ("state.starting" if self._wanted else "state.off"), SOFT
        elif not live:
            state, colour = "state.starting", SOFT
        elif covered:
            state, colour = "state.covered", SOFT
        else:
            state, colour = "state.live", TALLY
        self.state_label.configure(text=self.t(state))
        self.dot.itemconfigure(self.dot_item, fill=colour)

        status = self.runner.status()
        fps = float(status.get("fps", 0.0)) if status else 0.0
        resolution = str(status.get("resolution", "")) if status else ""
        self.fps_label.configure(text=f"{resolution}   {self.t('fps', fps=fps)}" if live else "")

        self.privacy_button.configure(text=self.t("privacy.open" if covered else "privacy.close"))
        controls = "normal" if live else "disabled"
        for button in (self.privacy_button, self.snapshot_button, *self.reaction_buttons):
            button.configure(state=controls)
        self._update_image_label()
        self.bg_buttons["replace"].configure(state="normal")

    # ------------------------------------------------------------------ #
    # closing & tray hide
    # ------------------------------------------------------------------ #
    def _on_delete_window(self) -> None:
        if self.prefs.close_to_tray and self._tray.active:
            self.hide_window()
            return
        self.close()

    def _finalize_destroy(self) -> None:
        if self._destroyed:
            return
        self._destroyed = True
        with contextlib.suppress(self._tk.TclError):
            self.root.destroy()

    @staticmethod
    def _stop_service(service: Any) -> None:
        """Stop a hotkey/tray service (runs on its own daemon thread)."""
        with contextlib.suppress(Exception):
            service.stop()

    def close(self, timeout: float = 4.0) -> None:
        """Close the app immediately without blocking the UI thread on session teardown."""
        if self._closing:
            return
        self._closing = True
        self._save_prefs()
        self._wanted = False
        self._restart_pending = False
        for job in (self._preview_job, self._status_job, self._toast_job):
            if job is not None:
                with contextlib.suppress(self._tk.TclError):
                    self.root.after_cancel(job)
        self._preview_job = self._status_job = self._toast_job = None
        # Arm the destroy watchdog first: nothing below may be able to keep the window alive.
        with contextlib.suppress(self._tk.TclError):
            self.root.after(int((timeout + 0.5) * 1000), self._finalize_destroy)
        with contextlib.suppress(self._tk.TclError):
            self.root.withdraw()
        # pynput/pystray teardown can block on OS backends; never do it on the Tk thread.
        for service in (self._hotkeys, self._tray):
            threading.Thread(
                target=self._stop_service, args=(service,), name="mirrorlab-stop-service", daemon=True
            ).start()
        _shutdown_async(
            self.runner,
            timeout=timeout,
            on_done=lambda: self._dispatch(self._finalize_destroy),
        )


def main(argv: Optional[List[str]] = None) -> int:
    """Open the window. Returns a process exit code."""
    import argparse

    parser = argparse.ArgumentParser(prog="mirrorlab-studio", description="The MirrorLab Studio window.")
    parser.add_argument("--source", help="use a video or image file instead of a camera (for demos)")
    parser.add_argument("--synthetic", action="store_true", help="use the built-in test pattern")
    parser.add_argument(
        "--output", choices=("vcam", "native", "none"), help="start with this output selected"
    )
    parser.add_argument("--geometry", metavar="WxH", help="open the window at this size (for screenshots)")
    parser.add_argument(
        "--autostart", action="store_true", help="turn the camera on as soon as the window opens"
    )
    parser.add_argument("--ready-file", metavar="PATH", help="write this file when the first frame is shown")
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])

    try:
        tk_mod, _, _, _ = _load_tk()
    except ImportError as exc:  # no tkinter on this Python
        from .strings import STRINGS

        language = detect_language()
        print(f"{STRINGS[language]['error.tk']}\n({exc})", file=sys.stderr)
        return 1

    if sys.stdout is None:  # a windowed PyInstaller build has no console streams
        sys.stdout = open("/dev/null" if sys.platform != "win32" else "NUL", "w")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = sys.stdout
    root = tk_mod.Tk()
    prefs = DesktopPrefs.load()
    if args.output:
        prefs.output = args.output
    window = MirrorLabWindow(
        root,
        prefs=prefs,
        source=args.source,
        synthetic=args.synthetic,
        ready_file=Path(args.ready_file) if args.ready_file else None,
    )
    if args.geometry:
        root.geometry(args.geometry)
    if args.autostart:
        root.after(300, window.start_camera)
    root.mainloop()
    return 0
