"""A running studio: camera in, virtual camera out, until told to stop.

The session owns everything with a lifetime: the capture source, the perception
engine, the output sink, the control channel and the optional preview window. It
is written around three operational rules:

1. **Steady output.** Video-call apps treat a virtual camera that stops sending
   as a frozen or dead camera. The session keeps sending at the target frame
   rate; if no new camera frame has arrived it repeats the last output.
2. **No silent freeze.** If the camera stalls, the output becomes the privacy
   cover (not the last picture of you), and the session tries to reopen the
   camera until it is back or the user stops it. Reopening runs on a background
   thread with backoff, so a driver that hangs never stops the output.
3. **One bad frame is one bad frame.** If the pipeline raises, the session sends
   the last good output (or the cover, when privacy or a background effect is
   on, so the raw camera picture is never shown) and carries on. Problems the
   user should know about are published as :attr:`StudioState.health`.
4. **Clean shutdown.** Ctrl-C, SIGTERM, ``ctl quit`` and ``q`` in the preview
   all end the loop through the same path, which releases the camera, closes
   the virtual device and removes the control file.
"""

from __future__ import annotations

import signal
import threading
import time
from collections import defaultdict, deque
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

import cv2
import numpy as np

from ..camera import open_source
from ..config import Config
from ..utils.logging import get_logger
from .control import ControlServer
from .perception import AsyncPerception
from .pipeline import FrameResult, StudioPipeline
from .settings import StudioSettings
from .state import HealthIssue, StudioState
from .vcam import FrameSink, NullSink, OutputError
from .vcam import probe as vcam_probe

__all__ = ["LatencyStats", "SessionReport", "StudioSession"]

log = get_logger("studio.session")

#: Seconds without a new camera frame before the output switches to the cover.
STALL_SECONDS = 1.5
#: Seconds between attempts to reopen a lost camera (the first retry delay).
REOPEN_INTERVAL = 3.0
#: Upper bound for the reopen backoff, which doubles after every failed attempt.
REOPEN_MAX_INTERVAL = 30.0
#: Seconds shutdown waits for a reopen thread stuck inside a camera driver.
REOPEN_JOIN_TIMEOUT = 2.0
#: Seconds between two log lines about the same recurring per-frame error.
ERROR_LOG_INTERVAL = 5.0
#: Consecutive pipeline failures after which the session reports itself degraded.
DEGRADED_AFTER_FAILURES = 30
#: Consecutive failed sends after which the session reports the virtual camera as failing.
SINK_FAILING_AFTER = 30


def _release(source: Any) -> None:
    """Release a capture source, never raising."""
    closer = getattr(source, "release", None)
    if callable(closer):
        try:
            closer()
        except Exception as exc:  # the device may already be gone
            log.debug("source release failed: %s", exc)


