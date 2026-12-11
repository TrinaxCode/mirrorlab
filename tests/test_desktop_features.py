"""Headless tests for desktop UX features: camera names, output sinks, settings layering,
presets, health badges, hotkeys, tray fallback, and preview/close helpers.
"""

from __future__ import annotations

import importlib.util
import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from mirrorlab.camera import camera_names, parse_linux_cameras, parse_macos_cameras, parse_windows_cameras
from mirrorlab.studio import mfcam
from mirrorlab.studio.vcam import NullSink, VirtualCameraSink, open_sink, probe


def _make_v4l2_device(root: Path, node: str, name: str, driver: str = "", index_file: str = "") -> Path:
    entry = root / node
    entry.mkdir(parents=True)
    (entry / "name").write_text(name + "\n", encoding="utf-8")
    if index_file != "":
        (entry / "index").write_text(index_file + "\n", encoding="utf-8")
    if driver:
        device = root.parent / "devices" / node
        device.mkdir(parents=True, exist_ok=True)
        target = root.parent / "drivers" / driver
        target.mkdir(parents=True, exist_ok=True)
        os.symlink(target, device / "driver")
        os.symlink(device, entry / "device")
    return entry


# --------------------------------------------------------------------------- #
# Camera name parsing per OS
# --------------------------------------------------------------------------- #
class TestCameraNames:
    def test_macos_system_profiler_json(self):
        payload = json.dumps(
            {
                "SPCameraDataType": [
                    {"_name": "FaceTime HD Camera", "spcamera_unique-id": "1"},
                    {"_name": "Logitech Brio 4K", "spcamera_unique-id": "2"},
                ]
            }
        )
        assert parse_macos_cameras(payload) == {0: "FaceTime HD Camera", 1: "Logitech Brio 4K"}
        assert camera_names(system="Darwin", command_output=payload) == {
            0: "FaceTime HD Camera",
            1: "Logitech Brio 4K",
        }

    def test_macos_handles_corrupt_or_empty_output(self):
        assert parse_macos_cameras("") == {}
        assert parse_macos_cameras("{not json") == {}
        assert parse_macos_cameras(json.dumps({"SPCameraDataType": []})) == {}

    def test_linux_sysfs_reads_real_cameras_and_skips_loopbacks(self, tmp_path):
        root = tmp_path / "video4linux"
        _make_v4l2_device(root, "video0", "Integrated Camera", driver="uvcvideo", index_file="0")
        _make_v4l2_device(root, "video1", "Integrated Camera", driver="uvcvideo", index_file="1")
        _make_v4l2_device(root, "video2", "USB HD Webcam", driver="uvcvideo")
        _make_v4l2_device(root, "video10", "MirrorLab", driver="v4l2loopback")
        _make_v4l2_device(root, "video11", "Dummy video device (0x0000)")
        _make_v4l2_device(root, "video12", "OBS Virtual Camera")
        _make_v4l2_device(root, "video13", "Custom Sink", driver="v4l2loopback")
        _make_v4l2_device(root, "vbi0", "Not a video node")

        assert parse_linux_cameras(root) == {0: "Integrated Camera", 2: "USB HD Webcam"}
        assert camera_names(system="Linux", sysfs_root=root) == {
            0: "Integrated Camera",
            2: "USB HD Webcam",
        }

    def test_linux_missing_sysfs_root_returns_empty(self, tmp_path):
        assert parse_linux_cameras(tmp_path / "missing") == {}

    def test_windows_parses_json_array_single_string_and_lines(self):
        assert parse_windows_cameras(json.dumps(["Integrated Webcam", "Logitech C920"])) == {
            0: "Integrated Webcam",
            1: "Logitech C920",
        }
        assert parse_windows_cameras(json.dumps("Surface Camera Front")) == {0: "Surface Camera Front"}
        assert parse_windows_cameras("USB Camera\r\nOBS Virtual Camera\r\nMirrorLab Camera\r\n") == {
            0: "USB Camera"
        }
        assert camera_names(system="Windows", command_output="") == {}


# --------------------------------------------------------------------------- #
# Output sinks and probe()
# --------------------------------------------------------------------------- #
class TestOutputSinksAndProbe:
    def test_open_sink_native_returns_windows_native_sink(self):
        sink = open_sink("native")
        assert isinstance(sink, mfcam.WindowsVirtualCameraSink)

    def test_open_sink_vcam_passes_device(self):
        sink = open_sink("vcam", device="/dev/video10")
        assert isinstance(sink, VirtualCameraSink)
        assert sink.device == "/dev/video10"

    def test_open_sink_none_returns_null_sink(self):
        assert isinstance(open_sink("none"), NullSink)

    def test_probe_includes_linux_devices(self, tmp_path, monkeypatch):
        root = tmp_path / "video4linux"
        _make_v4l2_device(root, "video10", "MirrorLab")
        _make_v4l2_device(root, "video11", "Dummy video device")
        monkeypatch.setattr("platform.system", lambda: "Linux")
        real_find_spec = importlib.util.find_spec
        monkeypatch.setattr(
            importlib.util,
            "find_spec",
            lambda name, *a: object() if name == "pyvirtualcam" else real_find_spec(name, *a),
        )
        status = probe(sysfs_root=root)
        assert status.ready is True
        assert status.devices == ["/dev/video10", "/dev/video11"]
        assert status.native_available is False
        assert status.to_dict()["devices"] == ["/dev/video10", "/dev/video11"]

    def test_probe_includes_windows_native_status(self, monkeypatch):
        monkeypatch.setattr("platform.system", lambda: "Windows")
        monkeypatch.setattr("mirrorlab.studio.vcam._obs_installed", lambda: False)
        real_find_spec = importlib.util.find_spec
        monkeypatch.setattr(
            importlib.util,
            "find_spec",
            lambda name, *a: None if name == "pyvirtualcam" else real_find_spec(name, *a),
        )
        monkeypatch.setattr(
            mfcam,
            "probe_native",
            lambda: (True, "Experimental MirrorLab Camera is registered (runtime capture not verified)."),
        )
        status = probe()
        assert status.native_available is True
        assert "registered" in status.native_detail
        assert status.ready is True
        data = status.to_dict()
        assert data["native_available"] is True
        assert data["platform"] == "Windows"
        assert "ready" in data and "pyvirtualcam" in data and "details" in data and "fixes" in data

    def test_probe_windows_native_unavailable_preserves_not_ready(self, monkeypatch):
        monkeypatch.setattr("platform.system", lambda: "Windows")
        monkeypatch.setattr("mirrorlab.studio.vcam._obs_installed", lambda: False)
        real_find_spec = importlib.util.find_spec
        monkeypatch.setattr(
            importlib.util,
            "find_spec",
            lambda name, *a: None if name == "pyvirtualcam" else real_find_spec(name, *a),
        )
        monkeypatch.setattr(mfcam, "probe_native", lambda: (False, "Not installed"))
        status = probe()
        assert status.native_available is False
        assert status.native_detail == "Not installed"
        assert status.ready is False
        assert status.fixes


