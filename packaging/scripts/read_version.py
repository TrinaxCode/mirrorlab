"""Read MirrorLab's version from ``src/mirrorlab/version.py`` without importing the package.

Used by ``packaging/mirrorlab.spec``, release workflows and manifest scripts so
``src/mirrorlab/version.py`` stays the single source of truth without executing
package import side effects.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path
from typing import Optional

DEFAULT_VERSION_FILE = Path(__file__).resolve().parents[2] / "src" / "mirrorlab" / "version.py"


def _extract_target_name(node: ast.stmt) -> Optional[str]:
    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return node.target.id
    return None


def _extract_value(node: ast.stmt) -> Optional[ast.expr]:
    if isinstance(node, ast.Assign):
        return node.value
    if isinstance(node, ast.AnnAssign):
        return node.value
    return None


def read_version(version_file: Path = DEFAULT_VERSION_FILE) -> str:
    """Parse ``__version__`` or ``__version_info__`` from ``version_file`` using AST."""
    path = Path(version_file)
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))

    literal_version: Optional[str] = None
    info_version: Optional[str] = None

    for stmt in tree.body:
        name = _extract_target_name(stmt)
        value_node = _extract_value(stmt)
        if name is None or value_node is None:
            continue
        if name == "__version__":
            try:
                value = ast.literal_eval(value_node)
            except (ValueError, SyntaxError):
                continue
            if isinstance(value, str) and value.strip():
                literal_version = value.strip()
        elif name == "__version_info__":
            try:
                value = ast.literal_eval(value_node)
            except (ValueError, SyntaxError):
                continue
            if (
                isinstance(value, (tuple, list))
                and value
                and all(isinstance(part, (int, str)) and not isinstance(part, bool) for part in value)
            ):
                info_version = ".".join(str(part) for part in value)

    if literal_version is not None and info_version is not None and literal_version != info_version:
        raise ValueError(
            f"Conflicting __version__ ({literal_version!r}) and __version_info__ ({info_version!r}) in {path}"
        )
    if literal_version is not None:
        return literal_version
    if info_version is not None:
        return info_version
    raise ValueError(f"Could not parse __version__ or __version_info__ from {path}")


def main(argv: Optional[list] = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) > 1:
        print("usage: read_version.py [path/to/version.py]", file=sys.stderr)
        return 2
    target = Path(args[0]) if args else DEFAULT_VERSION_FILE
    print(read_version(target))
    return 0


if __name__ == "__main__":
    sys.exit(main())
