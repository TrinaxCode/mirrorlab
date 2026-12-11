"""Pure, headless UI helpers for the MirrorLab Studio desktop window.

Keeping cover-text normalization, thumbnail decoding, and gesture-chip formatting
outside Tkinter lets every rule be verified in unit tests without a display.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Tuple

import cv2

from ..gestures import gesture_display
from ..studio.settings import MAX_COVER_TEXT
from .strings import translate

__all__ = [
    "COVER_TEXT_DEBOUNCE_MS",
    "GESTURE_BAR_WIDTH",
    "SWITCH_SIZE",
    "THUMBNAIL_SIZE",
    "TILE_SIZE",
    "GestureChipState",
    "TilePalette",
    "build_gesture_chip",
    "format_cover_counter",
    "format_image_name",
    "load_thumbnail_ppm",
    "normalize_cover_text",
    "resolve_cover_text_pref",
    "should_fall_back_to_preview",
    "switch_geometry",
    "tile_palette",
    "truncate_cover_input",
]

#: Delay before committing typed cover text to preferences and the live session.
COVER_TEXT_DEBOUNCE_MS = 500

#: Target thumbnail dimensions (16:9) for the background image preview.
THUMBNAIL_SIZE: Tuple[int, int] = (96, 54)

#: Width in pixels of the hand-hold progress bar in the status bar chip.
GESTURE_BAR_WIDTH = 64

#: Size in pixels of a background tile preview and of the pill switch.
TILE_SIZE: Tuple[int, int] = (58, 40)
SWITCH_SIZE: Tuple[int, int] = (44, 24)


# --------------------------------------------------------------------------- #
# Cover text helpers
# --------------------------------------------------------------------------- #
def truncate_cover_input(text: str, max_len: int = MAX_COVER_TEXT) -> str:
    """Keep typed input single-line, printable, and at most ``max_len`` characters.

    Unlike :func:`normalize_cover_text`, trailing spaces are preserved so the
    user can type naturally without the spacebar being eaten mid-sentence.
    """
    cleaned = "".join(" " if ch in "\r\n\t" else ch for ch in text if ch.isprintable() or ch in "\r\n\t")
    return cleaned[: max(0, int(max_len))]


def normalize_cover_text(text: str, max_len: int = MAX_COVER_TEXT) -> str:
    """Collapse whitespace and strip control characters the same way the backend does."""
    printable = "".join(ch for ch in text if ch.isprintable() or ch.isspace())
    collapsed = " ".join(printable.split())
    return collapsed[: max(0, int(max_len))]


def resolve_cover_text_pref(
    text: str,
    default_text: str,
    *,
    max_len: int = MAX_COVER_TEXT,
) -> Tuple[str, str]:
    """Return ``(pref_value, live_value)`` for the cover text field.

    ``pref_value`` is ``""`` whenever the normalised text is empty or matches the
    localised default, so switching UI languages keeps following the default.
    ``live_value`` is the concrete string to send via ``text:<message>`` and
    render in the cover preview.
    """
    clean = normalize_cover_text(text, max_len=max_len)
    clean_default = normalize_cover_text(default_text, max_len=max_len)
    if not clean or clean == clean_default:
        return "", clean_default
    return clean, clean


def format_cover_counter(text: str, max_len: int = MAX_COVER_TEXT) -> str:
    """Return a compact ``n/80`` character counter label."""
    return f"{len(text)}/{int(max_len)}"


# --------------------------------------------------------------------------- #
# Background image helpers (no Pillow dependency)
# --------------------------------------------------------------------------- #
def format_image_name(path: "str | Path", max_chars: int = 28) -> str:
    """Return the file's basename, middle/tail-elided if it exceeds ``max_chars``."""
    raw = str(path or "").strip()
    if not raw:
        return ""
    name = Path(raw).name
    limit = max(6, int(max_chars))
    if len(name) <= limit:
        return name
    stem = Path(name).stem
    suffix = Path(name).suffix
    if suffix and len(suffix) < limit - 3:
        keep = limit - len(suffix) - 1
        return f"{stem[:keep]}…{suffix}"
    return f"{name[: limit - 1]}…"


