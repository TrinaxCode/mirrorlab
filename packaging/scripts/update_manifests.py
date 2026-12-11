"""Fill version and SHA-256 checksums in Homebrew, winget and Flathub manifests from SHA256SUMS.txt.

Usage:
    python packaging/scripts/update_manifests.py --checksums SHA256SUMS.txt [--version 3.0.0] [--release-date 2026-12-15]
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional

PACKAGING_DIR = Path(__file__).resolve().parent.parent
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _default_version() -> str:
    helper_path = Path(__file__).resolve().parent / "read_version.py"
    spec = importlib.util.spec_from_file_location("_mirrorlab_read_version", helper_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {helper_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return str(module.read_version())


def parse_checksums(checksums_path: Path) -> Dict[str, str]:
    """Parse a standard ``sha256sum`` file into ``{basename: lowercase_hex_digest}``."""
    path = Path(checksums_path)
    result: Dict[str, str] = {}
    for line_no, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            raise ValueError(f"Malformed checksum line {line_no} in {path}: {raw_line!r}")
        digest, filename = parts[0], parts[1].strip()
        if not _SHA256_RE.match(digest):
            raise ValueError(f"Invalid SHA-256 digest on line {line_no} of {path}: {digest!r}")
        if filename.startswith("*"):
            filename = filename[1:]
        basename = Path(filename).name
        if not basename:
            raise ValueError(f"Empty filename on line {line_no} of {path}")
        result[basename] = digest.lower()
    if not result:
        raise ValueError(f"No checksums found in {path}")
    return result


def _replace_required(text: str, pattern: str, replacement: str, label: str, flags: int = 0) -> str:
    updated, count = re.subn(pattern, replacement, text, flags=flags)
    if count == 0:
        raise ValueError(f"Expected pattern not found while updating {label}")
    return updated


def update_manifests(
    version: str,
    checksums_path: Path,
    packaging_dir: Path = PACKAGING_DIR,
    release_date: Optional[str] = None,
) -> List[Path]:
    """Update Homebrew, winget and Flatpak manifests with ``version`` and digests from ``checksums_path``."""
    if release_date is not None and not _DATE_RE.match(release_date):
        raise ValueError(f"Invalid --release-date {release_date!r}; expected YYYY-MM-DD")

    checksums = parse_checksums(checksums_path)
    artifacts = {
        "macos": f"MirrorLab-{version}-macos-arm64.dmg",
        "windows": f"MirrorLab-{version}-windows-setup.exe",
        "linux": f"MirrorLab-{version}-linux-x86_64.tar.gz",
    }
    missing = [name for name in artifacts.values() if name not in checksums]
    if missing:
        raise ValueError(f"Missing required artifact(s) in {checksums_path}: {', '.join(missing)}")

    macos_sha = checksums[artifacts["macos"]].lower()
    windows_sha = checksums[artifacts["windows"]].upper()
    linux_sha = checksums[artifacts["linux"]].lower()

    rendered: Dict[Path, str] = {}
    pkg_dir = Path(packaging_dir)

    # 1. Homebrew Cask
    cask_path = pkg_dir / "homebrew" / "mirrorlab.rb"
    cask_text = cask_path.read_text(encoding="utf-8")
    cask_text = _replace_required(
        cask_text,
        r'^(\s*version\s+)"[^"]+"',
        rf'\g<1>"{version}"',
        str(cask_path),
        flags=re.MULTILINE,
    )
    cask_text = _replace_required(
        cask_text,
        r'^(\s*sha256\s+)"[^"]+"',
        rf'\g<1>"{macos_sha}"',
        str(cask_path),
        flags=re.MULTILINE,
    )
    rendered[cask_path] = cask_text

    # 2. winget version manifest
    winget_version_path = pkg_dir / "winget" / "TrinaxCode.MirrorLab.yaml"
    wv_text = winget_version_path.read_text(encoding="utf-8")
    wv_text = _replace_required(
        wv_text,
        r"^(PackageVersion:\s*)\S+",
        rf"\g<1>{version}",
        str(winget_version_path),
        flags=re.MULTILINE,
    )
    rendered[winget_version_path] = wv_text

    # 3. winget installer manifest
    winget_installer_path = pkg_dir / "winget" / "TrinaxCode.MirrorLab.installer.yaml"
    wi_text = winget_installer_path.read_text(encoding="utf-8")
    wi_text = _replace_required(
        wi_text,
        r"^(PackageVersion:\s*)\S+",
        rf"\g<1>{version}",
        str(winget_installer_path),
        flags=re.MULTILINE,
    )
    windows_url = (
        f"https://github.com/TrinaxCode/mirrorlab/releases/download/v{version}/{artifacts['windows']}"
    )
    wi_text = _replace_required(
        wi_text,
        r"^(\s*InstallerUrl:\s*)\S+",
        rf"\g<1>{windows_url}",
        str(winget_installer_path),
        flags=re.MULTILINE,
    )
    wi_text = _replace_required(
        wi_text,
        r"^(\s*InstallerSha256:\s*)\S+",
        rf"\g<1>{windows_sha}",
        str(winget_installer_path),
        flags=re.MULTILINE,
    )
    if release_date is not None:
        wi_text = _replace_required(
            wi_text,
            r"^(ReleaseDate:\s*)\S+",
            rf"\g<1>{release_date}",
            str(winget_installer_path),
            flags=re.MULTILINE,
        )
    rendered[winget_installer_path] = wi_text

    # 4. winget locale manifest
    winget_locale_path = pkg_dir / "winget" / "TrinaxCode.MirrorLab.locale.en-US.yaml"
    wl_text = winget_locale_path.read_text(encoding="utf-8")
    wl_text = _replace_required(
        wl_text,
        r"^(PackageVersion:\s*)\S+",
        rf"\g<1>{version}",
        str(winget_locale_path),
        flags=re.MULTILINE,
    )
    wl_text = _replace_required(
        wl_text,
        r"^(ReleaseNotesUrl:\s*)https://github\.com/TrinaxCode/mirrorlab/releases/tag/v\S+",
        rf"\g<1>https://github.com/TrinaxCode/mirrorlab/releases/tag/v{version}",
        str(winget_locale_path),
        flags=re.MULTILINE,
    )
    rendered[winget_locale_path] = wl_text

    # 5. Flatpak manifest
    flatpak_yml_path = pkg_dir / "flatpak" / "io.github.trinaxcode.MirrorLab.yml"
    fp_text = flatpak_yml_path.read_text(encoding="utf-8")
    linux_url = f"https://github.com/TrinaxCode/mirrorlab/releases/download/v{version}/{artifacts['linux']}"
    fp_text = _replace_required(
        fp_text,
        r"^(\s*url:\s*)https://github\.com/TrinaxCode/mirrorlab/releases/download/\S+",
        rf"\g<1>{linux_url}",
        str(flatpak_yml_path),
        flags=re.MULTILINE,
    )
    fp_text = _replace_required(
        fp_text,
        r"^(\s*sha256:\s*)\S+",
        rf"\g<1>{linux_sha}",
        str(flatpak_yml_path),
        flags=re.MULTILINE,
    )
    rendered[flatpak_yml_path] = fp_text

    # 6. Flatpak AppStream metainfo
    metainfo_path = pkg_dir / "flatpak" / "io.github.trinaxcode.MirrorLab.metainfo.xml"
    meta_text = metainfo_path.read_text(encoding="utf-8")
    if release_date is not None:
        meta_text = _replace_required(
            meta_text,
            r'(<release\s+version=")[^"]+("\s+date=")[^"]+(")',
            rf"\g<1>{version}\g<2>{release_date}\g<3>",
            str(metainfo_path),
        )
    else:
        meta_text = _replace_required(
            meta_text,
            r'(<release\s+version=")[^"]+(")',
            rf"\g<1>{version}\g<2>",
            str(metainfo_path),
        )
    rendered[metainfo_path] = meta_text

    def require_fields(path: Path, pattern: str, expected: str, label: str, *, digest: bool = False) -> None:
        values = re.findall(pattern, rendered[path], flags=re.MULTILINE)
        if not values or any(
            value != expected or (digest and not _SHA256_RE.fullmatch(value)) for value in values
        ):
            raise ValueError(f"Unexpected {label} in {path}: {values!r}; expected {expected!r}")

    require_fields(cask_path, r'^\s*version\s+"([^"]+)"', version, "version")
    require_fields(cask_path, r'^\s*sha256\s+"([^"]+)"', macos_sha, "SHA-256 digest", digest=True)
    for path in (winget_version_path, winget_installer_path, winget_locale_path):
        require_fields(path, r"^PackageVersion:[ \t]*(\S+)", version, "version")
    require_fields(winget_installer_path, r"^\s*InstallerUrl:[ \t]*(\S+)", windows_url, "version URL")
    require_fields(
        winget_installer_path, r"^\s*InstallerSha256:[ \t]*(\S+)", windows_sha, "SHA-256 digest", digest=True
    )
    require_fields(
        winget_locale_path,
        r"^ReleaseNotesUrl:[ \t]*(\S+)",
        f"https://github.com/TrinaxCode/mirrorlab/releases/tag/v{version}",
        "version URL",
    )
    require_fields(flatpak_yml_path, r"^\s*url:[ \t]*(\S+)", linux_url, "version URL")
    require_fields(flatpak_yml_path, r"^\s*sha256:[ \t]*(\S+)", linux_sha, "SHA-256 digest", digest=True)
    releases = ET.fromstring(rendered[metainfo_path]).findall("./releases/release")
    if not releases or any(release.get("version") != version for release in releases):
        raise ValueError(f"Unexpected release version in {metainfo_path}; expected {version!r}")

    for path, content in rendered.items():
        path.write_text(content, encoding="utf-8")
    return list(rendered)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Update Homebrew, winget and Flathub manifests from a release SHA256SUMS.txt."
    )
    parser.add_argument("--checksums", required=True, type=Path, help="Path to SHA256SUMS.txt")
    parser.add_argument(
        "--version",
        default=None,
        help="Release version without leading 'v' (defaults to src/mirrorlab/version.py)",
    )
    parser.add_argument(
        "--packaging-dir",
        type=Path,
        default=PACKAGING_DIR,
        help="Path to the packaging directory (default: packaging/)",
    )
    parser.add_argument(
        "--release-date",
        default=None,
        help="Optional release date (YYYY-MM-DD) for winget and AppStream metadata",
    )
    args = parser.parse_args(argv)
    version = args.version or _default_version()
    updated = update_manifests(
        version=version,
        checksums_path=args.checksums,
        packaging_dir=args.packaging_dir,
        release_date=args.release_date,
    )
    for path in updated:
        print(f"updated {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