# --------------------------------------------------------------------------- #
# Settings layering & presets
# --------------------------------------------------------------------------- #
class TestSettingsAndPresets:
    def test_settings_layering_reads_studio_json_and_applies_window_controls(self, tmp_path):
        from mirrorlab.desktop.devices import resolve_studio_settings

        studio_file = tmp_path / "studio.json"
        studio_file.write_text(
            json.dumps(
                {
                    "width": 1920,
                    "height": 1080,
                    "blur_strength": 61,
                    "away_text": "Grabbing coffee",
                    "profiles": {
                        "podcast": {
                            "background": "green",
                            "auto_frame": False,
                            "studio_light": True,
                            "max_zoom": 2.2,
                        }
                    },
                }
            ),
            encoding="utf-8",
        )

        settings, error = resolve_studio_settings(
            controls={
                "background": "blur",
                "auto_frame": True,
                "studio_light": False,
                "gesture_control": True,
            },
            preset="podcast",
            settings_path=studio_file,
            default_away_text="Vuelvo enseguida",
        )
        assert error is None
        # From studio.json & profile
        assert settings.width == 1920 and settings.height == 1080
        assert settings.blur_strength == 61
        assert settings.max_zoom == 2.2
        assert settings.away_text == "Grabbing coffee"
        # Window controls override profile/file
        assert settings.background == "blur"
        assert settings.auto_frame is True
        assert settings.studio_light is False

    def test_settings_layering_uses_localized_away_text_when_file_leaves_default(self, tmp_path):
        from mirrorlab.desktop.devices import resolve_studio_settings

        studio_file = tmp_path / "studio.json"
        studio_file.write_text(json.dumps({"blur_strength": 41}), encoding="utf-8")
        settings, error = resolve_studio_settings(
            controls={
                "background": "blur",
                "auto_frame": False,
                "studio_light": True,
                "gesture_control": True,
            },
            preset="",
            settings_path=studio_file,
            default_away_text="Vuelvo enseguida",
        )
        assert error is None
        assert settings.blur_strength == 41
        assert settings.away_text == "Vuelvo enseguida"

    def test_invalid_studio_json_falls_back_to_defaults_with_error(self, tmp_path):
        from mirrorlab.desktop.devices import resolve_studio_settings

        bad_file = tmp_path / "studio.json"
        bad_file.write_text("{not valid json", encoding="utf-8")
        settings, error = resolve_studio_settings(
            controls={
                "background": "green",
                "auto_frame": False,
                "studio_light": True,
                "gesture_control": False,
            },
            preset="meeting",
            settings_path=bad_file,
            default_away_text="Be right back",
        )
        assert error is not None and error.strip()
        assert settings.background == "green"
        assert settings.auto_frame is False
        assert settings.studio_light is True
        assert settings.gesture_control is False

    def test_unknown_key_in_studio_json_falls_back_with_error(self, tmp_path):
        from mirrorlab.desktop.devices import resolve_studio_settings

        bad_file = tmp_path / "studio.json"
        bad_file.write_text(json.dumps({"backgroud": "blur"}), encoding="utf-8")
        settings, error = resolve_studio_settings(
            controls={
                "background": "blur",
                "auto_frame": True,
                "studio_light": True,
                "gesture_control": True,
            },
            preset="",
            settings_path=bad_file,
        )
        assert error is not None and "backgroud" in error
        assert settings.background == "blur"

    def test_presets_list_includes_builtins_and_user_profiles(self, tmp_path):
        from mirrorlab.desktop.devices import available_presets, resolve_preset_controls

        studio_file = tmp_path / "studio.json"
        studio_file.write_text(
            json.dumps(
                {
                    "profiles": {
                        "podcast": {"background": "green", "auto_frame": False, "studio_light": True},
                        "zen": {"background": "black", "gesture_control": False},
                    }
                }
            ),
            encoding="utf-8",
        )
        names, error = available_presets(settings_path=studio_file)
        assert error is None
        assert names[:4] == ["meeting", "stream", "privacy", "clean"]
        assert "podcast" in names and "zen" in names

        controls, err = resolve_preset_controls("stream", settings_path=studio_file)
        assert err is None
        assert controls["background"] == "green"
        assert controls["auto_frame"] is False
        assert controls["studio_light"] is True

        user_controls, err = resolve_preset_controls("zen", settings_path=studio_file)
        assert err is None
        assert user_controls["background"] == "black"
        assert user_controls["gesture_control"] is False


