"""Portable tests for the experimental Windows native camera transport."""

from __future__ import annotations

import struct

import numpy as np
import pytest

from mirrorlab.studio import mfcam
from mirrorlab.studio.vcam import OutputError


def test_header_round_trip():
    header = mfcam.Header(width=640, height=480, fps=30, stride=2560)
    assert mfcam.unpack_header(mfcam.pack_header(header)) == header
    assert len(mfcam.pack_header(header)) == 64


@pytest.mark.parametrize("offset,value", [(0, b"NOPE"), (4, struct.pack("<I", 2))])
def test_header_rejects_incompatible_protocol(offset, value):
    data = bytearray(mfcam.pack_header(mfcam.Header()))
    data[offset : offset + 4] = value
    with pytest.raises(ValueError):
        mfcam.unpack_header(data)


def test_writer_commits_even_sequence_and_bgra():
    memory = bytearray(mfcam.MAPPING_SIZE)
    writer = mfcam.SharedFrameWriter(memory, 2, 2, 30, clock=lambda: 1234)
    frame = np.array([[[1, 2, 3], [4, 5, 6]], [[7, 8, 9], [10, 11, 12]]], dtype=np.uint8)
    writer.send(frame)
    header = mfcam.unpack_header(memory)
    assert header.sequence == 2
    assert header.heartbeat_ms == 1234
    assert header.stride == 8
    assert memory[64:80] == bytes([1, 2, 3, 255, 4, 5, 6, 255, 7, 8, 9, 255, 10, 11, 12, 255])
    writer.send(frame)
    assert mfcam.unpack_header(memory).sequence == 4
    writer.close()
    assert mfcam.unpack_header(memory).heartbeat_ms == 0


@pytest.mark.parametrize(
    "frame", [np.zeros((2, 3, 3), np.uint8), np.zeros((2, 2, 4), np.uint8), np.zeros((2, 2, 3), np.float32)]
)
def test_writer_validates_frame_before_mutating(frame):
    memory = bytearray(mfcam.MAPPING_SIZE)
    writer = mfcam.SharedFrameWriter(memory, 2, 2, 30)
    before = bytes(memory)
    with pytest.raises(ValueError):
        writer.send(frame)
    assert bytes(memory) == before


@pytest.mark.parametrize("width,height,fps", [(0, 2, 30), (1921, 1080, 30), (640, 1081, 30), (640, 480, 0)])
def test_writer_rejects_invalid_dimensions(width, height, fps):
    with pytest.raises(ValueError):
        mfcam.SharedFrameWriter(bytearray(mfcam.MAPPING_SIZE), width, height, fps)


def test_writer_rejects_short_or_read_only_buffer():
    with pytest.raises(ValueError):
        mfcam.SharedFrameWriter(bytearray(64), 2, 2, 30)
    with pytest.raises(ValueError):
        mfcam.SharedFrameWriter(bytes(mfcam.MAPPING_SIZE), 2, 2, 30)


def test_non_windows_probe_and_sink(monkeypatch):
    monkeypatch.setattr(mfcam.sys, "platform", "darwin")
    available, reason = mfcam.probe_native()
    assert not available
    assert "Windows 11" in reason
    with pytest.raises(OutputError, match="Windows 11"):
        mfcam.WindowsVirtualCameraSink().open(640, 480, 30)


def test_sink_requires_open():
    with pytest.raises(OutputError, match="open"):
        mfcam.WindowsVirtualCameraSink().send(np.zeros((2, 2, 3), np.uint8))


def test_sequence_is_odd_until_payload_is_complete(monkeypatch):
    memory = bytearray(mfcam.MAPPING_SIZE)
    writer = mfcam.SharedFrameWriter(memory, 2, 2, 30)
    sequence = mfcam._SEQUENCE
    observed = []

    class ObserveCommit:
        def pack_into(self, buffer, offset, value):
            observed.append(mfcam.unpack_header(buffer).sequence)
            assert bytes(buffer[64:68]) == bytes([1, 1, 1, 255])
            sequence.pack_into(buffer, offset, value)

    monkeypatch.setattr(mfcam, "_SEQUENCE", ObserveCommit())
    writer.send(np.ones((2, 2, 3), np.uint8))
    assert observed == [1]
    assert mfcam.unpack_header(memory).sequence == 2


def test_writer_handles_non_contiguous_input_and_close_is_idempotent():
    memory = bytearray(mfcam.MAPPING_SIZE)
    writer = mfcam.SharedFrameWriter(memory, 2, 2, 30)
    frame = np.arange(24, dtype=np.uint8).reshape(2, 4, 3)[:, ::2]
    writer.send(frame)
    bgra = np.frombuffer(memory, dtype=np.uint8, count=16, offset=64).reshape(2, 2, 4)
    np.testing.assert_array_equal(bgra[:, :, :3], frame)
    assert np.all(bgra[:, :, 3] == 255)
    writer.close()
    writer.close()


def test_probe_windows_build_and_registration(monkeypatch):
    import sys
    from types import SimpleNamespace

    monkeypatch.setattr(mfcam.sys, "platform", "win32")
    monkeypatch.setattr(mfcam.sys, "getwindowsversion", lambda: SimpleNamespace(build=19045), raising=False)
    assert not mfcam.probe_native()[0]
    monkeypatch.setattr(mfcam.sys, "getwindowsversion", lambda: SimpleNamespace(build=22000))

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    registry = SimpleNamespace(
        HKEY_LOCAL_MACHINE=1,
        KEY_READ=2,
        KEY_WOW64_64KEY=4,
        OpenKey=lambda *args: Key(),
        QueryValueEx=lambda *args: ("camera.dll", 1),
    )
    monkeypatch.setitem(sys.modules, "winreg", registry)
    assert mfcam.probe_native()[0]
    registry.QueryValueEx = lambda *args: ("", 1)
    assert "install as administrator" in mfcam.probe_native()[1]


