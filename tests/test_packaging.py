"""Tests for packaging scripts, selftest vcam checks, workflows and distribution manifests."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import sys
import types
import xml.dom.minidom
from pathlib import Path
from typing import Any, Dict, Optional

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGING_DIR = REPO_ROOT / "packaging"


def _load_module(name: str, path: Path) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"cannot load {path}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------- #
# Version parsing helper (used by mirrorlab.spec and release workflow)
# --------------------------------------------------------------------------- #
class TestReadVersion:
    def test_reads_repo_version_file_without_importing_package(self) -> None:
        from mirrorlab.version import __version__

        helper = _load_module("_test_read_version", PACKAGING_DIR / "scripts" / "read_version.py")
        parsed = helper.read_version(REPO_ROOT / "src" / "mirrorlab" / "version.py")
        assert parsed == __version__

    def test_parses_version_info_tuple_without_executing_code(self, tmp_path: Path) -> None:
        helper = _load_module("_test_read_version_tuple", PACKAGING_DIR / "scripts" / "read_version.py")
        version_file = tmp_path / "version.py"
        version_file.write_text(
            "raise RuntimeError('must not execute')\n__version_info__ = (3, 1, 4)\n",
            encoding="utf-8",
        )
        assert helper.read_version(version_file) == "3.1.4"

    def test_parses_literal_version_string(self, tmp_path: Path) -> None:
        helper = _load_module("_test_read_version_str", PACKAGING_DIR / "scripts" / "read_version.py")
        version_file = tmp_path / "version.py"
        version_file.write_text('__version__ = "4.0.0-rc1"\n', encoding="utf-8")
        assert helper.read_version(version_file) == "4.0.0-rc1"

    def test_raises_on_missing_version(self, tmp_path: Path) -> None:
        helper = _load_module("_test_read_version_missing", PACKAGING_DIR / "scripts" / "read_version.py")
        version_file = tmp_path / "version.py"
        version_file.write_text('CODENAME = "Studio"\n', encoding="utf-8")
        with pytest.raises(ValueError, match="version"):
            helper.read_version(version_file)

    def test_raises_on_missing_file(self, tmp_path: Path) -> None:
        helper = _load_module("_test_read_version_enoent", PACKAGING_DIR / "scripts" / "read_version.py")
        with pytest.raises(FileNotFoundError):
            helper.read_version(tmp_path / "nope.py")

    def test_spec_uses_version_file_and_does_not_swallow_mediapipe_errors(self) -> None:
        spec_text = (PACKAGING_DIR / "mirrorlab.spec").read_text(encoding="utf-8")
        assert '"2.2.0"' not in spec_text
        assert "version.py" in spec_text
        assert 'collect_all("mediapipe")' in spec_text
        assert 'for package in ("mediapipe", "pyvirtualcam")' not in spec_text


# --------------------------------------------------------------------------- #
# Selftest vcam check & gui_smoke verification
# --------------------------------------------------------------------------- #
class TestSelftestVCam:
    def test_vcam_present_reports_backends_without_opening_device(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mirrorlab.desktop import selftest

        fake_camera_mod = types.ModuleType("pyvirtualcam.camera")
        fake_camera_mod.BACKENDS = {"unitycapture": object, "obs": object}  # type: ignore[attr-defined]

        fake_pkg = types.ModuleType("pyvirtualcam")
        fake_pkg.__version__ = "0.15.0"  # type: ignore[attr-defined]
        fake_pkg.camera = fake_camera_mod  # type: ignore[attr-defined]

        def _forbidden_camera(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError("selftest must not open a virtual camera device")

        fake_pkg.Camera = _forbidden_camera  # type: ignore[attr-defined]

        real_import = selftest.importlib.import_module

        def fake_import(name: str, package: Optional[str] = None) -> Any:
            if name == "pyvirtualcam":
                return fake_pkg
            if name == "pyvirtualcam.camera":
                return fake_camera_mod
            return real_import(name, package)

        monkeypatch.setattr(selftest.importlib, "import_module", fake_import)

        result = selftest.check_vcam()
        assert result["available"] is True
        assert result["version"] == "0.15.0"
        assert result["backends"] == ["obs", "unitycapture"]

    def test_vcam_absent_reports_not_installed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from mirrorlab.desktop import selftest

        real_import = selftest.importlib.import_module

        def fake_import(name: str, package: Optional[str] = None) -> Any:
            if name == "pyvirtualcam":
                raise ModuleNotFoundError("No module named 'pyvirtualcam'", name="pyvirtualcam")
            return real_import(name, package)

        monkeypatch.setattr(selftest.importlib, "import_module", fake_import)

        result = selftest.check_vcam()
        assert result["available"] is False
        assert result["backends"] == []

    def test_vcam_broken_native_backend_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from mirrorlab.desktop import selftest

        real_import = selftest.importlib.import_module

        def fake_import(name: str, package: Optional[str] = None) -> Any:
            if name == "pyvirtualcam":
                raise ModuleNotFoundError(
                    "No module named 'pyvirtualcam._native_linux_v4l2loopback'",
                    name="pyvirtualcam._native_linux_v4l2loopback",
                )
            return real_import(name, package)

        monkeypatch.setattr(selftest.importlib, "import_module", fake_import)

        with pytest.raises(ModuleNotFoundError):
            selftest.check_vcam()

    def test_vcam_empty_backends_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from mirrorlab.desktop import selftest

        fake_camera_mod = types.ModuleType("pyvirtualcam.camera")
        fake_camera_mod.BACKENDS = {}  # type: ignore[attr-defined]
        fake_pkg = types.ModuleType("pyvirtualcam")
        fake_pkg.__version__ = "0.15.0"  # type: ignore[attr-defined]
        fake_pkg.camera = fake_camera_mod  # type: ignore[attr-defined]

        real_import = selftest.importlib.import_module

        def fake_import(name: str, package: Optional[str] = None) -> Any:
            if name == "pyvirtualcam":
                return fake_pkg
            if name == "pyvirtualcam.camera":
                return fake_camera_mod
            return real_import(name, package)

        monkeypatch.setattr(selftest.importlib, "import_module", fake_import)

        with pytest.raises(RuntimeError, match="backend"):
            selftest.check_vcam()

    @pytest.mark.parametrize(
        ("frozen", "available", "expected_exit"),
        [(False, True, 0), (False, False, 0), (True, False, 1)],
    )
    def test_selftest_run_records_vcam_check(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        frozen: bool,
        available: bool,
        expected_exit: int,
    ) -> None:
        from mirrorlab.desktop import selftest
        from mirrorlab.studio.vcam import VCamStatus

        fake_camera_mod = types.ModuleType("pyvirtualcam.camera")
        fake_camera_mod.BACKENDS = {"v4l2loopback": object}  # type: ignore[attr-defined]
        fake_pkg = types.ModuleType("pyvirtualcam")
        fake_pkg.__version__ = "0.15.0"  # type: ignore[attr-defined]
        fake_pkg.camera = fake_camera_mod  # type: ignore[attr-defined]

        monkeypatch.setattr(sys, "frozen", frozen, raising=False)
        real_import = selftest.importlib.import_module

        def fake_import(name: str, package: Optional[str] = None) -> Any:
            if name == "pyvirtualcam":
                if not available:
                    raise ModuleNotFoundError(name=name)
                return fake_pkg
            if name == "pyvirtualcam.camera":
                return fake_camera_mod
            if name in {"tkinter", "cv2", "numpy", "mediapipe"}:
                mod = types.ModuleType(name)
                mod.__version__ = "1.0.0"  # type: ignore[attr-defined]
                return mod
            return real_import(name, package)

        monkeypatch.setattr(selftest.importlib, "import_module", fake_import)

        class _FakeSession:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            def run(self, max_frames: int = 20) -> Any:
                return types.SimpleNamespace(frames=max_frames, fps=40.0, fail_closed_frames=0)

        import mirrorlab.studio.session as session_mod
        import mirrorlab.studio.vcam as vcam_mod

        monkeypatch.setattr(session_mod, "StudioSession", _FakeSession)
        monkeypatch.setattr(
            vcam_mod,
            "probe",
            lambda: VCamStatus(ready=False, platform="Linux", pyvirtualcam=True, fixes=["modprobe"]),
        )

        report_file = tmp_path / "self-test.json"
        exit_code = selftest.run(str(report_file))
        assert exit_code == expected_exit
        report = json.loads(report_file.read_text(encoding="utf-8"))
        assert report["ok"] is (expected_exit == 0)
        assert report["failed"] == (["vcam"] if expected_exit else [])
        if not available:
            assert report["checks"]["vcam"]["available"] is False
            return
        assert report["checks"]["vcam"] == {
            "available": True,
            "version": "0.15.0",
            "backends": ["v4l2loopback"],
        }


class TestGuiSmokeSelftestAssertion:
    def test_frozen_passes_when_vcam_imported_with_backends(self) -> None:
        smoke = _load_module("_test_gui_smoke", PACKAGING_DIR / "gui_smoke.py")
        report: Dict[str, Any] = {
            "ok": True,
            "frozen": True,
            "checks": {"vcam": {"available": True, "version": "0.15.0", "backends": ["obs"]}},
        }
        ok, message = smoke.verify_selftest_report(report)
        assert ok is True, message

    def test_frozen_fails_when_vcam_not_available(self) -> None:
        smoke = _load_module("_test_gui_smoke_no_vcam", PACKAGING_DIR / "gui_smoke.py")
        report: Dict[str, Any] = {
            "ok": True,
            "frozen": True,
            "checks": {"vcam": {"available": False, "backends": []}},
        }
        ok, message = smoke.verify_selftest_report(report)
        assert ok is False
        assert "vcam" in message.lower()

    def test_frozen_fails_when_vcam_check_failed(self) -> None:
        smoke = _load_module("_test_gui_smoke_failed", PACKAGING_DIR / "gui_smoke.py")
        report: Dict[str, Any] = {
            "ok": False,
            "frozen": True,
            "failed": ["vcam"],
            "checks": {"vcam": "FAILED: ImportError: broken"},
        }
        ok, _ = smoke.verify_selftest_report(report)
        assert ok is False

    def test_non_frozen_allows_absent_vcam(self) -> None:
        smoke = _load_module("_test_gui_smoke_nonfrozen", PACKAGING_DIR / "gui_smoke.py")
        report: Dict[str, Any] = {
            "ok": True,
            "frozen": False,
            "checks": {"vcam": {"available": False, "backends": []}},
        }
        ok, message = smoke.verify_selftest_report(report)
        assert ok is True, message


# --------------------------------------------------------------------------- #
# Distribution manifests & update_manifests.py
# --------------------------------------------------------------------------- #
class TestUpdateManifests:
    def _copy_templates(self, dest: Path) -> Path:
        for subdir in ("homebrew", "winget", "flatpak", "linux", "icons"):
            src = PACKAGING_DIR / subdir
            if src.exists():
                shutil.copytree(src, dest / subdir)
        return dest

    def test_parse_checksums_supports_standard_formats(self, tmp_path: Path) -> None:
        updater = _load_module("_test_update_manifests", PACKAGING_DIR / "scripts" / "update_manifests.py")
        sha_a = "a" * 64
        sha_b = "b" * 64
        sha_c = "c" * 64
        sums = tmp_path / "SHA256SUMS.txt"
        sums.write_text(
            f"# release checksums\n"
            f"{sha_a}  MirrorLab-3.0.0-macos-arm64.dmg\n"
            f"{sha_b} *MirrorLab-3.0.0-windows-setup.exe\n"
            f"{sha_c}  ./MirrorLab-3.0.0-linux-x86_64.tar.gz\n",
            encoding="utf-8",
        )
        parsed = updater.parse_checksums(sums)
        assert parsed == {
            "MirrorLab-3.0.0-macos-arm64.dmg": sha_a,
            "MirrorLab-3.0.0-windows-setup.exe": sha_b,
            "MirrorLab-3.0.0-linux-x86_64.tar.gz": sha_c,
        }

    def test_update_manifests_fills_version_and_sha256_and_is_idempotent(self, tmp_path: Path) -> None:
        updater = _load_module(
            "_test_update_manifests_run", PACKAGING_DIR / "scripts" / "update_manifests.py"
        )
        pkg_copy = self._copy_templates(tmp_path / "packaging")

        sha_dmg = "1" * 64
        sha_exe = "2a" * 32
        sha_tar = "3f" * 32
        sums = tmp_path / "SHA256SUMS.txt"
        sums.write_text(
            f"{sha_dmg}  MirrorLab-3.0.0-macos-arm64.dmg\n"
            f"{sha_exe}  MirrorLab-3.0.0-windows-setup.exe\n"
            f"{sha_tar}  MirrorLab-3.0.0-linux-x86_64.tar.gz\n",
            encoding="utf-8",
        )

        updated = updater.update_manifests(
            version="3.0.0",
            checksums_path=sums,
            packaging_dir=pkg_copy,
            release_date="2026-12-15",
        )
        assert len(updated) == 6

        cask = (pkg_copy / "homebrew" / "mirrorlab.rb").read_text(encoding="utf-8")
        assert 'version "3.0.0"' in cask
        assert f'sha256 "{sha_dmg}"' in cask
        assert "MirrorLab-#{version}-macos-arm64.dmg" in cask

        winget_ver = yaml.safe_load((pkg_copy / "winget" / "TrinaxCode.MirrorLab.yaml").read_text("utf-8"))
        assert winget_ver["PackageVersion"] == "3.0.0"
        assert winget_ver["ManifestVersion"] >= "1.6.0"

        winget_inst = yaml.safe_load(
            (pkg_copy / "winget" / "TrinaxCode.MirrorLab.installer.yaml").read_text("utf-8")
        )
        assert winget_inst["PackageVersion"] == "3.0.0"
        assert str(winget_inst["ReleaseDate"]) == "2026-12-15"
        for entry in winget_inst["Installers"]:
            assert entry["InstallerSha256"] == sha_exe.upper()
            assert entry["InstallerUrl"].endswith("/v3.0.0/MirrorLab-3.0.0-windows-setup.exe")

        winget_loc = yaml.safe_load(
            (pkg_copy / "winget" / "TrinaxCode.MirrorLab.locale.en-US.yaml").read_text("utf-8")
        )
        assert winget_loc["PackageVersion"] == "3.0.0"
        assert winget_loc["ReleaseNotesUrl"].endswith("/v3.0.0")

        flatpak = yaml.safe_load(
            (pkg_copy / "flatpak" / "io.github.trinaxcode.MirrorLab.yml").read_text("utf-8")
        )
        archive_src = flatpak["modules"][0]["sources"][0]
        assert archive_src["url"].endswith("/v3.0.0/MirrorLab-3.0.0-linux-x86_64.tar.gz")
        assert archive_src["sha256"] == sha_tar.lower()

        metainfo_path = pkg_copy / "flatpak" / "io.github.trinaxcode.MirrorLab.metainfo.xml"
        doc = xml.dom.minidom.parse(str(metainfo_path))
        releases = doc.getElementsByTagName("release")
        assert releases[0].getAttribute("version") == "3.0.0"
        assert releases[0].getAttribute("date") == "2026-12-15"

        # Running a second time for a newer version must also work cleanly
        sha_dmg2 = "4" * 64
        sha_exe2 = "5b" * 32
        sha_tar2 = "6c" * 32
        sums.write_text(
            f"{sha_dmg2}  MirrorLab-3.1.0-macos-arm64.dmg\n"
            f"{sha_exe2}  MirrorLab-3.1.0-windows-setup.exe\n"
            f"{sha_tar2}  MirrorLab-3.1.0-linux-x86_64.tar.gz\n",
            encoding="utf-8",
        )
        updater.update_manifests(
            version="3.1.0",
            checksums_path=sums,
            packaging_dir=pkg_copy,
            release_date="2027-01-10",
        )
        cask2 = (pkg_copy / "homebrew" / "mirrorlab.rb").read_text(encoding="utf-8")
        assert 'version "3.1.0"' in cask2
        assert f'sha256 "{sha_dmg2}"' in cask2

    @pytest.mark.parametrize(
        ("bad_field", "message"), [(None, "Expected pattern"), ("version", "version"), ("digest", "digest")]
    )
    def test_render_failure_leaves_all_templates_unchanged(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_field: Optional[str], message: str
    ) -> None:
        updater = _load_module("_test_render_failure", PACKAGING_DIR / "scripts" / "update_manifests.py")
        pkg_copy = self._copy_templates(tmp_path / "packaging")
        metainfo = pkg_copy / "flatpak" / "io.github.trinaxcode.MirrorLab.metainfo.xml"
        if bad_field is None:
            metainfo.write_text("<component />", encoding="utf-8")
        else:
            replace = updater._replace_required

            def corrupt_render(text: str, pattern: str, replacement: str, label: str, **kwargs: Any) -> str:
                result = replace(text, pattern, replacement, label, **kwargs)
                if bad_field == "version" and label == str(metainfo):
                    return result.replace('version="3.1.0"', 'version="3.0.0"')
                if bad_field == "digest" and label.endswith(".rb"):
                    return result.replace("a" * 64, "z" * 64)
                return result

            monkeypatch.setattr(updater, "_replace_required", corrupt_render)
        before = {path: path.read_bytes() for path in pkg_copy.rglob("*") if path.is_file()}
        sums = tmp_path / "SHA256SUMS.txt"
        sums.write_text(
            f"{'a' * 64}  MirrorLab-3.1.0-macos-arm64.dmg\n"
            f"{'b' * 64}  MirrorLab-3.1.0-windows-setup.exe\n"
            f"{'c' * 64}  MirrorLab-3.1.0-linux-x86_64.tar.gz\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match=message):
            updater.update_manifests("3.1.0", sums, pkg_copy)
        assert {path: path.read_bytes() for path in before} == before

    def test_update_manifests_fails_when_artifact_missing_from_checksums(self, tmp_path: Path) -> None:
        updater = _load_module(
            "_test_update_manifests_err", PACKAGING_DIR / "scripts" / "update_manifests.py"
        )
        pkg_copy = self._copy_templates(tmp_path / "packaging")
        sums = tmp_path / "SHA256SUMS.txt"
        sums.write_text(f"{'a' * 64}  MirrorLab-3.0.0-macos-arm64.dmg\n", encoding="utf-8")
        with pytest.raises(ValueError, match=re.escape("MirrorLab-3.0.0-windows-setup.exe")):
            updater.update_manifests(version="3.0.0", checksums_path=sums, packaging_dir=pkg_copy)


# --------------------------------------------------------------------------- #
# Workflows sanity checks
# --------------------------------------------------------------------------- #
class TestWorkflows:
    def test_ci_workflow_runs_mypy_on_linux_312_and_keeps_gui_filter(self) -> None:
        ci = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))
        python_job = ci["jobs"]["python"]
        includes = python_job["strategy"]["matrix"]["include"]
        assert any(
            entry.get("os") == "ubuntu-24.04"
            and entry.get("python-version") == "3.12"
            and entry.get("typecheck") is True
            for entry in includes
        )
        steps = python_job["steps"]
        mypy_steps = [s for s in steps if "mypy" in str(s.get("run", ""))]
        assert len(mypy_steps) == 1
        assert "--follow-imports=silent src/mirrorlab/studio" in mypy_steps[0]["run"]
        test_steps = [s for s in steps if "pytest" in str(s.get("run", ""))]
        assert "not camera and not gui" in test_steps[0]["run"]

    def test_release_workflow_verifies_exact_artifacts_and_frozen_version(self) -> None:
        raw = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text("utf-8")
        workflow = yaml.safe_load(raw)
        assert "2>/dev/null || true" not in raw
        assert 'test -n "$(ls -A release)"' not in raw

        build_steps = "\n".join(str(s.get("run", "")) for s in workflow["jobs"]["build"]["steps"])
        publish_steps = "\n".join(str(s.get("run", "")) for s in workflow["jobs"]["publish"]["steps"])

        for artifact in (
            "MirrorLab-${VERSION}-windows-setup.exe",
            "MirrorLab-${VERSION}-windows-portable.zip",
            "MirrorLab-${VERSION}-macos-arm64.dmg",
            "mirrorlab_${VERSION}_amd64.deb",
            "MirrorLab-${VERSION}-linux-x86_64.tar.gz",
        ):
            assert artifact in build_steps
            assert artifact in publish_steps
        assert "self-test.json" in build_steps
        assert "SHA256SUMS.txt" in publish_steps
