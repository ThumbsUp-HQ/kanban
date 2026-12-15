"""Export canonical OpenAPI 3.1 specification document from FastAPI app factory."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Final

from kanban.app import create_app
from kanban.security.cli_paths import check_raw_path_text

_REPO_ROOT_ANCHOR: Final[Path] = Path(__file__).resolve().parents[2]


def _resolve_output_path(raw_path: str) -> Path:
    check_raw_path_text(raw_path, label="OpenAPI output path")
    candidate = Path(raw_path)
    if candidate.is_symlink():
        msg = f"Refusing symlink OpenAPI output path: {raw_path}"
        raise ValueError(msg)
    real_target = os.path.realpath(candidate)
    repo_dir = os.path.realpath(_REPO_ROOT_ANCHOR)
    if real_target == repo_dir or real_target.startswith(repo_dir + os.sep):
        return Path(real_target)
    cwd_dir = os.path.realpath(Path.cwd())
    if real_target == cwd_dir or real_target.startswith(cwd_dir + os.sep):
        return Path(real_target)
    tmp_dir = os.path.realpath(tempfile.gettempdir())
    if real_target != tmp_dir and not real_target.startswith(tmp_dir + os.sep):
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
