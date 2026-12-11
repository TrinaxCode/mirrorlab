"""Reliability of the studio core: the virtual camera keeps sending, whatever fails.

Everything here runs headless and offline with fake sources, sinks and
segmenters. Timing-sensitive tests wait on events or poll with a deadline
instead of sleeping for fixed amounts.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional

import numpy as np
import pytest

import mirrorlab.studio.session as session_module
from mirrorlab.detectors import models as models_module
from mirrorlab.studio.pipeline import StudioPipeline
from mirrorlab.studio.session import DEGRADED_AFTER_FAILURES, StudioSession
from mirrorlab.studio.settings import StudioSettings
from mirrorlab.studio.state import HealthIssue, StudioState
from mirrorlab.studio.vcam import MemorySink, NullSink, OutputError, VCamStatus, _loopback_devices, probe

W, H = 160, 120


def make_settings(**overrides) -> StudioSettings:
    base = {"width": W, "height": H, "fps": 120, "gesture_control": False}
    base.update(overrides)
    return StudioSettings.from_mapping(base)


def scene(value: int = 0) -> np.ndarray:
    ys, xs = np.mgrid[0:H, 0:W]
    frame = np.stack([(xs * 2) % 256, (ys * 3) % 256, (xs + ys) % 256], axis=-1).astype(np.uint8)
    return (frame + np.uint8(value)).astype(np.uint8)


def wait_until(predicate: Callable[[], bool], timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


class FakePerception:
    def __init__(self) -> None:
        self.closed = False

    def process(self, frame, frame_index=None, timestamp_ms=None):
        return None

    def close(self):
        self.closed = True


class FakeSegmenter:
    def __init__(self, available: bool = True, reason: str = "", reason_code: str = "") -> None:
        self.available = available
        self.reason = reason
        self.reason_code = reason_code
        self.degraded = False
        self.closed = False

    def process(self, frame, timestamp_ms):
        height, width = frame.shape[:2]
        mask = np.zeros((height, width), np.float32)
        mask[:, : width // 2] = 1.0
        return mask

    def close(self):
        self.closed = True


class ScriptedSource:
    """A camera that delivers ``frames`` frames (``None`` = forever) then stalls."""

    def __init__(self, frames: Optional[int] = None, value: int = 0) -> None:
        self.frames_left = frames
        self.value = value
        self.reads = 0
        self.released = False

    is_alive = True

    def read(self, timeout: float = 0.0):
        self.reads += 1
        if self.frames_left is not None:
            if self.frames_left <= 0:
                time.sleep(min(timeout, 0.002))
                return None
            self.frames_left -= 1
        return scene(self.value)

    def release(self):
        self.released = True


class HealthRecordingSink(MemorySink):
    """Remembers which health codes were visible when each frame was sent."""

    def __init__(self, keep: int = 400) -> None:
        super().__init__(keep=keep)
        self.state_of: Optional[Callable[[], StudioState]] = None
        self.codes: List[set] = []

    def send(self, frame_bgr):
        super().send(frame_bgr)
        if self.state_of is not None:
            self.codes.append({issue.code for issue in self.state_of().health_snapshot()})


def flaky_pipeline(monkeypatch, fails: Callable[[int], bool]):
    """Replace the session's pipeline with one whose ``process`` raises on chosen calls."""

    class Flaky(StudioPipeline):
        calls = 0

        def process(self, frame, now=None):
            type(self).calls += 1
            if fails(type(self).calls):
                raise RuntimeError("boom")
            return super().process(frame, now)

    monkeypatch.setattr(session_module, "StudioPipeline", Flaky)
    return Flaky


def make_session(settings=None, sink=None, **kwargs) -> StudioSession:
    return StudioSession(
        settings or make_settings(),
        source=kwargs.pop("source", None),
        sink=sink if sink is not None else MemorySink(keep=400),
        synthetic=kwargs.pop("synthetic", True),
        perception=kwargs.pop("perception", FakePerception()),
        segmenter=kwargs.pop("segmenter", FakeSegmenter()),
        **kwargs,
    )


class ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.records: List[logging.LogRecord] = []

    def emit(self, record):
        self.records.append(record)


@pytest.fixture
def session_log():
    handler = ListHandler()
    logger = session_module.log
    previous = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    yield handler
    logger.removeHandler(handler)
    logger.setLevel(previous)


# --------------------------------------------------------------------------- #
# S1.a  Linux loopback detection
# --------------------------------------------------------------------------- #
def make_device(root: Path, node: str, name: str, driver: str = "", uevent: str = "") -> Path:
    entry = root / node
    entry.mkdir(parents=True)
    (entry / "name").write_text(name + "\n", encoding="utf-8")
    if driver or uevent:
        device = root.parent / "devices" / node
        device.mkdir(parents=True)
        if driver:
            target = root.parent / "drivers" / driver
            target.mkdir(parents=True, exist_ok=True)
            os.symlink(target, device / "driver")
        if uevent:
            (device / "uevent").write_text(uevent, encoding="utf-8")
        os.symlink(device, entry / "device")
    return entry


class TestLoopbackDetection:
    def test_the_documented_card_label_is_detected(self, tmp_path):
        root = tmp_path / "video4linux"
        make_device(root, "video10", "MirrorLab")
        make_device(root, "video0", "Integrated Camera: Integrated C")
        assert _loopback_devices(root) == ["/dev/video10"]

    def test_the_card_label_match_ignores_case_and_can_be_configured(self, tmp_path):
        root = tmp_path / "video4linux"
        make_device(root, "video10", "mirrorlab")
        make_device(root, "video11", "Studio Out")
        assert _loopback_devices(root) == ["/dev/video10"]
        assert _loopback_devices(root, card_label="studio out") == ["/dev/video11"]

    def test_generic_loopback_names_still_match(self, tmp_path):
        root = tmp_path / "video4linux"
        make_device(root, "video2", "Dummy video device (0x0000)")
        make_device(root, "video3", "OBS Virtual Camera")
        assert _loopback_devices(root) == ["/dev/video2", "/dev/video3"]

    def test_the_driver_link_identifies_a_loopback_with_any_name(self, tmp_path):
        root = tmp_path / "video4linux"
        make_device(root, "video20", "Meeting Cam", driver="v4l2loopback")
        make_device(root, "video0", "USB Webcam", driver="uvcvideo")
        assert _loopback_devices(root) == ["/dev/video20"]

    def test_the_uevent_driver_identifies_a_loopback(self, tmp_path):
        root = tmp_path / "video4linux"
        make_device(
            root, "video21", "Meeting Cam", uevent="DRIVER=v4l2loopback\nMODALIAS=platform:v4l2loopback\n"
        )
        assert _loopback_devices(root) == ["/dev/video21"]

    def test_a_missing_root_means_no_devices(self, tmp_path):
        assert _loopback_devices(tmp_path / "absent") == []

    def test_probe_reports_ready_after_the_documented_modprobe(self, tmp_path, monkeypatch):
        root = tmp_path / "video4linux"
        make_device(root, "video10", "MirrorLab")
        monkeypatch.setattr("platform.system", lambda: "Linux")
        real_find_spec = importlib.util.find_spec
        monkeypatch.setattr(
            importlib.util,
            "find_spec",
            lambda name, *a: object() if name == "pyvirtualcam" else real_find_spec(name, *a),
        )
        status = probe(sysfs_root=root)
        assert status.ready and status.backend == "v4l2loopback"
        assert any("/dev/video10" in line for line in status.details)
        assert not status.fixes


