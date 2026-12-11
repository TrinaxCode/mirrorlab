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
from ..studio.settings import MAX_COVER_TEXT, StudioSettings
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
from .ui_helpers import (
    COVER_TEXT_DEBOUNCE_MS,
    GESTURE_BAR_WIDTH,
    SWITCH_SIZE,
    THUMBNAIL_SIZE,
    TILE_SIZE,
    build_gesture_chip,
    format_cover_counter,
    format_image_name,
    load_thumbnail_ppm,
    resolve_cover_text_pref,
    should_fall_back_to_preview,
    switch_geometry,
    tile_palette,
    truncate_cover_input,
)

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
BUTTON_BG = "#252b31"
BUTTON_ACTIVE = "#303840"
DISABLED_BG = "#181c20"
DISABLED_INK = "#5d666d"
LINE = "#2a3036"
INK = "#e8ebe6"
SOFT = "#8e979e"
TALLY = "#ff5b38"
ON_TALLY = "#0f1214"
SIGNAL = "#86efc0"

PREVIEW_INTERVAL_MS = 33
STATUS_INTERVAL_MS = 150
PANEL_WIDTH = 408
BACKGROUNDS = ("off", "blur", "replace", "green", "black")
REACTIONS = ("thumbs_up", "love", "ok", "star")
REACTION_ICONS = {"thumbs_up": "\U0001f44d", "love": "\u2764", "ok": "\U0001f44c", "star": "\u2b50"}
TAB_KEYS = ("look", "privacy", "output")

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
        #: Set after a virtual-camera failure: run preview-only until the user changes the output.
        self._output_fallback = False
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
        self._cover_text_job: Optional[str] = None
        self._updating_cover_text = False
        self._last_applied_cover_text: Optional[str] = None
        self._thumb_path = ""
        self._thumb_photo: Optional[Any] = None
        self._gesture_chip_visible = False
        self._probing_devices = False

        tk_mod = self._tk
        self.preset_var = tk_mod.StringVar()
        self.bg_var = tk_mod.StringVar(value=self.prefs.background)
        self.frame_var = tk_mod.BooleanVar(value=self.prefs.auto_frame)
        self.light_var = tk_mod.BooleanVar(value=self.prefs.studio_light)
        self.gesture_var = tk_mod.BooleanVar(value=self.prefs.gesture_control)
        self.cover_text_var = tk_mod.StringVar(value=self.prefs.cover_text or self.t("privacy.away"))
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
        self.cover_text_var.trace_add("write", self._on_cover_text_write)
        self._update_cover_text_ui(self.cover_text_var.get())
        self._refresh_thumbnail(self.prefs.background_image, force=True)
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
        if not self.prefs.cover_text:
            default = self.t("privacy.away")
            self._updating_cover_text = True
            try:
                self.cover_text_var.set(default)
            finally:
                self._updating_cover_text = False
            if self.runner.running:
                result = self.runner.apply(f"text:{default}")
                if result.ok:
                    self._last_applied_cover_text = default
        self._update_cover_text_ui(self.cover_text_var.get())
        self._configure_preset_choices(notify_error=False)
        self._configure_camera_choices()
        self._configure_output_device_choices()
        self._update_vcam_label()
        self._update_image_label()
        self._refresh_health(force=True)
        self._refresh_status()
        self._tray.refresh_menu()

    # ------------------------------------------------------------------ #
    # construction
    # ------------------------------------------------------------------ #
    def _configure_root(self) -> None:
        self.root.title(self.t("app.title"))
        self.root.configure(background=BG)
        self.root.minsize(1020, 700)
        self.root.geometry("1240x780")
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
        style.configure("Tab.TFrame", background=PANEL)
        style.configure("Card.TFrame", background=RAISED)
        style.configure("PreviewCard.TFrame", background=BG)
        style.configure("Screen.TFrame", background=BG)
        style.configure("Health.TFrame", background=RAISED)

        style.configure("TLabel", background=PANEL, foreground=INK)
        style.configure("Soft.TLabel", background=PANEL, foreground=SOFT)
        style.configure(
            "Section.TLabel", background=PANEL, foreground=SOFT, font=("TkDefaultFont", 9, "bold")
        )
        style.configure("Card.TLabel", background=RAISED, foreground=INK)
        style.configure(
            "RowTitle.TLabel", background=RAISED, foreground=INK, font=("TkDefaultFont", 10, "bold")
        )
        style.configure("RowHint.TLabel", background=RAISED, foreground=SOFT, font=("TkDefaultFont", 9))
        style.configure("Pill.TLabel", background=RAISED, foreground=INK, font=("TkDefaultFont", 10, "bold"))
        style.configure("Hint.TLabel", background=RAISED, foreground=SOFT, font=("TkDefaultFont", 9))
        style.configure("CardSoft.TLabel", background=RAISED, foreground=SOFT)
        style.configure(
            "CardSection.TLabel", background=RAISED, foreground=SOFT, font=("TkDefaultFont", 9, "bold")
        )
        style.configure(
            "CardLink.TLabel", background=RAISED, foreground=TALLY, font=("TkDefaultFont", 9, "underline")
        )
        style.configure("Counter.TLabel", background=RAISED, foreground=SOFT, font=("TkDefaultFont", 9))
        style.configure("Chip.TLabel", background=RAISED, foreground=INK, font=("TkDefaultFont", 9, "bold"))
        style.configure(
            "PreviewText.TLabel", background=BG, foreground=INK, font=("TkDefaultFont", 10, "bold")
        )
        style.configure("PreviewMeta.TLabel", background=BG, foreground=SOFT, font=("TkDefaultFont", 8))
        style.configure("Title.TLabel", background=PANEL, foreground=INK, font=("TkDefaultFont", 18, "bold"))
        style.configure("Screen.TLabel", background=BG, foreground=INK)
        style.configure("ScreenSoft.TLabel", background=BG, foreground=SOFT)
        style.configure("Health.TLabel", background=RAISED, foreground=INK, font=("TkDefaultFont", 9))
        style.configure(
            "HealthLink.TLabel", background=RAISED, foreground=TALLY, font=("TkDefaultFont", 9, "underline")
        )
        style.configure(
            "Link.TLabel", background=PANEL, foreground=SOFT, font=("TkDefaultFont", 9, "underline")
        )
        style.configure("Tray.TCheckbutton", background=RAISED, foreground=INK, font=("TkDefaultFont", 9))
        style.map(
            "Tray.TCheckbutton",
            background=[("active", RAISED), ("disabled", RAISED)],
            foreground=[("disabled", DISABLED_INK), ("active", INK)],
        )

        style.configure("TabTrack.TFrame", background=BG)
        style.configure(
            "Tab.Toolbutton",
            background=BG,
            foreground=SOFT,
            font=("TkDefaultFont", 10, "bold"),
            padding=(8, 9),
            anchor="center",
            relief="flat",
        )
        style.map(
            "Tab.Toolbutton",
            background=[("selected", BUTTON_ACTIVE), ("active", BUTTON_BG)],
            foreground=[("selected", INK), ("active", INK)],
        )

        style.configure(
            "Primary.TButton",
            background=TALLY,
            foreground=ON_TALLY,
            font=("TkDefaultFont", 11, "bold"),
            padding=(14, 11),
            relief="flat",
        )
        style.map(
            "Primary.TButton",
            background=[("disabled", LINE), ("active", "#ff7455")],
            foreground=[("disabled", DISABLED_INK)],
        )
        style.configure(
            "Stop.TButton",
            background=PANEL,
            foreground=INK,
            font=("TkDefaultFont", 11, "bold"),
            padding=(14, 10),
            relief="solid",
            borderwidth=1,
            bordercolor=BUTTON_ACTIVE,
            lightcolor=PANEL,
            darkcolor=PANEL,
        )
        style.map(
            "Stop.TButton",
            background=[("disabled", PANEL), ("active", BUTTON_BG)],
            foreground=[("disabled", DISABLED_INK)],
            bordercolor=[("disabled", LINE), ("active", SOFT)],
        )
        style.configure(
            "Shutter.TButton",
            background=BUTTON_BG,
            foreground=INK,
            font=("TkDefaultFont", 11, "bold"),
            padding=(14, 12),
            relief="flat",
        )
        style.map(
            "Shutter.TButton",
            background=[("disabled", DISABLED_BG), ("active", BUTTON_ACTIVE)],
            foreground=[("disabled", DISABLED_INK)],
        )
        style.configure(
            "Reaction.TButton",
            background=BUTTON_BG,
            foreground=INK,
            font=("TkDefaultFont", 9),
            padding=(4, 8),
            relief="flat",
            anchor="center",
        )
        style.map(
            "Reaction.TButton",
            background=[("disabled", DISABLED_BG), ("active", BUTTON_ACTIVE)],
            foreground=[("disabled", DISABLED_INK)],
        )
        style.configure("Quiet.TButton", background=BUTTON_BG, foreground=INK, padding=(12, 8), relief="flat")
        style.map(
            "Quiet.TButton",
            background=[("disabled", DISABLED_BG), ("active", BUTTON_ACTIVE)],
            foreground=[("disabled", DISABLED_INK)],
        )
        style.configure(
            "CardQuiet.TButton", background=BUTTON_BG, foreground=INK, padding=(12, 8), relief="flat"
        )
        style.map(
            "CardQuiet.TButton",
            background=[("disabled", DISABLED_BG), ("active", BUTTON_ACTIVE)],
            foreground=[("disabled", DISABLED_INK)],
        )

        style.configure(
            "Seg.Toolbutton",
            background=BG,
            foreground=INK,
            padding=(8, 8),
            anchor="center",
            relief="flat",
        )
        style.map(
            "Seg.Toolbutton",
            background=[("selected", TALLY), ("disabled", DISABLED_BG), ("active", BUTTON_ACTIVE)],
            foreground=[("selected", ON_TALLY), ("disabled", DISABLED_INK)],
        )
        style.configure(
            "Card.TEntry",
            fieldbackground=BG,
            foreground=INK,
            insertcolor=INK,
            bordercolor=LINE,
            lightcolor=BG,
            darkcolor=BG,
            padding=(10, 8),
        )
        style.map(
            "Card.TEntry",
            fieldbackground=[("disabled", DISABLED_BG)],
            foreground=[("disabled", DISABLED_INK)],
            bordercolor=[("focus", TALLY)],
        )
        style.configure(
            "TCombobox",
            fieldbackground=BG,
            background=BG,
            foreground=INK,
            arrowcolor=INK,
            bordercolor=LINE,
            lightcolor=BG,
            darkcolor=BG,
            padding=(8, 6),
        )
        style.map(
            "TCombobox",
            fieldbackground=[("disabled", DISABLED_BG), ("readonly", BG)],
            foreground=[("disabled", DISABLED_INK), ("readonly", INK)],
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

        # -- left: the picture + status + hand chip + health ------------- #
        stage = ttk_mod.Frame(self.root, style="Screen.TFrame", padding=(18, 18, 12, 14))
        stage.grid(row=0, column=0, sticky="nsew")
        stage.columnconfigure(0, weight=1)
        stage.rowconfigure(0, weight=1)

        frame = tk_mod.Frame(stage, background=PANEL, highlightbackground=LINE, highlightthickness=1, bd=0)
        frame.grid(row=0, column=0, sticky="nsew")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        self.canvas = tk_mod.Canvas(frame, background=PANEL, highlightthickness=0, bd=0)
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
        self.canvas.bind("<Configure>", lambda _event: self._draw_idle())

        bar = ttk_mod.Frame(stage, style="Screen.TFrame", padding=(0, 12, 0, 0))
        bar.grid(row=1, column=0, sticky="ew")
        bar.columnconfigure(2, weight=1)
        bar.rowconfigure(0, minsize=30)

        pill = tk_mod.Frame(bar, background=RAISED, highlightbackground=LINE, highlightthickness=1, bd=0)
        pill.grid(row=0, column=0, sticky="w", padx=(0, 12))
        pill_inner = ttk_mod.Frame(pill, style="Card.TFrame", padding=(10, 4))
        pill_inner.pack(fill="both", expand=True)
        self.dot = tk_mod.Canvas(pill_inner, width=10, height=10, background=RAISED, highlightthickness=0)
        self.dot.grid(row=0, column=0, padx=(0, 8))
        self.dot_item = self.dot.create_oval(0, 0, 10, 10, fill=SOFT, outline="")
        self.state_label = ttk_mod.Label(pill_inner, style="Pill.TLabel")
        self.state_label.grid(row=0, column=1, sticky="w")

        self.gesture_chip_frame = tk_mod.Frame(
            bar, background=RAISED, highlightbackground=LINE, highlightthickness=1, bd=0
        )
        self.gesture_chip_frame.grid(row=0, column=1, sticky="w", padx=(0, 12))
        chip_inner = ttk_mod.Frame(self.gesture_chip_frame, style="Card.TFrame", padding=(10, 4))
        chip_inner.pack(fill="both", expand=True)
        self.gesture_chip_label = ttk_mod.Label(chip_inner, style="Chip.TLabel")
        self.gesture_chip_label.grid(row=0, column=0, sticky="w")
        self.gesture_progress_canvas = tk_mod.Canvas(
            chip_inner, width=GESTURE_BAR_WIDTH, height=6, background=BG, highlightthickness=0, bd=0
        )
        self.gesture_progress_canvas.grid(row=0, column=1, sticky="w", padx=(8, 0))
        self.gesture_progress_bar = self.gesture_progress_canvas.create_rectangle(
            0, 0, 0, 6, fill=TALLY, outline=""
        )
        self.gesture_chip_frame.grid_remove()

        self.fps_label = ttk_mod.Label(bar, style="ScreenSoft.TLabel", font=("TkDefaultFont", 9))
        self.fps_label.grid(row=0, column=3, sticky="e")

        self.health_frame = ttk_mod.Frame(stage, style="Screen.TFrame")
        self.health_frame.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.health_frame.columnconfigure(0, weight=1)
        self.health_frame.grid_remove()

        self.toast = ttk_mod.Label(stage, style="ScreenSoft.TLabel", anchor="w")
        self.toast.grid(row=3, column=0, sticky="ew", pady=(4, 0))

        # -- right: header + power + segmented tabs + footer ------------- #
        panel = ttk_mod.Frame(self.root, padding=(20, 18, 20, 14), width=PANEL_WIDTH)
        panel.grid(row=0, column=1, sticky="ns")
        panel.grid_propagate(False)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(3, weight=1)

        head = ttk_mod.Frame(panel)
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(1, weight=1)
        self.logo = tk_mod.Canvas(head, width=34, height=34, background=PANEL, highlightthickness=0)
        self.logo.grid(row=0, column=0, rowspan=2, padx=(0, 12))
        self._draw_logo()
        ttk_mod.Label(head, text="MirrorLab", style="Title.TLabel").grid(row=0, column=1, sticky="w")
        self.tagline = ttk_mod.Label(
            head, style="Soft.TLabel", font=("TkDefaultFont", 9), wraplength=PANEL_WIDTH - 100
        )
        self.tagline.grid(row=1, column=1, sticky="w")
        self._bind_text(self.tagline, "app.tagline")

        self.power = ttk_mod.Button(panel, style="Primary.TButton", command=self.toggle_camera)
        self.power.grid(row=1, column=0, sticky="ew", pady=(16, 14))

        track = ttk_mod.Frame(panel, style="TabTrack.TFrame", padding=3)
        track.grid(row=2, column=0, sticky="ew", pady=(0, 14))
        self.tab_var = tk_mod.StringVar(value=TAB_KEYS[0])
        for column, key in enumerate(TAB_KEYS):
            track.columnconfigure(column, weight=1, uniform="tab")
            tab_button = ttk_mod.Radiobutton(
                track,
                style="Tab.Toolbutton",
                variable=self.tab_var,
                value=key,
                command=partial(self.select_tab, key),
            )
            tab_button.grid(row=0, column=column, sticky="ew", padx=(0 if column == 0 else 3, 0))
            self._bind_text(tab_button, f"tab.{key}")

        self.tab_look = ttk_mod.Frame(panel, style="Tab.TFrame")
        self.tab_privacy = ttk_mod.Frame(panel, style="Tab.TFrame")
        self.tab_output = ttk_mod.Frame(panel, style="Tab.TFrame")
        self._tab_frames = {"look": self.tab_look, "privacy": self.tab_privacy, "output": self.tab_output}
        for tab in self._tab_frames.values():
            tab.grid(row=3, column=0, sticky="nsew")
            tab.columnconfigure(0, weight=1)

        self._build_look_tab(self.tab_look)
        self._build_privacy_tab(self.tab_privacy)
        self._build_output_tab(self.tab_output)
        self.select_tab(TAB_KEYS[0])

        foot = ttk_mod.Frame(panel)
        foot.grid(row=4, column=0, sticky="ew", pady=(12, 0))
        foot.columnconfigure(0, weight=1)
        created = ttk_mod.Label(foot, style="Link.TLabel", cursor="hand2")
        created.grid(row=0, column=0, sticky="w")
        created.bind("<Button-1>", lambda _event: webbrowser.open(AUTHOR_URL))
        self._bind_text(created, "footer.created")
        about = ttk_mod.Label(foot, style="Link.TLabel", cursor="hand2")
        about.grid(row=0, column=1, sticky="e", padx=(0, 12))
        about.bind("<Button-1>", lambda _event: self.show_about())
        self._bind_text(about, "about")
        self.lang_button = ttk_mod.Label(foot, style="Link.TLabel", cursor="hand2")
        self.lang_button.grid(row=0, column=2, sticky="e")
        self.lang_button.bind("<Button-1>", lambda _event: self.toggle_language())
        shortcuts = ttk_mod.Label(foot, style="Soft.TLabel", font=("TkDefaultFont", 9))
        shortcuts.grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self._bind_text(shortcuts, "shortcuts")

    def select_tab(self, key: str) -> None:
        """Show one of the control tabs: ``"look"``, ``"privacy"`` or ``"output"``."""
        if key not in self._tab_frames:
            return
        for name, frame in self._tab_frames.items():
            if name == key:
                frame.grid()
            else:
                frame.grid_remove()
        self.tab_var.set(key)

    def _card(self, parent: "ttk.Frame", row: int, title_key: str, *, pady: Tuple[int, int] = (0, 12)) -> Any:
        """Create a RAISED card with a hairline border and a small-caps section title."""
        outer = self._tk.Frame(
            parent, background=RAISED, highlightbackground=LINE, highlightthickness=1, bd=0
        )
        outer.grid(row=row, column=0, sticky="ew", pady=pady)
        outer.columnconfigure(0, weight=1)
        inner = self._ttk.Frame(outer, style="Card.TFrame", padding=(16, 14))
        inner.grid(row=0, column=0, sticky="ew")
        inner.columnconfigure(0, weight=1)
        header = self._ttk.Label(inner, style="CardSection.TLabel")
        header.grid(row=0, column=0, sticky="w", pady=(0, 10))
        self._texts.append((lambda text, w=header: w.configure(text=text.upper()), title_key, {}))
        header.configure(text=self.t(title_key).upper())
        return outer, inner

    # -- small drawn widgets ------------------------------------------- #
    def _build_switch(self, parent: Any, variable: Any, command: Callable[[], None]) -> Any:
        """A pill switch bound to a ``BooleanVar``: TALLY when on, LINE when off."""
        width, height = SWITCH_SIZE
        canvas = self._tk.Canvas(
            parent, width=width, height=height, background=RAISED, highlightthickness=0, bd=0, cursor="hand2"
        )

        def draw(*_args: object) -> None:
            on = bool(variable.get())
            knob_x = switch_geometry(on, width, height)
            canvas.delete("all")
            colour = TALLY if on else LINE
            radius = height / 2
            canvas.create_oval(0, 0, height, height, fill=colour, outline="")
            canvas.create_oval(width - height, 0, width, height, fill=colour, outline="")
            canvas.create_rectangle(radius, 0, width - radius, height, fill=colour, outline="")
            canvas.create_oval(
                knob_x - radius + 3,
                3,
                knob_x + radius - 3,
                height - 3,
                fill=INK,
                outline="",
            )

        def toggle(_event: object = None) -> None:
            variable.set(not variable.get())
            command()

        variable.trace_add("write", draw)
        canvas.bind("<Button-1>", toggle)
        draw()
        return canvas

    def _background_tile(self, parent: Any, mode: str) -> Any:
        """One background choice: a drawn mini preview with its name underneath."""
        width, height = TILE_SIZE
        tile = self._ttk.Frame(parent, style="Card.TFrame")
        canvas = self._tk.Canvas(
            tile,
            width=width,
            height=height,
            background=RAISED,
            highlightthickness=2,
            highlightbackground=LINE,
            bd=0,
            cursor="hand2",
        )
        canvas.grid(row=0, column=0)
        caption = self._ttk.Label(tile, style="RowHint.TLabel", cursor="hand2", anchor="center")
        caption.grid(row=1, column=0, pady=(5, 0))
        self._bind_text(caption, f"bg.{mode}")
        for widget in (canvas, caption):
            widget.bind("<Button-1>", partial(self._on_tile_click, mode))
        self.bg_buttons[mode] = canvas
        self._tile_captions[mode] = caption
        return tile

    def _on_tile_click(self, mode: str, _event: object = None) -> None:
        self.bg_var.set(mode)
        self._on_background_change()

    def _draw_tile(self, mode: str) -> None:
        canvas = self.bg_buttons[mode]
        width, height = TILE_SIZE
        pal = tile_palette(mode)
        canvas.delete("all")
        self._tile_photos.pop(mode, None)
        canvas.create_rectangle(0, 0, width + 4, height + 4, fill=pal.background, outline="")
        cx = width / 2 + 2
        if mode == "blur":
            canvas.create_oval(2, 2, 30, 28, fill="#42505b", outline="")
            canvas.create_oval(34, 0, 62, 22, fill="#566673", outline="")
            canvas.create_oval(40, 24, 68, 48, fill="#3a4852", outline="")
        if mode == "replace":
            self._draw_image_tile(canvas, width, height)
            return
        # a person silhouette: head + shoulders
        canvas.create_oval(cx - 7, height * 0.22, cx + 7, height * 0.22 + 14, fill=pal.figure, outline="")
        canvas.create_oval(cx - 17, height * 0.62, cx + 17, height + 18, fill=pal.figure, outline="")

    def _draw_image_tile(self, canvas: Any, width: int, height: int) -> None:
        loaded = (
            load_thumbnail_ppm(self.prefs.background_image, width, height)
            if self.prefs.background_image
            else None
        )
        if loaded is not None:
            try:
                photo = self._tk.PhotoImage(data=loaded[0], format="PPM")
            except self._tk.TclError:
                photo = None
            if photo is not None:
                self._tile_photos["replace"] = photo
                canvas.create_image(2, 2, image=photo, anchor="nw")
                return
        pal = tile_palette("replace")
        canvas.create_polygon(6, height - 4, 22, height * 0.45, 34, height - 4, fill=pal.figure, outline="")
        canvas.create_polygon(26, height - 4, 40, height * 0.58, 56, height - 4, fill="#6a767f", outline="")
        canvas.create_oval(42, 8, 52, 18, fill=SOFT, outline="")

    def _refresh_tiles(self, *_args: object) -> None:
        current = self.bg_var.get()
        for mode, canvas in self.bg_buttons.items():
            selected = mode == current
            canvas.configure(highlightbackground=TALLY if selected else LINE)
            caption = self._tile_captions.get(mode)
            if caption is not None:
                caption.configure(style="RowTitle.TLabel" if selected else "RowHint.TLabel")

    def _build_look_tab(self, parent: "ttk.Frame") -> None:
        tk_mod, ttk_mod = self._tk, self._ttk

        _, preset_card = self._card(parent, 0, "section.preset")
        self.preset_box = ttk_mod.Combobox(preset_card, textvariable=self.preset_var, state="readonly")
        self.preset_box.grid(row=1, column=0, sticky="ew")
        self.preset_box.bind("<<ComboboxSelected>>", self._on_preset_change)

        _, bg_card = self._card(parent, 1, "section.background")
        modes = ttk_mod.Frame(bg_card, style="Card.TFrame")
        modes.grid(row=1, column=0, sticky="ew")
        self.bg_buttons: Dict[str, Any] = {}
        self._tile_captions: Dict[str, Any] = {}
        self._tile_photos: Dict[str, Any] = {}
        for column, mode in enumerate(BACKGROUNDS):
            modes.columnconfigure(column, weight=1, uniform="bg")
            self._background_tile(modes, mode).grid(row=0, column=column)
        for mode in BACKGROUNDS:
            self._draw_tile(mode)
        self.bg_var.trace_add("write", self._refresh_tiles)
        self._refresh_tiles()

        img_row = ttk_mod.Frame(bg_card, style="Card.TFrame")
        img_row.grid(row=2, column=0, sticky="ew", pady=(14, 0))
        img_row.columnconfigure(1, weight=1)
        self.image_thumb_canvas = tk_mod.Canvas(
            img_row,
            width=THUMBNAIL_SIZE[0],
            height=THUMBNAIL_SIZE[1],
            background=BG,
            highlightbackground=LINE,
            highlightthickness=1,
            bd=0,
            cursor="hand2",
        )
        self.image_thumb_canvas.grid(row=0, column=0, rowspan=2, sticky="w")
        self.image_thumb_canvas.bind("<Button-1>", lambda _event: self.pick_image())

        self.image_label = ttk_mod.Label(img_row, style="CardSoft.TLabel", cursor="hand2")
        self.image_label.grid(row=0, column=1, sticky="sw", padx=(12, 0))
        self.image_label.bind("<Button-1>", lambda _event: self.pick_image())

        img_actions = ttk_mod.Frame(img_row, style="Card.TFrame")
        img_actions.grid(row=1, column=1, sticky="ew", padx=(12, 0), pady=(6, 0))
        img_actions.columnconfigure(0, weight=1)
        img_actions.columnconfigure(1, weight=1)
        self.image_pick_button = ttk_mod.Button(
            img_actions, style="CardQuiet.TButton", command=self.pick_image
        )
        self.image_pick_button.grid(row=0, column=0, sticky="ew")
        self._bind_text(self.image_pick_button, "bg.pick")
        self.image_remove_button = ttk_mod.Button(
            img_actions, style="CardQuiet.TButton", command=self.clear_image
        )
        self.image_remove_button.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        self._bind_text(self.image_remove_button, "bg.remove")

        _, enh_card = self._card(parent, 2, "section.enhance", pady=(0, 0))
        toggles = ttk_mod.Frame(enh_card, style="Card.TFrame")
        toggles.grid(row=1, column=0, sticky="ew")
        toggles.columnconfigure(0, weight=1)
        for row, (variable, key, handler) in enumerate(
            (
                (self.frame_var, "enhance.frame", self._on_frame_change),
                (self.light_var, "enhance.light", self._on_light_change),
                (self.gesture_var, "enhance.gestures", self._on_gesture_change),
            )
        ):
            line = ttk_mod.Frame(toggles, style="Card.TFrame")
            line.grid(row=row, column=0, sticky="ew", pady=(0 if row == 0 else 12, 0))
            line.columnconfigure(0, weight=1)
            title = ttk_mod.Label(line, style="RowTitle.TLabel", cursor="hand2")
            title.grid(row=0, column=0, sticky="w")
            self._bind_text(title, key)
            hint = ttk_mod.Label(line, style="RowHint.TLabel", cursor="hand2")
            hint.grid(row=1, column=0, sticky="w")
            self._bind_text(hint, f"{key}.desc")
            switch = self._build_switch(line, variable, handler)
            switch.grid(row=0, column=1, rowspan=2, sticky="e")
            for widget in (title, hint):
                widget.bind("<Button-1>", partial(self._on_switch_label_click, variable, handler))

    @staticmethod
    def _on_switch_label_click(variable: Any, handler: Callable[[], None], _event: object = None) -> None:
        variable.set(not variable.get())
        handler()

    def _build_privacy_tab(self, parent: "ttk.Frame") -> None:
        tk_mod, ttk_mod = self._tk, self._ttk

        _, priv_card = self._card(parent, 0, "section.privacy")
        text_head = ttk_mod.Frame(priv_card, style="Card.TFrame")
        text_head.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        text_head.columnconfigure(0, weight=1)
        cover_label = ttk_mod.Label(text_head, style="RowTitle.TLabel")
        cover_label.grid(row=0, column=0, sticky="w")
        self._bind_text(cover_label, "privacy.text.label")
        self.cover_text_counter = ttk_mod.Label(text_head, style="Counter.TLabel")
        self.cover_text_counter.grid(row=0, column=1, sticky="e")

        text_row = ttk_mod.Frame(priv_card, style="Card.TFrame")
        text_row.grid(row=2, column=0, sticky="ew")
        text_row.columnconfigure(0, weight=1)
        self.cover_text_entry = ttk_mod.Entry(
            text_row, style="Card.TEntry", textvariable=self.cover_text_var, font=("TkDefaultFont", 12)
        )
        self.cover_text_entry.grid(row=0, column=0, sticky="ew")
        self.cover_text_entry.bind("<Return>", self._on_cover_text_commit_event)
        self.cover_text_entry.bind("<FocusOut>", self._on_cover_text_commit_event)
        self.cover_text_reset = ttk_mod.Button(
            text_row, style="CardQuiet.TButton", command=self.reset_cover_text
        )
        self.cover_text_reset.grid(row=0, column=1, padx=(8, 0))
        self._bind_text(self.cover_text_reset, "privacy.text.reset")

        swatch_outer = tk_mod.Frame(
            priv_card, background=BG, highlightbackground=LINE, highlightthickness=1, bd=0
        )
        swatch_outer.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        swatch = ttk_mod.Frame(swatch_outer, style="PreviewCard.TFrame", padding=(12, 10))
        swatch.pack(fill="x", expand=True)
        swatch.columnconfigure(0, weight=1)
        swatch.rowconfigure(1, minsize=44)
        swatch_meta = ttk_mod.Label(swatch, style="PreviewMeta.TLabel", font=("TkDefaultFont", 9))
        swatch_meta.grid(row=0, column=0, sticky="w")
        self._bind_text(swatch_meta, "privacy.text.preview")
        self.cover_preview_label = ttk_mod.Label(
            swatch,
            style="PreviewText.TLabel",
            anchor="center",
            justify="center",
            font=("TkDefaultFont", 13, "bold"),
            wraplength=PANEL_WIDTH - 110,
        )
        self.cover_preview_label.grid(row=1, column=0, sticky="nsew", pady=(2, 0))

        self.privacy_button = ttk_mod.Button(priv_card, style="Shutter.TButton", command=self.toggle_privacy)
        self.privacy_button.grid(row=4, column=0, sticky="ew", pady=(14, 0))

        hint = ttk_mod.Label(
            priv_card, style="Hint.TLabel", wraplength=PANEL_WIDTH - 40 - 34 - 4, justify="left"
        )
        hint.grid(row=5, column=0, sticky="w", pady=(10, 0))
        self._bind_text(hint, "privacy.hint")

        _, react_card = self._card(parent, 1, "section.reactions", pady=(0, 0))
        reactions = ttk_mod.Frame(react_card, style="Card.TFrame")
        reactions.grid(row=1, column=0, sticky="ew")
        self.reaction_buttons: List[Any] = []
        for column, name in enumerate(REACTIONS):
            reactions.columnconfigure(column, weight=1, uniform="react")
            reaction = ttk_mod.Button(reactions, style="Reaction.TButton", command=partial(self.react, name))
            reaction.grid(row=0, column=column, sticky="ew", padx=(0 if column == 0 else 6, 0))
            self._texts.append(
                (
                    lambda text, w=reaction, icon=REACTION_ICONS[name]: w.configure(text=f"{icon}\n{text}"),
                    f"react.{name}",
                    {},
                )
            )
            reaction.configure(text=f"{REACTION_ICONS[name]}\n{self.t(f'react.{name}')}")
            self.reaction_buttons.append(reaction)

        self.snapshot_button = ttk_mod.Button(react_card, style="CardQuiet.TButton", command=self.snapshot)
        self.snapshot_button.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        self._bind_text(self.snapshot_button, "snapshot")

    def _build_output_tab(self, parent: "ttk.Frame") -> None:
        ttk_mod = self._ttk

        _, cam_card = self._card(parent, 0, "section.camera")
        cam_row = ttk_mod.Frame(cam_card, style="Card.TFrame")
        cam_row.grid(row=1, column=0, sticky="ew")
        cam_row.columnconfigure(0, weight=1)
        self.camera_box = ttk_mod.Combobox(cam_row, textvariable=self.camera_var, state="readonly")
        self.camera_box.grid(row=0, column=0, sticky="ew")
        self.camera_box.bind("<<ComboboxSelected>>", self._on_camera_change)
        self.refresh_button = ttk_mod.Button(
            cam_row, style="CardQuiet.TButton", width=3, text="↻", command=self.refresh_devices
        )
        self.refresh_button.grid(row=0, column=1, padx=(8, 0))

        _, out_card = self._card(parent, 1, "section.output")
        outputs = ttk_mod.Frame(out_card, style="Card.TFrame")
        outputs.grid(row=1, column=0, sticky="ew")
        for column, (value, key) in enumerate((("vcam", "output.vcam"), ("none", "output.none"))):
            outputs.columnconfigure(column, weight=1, uniform="out")
            radio = ttk_mod.Radiobutton(
                outputs,
                style="Seg.Toolbutton",
                variable=self.output_var,
                value=value,
                command=self._on_output_change,
            )
            radio.grid(row=0, column=column, sticky="ew", padx=(0 if column == 0 else 6, 0))
            self._bind_text(radio, key)

        self.output_device_frame = ttk_mod.Frame(out_card, style="Card.TFrame")
        self.output_device_frame.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        self.output_device_frame.columnconfigure(0, weight=1)
        self.output_device_box = ttk_mod.Combobox(
            self.output_device_frame, textvariable=self.output_device_var, state="readonly"
        )
        self.output_device_box.grid(row=0, column=0, sticky="ew")
        self.output_device_box.bind("<<ComboboxSelected>>", self._on_output_device_change)
        self.output_device_frame.grid_remove()

        status = ttk_mod.Frame(out_card, style="Card.TFrame")
        status.grid(row=3, column=0, sticky="ew", pady=(14, 0))
        status.columnconfigure(1, weight=1)
        self.vcam_dot = self._tk.Canvas(status, width=10, height=10, background=RAISED, highlightthickness=0)
        self.vcam_dot.grid(row=0, column=0, padx=(0, 8))
        self.vcam_dot_item = self.vcam_dot.create_oval(0, 0, 10, 10, fill=SOFT, outline="")
        self.vcam_label = ttk_mod.Label(status, style="Card.TLabel")
        self.vcam_label.grid(row=0, column=1, sticky="w")
        self.vcam_fix = ttk_mod.Label(status, style="CardLink.TLabel", cursor="hand2")
        self.vcam_fix.grid(row=0, column=2, sticky="e")
        self.vcam_fix.bind("<Button-1>", lambda _event: self.show_vcam_help())
        self._bind_text(self.vcam_fix, "vcam.fix")

        self.tray_card, tray_inner = self._card(parent, 2, "section.window", pady=(0, 0))
        self.tray_close_check = ttk_mod.Checkbutton(
            tray_inner,
            style="Tray.TCheckbutton",
            variable=self.close_to_tray_var,
            command=self._on_close_to_tray_change,
        )
        self.tray_close_check.grid(row=1, column=0, sticky="w")
        self._bind_text(self.tray_close_check, "tray.close_to_tray")
        self.tray_close_check.grid_remove()
        self.tray_card.grid_remove()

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
            self.vcam_dot.grid_remove()
            self.vcam_fix.grid_remove()
            return
        self.vcam_dot.grid()
        if status.ready:
            self.vcam_label.configure(text=self.t("vcam.ready"))
            self.vcam_dot.itemconfigure(self.vcam_dot_item, fill=SIGNAL)
            self.vcam_fix.grid_remove()
        else:
            self.vcam_label.configure(text=self.t("vcam.missing"))
            self.vcam_dot.itemconfigure(self.vcam_dot_item, fill=TALLY)
            self.vcam_fix.grid()

    def _update_tray_controls(self) -> None:
        if self._tray.active:
            self.tray_card.grid()
            self.tray_close_check.grid()
        else:
            self.tray_close_check.grid_remove()
            self.tray_card.grid_remove()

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
        if hasattr(self, "cover_text_var"):
            self._commit_cover_text(sync_entry=False)
        self._last_applied_cover_text = None
        self._save_prefs()
        settings = self.build_settings()
        output_choice = "none" if self._output_fallback else self.output_var.get()
        sink_kind, sink_device = resolve_output_sink(output_choice, self.prefs.output_device)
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

    def clear_image(self) -> None:
        """Clear the chosen background image, switch back to blur, and restart if live."""
        if not self.prefs.background_image:
            return
        self.prefs.background_image = ""
        self.bg_var.set("blur")
        self.prefs.background = "blur"
        self._update_image_label()
        self._save_prefs()
        self.restart_if_running()

    def reset_cover_text(self) -> None:
        """Restore the localised default privacy cover text."""
        default = self.t("privacy.away")
        self._cancel_cover_text_job()
        self._updating_cover_text = True
        try:
            self.cover_text_var.set(default)
        finally:
            self._updating_cover_text = False
        self._commit_cover_text(sync_entry=True, force_apply=True)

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
        if image:
            self.image_label.configure(text=format_image_name(image), style="Card.TLabel")
            self.image_remove_button.configure(state="normal")
        else:
            self.image_label.configure(text=self.t("bg.no_image"), style="CardSoft.TLabel")
            self.image_remove_button.configure(state="disabled")
        self._refresh_thumbnail(image)

    def _refresh_thumbnail(self, image_path: str, *, force: bool = False) -> None:
        if not force and image_path == self._thumb_path:
            return
        self._thumb_path = image_path
        self._thumb_photo = None
        if "replace" in getattr(self, "bg_buttons", {}):
            self._draw_tile("replace")
        canvas = self.image_thumb_canvas
        canvas.delete("all")
        thumb_w, thumb_h = THUMBNAIL_SIZE
        loaded = load_thumbnail_ppm(image_path, thumb_w, thumb_h) if image_path else None
        if loaded is not None:
            ppm, _, _ = loaded
            try:
                self._thumb_photo = self._tk.PhotoImage(data=ppm, format="PPM")
                canvas.create_image(thumb_w // 2, thumb_h // 2, image=self._thumb_photo)
                return
            except self._tk.TclError:
                self._thumb_photo = None
        # Minimal empty-state picture icon inside the 16:9 thumbnail box.
        canvas.create_rectangle(18, 12, thumb_w - 18, thumb_h - 12, outline=LINE, width=1)
        canvas.create_polygon(24, thumb_h - 15, 42, 26, 56, thumb_h - 15, fill=LINE, outline="")
        canvas.create_polygon(48, thumb_h - 15, 62, 31, 74, thumb_h - 15, fill=LINE, outline="")
        canvas.create_oval(60, 17, 68, 25, fill=SOFT, outline="")

    def _cancel_cover_text_job(self) -> None:
        job = getattr(self, "_cover_text_job", None)
        if job is not None:
            with contextlib.suppress(self._tk.TclError):
                self.root.after_cancel(job)
            self._cover_text_job = None

    def _update_cover_text_ui(self, raw_text: str) -> None:
        self.cover_text_counter.configure(text=format_cover_counter(raw_text, MAX_COVER_TEXT))
        _, preview = resolve_cover_text_pref(raw_text, self.t("privacy.away"))
        self.cover_preview_label.configure(text=preview)

    def _on_cover_text_write(self, *_args: object) -> None:
        if self._updating_cover_text:
            return
        raw = self.cover_text_var.get()
        clamped = truncate_cover_input(raw, MAX_COVER_TEXT)
        if clamped != raw:
            self._updating_cover_text = True
            try:
                self.cover_text_var.set(clamped)
            finally:
                self._updating_cover_text = False
            raw = clamped
        self._update_cover_text_ui(raw)
        self._schedule_cover_text_commit()

    def _schedule_cover_text_commit(self) -> None:
        self._cancel_cover_text_job()
        if self._closing or self._destroyed:
            return
        self._cover_text_job = self.root.after(COVER_TEXT_DEBOUNCE_MS, self._commit_cover_text)

    def _on_cover_text_commit_event(self, _event: object = None) -> None:
        self._commit_cover_text(sync_entry=True)

    def _commit_cover_text(self, *, sync_entry: bool = False, force_apply: bool = False) -> None:
        self._cancel_cover_text_job()
        raw = self.cover_text_var.get()
        pref_value, live_value = resolve_cover_text_pref(raw, self.t("privacy.away"))
        if sync_entry and raw != live_value:
            self._updating_cover_text = True
            try:
                self.cover_text_var.set(live_value)
            finally:
                self._updating_cover_text = False
        self._update_cover_text_ui(self.cover_text_var.get())
        if pref_value != self.prefs.cover_text:
            self.prefs.cover_text = pref_value
            self._save_prefs()
        if self.runner.running and (force_apply or live_value != self._last_applied_cover_text):
            result = self.runner.apply(f"text:{live_value}")
            if result.ok:
                self._last_applied_cover_text = live_value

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
        self._output_fallback = False
        self.prefs.output = self.output_var.get()
        self._configure_output_device_choices()
        self._update_vcam_label()
        self._save_prefs()
        self.restart_if_running()

    def _on_output_device_change(self, _event: object = None) -> None:
        index = self.output_device_box.current()
        if 0 <= index < len(self._output_options):
            self._output_fallback = False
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
            if should_fall_back_to_preview(
                self.runner.error_kind, self.output_var.get(), self._output_fallback
            ):
                self._output_fallback = True
                self.start_camera()
                self.show_toast(self.t("output.fallback"), seconds=12.0)
                return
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

        chip = build_gesture_chip(status, live=live, lang=self.lang)
        if chip.visible:
            self.gesture_chip_label.configure(text=chip.text)
            fill_w = round(GESTURE_BAR_WIDTH * chip.progress)
            bar_colour = SIGNAL if chip.progress >= 0.99 else TALLY
            self.gesture_progress_canvas.coords(self.gesture_progress_bar, 0, 0, fill_w, 6)
            self.gesture_progress_canvas.itemconfigure(self.gesture_progress_bar, fill=bar_colour)
            if not self._gesture_chip_visible:
                self.gesture_chip_frame.grid()
                self._gesture_chip_visible = True
        elif self._gesture_chip_visible:
            self.gesture_chip_frame.grid_remove()
            self._gesture_chip_visible = False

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
        if hasattr(self, "cover_text_var") and hasattr(self, "prefs"):
            self.prefs.cover_text = resolve_cover_text_pref(
                self.cover_text_var.get(), self.t("privacy.away")
            )[0]
        self._save_prefs()
        self._wanted = False
        self._restart_pending = False
        for job in (
            self._preview_job,
            self._status_job,
            self._toast_job,
            getattr(self, "_cover_text_job", None),
        ):
            if job is not None:
                with contextlib.suppress(self._tk.TclError):
                    self.root.after_cancel(job)
        self._preview_job = self._status_job = self._toast_job = None
        if hasattr(self, "_cover_text_job"):
            self._cover_text_job = None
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