# --------------------------------------------------------------------------- #
# Camera options & output device options
# --------------------------------------------------------------------------- #
class TestDeviceOptions:
    def test_camera_options_use_real_names_and_disambiguate_duplicates(self):
        from mirrorlab.desktop.devices import build_camera_options

        options = build_camera_options(
            {0: "Logitech C920", 1: "Logitech C920", 2: "FaceTime HD"},
            selected_index=1,
            fallback_fmt=lambda n: f"Camera {n}",
        )
        assert [o.index for o in options] == [0, 1, 2]
        assert options[0].label != options[1].label
        assert "FaceTime HD" in options[2].label

    def test_camera_options_fall_back_when_empty(self):
        from mirrorlab.desktop.devices import build_camera_options

        options = build_camera_options({}, selected_index=0, fallback_fmt=lambda n: f"Camera {n}")
        assert [(o.index, o.label) for o in options] == [(i, f"Camera {i}") for i in range(6)]

    def test_output_options_linux_lists_loopback_devices(self, tmp_path):
        from mirrorlab.desktop.devices import build_output_options, resolve_output_sink
        from mirrorlab.studio.vcam import VCamStatus

        root = tmp_path / "video4linux"
        _make_v4l2_device(root, "video10", "MirrorLab")
        status = VCamStatus(
            ready=True, platform="Linux", pyvirtualcam=True, backend="v4l2loopback", devices=["/dev/video10"]
        )
        options = build_output_options(
            "Linux",
            status,
            auto_label="Automatic",
            obs_label="OBS Virtual Camera",
            native_label="MirrorLab native camera (experimental, Windows 11)",
            sysfs_root=root,
        )
        assert options[0].key == "" and options[0].device is None
        assert options[1].key == "/dev/video10" and options[1].device == "/dev/video10"
        assert "MirrorLab" in options[1].label
        assert resolve_output_sink("vcam", "/dev/video10") == ("vcam", "/dev/video10")
        assert resolve_output_sink("vcam", "") == ("vcam", None)
        assert resolve_output_sink("none", "/dev/video10") == ("none", None)

    def test_output_options_windows_includes_native_when_available(self):
        from mirrorlab.desktop.devices import build_output_options, resolve_output_sink
        from mirrorlab.studio.vcam import VCamStatus

        status = VCamStatus(
            ready=True,
            platform="Windows",
            pyvirtualcam=True,
            backend="obs",
            native_available=True,
            native_detail="registered",
        )
        options = build_output_options(
            "Windows",
            status,
            auto_label="Automatic",
            obs_label="OBS Virtual Camera",
            native_label="MirrorLab native camera (experimental, Windows 11)",
        )
        assert [o.kind for o in options] == ["vcam", "native"]
        assert [o.key for o in options] == ["obs", "native"]
        assert resolve_output_sink("vcam", "native") == ("native", None)
        assert resolve_output_sink("vcam", "obs") == ("vcam", None)

        # When native is NOT available on Windows, no selector choices are required
        no_native = VCamStatus(ready=True, platform="Windows", pyvirtualcam=True, native_available=False)
        assert (
            build_output_options(
                "Windows",
                no_native,
                auto_label="Automatic",
                obs_label="OBS Virtual Camera",
                native_label="MirrorLab native",
            )
            == []
        )


# --------------------------------------------------------------------------- #
# Health badges & dismissal
# --------------------------------------------------------------------------- #
class TestHealthBadges:
    def test_format_health_badge_severities_and_languages(self):
        from mirrorlab.desktop.devices import format_health_badge
        from mirrorlab.studio.state import HealthIssue

        err = format_health_badge(
            HealthIssue("camera_lost", "error", "Camera lost.", "Reconnect USB."), lang="en"
        )
        warn = format_health_badge(
            HealthIssue("segmentation_degraded", "warning", "Mask degraded.", "Run mirrorlab doctor"),
            lang="es",
        )
        info = format_health_badge(HealthIssue("tip", "info", "All fine.", ""), lang="en")
        assert err.badge == "ERROR" and err.color.startswith("#") and err.fix == "Reconnect USB."
        assert warn.badge == "AVISO" and warn.color != err.color
        assert info.badge == "INFO" and info.color != err.color

    def test_dismiss_hides_issue_and_reappears_after_clearing(self):
        from mirrorlab.desktop.devices import reconcile_dismissed, visible_health_issues
        from mirrorlab.studio.state import HealthIssue

        issue1 = HealthIssue("camera_lost", "error", "Camera lost.", "Check cable")
        issue2 = HealthIssue("vcam_missing", "warning", "No vcam", "modprobe")
        dismissed = {issue1.code: (issue1.severity, issue1.message)}

        assert visible_health_issues((issue1, issue2), dismissed) == [issue2]
        # Once issue1 clears, reconciliation drops its dismissal
        dismissed = reconcile_dismissed((issue2,), dismissed)
        assert issue1.code not in dismissed
        # If issue1 returns later, it is visible again
        assert visible_health_issues((issue1, issue2), dismissed) == [issue1, issue2]


# --------------------------------------------------------------------------- #
# Hotkeys
# --------------------------------------------------------------------------- #
class TestHotkeys:
    @pytest.mark.parametrize(
        ("spec", "expected"),
        [
            ("Ctrl+Alt+P", "<ctrl>+<alt>+p"),
            ("alt + ctrl + b", "<ctrl>+<alt>+b"),
            ("Ctrl+Shift+F5", "<ctrl>+<shift>+<f5>"),
            ("Cmd+Alt+C", "<alt>+<cmd>+c"),
            ("Super+Space", "<cmd>+<space>"),
            ("F12", "<f12>"),
        ],
    )
    def test_parse_hotkey_valid(self, spec, expected):
        from mirrorlab.desktop.hotkeys import parse_hotkey

        assert parse_hotkey(spec) == expected

    @pytest.mark.parametrize("bad", ["", "   ", "P", "Ctrl+", "+P", "Ctrl++P", "Ctrl+Alt", "Ctrl+Banana"])
    def test_parse_hotkey_rejects_invalid(self, bad):
        from mirrorlab.desktop.hotkeys import parse_hotkey

        with pytest.raises(ValueError):
            parse_hotkey(bad)

    def test_hotkey_manager_disables_silently_when_pynput_missing(self, monkeypatch):
        from mirrorlab.desktop.hotkeys import HotkeyManager

        manager = HotkeyManager(
            bindings={"privacy": "Ctrl+Alt+P"},
            on_action=lambda _a: None,
            dispatch=lambda fn: fn(),
            system="Darwin",
            importer=lambda _name: (_ for _ in ()).throw(ImportError("no pynput")),
        )
        assert manager.start() is False
        assert manager.active is False
        assert manager.state == "missing"

    def test_hotkey_manager_disables_on_linux_wayland(self):
        from mirrorlab.desktop.hotkeys import HotkeyManager

        manager = HotkeyManager(
            bindings={"privacy": "Ctrl+Alt+P"},
            on_action=lambda _a: None,
            dispatch=lambda fn: fn(),
            system="Linux",
            env={"XDG_SESSION_TYPE": "wayland"},
        )
        assert manager.start() is False
        assert manager.state == "wayland"

    def test_hotkey_manager_marshals_callbacks_through_dispatch(self):
        from mirrorlab.desktop.hotkeys import HotkeyManager

        dispatched = []
        triggered = []

        class FakeGlobalHotKeys:
            def __init__(self, mapping):
                self.mapping = mapping
                self.started = False
                self.stopped = False

            def start(self):
                self.started = True

            def stop(self):
                self.stopped = True

        fake_kb = SimpleNamespace(GlobalHotKeys=FakeGlobalHotKeys)
        manager = HotkeyManager(
            bindings={"privacy": "Ctrl+Alt+P", "camera_toggle": "Ctrl+Alt+C"},
            on_action=lambda action: triggered.append(action),
            dispatch=lambda fn: (dispatched.append(fn), fn()),
            system="Darwin",
            importer=lambda _name: fake_kb,
        )
        assert manager.start() is True
        assert manager.active is True
        assert manager.state == "active"
        # Simulate hotkey press
        manager._listener.mapping["<ctrl>+<alt>+p"]()
        assert len(dispatched) == 1
        assert triggered == ["privacy"]
        manager.stop()
        assert manager.active is False