class _RateLimitedLog:
    """Logs a recurring error once per ``interval`` seconds, with a suppressed count."""

    def __init__(
        self, interval: float = ERROR_LOG_INTERVAL, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.interval = float(interval)
        self._clock = clock
        self._last: Dict[str, float] = {}
        self._suppressed: Dict[str, int] = defaultdict(int)

    def warning(self, key: str, message: str, *args: Any) -> None:
        now = self._clock()
        last = self._last.get(key)
        if last is not None and now - last < self.interval:
            self._suppressed[key] += 1
            return
        self._last[key] = now
        suppressed = self._suppressed.pop(key, 0)
        if suppressed:
            message += " (%d similar messages suppressed)"
            args = (*args, suppressed)
        log.warning(message, *args)


class _Reopener:
    """Reopens a lost camera on a background thread so the output loop never waits.

    The loop hands over the stalled source with :meth:`start`; the thread releases
    it, then calls ``opener`` until it succeeds, waiting ``interval`` seconds after
    the first failure and doubling up to ``max_interval``. The new source is picked
    up with :meth:`take`. :meth:`close` stops retrying, waits a bounded time, and
    guarantees that a source opened after the session ended is released, not leaked.
    """

    def __init__(self, opener: Callable[[], Any], interval: float, max_interval: float) -> None:
        self._opener = opener
        self._interval = max(0.0, float(interval))
        self._max_interval = max(self._interval, float(max_interval))
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._closed = False
        self._result: Any = None
        self._thread: Optional[threading.Thread] = None
        self.failures = 0

    @property
    def busy(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def start(self, stalled: Any) -> None:
        if self.busy:
            return
        self._thread = threading.Thread(
            target=self._run, args=(stalled,), name="mirrorlab-camera-reopen", daemon=True
        )
        self._thread.start()

    def take(self) -> Any:
        """The reopened source, once, or ``None`` while there is none."""
        with self._lock:
            source, self._result = self._result, None
        return source

    def _run(self, stalled: Any) -> None:
        log.warning("camera stalled; trying to reopen it")
        _release(stalled)
        delay = self._interval
        while not self._wake.is_set():
            try:
                source = self._opener()
                if source is None:
                    raise RuntimeError("the camera opener returned nothing")
            except Exception as exc:  # any driver failure: retry, never crash
                self.failures += 1
                log.warning("reopen failed (%s: %s); retrying in %.1fs", type(exc).__name__, exc, delay)
                if self._wake.wait(delay):
                    return
                delay = min(max(delay * 2.0, 0.001), self._max_interval)
                continue
            with self._lock:
                if not self._closed:
                    self._result = source
                    log.info("camera reopened")
                    return
            _release(source)  # the session ended while the driver was opening it
            return

    def close(self, timeout: float = REOPEN_JOIN_TIMEOUT) -> None:
        with self._lock:
            self._closed = True
            pending, self._result = self._result, None
        self._wake.set()
        if pending is not None:
            _release(pending)
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
            if thread.is_alive():
                log.warning("camera reopen is stuck in the driver; leaving it to finish in the background")


class LatencyStats:
    """Rolling per-stage timings with percentiles. Cheap enough to leave on."""

    def __init__(self, window: int = 600) -> None:
        self._samples: Dict[str, Deque[float]] = defaultdict(lambda: deque(maxlen=window))

    def record(self, stage: str, milliseconds: float) -> None:
        self._samples[stage].append(float(milliseconds))

    def percentile(self, stage: str, q: float) -> float:
        samples = self._samples.get(stage)
        if not samples:
            return 0.0
        return float(np.percentile(np.fromiter(samples, dtype=np.float64), q))

    def summary(self) -> Dict[str, Dict[str, float]]:
        return {
            stage: {"p50": round(self.percentile(stage, 50), 2), "p95": round(self.percentile(stage, 95), 2)}
            for stage in self._samples
        }


@dataclass
class SessionReport:
    """What happened during a session. ``mirrorlab cam --report`` prints this."""

    frames: int = 0
    seconds: float = 0.0
    repeated: int = 0
    camera_frames: int = 0
    stalls: int = 0
    fail_closed_frames: int = 0
    #: Frames whose pipeline raised; the previous output or the cover was sent instead.
    pipeline_errors: int = 0
    #: Frames the output device refused; the session kept running.
    sink_errors: int = 0
    device: str = ""
    latency: Dict[str, Dict[str, float]] = field(default_factory=dict)

    @property
    def fps(self) -> float:
        return self.frames / self.seconds if self.seconds > 0 else 0.0

    @property
    def camera_fps(self) -> float:
        """Distinct frames the camera delivered per second (not the output rate)."""
        return self.camera_frames / self.seconds if self.seconds > 0 else 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "frames": self.frames,
            "seconds": round(self.seconds, 2),
            "fps": round(self.fps, 2),
            "camera_fps": round(self.camera_fps, 2),
            "repeated_frames": self.repeated,
            "camera_stalls": self.stalls,
            "fail_closed_frames": self.fail_closed_frames,
            "pipeline_errors": self.pipeline_errors,
            "sink_errors": self.sink_errors,
            "device": self.device,
            "latency_ms": self.latency,
        }


class StudioSession:
    """Run the studio until stopped.

    Args:
        settings: Validated studio settings.
        config: General MirrorLab config (camera index, resolution, detector thresholds).
        source: Camera index, video file or image path. ``None`` means camera 0.
        sink: Where output frames go. Defaults to a :class:`NullSink`.
        preview: Show a local window with the output and a small status bar.
        control: Start the local control channel for ``mirrorlab ctl``.
        synthetic: Use the built-in synthetic source instead of a camera.
        perception: Inject a perception engine (tests). ``None`` builds the real one.
        segmenter: Inject a segmenter (tests). ``None`` builds the real one.
        snapshot_dir: Where ``snapshot`` actions write their PNG.
        frame_callback: Called on the session thread with every output frame, so a
            window can draw what the other end of the call is seeing. It must be quick
            and must not mutate the array.
    """

    def __init__(
        self,
        settings: StudioSettings,
        config: Optional[Config] = None,
        source: "int | str | Path | None" = None,
        sink: Optional[FrameSink] = None,
        *,
        preview: bool = False,
        control: bool = False,
        synthetic: bool = False,
        perception: Any = None,
        segmenter: Any = None,
        snapshot_dir: "str | Path" = "captures",
        frame_callback: Optional[Callable[[np.ndarray], None]] = None,
    ) -> None:
        self.settings = settings
        self.config = config or Config()
        self.source_spec = source
        self.sink: FrameSink = sink or NullSink()
        self.preview = bool(preview)
        self.control_enabled = bool(control)
        self.synthetic = bool(synthetic)
        self.snapshot_dir = snapshot_dir
        self._frame_callback = frame_callback

        self.stats = LatencyStats()
        self.state = StudioState.from_settings(settings)
        self._stop = threading.Event()
        self._injected_perception = perception
        self._injected_segmenter = segmenter
        self._source: Any = None
        self.pipeline: Optional[StudioPipeline] = None
        self._control: Optional[ControlServer] = None
        self._fps_now = 0.0
        self._detectors: Optional[Tuple[Any, Any]] = None
        self._reopener: Optional[_Reopener] = None
        self._errors = _RateLimitedLog()
        #: Tunables, read when :meth:`run` starts (tests shorten them).
        self.stall_seconds = STALL_SECONDS
        self.reopen_interval = REOPEN_INTERVAL
        self.reopen_max_interval = REOPEN_MAX_INTERVAL

    # ------------------------------------------------------------------ #
    def stop(self) -> None:
        self._stop.set()

    def _open_source(self) -> Any:
        return open_source(
            self.source_spec,
            width=self.settings.width,
            height=self.settings.height,
            fps=self.settings.fps,
            backend=self.config.camera_backend,
            mirror=self.config.mirror,
            synthetic=self.synthetic,
        )

    def _build_detectors(self) -> Tuple[Any, Any]:
        perception, segmenter = self._injected_perception, self._injected_segmenter
        if perception is None:
            from ..detectors.engine import PerceptionEngine

            overrides = {
                "enable_hands": self.settings.gesture_control,
                "max_faces": 4 if self.state.auto_frame else 1,
            }
            engine = PerceptionEngine(self.config.with_overrides(**overrides))
            engine.hand_idle_stride = 3
            engine.warm_up(self.settings.analysis_width, round(self.settings.analysis_width * 9 / 16))
            if not engine.face_available:
                log.warning(
                    "No face detector is available: auto-framing, studio light and the away "
                    "detector are inactive. Run `mirrorlab doctor`."
                )
            perception = AsyncPerception(engine, max_fps=self.settings.perception_fps)
        if segmenter is None:
            from ..detectors.segmentation import SelfieSegmenter

            segmenter = SelfieSegmenter(feather=3, model_key=self.settings.segmentation_model)
            if not segmenter.available:
                log.warning(
                    "Person segmentation is unavailable (%s). Background effects will blur the whole "
                    "frame instead of passing your room through.",
                    segmenter.reason,
                )
        return perception, segmenter

    # ------------------------------------------------------------------ #
    def run(self, max_frames: int = 0) -> SessionReport:
        """Process frames until stopped, the source ends, or ``max_frames`` is reached."""
        settings = self.settings
        report = SessionReport()
        self._install_signal_handlers()
        self._reopener = _Reopener(
            lambda: self._open_source(), self.reopen_interval, self.reopen_max_interval
        )
        started: Optional[float] = None

        # Everything that acquires a resource is inside the try, so a failure at
        # any setup step still releases the camera, the detectors and the sink.
        try:
            self._source = self._open_source()

            perception, segmenter = self._build_detectors()
            self._detectors = (perception, segmenter)
            self._report_segmentation(segmenter)
            self.pipeline = StudioPipeline(settings, self.state, perception, segmenter)
            self.state = self.pipeline.state  # the pipeline reconciles `replace` availability

            self._open_sink()
            report.device = getattr(self.sink, "device", "")

            if self.control_enabled:
                self._control = ControlServer(self.state, status=self._status, on_quit=self.stop)
                self._control.start()

            preview_ok = self.preview
            period = 1.0 / settings.fps
            started = time.perf_counter()
            next_tick = started
            last_seq = -1
            last_output: Optional[np.ndarray] = None
            last_frame_at = started
            next_reopen = 0.0
            was_stalled = False
            consecutive_errors = 0
            consecutive_send_errors = 0
            segmentation_degraded = False
            frames_in_second, second_start = 0, started
            finite = self.synthetic or isinstance(self.source_spec, (str, Path))

            while not self._stop.is_set():
                if max_frames and report.frames >= max_frames:
                    break
                now = time.perf_counter()

                reopened = self._reopener.take()
                if reopened is not None:
                    self._source = reopened
                    last_seq = -1
                    next_reopen = now + self.reopen_interval

                source = self._source
                t_read = now
                frame: Optional[np.ndarray] = None
                fresh = False
                if source is not None:  # None while a reopen is in flight
                    try:
                        seq = getattr(source, "sequence", None)
                        fresh = seq is None or seq != last_seq
                        frame = source.read(timeout=period) if fresh else None
                    except Exception as exc:  # a broken driver is a stall, not a crash
                        self._errors.warning("read", "camera read failed (%s: %s)", type(exc).__name__, exc)
                        seq, fresh, frame = None, False, None

                if frame is None and fresh and finite and not getattr(source, "is_alive", True):
                    break  # a finite source ended
                if frame is not None:
                    last_frame_at = time.perf_counter()
                    if seq is not None:
                        last_seq = seq
                    self.stats.record("read", (last_frame_at - t_read) * 1000.0)
                    report.camera_frames += 1

                    try:
                        result = self.pipeline.process(frame)
                    except Exception as exc:  # one bad frame must never stop the camera
                        report.pipeline_errors += 1
                        consecutive_errors += 1
                        if report.pipeline_errors == 1:
                            log.debug("first frame pipeline failure", exc_info=True)
                        self._errors.warning(
                            "pipeline", "frame pipeline failed (%s: %s)", type(exc).__name__, exc
                        )
                        last_output = self._failure_output(last_output, consecutive_errors)
                        if consecutive_errors == DEGRADED_AFTER_FAILURES:
                            self.state.report_issue(
                                HealthIssue(
                                    "pipeline_failing",
                                    "error",
                                    f"The last {consecutive_errors} frames failed to process "
                                    f"({type(exc).__name__}: {exc}); the camera is showing a still or the cover.",
                                    "Turn effects off one at a time to find the culprit, "
                                    "or run `mirrorlab doctor`.",
                                )
                            )
                    else:
                        if consecutive_errors >= DEGRADED_AFTER_FAILURES:
                            self.state.clear_issue("pipeline_failing")
                        consecutive_errors = 0
                        for stage, ms in result.timings_ms.items():
                            self.stats.record(stage, ms)
                        last_output = result.output
                        self.stats.record("total", (time.perf_counter() - now) * 1000.0)
                        self._after_frame(result)
                    segmentation_degraded = self._report_segmentation_quality(segmentation_degraded)
                elif last_output is not None:
                    report.repeated += 1

                # Camera lost: never keep showing the last picture of the user.
                if (time.perf_counter() - last_frame_at) > self.stall_seconds:
                    if not was_stalled:
                        report.stalls += 1
                        was_stalled = True
                        self.state.report_issue(
                            HealthIssue(
                                "camera_lost",
                                "error",
                                "The camera stopped sending frames; the output is covered while "
                                "MirrorLab reopens it.",
                                "Check that the camera is connected and not in use by another app.",
                            )
                        )
                    last_output = self._cover()
                    if self._source is not None and not self._reopener.busy and now >= next_reopen:
                        stalled, self._source = self._source, None
                        self._reopener.start(stalled)
                else:
                    if was_stalled:
                        self.state.clear_issue("camera_lost")
                    was_stalled = False

                if last_output is not None:
                    t_send = time.perf_counter()
                    try:
                        self.sink.send(last_output)
                    except Exception as exc:  # a failed write is one lost frame, not the session
                        report.sink_errors += 1
                        consecutive_send_errors += 1
                        self._errors.warning(
                            "send",
                            "virtual camera write failed (%s: %s)",
                            type(exc).__name__,
                            exc,
                        )
                        if consecutive_send_errors == SINK_FAILING_AFTER:
                            self.state.report_issue(
                                HealthIssue(
                                    "vcam_send_failing",
                                    "error",
                                    f"The last {consecutive_send_errors} frames could not be written to "
                                    f"the virtual camera ({type(exc).__name__}: {exc}).",
                                    "Check that the virtual camera is still available, or restart MirrorLab.",
                                )
                            )
                    else:
                        if consecutive_send_errors >= SINK_FAILING_AFTER:
                            self.state.clear_issue("vcam_send_failing")
                        consecutive_send_errors = 0
                    self.stats.record("send", (time.perf_counter() - t_send) * 1000.0)
                    report.frames += 1
                    frames_in_second += 1
                    if self._frame_callback is not None:
                        self._notify_frame(last_output)

                if preview_ok and last_output is not None:
                    preview_ok = self._show_preview(last_output)

                tick = time.perf_counter()
                if tick - second_start >= 1.0:
                    self._fps_now = frames_in_second / (tick - second_start)
                    frames_in_second, second_start = 0, tick

                next_tick += period
                delay = next_tick - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
                else:
                    next_tick = time.perf_counter()  # we are behind; do not try to catch up
        finally:
            if started is not None:
                report.seconds = time.perf_counter() - started
            report.latency = self.stats.summary()
            if self.pipeline is not None:
                report.fail_closed_frames = self.pipeline.background.fail_closed_frames
            self._shutdown()
        return report

    def _open_sink(self) -> None:
        settings = self.settings
        try:
            self.sink.open(settings.width, settings.height, settings.fps)
        except OutputError as exc:
            fixes: List[str] = []
            try:
                fixes = list(vcam_probe().fixes)
            except Exception as probe_exc:  # diagnosis must not hide the real error
                log.debug("virtual camera probe failed: %s", probe_exc)
            lines = [line.strip() for line in str(exc).splitlines() if line.strip()]
            self.state.report_issue(
                HealthIssue(
                    "vcam_not_ready",
                    "error",
                    lines[0] if lines else "The virtual camera could not be opened.",
                    "; ".join(fixes) if fixes else "Run `mirrorlab doctor` for a full check.",
                )
            )
            raise

    def _cover(self) -> np.ndarray:
        """The privacy cover; a black frame if even drawing the cover fails."""
        try:
            return self.pipeline.cover_frame()  # type: ignore[union-attr]
        except Exception as exc:
            self._errors.warning("cover", "drawing the cover failed (%s); sending black", exc)
            return np.zeros((self.settings.height, self.settings.width, 3), dtype=np.uint8)

    def _failure_output(self, last_output: Optional[np.ndarray], consecutive_errors: int = 1) -> np.ndarray:
        """What to send for a frame whose pipeline raised.

        The last good output is reused only when nothing is supposed to be hidden
        and the outage is short. With privacy or a background effect on, or after
        :data:`DEGRADED_AFTER_FAILURES` failures in a row, the cover is sent: the
        raw frame is never an option, and a still must not freeze the call forever.
        """
        snapshot = self.state.snapshot()
        if (
            last_output is None
            or consecutive_errors >= DEGRADED_AFTER_FAILURES
            or snapshot["privacy"]
            or snapshot["background"] != "off"
        ):
            return self._cover()
        return last_output

    def _report_segmentation(self, segmenter: Any) -> None:
        """Publish why person segmentation is unavailable, if it is."""
        if segmenter is None or getattr(segmenter, "available", False):
            return
        reason = str(getattr(segmenter, "reason", "") or "unknown reason")
        if getattr(segmenter, "reason_code", "") == "model_download_failed":
            issue = HealthIssue(
                "model_download_failed",
                "warning",
                f"The person segmentation model could not be downloaded ({reason}). "
                "Background effects blur the whole frame.",
                "Check your connection, then run `mirrorlab models --download selfie_segmenter`.",
            )
        else:
            issue = HealthIssue(
                "segmentation_unavailable",
                "warning",
                f"Person segmentation is unavailable ({reason}). Background effects blur the whole frame.",
                "Run `mirrorlab doctor` to see what is missing.",
            )
        self.state.report_issue(issue)

    def _report_segmentation_quality(self, was_degraded: bool) -> bool:
        """Publish or clear ``segmentation_degraded``; returns the current value."""
        segmenter = self.pipeline.segmenter if self.pipeline is not None else None
        degraded = bool(getattr(segmenter, "degraded", False))
        if degraded == was_degraded:
            return degraded
        if degraded:
            error = str(getattr(segmenter, "last_error", "") or "inference failed")
            self.state.report_issue(
                HealthIssue(
                    "segmentation_degraded",
                    "warning",
                    f"Person segmentation keeps failing ({error}); the whole background is hidden until it recovers.",
                    "If it persists, restart the camera or run `mirrorlab doctor`.",
                )
            )
        else:
            self.state.clear_issue("segmentation_degraded")
        return degraded

    # ------------------------------------------------------------------ #
    def _after_frame(self, result: FrameResult) -> None:
        if self.state.take_snapshot_request():
            try:
                self._save_snapshot(result.output)
            except Exception as exc:  # a full disk must not cost a frame
                log.warning("could not save the snapshot: %s", exc)

    def _save_snapshot(self, frame: np.ndarray) -> None:
        directory = Path(self.snapshot_dir)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / time.strftime("mirrorlab-%Y%m%d-%H%M%S.png")
        if cv2.imwrite(str(path), frame):
            log.info("snapshot saved: %s", path)
        else:  # pragma: no cover - disk full or unwritable
            log.warning("could not write snapshot to %s", path)

    def _notify_frame(self, output: np.ndarray) -> None:
        try:
            self._frame_callback(output)  # type: ignore[misc]
        except Exception as exc:  # a broken window must never stop the camera
            log.debug("frame callback failed: %s", exc)
            self._frame_callback = None

    def _status(self) -> Dict[str, Any]:
        pipeline = self.pipeline
        controller = pipeline.controller if pipeline is not None else None
        return {
            "fps": round(self._fps_now, 1),
            "device": getattr(self.sink, "device", ""),
            "resolution": f"{self.settings.width}x{self.settings.height}",
            "health": [issue.to_dict() for issue in self.state.health_snapshot()],
            # The hand pose being held right now and how far through its hold time it is
            # (0..1), so a window can show that a hand is seen and when it will fire.
            "gesture": controller.pending if controller is not None else "",
            "gesture_progress": round(float(controller.last_progress), 2) if controller is not None else 0.0,
        }

    def _show_preview(self, output: np.ndarray) -> bool:
        """Draw the local preview. Returns ``False`` if no window is possible."""
        view = output.copy()
        state = self.state.snapshot()
        label = (
            f"bg:{state['background']}  frame:{'on' if state['auto_frame'] else 'off'}  "
            f"light:{'on' if state['studio_light'] else 'off'}  "
            f"{'PRIVACY' if state['privacy'] else 'live'}  {self._fps_now:4.1f} fps"
        )
        cv2.rectangle(view, (0, 0), (view.shape[1], 30), (24, 24, 24), -1)
        cv2.putText(view, label, (10, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (220, 220, 220), 1, cv2.LINE_AA)
        if self.pipeline is not None and self.pipeline.controller.last_progress > 0:
            self.pipeline.controller.draw_ring(
                view, (view.shape[1] - 70, 100), 36, label=self.pipeline.controller.pending
            )
        try:
            cv2.imshow("MirrorLab Studio  (q quit, p privacy, b background, f framing, l light)", view)
            key = cv2.waitKey(1) & 0xFF
        except cv2.error as exc:
            log.warning("no preview window available (%s); continuing without one", exc)
            return False
        actions = {
            ord("p"): "privacy",
            ord("b"): "background_next",
            ord("f"): "framing",
            ord("l"): "light",
            ord("s"): "snapshot",
            ord("t"): "reaction:thumbs_up",
            ord("h"): "reaction:love",
        }
        if key in (ord("q"), 27):
            self.stop()
        elif key in actions:
            self.state.apply_action(actions[key])
        return True

    def _install_signal_handlers(self) -> None:
        def handler(signum: int, _frame: object) -> None:
            log.info("signal %d received, stopping", signum)
            self.stop()

        for name in ("SIGINT", "SIGTERM"):
            sig = getattr(signal, name, None)
            if sig is None:
                continue
            with suppress(ValueError):  # not in the main thread (tests): the caller uses stop()
                signal.signal(sig, handler)

    def _shutdown(self) -> None:
        if self._control is not None:
            self._control.stop()
            self._control = None
        if self._reopener is not None:
            self._reopener.close()  # bounded; releases a source it opened too late
        if self.pipeline is not None:
            self.pipeline.close()
        elif self._detectors is not None:  # the pipeline was never built: close them here
            for component in self._detectors:
                closer = getattr(component, "close", None)
                if callable(closer):
                    try:
                        closer()
                    except Exception as exc:  # pragma: no cover - teardown only
                        log.debug("detector close failed: %s", exc)
        self._detectors = None
        source, self._source = self._source, None
        _release(source)
        try:
            self.sink.close()
        except Exception as exc:  # pragma: no cover - teardown only
            log.debug("sink close failed: %s", exc)
        if self.preview:
            with suppress(cv2.error):  # headless OpenCV builds have no windows
                cv2.destroyAllWindows()


def describe_report(report: SessionReport) -> List[str]:
    """Human-readable lines for the end-of-session summary."""
    lines = [
        f"{report.frames} frames in {report.seconds:.1f}s ({report.fps:.1f} fps)"
        + (f" -> {report.device}" if report.device else ""),
    ]
    order = ["read", "perceive", "light", "background", "frame", "send", "total"]
    for stage in order:
        stats = report.latency.get(stage)
        if stats:
            lines.append(f"  {stage:<11} p50 {stats['p50']:6.2f} ms   p95 {stats['p95']:6.2f} ms")
    if report.camera_frames and report.camera_fps < report.fps * 0.8:
        lines.append(
            f"  camera delivered {report.camera_fps:.1f} fps; {report.repeated} output frames were repeated.\n"
            "  Webcams drop their frame rate in dim light: try a brighter room, or --fps lower."
        )
    if report.stalls:
        lines.append(f"  camera stalled {report.stalls} time(s); output was covered meanwhile")
    if report.fail_closed_frames:
        lines.append(
            f"  {report.fail_closed_frames} frames blurred whole because person segmentation was unavailable"
        )
    return lines