class FakeFunction:
    def __init__(self, impl):
        self.impl = impl

    def __call__(self, *args):
        return self.impl(*args)


@pytest.fixture
def windows_api(monkeypatch):
    from types import SimpleNamespace

    handles = iter([11, 12, 13])
    closed, released = [], []
    api = SimpleNamespace(
        OpenFileMappingW=FakeFunction(lambda *args: next(handles)),
        OpenMutexW=FakeFunction(lambda *args: next(handles)),
        WaitForSingleObject=FakeFunction(lambda *args: 0),
        ReleaseMutex=FakeFunction(lambda handle: released.append(handle) or 1),
        CloseHandle=FakeFunction(lambda handle: closed.append(handle) or 1),
        GetTickCount64=FakeFunction(lambda: 5678),
    )
    monkeypatch.setattr(mfcam.ctypes, "WinDLL", lambda *a, **kw: api, raising=False)
    monkeypatch.setattr(mfcam.ctypes, "get_last_error", lambda: 2, raising=False)
    monkeypatch.setattr(mfcam, "probe_native", lambda: (True, "registered"))
    mapping = bytearray(mfcam.MAPPING_SIZE)
    mapping[:64] = mfcam.pack_header(mfcam.Header())

    class Mapping(bytearray):
        closed = False

        def close(self):
            self.closed = True

    mapping = Mapping(mapping)
    monkeypatch.setattr(mfcam.mmap, "mmap", lambda *a, **kw: mapping)
    return api, mapping, closed, released


def test_sink_windows_lifecycle_with_mocked_os(windows_api):
    _, mapping, closed, released = windows_api
    sink = mfcam.WindowsVirtualCameraSink()
    sink.open(2, 2, 30)
    sink.send(np.zeros((2, 2, 3), np.uint8))
    assert mfcam.unpack_header(mapping).heartbeat_ms == 5678
    sink.close()
    sink.close()
    assert mapping.closed
    assert closed == [13, 12, 11]
    assert 13 in released
    assert mfcam.unpack_header(mapping).heartbeat_ms == 0


def test_sink_missing_service_does_not_create_mapping(windows_api):
    api, mapping, closed, _ = windows_api
    api.OpenFileMappingW.impl = lambda *args: 0
    with pytest.raises(OutputError, match="meeting app FIRST"):
        mfcam.WindowsVirtualCameraSink().open(2, 2, 30)
    assert not closed
    assert not mapping.closed


def test_sink_busy_producer_closes_handles_without_releasing_its_lock(windows_api):
    api, _, closed, released = windows_api
    api.WaitForSingleObject.impl = lambda *args: 258
    with pytest.raises(OutputError, match="busy"):
        mfcam.WindowsVirtualCameraSink().open(2, 2, 30)
    assert closed == [13, 12, 11]
    assert 13 not in released


def test_sink_rejects_second_producer_even_on_same_thread(windows_api):
    first = mfcam.WindowsVirtualCameraSink()
    second = mfcam.WindowsVirtualCameraSink()
    first.open(2, 2, 30)
    try:
        with pytest.raises(OutputError, match="already has a producer"):
            second.open(2, 2, 30)
    finally:
        first.close()
    assert not mfcam._LOCAL_PRODUCER.locked()


def test_sink_timeout_on_close_keeps_stale_heartbeat_but_releases_memory(windows_api):
    api, mapping, closed, _ = windows_api
    sink = mfcam.WindowsVirtualCameraSink()
    sink.open(2, 2, 30)
    sink.send(np.zeros((2, 2, 3), np.uint8))
    api.WaitForSingleObject.impl = lambda *args: 258
    sink.close()
    assert mapping.closed
    assert mfcam.unpack_header(mapping).heartbeat_ms == 5678
    assert closed == [13, 12, 11]
    assert not mfcam._LOCAL_PRODUCER.locked()


@pytest.mark.parametrize("mutation", ["mutex_missing", "bad_header", "lock_busy", "abandoned"])
def test_sink_partial_open_cleanup(windows_api, mutation):
    api, mapping, closed, _ = windows_api
    if mutation == "mutex_missing":
        api.OpenMutexW.impl = lambda *args: 0
    elif mutation == "bad_header":
        mapping[:4] = b"BAD!"
    elif mutation == "lock_busy":
        api.WaitForSingleObject.impl = lambda handle, timeout: 258 if handle == 12 else 0
    else:
        api.WaitForSingleObject.impl = lambda *args: 0x80
    sink = mfcam.WindowsVirtualCameraSink()
    if mutation == "abandoned":
        sink.open(2, 2, 30)
        sink.close()
    else:
        with pytest.raises(OutputError):
            sink.open(2, 2, 30)
    assert closed
    assert not mfcam._LOCAL_PRODUCER.locked()


def test_writer_sequence_rollover():
    memory = bytearray(mfcam.MAPPING_SIZE)
    writer = mfcam.SharedFrameWriter(memory, 2, 2, 30)
    writer._sequence = 0xFFFFFFFFFFFFFFFE
    writer.send(np.zeros((2, 2, 3), np.uint8))
    # Zero is deliberately not displayed by the reader; next frame recovers.
    assert mfcam.unpack_header(memory).sequence == 0
    writer.send(np.zeros((2, 2, 3), np.uint8))
    assert mfcam.unpack_header(memory).sequence == 2
