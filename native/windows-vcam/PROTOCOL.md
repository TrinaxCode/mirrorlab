# Experimental MirrorLab Camera shared memory, version 1

This is an **experimental**, local-machine protocol, not a stable public API.
All integers are unsigned, little-endian. The producer is MirrorLab, the reader
is the Media Foundation DLL inside the Windows Camera Frame Server service.
No image data leaves the machine through this transport.

## Named kernel objects and ownership

- Mapping: `Global\MirrorLab.Camera.v1`, exactly **8,294,464** bytes.
- Frame mutex: `Global\MirrorLab.Camera.v1.Lock`.
- Single-producer mutex: `Global\MirrorLab.Camera.v1.Producer`.

The service-side DLL creates all objects when a consumer opens the camera. The
Frame Server's LocalService identity has `SeCreateGlobalPrivilege`, unlike a
normal interactive process. Global mappings cross the session-0 boundary; a
session-local mapping created by Python would not. Python uses
`OpenFileMappingW` to require an *existing* mapping before `mmap`, keeps that
handle alive, and opens existing mutexes. It never creates global objects or
requires elevation for streaming. Start capture in the meeting app **before**
opening the sink. Objects persist as long as either side holds a handle.

Security descriptor used for all three objects:

```text
D:P(A;;GA;;;SY)(A;;GA;;;LS)(A;;GRGW;;;AU)S:(ML;;NW;;;ME)
```

SYSTEM and LocalService have full control. Authenticated users have generic
read/write, including mutex synchronization and modification. The medium
mandatory label permits ordinary medium-integrity desktop apps to write.
Sandboxed/low-integrity apps do not get producer access. Machine-wide COM
registration and the persistent AllUsers virtual-camera record require an
administrator **once**; capture and writing afterward do not.

**Trust boundary:** this experimental AllUsers camera shares one stream across
sessions. Any authenticated local account can read frames, inject frames, or
hold a mutex (denial of service). Do not use on untrusted multi-user machines or
for sensitive material. Names are predictable; a local process can pre-create
objects. There is no authentication of a producer or a mapping owner. All header
fields are treated as untrusted and bounded before native reads. This design
avoids granting admin rights to the producer, not a hostile-local-user threat.
A hardened per-user broker/ACL design is future work, not a claimed capability.

## Header (64 bytes)

Python format: `<4s7I2Q16x`. C++ `FrameHeader` lives in `camera.h` and has offset
and size assertions. BGRA payload starts at byte 64; maximum capacity is
1920 × 1080 × 4 bytes. Unused payload bytes are ignored.

| Offset | Bytes | Field | Value / meaning |
| --- | --- | --- | --- |
| 0 | 4 | magic | ASCII `MLVC` |
| 4 | 4 | version | 1; reject other versions |
| 8 | 4 | headerSize | 64; reject other sizes |
| 12 | 4 | width | 1..1920 |
| 16 | 4 | height | 1..1080 |
| 20 | 4 | fps | 1..240; nominal producer rate |
| 24 | 4 | format | 1 = BGRA, top-down, 8 bits per channel |
| 28 | 4 | stride | width × 4, no row padding |
| 32 | 8 | sequence | 0 = no frame; odd = writing; even = committed |
| 40 | 8 | heartbeat_ms | Windows `GetTickCount64()` milliseconds since boot; 0 = inactive |
| 48 | 16 | reserved | zero |

Alpha is always 255. RGB components are full-range input. The DLL scales the
latest frame to the negotiated capture size using nearest-neighbor sampling and
converts to RGB32 or BT.601 limited-range NV12 on the CPU. Output is always
30 fps at 1280×720 or 640×480. Output size does not require producer size to match.

## Commit, synchronization and failure behavior

1. A sink holds the producer mutex for its lifetime, then the frame mutex while
   initializing or writing. Both are acquired with bounded waits. Windows mutex
   ownership is thread-affine: call sink `open` and `close` on the same thread;
   `send` may run on another thread, but must not race `close`. A process-local
   lock also rejects two producers opened on the same thread (kernel mutexes
   are recursive).
2. Convert BGR to BGRA before touching the mapping. Under the frame mutex, write
   header with odd sequence, then complete payload, then even sequence (`+2`
   per frame, modulo 2^64). Update heartbeat only for successfully sent frames.
3. The DLL acquires the frame mutex, checks magic/version/header size, bounds,
   format, stride, fps, heartbeat and nonzero even sequence, then copies/resizes
   the whole payload and rechecks sequence before releasing. **The mutex is
   required**: Python byte writes are not an interprocess atomic/fence API.
   Mutex acquire/release supplies ordering on both x64 and ARM64; the seqlock
   detects incomplete writes after a producer crash.
4. An abandoned mutex may be acquired; an odd sequence is still rejected.
   A new producer resets the header with heartbeat zero before sending.
5. No producer, invalid header, busy mutex, future heartbeat, zero heartbeat,
   or heartbeat older than 2 seconds yields a dark text placeholder:
   **“MirrorLab — start the app”** with an experimental-camera label. There is
   no stale-frame cache. A clean close zeros the heartbeat, unless a lock is
   stuck; then the last frame expires within 2 seconds.

`SharedFrameWriter` accepts any writable contiguous full-size buffer for portable
tests. It does not acquire OS locks itself: callers must serialize readers and
writers. This low-level helper is not safe for concurrent lock-free readers.
