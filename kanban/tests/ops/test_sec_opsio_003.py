# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for SEC-OPSIO-003 (KAN-802).

Verifies closure of CWE-22 prefix-match path traversal, unchecked symlink file reads,
and unbounded memory reads in ``kanban.api.v1.admin.imports``:
1. Authorized Happy-Path Non-Regression (Positive): valid single JSON/CSV files and valid
   staged bundle directories import cleanly across Jira, GitHub, Linear, and Plane endpoints
   with unchanged ``ImportDiffReport`` response schemas.
2. Exploit / Bypass Closure (SEC-OPSIO-003 Negative Security Invariant):
   - Symlinks pointing to sibling prefix directory ``imports_secret`` fail closed with 422
     ``PATH_TRAVERSAL_DETECTED``; ``is_relative_to(base_dir)`` blocks sibling prefix paths
     even when ``is_symlink()`` is bypassed.
   - Staged bundle directories containing symlinked ``issues.json`` / ``export.json`` /
     ``bundle.json`` or Plane attachment symlinks pointing to simulated ``keyring.json``
     fail closed with 422 ``PATH_TRAVERSAL_DETECTED`` and zero secret leakage.
   - Direct symlinked bundle files (including dangling symlinks), symlinked imports root,
     and ``O_NOFOLLOW`` ``ELOOP`` races fail closed with 422 ``PATH_TRAVERSAL_DETECTED``.
3. Environment & Mode Compatibility Parity: ``KB_DATA_DIR`` (``STOR-01``/``STOR-05``) vs
   explicit ``KANBAN_IMPORTS_DIR`` / ``KB_IMPORTS_DIR`` vs canonical ``/var/lib/kanban/data``,
   plus deterministic 422 ``BUNDLE_INVALID`` on corrupt JSON or non-UTF-8 files.
4. Resource, Concurrency & Boundary Limits: exact ``MAX_IMPORT_BUNDLE_FILE_BYTES`` succeeds
   while ``max_bytes + 1`` fails closed with 413 ``PAYLOAD_TOO_LARGE`` before reading bytes
   (via ``fstat`` and bounded ``os.read`` loop); non-regular FIFOs and subdirectories fail
   closed without blocking; ``SAVEPOINT``-isolated ``kanban_app`` ``FORCE ROW LEVEL SECURITY``
   rollback and zero-mutation safety on rejected imports.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import stat
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol
from unittest.mock import patch

import pytest
from sqlalchemy import func, select, text

from database.models import ActivityRecord, ImportEntityMapping, Issue, Project
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.admin import imports as admin_imports
from kanban.api.v1.admin.imports import (
    MAX_IMPORT_BUNDLE_FILE_BYTES,
    _load_generic_data,
    _read_bounded_import_file,
    _read_fd_bounded,
    _resolve_bundle_path,
    _resolve_target_context,
    _validate_plane_bundle_tree,
)
from kanban.importer.plane_importer import ImportIntegrityError
from kanban.storage_contracts import resolve_imports_dir

if TYPE_CHECKING:
    from collections.abc import Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

    class _AsPrincipalFn(Protocol):
        def __call__(self, user: SeededUser, *, aal_level: int = 1) -> httpx.AsyncClient: ...


PLANE_FIXTURE_DIR = Path("tests/fixtures/plane_export_kanba").resolve()