# --------------------------------------------------------------------------- #
# Tray controller
# --------------------------------------------------------------------------- #
class TestTray:
    def test_tray_falls_back_when_pystray_missing(self):
        from mirrorlab.desktop.tray import TrayController

        tray = TrayController(
            dispatch=lambda fn: fn(),
            on_toggle_window=lambda: None,
            on_toggle_camera=lambda: None,
            on_toggle_privacy=lambda: None,
            on_select_preset=lambda _p: None,
            on_quit=lambda: None,
            presets_provider=lambda: [("meeting", "Meeting")],
            labels_provider=lambda: {
                "show_hide": "Show / Hide",
                "camera": "Camera on/off",
                "privacy": "Privacy",
                "presets": "Presets",
                "quit": "Quit",
            },
            system="Darwin",
            importer=lambda _name: (_ for _ in ()).throw(ImportError("no pystray")),
        )
        assert tray.start() is False
        assert tray.active is False
        assert tray.state == "missing"

    def test_tray_disables_on_linux_wayland(self):
        from mirrorlab.desktop.tray import TrayController

        tray = TrayController(
            dispatch=lambda fn: fn(),
            on_toggle_window=lambda: None,
            on_toggle_camera=lambda: None,
            on_toggle_privacy=lambda: None,
            on_select_preset=lambda _p: None,
            on_quit=lambda: None,
            presets_provider=lambda: [],
            labels_provider=lambda: {},
            system="Linux",
            env={"WAYLAND_DISPLAY": "wayland-0"},
        )
        assert tray.start() is False
        assert tray.state == "wayland"

    def test_tray_uses_run_detached_on_macos_and_marshals_callbacks(self):
        from mirrorlab.desktop.tray import TrayController

        calls = []
        dispatched = []
        created_icons = []

        class FakeMenuItem:
            def __init__(self, text, action=None, default=False):
                self.text = text
                self.action = action
                self.default = default

        class FakeMenu:
            SEPARATOR = "---"

            def __init__(self, *items):
                self.items = items

        class FakeIcon:
            def __init__(self, name, icon, title, menu):
                self.name = name
                self.icon = icon
                self.title = title
                self.menu = menu
                self.detached_called = False
                self.stopped = False
                created_icons.append(self)

            def run_detached(self):
                self.detached_called = True

            def update_menu(self):
                pass

            def stop(self):
                self.stopped = True

        fake_pystray = SimpleNamespace(Icon=FakeIcon, Menu=FakeMenu, MenuItem=FakeMenuItem)
        fake_pil_image = SimpleNamespace(
            open=lambda _p: "img",
            new=lambda *_a, **_kw: "fallback_img",
        )

        def importer(name):
            if name == "pystray":
                return fake_pystray
            if name == "PIL.Image":
                return fake_pil_image
            raise ImportError(name)

        tray = TrayController(
            dispatch=lambda fn: (dispatched.append(fn), fn()),
            on_toggle_window=lambda: calls.append("toggle_window"),
            on_toggle_camera=lambda: calls.append("toggle_camera"),
            on_toggle_privacy=lambda: calls.append("toggle_privacy"),
            on_select_preset=lambda preset: calls.append(f"preset:{preset}"),
            on_quit=lambda: calls.append("quit"),
            presets_provider=lambda: [("meeting", "Meeting"), ("stream", "Stream")],
            labels_provider=lambda: {
                "show_hide": "Show / Hide",
                "camera": "Camera on/off",
                "privacy": "Privacy",
                "presets": "Presets",
                "quit": "Quit",
            },
            system="Darwin",
            importer=importer,
        )
        assert tray.start() is True
        assert tray.active is True
        assert len(created_icons) == 1
        assert created_icons[0].detached_called is True

        # Invoke menu actions and verify Tk thread dispatch marshaling
        menu_items = created_icons[0].menu.items
        menu_items[0].action(created_icons[0], menu_items[0])  # Show / Hide
        menu_items[1].action(created_icons[0], menu_items[1])  # Camera
        menu_items[2].action(created_icons[0], menu_items[2])  # Privacy
        presets_submenu = menu_items[3].action
        presets_submenu.items[1].action(created_icons[0], presets_submenu.items[1])  # Stream
        menu_items[-1].action(created_icons[0], menu_items[-1])  # Quit

        assert len(dispatched) == 5
        assert calls == ["toggle_window", "toggle_camera", "toggle_privacy", "preset:stream", "quit"]
        tray.stop()
        assert created_icons[0].stopped is True
        assert tray.active is False


