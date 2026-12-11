"""Start the packaged app, verify its frozen vcam self-test, wait for its first frame, then close it.

    python packaging/gui_smoke.py dist/MirrorLab/MirrorLab[.exe] [--self-test-report self-test.json]

Runs with the built-in test pattern and no virtual camera, so it needs a display
but no webcam. In frozen builds it also asserts that the self-test ``vcam`` check
imported ``pyvirtualcam`` and found at least one registered backend. Exit code 0
means every check passed and the studio pipeline rendered a frame into the window.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

TIMEOUT_SECONDS = 150


def verify_selftest_report(report: Dict[str, Any]) -> Tuple[bool, str]:
    """Assert that a ``--self-test`` JSON report is healthy (and proved vcam imports when frozen)."""
    if not report.get("ok"):
        failed = report.get("failed") or []
        return False, f"self-test reported failures: {failed}"

    checks = report.get("checks")
    if not isinstance(checks, dict):
        return False, "self-test report is missing 'checks'"

    if report.get("frozen"):
        vcam = checks.get("vcam")
        if not isinstance(vcam, dict):
            return False, f"frozen build vcam check did not pass: {vcam!r}"
        if not vcam.get("available"):
            return False, f"frozen build vcam check missing bundled pyvirtualcam: {vcam!r}"
        backends = vcam.get("backends")
        if not isinstance(backends, list) or not backends:
            return False, f"frozen build pyvirtualcam registered no backends: {vcam!r}"
        return True, f"vcam ok ({vcam.get('version', 'unknown')}: {', '.join(str(b) for b in backends)})"

    return True, "self-test ok"


def _load_or_run_selftest(exe: Path, report_path: Optional[Path], workdir: Path) -> Tuple[bool, str]:
    target = report_path
    if target is None:
        target = workdir / "self-test.json"
        proc = subprocess.run(
            [str(exe), "--self-test", str(target)],
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        if proc.returncode != 0:
            detail = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else proc.stderr
            return False, f"--self-test exited with code {proc.returncode}:\n{detail}"
    if not target.is_file():
        return False, f"self-test report not found: {target}"
    try:
        report = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return False, f"could not parse self-test report {target}: {exc}"
    return verify_selftest_report(report)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Smoke-test the MirrorLab desktop executable.")
    parser.add_argument("executable", help="Path to MirrorLab executable")
    parser.add_argument(
        "--self-test-report",
        type=Path,
        default=None,
        help="Optional existing --self-test JSON report to verify (runs --self-test if omitted)",
    )
    args = parser.parse_args(argv)
    exe = Path(args.executable)

    with tempfile.TemporaryDirectory() as folder:
        workdir = Path(folder)
        selftest_ok, selftest_msg = _load_or_run_selftest(exe, args.self_test_report, workdir)
        if not selftest_ok:
            print(f"error: {selftest_msg}", file=sys.stderr)
            return 1
        print(f"ok: {selftest_msg}")

        ready = workdir / "ready"
        log = workdir / "output.log"
        with log.open("wb") as sink:
            process = subprocess.Popen(
                [
                    str(exe),
                    "--synthetic",
                    "--output",
                    "none",
                    "--autostart",
                    "--geometry",
                    "1120x700",
                    "--ready-file",
                    str(ready),
                ],
                stdout=sink,
                stderr=subprocess.STDOUT,
            )
            deadline = time.monotonic() + TIMEOUT_SECONDS
            try:
                while time.monotonic() < deadline:
                    if ready.exists():
                        print("ok: the window showed its first frame")
                        return 0
                    if process.poll() is not None:
                        print(f"the app exited early with code {process.returncode}")
                        break
                    time.sleep(0.5)
                else:
                    print(f"no frame after {TIMEOUT_SECONDS} s")
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(10)
                    except subprocess.TimeoutExpired:
                        process.kill()
        print("--- app output ---")
        print(log.read_text(errors="replace")[-4000:])
    return 1


if __name__ == "__main__":
    sys.exit(main())
