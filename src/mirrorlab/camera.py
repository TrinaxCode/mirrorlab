"""Cross-platform camera capture.

Opening a webcam is the single most platform-dependent thing this project does.
MirrorLab hides the differences behind :func:`open_camera`:

===========  ==========================================================
Platform     Backends tried, in order
===========  ==========================================================
macOS        ``AVFOUNDATION`` → ``ANY``
Windows      ``DSHOW`` → ``MSMF`` → ``ANY``
Linux        ``V4L2`` → ``GSTREAMER`` (if built) → ``ANY``
===========  ==========================================================

On top of that, :class:`CameraStream` grabs frames on a **background thread**
with a single-slot buffer. That decouples capture from inference: if the
detector takes 40 ms and the camera produces a frame every 33 ms, a naive
``read()`` loop silently builds up latency until it feels like a laggy mirror.
Dropping stale frames is what keeps the preview honest.

A :class:`SyntheticSource` is provided so the pipeline can be exercised in CI
where no camera exists — it renders a moving test pattern plus an animated
"hand" and "face" so effects and HUD code paths still run.
"""

from __future__ import annotations

import json
import platform
import re
import subprocess
import sys
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

from .utils.logging import get_logger

__all__ = [
    "CameraError",
    "CameraInfo",
    "CameraStream",
    "SyntheticSource",
    "VideoFileSource",
    "available_backends",
    "backend_priority",
    "camera_names",
    "list_cameras",
    "open_camera",
    "parse_linux_cameras",
    "parse_macos_cameras",
    "parse_windows_cameras",
    "probe_backends",
]

log = get_logger("camera")


class CameraError(RuntimeError):
    """Raised when no usable video source could be opened."""


# --------------------------------------------------------------------------- #
# Backend selection
# --------------------------------------------------------------------------- #
def _backend_table() -> dict:
    table = {"any": cv2.CAP_ANY}
    for name, attr in (
        ("avfoundation", "CAP_AVFOUNDATION"),
        ("dshow", "CAP_DSHOW"),
        ("msmf", "CAP_MSMF"),
        ("v4l2", "CAP_V4L2"),
        ("gstreamer", "CAP_GSTREAMER"),
        ("ffmpeg", "CAP_FFMPEG"),
    ):
        value = getattr(cv2, attr, None)
        if value is not None:
            table[name] = value
    return table


BACKENDS = _backend_table()


def available_backends() -> List[str]:
    """Names of the capture backends this OpenCV build actually supports."""
    return sorted(BACKENDS)


def backend_priority(override: str = "auto") -> List[str]:
    """Return the backend names to try, best first, for the current platform."""
    if override and override != "auto":
        return [override]
    system = platform.system()
    if system == "Darwin":
        order = ["avfoundation", "any"]
    elif system == "Windows":
        order = ["dshow", "msmf", "any"]
    else:
        order = ["v4l2", "gstreamer", "any"]
    return [name for name in order if name in BACKENDS]


@dataclass(frozen=True)
class CameraInfo:
    """What we ended up with after a successful open."""

    index: int
    backend: str
    width: int
    height: int
    fps: float
    source: str = "camera"
    name: str = ""

    def describe(self) -> str:
        return (
            f"{self.source} #{self.index} via {self.backend} "
            f"@ {self.width}x{self.height} {self.fps:.0f}fps"
        )


def _open_raw(index: int, backend: str, width: int, height: int, fps: int) -> Optional[cv2.VideoCapture]:
    cap = cv2.VideoCapture(index, BACKENDS[backend])
    if not cap.isOpened():
        cap.release()
        return None
    if backend != "avfoundation":
        # Most USB webcams only reach 30 fps at 720p/1080p in MJPEG; their raw
        # YUYV mode is capped by USB bandwidth (often 10 fps at 720p). Ask for
        # MJPEG first. Devices that cannot do it ignore the request.
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    if width:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, float(width))
    if height:
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, float(height))
    if fps:
        cap.set(cv2.CAP_PROP_FPS, float(fps))
    # A 1-frame read is the only reliable "is this thing real?" test on Windows,
    # where DSHOW happily reports an open device that never delivers pixels.
    ok, frame = cap.read()
    if not ok or frame is None:
        cap.release()
        return None
    return cap


def probe_backends(index: int = 0, width: int = 640, height: int = 480) -> List[Tuple[str, bool]]:
    """Try every platform backend and report which ones deliver a frame."""
    results: List[Tuple[str, bool]] = []
    for name in backend_priority("auto"):
        cap = _open_raw(index, name, width, height, 30)
        results.append((name, cap is not None))
        if cap is not None:
            cap.release()
    return results


