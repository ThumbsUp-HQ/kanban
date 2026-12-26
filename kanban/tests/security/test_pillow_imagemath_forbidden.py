# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Guard against CVE-2026-137940 (Pillow ImageMath) remaining unreachable."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from kanban.api.problems import ProblemException
from kanban.attachments.raster import ALLOWED_AVATAR_PIL_FORMATS, PIL_FORMAT_MAP
from kanban.attachments.sniff import ALLOWED_MEDIA_TYPES, sniff_media_type

REPO_ROOT = Path(__file__).resolve().parents[3]
PRODUCTION_DIRS = ("kanban", "database", "mcp", "agent", "deploy", "scripts")
FORBIDDEN_PILLOW_MODULES = frozenset({"ImageMath", "_imagingmath"})
FORBIDDEN_STRING_REFS = ("PIL.ImageMath", "PIL._imagingmath", "_imagingmath")


def _iter_production_python_files() -> list[Path]:
    files: list[Path] = []
    for rel_dir in PRODUCTION_DIRS:
        root = REPO_ROOT / rel_dir
        if not root.is_dir():
            continue
        files.extend(
            py_file for py_file in sorted(root.rglob("*.py")) if "tests" not in py_file.parts
        )
    return files


def _scan_node_for_imagemath(py_file: Path, node: ast.AST) -> list[str]:
    if isinstance(node, ast.Import):
        return [
            f"{py_file}:{node.lineno}: import {alias.name}"
            for alias in node.names
            if any(mod in alias.name for mod in FORBIDDEN_PILLOW_MODULES)
        ]
    if isinstance(node, ast.ImportFrom):
        mod = node.module or ""
        found: list[str] = []
        if any(f in mod for f in FORBIDDEN_PILLOW_MODULES):
            found.append(f"{py_file}:{node.lineno}: from {mod} import ...")
        found.extend(
            f"{py_file}:{node.lineno}: from {mod} import {alias.name}"
            for alias in node.names
            if alias.name in FORBIDDEN_PILLOW_MODULES
        )
        return found
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and any(token in node.value for token in FORBIDDEN_STRING_REFS)
    ):
        return [f"{py_file}:{node.lineno}: string ref {node.value!r}"]
    return []


def test_no_production_code_imports_pillow_imagemath() -> None:
    """AST scan ensures PIL.ImageMath and PIL._imagingmath are never imported in runtime code."""
    violations: list[str] = []
    for py_file in _iter_production_python_files():
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file))
        for node in ast.walk(tree):
            violations.extend(_scan_node_for_imagemath(py_file, node))

    assert violations == [], f"Forbidden Pillow ImageMath references found: {violations}"


@pytest.mark.parametrize(
    "tiff_header",
    [
        b"II*\x00\x08\x00\x00\x00",
        b"MM\x00*\x00\x00\x00\x08",
    ],
)
def test_attachment_sniffer_and_raster_allowlist_reject_tiff(tiff_header: bytes) -> None:
    """TIFF uploads (CVE-2026-137940 mode-I entry vector) are strictly rejected."""
    with pytest.raises(ProblemException) as exc_info:
        sniff_media_type(tiff_header, "image/tiff", "sample.tiff")
    assert exc_info.value.code == "MIME_MISMATCH_OR_UNSUPPORTED"
    assert exc_info.value.status == 415
    assert "image/tiff" not in ALLOWED_MEDIA_TYPES
    assert "TIFF" not in PIL_FORMAT_MAP.values()
    assert "TIFF" not in ALLOWED_AVATAR_PIL_FORMATS.values()


def test_openvex_documents_pillow_cve_not_affected() -> None:
    """OpenVEX document records CVE-2026-137940 / GHSA-rr9w-vmjp-9cg9 as not_affected."""
    vex_path = REPO_ROOT / "security" / "openvex.json"
    doc = json.loads(vex_path.read_text(encoding="utf-8"))
    matching = [
        stmt
        for stmt in doc.get("statements", [])
        if stmt.get("vulnerability", {}).get("name") == "CVE-2026-137940"
    ]
    assert len(matching) == 1
    stmt = matching[0]
    assert "GHSA-rr9w-vmjp-9cg9" in stmt["vulnerability"].get("aliases", [])
    assert stmt["status"] == "not_affected"
    assert stmt["justification"] == "vulnerable_code_not_in_execute_path"
    assert any(
        prod.get("identifiers", {}).get("purl") == "pkg:pypi/pillow@13.0.0"
        for prod in stmt.get("products", [])
    )