# --------------------------------------------------------------------------- #
# S1.f  health snapshot on the shared state
# --------------------------------------------------------------------------- #
class TestHealthState:
    def test_starts_healthy_and_reports_and_clears_issues(self):
        state = StudioState()
        assert state.health_snapshot() == ()
        issue = HealthIssue("camera_lost", "error", "The camera stopped sending frames.", "Check the cable.")
        assert state.report_issue(issue) is True
        assert state.report_issue(issue) is False  # unchanged: no-op
        assert state.health_snapshot() == (issue,)
        assert state.clear_issue("camera_lost") is True
        assert state.clear_issue("camera_lost") is False
        assert state.health_snapshot() == ()

    def test_reporting_the_same_code_replaces_the_issue(self):
        state = StudioState()
        state.report_issue(HealthIssue("x", "warning", "first"))
        state.report_issue(HealthIssue("y", "info", "other"))
        state.report_issue(HealthIssue("x", "error", "second"))
        assert [(i.code, i.message) for i in state.health_snapshot()] == [("x", "second"), ("y", "other")]

    def test_issues_are_immutable_and_serialisable(self):
        issue = HealthIssue("model_download_failed", "warning", "no network", "mirrorlab models --download")
        with pytest.raises(dataclasses.FrozenInstanceError):
            issue.code = "other"  # type: ignore[misc]
        assert issue.to_dict() == {
            "code": "model_download_failed",
            "severity": "warning",
            "message": "no network",
            "fix": "mirrorlab models --download",
        }

    def test_health_changes_do_not_count_as_user_changes(self):
        state = StudioState()
        state.report_issue(HealthIssue("x", "warning", "m"))
        assert state.changes == 0

    def test_concurrent_reporters_never_corrupt_the_snapshot(self):
        state = StudioState()
        errors: List[BaseException] = []

        def churn(code: str) -> None:
            try:
                for index in range(300):
                    state.report_issue(HealthIssue(code, "warning", str(index)))
                    snapshot = state.health_snapshot()
                    assert isinstance(snapshot, tuple)
                    state.clear_issue(code)
            except BaseException as exc:  # pragma: no cover - only on failure
                errors.append(exc)

        threads = [threading.Thread(target=churn, args=(f"c{i}",)) for i in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert not errors and state.health_snapshot() == ()


# --------------------------------------------------------------------------- #
# S1.b  per-frame isolation
# --------------------------------------------------------------------------- #
class TestPerFrameIsolation:
    def test_a_failing_frame_repeats_the_last_good_output(self, monkeypatch):
        flaky_pipeline(monkeypatch, lambda call: call > 3)
        session = make_session()
        report = session.run(max_frames=20)
        sink = session.sink
        assert report.frames == 20 and report.camera_frames == 20  # the camera did deliver them
        assert report.pipeline_errors == 17
        assert report.to_dict()["pipeline_errors"] == 17
        good = sink.frames[2]
        assert all(np.array_equal(frame, good) for frame in sink.frames[3:])

    def test_with_a_background_effect_a_failing_frame_is_covered(self, monkeypatch):
        flaky_pipeline(monkeypatch, lambda call: call > 3)
        session = make_session(make_settings(background="blur"))
        session.run(max_frames=12)
        cover = session.pipeline.cover_frame()
        assert all(np.array_equal(frame, cover) for frame in session.sink.frames[3:])

    def test_with_privacy_on_a_failing_frame_is_covered(self, monkeypatch):
        flaky_pipeline(monkeypatch, lambda call: call % 2 == 0)
        session = make_session(make_settings(privacy_on_start=True))
        session.run(max_frames=12)
        cover = session.pipeline.cover_frame()
        assert all(np.array_equal(frame, cover) for frame in session.sink.frames)

    def test_without_any_good_frame_the_output_is_the_cover(self, monkeypatch):
        flaky_pipeline(monkeypatch, lambda call: True)
        session = make_session()
        report = session.run(max_frames=8)
        assert report.frames == 8 and report.pipeline_errors == 8
        cover = session.pipeline.cover_frame()
        assert all(np.array_equal(frame, cover) for frame in session.sink.frames)

    def test_errors_are_logged_with_rate_limiting(self, monkeypatch, session_log):
        flaky_pipeline(monkeypatch, lambda call: True)
        session = make_session()
        session.run(max_frames=60)
        pipeline_warnings = [
            r for r in session_log.records if r.levelno >= logging.WARNING and "pipeline" in r.getMessage()
        ]
        assert 1 <= len(pipeline_warnings) <= 3

    def test_many_consecutive_failures_report_degraded_and_recover(self, monkeypatch):
        failing = range(3, 3 + DEGRADED_AFTER_FAILURES + 2)
        flaky_pipeline(monkeypatch, lambda call: call in failing)
        sink = HealthRecordingSink()
        session = make_session(sink=sink)
        sink.state_of = lambda: session.state
        report = session.run(max_frames=DEGRADED_AFTER_FAILURES + 12)
        assert report.frames == DEGRADED_AFTER_FAILURES + 12  # it kept running
        seen = [i for i, codes in enumerate(sink.codes) if "pipeline_failing" in codes]
        assert seen, "the degraded status was never visible"
        assert seen[0] >= DEGRADED_AFTER_FAILURES  # not before N consecutive failures
        assert "pipeline_failing" not in sink.codes[-1]  # cleared once frames succeed again

    def test_persistent_failure_with_effects_off_switches_to_the_cover(self, monkeypatch):
        flaky_pipeline(monkeypatch, lambda call: call > 3)
        total = DEGRADED_AFTER_FAILURES + 10
        session = make_session()
        session.run(max_frames=total)
        frames, cover = session.sink.frames, session.pipeline.cover_frame()
        assert np.array_equal(frames[10], frames[2])  # a short outage still repeats the last good frame
        assert all(
            np.array_equal(frame, cover) for frame in frames[-5:]
        )  # a long one never freezes the picture

    def test_the_cover_is_dropped_once_frames_succeed_again(self, monkeypatch):
        failing = range(3, 3 + DEGRADED_AFTER_FAILURES + 2)
        flaky_pipeline(monkeypatch, lambda call: call in failing)
        session = make_session()
        session.run(max_frames=DEGRADED_AFTER_FAILURES + 12)
        cover = session.pipeline.cover_frame()
        assert not np.array_equal(session.sink.frames[-1], cover)

    def test_a_failing_snapshot_does_not_drop_the_frame(self, tmp_path, monkeypatch):
        blocker = tmp_path / "not-a-dir"
        blocker.write_text("x", encoding="utf-8")
        session = make_session(snapshot_dir=str(blocker / "sub"))
        session.state.apply_action("snapshot")
        report = session.run(max_frames=5)
        assert report.frames == 5 and report.pipeline_errors == 0


# --------------------------------------------------------------------------- #
# S1.c  non-blocking reopen
# --------------------------------------------------------------------------- #
def live_session(opener: Callable[[], object], sink=None) -> StudioSession:
    session = make_session(make_settings(fps=120), sink=sink, source=0, synthetic=False)
    session._open_source = opener  # type: ignore[method-assign]
    session.stall_seconds = 0.05
    session.reopen_interval = 0.01
    session.reopen_max_interval = 0.02
    return session


def start(session: StudioSession) -> threading.Thread:
    thread = threading.Thread(target=session.run, kwargs={"max_frames": 0}, daemon=True)
    thread.start()
    return thread


def health_codes(session: StudioSession) -> set:
    return {issue.code for issue in session.state.health_snapshot()}


class TestNonBlockingReopen:
    def test_output_keeps_flowing_while_the_camera_reopens(self):
        gate = threading.Event()
        first, second = ScriptedSource(frames=3), ScriptedSource(value=50)
        calls: List[int] = []

        def opener():
            calls.append(1)
            if len(calls) == 1:
                return first
            gate.wait(10)
            return second

        session = live_session(opener)
        thread = start(session)
        try:
            assert wait_until(lambda: len(calls) >= 2), "reopen never started"
            assert wait_until(lambda: first.released), "the stalled camera was not released"
            before = session.sink.count
            assert wait_until(lambda: session.sink.count >= before + 15), "output blocked during reopen"
            assert "camera_lost" in health_codes(session)
            gate.set()
            assert wait_until(lambda: second.reads > 3 and "camera_lost" not in health_codes(session))
            # The cover fades open again, then the new camera's picture flows through.
            assert wait_until(lambda: np.array_equal(session.sink.frames[-1], scene(50)))
        finally:
            gate.set()
            session.stop()
            thread.join(5)
        assert not thread.is_alive()
        assert second.released

    def test_any_exception_during_reopen_is_retried(self):
        good = ScriptedSource(value=80)
        calls: List[int] = []

        def opener():
            calls.append(1)
            if len(calls) == 1:
                return ScriptedSource(frames=2)
            if len(calls) <= 3:
                raise RuntimeError("driver exploded")
            return good

        session = live_session(opener)
        thread = start(session)
        try:
            assert wait_until(lambda: good.reads > 3), "never recovered after generic errors"
            assert len(calls) >= 4
        finally:
            session.stop()
            thread.join(5)
        assert not thread.is_alive() and good.released

    def test_stop_is_bounded_while_a_reopen_hangs_and_nothing_leaks(self):
        gate = threading.Event()
        late = ScriptedSource()
        calls: List[int] = []

        def opener():
            calls.append(1)
            if len(calls) == 1:
                return ScriptedSource(frames=2)
            gate.wait(10)
            return late

        session = live_session(opener)
        thread = start(session)
        assert wait_until(lambda: len(calls) >= 2)
        stopped_at = time.monotonic()
        session.stop()
        thread.join(5)
        assert not thread.is_alive()
        assert time.monotonic() - stopped_at < 4.0
        gate.set()  # the hung open finally returns after the session ended
        assert wait_until(lambda: late.released), "a camera opened after shutdown was leaked"


# --------------------------------------------------------------------------- #
# S1.d  setup failures release everything
# --------------------------------------------------------------------------- #
class TestSetupCleanup:
    def test_a_detector_failure_releases_the_camera(self):
        source = ScriptedSource()
        session = make_session(source=0, synthetic=False)
        session._open_source = lambda: source  # type: ignore[method-assign]

        def broken():
            raise RuntimeError("no detectors")

        session._build_detectors = broken  # type: ignore[method-assign]
        with pytest.raises(RuntimeError, match="no detectors"):
            session.run(max_frames=3)
        assert source.released

    def test_a_pipeline_construction_failure_closes_detectors_and_camera(self, monkeypatch):
        source = ScriptedSource()
        perception, segmenter = FakePerception(), FakeSegmenter()
        session = make_session(source=0, synthetic=False, perception=perception, segmenter=segmenter)
        session._open_source = lambda: source  # type: ignore[method-assign]

        def broken(*args, **kwargs):
            raise ValueError("bad pipeline")

        monkeypatch.setattr(session_module, "StudioPipeline", broken)
        with pytest.raises(ValueError):
            session.run(max_frames=3)
        assert source.released and perception.closed and segmenter.closed

    def test_an_output_failure_releases_the_camera_and_reports_vcam_not_ready(self, monkeypatch):
        class BadSink(NullSink):
            closed = False

            def open(self, width, height, fps):
                raise OutputError("Could not open the virtual camera: busy\n  more lines")

            def close(self):
                self.closed = True

        monkeypatch.setattr(
            session_module,
            "vcam_probe",
            lambda: VCamStatus(
                ready=False, platform="Linux", pyvirtualcam=True, fixes=["sudo modprobe v4l2loopback"]
            ),
        )
        source, sink = ScriptedSource(), BadSink()
        session = make_session(sink=sink, source=0, synthetic=False)
        session._open_source = lambda: source  # type: ignore[method-assign]
        with pytest.raises(OutputError):
            session.run(max_frames=3)
        assert source.released and sink.closed
        issues = {issue.code: issue for issue in session.state.health_snapshot()}
        assert "vcam_not_ready" in issues
        assert "busy" in issues["vcam_not_ready"].message
        assert "modprobe" in issues["vcam_not_ready"].fix


# --------------------------------------------------------------------------- #
# S1.f  the session feeds the health snapshot
# --------------------------------------------------------------------------- #
class TestSessionHealth:
    def test_unavailable_segmentation_is_visible_with_its_reason(self):
        segmenter = FakeSegmenter(available=False, reason="MediaPipe Tasks API unavailable (x)")
        session = make_session(segmenter=segmenter)
        session.run(max_frames=2)
        issues = {issue.code: issue for issue in session.state.health_snapshot()}
        assert "MediaPipe" in issues["segmentation_unavailable"].message

    def test_a_failed_model_download_has_its_own_code(self):
        segmenter = FakeSegmenter(
            available=False, reason="model could not be downloaded", reason_code="model_download_failed"
        )
        session = make_session(segmenter=segmenter)
        session.run(max_frames=2)
        issues = {issue.code: issue for issue in session.state.health_snapshot()}
        assert "model_download_failed" in issues
        assert "models --download" in issues["model_download_failed"].fix

    def test_degraded_segmentation_is_reported_and_cleared(self):
        segmenter = FakeSegmenter()
        sink = HealthRecordingSink()
        session = make_session(make_settings(background="blur"), sink=sink, segmenter=segmenter)
        sink.state_of = lambda: session.state
        original = segmenter.process
        count = {"n": 0}

        def process(frame, stamp):
            count["n"] += 1
            segmenter.degraded = 5 <= count["n"] < 10
            return None if segmenter.degraded else original(frame, stamp)

        segmenter.process = process  # type: ignore[method-assign]
        session.run(max_frames=15)
        assert any("segmentation_degraded" in codes for codes in sink.codes)
        assert "segmentation_degraded" not in sink.codes[-1]

    def test_a_healthy_session_has_no_issues_and_status_exposes_health(self):
        session = make_session()
        session.run(max_frames=3)
        assert session.state.health_snapshot() == ()
        status = session._status()
        assert status["health"] == []
        assert status["gesture"] == "" and status["gesture_progress"] == 0.0


# --------------------------------------------------------------------------- #
# S1.e  stale segmentation masks expire
# --------------------------------------------------------------------------- #
class _Mask:
    def __init__(self, array):
        self._array = array

    def numpy_view(self):
        return self._array


class _Result:
    def __init__(self, array):
        self.confidence_masks = [_Mask(array)]


class ScriptedMediaPipe:
    def __init__(self) -> None:
        self.fail = False

    def segment_for_video(self, image, stamp):
        if self.fail:
            raise RuntimeError("inference failed")
        array = np.zeros((32, 32, 2), np.float32)
        array[:, :16, 1] = 1.0
        return _Result(array)

    def close(self):
        pass


@pytest.fixture
def scripted_segmenter(monkeypatch):
    pytest.importorskip("mediapipe")
    from mirrorlab.detectors import segmentation

    monkeypatch.setattr(segmentation, "ensure_model", lambda *a, **k: None)
    clock = {"t": 100.0}
    segmenter = segmentation.SelfieSegmenter(auto_download=False, clock=lambda: clock["t"])
    inner = ScriptedMediaPipe()
    segmenter._segmenter = inner
    segmenter.available = True
    return segmenter, inner, clock, segmentation


class TestStaleMask:
    frame = np.zeros((32, 32, 3), np.uint8)

    def test_the_last_mask_is_reused_only_for_a_few_failures(self, scripted_segmenter):
        segmenter, inner, _clock, segmentation = scripted_segmenter
        assert segmenter.process(self.frame, 0) is not None
        inner.fail = True
        reused = [
            segmenter.process(self.frame, i) for i in range(1, segmentation.STALE_MASK_MAX_FAILURES + 1)
        ]
        assert all(mask is not None for mask in reused)
        assert not segmenter.degraded
        assert segmenter.process(self.frame, 99) is None
        assert (
            segmenter.degraded and segmenter.consecutive_failures == segmentation.STALE_MASK_MAX_FAILURES + 1
        )

    def test_the_last_mask_expires_after_a_short_time(self, scripted_segmenter):
        segmenter, inner, clock, segmentation = scripted_segmenter
        assert segmenter.process(self.frame, 0) is not None
        inner.fail = True
        clock["t"] += segmentation.STALE_MASK_MAX_AGE + 0.01
        assert segmenter.process(self.frame, 1) is None
        assert segmenter.degraded

    def test_a_good_frame_resets_the_failure_count(self, scripted_segmenter):
        segmenter, inner, _clock, segmentation = scripted_segmenter
        segmenter.process(self.frame, 0)
        inner.fail = True
        for i in range(segmentation.STALE_MASK_MAX_FAILURES + 2):
            segmenter.process(self.frame, i)
        assert segmenter.degraded
        inner.fail = False
        assert segmenter.process(self.frame, 50) is not None
        assert not segmenter.degraded and segmenter.consecutive_failures == 0

    def test_an_empty_result_counts_as_a_failure(self, scripted_segmenter):
        segmenter, inner, _clock, segmentation = scripted_segmenter
        segmenter.process(self.frame, 0)
        inner.segment_for_video = lambda image, stamp: object()  # no masks at all
        results = [segmenter.process(self.frame, i) for i in range(segmentation.STALE_MASK_MAX_FAILURES + 1)]
        assert results[-1] is None and results[0] is not None

    def test_a_stale_mask_makes_the_background_fail_closed(self, scripted_segmenter):
        from mirrorlab.studio.background import BackgroundProcessor

        segmenter, inner, _clock, segmentation = scripted_segmenter
        processor = BackgroundProcessor(mode="green")
        frame = np.full((32, 32, 3), 200, np.uint8)
        processor.apply(frame, segmenter.process(frame, 0))
        inner.fail = True
        for i in range(segmentation.STALE_MASK_MAX_FAILURES + 1):
            processor.apply(frame, segmenter.process(frame, i))
        assert processor.fail_closed_frames == 1

    def test_no_mask_ever_means_none(self, scripted_segmenter):
        segmenter, inner, _clock, _segmentation = scripted_segmenter
        inner.fail = True
        assert segmenter.process(self.frame, 0) is None


class TestSegmentationDegradedFlag:
    frame = np.zeros((32, 32, 3), np.uint8)

    def test_age_alone_never_makes_it_degraded(self, scripted_segmenter):
        segmenter, inner, clock, _segmentation = scripted_segmenter
        segmenter.process(self.frame, 0)
        inner.fail = True
        assert segmenter.process(self.frame, 1) is not None  # reused, still fresh
        clock["t"] += 60.0  # nobody calls process any more
        assert not segmenter.degraded

    def test_reset_clears_it_when_the_segmenter_goes_idle(self, scripted_segmenter):
        segmenter, inner, _clock, segmentation = scripted_segmenter
        segmenter.process(self.frame, 0)
        inner.fail = True
        for i in range(segmentation.STALE_MASK_MAX_FAILURES + 1):
            segmenter.process(self.frame, i)
        assert segmenter.degraded
        segmenter.reset()
        assert not segmenter.degraded and segmenter.consecutive_failures == 0

    def test_background_off_clears_a_degraded_segmenter(self):
        segmenter = FakeSegmenter()
        segmenter.reset = lambda: setattr(segmenter, "degraded", False)  # type: ignore[attr-defined]
        segmenter.degraded = True
        pipeline = StudioPipeline(
            make_settings(background="off"),
            StudioState.from_settings(make_settings()),
            FakePerception(),
            segmenter,
        )
        pipeline.process(scene())
        assert not segmenter.degraded


# --------------------------------------------------------------------------- #
# S1.g  a failing sink does not end the session
# --------------------------------------------------------------------------- #
class FlakySink(MemorySink):
    def __init__(self, fails) -> None:
        super().__init__(keep=400)
        self.calls = 0
        self._fails = fails

    def send(self, frame_bgr):
        self.calls += 1
        if self._fails(self.calls):
            raise RuntimeError("write failed")
        super().send(frame_bgr)


class TestSinkErrors:
    def test_one_send_error_does_not_stop_the_session(self):
        sink = FlakySink(lambda call: call == 3)
        session = make_session(sink=sink)
        report = session.run(max_frames=10)
        assert report.frames >= 9 and report.sink_errors == 1
        assert report.to_dict()["sink_errors"] == 1

    def test_persistent_send_errors_report_and_clear(self):
        failing = range(3, 3 + DEGRADED_AFTER_FAILURES + 2)
        sink = FlakySink(lambda call: call in failing)
        seen = []
        session = make_session(sink=sink)
        orig = sink.send

        def send(frame):
            seen.append({i.code for i in session.state.health_snapshot()})
            orig(frame)

        sink.send = send  # type: ignore[method-assign]
        session.run(max_frames=DEGRADED_AFTER_FAILURES + 12)
        assert any("vcam_send_failing" in codes for codes in seen)
        assert "vcam_send_failing" not in health_codes(session)

    def test_send_errors_are_logged_with_rate_limiting(self, session_log):
        session = make_session(sink=FlakySink(lambda call: True))
        session.run(max_frames=60)
        warnings = [
            r
            for r in session_log.records
            if r.levelno >= logging.WARNING and "virtual camera" in r.getMessage()
        ]
        assert 1 <= len(warnings) <= 3


# --------------------------------------------------------------------------- #
# S1.f  model download failures are remembered
# --------------------------------------------------------------------------- #
class TestModelDownloadErrors:
    def test_a_failed_download_is_remembered_and_a_success_clears_it(self, monkeypatch):
        monkeypatch.setattr(models_module, "find_model", lambda key: None)

        def fail(key, progress=None):
            raise OSError("Could not download the selfie_segmenter model\n  Reason: offline")

        monkeypatch.setattr(models_module, "download_model", fail)
        assert models_module.ensure_model("selfie_segmenter") is None
        assert "offline" in (models_module.last_download_error("selfie_segmenter") or "")

        monkeypatch.setattr(
            models_module, "download_model", lambda key, progress=None: Path("/x/model.tflite")
        )
        assert models_module.ensure_model("selfie_segmenter") == Path("/x/model.tflite")
        assert models_module.last_download_error("selfie_segmenter") is None

    def test_the_segmenter_explains_a_failed_download(self, monkeypatch):
        pytest.importorskip("mediapipe")
        from mirrorlab.detectors import segmentation

        monkeypatch.setattr(segmentation, "ensure_model", lambda *a, **k: None)
        monkeypatch.setattr(segmentation, "last_download_error", lambda key: "Reason: offline")
        segmenter = segmentation.SelfieSegmenter(auto_download=True)
        assert not segmenter.available
        assert segmenter.reason_code == "model_download_failed"
        assert "offline" in segmenter.reason

    def test_a_model_that_is_simply_not_cached_has_its_own_code(self, monkeypatch):
        pytest.importorskip("mediapipe")
        from mirrorlab.detectors import segmentation

        monkeypatch.setattr(segmentation, "ensure_model", lambda *a, **k: None)
        monkeypatch.setattr(segmentation, "last_download_error", lambda key: None)
        segmenter = segmentation.SelfieSegmenter(auto_download=False)
        assert segmenter.reason_code == "model_missing"


class TestSegmenterModelSetting:
    def test_session_builds_the_segmenter_with_the_configured_model(self, monkeypatch):
        from mirrorlab.detectors import segmentation

        seen = {}

        class RecordingSegmenter:
            available = True
            reason = ""

            def __init__(self, *args, **kwargs):
                seen.update(kwargs)

        monkeypatch.setattr(segmentation, "SelfieSegmenter", RecordingSegmenter)
        settings = dataclasses.replace(make_settings(), segmentation_model="multiclass")
        session = StudioSession(
            settings,
            source=None,
            sink=MemorySink(keep=4),
            synthetic=True,
            perception=FakePerception(),
        )
        _, segmenter = session._build_detectors()
        assert isinstance(segmenter, RecordingSegmenter)
        assert seen["model_key"] == "multiclass"