# --------------------------------------------------------------------------- #
# Preview optimization & non-blocking close
# --------------------------------------------------------------------------- #
class TestPerformanceHelpers:
    def test_should_render_preview_skips_minimised_or_unchanged(self):
        from mirrorlab.desktop.devices import should_render_preview

        assert not should_render_preview(
            running=True,
            has_frame=True,
            visible=False,
            sequence=2,
            last_sequence=1,
            canvas_size=(640, 360),
            last_canvas_size=(640, 360),
        )
        assert not should_render_preview(
            running=True,
            has_frame=True,
            visible=True,
            sequence=2,
            last_sequence=2,
            canvas_size=(640, 360),
            last_canvas_size=(640, 360),
        )
        assert should_render_preview(
            running=True,
            has_frame=True,
            visible=True,
            sequence=3,
            last_sequence=2,
            canvas_size=(640, 360),
            last_canvas_size=(640, 360),
        )
        # Window resized with same frame still re-renders cleanly
        assert should_render_preview(
            running=True,
            has_frame=True,
            visible=True,
            sequence=2,
            last_sequence=2,
            canvas_size=(800, 450),
            last_canvas_size=(640, 360),
        )

    def test_cap_preview_size_bounds_large_canvas(self):
        from mirrorlab.desktop.devices import MAX_PREVIEW_HEIGHT, MAX_PREVIEW_WIDTH, cap_preview_size

        assert cap_preview_size(3840, 2160) == (MAX_PREVIEW_WIDTH, MAX_PREVIEW_HEIGHT)
        assert cap_preview_size(640, 360) == (640, 360)
        assert cap_preview_size(0, 1) == (2, 2)

    def test_frame_to_ppm_downscales_with_cap_and_returns_valid_ppm(self):
        import numpy as np

        from mirrorlab.desktop.window import frame_to_ppm

        frame = np.full((720, 1280, 3), (10, 20, 30), dtype=np.uint8)
        ppm, width, height = frame_to_ppm(frame, 320, 180)
        assert (width, height) == (320, 180)
        assert ppm.startswith(b"P6 320 180 255\n")
        assert len(ppm) == len(b"P6 320 180 255\n") + 320 * 180 * 3

    def test_non_blocking_shutdown_returns_immediately_and_destroys_after_stop(self):
        import threading
        import time

        from mirrorlab.desktop.window import _shutdown_async

        stop_started = threading.Event()
        release_stop = threading.Event()
        destroyed = threading.Event()
        scheduled = []

        class SlowRunner:
            running = True

            def request_stop(self):
                pass

            def stop(self, timeout=4.0):
                stop_started.set()
                release_stop.wait(timeout=2.0)
                self.running = False
                return True

        def fake_dispatch(fn):
            scheduled.append(fn)
            fn()

        start = time.monotonic()
        _shutdown_async(SlowRunner(), timeout=2.0, on_done=lambda: fake_dispatch(destroyed.set))
        elapsed = time.monotonic() - start
        assert elapsed < 0.2
        assert stop_started.wait(timeout=1.0)
        assert not destroyed.is_set()
        release_stop.set()
        assert destroyed.wait(timeout=1.0)


# --------------------------------------------------------------------------- #
# Packaging & licence metadata
# --------------------------------------------------------------------------- #
class TestDesktopExtrasMetadata:
    def test_pyproject_declares_desktop_extras_and_keeps_it_out_of_default_deps(self):
        repo_root = Path(__file__).resolve().parent.parent
        text = (repo_root / "pyproject.toml").read_text(encoding="utf-8")
        assert "desktop-extras" in text
        assert "pystray>=0.19" in text
        assert "pynput>=1.7" in text

    def test_third_party_licenses_records_pystray_and_pynput_lgpl(self):
        repo_root = Path(__file__).resolve().parent.parent
        text = (repo_root / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
        assert "pystray" in text
        assert "pynput" in text
        assert "LGPL-3.0" in text


# --------------------------------------------------------------------------- #
# Review fixes: optional-extra failures, listener readiness, close, presets
# --------------------------------------------------------------------------- #
def _raise_for_modules(monkeypatch, prefixes, error):
    """Make ``import <prefix>...`` raise ``error`` through ``builtins.__import__``."""
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.split(".")[0] in prefixes:
            raise error
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)


def _make_tray(**overrides):
    from mirrorlab.desktop.tray import TrayController

    options = {
        "dispatch": lambda fn: fn(),
        "on_toggle_window": lambda: None,
        "on_toggle_camera": lambda: None,
        "on_toggle_privacy": lambda: None,
        "on_select_preset": lambda _p: None,
        "on_quit": lambda: None,
        "presets_provider": lambda: [],
        "labels_provider": lambda: {},
        "system": "Linux",
        "env": {},
    }
    options.update(overrides)
    return TrayController(**options)


def _make_hotkeys(**overrides):
    from mirrorlab.desktop.hotkeys import HotkeyManager

    options = {
        "bindings": {"privacy": "Ctrl+Alt+P"},
        "on_action": lambda _a: None,
        "dispatch": lambda fn: fn(),
        "system": "Linux",
        "env": {},
    }
    options.update(overrides)
    return HotkeyManager(**options)


class TestOptionalExtraFailures:
    def test_pynput_display_error_reports_failed_not_crash(self, monkeypatch):
        _raise_for_modules(monkeypatch, {"pynput"}, RuntimeError("no X display"))
        manager = _make_hotkeys()
        assert manager.start() is False
        assert manager.active is False
        assert manager.state == "failed"
        assert "no X display" in manager.detail

    def test_pynput_import_error_still_reports_missing(self, monkeypatch):
        _raise_for_modules(monkeypatch, {"pynput"}, ImportError("nope"))
        manager = _make_hotkeys()
        assert manager.start() is False
        assert manager.state == "missing"

    def test_pystray_display_error_reports_failed_not_crash(self, monkeypatch):
        _raise_for_modules(monkeypatch, {"pystray"}, RuntimeError("no X display"))
        tray = _make_tray()
        assert tray.start() is False
        assert tray.active is False
        assert tray.state == "failed"
        assert "no X display" in tray.detail

    def test_pystray_import_error_still_reports_missing(self, monkeypatch):
        _raise_for_modules(monkeypatch, {"pystray"}, ImportError("nope"))
        tray = _make_tray()
        assert tray.start() is False
        assert tray.state == "missing"

    def test_injected_importer_errors_are_classified_too(self):
        def boom(_name):
            raise RuntimeError("Xlib.error.DisplayNameError")

        manager = _make_hotkeys(importer=boom)
        assert manager.start() is False
        assert manager.state == "failed"
        tray = _make_tray(importer=boom)
        assert tray.start() is False
        assert tray.state == "failed"