def _clear_imports_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear storage root and imports environment variables for deterministic tests."""
    for var in ("KB_DATA_DIR", "KANBAN_DATA_DIR", "KANBAN_IMPORTS_DIR", "KB_IMPORTS_DIR"):
        monkeypatch.delenv(var, raising=False)


def _setup_imports_and_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, Path]:
    """Create isolated ``imports`` root, sibling ``imports_secret``, and ``keyring.json``."""
    _clear_imports_env(monkeypatch)
    data_root = tmp_path / "data"
    imports_dir = data_root / "imports"
    imports_secret_dir = data_root / "imports_secret"
    secrets_dir = data_root / "secrets"
    imports_dir.mkdir(parents=True)
    imports_secret_dir.mkdir(parents=True)
    secrets_dir.mkdir(parents=True)

    keyring = secrets_dir / "keyring.json"
    keyring.write_text('{"master_kek": "TOP_SECRET_KEK_VALUE"}', encoding="utf-8")
    (imports_secret_dir / "issues.json").write_text(
        '[{"key": "SECRET-1", "fields": {"summary": "LEAKED_SIBLING_SECRET"}}]',
        encoding="utf-8",
    )
    (imports_secret_dir / "secret.json").write_text('{"secret": "SIBLING_LEAK"}', encoding="utf-8")

    monkeypatch.setenv("KANBAN_IMPORTS_DIR", str(imports_dir))
    return imports_dir, imports_secret_dir, keyring


async def _enroll_confirmed_totp(session: AsyncSession, principal_id: uuid.UUID) -> None:
    """Enroll and confirm a TOTP factor so require_admin_aal2 accepts AAL2 requests."""
    await session.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
        {
            "p_id": principal_id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await session.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": principal_id},
    )
    row = res.mappings().first()
    if row:
        await session.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": row["id"]},
        )
    await session.commit()


def _sample_jira_payload(summary: str = "Safe Jira Issue") -> dict[str, Any]:
    """Return a minimal valid Jira JSON payload."""
    return {
        "issues": [
            {
                "key": "JIRA-1",
                "fields": {
                    "summary": summary,
                    "description": "Plain description.",
                    "status": {"name": "Backlog"},
                },
            }
        ]
    }


def _sample_github_payload(
    title: str = "Safe GitHub Issue", *, number: int = 7
) -> list[dict[str, Any]]:
    """Return a minimal valid GitHub issues JSON payload."""
    return [
        {
            "number": number,
            "title": title,
            "body": "GitHub issue body.",
            "state": "open",
            "labels": [],
            "user": {"login": "octocat"},
        }
    ]


def _sample_linear_json_payload(title: str = "Safe Linear Issue") -> dict[str, Any]:
    """Return a minimal valid Linear JSON payload."""
    return {
        "issues": [
            {
                "id": "lin-1",
                "identifier": "ENG-1",
                "number": 1,
                "title": title,
                "description": "Linear issue description.",
                "state": {"name": "Backlog", "type": "backlog"},
                "priority": 2,
            }
        ]
    }


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def test_case_1_valid_single_files_and_bundle_dirs_load_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Valid single JSON/CSV files and staged bundle directories load cleanly."""
    imports_dir, _, _ = _setup_imports_and_secret(tmp_path, monkeypatch)

    single_json = imports_dir / "jira_single"
    single_json.write_text(json.dumps(_sample_jira_payload()), encoding="utf-8")

    single_csv = imports_dir / "linear_csv"
    single_csv.write_text(
        "id,identifier,number,title,description,state,priority,parentId\n"
        "lin-csv-1,ENG-10,10,CSV Issue,Body,Backlog,2,\n",
        encoding="utf-8",
    )

    bundle_dir = imports_dir / "gh_staged"
    bundle_dir.mkdir()
    (bundle_dir / "export.json").write_text(json.dumps(_sample_github_payload()), encoding="utf-8")

    inline_payload: dict[str, list[Any]] = {"issues": []}

    assert _resolve_bundle_path("jira_single") == single_json.resolve()
    assert _resolve_bundle_path("gh_staged") == bundle_dir.resolve()
    assert _load_generic_data("jira_single", None) == _sample_jira_payload()
    assert "CSV Issue" in _load_generic_data("linear_csv", None)
    assert _load_generic_data("gh_staged", None) == _sample_github_payload()
    assert _load_generic_data(None, inline_payload) == inline_payload


