"""Runtime state and the action vocabulary.

Three different things want to change the camera while it runs: a hand gesture,
a key in the preview window, and ``mirrorlab ctl`` from another terminal. They
all speak the same small language of *actions* and all go through
:meth:`StudioState.apply_action`, so a gesture and a script can never disagree
about what ``privacy`` means.

Action grammar (``name`` or ``name:argument``):

====================  ==========================================================
``privacy``           toggle the privacy shutter (``privacy:on`` / ``privacy:off``)
``background:MODE``   set the background mode (``off`` ``blur`` ``replace`` ``green`` ``black``)
``background_next``   cycle through the modes that are currently usable
``framing``           toggle auto-framing (``framing:on`` / ``framing:off``)
``light``             toggle studio light (``light:on`` / ``light:off``)
``reaction:NAME``     float a reaction icon (``love`` ``thumbs_up`` ``ok`` ``star``)
``snapshot``          ask the session to save a still
``text:<message>``    change the label on the privacy cover (case is kept; max 80 characters)
``noop``              do nothing (lets a gesture be explicitly unbound)
====================  ==========================================================

The state also carries a **health snapshot**: a tuple of :class:`HealthIssue`
records the session keeps current (segmentation unavailable or degraded, a
failed model download, a lost camera, a virtual camera that is not ready,
repeated pipeline errors). Health is not user state: it never changes
:attr:`StudioState.changes` and no action can modify it. Readers call
:meth:`StudioState.health_snapshot`, which returns an immutable tuple, so a GUI
thread can poll it without ever seeing a half-updated list.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .reactions import REACTIONS
from .settings import BACKGROUND_MODES, MAX_COVER_TEXT, StudioSettings

__all__ = ["ActionResult", "HealthIssue", "StudioState", "parse_action"]


@dataclass(frozen=True)
class ActionResult:
    ok: bool
    message: str


#: Severities a :class:`HealthIssue` can carry, mildest first.
HEALTH_SEVERITIES = ("info", "warning", "error")


@dataclass(frozen=True)
class HealthIssue:
    """One thing that is wrong with the running studio, and how to fix it.

    Attributes:
        code: Stable machine identifier, e.g. ``camera_lost``. One issue per code.
        severity: ``info``, ``warning`` or ``error``.
        message: One human sentence saying what is wrong.
        fix: What the user can do about it (may be empty).
    """

    code: str
    severity: str
    message: str
    fix: str = ""

    def to_dict(self) -> Dict[str, str]:
        return {"code": self.code, "severity": self.severity, "message": self.message, "fix": self.fix}


def parse_action(action: str) -> Tuple[str, str]:
    """Split ``name:argument`` into ``(name, argument)``; the argument may be empty."""
    name, _, argument = action.strip().partition(":")
    return name.strip().lower(), argument.strip().lower()


def _parse_switch(argument: str, current: bool) -> Tuple[bool, bool]:
    """Return ``(valid, new_value)`` for an optional ``on``/``off`` argument."""
    if argument == "":
        return True, not current
    if argument in {"on", "true", "1", "yes"}:
        return True, True
    if argument in {"off", "false", "0", "no"}:
        return True, False
    return False, current


@dataclass
class StudioState:
    """The mutable part of a session. Everything else is immutable settings."""

    background: str = "off"
    auto_frame: bool = False
    studio_light: bool = False
    privacy: bool = False
    #: Label on the privacy cover. ``None`` means "use the setting"; ``""`` is a cover with no text.
    cover_text: Optional[str] = None
    #: Whether ``replace`` is usable (an image was supplied and loaded).
    has_replace_image: bool = False
    pending_reactions: List[str] = field(default_factory=list)
    snapshot_requested: bool = False
    changes: int = 0
    #: Current problems, oldest first; replaced as a whole under the lock (never mutated).
    health: Tuple[HealthIssue, ...] = ()
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    @classmethod
    def from_settings(cls, settings: StudioSettings, has_replace_image: bool = False) -> "StudioState":
        background = settings.background
        if background == "replace" and not has_replace_image:
            # Replace without an image is a blur (BackgroundProcessor does the same);
            # reflect that honestly in the state instead of claiming "replace".
            background = "blur"
        return cls(
            background=background,
            auto_frame=settings.auto_frame,
            studio_light=settings.studio_light,
            privacy=settings.privacy_on_start,
            cover_text=settings.away_text,
            has_replace_image=has_replace_image,
        )

    # ------------------------------------------------------------------ #
    def usable_backgrounds(self) -> List[str]:
        modes = ["off", "blur"]
        if self.has_replace_image:
            modes.append("replace")
        return modes

    def snapshot(self) -> Dict[str, object]:
        with self._lock:
            return {
                "background": self.background,
                "auto_frame": self.auto_frame,
                "studio_light": self.studio_light,
                "privacy": self.privacy,
                "cover_text": self.cover_text,
            }

    # ------------------------------------------------------------------ #
    def health_snapshot(self) -> Tuple[HealthIssue, ...]:
        """The current health issues. Immutable: safe to keep and compare."""
        with self._lock:
            return self.health

    def report_issue(self, issue: HealthIssue) -> bool:
        """Add ``issue``, replacing any issue with the same code. Returns ``True`` if it changed."""
        with self._lock:
            existing: Optional[HealthIssue] = next((i for i in self.health if i.code == issue.code), None)
            if existing == issue:
                return False
            if existing is None:
                self.health = (*self.health, issue)
            else:
                self.health = tuple(issue if i.code == issue.code else i for i in self.health)
            return True

    def clear_issue(self, code: str) -> bool:
        """Remove the issue with ``code``. Returns ``True`` if there was one."""
        with self._lock:
            remaining = tuple(i for i in self.health if i.code != code)
            if len(remaining) == len(self.health):
                return False
            self.health = remaining
            return True

    def drain_reactions(self) -> List[str]:
        with self._lock:
            drained, self.pending_reactions = self.pending_reactions, []
        return drained

    def take_snapshot_request(self) -> bool:
        with self._lock:
            requested, self.snapshot_requested = self.snapshot_requested, False
        return requested

    # ------------------------------------------------------------------ #
    def apply_action(self, action: str) -> ActionResult:
        """Apply one action. Never raises: bad input returns ``ok=False`` with a reason."""
        name, argument = parse_action(action)
        # ``parse_action`` lower-cases the argument; free text must keep its case.
        raw_argument = action.strip().partition(":")[2].strip()
        with self._lock:
            result = self._apply(name, argument, raw_argument)
            if result.ok and name != "noop":
                self.changes += 1
            return result

    def _apply(self, name: str, argument: str, raw_argument: str = "") -> ActionResult:
        if name == "noop":
            return ActionResult(True, "no action")

        if name == "privacy":
            valid, value = _parse_switch(argument, self.privacy)
            if not valid:
                return ActionResult(False, f"privacy takes 'on' or 'off', not {argument!r}")
            self.privacy = value
            return ActionResult(True, "privacy shutter " + ("closed" if value else "open"))

        if name == "text":
            text = " ".join("".join(ch for ch in raw_argument if ch.isprintable() or ch.isspace()).split())
            if len(text) > MAX_COVER_TEXT:
                return ActionResult(False, f"text must be at most {MAX_COVER_TEXT} characters")
            self.cover_text = text
            return ActionResult(True, f"cover text: {text!r}" if text else "cover text cleared")

        if name == "background":
            if argument not in BACKGROUND_MODES:
                return ActionResult(False, f"background must be one of {', '.join(BACKGROUND_MODES)}")
            if argument == "replace" and not self.has_replace_image:
                return ActionResult(False, "replace needs an image: start with --bg-image PATH")
            self.background = argument
            return ActionResult(True, f"background: {argument}")

        if name == "background_next":
            modes = self.usable_backgrounds()
            index = modes.index(self.background) if self.background in modes else -1
            self.background = modes[(index + 1) % len(modes)]
            return ActionResult(True, f"background: {self.background}")

        if name in {"framing", "light"}:
            attribute = "auto_frame" if name == "framing" else "studio_light"
            valid, value = _parse_switch(argument, getattr(self, attribute))
            if not valid:
                return ActionResult(False, f"{name} takes 'on' or 'off', not {argument!r}")
            setattr(self, attribute, value)
            return ActionResult(True, f"{name}: {'on' if value else 'off'}")

        if name == "reaction":
            if argument not in REACTIONS:
                return ActionResult(
                    False, f"unknown reaction {argument!r}; choose from {', '.join(sorted(REACTIONS))}"
                )
            self.pending_reactions.append(argument)
            del self.pending_reactions[:-8]
            return ActionResult(True, f"reaction: {argument}")

        if name == "snapshot":
            self.snapshot_requested = True
            return ActionResult(True, "snapshot requested")

        return ActionResult(False, f"unknown action {name!r}")