class TestHotkeyListenerReadiness:
    @staticmethod
    def _keyboard(listener_cls):
        return SimpleNamespace(GlobalHotKeys=listener_cls)

    def test_listener_that_never_runs_reports_failed_with_permission_hint(self):
        stops = []

        class DeadListener:
            running = False

            def __init__(self, mapping):
                self.mapping = mapping

            def start(self):
                pass

            def wait(self):
                pass

            def is_alive(self):
                return False

            def stop(self):
                stops.append(True)

        manager = _make_hotkeys(system="Darwin", importer=lambda _n: self._keyboard(DeadListener))
        assert manager.start() is False
        assert manager.active is False
        assert manager.state == "failed"
        assert "Accessibility" in manager.detail
        assert "Privacy & Security" in manager.detail
        assert manager._listener is None
        assert stops == [True]

    def test_listener_that_never_becomes_ready_times_out_as_failed(self, monkeypatch):
        import mirrorlab.desktop.hotkeys as hotkeys_mod

        monkeypatch.setattr(hotkeys_mod, "LISTENER_READY_TIMEOUT", 0.05)
        release = threading.Event()

        class HangingListener:
            running = True

            def __init__(self, mapping):
                pass

            def start(self):
                pass

            def wait(self):
                release.wait(5.0)

            def is_alive(self):
                return True

            def stop(self):
                release.set()

        manager = _make_hotkeys(system="Linux", importer=lambda _n: self._keyboard(HangingListener))
        started = time.monotonic()
        assert manager.start() is False
        assert time.monotonic() - started < 2.0
        assert manager.state == "failed"
        release.set()

    def test_running_listener_is_active(self):
        class GoodListener:
            running = True

            def __init__(self, mapping):
                pass

            def start(self):
                pass

            def wait(self):
                pass

            def is_alive(self):
                return True

            def stop(self):
                pass

        manager = _make_hotkeys(system="Darwin", importer=lambda _n: self._keyboard(GoodListener))
        assert manager.start() is True
        assert manager.state == "active"
        manager.stop()


class _Var:
    def __init__(self, value=None):
        self._value = value

    def get(self):
        return self._value

    def set(self, value):
        self._value = value


def _window_stub(tmp_path, profiles):
    from mirrorlab.desktop.prefs import DesktopPrefs

    settings = tmp_path / "studio.json"
    settings.write_text(json.dumps({"profiles": profiles}), encoding="utf-8")
    toasts = []
    stub = SimpleNamespace(
        prefs=DesktopPrefs(),
        _settings_path=settings,
        _preset_keys=[],
        preset_var=_Var(),
        bg_var=_Var("blur"),
        frame_var=_Var(False),
        light_var=_Var(False),
        gesture_var=_Var(True),
        toasts=toasts,
        restarts=[],
    )
    stub._preset_label = lambda key: key
    stub.t = lambda key, **values: key
    stub.show_toast = lambda message, seconds=4.0: toasts.append(message)
    stub._update_image_label = lambda: None
    stub._save_prefs = lambda: None
    stub.restart_if_running = lambda: stub.restarts.append(True)
    return stub


class TestPresetBackgroundImage:
    def test_preset_without_image_clears_previous_image(self, tmp_path):
        from mirrorlab.desktop.window import MirrorLabWindow

        image = tmp_path / "bg.png"
        image.write_bytes(b"x")
        stub = _window_stub(
            tmp_path,
            {
                "with_image": {"background": "replace", "background_image": str(image)},
                "plain": {"background": "blur"},
            },
        )
        MirrorLabWindow.select_preset(stub, "with_image")
        assert stub.prefs.background_image == str(image)
        assert stub.bg_var.get() == "replace"

        MirrorLabWindow.select_preset(stub, "plain")
        assert stub.prefs.background_image == ""
        assert stub.bg_var.get() == "blur"
        assert MirrorLabWindow.build_settings(stub).background_image == ""

    def test_manual_image_overrides_preset_until_next_preset_clears_it(self, tmp_path):
        from mirrorlab.desktop.window import MirrorLabWindow

        manual = tmp_path / "manual.png"
        manual.write_bytes(b"x")
        stub = _window_stub(tmp_path, {"plain": {"background": "blur"}})
        stub.prefs.preset = "plain"
        stub.prefs.background_image = str(manual)
        stub.bg_var.set("replace")
        assert MirrorLabWindow.build_settings(stub).background_image == str(manual)

        MirrorLabWindow.select_preset(stub, "plain")
        assert stub.prefs.background_image == ""
        assert MirrorLabWindow.build_settings(stub).background_image == ""


class TestWindowCloseNeverHangs:
    def test_close_arms_watchdog_before_slow_tray_and_hotkey_stop(self, monkeypatch):
        import mirrorlab.desktop.window as window_mod

        events = []
        release = threading.Event()
        stopped = threading.Event()

        def slow_stop(name):
            def stop():
                events.append(f"{name}-stop-start")
                release.wait(5.0)
                stopped.set()

            return stop

        monkeypatch.setattr(window_mod, "_shutdown_async", lambda *_a, **_k: events.append("shutdown"))
        tk_error = type("TclError", (Exception,), {})
        root = SimpleNamespace(
            after=lambda ms, fn=None: events.append("after") or "job",
            after_cancel=lambda _job: None,
            withdraw=lambda: events.append("withdraw"),
        )
        stub = SimpleNamespace(
            _closing=False,
            _wanted=True,
            _restart_pending=True,
            _preview_job=None,
            _status_job=None,
            _toast_job=None,
            _tk=SimpleNamespace(TclError=tk_error),
            root=root,
            runner=SimpleNamespace(),
            _tray=SimpleNamespace(stop=slow_stop("tray")),
            _hotkeys=SimpleNamespace(stop=slow_stop("hotkeys")),
            _save_prefs=lambda: None,
            _dispatch=lambda fn: None,
            _finalize_destroy=lambda: None,
        )
        stub._stop_service = window_mod.MirrorLabWindow._stop_service
        started = time.monotonic()
        window_mod.MirrorLabWindow.close(stub)
        assert time.monotonic() - started < 1.0
        assert "after" in events  # destroy watchdog armed
        assert "shutdown" in events
        # Slow stops run off the calling thread, after the watchdog exists.
        assert events.index("after") < events.index("shutdown")
        release.set()
        assert stopped.wait(2.0)
        assert events.index("after") < events.index("tray-stop-start")
        assert events.index("after") < events.index("hotkeys-stop-start")


