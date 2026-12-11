# MirrorLab Camera — experimental Windows 11 native output

**EXPERIMENTAL: not signed, not production-validated, no Windows runtime testing
on the maintainer's Mac.** The CI workflow compiles x64 and ARM64 binaries; a
successful build does **not** prove Zoom, Meet, Teams or Camera compatibility.
A Windows maintainer must run the acceptance checklist below before recommending
this backend. There is no OBS or GPL dependency in this implementation.

This MIT-licensed COM in-process Media Foundation source uses
[`MFCreateVirtualCamera`](https://learn.microsoft.com/en-us/windows/win32/api/mfvirtualcamera/nf-mfvirtualcamera-mfcreatevirtualcamera).
It advertises RGB32 and NV12 at 1280×720 and 640×480, 30 fps. The Windows Camera
Frame Server loads `MirrorLabVCam.dll`; MirrorLab sends BGR frames through a
service-owned global shared-memory mapping. Without a fresh producer frame,
the DLL renders a dark **“MirrorLab — start the app”** placeholder.

The fixed CLSID is `{6FBB7F42-72E7-4B31-9D63-FF39D237A128}` in `camera.h` (also
mirrored in Python). Windows may append “Windows Virtual Camera” to the displayed
name, **MirrorLab Camera (experimental)**.

## Status

Implemented: CPU RGB32/NV12 samples with positive top-down strides, source
service/KS/allocator-control interfaces, stream state/KS interfaces, color capture
attributes and a legacy 30 fps sensor profile. QueryInterface exposes these
interfaces through WRL. Unsupported KS controls return ERROR_SET_NOT_FOUND;
services return MF_E_UNSUPPORTED_SERVICE. Allocation is reported as
UsesCustomAllocator because this source creates CPU samples itself, not through
the Frame Server allocator. SetDefaultAllocator returns E_NOTIMPL.

SetD3DManager returns E_NOTIMPL until a DXGI path exists. VCamSample forwards
managers to an actual GPU implementation; it does not establish that silently
accepting an unused manager is required. Compatibility with GPU-oriented consumers
therefore remains unverified. KS GUIDs are instantiated in source.cpp through initguid.h because current
Windows SDKs no longer ship ksguid.lib; DEFINE_GUID uses selectany, so the
linker folds any duplicate definitions.

CI builds x64/ARM64 and runs Python 3.11 transport tests on Windows x64.
MSVC compilation has not been run on the maintainer's Mac. Hardware testing still
must cover activation, state transitions, Frame Server allocation/CPU fallback,
orientation/colors, multiple consumers, reboot persistence and uninstall, and
Camera/Zoom/Meet/Teams interoperability (see the acceptance checklist below).
No shared-memory layout or security descriptor changes are included.

## Build (Windows only)

Windows 11 build 22000+, Visual Studio 2022 C++ desktop tools, CMake 3.24+ and a
Windows 11 SDK (10.0.22000 or newer; a current SDK is recommended) are required.
From a Developer PowerShell:

```powershell
cmake -S native/windows-vcam -B build-vcam -A x64
cmake --build build-vcam --config Release --parallel
```

Use `-A ARM64` in a separate build directory for native Windows ARM64 binaries;
install the Visual Studio ARM64 C++ tools when cross-compiling. Match the DLL
architecture to Windows/Frame Server, **not** the calling Python process. Install
the matching Microsoft Visual C++ 2015–2022 runtime if Windows cannot load the DLL.

`.github/workflows/windows-vcam.yml` builds on `windows-latest` and uploads the
DLL, administration executable, license and documentation as experimental
artifacts. It does not register a device, sign binaries or publish releases.

## Install (administrator once)

Keep both Release binaries together in a stable, machine-readable location,
preferably `C:\Program Files\MirrorLab\VCam`. **Do not install from Downloads,
a temporary build folder or a user-only directory:** LocalService needs read
and execute access to the DLL, and registration stores its absolute path.
Copying to Program Files requires elevation. In an elevated terminal:

```powershell
cd 'C:\Program Files\MirrorLab\VCam'
.\mirrorlab-vcam.exe install
.\mirrorlab-vcam.exe status
```

`install` registers the DLL in machine-wide 64-bit COM and calls
`MFCreateVirtualCamera` with `MFVirtualCameraLifetime_System` and
`MFVirtualCameraAccess_AllUsers`, then `Start`. It is persistent across reboots;
there is no long-running installer process. Repeat installation uses the same
camera identity. `status` checks COM registration, **not** streaming health or
whether a previous partial install created the virtual device. If install fails
after COM registration, the COM entry may remain; correct the reported problem
and retry `install` before attempting normal uninstallation.

Enable Windows Settings → Privacy & security → Camera access, including desktop
apps. Restart meeting apps after installation, then select **MirrorLab Camera
(experimental)** as their camera. They may display Windows' virtual-camera suffix.

## Feeding it from MirrorLab (experimental API)

Automatic `open_sink` integration is intentionally handled by a separate unit;
this unit does not edit `vcam.py`. Until wired into the UI, use the sink explicitly:

```python
from mirrorlab.studio.mfcam import WindowsVirtualCameraSink, probe_native

available, reason = probe_native()
if not available:
    raise RuntimeError(reason)

sink = WindowsVirtualCameraSink()
# FIRST start capture in the meeting app: that activates the service-owned mapping.
sink.open(1280, 720, 30)
try:
    # In your frame loop, send uint8 numpy arrays shaped (720, 1280, 3), in BGR order.
    sink.send(frame_bgr)
finally:
    sink.close()
```

The app does **not** need administrator rights for streaming. Call `open` and
`close` on the same thread; `send` must not race either. Only one MirrorLab
producer is supported. The service creates `Global\` objects with an explicit
ACL, permitting ordinary authenticated desktop users to open them across session
0. See [PROTOCOL.md](PROTOCOL.md) for the layout, mutex/seqlock ordering, heartbeat,
privileges and the **shared-machine privacy/security limitations**. This backend
is unsuitable for hostile multi-user machines: any authenticated user can access
or replace frames, or deny service through the shared objects.

## Uninstall / update

Close every consumer and MirrorLab first. In an elevated terminal in the installed
folder:

```powershell
.\mirrorlab-vcam.exe uninstall
```

The executable removes the virtual device before unregistering the COM DLL.
Only delete or replace the binaries after this succeeds. To update, uninstall,
replace both binaries, then install again. No files are automatically deleted.
If Windows still holds a DLL open, reboot after uninstalling before replacing it.

## Troubleshooting

- **Not installed / unsupported:** `probe_native()` explains the Windows build or
  missing CLSID. This implementation deliberately does not run on Windows 10,
  macOS or Linux. A registered CLSID alone does not guarantee a working device.
- **Mapping not active:** select the camera and start the meeting preview first,
  then retry the MirrorLab sink. There is no separate producer broker process.
- **HRESULT 0x80070005:** run installation elevated; check camera privacy settings,
  directory permissions and any enterprise policy blocking virtual cameras.
- **DLL load failure:** check x64 vs ARM64 architecture, runtime/SDK prerequisites,
  antivirus policy, and that LocalService can read the registered absolute path.
- **Placeholder:** MirrorLab is not writing, stopped, timed out (2 seconds), or
  sent an invalid/incomplete frame. Check the producer dimensions and BGR dtype.
- **Busy:** close another MirrorLab instance; only one producer can hold the
  shared transport. A crashed producer's mutex is recoverable; a deliberately
  held live mutex is not. Restart capture/apps to clear stale service instances.
- **No camera in a meeting app:** restart the app, inspect `status`, reinstall
  elevated, test Windows Camera, and collect the HRESULT plus OS build. Browser
  camera permission and device selection are separate from installation.

## Windows acceptance checklist (not yet verified here)

1. Build both architectures in CI. On matching hardware install as administrator;
   log in as a normal user and confirm the device survives a reboot.
2. Confirm Camera/Zoom/Meet/Teams list the experimental camera. Test all four
   advertised types/sizes with an MF client; verify pacing, colors and orientation.
3. Start a consumer with no producer: confirm readable dark placeholder. Feed
   distinct BGR color bars from an unelevated Python process: verify session-0
   visibility, no torn frames, and the negotiated output size.
4. Close/kill the producer; placeholder must replace frames within 2 seconds.
   Restart it, change input dimensions, open a second consumer and retry capture.
5. Confirm a second producer is rejected, repeated open/close releases resources,
   invalid mapping headers do not crash the service, and uninstall removes the
   camera and COM registration. Check Event Viewer for Frame Server failures.

## Credits and license

MirrorLab source in this directory is MIT; see [LICENSE](LICENSE). No GPL code is
vendored or required. The architecture was informed by Simon Mourier's MIT
[`VCamSample`](https://github.com/smourier/VCamSample) (COM activation, Media
Foundation source/stream, virtual-camera registration), and Microsoft API
documentation. This is an independent implementation; no sample source snippets
were copied. Upstream sample license: [MIT](https://github.com/smourier/VCamSample/blob/main/LICENSE).