def open_camera(
    index: int = 0,
    width: int = 1280,
    height: int = 720,
    fps: int = 30,
    backend: str = "auto",
) -> Tuple[cv2.VideoCapture, CameraInfo]:
    """Open a webcam, trying the platform's preferred backends in order.

    Raises:
        CameraError: when no backend could deliver a frame, with a
            platform-specific hint about what to check.
    """
    attempts: List[str] = []
    for name in backend_priority(backend):
        cap = _open_raw(index, name, width, height, fps)
        if cap is not None:
            info = CameraInfo(
                index=index,
                backend=name,
                width=int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or width),
                height=int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or height),
                fps=float(cap.get(cv2.CAP_PROP_FPS) or fps),
            )
            log.info("Camera opened: %s", info.describe())
            return cap, info
        attempts.append(name)

    raise CameraError(
        f"Could not open camera #{index} (tried: {', '.join(attempts) or 'none'}).\n"
        + camera_troubleshooting(index)
    )


def camera_troubleshooting(index: int = 0) -> str:
    """Platform-aware checklist shown when the camera will not open."""
    system = platform.system()
    common = (
        "  • Run `mirrorlab doctor` to list detected devices and backends.\n"
        "  • Try a different index: `mirrorlab run --camera 1`.\n"
        "  • Close other apps that may hold the camera (Zoom, Teams, OBS, Photo Booth).\n"
    )
    if system == "Darwin":
        specific = (
            "  • macOS: System Settings → Privacy & Security → Camera → enable your terminal.\n"
            "  • macOS: the first run triggers a permission prompt — accept it and retry.\n"
            "  • macOS: Continuity Camera / iPhone may occupy index 0; try --camera 1.\n"
        )
    elif system == "Windows":
        specific = (
            "  • Windows: Settings → Privacy → Camera → let desktop apps use the camera.\n"
            "  • Windows: try `--backend msmf` if DSHOW misbehaves, or `--backend dshow` if MSMF does.\n"
        )
    else:
        specific = (
            "  • Linux: ensure your user is in the `video` group: `sudo usermod -aG video $USER`.\n"
            "  • Linux: check the device exists: `ls -l /dev/video*`.\n"
            "  • Linux: in WSL2 or Docker, pass the device through (`--device /dev/video0`).\n"
        )
    return common + specific


def list_cameras(max_index: int = 8) -> List[CameraInfo]:
    """Probe camera indices ``0..max_index-1`` and describe the working ones."""
    names = camera_names()
    found: List[CameraInfo] = []
    for index in range(max_index):
        for name in backend_priority("auto"):
            cap = _open_raw(index, name, 640, 480, 30)
            if cap is not None:
                found.append(
                    CameraInfo(
                        index=index,
                        backend=name,
                        width=int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 640),
                        height=int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 480),
                        fps=float(cap.get(cv2.CAP_PROP_FPS) or 30.0),
                        name=names.get(index, ""),
                    )
                )
                cap.release()
                break
    return found


# --------------------------------------------------------------------------- #
# Human-readable camera names (best effort, zero extra dependencies)
# --------------------------------------------------------------------------- #
_SYSFS_VIDEO4LINUX = Path("/sys/class/video4linux")
_VIDEO_NODE_RE = re.compile(r"^video(\d+)$")
_VIRTUAL_NAME_HINTS = ("loopback", "dummy", "virtual", "mirrorlab")


def _is_virtual_camera_name(name: str, card_label: str = "MirrorLab") -> bool:
    lowered = name.strip().lower()
    if not lowered:
        return True
    label = card_label.strip().lower()
    if label and lowered == label:
        return True
    return any(hint in lowered for hint in _VIRTUAL_NAME_HINTS)


def _is_v4l2_loopback(entry: Path) -> bool:
    device = entry / "device"
    try:
        driver = device / "driver"
        if driver.exists() and "v4l2loopback" in driver.resolve().name.lower():
            return True
    except OSError:
        pass
    try:
        uevent = (device / "uevent").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    for line in uevent.splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "DRIVER" and "v4l2loopback" in value.strip().lower():
            return True
    return False


def parse_macos_cameras(output: str) -> Dict[int, str]:
    """Parse ``system_profiler SPCameraDataType -json`` output into ``{index: name}``."""
    if not output or not output.strip():
        return {}
    try:
        payload = json.loads(output)
    except ValueError:
        return {}
    if not isinstance(payload, dict):
        return {}
    items = payload.get("SPCameraDataType")
    if not isinstance(items, list):
        return {}
    result: Dict[int, str] = {}
    index = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("_name") or "").strip()
        if not name:
            continue
        result[index] = name
        index += 1
    return result


