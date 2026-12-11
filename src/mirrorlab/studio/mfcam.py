"""Experimental Windows 11 native camera transport (MIT, no OBS dependency).

The Frame Server owns the mapping. The app only opens existing objects; it never
creates a private session mapping that the service cannot see. See PROTOCOL.md.
"""

from __future__ import annotations

import ctypes
import mmap
import struct
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, List, Optional

import numpy as np

from .vcam import OutputError

CLSID = "{6FBB7F42-72E7-4B31-9D63-FF39D237A128}"
MAPPING_NAME = r"Global\MirrorLab.Camera.v1"
MUTEX_NAME = r"Global\MirrorLab.Camera.v1.Lock"
PRODUCER_MUTEX_NAME = r"Global\MirrorLab.Camera.v1.Producer"
HEADER_SIZE = 64
MAPPING_SIZE = HEADER_SIZE + 1920 * 1080 * 4
_HEADER = struct.Struct("<4s7I2Q16x")
_SEQUENCE = struct.Struct("<Q")
_LOCAL_PRODUCER = threading.Lock()


@dataclass(frozen=True)
class Header:
    """Little-endian transport header. Pixel format 1 is top-down BGRA."""

    width: int = 0
    height: int = 0
    fps: int = 30
    pixel_format: int = 1
    stride: int = 0
    sequence: int = 0
    heartbeat_ms: int = 0


def pack_header(header: Header) -> bytes:
    return _HEADER.pack(
        b"MLVC",
        1,
        HEADER_SIZE,
        header.width,
        header.height,
        header.fps,
        header.pixel_format,
        header.stride,
        header.sequence,
        header.heartbeat_ms,
    )


def unpack_header(buffer: Any) -> Header:
    magic, version, size, width, height, fps, fmt, stride, seq, beat = _HEADER.unpack_from(buffer)
    if magic != b"MLVC" or version != 1 or size != HEADER_SIZE:
        raise ValueError("Incompatible experimental MirrorLab camera protocol")
    return Header(width, height, fps, fmt, stride, seq, beat)


class SharedFrameWriter:
    """Write into any writable contiguous buffer; caller serializes access.

    Odd sequence means in progress; even means committed. On Windows the sink
    additionally holds the service mutex for memory ordering on x64 and ARM64.
    The clock uses milliseconds since boot (GetTickCount64 on Windows).
    """

    def __init__(
        self, buffer: Any, width: int, height: int, fps: int, clock: Optional[Callable[[], int]] = None
    ) -> None:
        if not (0 < width <= 1920 and 0 < height <= 1080 and 0 < fps <= 240):
            raise ValueError("Expected dimensions up to 1920x1080 and fps in 1..240")
        view = memoryview(buffer)
        if view.readonly or not view.c_contiguous or view.nbytes < MAPPING_SIZE:
            view.release()
            raise ValueError("A writable full-size contiguous camera mapping is required")
        self._buffer: Optional[memoryview] = view.cast("B")
        view.release()
        self.width, self.height, self.fps = width, height, fps
        self._clock = clock or (lambda: time.monotonic_ns() // 1_000_000)
        self._sequence = 0
        self._buffer[:HEADER_SIZE] = pack_header(Header(width, height, fps, stride=width * 4))

    def send(self, frame_bgr: np.ndarray) -> None:
        buffer = self._buffer
        if buffer is None:
            raise ValueError("The shared frame writer is closed")
        if frame_bgr.dtype != np.uint8 or frame_bgr.shape != (self.height, self.width, 3):
            raise ValueError("Expected a uint8 BGR frame matching the opened camera size")
        bgra = np.empty((self.height, self.width, 4), dtype=np.uint8)
        bgra[:, :, :3] = frame_bgr
        bgra[:, :, 3] = 255
        # Build bytes before invalidating the old frame; allocation errors leave it intact.
        payload = bgra.tobytes()
        beat = self._clock()
        odd = (self._sequence + 1) & 0xFFFFFFFFFFFFFFFF
        buffer[:HEADER_SIZE] = pack_header(
            Header(
                self.width,
                self.height,
                self.fps,
                stride=self.width * 4,
                sequence=odd,
                heartbeat_ms=beat,
            )
        )
        buffer[HEADER_SIZE : HEADER_SIZE + len(payload)] = payload
        self._sequence = (odd + 1) & 0xFFFFFFFFFFFFFFFF
        _SEQUENCE.pack_into(buffer, 32, self._sequence)

    def close(self, clear_heartbeat: bool = True) -> None:
        if self._buffer is not None:
            if clear_heartbeat:
                struct.pack_into("<Q", self._buffer, 40, 0)
            self._buffer.release()
            self._buffer = None


def probe_native() -> tuple[bool, str]:
    """Check OS and machine-wide COM registration without creating any camera."""
    if sys.platform != "win32":
        return False, "Experimental native camera requires Windows 11 build 22000 or newer."
    if sys.getwindowsversion().build < 22000:
        return False, "Experimental native camera requires Windows 11 build 22000 or newer."
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            "SOFTWARE\\Classes\\CLSID\\" + CLSID + "\\InprocServer32",
            0,
            winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
        ) as key:
            path, _ = winreg.QueryValueEx(key, None)
            if not path:
                raise OSError("Empty COM registration")
    except OSError:
        return (
            False,
            "Experimental MirrorLab Camera is not installed. Run mirrorlab-vcam.exe install as administrator.",
        )
    return True, "Experimental MirrorLab Camera is registered (runtime capture not verified)."