@pytest.mark.committed_db
async def test_case_1_api_jira_github_linear_happy_path(
    api_env: ApiEnv,
    make_user: Callable[..., Any],
    as_principal: _AsPrincipalFn,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Jira, GitHub, and Linear REST endpoints execute cleanly with ImportDiffReport schema."""
    imports_dir, _, _ = _setup_imports_and_secret(tmp_path, monkeypatch)
    server_admin = await make_user("imp_srv_admin", workspace_role="SERVER_ADMIN")
    await _enroll_confirmed_totp(api_env.seed, server_admin.id)

    (imports_dir / "jira-single").write_text(json.dumps(_sample_jira_payload()), encoding="utf-8")
    gh_dir = imports_dir / "gh-bundle"
    gh_dir.mkdir()
    (gh_dir / "issues.json").write_text(json.dumps(_sample_github_payload()), encoding="utf-8")
    (imports_dir / "linear-csv").write_text(
        "id,identifier,number,title,description,state,priority,parentId\n"
        "lin-csv-1,ENG-11,11,CSV Imported,Body text,Done,3,\n",
        encoding="utf-8",
    )
    lin_dir = imports_dir / "linear-bundle"
    lin_dir.mkdir()
    (lin_dir / "bundle.json").write_text(
        json.dumps(_sample_linear_json_payload()), encoding="utf-8"
    )

    client = as_principal(server_admin, aal_level=2)

    res_jira_dry = await client.post(
        "/api/v1/admin/imports/jira",
        json={"bundle_name": "jira-single", "dry_run": True},
    )
    assert res_jira_dry.status_code == 200
    assert res_jira_dry.json()["to_create"] == 1

    res_jira_live = await client.post(
        "/api/v1/admin/imports/jira",
        json={"bundle_name": "jira-single", "dry_run": False},
    )
    assert res_jira_live.status_code == 200
    assert res_jira_live.json()["to_create"] == 1

    res_gh = await client.post(
        "/api/v1/admin/imports/github",
        json={"bundle_name": "gh-bundle", "dry_run": False},
    )
    assert res_gh.status_code == 200
    assert res_gh.json()["to_create"] == 1

    res_lin_csv = await client.post(
        "/api/v1/admin/imports/linear",
        json={"bundle_name": "linear-csv", "dry_run": False},
    )
    assert res_lin_csv.status_code == 200
    assert res_lin_csv.json()["to_create"] == 1

    res_lin_json = await client.post(
        "/api/v1/admin/imports/linear",
        json={"bundle_name": "linear-bundle", "dry_run": True},
    )
    assert res_lin_json.status_code == 200
    assert res_lin_json.json()["to_create"] == 1

    res_inline = await client.post(
        "/api/v1/admin/imports/github",
        json={"bundle_data": _sample_github_payload("Inline GH", number=77), "dry_run": True},
    )
    assert res_inline.status_code == 200
    assert res_inline.json()["to_create"] == 1


@pytest.mark.committed_db
async def test_case_1_api_workspace_fallback_and_importer_errors(
    api_env: ApiEnv,
    make_user: Callable[..., Any],
    as_principal: _AsPrincipalFn,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Target workspace USER fallback and deterministic importer error mapping work cleanly."""
    imports_dir, _, _ = _setup_imports_and_secret(tmp_path, monkeypatch)
    server_admin = await make_user("imp_err_admin", workspace_role="SERVER_ADMIN")
    await _enroll_confirmed_totp(api_env.seed, server_admin.id)
    (imports_dir / "jira-single").write_text(json.dumps(_sample_jira_payload()), encoding="utf-8")
    client = as_principal(server_admin, aal_level=2)

    ws2_id = uuid.uuid4()
    ws2_slug = f"ws-{ws2_id.hex[:10]}"
    ws2_user_id = uuid.uuid4()
    await api_env.seed.execute(
        text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, 'Fallback WS')"),
        {"id": ws2_id, "slug": ws2_slug},
    )
    await api_env.seed.execute(
        text(
            "SELECT register_object("
            "'user'::object_kind, :ws_id, NULL, :ckey, 'WS2 User', :uid, :uid)"
        ),
        {"ws_id": ws2_id, "ckey": f"usr-{ws2_user_id.hex}", "uid": ws2_user_id},
    )
    await api_env.seed.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES (:id, 'USER', :ws_id, 'WS2 User', 'ACTIVE')"
        ),
        {"id": ws2_user_id, "ws_id": ws2_id},
    )
    await api_env.seed.execute(
        text(
            "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
            "VALUES (:id, 'user', 'USER', :ws_id, 'ws2-user@example.com')"
        ),
        {"id": ws2_user_id, "ws_id": ws2_id},
    )
    await api_env.seed.commit()

    resolved_ctx = await _resolve_target_context(
        api_env.seed,
        PrincipalContext(
            principal_id=server_admin.id,
            workspace_id=api_env.workspace_id,
            aal_level=2,
        ),
        ws2_slug,
    )
    assert resolved_ctx.workspace_id == ws2_id
    assert resolved_ctx.principal_id == ws2_user_id

    res_missing_ws = await client.post(
        "/api/v1/admin/imports/jira",
        json={"bundle_name": "jira-single", "workspace_slug": "missing-ws-slug", "dry_run": True},
    )
    assert res_missing_ws.status_code == 404
    assert res_missing_ws.json()["code"] == "WORKSPACE_NOT_FOUND"

    for endpoint, target in (
        ("/api/v1/admin/imports/jira", "kanban.api.v1.admin.imports.JiraImporter.run_import"),
        (
            "/api/v1/admin/imports/github",
            "kanban.api.v1.admin.imports.GitHubIssuesImporter.run_import",
        ),
        ("/api/v1/admin/imports/linear", "kanban.api.v1.admin.imports.LinearImporter.run_import"),
    ):
        with patch(target, side_effect=ImportIntegrityError("Integrity violation")):
            res_int = await client.post(
                endpoint,
                json={"bundle_data": _sample_jira_payload(), "dry_run": True},
            )
            assert res_int.status_code == 422
            assert res_int.json()["code"] == "IMPORT_INTEGRITY_FAILED"

        with patch(target, side_effect=RuntimeError("Simulated failure")):
            res_err = await client.post(
                endpoint,
                json={"bundle_data": _sample_jira_payload(), "dry_run": True},
            )
            assert res_err.status_code == 500
            assert res_err.json()["code"] == "IMPORT_EXECUTION_ERROR"


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-OPSIO-003 Negative Security Invariant)
# ---------------------------------------------------------------------------