def parse_linux_cameras(
    sysfs_root: Optional[Path] = None,
    *,
    card_label: str = "MirrorLab",
) -> Dict[int, str]:
    """Read real V4L2 capture camera names from sysfs, skipping loopback/virtual outputs."""
    root = _SYSFS_VIDEO4LINUX if sysfs_root is None else Path(sysfs_root)
    if not root.is_dir():
        return {}

    numbered: List[Tuple[int, Path]] = []
    for entry in root.iterdir():
        match = _VIDEO_NODE_RE.match(entry.name)
        if match:
            numbered.append((int(match.group(1)), entry))
    numbered.sort(key=lambda item: item[0])

    result: Dict[int, str] = {}
    seen_primary_names: set[str] = set()
    for index, entry in numbered:
        try:
            name = (entry / "name").read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if _is_virtual_camera_name(name, card_label=card_label) or _is_v4l2_loopback(entry):
            continue
        node_index = ""
        try:
            node_index = (entry / "index").read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            node_index = ""
        if node_index and node_index != "0" and name in seen_primary_names:
            # Modern Linux kernels expose a metadata node (index=1) next to the capture node.
            continue
        if node_index == "0":
            seen_primary_names.add(name)
        result[index] = name
    return result


def parse_windows_cameras(output: str) -> Dict[int, str]:
    """Parse PowerShell camera enumeration output (JSON or lines) into ``{index: name}``."""
    if not output or not output.strip():
        return {}
    raw_names: List[str] = []
    stripped = output.strip()
    if stripped.startswith(("[", '"')):
        try:
            parsed = json.loads(stripped)
        except ValueError:
            parsed = None
        if isinstance(parsed, str):
            raw_names = [parsed]
        elif isinstance(parsed, list):
            raw_names = [str(item) for item in parsed if isinstance(item, str)]
    if not raw_names:
        raw_names = [line.strip() for line in stripped.splitlines() if line.strip()]

    result: Dict[int, str] = {}
    index = 0
    for name in raw_names:
        cleaned = name.strip()
        if not cleaned or _is_virtual_camera_name(cleaned):
            continue
        result[index] = cleaned
        index += 1
    return result


def _run_camera_probe(command: List[str], timeout: float = 5.0) -> str:
    kwargs: Dict[str, object] = {
        "capture_output": True,
        "text": True,
        "timeout": timeout,
        "check": False,
    }
    if sys.platform == "win32":  # pragma: no cover - Windows only
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(command, **kwargs)  # type: ignore[call-overload]
    except (OSError, subprocess.SubprocessError):
        return ""
    if completed.returncode != 0:
        return ""
    return completed.stdout or ""


def camera_names(
    *,
    system: Optional[str] = None,
    command_output: Optional[str] = None,
    sysfs_root: Optional[Path] = None,
    card_label: str = "MirrorLab",
) -> Dict[int, str]:
    """Return ``{camera_index: human_name}`` for the current OS, best effort.

    Never raises: returns ``{}`` when the OS cannot be queried so callers can
    fall back to ``Camera N``. Tests may inject ``system``, ``command_output``
    or ``sysfs_root``.
    """
    target = system or platform.system()
    if target == "Darwin":
        output = (
            command_output
            if command_output is not None
            else _run_camera_probe(["system_profiler", "SPCameraDataType", "-json"], timeout=5.0)
        )
        return parse_macos_cameras(output)
    if target == "Linux":
        return parse_linux_cameras(sysfs_root, card_label=card_label)
    if target == "Windows":
        if command_output is None:
            ps_script = (
                "Get-CimInstance Win32_PnPEntity "
                "-Filter \"PNPClass='Camera' OR PNPClass='Image'\" "
                "| Select-Object -ExpandProperty Name | ConvertTo-Json"
            )
            output = _run_camera_probe(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                timeout=4.0,
            )
        else:
            output = command_output
        return parse_windows_cameras(output)
    return {}


