"""Export canonical OpenAPI 3.1 specification document from FastAPI app factory."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Final

from kanban.app import create_app

_REPO_ROOT_ANCHOR: Final[Path] = Path(__file__).resolve().parents[2]


def _is_within_root(real_target: str, real_root: str) -> bool:
    if real_target == real_root:
        return True
    prefix = real_root if real_root == os.sep else real_root + os.sep
    return real_target.startswith(prefix)


def _resolve_output_path(raw_path: str) -> Path:
    if not raw_path.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_path):  # noqa: PLR2004
        msg = f"Invalid OpenAPI output path: {raw_path!r}"
        raise ValueError(msg)
    candidate = Path(raw_path)
    if candidate.is_symlink():
        msg = f"Refusing symlink OpenAPI output path: {raw_path}"
        raise ValueError(msg)
    real_target = os.path.realpath(candidate)
    allowed = (_REPO_ROOT_ANCHOR, Path.cwd(), Path(tempfile.gettempdir()))
    if not any(_is_within_root(real_target, os.path.realpath(r)) for r in allowed):
        msg = f"OpenAPI output path escapes allowed roots: {raw_path}"
        raise ValueError(msg)
    return Path(real_target)


def export_openapi() -> str:
    """Generate deterministic, formatted OpenAPI JSON document with sorted keys."""
    app = create_app()
    openapi_doc: dict[str, Any] = app.openapi()
    return json.dumps(openapi_doc, indent=2, sort_keys=True) + "\n"


def main() -> None:
    """CLI entrypoint printing OpenAPI document to stdout or target file path."""
    output = export_openapi()
    if len(sys.argv) > 1:
        target_path = _resolve_output_path(sys.argv[1])
        target_path.write_text(output, encoding="utf-8")
    else:
        sys.stdout.write(output)


if __name__ == "__main__":
    main()