def load_thumbnail_ppm(
    path: "str | Path",
    width: int = THUMBNAIL_SIZE[0],
    height: int = THUMBNAIL_SIZE[1],
) -> Optional[Tuple[bytes, int, int]]:
    """Load an image with OpenCV, center-crop to ``width x height``, and encode binary PPM.

    Returns ``None`` when the path is empty, missing, or unreadable.
    """
    raw = str(path or "").strip()
    if not raw:
        return None
    target = Path(raw).expanduser()
    if not target.is_file():
        return None
    image = cv2.imread(str(target), cv2.IMREAD_COLOR)
    if image is None or image.size == 0:
        return None

    target_w = max(2, int(width))
    target_h = max(2, int(height))
    src_h, src_w = image.shape[:2]
    scale = max(target_w / src_w, target_h / src_h)
    scaled_w = max(target_w, round(src_w * scale))
    scaled_h = max(target_h, round(src_h * scale))
    interpolation = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR
    resized = cv2.resize(image, (scaled_w, scaled_h), interpolation=interpolation)

    y0 = max(0, (scaled_h - target_h) // 2)
    x0 = max(0, (scaled_w - target_w) // 2)
    cropped = resized[y0 : y0 + target_h, x0 : x0 + target_w]
    rgb = cv2.cvtColor(cropped, cv2.COLOR_BGR2RGB)
    header = f"P6 {target_w} {target_h} 255\n".encode("ascii")
    return header + rgb.tobytes(), target_w, target_h


# --------------------------------------------------------------------------- #
# Hand-gesture status chip
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class GestureChipState:
    """View model for the status-bar hand feedback chip."""

    visible: bool
    text: str
    progress: float


def build_gesture_chip(
    status: Mapping[str, Any],
    *,
    live: bool,
    lang: str = "en",
) -> GestureChipState:
    """Derive the hand-gesture chip label and progress from ``runner.status()``."""
    if not live or not status:
        return GestureChipState(visible=False, text="", progress=0.0)
    gesture = str(status.get("gesture") or "").strip()
    if not gesture or gesture.lower() == "none":
        return GestureChipState(visible=False, text="", progress=0.0)
    try:
        raw_progress = float(status.get("gesture_progress", 0.0))
    except (TypeError, ValueError):
        raw_progress = 0.0
    progress = max(0.0, min(1.0, raw_progress))
    display = gesture_display(gesture, spanish=(lang == "es"))
    label = translate(lang, "hand.chip", gesture=display)
    return GestureChipState(visible=True, text=label, progress=progress)


def should_fall_back_to_preview(error_kind: str, output_choice: str, already_fell_back: bool) -> bool:
    """Whether a failed start should be retried as a preview-only session.

    A missing or busy virtual camera (OBS not installed, extension not enabled) is the
    most common first-run failure. Turning the camera on must still show the picture,
    so the window retries once without the virtual camera and says why.
    """
    return error_kind == "output" and output_choice != "none" and not already_fell_back


# --------------------------------------------------------------------------- #
# Drawn controls: background tiles and pill switches
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class TilePalette:
    """Colours used to draw the mini preview of one background mode."""

    background: str
    figure: str


_TILE_PALETTES = {
    "off": TilePalette(background="#2b3238", figure="#68737c"),
    "blur": TilePalette(background="#34404a", figure="#9aa5ad"),
    "replace": TilePalette(background="#222a30", figure="#4d5a64"),
    "green": TilePalette(background="#00b140", figure="#00802d"),
    "black": TilePalette(background="#000000", figure="#2a2f33"),
}


def tile_palette(mode: str) -> TilePalette:
    """Colours for a background mode's tile; unknown modes look like ``off``."""
    return _TILE_PALETTES.get(mode, _TILE_PALETTES["off"])


def switch_geometry(on: bool, width: int = SWITCH_SIZE[0], height: int = SWITCH_SIZE[1]) -> float:
    """Horizontal centre of a pill switch's knob: right end when on, left end when off."""
    radius = height / 2
    return float(width - radius) if on else float(radius)