class WindowsVirtualCameraSink:
    """Experimental FrameSink for the service-owned Windows 11 mapping."""

    device = "MirrorLab Camera (experimental)"

    def __init__(self) -> None:
        self._mapping: Optional[mmap.mmap] = None
        self._writer: Optional[SharedFrameWriter] = None
        self._api: Any = None
        self._handles: List[int] = []
        self._lock: Optional[int] = None
        self._producer: Optional[int] = None
        self._owns_local = False

    def _acquire(self, handle: object, timeout: int = 2000) -> None:
        result = self._api.WaitForSingleObject(handle, timeout)
        if result not in (0, 0x80):  # WAIT_OBJECT_0 / WAIT_ABANDONED
            raise OutputError(
                "Experimental native camera is busy; close other MirrorLab producers and retry."
            )

    def open(self, width: int, height: int, fps: int) -> None:
        self.close()
        available, reason = probe_native()
        if not available:
            raise OutputError(reason)
        from ctypes import wintypes

        win_ctypes: Any = ctypes  # Windows-only attributes; mypy runs on every OS
        api = win_ctypes.WinDLL("kernel32", use_last_error=True)
        api.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        api.OpenFileMappingW.restype = wintypes.HANDLE
        api.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        api.OpenMutexW.restype = wintypes.HANDLE
        api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        api.WaitForSingleObject.restype = wintypes.DWORD
        api.ReleaseMutex.argtypes = [wintypes.HANDLE]
        api.ReleaseMutex.restype = wintypes.BOOL
        api.CloseHandle.argtypes = [wintypes.HANDLE]
        api.CloseHandle.restype = wintypes.BOOL
        api.GetTickCount64.restype = ctypes.c_ulonglong
        self._api = api
        try:
            # Windows mutexes are recursive within one thread. Guard this process too.
            if not _LOCAL_PRODUCER.acquire(blocking=False):
                raise OutputError("Experimental native camera already has a producer in this process")
            self._owns_local = True
            # OpenFileMapping, unlike mmap(tagname=...), cannot silently create.
            handle = api.OpenFileMappingW(0x0002, False, MAPPING_NAME)
            if not handle:
                raise OSError(win_ctypes.get_last_error(), "Frame Server mapping is not active")
            self._handles.append(handle)
            for name in (MUTEX_NAME, PRODUCER_MUTEX_NAME):
                handle = api.OpenMutexW(0x00100001, False, name)
                if not handle:
                    raise OSError(win_ctypes.get_last_error(), "Camera synchronization object missing")
                self._handles.append(handle)
            self._lock = self._handles[1]
            self._acquire(self._handles[2], 0)
            self._producer = self._handles[2]
            win_mmap: Any = mmap.mmap  # `tagname` exists only on Windows
            self._mapping = win_mmap(-1, MAPPING_SIZE, tagname=MAPPING_NAME, access=mmap.ACCESS_WRITE)
            self._acquire(self._lock)
            try:
                unpack_header(self._mapping)
                self._writer = SharedFrameWriter(self._mapping, width, height, fps, api.GetTickCount64)
            finally:
                api.ReleaseMutex(self._lock)
        except (OSError, ValueError, OutputError) as exc:
            self.close()
            raise OutputError(
                "Experimental MirrorLab Camera could not open. Install with mirrorlab-vcam.exe install "
                "as administrator, then select the camera in your meeting app FIRST and retry MirrorLab. "
                f"Details: {exc}"
            ) from exc

    def send(self, frame_bgr: np.ndarray) -> None:
        if self._writer is None:
            raise OutputError("Experimental native camera is not open")
        self._acquire(self._lock)
        try:
            self._writer.send(frame_bgr)
        finally:
            self._api.ReleaseMutex(self._lock)

    def close(self) -> None:
        if self._writer is not None:
            # Do not block shutdown on a stuck reader. Heartbeat expires in 2 seconds.
            result = self._api.WaitForSingleObject(self._lock, 100)
            if result in (0, 0x80):
                try:
                    self._writer.close()
                finally:
                    self._api.ReleaseMutex(self._lock)
            else:
                self._writer.close(clear_heartbeat=False)
            self._writer = None
        if self._mapping is not None:
            self._mapping.close()
            self._mapping = None
        if self._producer is not None:
            self._api.ReleaseMutex(self._producer)
        for handle in reversed(self._handles):
            self._api.CloseHandle(handle)
        self._handles = []
        self._producer = self._lock = None
        if self._owns_local:
            _LOCAL_PRODUCER.release()
            self._owns_local = False