# --------------------------------------------------------------------------- #
# UI helpers: cover text, image thumbnail, gesture feedback chip, clear_image
# --------------------------------------------------------------------------- #
class TestCoverTextHelpers:
    def test_truncate_cover_input_preserves_trailing_space_and_clamps(self):
        from mirrorlab.desktop.ui_helpers import truncate_cover_input
        from mirrorlab.studio.settings import MAX_COVER_TEXT

        assert truncate_cover_input("Hello ") == "Hello "
        assert truncate_cover_input("Line1\nLine2\t\x00!") == "Line1 Line2 !"
        assert len(truncate_cover_input("a" * (MAX_COVER_TEXT + 25))) == MAX_COVER_TEXT

    def test_normalize_cover_text_collapses_whitespace_and_keeps_case_and_unicode(self):
        from mirrorlab.desktop.ui_helpers import normalize_cover_text

        assert normalize_cover_text("  En   reunión — vuelvo  pronto  ") == "En reunión — vuelvo pronto"
        assert normalize_cover_text("   ") == ""
        assert len(normalize_cover_text("é" * 120)) == 80

    def test_resolve_cover_text_pref_stores_empty_for_default_or_blank(self):
        from mirrorlab.desktop.ui_helpers import resolve_cover_text_pref

        assert resolve_cover_text_pref("", "Be right back") == ("", "Be right back")
        assert resolve_cover_text_pref("   ", "Vuelvo enseguida") == ("", "Vuelvo enseguida")
        assert resolve_cover_text_pref("  Be   right back ", "Be right back") == ("", "Be right back")
        assert resolve_cover_text_pref("Back at 3:00 PM", "Be right back") == (
            "Back at 3:00 PM",
            "Back at 3:00 PM",
        )

    def test_format_cover_counter(self):
        from mirrorlab.desktop.ui_helpers import format_cover_counter

        assert format_cover_counter("") == "0/80"
        assert format_cover_counter("Be right back") == "13/80"
        assert format_cover_counter("x" * 80) == "80/80"


class TestBackgroundThumbnailHelpers:
    def test_format_image_name_short_and_long(self):
        from mirrorlab.desktop.ui_helpers import format_image_name

        assert format_image_name("") == ""
        assert format_image_name("/tmp/office.png") == "office.png"
        long_name = format_image_name("/tmp/my_very_long_home_office_background_photo.jpeg", max_chars=24)
        assert len(long_name) <= 24
        assert long_name.endswith(".jpeg")
        assert "…" in long_name

    def test_load_thumbnail_ppm_handles_missing_and_valid_images(self, tmp_path):
        import cv2
        import numpy as np

        from mirrorlab.desktop.ui_helpers import THUMBNAIL_SIZE, load_thumbnail_ppm

        assert load_thumbnail_ppm("") is None
        assert load_thumbnail_ppm(tmp_path / "does_not_exist.png") is None
        bad = tmp_path / "corrupt.png"
        bad.write_bytes(b"not an image")
        assert load_thumbnail_ppm(bad) is None

        # Solid BGR colour (10, 20, 30) -> RGB (30, 20, 10)
        wide = tmp_path / "wide.png"
        cv2.imwrite(str(wide), np.full((200, 600, 3), (10, 20, 30), dtype=np.uint8))
        result = load_thumbnail_ppm(wide)
        assert result is not None
        ppm, w, h = result
        assert (w, h) == THUMBNAIL_SIZE
        header = f"P6 {w} {h} 255\n".encode("ascii")
        assert ppm.startswith(header)
        payload = ppm[len(header) :]
        assert len(payload) == w * h * 3
        assert payload[:3] == bytes((30, 20, 10))

        # Portrait image also produces exact 16:9 thumbnail via center-crop
        tall = tmp_path / "tall.png"
        cv2.imwrite(str(tall), np.full((600, 200, 3), (40, 50, 60), dtype=np.uint8))
        tall_result = load_thumbnail_ppm(tall)
        assert tall_result is not None
        assert tall_result[1:] == THUMBNAIL_SIZE


class TestGestureChipHelper:
    def test_chip_hidden_when_offline_or_no_gesture(self):
        from mirrorlab.desktop.ui_helpers import build_gesture_chip

        assert (
            build_gesture_chip({"gesture": "open_palm", "gesture_progress": 0.5}, live=False).visible is False
        )
        assert build_gesture_chip({}, live=True).visible is False
        assert build_gesture_chip({"gesture": "", "gesture_progress": 0.5}, live=True).visible is False
        assert build_gesture_chip({"gesture": "none", "gesture_progress": 0.2}, live=True).visible is False

    def test_chip_visible_and_localized_with_clamped_progress(self):
        from mirrorlab.desktop.ui_helpers import build_gesture_chip

        en = build_gesture_chip({"gesture": "open_palm", "gesture_progress": 0.65}, live=True, lang="en")
        assert en.visible is True
        assert "Hand:" in en.text and "Open palm" in en.text
        assert en.progress == pytest.approx(0.65)

        es = build_gesture_chip({"gesture": "open_palm", "gesture_progress": 1.4}, live=True, lang="es")
        assert es.visible is True
        assert "Mano:" in es.text and "Palma abierta" in es.text
        assert es.progress == pytest.approx(1.0)

        neg = build_gesture_chip({"gesture": "peace", "gesture_progress": -0.5}, live=True, lang="en")
        assert neg.visible is True and neg.progress == pytest.approx(0.0)