# --------------------------------------------------------------------------- #
# Streams
# --------------------------------------------------------------------------- #
class CameraStream:
    """Threaded, drop-latest frame source with a uniform interface.

    ``read()`` always returns the most recent frame and never blocks on the
    device, so inference time can exceed the capture interval without adding
    latency. Works for webcams and video files alike.
    """

    def __init__(
        self,
        source: int | str | Path = 0,
        *,
        width: int = 1280,
        height: int = 720,
        fps: int = 30,
        backend: str = "auto",
        mirror: bool = False,
        loop: bool = False,
    ) -> None:
        self.mirror = bool(mirror)
        self.loop = bool(loop)
        self._lock = threading.Lock()
        self._frame: Optional[np.ndarray] = None
        self._seq = 0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._is_file = isinstance(source, (str, Path)) and str(source) != "0"

        if self._is_file:
            path = Path(str(source))
            if not path.exists():
                raise CameraError(f"Video file not found: {path}")
            self.cap = cv2.VideoCapture(str(path))
            if not self.cap.isOpened():
                raise CameraError(f"Could not decode video file: {path}")
            self.info = CameraInfo(
                index=0,
                backend="file",
                width=int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH) or width),
                height=int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or height),
                fps=float(self.cap.get(cv2.CAP_PROP_FPS) or fps),
                source="file",
            )
            log.info("Video file opened: %s", path)
        else:
            self.cap, self.info = open_camera(int(source), width, height, fps, backend)

        self._start_thread()

    # -- lifecycle --------------------------------------------------------- #
    def _start_thread(self) -> None:
        self._thread = threading.Thread(target=self._pump, name="mirrorlab-capture", daemon=True)
        self._thread.start()

    def _pump(self) -> None:
        consecutive_failures = 0
        while not self._stop.is_set():
            ok, frame = self.cap.read()
            if not ok or frame is None:
                if self._is_file and self.loop:
                    self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    continue
                consecutive_failures += 1
                if consecutive_failures > 30:
                    log.warning("Capture stopped: no frames for %d reads.", consecutive_failures)
                    break
                time.sleep(0.01)
                continue
            consecutive_failures = 0
            if self.mirror:
                frame = cv2.flip(frame, 1)
            with self._lock:
                self._frame = frame
                self._seq += 1
            if self._is_file:
                # Pace file playback so it behaves like a live source.
                delay = 1.0 / max(self.info.fps, 1.0)
                time.sleep(delay)

    # -- reading ----------------------------------------------------------- #
    def read(self, timeout: float = 2.0) -> Optional[np.ndarray]:
        """Return the latest frame (a *copy*), or ``None`` if the feed stalled."""
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            with self._lock:
                if self._frame is not None:
                    return self._frame.copy()
            if not self.is_alive:
                return None
            time.sleep(0.002)
        return None

    @property
    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop.is_set()

    @property
    def sequence(self) -> int:
        """How many frames have arrived — useful to avoid re-processing duplicates."""
        with self._lock:
            return self._seq

    def release(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        with suppress(Exception):  # pragma: no cover - the device may already be gone
            self.cap.release()

    def __enter__(self) -> "CameraStream":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.release()

    def __iter__(self):
        while True:
            frame = self.read()
            if frame is None:
                return
            yield frame


class SyntheticSource:
    """Deterministic offline source: no camera, no permissions, no flakiness.

    Renders a moving test pattern with a bouncing ball, a colour ramp, a frame
    counter and a fake hand/finger so that filter, HUD and overlay code can all
    be exercised in CI and in ``mirrorlab demo --offline``.
    """

    def __init__(self, width: int = 1280, height: int = 720, fps: float = 30.0, frame_limit: int = 0) -> None:
        self.width = int(width)
        self.height = int(height)
        self.fps = float(fps)
        self.frame_limit = int(frame_limit)
        self.frame_index = 0
        self.info = CameraInfo(
            index=0,
            backend="synthetic",
            width=self.width,
            height=self.height,
            fps=self.fps,
            source="synthetic",
        )

    def read(self, timeout: float = 0.0) -> Optional[np.ndarray]:
        if self.frame_limit and self.frame_index >= self.frame_limit:
            return None
        return self.render(self.frame_index)

    def render(self, index: int) -> np.ndarray:
        """Produce frame ``index`` — pure function, ideal for snapshot tests."""
        width, height = self.width, self.height
        # Vertical gradient background.
        ramp = np.linspace(24, 96, height, dtype=np.uint8).reshape(height, 1)
        frame = np.repeat(ramp, width, axis=1)
        frame = cv2.merge([frame, np.clip(frame.astype(np.int16) + 8, 0, 255).astype(np.uint8), frame])

        # Scrolling colour bars keep temporal filters honest.
        bar_width = max(width // 16, 1)
        phase = (index * 3) % (bar_width * 2)
        for i in range(0, width // bar_width + 2):
            x0 = i * bar_width - phase
            colour = (
                int(120 + 110 * np.sin(i * 0.7 + index * 0.03)),
                int(120 + 110 * np.sin(i * 0.7 + 2.1)),
                int(120 + 110 * np.sin(i * 0.7 + 4.2)),
            )
            cv2.rectangle(frame, (x0, 0), (x0 + bar_width - 2, height // 3), colour, -1)

        # Bouncing ball for motion / optical-flow sanity checks.
        cx = int(width * (0.5 + 0.35 * np.sin(index * 0.05)))
        cy = int(height * (0.6 + 0.25 * np.cos(index * 0.037)))
        cv2.circle(frame, (cx, cy), max(height // 14, 8), (60, 220, 240), -1)
        cv2.circle(frame, (cx, cy), max(height // 14, 8), (255, 255, 255), 2)

        # Frame counter + a moving focus cross.
        cv2.putText(
            frame,
            f"SYNTHETIC {index:05d}",
            (24, height - 28),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )
        cross_x = int(width * (0.5 + 0.4 * np.sin(index * 0.02)))
        cv2.line(frame, (cross_x - 18, height // 2), (cross_x + 18, height // 2), (255, 255, 255), 1)
        cv2.line(frame, (cross_x, height // 2 - 18), (cross_x, height // 2 + 18), (255, 255, 255), 1)
        self.frame_index = index + 1
        return frame

    def release(self) -> None:  # pragma: no cover - nothing to release
        pass

    @property
    def is_alive(self) -> bool:
        return not self.frame_limit or self.frame_index < self.frame_limit

    def __enter__(self) -> "SyntheticSource":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.release()

    def __iter__(self):
        while True:
            frame = self.read()
            if frame is None:
                return
            yield frame


IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".bmp", ".webp")


class StillImageSource:
    """Serves one image forever, as if it were a camera pointed at a photograph.

    The point is reproducibility: a benchmark or a test that needs a real face in
    frame can use a fixed photo and get the same detections on every run, on every
    machine, with no camera and no permissions. Images that do not match the
    requested aspect ratio are cropped (never stretched), anchored near the top.
    """

    def __init__(self, path: "str | Path", width: int = 1280, height: int = 720, fps: float = 30.0) -> None:
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if image is None:
            raise CameraError(f"Could not read image: {path}")
        src_h, src_w = image.shape[:2]
        scale = max(width / src_w, height / src_h)
        resized = cv2.resize(image, (max(width, round(src_w * scale)), max(height, round(src_h * scale))))
        x0 = (resized.shape[1] - width) // 2
        # Anchor toward the top: in a portrait the face lives in the upper part,
        # and a centred crop of a tall photo would cut it off.
        y0 = int((resized.shape[0] - height) * 0.12)
        self._frame = np.ascontiguousarray(resized[y0 : y0 + height, x0 : x0 + width])
        self._count = 0
        self.info = CameraInfo(
            index=0, backend="image", width=width, height=height, fps=float(fps), source="image"
        )

    def read(self, timeout: float = 0.0) -> Optional[np.ndarray]:
        self._count += 1
        return self._frame.copy()

    @property
    def sequence(self) -> int:
        return self._count

    @property
    def is_alive(self) -> bool:
        return True

    def release(self) -> None:  # pragma: no cover - nothing to release
        pass

    def __enter__(self) -> "StillImageSource":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.release()


VideoFileSource = CameraStream  #: alias kept for readability in user code


def open_source(
    source: int | str | Path | None,
    *,
    width: int = 1280,
    height: int = 720,
    fps: int = 30,
    backend: str = "auto",
    mirror: bool = False,
    synthetic: bool = False,
    synthetic_frames: int = 0,
) -> CameraStream | SyntheticSource | StillImageSource:
    """Factory used by the CLI: pick webcam, video file, still image or synthetic source."""
    if synthetic:
        return SyntheticSource(width=width, height=height, fps=float(fps), frame_limit=synthetic_frames)
    if source is None:
        source = 0
    if isinstance(source, (str, Path)) and Path(str(source)).suffix.lower() in IMAGE_EXTENSIONS:
        return StillImageSource(source, width=width, height=height, fps=float(fps))
    return CameraStream(
        source,
        width=width,
        height=height,
        fps=fps,
        backend=backend,
        mirror=mirror,
        loop=isinstance(source, (str, Path)) and str(source) != "0",
    )


def platform_summary() -> dict:
    """Diagnostics used by ``mirrorlab doctor``."""
    return {
        "platform": platform.system(),
        "platform_release": platform.release(),
        "machine": platform.machine(),
        "python": sys.version.split()[0],
        "opencv": cv2.__version__,
        "opencv_backends": available_backends(),
        "backend_order": backend_priority("auto"),
    }