def test_case_2_prefix_match_sibling_imports_secret_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Symlink to sibling prefix ``imports_secret`` and bypassed is_symlink fail closed."""
    imports_dir, imports_secret_dir, _ = _setup_imports_and_secret(tmp_path, monkeypatch)

    # 2a. Symlink inside imports_dir pointing to sibling prefix directory imports_secret
    sibling_link = imports_dir / "sibling_escape"
    sibling_link.symlink_to(imports_secret_dir)

    with pytest.raises(ProblemException) as exc_symlink:
        _resolve_bundle_path("sibling_escape")
    assert exc_symlink.value.code == "PATH_TRAVERSAL_DETECTED"
    assert exc_symlink.value.status == 422

    with pytest.raises(ProblemException) as exc_load:
        _load_generic_data("sibling_escape", None)
    assert exc_load.value.code == "PATH_TRAVERSAL_DETECTED"

    # 2b. Even if Path.is_symlink() were bypassed, target_path.is_relative_to(base_dir) blocks
    #     sibling prefix directory (/data/imports_secret vs /data/imports).
    with (
        patch.object(Path, "is_symlink", return_value=False),
        pytest.raises(ProblemException) as exc_prefix,
    ):
        _resolve_bundle_path("sibling_escape")
    assert exc_prefix.value.code == "PATH_TRAVERSAL_DETECTED"
    assert exc_prefix.value.status == 422

    # 2c. Direct helper call with sibling prefix path fails closed on is_relative_to(base_dir)
    with pytest.raises(ProblemException) as exc_helper:
        _read_bounded_import_file(
            imports_secret_dir / "secret.json",
            base_dir=imports_dir.resolve(),
        )
    assert exc_helper.value.code == "PATH_TRAVERSAL_DETECTED"


def test_case_2_symlinked_bundle_files_and_root_rejected_zero_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Direct symlink files, dangling symlinks, bundle candidate symlinks, and ELOOP fail closed."""
    imports_dir, imports_secret_dir, keyring = _setup_imports_and_secret(tmp_path, monkeypatch)

    # Direct symlinked bundle file in imports_dir pointing to secrets/keyring.json
    direct_link = imports_dir / "direct_keyring"
    direct_link.symlink_to(keyring)
    with pytest.raises(ProblemException) as exc_direct:
        _load_generic_data("direct_keyring", None)
    assert exc_direct.value.code == "PATH_TRAVERSAL_DETECTED"
    assert "TOP_SECRET_KEK_VALUE" not in str(exc_direct.value.detail)

    # Direct helper check on symlinked file rejects before open
    with pytest.raises(ProblemException) as exc_direct_helper:
        _read_bounded_import_file(direct_link, base_dir=imports_dir.resolve())
    assert exc_direct_helper.value.code == "PATH_TRAVERSAL_DETECTED"

    # Dangling symlink in imports_dir
    dangling = imports_dir / "dangling_link"
    dangling.symlink_to(tmp_path / "does_not_exist.json")
    with pytest.raises(ProblemException) as exc_dangling:
        _resolve_bundle_path("dangling_link")
    assert exc_dangling.value.code == "PATH_TRAVERSAL_DETECTED"

    # Staged bundle directory containing symlinked candidate files pointing to keyring / sibling
    for cand_name, target in (
        ("issues.json", keyring),
        ("export.json", imports_secret_dir / "secret.json"),
        ("bundle.json", keyring),
    ):
        staged = imports_dir / f"staged_{cand_name.split('.')[0]}"
        staged.mkdir()
        (staged / cand_name).symlink_to(target)
        with pytest.raises(ProblemException) as exc_cand:
            _load_generic_data(staged.name, None)
        assert exc_cand.value.code == "PATH_TRAVERSAL_DETECTED"
        assert "TOP_SECRET_KEK_VALUE" not in str(exc_cand.value.detail)
        assert "SIBLING_LEAK" not in str(exc_cand.value.detail)

    # Symlinked imports root directory itself fails closed
    symlinked_root = tmp_path / "data" / "imports_symlink"
    symlinked_root.symlink_to(imports_secret_dir)
    monkeypatch.setenv("KANBAN_IMPORTS_DIR", str(symlinked_root))
    with pytest.raises(ProblemException) as exc_root:
        _resolve_bundle_path("secret_bundle")
    assert exc_root.value.code == "PATH_TRAVERSAL_DETECTED"

    # Defense-in-depth in _load_generic_data when _resolve_bundle_path returns outside base_dir
    monkeypatch.setenv("KANBAN_IMPORTS_DIR", str(imports_dir))
    with (
        patch(
            "kanban.api.v1.admin.imports._resolve_bundle_path",
            return_value=imports_secret_dir / "secret.json",
        ),
        pytest.raises(ProblemException) as exc_load_escape,
    ):
        _load_generic_data("secret_bundle", None)
    assert exc_load_escape.value.code == "PATH_TRAVERSAL_DETECTED"

    # Restore valid imports_dir and verify TOCTOU ELOOP from os.open(O_NOFOLLOW) fails closed
    monkeypatch.setenv("KANBAN_IMPORTS_DIR", str(imports_dir))
    real_file = imports_dir / "toctou_file"
    real_file.write_text("{}", encoding="utf-8")
    with (
        patch("kanban.api.v1.admin.imports.os.open", side_effect=OSError(errno.ELOOP, "ELOOP")),
        pytest.raises(ProblemException) as exc_eloop,
    ):
        _read_bounded_import_file(real_file, base_dir=imports_dir.resolve())
    assert exc_eloop.value.code == "PATH_TRAVERSAL_DETECTED"

    # Non-existent file inside _read_bounded_import_file -> 404 BUNDLE_NOT_FOUND
    with pytest.raises(ProblemException) as exc_enoent:
        _read_bounded_import_file(imports_dir / "missing.json", base_dir=imports_dir.resolve())
    assert exc_enoent.value.code == "BUNDLE_NOT_FOUND"
    assert exc_enoent.value.status == 404

    # Generic OSError (e.g. EACCES) -> 422 BUNDLE_INVALID
    with (
        patch("kanban.api.v1.admin.imports.os.open", side_effect=OSError(errno.EACCES, "denied")),
        pytest.raises(ProblemException) as exc_eacces,
    ):
        _read_bounded_import_file(real_file, base_dir=imports_dir.resolve())
    assert exc_eacces.value.code == "BUNDLE_INVALID"
    assert exc_eacces.value.status == 422