class TestWindowCoverTextAndImageActions:
    def _make_cover_stub(self, *, running: bool = True, lang: str = "en"):
        from mirrorlab.desktop.prefs import DesktopPrefs
        from mirrorlab.desktop.strings import translate
        from mirrorlab.desktop.window import MirrorLabWindow
        from mirrorlab.studio.state import ActionResult

        applied = []
        saved = []
        scheduled = []
        cancelled = []
        counter_cfg = []
        preview_cfg = []
        tk_error = type("TclError", (Exception,), {})

        def fake_after(ms, fn):
            job = f"job-{len(scheduled) + 1}"
            scheduled.append((ms, fn, job))
            return job

        stub = SimpleNamespace(
            prefs=DesktopPrefs(),
            lang=lang,
            _tk=SimpleNamespace(TclError=tk_error),
            _closing=False,
            _destroyed=False,
            _cover_text_job=None,
            _updating_cover_text=False,
            _last_applied_cover_text=None,
            cover_text_var=_Var(translate(lang, "privacy.away")),
            cover_text_counter=SimpleNamespace(configure=lambda **kw: counter_cfg.append(kw)),
            cover_preview_label=SimpleNamespace(configure=lambda **kw: preview_cfg.append(kw)),
            root=SimpleNamespace(after=fake_after, after_cancel=lambda j: cancelled.append(j)),
            runner=SimpleNamespace(
                running=running,
                apply=lambda action: (applied.append(action), ActionResult(True, "ok"))[1],
            ),
            t=lambda key, **values: translate(lang, key, **values),
            _save_prefs=lambda: saved.append(stub.prefs.cover_text),
            applied=applied,
            saved=saved,
            scheduled=scheduled,
            cancelled=cancelled,
            counter_cfg=counter_cfg,
            preview_cfg=preview_cfg,
        )
        for name in (
            "_cancel_cover_text_job",
            "_update_cover_text_ui",
            "_schedule_cover_text_commit",
            "_commit_cover_text",
            "_on_cover_text_write",
            "reset_cover_text",
        ):
            setattr(stub, name, getattr(MirrorLabWindow, name).__get__(stub, type(stub)))
        return stub

    def test_typing_truncates_at_80_and_debounces(self):
        stub = self._make_cover_stub(running=True)
        stub.cover_text_var.set("A" * 95)
        stub._on_cover_text_write()
        assert len(stub.cover_text_var.get()) == 80
        assert stub.counter_cfg[-1]["text"] == "80/80"
        assert len(stub.scheduled) == 1
        first_job = stub.scheduled[0][2]

        stub.cover_text_var.set("Back in 2 min")
        stub._on_cover_text_write()
        assert first_job in stub.cancelled
        assert len(stub.scheduled) == 2
        # Execute the debounced callback
        stub.scheduled[-1][1]()
        assert stub.prefs.cover_text == "Back in 2 min"
        assert stub.applied == ["text:Back in 2 min"]

    def test_commit_and_reset_persist_empty_for_default_and_apply_live(self):
        stub = self._make_cover_stub(running=True, lang="es")
        stub.cover_text_var.set("En llamada")
        stub._commit_cover_text(sync_entry=True)
        assert stub.prefs.cover_text == "En llamada"
        assert stub.applied == ["text:En llamada"]

        stub.reset_cover_text()
        assert stub.prefs.cover_text == ""
        assert stub.cover_text_var.get() == "Vuelvo enseguida"
        assert stub.applied[-1] == "text:Vuelvo enseguida"

    def test_commit_when_camera_off_persists_without_applying(self):
        stub = self._make_cover_stub(running=False, lang="en")
        stub.cover_text_var.set("Stepped away")
        stub._commit_cover_text(sync_entry=True)
        assert stub.prefs.cover_text == "Stepped away"
        assert stub.applied == []

    def test_clear_image_resets_to_blur_and_restarts(self, tmp_path):
        from mirrorlab.desktop.window import MirrorLabWindow

        stub = _window_stub(tmp_path, {})
        stub.prefs.background_image = str(tmp_path / "bg.jpg")
        stub.prefs.background = "replace"
        stub.bg_var.set("replace")
        saved = []
        updated = []
        stub._save_prefs = lambda: saved.append(True)
        stub._update_image_label = lambda: updated.append(True)

        MirrorLabWindow.clear_image(stub)
        assert stub.prefs.background_image == ""
        assert stub.prefs.background == "blur"
        assert stub.bg_var.get() == "blur"
        assert updated == [True]
        assert saved == [True]
        assert stub.restarts == [True]

        # Calling clear_image when already empty is a no-op
        MirrorLabWindow.clear_image(stub)
        assert len(stub.restarts) == 1


class TestPreviewFallback:
    @pytest.mark.parametrize(
        ("kind", "choice", "already", "expected"),
        [
            ("output", "vcam", False, True),
            ("output", "native", False, True),
            ("output", "none", False, False),
            ("output", "vcam", True, False),
            ("camera", "vcam", False, False),
            ("unexpected", "vcam", False, False),
            ("", "vcam", False, False),
        ],
    )
    def test_only_a_first_output_failure_falls_back(self, kind, choice, already, expected):
        from mirrorlab.desktop.ui_helpers import should_fall_back_to_preview

        assert should_fall_back_to_preview(kind, choice, already) is expected


class TestDrawnControlHelpers:
    def test_every_background_mode_has_a_distinct_tile_palette(self):
        from mirrorlab.desktop.ui_helpers import tile_palette

        backgrounds = {tile_palette(m).background for m in ("off", "blur", "replace", "green", "black")}
        assert len(backgrounds) == 5
        assert tile_palette("green").background == "#00b140"
        assert tile_palette("black").background == "#000000"
        assert tile_palette("unknown") == tile_palette("off")

    def test_switch_knob_sits_at_the_right_when_on_and_left_when_off(self):
        from mirrorlab.desktop.ui_helpers import switch_geometry

        assert switch_geometry(True, 44, 24) == 32.0
        assert switch_geometry(False, 44, 24) == 12.0

    def test_new_enhancement_descriptions_exist_in_both_languages(self):
        from mirrorlab.desktop.strings import STRINGS

        for lang in ("en", "es"):
            for key in ("enhance.frame.desc", "enhance.light.desc", "enhance.gestures.desc"):
                assert STRINGS[lang][key]
