"""Pure, headless helpers for the desktop app: settings layering, presets,
camera/output device choices, health badges, and preview gating.

Keeping this logic outside ``window.py`` lets every decision be tested without
a display or Tk.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import cv2
import numpy as np

from ..config import _read_yaml
from ..studio.settings import PROFILES, StudioSettings, settings_paths
from ..studio.state import HealthIssue
from ..studio.vcam import SYSFS_VIDEO4LINUX, VCamStatus
from .strings import translate

__all__ = [
    "BUILTIN_PRESETS",
    "HEALTH_COLORS",
    "MAX_PREVIEW_HEIGHT",
    "MAX_PREVIEW_WIDTH",
    "CameraOption",
    "HealthBadge",
    "OutputOption",
    "available_presets",
    "build_camera_options",
    "build_output_options",
    "cap_preview_size",
    "discover_user_profiles",
    "format_health_badge",
    "frame_to_ppm",
    "linux_loopback_label",
    "reconcile_dismissed",
    "resolve_output_sink",
    "resolve_preset_controls",
    "resolve_studio_settings",
    "should_render_preview",
    "shutdown_runner_async",
    "visible_health_issues",
]

BUILTIN_PRESETS: Tuple[str, ...] = ("meeting", "stream", "privacy", "clean")

#: Severity -> accent hex colour used by the health status bar.
HEALTH_COLORS: Dict[str, str] = {
    "error": "#ff5b38",
    "warning": "#f5b942",
    "info": "#86efc0",
}

MAX_PREVIEW_WIDTH = 960
MAX_PREVIEW_HEIGHT = 540


# --------------------------------------------------------------------------- #
# Settings layering & presets
# --------------------------------------------------------------------------- #
def _find_settings_file(settings_path: Optional[Path] = None) -> Optional[Path]:
    if settings_path is not None:
        return Path(settings_path)
    for candidate in settings_paths():
        if candidate.is_file():
            return candidate
    return None


def _read_settings_raw(path: Path) -> Dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    data = dict(_read_yaml(text)) if path.suffix.lower() in {".yaml", ".yml"} else json.loads(text or "{}")
    if not isinstance(data, dict):
        raise ValueError(f"Settings file {path} must contain a mapping at the top level.")
    return data


def discover_user_profiles(settings_path: Optional[Path] = None) -> Tuple[List[str], Optional[str]]:
    """Return sorted user-defined profile names from ``studio.json``/YAML, plus any parse error."""
    source = _find_settings_file(settings_path)
    if source is None or not source.is_file():
        return [], None
    try:
        raw = _read_settings_raw(source)
        profiles = raw.get("profiles") or {}
        if not isinstance(profiles, dict):
            raise ValueError("'profiles' must be a mapping of name -> settings")
    except Exception as exc:
        return [], str(exc)
    builtin = set(BUILTIN_PRESETS)
    extra = sorted(str(name) for name in profiles if isinstance(name, str) and name not in builtin)
    return extra, None


def available_presets(settings_path: Optional[Path] = None) -> Tuple[List[str], Optional[str]]:
    """Built-in presets followed by user-defined profiles from ``studio.json``."""
    user_profiles, error = discover_user_profiles(settings_path=settings_path)
    return [*BUILTIN_PRESETS, *user_profiles], error


def resolve_studio_settings(
    controls: Mapping[str, Any],
    *,
    preset: str = "",
    settings_path: Optional[Path] = None,
    default_away_text: str = "",
) -> Tuple[StudioSettings, Optional[str]]:
    """Layer ``StudioSettings.load(profile=preset)`` with window ``controls`` on top.

    Never raises when the user's ``studio.json`` or profile is invalid: returns
    ``(fallback_settings, error_message)`` so the window can show a toast and
    keep working.
    """
    overrides: Dict[str, Any] = {k: v for k, v in controls.items() if v is not None}
    error: Optional[str] = None
    settings: Optional[StudioSettings] = None

    try:
        settings = StudioSettings.load(
            settings_path,
            profile=preset or None,
            overrides=overrides,
        )
    except Exception as exc:
        error = str(exc)
        fallback_data: Dict[str, Any] = {}
        if preset and preset in PROFILES:
            fallback_data.update(PROFILES[preset])
        fallback_data.update(overrides)
        try:
            settings = StudioSettings.from_mapping(fallback_data)
        except Exception:
            settings = StudioSettings()

    if (
        default_away_text
        and "away_text" not in overrides
        and settings.away_text == StudioSettings().away_text
        and default_away_text != settings.away_text
    ):
        # Honour a custom away_text from studio.json/profile; only apply the UI
        # language default when the loaded value is still the built-in default.
        settings = settings.with_overrides(away_text=default_away_text)

    return settings, error


def resolve_preset_controls(
    preset: str,
    *,
    settings_path: Optional[Path] = None,
) -> Tuple[Dict[str, Any], Optional[str]]:
    """Resolve the window control values for ``preset`` without crashing on bad files."""
    error: Optional[str] = None
    try:
        loaded = StudioSettings.load(settings_path, profile=preset or None)
    except Exception as exc:
        error = str(exc)
        loaded = StudioSettings.from_mapping(PROFILES[preset]) if preset in PROFILES else StudioSettings()

    controls: Dict[str, Any] = {
        "background": loaded.background,
        "auto_frame": bool(loaded.auto_frame),
        "studio_light": bool(loaded.studio_light),
        "gesture_control": bool(loaded.gesture_control),
        "background_image": loaded.background_image,
    }
    return controls, error


# --------------------------------------------------------------------------- #
# Cameras & output devices
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class CameraOption:
    index: int
    label: str


def build_camera_options(
    detected: Mapping[int, str],
    *,
    selected_index: int = 0,
    fallback_fmt: Callable[[int], str] = lambda n: f"Camera {n}",
    fallback_count: int = 6,
) -> List[CameraOption]:
    """Turn ``{index: name}`` into unique dropdown choices, falling back to ``Camera N``."""
    if not detected:
        indices = list(range(fallback_count))
        if selected_index not in indices and 0 <= selected_index <= 15:
            indices.append(selected_index)
            indices.sort()
        return [CameraOption(index=idx, label=fallback_fmt(idx)) for idx in indices]

    items = sorted(detected.items(), key=lambda pair: pair[0])
    counts: Dict[str, int] = {}
    for _, name in items:
        counts[name] = counts.get(name, 0) + 1

    options: List[CameraOption] = []
    seen_indices = set()
    for idx, name in items:
        label = f"{name} (#{idx})" if counts[name] > 1 else name
        options.append(CameraOption(index=idx, label=label))
        seen_indices.add(idx)

    if selected_index not in seen_indices and 0 <= selected_index <= 15:
        options.append(CameraOption(index=selected_index, label=fallback_fmt(selected_index)))
        options.sort(key=lambda opt: opt.index)
    return options


@dataclass(frozen=True)
class OutputOption:
    kind: str  # "vcam" | "native"
    device: Optional[str]
    label: str
    key: str


def linux_loopback_label(device_path: str, sysfs_root: Optional[Path] = None) -> str:
    """Friendly label like ``/dev/video10 — MirrorLab`` for a Linux v4l2loopback node."""
    node = Path(device_path).name
    root = SYSFS_VIDEO4LINUX if sysfs_root is None else Path(sysfs_root)
    try:
        name = (root / node / "name").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        name = ""
    return f"{device_path} — {name}" if name else device_path


def build_output_options(
    system: str,
    status: Optional[VCamStatus],
    *,
    auto_label: str,
    obs_label: str,
    native_label: str,
    sysfs_root: Optional[Path] = None,
) -> List[OutputOption]:
    """Build platform-specific virtual camera output choices (empty when no choice is needed)."""
    if system == "Linux":
        devices = list(status.devices) if status is not None else []
        if not devices:
            return []
        options = [OutputOption(kind="vcam", device=None, label=auto_label, key="")]
        for device in devices:
            options.append(
                OutputOption(
                    kind="vcam",
                    device=device,
                    label=linux_loopback_label(device, sysfs_root=sysfs_root),
                    key=device,
                )
            )
        return options
    if system == "Windows" and status is not None and status.native_available:
        return [
            OutputOption(kind="vcam", device=None, label=obs_label, key="obs"),
            OutputOption(kind="native", device=None, label=native_label, key="native"),
        ]
    return []


def resolve_output_sink(output: str, output_device: str = "") -> Tuple[str, Optional[str]]:
    """Map UI output + selected output device key to ``(sink_kind, device)`` for ``open_sink``."""
    kind = (output or "vcam").strip().lower()
    device = (output_device or "").strip()
    if kind == "none":
        return "none", None
    if kind == "native" or device == "native":
        return "native", None
    if device and device != "obs":
        return "vcam", device
    return "vcam", None


# --------------------------------------------------------------------------- #
# Health badges & per-issue dismissal
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class HealthBadge:
    code: str
    severity: str
    badge: str
    color: str
    message: str
    fix: str

    @property
    def summary(self) -> str:
        return f"[{self.badge}] {self.message}"


def format_health_badge(issue: HealthIssue, lang: str = "en") -> HealthBadge:
    """Format one :class:`HealthIssue` for the desktop status area."""
    severity = issue.severity.lower() if issue.severity else "info"
    if severity not in HEALTH_COLORS:
        severity = "info"
    badge = translate(lang, f"health.{severity}")
    return HealthBadge(
        code=issue.code,
        severity=severity,
        badge=badge,
        color=HEALTH_COLORS[severity],
        message=issue.message,
        fix=issue.fix,
    )


def reconcile_dismissed(
    issues: Sequence[HealthIssue],
    dismissed: Mapping[str, Tuple[str, str]],
) -> Dict[str, Tuple[str, str]]:
    """Drop dismissals whose issue cleared or changed, so recurring problems reappear."""
    active = {issue.code: (issue.severity, issue.message) for issue in issues}
    return {code: sig for code, sig in dismissed.items() if active.get(code) == sig}


def visible_health_issues(
    issues: Sequence[HealthIssue],
    dismissed: Mapping[str, Tuple[str, str]],
) -> List[HealthIssue]:
    """Filter out issues the user explicitly dismissed for their current severity+message."""
    return [issue for issue in issues if dismissed.get(issue.code) != (issue.severity, issue.message)]


# --------------------------------------------------------------------------- #
# Preview gating & resolution capping
# --------------------------------------------------------------------------- #
def cap_preview_size(
    width: int,
    height: int,
    *,
    max_width: int = MAX_PREVIEW_WIDTH,
    max_height: int = MAX_PREVIEW_HEIGHT,
) -> Tuple[int, int]:
    """Bound preview dimensions so 4K windows do not spend CPU encoding giant PPM frames."""
    w = max(2, min(int(width), int(max_width)))
    h = max(2, min(int(height), int(max_height)))
    return w, h


def should_render_preview(
    *,
    running: bool,
    has_frame: bool,
    visible: bool,
    sequence: int,
    last_sequence: int,
    canvas_size: Tuple[int, int],
    last_canvas_size: Tuple[int, int],
) -> bool:
    """Decide whether the preview timer should convert and draw a new frame."""
    if not running or not has_frame or not visible:
        return False
    return sequence != last_sequence or canvas_size != last_canvas_size


def frame_to_ppm(
    frame_bgr: np.ndarray,
    max_width: int,
    max_height: int,
    *,
    cap_width: int = MAX_PREVIEW_WIDTH,
    cap_height: int = MAX_PREVIEW_HEIGHT,
) -> Tuple[bytes, int, int]:
    """Scale a BGR frame to fit the bounded box and return binary PPM (native to Tk).

    Uses ``cv2.INTER_AREA`` when downscaling before RGB/PPM conversion and caps
    maximum conversion size so huge displays stay light on CPU.
    """
    box_w, box_h = cap_preview_size(max_width, max_height, max_width=cap_width, max_height=cap_height)
    height, width = frame_bgr.shape[:2]
    scale = min(box_w / width, box_h / height)
    new_width, new_height = max(2, int(width * scale)), max(2, int(height * scale))
    if new_width == width and new_height == height:
        resized = frame_bgr
    else:
        interpolation = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
        resized = cv2.resize(frame_bgr, (new_width, new_height), interpolation=interpolation)
    rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
    header = f"P6 {new_width} {new_height} 255\n".encode("ascii")
    return header + rgb.tobytes(), new_width, new_height


def shutdown_runner_async(
    runner: Any,
    *,
    timeout: float = 4.0,
    on_done: Callable[[], None],
) -> Optional[threading.Thread]:
    """Stop ``runner`` on a background thread and invoke ``on_done`` once stopped.

    Returns immediately so the UI thread never blocks on camera teardown.
    """
    if hasattr(runner, "request_stop"):
        runner.request_stop()
    if not getattr(runner, "running", False):
        on_done()
        return None

    def worker() -> None:
        try:
            runner.stop(timeout=timeout)
        finally:
            on_done()

    thread = threading.Thread(target=worker, name="mirrorlab-shutdown", daemon=True)
    thread.start()
    return thread