@pytest.mark.committed_db
async def test_case_2_api_rejects_sibling_and_keyring_symlinks_with_zero_secret_leak(
    api_env: ApiEnv,
    make_user: Callable[..., Any],
    as_principal: _AsPrincipalFn,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REST endpoints reject sibling prefix symlinks, bundle symlinks, and Plane symlinks."""
    imports_dir, imports_secret_dir, keyring = _setup_imports_and_secret(tmp_path, monkeypatch)
    server_admin = await make_user("sec_imp_admin", workspace_role="SERVER_ADMIN")
    await _enroll_confirmed_totp(api_env.seed, server_admin.id)
    client = as_principal(server_admin, aal_level=2)

    # Sibling prefix symlink
    (imports_dir / "evil-sibling").symlink_to(imports_secret_dir)
    # Staged generic bundle with symlinked export.json -> keyring.json
    evil_bundle = imports_dir / "evil-bundle"
    evil_bundle.mkdir()
    (evil_bundle / "export.json").symlink_to(keyring)
    # Direct symlink file -> keyring.json
    (imports_dir / "evil-file").symlink_to(keyring)
    # Plane bundle with symlinked attachment -> keyring.json
    evil_plane = imports_dir / "evil-plane"
    shutil.copytree(PLANE_FIXTURE_DIR, evil_plane)
    (evil_plane / "attachments" / "leak.txt").symlink_to(keyring)

    for endpoint, bname in (
        ("/api/v1/admin/imports/jira", "evil-sibling"),
        ("/api/v1/admin/imports/github", "evil-bundle"),
        ("/api/v1/admin/imports/linear", "evil-file"),
        ("/api/v1/admin/imports/plane", "evil-plane"),
    ):
        resp = await client.post(endpoint, json={"bundle_name": bname, "dry_run": True})
        assert resp.status_code == 422
        body_text = resp.text
        assert resp.json()["code"] == "PATH_TRAVERSAL_DETECTED"
        assert "TOP_SECRET_KEK_VALUE" not in body_text
        assert "LEAKED_SIBLING_SECRET" not in body_text

    # Plane bundle with file resolving outside base_dir when is_symlink is bypassed
    evil_plane_escape = imports_dir / "evil-plane-escape"
    evil_plane_escape.mkdir()
    (evil_plane_escape / "project.json").write_text("[]", encoding="utf-8")
    resolved_base_dir = imports_dir.resolve()
    with (
        patch.object(Path, "resolve", return_value=imports_secret_dir / "secret.json"),
        pytest.raises(ProblemException) as exc_plane_rel,
    ):
        _validate_plane_bundle_tree(evil_plane_escape, base_dir=resolved_base_dir)
    assert exc_plane_rel.value.code == "PATH_TRAVERSAL_DETECTED"

    # _validate_plane_bundle_tree safely no-ops on a non-directory path
    _validate_plane_bundle_tree(evil_plane_escape / "project.json", base_dir=resolved_base_dir)


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity (STOR-* & Format Hardening)
# ---------------------------------------------------------------------------


def test_case_3_storage_contract_mode_parity_and_malformed_bundle_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Standalone KB_DATA_DIR and explicit KANBAN_IMPORTS_DIR enforce identical isolation."""
    _clear_imports_env(monkeypatch)
    standalone_root = tmp_path / "standalone_data"
    monkeypatch.setenv("KB_DATA_DIR", str(standalone_root))

    resolved_imports = resolve_imports_dir()
    assert resolved_imports == standalone_root / "imports"
    resolved_imports.mkdir(parents=True)
    sibling_secret = standalone_root / "imports_secret"
    sibling_secret.mkdir()
    (sibling_secret / "issues.json").write_text("[]", encoding="utf-8")

    # Standalone mode resolves valid file inside KB_DATA_DIR/imports and blocks sibling prefix
    valid_file = resolved_imports / "standalone_jira"
    valid_file.write_text(json.dumps(_sample_jira_payload("Standalone")), encoding="utf-8")
    assert _load_generic_data("standalone_jira", None) == _sample_jira_payload("Standalone")

    (resolved_imports / "sib_link").symlink_to(sibling_secret)
    with pytest.raises(ProblemException) as exc_sib:
        _load_generic_data("sib_link", None)
    assert exc_sib.value.code == "PATH_TRAVERSAL_DETECTED"

    # KB_IMPORTS_DIR alias parity
    _clear_imports_env(monkeypatch)
    alt_imports = tmp_path / "prod_imports"
    alt_imports.mkdir()
    monkeypatch.setenv("KB_IMPORTS_DIR", str(alt_imports))
    assert resolve_imports_dir() == alt_imports

    # Non-UTF-8 single file -> deterministic 422 BUNDLE_INVALID (never 500 UnicodeDecodeError)
    bad_utf8 = alt_imports / "binary_blob"
    bad_utf8.write_bytes(b"\xff\xfe\xfd\x80")
    with pytest.raises(ProblemException) as exc_utf8:
        _load_generic_data("binary_blob", None)
    assert exc_utf8.value.code == "BUNDLE_INVALID"
    assert exc_utf8.value.status == 422

    # Invalid JSON inside directory -> deterministic 422 BUNDLE_INVALID (never 500 JSONDecodeError)
    bad_json_dir = alt_imports / "bad_json_dir"
    bad_json_dir.mkdir()
    (bad_json_dir / "jira.json").write_text("{corrupt", encoding="utf-8")
    with pytest.raises(ProblemException) as exc_badjson:
        _load_generic_data("bad_json_dir", None)
    assert exc_badjson.value.code == "BUNDLE_INVALID"
    assert exc_badjson.value.status == 422


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits + SAVEPOINT RLS Rollback Safety
# ---------------------------------------------------------------------------


def test_case_4_exact_size_boundary_and_streaming_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exact cap succeeds; cap+1 fails closed before buffering and via bounded os.read."""
    imports_dir, _, _ = _setup_imports_and_secret(tmp_path, monkeypatch)

    # Configure a multi-chunk cap (> 64 KiB) cleanly via module attribute
    test_cap = 70_000
    monkeypatch.setattr(admin_imports, "MAX_IMPORT_BUNDLE_FILE_BYTES", test_cap)

    # Exact cap payload (valid JSON padded with spaces) succeeds
    base_json = b'[{"id": 1}]'
    exact_payload = base_json + b" " * (test_cap - len(base_json))
    assert len(exact_payload) == test_cap
    exact_file = imports_dir / "exact_cap"
    exact_file.write_bytes(exact_payload)
    assert _load_generic_data("exact_cap", None) == [{"id": 1}]

    # cap + 1 fails closed with 413 PAYLOAD_TOO_LARGE BEFORE calling os.read
    over_file = imports_dir / "over_cap"
    over_file.write_bytes(exact_payload + b" ")
    with (
        patch("kanban.api.v1.admin.imports.os.read") as mock_read,
        pytest.raises(ProblemException) as exc_over,
    ):
        _load_generic_data("over_cap", None)
    assert exc_over.value.code == "PAYLOAD_TOO_LARGE"
    assert exc_over.value.status == 413
    mock_read.assert_not_called()

    # Staged directory candidate exceeding cap also fails closed with 413 PAYLOAD_TOO_LARGE
    over_dir = imports_dir / "over_dir"
    over_dir.mkdir()
    (over_dir / "issues.json").write_bytes(exact_payload + b" ")
    with pytest.raises(ProblemException) as exc_over_dir:
        _load_generic_data("over_dir", None)
    assert exc_over_dir.value.code == "PAYLOAD_TOO_LARGE"
    assert exc_over_dir.value.status == 413

    # Plane bundle directory with oversized file fails closed with 413 PAYLOAD_TOO_LARGE
    over_plane = imports_dir / "over_plane"
    over_plane.mkdir()
    (over_plane / "project.json").write_bytes(exact_payload + b" ")
    with pytest.raises(ProblemException) as exc_over_plane:
        _validate_plane_bundle_tree(over_plane, base_dir=imports_dir.resolve())
    assert exc_over_plane.value.code == "PAYLOAD_TOO_LARGE"
    assert exc_over_plane.value.status == 413

    # Bounded os.read fallback catches growing file even when fstat reports smaller st_size
    fake_small_stat = os.stat_result((stat.S_IFREG | 0o600, 1, 1, 1, 0, 0, 10, 0, 0, 0))
    fd = os.open(over_file, os.O_RDONLY)
    try:
        with (
            patch("kanban.api.v1.admin.imports.os.fstat", return_value=fake_small_stat),
            pytest.raises(ProblemException) as exc_stream_over,
        ):
            _read_fd_bounded(fd, name="over_cap", limit=test_cap)
        assert exc_stream_over.value.code == "PAYLOAD_TOO_LARGE"
        assert exc_stream_over.value.status == 413
    finally:
        os.close(fd)

    # Negative configured cap fails closed
    with pytest.raises(ProblemException) as exc_neg:
        _read_bounded_import_file(exact_file, base_dir=imports_dir.resolve(), max_bytes=-1)
    assert exc_neg.value.code == "BUNDLE_INVALID"


def test_case_4_special_files_fifo_and_subdir_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FIFOs and subdirectories masquerading as files fail closed without blocking."""
    imports_dir, _, _ = _setup_imports_and_secret(tmp_path, monkeypatch)

    fifo_bundle = imports_dir / "fifo_bundle"
    os.mkfifo(fifo_bundle)
    with pytest.raises(ProblemException) as exc_fifo_top:
        _resolve_bundle_path("fifo_bundle")
    assert exc_fifo_top.value.code == "BUNDLE_INVALID"

    fifo_dir = imports_dir / "fifo_dir"
    fifo_dir.mkdir()
    os.mkfifo(fifo_dir / "issues.json")
    with pytest.raises(ProblemException) as exc_fifo_cand:
        _load_generic_data("fifo_dir", None)
    assert exc_fifo_cand.value.code == "BUNDLE_INVALID"

    with pytest.raises(ProblemException) as exc_fifo_plane:
        _validate_plane_bundle_tree(fifo_dir, base_dir=imports_dir.resolve())
    assert exc_fifo_plane.value.code == "BUNDLE_INVALID"

    subdir_cand = imports_dir / "subdir_cand"
    subdir_cand.mkdir()
    (subdir_cand / "issues.json").mkdir()
    with pytest.raises(ProblemException) as exc_subdir:
        _load_generic_data("subdir_cand", None)
    assert exc_subdir.value.code == "BUNDLE_INVALID"

    with (
        patch("kanban.api.v1.admin.imports._resolve_bundle_path", return_value=fifo_bundle),
        pytest.raises(ProblemException) as exc_direct_fifo,
    ):
        _load_generic_data("fifo_bundle", None)
    assert exc_direct_fifo.value.code == "BUNDLE_INVALID"
    assert MAX_IMPORT_BUNDLE_FILE_BYTES > 0


@pytest.mark.committed_db
async def test_case_4_api_oversized_and_zero_mutation_under_rls(
    api_env: ApiEnv,
    make_user: Callable[..., Any],
    as_principal: _AsPrincipalFn,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Oversized staged import fails with 413 and produces zero DB mutations under kanban_app."""
    imports_dir, _, _ = _setup_imports_and_secret(tmp_path, monkeypatch)
    server_admin = await make_user("rls_imp_admin", workspace_role="SERVER_ADMIN")
    await _enroll_confirmed_totp(api_env.seed, server_admin.id)
    client = as_principal(server_admin, aal_level=2)

    monkeypatch.setattr(admin_imports, "MAX_IMPORT_BUNDLE_FILE_BYTES", 128)
    (imports_dir / "too-big").write_text(
        json.dumps(_sample_jira_payload("X" * 200)),
        encoding="utf-8",
    )

    resp = await client.post(
        "/api/v1/admin/imports/jira",
        json={"bundle_name": "too-big", "dry_run": False},
    )
    assert resp.status_code == 413
    assert resp.json()["code"] == "PAYLOAD_TOO_LARGE"

    # Verify zero rows persisted in projects, issues, import_entity_mappings, activity_records
    for model in (Project, Issue, ImportEntityMapping, ActivityRecord):
        count_res = await api_env.seed.execute(
            select(func.count())
            .select_from(model)
            .where(model.workspace_id == api_env.workspace_id)
        )
        assert count_res.scalar_one() == 0


async def test_case_4_savepoint_isolated_rls_rollback_safety(
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SAVEPOINT-isolated kanban_app FORCE RLS session leaves zero rows after rollback."""
    imports_dir, _, keyring = _setup_imports_and_secret(tmp_path, monkeypatch)
    ws_id = uuid.uuid4()
    admin_id = uuid.uuid4()

    await db_session.execute(
        text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, 'Savepoint WS')"),
        {"id": ws_id, "slug": f"ws-{ws_id.hex[:10]}"},
    )
    await db_session.execute(
        text(
            "SELECT register_object("
            "'user'::object_kind, :ws_id, NULL, :ckey, 'SP Admin', :uid, :uid)"
        ),
        {"ws_id": ws_id, "ckey": f"usr-{admin_id.hex}", "uid": admin_id},
    )
    await db_session.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES (:id, 'USER', :ws_id, 'SP Admin', 'ACTIVE')"
        ),
        {"id": admin_id, "ws_id": ws_id},
    )

    # Switch to non-bypass kanban_app with FORCE ROW LEVEL SECURITY inside SAVEPOINT
    await db_session.execute(text("SET LOCAL ROLE kanban_app"))
    await db_session.execute(
        text("SELECT set_config('app.current_workspace_id', :ws, true)"),
        {"ws": str(ws_id)},
    )
    await db_session.execute(
        text("SELECT set_config('app.current_principal_id', :pid, true)"),
        {"pid": str(admin_id)},
    )

    (imports_dir / "bad_link").symlink_to(keyring)
    with pytest.raises(ProblemException) as exc_sp:
        _load_generic_data("bad_link", None)
    assert exc_sp.value.code == "PATH_TRAVERSAL_DETECTED"

    # Confirm zero issues exist under RLS in the SAVEPOINT transaction
    issue_count = await db_session.execute(
        select(func.count()).select_from(Issue).where(Issue.workspace_id == ws_id)
    )
    assert issue_count.scalar_one() == 0
