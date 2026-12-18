# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: PLR0913, SLF001
"""Regression & exploit suite for KAN-749 / SEC-SNDBX-011.

Covers all 4 mandatory test groups:
  1. Authorized Happy-Path Non-Regression (Positive):
     - Built-in Wasm custom fields (echo_cvss preset) & approved Wasm modules.
     - Approved Wasm workflow hooks (sync_validator & sync_mutator atomic updates).
     - Hookless begin_work / complete_work transitions.
  2. Exploit / Bypass Closure (SEC-SNDBX-011 Negative Security Invariant):
     - Disallow unapproved raw base64/hex Wasm bytecode in execute_for_issue & test_execute.
     - Eliminate AGFzbQ secret-scan & surrogate-check prefix bypass in create/update/test_execute.
     - Cross-tenant _WASM_BYTES_CACHE isolation & module revocation invalidation.
  3. Environment & Mode Compatibility Parity:
     - Wasm vs nsjail tier parity, standalone mode gate, and REST API 422 parity.
  4. Resource, Concurrency & Boundary Limits:
     - _WASM_BYTES_CACHE bounded OrderedDict LRU entry & byte-cap eviction.
     - SAVEPOINT-isolated kanban_app FORCE RLS enforcement.
"""

from __future__ import annotations

import base64
import hashlib
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

import pytest
import wasmtime
from sqlalchemy import delete, select, text

from database.models.custom_field import CustomFieldDefinition
from database.models.issues import Issue
from database.models.projects import Project, ProjectPriority, WorkflowState
from database.models.wasm_module import ApprovedWasmModule
from database.models.workflow import WorkflowTransitionHook
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.schemas.custom_fields import (
    CustomFieldCreateRequest,
    CustomFieldTestExecuteRequest,
    CustomFieldUpdateRequest,
)
from kanban.custom_fields.builtin_wasm import (
    ECHO_CVSS_SHA256_BYTES,
    ECHO_CVSS_WASM_BASE64,
)
from kanban.custom_fields.executor import CustomFieldExecutor
from kanban.custom_fields.manifest import compute_field_manifest_sha256
from kanban.custom_fields.service import CustomFieldDefinitionService
from kanban.sandbox.wasm_runner import TierAWasmRunner
from kanban.tests.security.helpers import (
    add_role_binding,
    create_project,
    create_registered_object,
    create_user,
    create_workspace,
    rebuild_era,
)
from kanban.workflows import engine as engine_mod
from kanban.workflows.engine import (
    _WASM_BYTES_CACHE,
    _WASM_BYTES_CACHE_MAX_ENTRIES,
    TransitionEngine,
    _cache_wasm_bytes,
    invalidate_wasm_bytes_cache,
)
from kanban.workflows.manifest import compute_hook_manifest_sha256

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

_TEST_STRIPE_SECRET = "sk-live-1234567890abcdef1234"
_TEST_AWS_SECRET = "AKIAIOSFODNN7EXAMPLE"


@pytest.fixture(autouse=True)
def _setup_test_keys_and_clear_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provide HKDF key material and isolate _WASM_BYTES_CACHE per test."""
    key_32 = b"\x31" * 32
    b64 = base64.urlsafe_b64encode(key_32).decode("ascii")
    monkeypatch.setenv("KANBAN_MASTER_KEK", b64)
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", b64)
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", b64)
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")
    invalidate_wasm_bytes_cache()


def _make_principal(
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
    *,
    aal_level: int = 2,
) -> PrincipalContext:
    """Construct a PrincipalContext with fresh AAL2 timestamp."""
    return PrincipalContext(
        principal_id=principal_id,
        workspace_id=workspace_id,
        token_scopes=("session",),
        aal_level=aal_level,
        aal2_verified_at=datetime.now(UTC) if aal_level >= 2 else None,
    )


def _compile_wat_output_module(json_payload: str) -> bytes:
    """Compile a minimal WebAssembly module that writes json_payload via env.kb_output."""
    escaped = json_payload.replace('"', '\\"')
    nbytes = len(json_payload.encode("utf-8"))
    wat = f"""(module
  (import "env" "kb_output" (func $kb_output (param i32 i32)))
  (memory (export "memory") 1)
  (data (i32.const 1024) "{escaped}")
  (func (export "kb_alloc") (param $len i32) (result i32) i32.const 2048)
  (func (export "kb_run") (param $ptr i32) (param $len i32) (result i32)
    (call $kb_output (i32.const 1024) (i32.const {nbytes}))
    i32.const 0
  )
)"""
    return bytes(wasmtime.wat2wasm(wat))


async def _bind_kanban_app_rls(
    session: AsyncSession,
    *,
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
    aal_level: int = 2,
    token_scopes: tuple[str, ...] = ("session",),
) -> None:
    """Drop session authorization to kanban_app and bind RLS GUCs under FORCE RLS."""
    scopes_str = ",".join(sorted(token_scopes))
    access_hash_hex = hashlib.sha256(
        f"{workspace_id}:{principal_id}:{scopes_str}".encode()
    ).hexdigest()
    await session.execute(text("SET LOCAL ROLE kanban_app"))
    await session.execute(
        text(
            "SELECT "
            "set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true), "
            "set_config('app.aal_level', :aal, true), "
            "set_config('app.user_access_hash', :u_hash, true), "
            "set_config('app.token_scopes', 'read,write,admin:destructive', true)"
        ),
        {
            "p_id": str(principal_id),
            "w_id": str(workspace_id),
            "aal": str(aal_level),
            "u_hash": access_hash_hex,
        },
    )


async def _seed_savepoint_env(
    db_session: AsyncSession,
    *,
    proj_ident: str = "S11",
) -> dict[str, Any]:
    """Seed workspace, project, admin, and issue inside a SAVEPOINT transaction."""
    await db_session.execute(text("RESET ROLE"))
    ws_id = await create_workspace(db_session, name=f"WS-{proj_ident}")
    admin_id = await create_user(db_session, ws_id, handle=f"@adm_{proj_ident}", display_name="Adm")
    proj_id = await create_project(
        db_session,
        ws_id,
        identifier=proj_ident,
        name=f"Project {proj_ident}",
        created_by_id=admin_id,
    )
    await add_role_binding(db_session, ws_id, admin_id, "PROJECT_ADMIN", project_id=proj_id)
    await add_role_binding(
        db_session, ws_id, admin_id, "WORKSPACE_ADMIN", scope_type="workspace", project_id=None
    )
    await rebuild_era(db_session, ws_id)

    st_id = (
        await db_session.execute(
            text("SELECT id FROM workflow_states WHERE project_id = :p AND is_default = true"),
            {"p": proj_id},
        )
    ).scalar_one()
    pr_id = (
        await db_session.execute(
            text("SELECT id FROM project_priorities WHERE project_id = :p AND is_default = true"),
            {"p": proj_id},
        )
    ).scalar_one()
    await db_session.execute(
        text("UPDATE projects SET issue_seq_counter = 1 WHERE id = :p"),
        {"p": proj_id},
    )
    issue_key = f"{proj_ident}-1"
    issue_id = await create_registered_object(
        db_session,
        ws_id,
        kind="issue",
        key=issue_key,
        title=f"{proj_ident} Issue",
        project_id=proj_id,
        created_by_id=admin_id,
    )
    await db_session.execute(
        text(
            "INSERT INTO issues (id, workspace_id, project_id, sequence_id, "
            "state_id, priority_id, summary, created_by_id, board_rank) "
            "VALUES (:id, :ws, :proj, 1, :st, :pr, :sum, :cr, '0|hzzzzz:')"
        ),
        {
            "id": issue_id,
            "ws": ws_id,
            "proj": proj_id,
            "st": st_id,
            "pr": pr_id,
            "sum": f"{proj_ident} Issue",
            "cr": admin_id,
        },
    )
    proj = (await db_session.execute(select(Project).where(Project.id == proj_id))).scalar_one()
    return {
        "workspace_id": ws_id,
        "project_id": proj_id,
        "project": proj,
        "issue_id": issue_id,
        "issue_key": issue_key,
        "admin_id": admin_id,
    }


async def _register_wasm(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    admin_id: uuid.UUID,
    wasm_bytes: bytes,
    *,
    name: str = "s11-mod.wasm",
) -> bytes:
    """Validate and persist an ApprovedWasmModule row and return its 32-byte sha256."""
    runner = TierAWasmRunner.get_instance()
    sha = runner.validate_module(wasm_bytes)
    existing = (
        await session.execute(
            select(ApprovedWasmModule.id).where(
                ApprovedWasmModule.workspace_id == workspace_id,
                ApprovedWasmModule.sha256 == sha,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        session.add(
            ApprovedWasmModule(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                project_id=project_id,
                sha256=sha,
                name=name,
                wasm_bytes=wasm_bytes,
                approved_by_id=admin_id,
            )
        )
        await session.commit()
    return sha


async def _states_by_name(session: AsyncSession, project_id: uuid.UUID) -> dict[str, uuid.UUID]:
    rows = (
        await session.execute(
            select(WorkflowState.name, WorkflowState.id).where(
                WorkflowState.project_id == project_id
            )
        )
    ).all()
    return {str(name): sid for name, sid in rows}


async def _add_sync_hook(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    *,
    name: str,
    to_state_id: uuid.UUID,
    hook_kind: str,
    wasm_sha: bytes,
    allowed_mutable_fields: list[str] | None = None,
    failure_policy: str = "fail_closed",
) -> WorkflowTransitionHook:
    mutable = allowed_mutable_fields or []
    manifest = compute_hook_manifest_sha256(
        hook_kind=hook_kind,
        wasm_module_sha256=wasm_sha,
        agent_definition_id=None,
        allowed_mutable_fields=mutable,
        failure_policy=failure_policy,
        from_state_id=None,
        to_state_id=to_state_id,
    )
    hook = WorkflowTransitionHook(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        project_id=project_id,
        name=name,
        from_state_id=None,
        to_state_id=to_state_id,
        hook_kind=hook_kind,
        sort_rank="0001",
        is_enabled=True,
        wasm_module_sha256=wasm_sha,
        agent_definition_id=None,
        allowed_mutable_fields=mutable,
        failure_policy=failure_policy,
        manifest_sha256=manifest,
    )
    session.add(hook)
    await session.commit()
    return hook


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_sndbx_011_positive_builtin_and_approved_wasm_custom_fields(
    db_session: AsyncSession,
) -> None:
    """Positive: built-in echo_cvss and ApprovedWasmModule custom fields execute cleanly."""
    ctx = await _seed_savepoint_env(db_session, proj_ident="S11P")
    ws_id, proj = ctx["workspace_id"], ctx["project"]
    admin_id, issue_key = ctx["admin_id"], ctx["issue_key"]
    caller = _make_principal(admin_id, ws_id)

    # Register an approved custom Wasm module returning JSON text
    approved_wasm = _compile_wat_output_module('"approved-s11"')
    approved_sha = hashlib.sha256(approved_wasm).digest()
    approved_b64 = base64.b64encode(approved_wasm).decode("ascii")
    db_session.add(
        ApprovedWasmModule(
            id=uuid.uuid4(),
            workspace_id=ws_id,
            project_id=proj.id,
            sha256=approved_sha,
            name="s11_approved_cf.wasm",
            wasm_bytes=approved_wasm,
            approved_by_id=admin_id,
        )
    )
    await db_session.flush()

    await _bind_kanban_app_rls(db_session, principal_id=admin_id, workspace_id=ws_id)

    # 1. Built-in starter preset via base64 & name works through create + execute + test_execute
    created_builtin = await CustomFieldDefinitionService.create_definition(
        db_session,
        caller,
        "S11P",
        CustomFieldCreateRequest(
            slug="s11-builtin-b64",
            name="S11 Builtin B64",
            tier="wasm",
            output_format="severity_pill",
            output_format_metadata={},
            script_source=f"// echo_cvss\n{ECHO_CVSS_WASM_BASE64}",
        ),
    )
    assert created_builtin.slug == "s11-builtin-b64"

    executor = CustomFieldExecutor(db_session)
    res_builtin = await executor.execute_for_issue(
        db_session, caller, issue_key, created_builtin.id, force_refresh=True
    )
    assert res_builtin["status"] == "computed"
    assert res_builtin["value"] == {"level": "high", "score": 8.8, "label": "8.8 High"}

    res_builtin_sha = await executor.test_execute(
        db_session,
        caller,
        proj,
        CustomFieldTestExecuteRequest(
            issue_key=issue_key,
            tier="wasm",
            output_format="severity_pill",
            output_format_metadata={},
            script_source="wasm:echo_cvss",
            wasm_module_sha256=ECHO_CVSS_SHA256_BYTES.hex(),
        ),
    )
    assert res_builtin_sha["status"] == "SUCCESS"
    assert res_builtin_sha["value"] == {"level": "high", "score": 8.8, "label": "8.8 High"}

    # 2. Approved custom Wasm module works via wasm_module_sha256 and via approved base64
    created_approved = await CustomFieldDefinitionService.create_definition(
        db_session,
        caller,
        "S11P",
        CustomFieldCreateRequest(
            slug="s11-approved-sha",
            name="S11 Approved SHA",
            tier="wasm",
            output_format="text",
            output_format_metadata={},
            script_source=approved_b64,
            wasm_module_sha256=approved_sha.hex(),
        ),
    )
    res_approved = await executor.execute_for_issue(
        db_session, caller, issue_key, created_approved.id, force_refresh=True
    )
    assert res_approved["status"] == "computed"
    assert res_approved["value"] == "approved-s11"

    # Update definition with valid base64 Wasm also succeeds
    updated = await CustomFieldDefinitionService.update_definition(
        db_session,
        caller,
        "S11P",
        str(created_approved.id),
        CustomFieldUpdateRequest(script_source=approved_b64),
    )
    assert updated.script_source == approved_b64

    # Approved raw base64 with wasm_module_sha256=None still resolves ApprovedWasmModule
    created_approved_b64_only = await CustomFieldDefinitionService.create_definition(
        db_session,
        caller,
        "S11P",
        CustomFieldCreateRequest(
            slug="s11-approved-b64-only",
            name="S11 Approved B64 Only",
            tier="wasm",
            output_format="text",
            output_format_metadata={},
            script_source=approved_b64,
            wasm_module_sha256=None,
        ),
    )
    res_b64_only = await executor.execute_for_issue(
        db_session, caller, issue_key, created_approved_b64_only.id, force_refresh=True
    )
    assert res_b64_only["status"] == "computed"
    assert res_b64_only["value"] == "approved-s11"


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_sndbx_011_positive_hooks_cache_sync_mutator_and_hookless_lifecycle(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Positive: approved hooks cache under (ws, sha), sync_mutator commits, hookless works."""
    admin = await make_user("s11_pos_adm", workspace_role="WORKSPACE_ADMIN")
    proj_hooked = await make_project("S11HK", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    proj_plain = await make_project("S11PL", created_by=admin, roles={admin: "PROJECT_ADMIN"})

    states_hk = await _states_by_name(api_env.seed, proj_hooked)
    in_prog_id = states_hk["In Progress"]
    await api_env.seed.rollback()

    mut_bytes = _compile_wat_output_module(
        '{"decision":"allow","field_updates":{"priority":"high"}}'
    )
    mut_sha = await _register_wasm(
        api_env.seed, api_env.workspace_id, proj_hooked, admin.id, mut_bytes, name="s11-mut.wasm"
    )
    await _add_sync_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_hooked,
        name="s11-mut-hook",
        to_state_id=in_prog_id,
        hook_kind="sync_mutator",
        wasm_sha=mut_sha,
        allowed_mutable_fields=["priority"],
    )

    caller = _make_principal(admin.id, api_env.workspace_id)
    api_env.resolver.principal = caller
    r_hk = await api_env.client.post(
        "/api/v1/projects/S11HK/issues",
        json={"summary": "Hooked S11 Issue", "description_markdown": "Body"},
    )
    assert r_hk.status_code == 201, r_hk.text
    hk_key = r_hk.json()["key"]
    hk_id = uuid.UUID(r_hk.json()["id"])

    # First transition populates _WASM_BYTES_CACHE[(ws_id, mut_sha)]
    r_tr1 = await api_env.client.post(
        f"/api/v1/issues/{hk_key}/transitions",
        json={"to_state": "In Progress"},
    )
    assert r_tr1.status_code == 200, r_tr1.text
    assert r_tr1.json()["status"] == "approved"
    assert (api_env.workspace_id, mut_sha) in _WASM_BYTES_CACHE

    prio_slug = (
        await api_env.seed.execute(
            select(ProjectPriority.slug)
            .join(Issue, Issue.priority_id == ProjectPriority.id)
            .where(Issue.id == hk_id)
        )
    ).scalar_one()
    await api_env.seed.rollback()
    assert prio_slug == "high"

    # Second transition (to Backlog then back to In Progress) exercises active cache hit path
    r_tr_back = await api_env.client.post(
        f"/api/v1/issues/{hk_key}/transitions",
        json={"to_state": "Backlog"},
    )
    assert r_tr_back.status_code == 200, r_tr_back.text
    r_tr2 = await api_env.client.post(
        f"/api/v1/issues/{hk_key}/transitions",
        json={"to_state": "In Progress"},
    )
    assert r_tr2.status_code == 200, r_tr2.text
    assert r_tr2.json()["status"] == "approved"

    # Hookless project begin_work and complete_work work identically
    states_pl = await _states_by_name(api_env.seed, proj_plain)
    todo_pl_id = states_pl["Todo"]
    await api_env.seed.rollback()
    r_pl = await api_env.client.post(
        "/api/v1/projects/S11PL/issues",
        json={
            "summary": "Hookless S11 Issue",
            "description_markdown": "Body",
            "state_id": str(todo_pl_id),
        },
    )
    assert r_pl.status_code == 201, r_pl.text
    pl_key = r_pl.json()["key"]

    r_bw = await api_env.client.post(
        f"/api/v1/issues/{pl_key}/begin-work",
        json={"plan_markdown": "1. Validate hookless transition"},
    )
    assert r_bw.status_code == 200, r_bw.text
    assert r_bw.json()["status"] == "started"

    r_cw = await api_env.client.post(
        f"/api/v1/issues/{pl_key}/complete-work",
        json={
            "summary_markdown": (
                "# Integration Agent Reality-Based Report\n\n"
                "## Reality Check Validation\n- Verified.\n\n"
                "## Complete System Evidence\n- Attached.\n\n"
                "## Integration Testing Results\n- Passed.\n\n"
                "## Comprehensive Issue Assessment\n- Security invariants verified.\n\n"
                "## Realistic Quality Certification\n- Verdict: READY\n- Grade: A\n\n"
                "## Deployment Readiness Assessment\n- Ready.\n"
            ),
            "verification_proof": {
                "qa_dir": f"docs/qa/{pl_key}/",
                "reality_checker": {
                    "verdict": "READY",
                    "grade": "A",
                    "report_path": f"docs/qa/{pl_key}/reality-checker-report.md",
                },
                "ci_run_url": "https://dash.hackedyour.info/runs/74900",
                "artifacts": [f"docs/qa/{pl_key}/unit-test-results.txt"],
            },
        },
    )
    assert r_cw.status_code == 200, r_cw.text
    assert r_cw.json()["status"] == "completed"


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-SNDBX-011 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_sndbx_011_exploit_unapproved_raw_wasm_bytecode_blocked(
    db_session: AsyncSession,
) -> None:
    """Exploit: unapproved raw base64/hex Wasm with wasm_module_sha256=None fails closed."""
    ctx = await _seed_savepoint_env(db_session, proj_ident="S11RAW")
    ws_id, proj = ctx["workspace_id"], ctx["project"]
    admin_id, issue_key = ctx["admin_id"], ctx["issue_key"]
    caller = _make_principal(admin_id, ws_id)

    unapproved_wasm = _compile_wat_output_module('"pwned-unapproved"')
    unapproved_b64 = base64.b64encode(unapproved_wasm).decode("ascii")
    unapproved_hex = unapproved_wasm.hex()

    await _bind_kanban_app_rls(db_session, principal_id=admin_id, workspace_id=ws_id)
    executor = CustomFieldExecutor(db_session)

    for idx, (label, payload_src) in enumerate(
        (("b64", unapproved_b64), ("hex", unapproved_hex)), start=1
    ):
        defn_id = uuid.uuid4()
        manifest = compute_field_manifest_sha256(
            script_source=payload_src,
            output_format="text",
            output_format_metadata={},
            tier="wasm",
            target_scope="PROJECT",
            credential_mode="INVOKING_USER",
            wasm_module_sha256=None,
        )
        defn = CustomFieldDefinition(
            id=defn_id,
            workspace_id=ws_id,
            project_id=proj.id,
            slug=f"unapproved-raw-{label}-{idx}",
            name=f"Unapproved Raw {label}",
            tier="wasm",
            output_format="text",
            output_format_metadata={},
            script_source=payload_src,
            wasm_module_sha256=None,
            script_version=1,
            target_scope="PROJECT",
            credential_mode="INVOKING_USER",
            egress_allowlist=[],
            manifest_sha256=manifest,
            is_enabled=True,
            created_by_id=admin_id,
        )
        db_session.add(defn)
        await db_session.flush()

        with pytest.raises(ProblemException) as exc_exec:
            await executor.execute_for_issue(
                db_session, caller, issue_key, defn_id, force_refresh=True
            )
        assert exc_exec.value.status == 404
        assert exc_exec.value.code == "WASM_MODULE_NOT_FOUND"

        te_res = await executor.test_execute(
            db_session,
            caller,
            proj,
            CustomFieldTestExecuteRequest(
                issue_key=issue_key,
                tier="wasm",
                output_format="text",
                output_format_metadata={},
                script_source=payload_src,
                wasm_module_sha256=None,
            ),
        )
        assert te_res["status"] == "ERROR"
        assert "not found" in (te_res["error"] or "").lower()


@pytest.mark.asyncio
async def test_sec_sndbx_011_exploit_agfzbq_secret_and_surrogate_bypasses_blocked(
    db_session: AsyncSession,
) -> None:
    """Exploit: AGFzbQ prefix never bypasses surrogate checks or secret push-protection."""
    ctx = await _seed_savepoint_env(db_session, proj_ident="S11AGF")
    ws_id, proj = ctx["workspace_id"], ctx["project"]
    admin_id, issue_key = ctx["admin_id"], ctx["issue_key"]
    caller = _make_principal(admin_id, ws_id)

    await _bind_kanban_app_rls(db_session, principal_id=admin_id, workspace_id=ws_id)

    # Seed baseline fields for update_definition tests
    wasm_field = await CustomFieldDefinitionService.create_definition(
        db_session,
        caller,
        "S11AGF",
        CustomFieldCreateRequest(
            slug="s11-upd-wasm",
            name="Update Target Wasm",
            tier="wasm",
            output_format="text",
            script_source='scalar: "ok"',
        ),
    )
    nsjail_field = await CustomFieldDefinitionService.create_definition(
        db_session,
        caller,
        "S11AGF",
        CustomFieldCreateRequest(
            slug="s11-upd-nsjail",
            name="Update Target Nsjail",
            tier="nsjail",
            output_format="text",
            script_source="print('ok')",
        ),
        tier_b_sandbox_available=True,
    )

    # Wasm binary with embedded secret inside custom/data section
    wasm_with_secret = (
        b"\x00asm\x01\x00\x00\x00\x00\x35\x06custom\x00API_KEY = '"
        + _TEST_STRIPE_SECRET.encode("ascii")
        + b"'"
    )
    wasm_with_secret_b64 = base64.b64encode(wasm_with_secret).decode("ascii")
    comment_secret_wasm = f"// API_KEY = '{_TEST_STRIPE_SECRET}'\n{ECHO_CVSS_WASM_BASE64}"
    truncated_magic_secret = f"AGFzbQ==\nAPI_KEY = '{_TEST_STRIPE_SECRET}'"
    prefixed_secret = f"AGFzbQ\nAPI_KEY = '{_TEST_STRIPE_SECRET}'"
    prefixed_aws = f"AGFzbQ_python\nAWS_KEY = '{_TEST_AWS_SECRET}'"

    executor = CustomFieldExecutor(db_session)

    # A. Secret push-protection bypass attempts across tiers & paths
    secret_cases: list[tuple[Literal["wasm", "nsjail"], str]] = [
        ("nsjail", prefixed_secret),
        ("wasm", prefixed_secret),
        ("wasm", prefixed_aws),
        ("wasm", wasm_with_secret_b64),
        ("wasm", comment_secret_wasm),
        ("wasm", truncated_magic_secret),
        ("nsjail", wasm_with_secret_b64),
    ]
    for idx, (tier, bad_source) in enumerate(secret_cases):
        with pytest.raises(ProblemException) as exc_create:
            await CustomFieldDefinitionService.create_definition(
                db_session,
                caller,
                "S11AGF",
                CustomFieldCreateRequest(
                    slug=f"sec-bypass-{idx}",
                    name=f"Sec Bypass {idx}",
                    tier=tier,
                    output_format="text",
                    script_source=bad_source,
                ),
                tier_b_sandbox_available=True,
            )
        assert exc_create.value.status == 422
        assert exc_create.value.code == "SECRET_DETECTED_IN_PAYLOAD"

        target_id = str(nsjail_field.id if tier == "nsjail" else wasm_field.id)
        with pytest.raises(ProblemException) as exc_upd:
            await CustomFieldDefinitionService.update_definition(
                db_session,
                caller,
                "S11AGF",
                target_id,
                CustomFieldUpdateRequest(script_source=bad_source),
                tier_b_sandbox_available=True,
            )
        assert exc_upd.value.status == 422
        assert exc_upd.value.code == "SECRET_DETECTED_IN_PAYLOAD"

        with pytest.raises(ProblemException) as exc_te:
            await executor.test_execute(
                db_session,
                caller,
                proj,
                CustomFieldTestExecuteRequest(
                    issue_key=issue_key,
                    tier=tier,
                    output_format="text",
                    output_format_metadata={},
                    script_source=bad_source,
                ),
            )
        assert exc_te.value.status == 422
        assert exc_te.value.code == "SECRET_DETECTED_IN_PAYLOAD"

    # Switching tier from wasm -> nsjail on update with AGFzbQ-prefixed secret also fails closed
    with pytest.raises(ProblemException) as exc_switch:
        await CustomFieldDefinitionService.update_definition(
            db_session,
            caller,
            "S11AGF",
            str(wasm_field.id),
            CustomFieldUpdateRequest(tier="nsjail", script_source=prefixed_secret),
            tier_b_sandbox_available=True,
        )
    assert exc_switch.value.status == 422
    assert exc_switch.value.code == "SECRET_DETECTED_IN_PAYLOAD"

    # B. Lone surrogate prefixed with AGFzbQ across create, update, and test_execute
    surrogate_payload = "AGFzbQ\ud800"
    surrogate_tiers: tuple[Literal["wasm", "nsjail"], ...] = ("wasm", "nsjail")
    for tier in surrogate_tiers:
        with pytest.raises(ProblemException) as exc_surr_c:
            await CustomFieldDefinitionService.create_definition(
                db_session,
                caller,
                "S11AGF",
                CustomFieldCreateRequest.model_construct(
                    slug=f"surr-{tier}",
                    name=f"Surr {tier}",
                    field_kind="scripted",
                    tier=tier,
                    output_format="text",
                    output_format_metadata={},
                    script_source=surrogate_payload,
                    wasm_module_sha256=None,
                    target_scope="PROJECT",
                    credential_mode="INVOKING_USER",
                    egress_allowlist=[],
                    is_enabled=True,
                    is_required=False,
                    show_in_create_modal=False,
                    default_value=None,
                    sort_order=0,
                ),
                tier_b_sandbox_available=True,
            )
        assert exc_surr_c.value.status == 422
        assert exc_surr_c.value.code == "INVALID_UTF8_SURROGATE"

        target_id = str(nsjail_field.id if tier == "nsjail" else wasm_field.id)
        with pytest.raises(ProblemException) as exc_surr_u:
            await CustomFieldDefinitionService.update_definition(
                db_session,
                caller,
                "S11AGF",
                target_id,
                CustomFieldUpdateRequest.model_construct(script_source=surrogate_payload),
                tier_b_sandbox_available=True,
            )
        assert exc_surr_u.value.status == 422
        assert exc_surr_u.value.code == "INVALID_UTF8_SURROGATE"

        with pytest.raises(ProblemException) as exc_surr_te:
            await executor.test_execute(
                db_session,
                caller,
                proj,
                CustomFieldTestExecuteRequest.model_construct(
                    issue_key=issue_key,
                    tier=tier,
                    output_format="text",
                    output_format_metadata={},
                    script_source=surrogate_payload,
                    wasm_module_sha256=None,
                    target_scope="PROJECT",
                    credential_mode="INVOKING_USER",
                ),
            )
        assert exc_surr_te.value.status == 422
        assert exc_surr_te.value.code == "INVALID_UTF8_SURROGATE"


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_sndbx_011_exploit_cross_tenant_wasm_cache_and_revocation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Exploit: Workspace A's cached Wasm cannot run in Workspace B; revoking stops Workspace A."""
    # Workspace A (default api_env workspace)
    admin_a = await make_user("s11_adm_a", workspace_role="WORKSPACE_ADMIN")
    proj_a = await make_project("S11WSA", created_by=admin_a, roles={admin_a: "PROJECT_ADMIN"})
    states_a = await _states_by_name(api_env.seed, proj_a)
    in_prog_a = states_a["In Progress"]
    await api_env.seed.rollback()

    shared_wasm = _compile_wat_output_module('{"decision":"allow"}')
    wasm_sha = await _register_wasm(
        api_env.seed, api_env.workspace_id, proj_a, admin_a.id, shared_wasm, name="ws-a.wasm"
    )
    await _add_sync_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_a,
        name="ws-a-validator",
        to_state_id=in_prog_a,
        hook_kind="sync_validator",
        wasm_sha=wasm_sha,
    )

    caller_a = _make_principal(admin_a.id, api_env.workspace_id)
    api_env.resolver.principal = caller_a
    r_a = await api_env.client.post(
        "/api/v1/projects/S11WSA/issues",
        json={"summary": "WS A Issue", "description_markdown": "Body"},
    )
    assert r_a.status_code == 201, r_a.text
    key_a = r_a.json()["key"]

    # Execute in Workspace A -> populates _WASM_BYTES_CACHE[(ws_a, wasm_sha)]
    r_tr_a = await api_env.client.post(
        f"/api/v1/issues/{key_a}/transitions",
        json={"to_state": "In Progress"},
    )
    assert r_tr_a.status_code == 200, r_tr_a.text
    assert (api_env.workspace_id, wasm_sha) in _WASM_BYTES_CACHE

    # Seed isolated Workspace B + Project B + Issue B WITHOUT ApprovedWasmModule for wasm_sha
    ws_b = await create_workspace(api_env.seed, name="WS-B-Isolated")
    admin_b = await create_user(api_env.seed, ws_b, handle="@adm_b", display_name="Admin B")
    proj_b = await create_project(
        api_env.seed, ws_b, identifier="S11WSB", name="Project B", created_by_id=admin_b
    )
    await add_role_binding(api_env.seed, ws_b, admin_b, "PROJECT_ADMIN", project_id=proj_b)
    await add_role_binding(
        api_env.seed, ws_b, admin_b, "WORKSPACE_ADMIN", scope_type="workspace", project_id=None
    )
    await rebuild_era(api_env.seed, ws_b)

    states_b = await _states_by_name(api_env.seed, proj_b)
    backlog_b = states_b["Backlog"]
    in_prog_b = states_b["In Progress"]
    pr_b = (
        await api_env.seed.execute(
            text("SELECT id FROM project_priorities WHERE project_id = :p AND is_default = true"),
            {"p": proj_b},
        )
    ).scalar_one()
    await api_env.seed.execute(
        text("UPDATE projects SET issue_seq_counter = 1 WHERE id = :p"),
        {"p": proj_b},
    )
    issue_b_id = await create_registered_object(
        api_env.seed,
        ws_b,
        kind="issue",
        key="S11WSB-1",
        title="WS B Issue",
        project_id=proj_b,
        created_by_id=admin_b,
    )
    await api_env.seed.execute(
        text(
            "INSERT INTO issues (id, workspace_id, project_id, sequence_id, "
            "state_id, priority_id, summary, created_by_id, board_rank) "
            "VALUES (:id, :ws, :proj, 1, :st, :pr, 'WS B Issue', :cr, '0|hzzzzz:')"
        ),
        {"id": issue_b_id, "ws": ws_b, "proj": proj_b, "st": backlog_b, "pr": pr_b, "cr": admin_b},
    )
    await api_env.seed.commit()
    await _add_sync_hook(
        api_env.seed,
        ws_b,
        proj_b,
        name="ws-b-cross-tenant-probe",
        to_state_id=in_prog_b,
        hook_kind="sync_validator",
        wasm_sha=wasm_sha,
    )
    caller_b = _make_principal(admin_b, ws_b)
    api_env.resolver.principal = caller_b

    # Workspace B MUST fail closed (zero cross-tenant cache bleed!)
    r_tr_b = await api_env.client.post(
        "/api/v1/issues/S11WSB-1/transitions",
        json={"to_state": "In Progress"},
    )
    assert r_tr_b.status_code == 422, r_tr_b.text
    assert r_tr_b.json()["code"] == "SYNC_HOOK_OUTPUT_INVALID"
    assert (ws_b, wasm_sha) not in _WASM_BYTES_CACHE

    # Now revoke/delete ApprovedWasmModule in Workspace A while it is still cached
    await api_env.seed.execute(
        delete(ApprovedWasmModule).where(
            ApprovedWasmModule.workspace_id == api_env.workspace_id,
            ApprovedWasmModule.sha256 == wasm_sha,
        )
    )
    await api_env.seed.commit()

    # Transition issue A back to Backlog (no hook on Backlog) then try In Progress again
    api_env.resolver.principal = caller_a
    r_tr_a_back = await api_env.client.post(
        f"/api/v1/issues/{key_a}/transitions",
        json={"to_state": "Backlog"},
    )
    assert r_tr_a_back.status_code == 200, r_tr_a_back.text
    r_tr_a_revoked = await api_env.client.post(
        f"/api/v1/issues/{key_a}/transitions",
        json={"to_state": "In Progress"},
    )
    assert r_tr_a_revoked.status_code == 422, r_tr_a_revoked.text
    assert r_tr_a_revoked.json()["code"] == "SYNC_HOOK_OUTPUT_INVALID"
    # Cache entry must be evicted after revocation detection
    assert (api_env.workspace_id, wasm_sha) not in _WASM_BYTES_CACHE


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_sndbx_011_mode_parity_http_api_and_standalone_tier_b(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Parity: REST HTTP endpoints and standalone tier-B gate enforce identical guards."""
    admin = await make_user("s11_par_adm", workspace_role="WORKSPACE_ADMIN")
    _ = await make_project("S11PAR", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    caller = _make_principal(admin.id, api_env.workspace_id)
    api_env.resolver.principal = caller

    # Create valid field over HTTP
    r_create = await api_env.client.post(
        "/api/v1/projects/S11PAR/custom-fields",
        json={
            "slug": "s11-par-field",
            "name": "S11 Parity Field",
            "tier": "wasm",
            "output_format": "text",
            "output_format_metadata": {},
            "script_source": "wasm:echo_cvss",
        },
    )
    assert r_create.status_code == 201, r_create.text
    field_id = r_create.json()["id"]

    # HTTP create & patch with AGFzbQ-prefixed secret reject 422
    bad_src = f"AGFzbQ\nAPI_KEY = '{_TEST_STRIPE_SECRET}'"
    r_bad_create = await api_env.client.post(
        "/api/v1/projects/S11PAR/custom-fields",
        json={
            "slug": "s11-par-bad",
            "name": "Bad Parity",
            "tier": "wasm",
            "output_format": "text",
            "output_format_metadata": {},
            "script_source": bad_src,
        },
    )
    assert r_bad_create.status_code == 422
    assert r_bad_create.json()["code"] == "SECRET_DETECTED_IN_PAYLOAD"

    r_bad_patch = await api_env.client.patch(
        f"/api/v1/projects/S11PAR/custom-fields/{field_id}",
        json={"script_source": bad_src},
    )
    assert r_bad_patch.status_code == 422
    assert r_bad_patch.json()["code"] == "SECRET_DETECTED_IN_PAYLOAD"

    # Standalone mode blocks nsjail while allowing wasm
    with pytest.raises(ProblemException) as exc_standalone:
        await CustomFieldDefinitionService.create_definition(
            api_env.seed,
            caller,
            "S11PAR",
            CustomFieldCreateRequest(
                slug="s11-standalone-nsjail",
                name="Standalone Nsjail",
                tier="nsjail",
                output_format="text",
                script_source="print('hi')",
            ),
            tier_b_sandbox_available=False,
        )
    assert exc_standalone.value.status == 422
    assert exc_standalone.value.code == "SANDBOX_UNAVAILABLE_IN_STANDALONE"


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_sndbx_011_boundary_lru_cache_eviction_and_invalidation(
    db_session: AsyncSession,
) -> None:
    """Boundary: _WASM_BYTES_CACHE enforces LRU max_entries, max_bytes, and scoped invalidation."""
    ws_a = uuid.uuid4()
    ws_b = uuid.uuid4()
    payload = b"\x00asm\x01\x00\x00\x00"

    # 1. Insert _WASM_BYTES_CACHE_MAX_ENTRIES + 5 distinct keys
    keys: list[tuple[uuid.UUID, bytes]] = []
    for i in range(_WASM_BYTES_CACHE_MAX_ENTRIES + 5):
        sha = hashlib.sha256(f"mod-{i}".encode()).digest()
        key = (ws_a, sha)
        keys.append(key)
        _cache_wasm_bytes(key, payload)
        if i == 0:
            # Touch key 0 when key 1..5 are inserted? Wait: touch after 4 inserts so key 0 is newer
            pass

    assert len(_WASM_BYTES_CACHE) == _WASM_BYTES_CACHE_MAX_ENTRIES
    # First 5 keys evicted, newest _WASM_BYTES_CACHE_MAX_ENTRIES retained
    for evicted_key in keys[:5]:
        assert evicted_key not in _WASM_BYTES_CACHE
    for retained_key in keys[5:]:
        assert retained_key in _WASM_BYTES_CACHE

    # 2. Byte-cap boundary: oversized entry rejected; cumulative size bounded by LRU
    invalidate_wasm_bytes_cache()
    oversized_key = (ws_a, b"\xaa" * 32)
    _cache_wasm_bytes(oversized_key, b"x" * 101, max_entries=10, max_bytes=100)
    assert oversized_key not in _WASM_BYTES_CACHE

    k1 = (ws_a, b"\x01" * 32)
    k2 = (ws_a, b"\x02" * 32)
    k3 = (ws_b, b"\x03" * 32)
    _cache_wasm_bytes(k1, b"a" * 40, max_entries=10, max_bytes=100)
    _cache_wasm_bytes(k2, b"b" * 40, max_entries=10, max_bytes=100)
    # Re-inserting k1 promotes it to MRU so k2 is evicted when k3 (40B) pushes total to 120 > 100
    _cache_wasm_bytes(k1, b"a" * 40, max_entries=10, max_bytes=100)
    _cache_wasm_bytes(k3, b"c" * 40, max_entries=10, max_bytes=100)
    assert k1 in _WASM_BYTES_CACHE
    assert k2 not in _WASM_BYTES_CACHE
    assert k3 in _WASM_BYTES_CACHE

    # 3. Scoped invalidation preserves other workspace entries
    assert invalidate_wasm_bytes_cache(ws_a, k1[1]) == 1
    assert k1 not in _WASM_BYTES_CACHE
    assert k3 in _WASM_BYTES_CACHE

    _cache_wasm_bytes(k1, b"a" * 10)
    _cache_wasm_bytes(k2, b"b" * 10)
    assert invalidate_wasm_bytes_cache(workspace_id=ws_a) == 2
    assert k3 in _WASM_BYTES_CACHE
    assert invalidate_wasm_bytes_cache(wasm_module_sha256=k3[1]) == 1
    assert len(_WASM_BYTES_CACHE) == 0

    # 4. _fetch_wasm_bytes handles None cleanly and SAVEPOINT-isolated RLS allows workspace-own hook
    engine = TransitionEngine(db_session)
    assert await engine._fetch_wasm_bytes(db_session, ws_a, None) is None
    assert engine_mod._WASM_BYTES_CACHE is _WASM_BYTES_CACHE


@pytest.mark.asyncio
async def test_sec_sndbx_011_savepoint_force_rls_custom_fields_and_cache(
    db_session: AsyncSession,
) -> None:
    """Boundary: SAVEPOINT-isolated kanban_app with FORCE RLS blocks cross-workspace read/exec."""
    ctx_a = await _seed_savepoint_env(db_session, proj_ident="S11RA")
    ctx_b = await _seed_savepoint_env(db_session, proj_ident="S11RB")
    ws_a, admin_a = ctx_a["workspace_id"], ctx_a["admin_id"]
    ws_b, admin_b, proj_b = ctx_b["workspace_id"], ctx_b["admin_id"], ctx_b["project"]

    mod_a = _compile_wat_output_module('"rls-a"')
    sha_a = hashlib.sha256(mod_a).digest()
    db_session.add(
        ApprovedWasmModule(
            id=uuid.uuid4(),
            workspace_id=ws_a,
            project_id=ctx_a["project_id"],
            sha256=sha_a,
            name="rls_a.wasm",
            wasm_bytes=mod_a,
            approved_by_id=admin_a,
        )
    )
    await db_session.flush()

    await _bind_kanban_app_rls(db_session, principal_id=admin_a, workspace_id=ws_a)
    caller_a = _make_principal(admin_a, ws_a)
    cf_a = await CustomFieldDefinitionService.create_definition(
        db_session,
        caller_a,
        "S11RA",
        CustomFieldCreateRequest(
            slug="s11-rls-a",
            name="RLS A",
            tier="wasm",
            output_format="text",
            script_source=base64.b64encode(mod_a).decode("ascii"),
            wasm_module_sha256=sha_a.hex(),
        ),
    )
    executor = CustomFieldExecutor(db_session)
    res_a = await executor.execute_for_issue(
        db_session, caller_a, ctx_a["issue_key"], cf_a.id, force_refresh=True
    )
    assert res_a["value"] == "rls-a"

    # Switch RLS context to Workspace B: Workspace B cannot resolve Workspace A's ApprovedWasmModule
    await db_session.execute(text("RESET ROLE"))
    await _bind_kanban_app_rls(db_session, principal_id=admin_b, workspace_id=ws_b)
    caller_b = _make_principal(admin_b, ws_b)
    te_b = await executor.test_execute(
        db_session,
        caller_b,
        proj_b,
        CustomFieldTestExecuteRequest(
            issue_key=ctx_b["issue_key"],
            tier="wasm",
            output_format="text",
            output_format_metadata={},
            script_source=base64.b64encode(mod_a).decode("ascii"),
            wasm_module_sha256=sha_a.hex(),
        ),
    )
    assert te_b["status"] == "ERROR"
    assert "not found" in (te_b["error"] or "").lower()


@pytest.mark.asyncio
async def test_sec_sndbx_011_service_lifecycle_and_editable_guard_parity(
    db_session: AsyncSession,
) -> None:
    """Parity: service create/update/delete by slug/id and editable surrogate/secret guards."""
    ctx = await _seed_savepoint_env(db_session, proj_ident="S11SVC")
    ws_id, admin_id = ctx["workspace_id"], ctx["admin_id"]
    caller = _make_principal(admin_id, ws_id)

    await _bind_kanban_app_rls(db_session, principal_id=admin_id, workspace_id=ws_id)

    # Invalid scripted output_format triggers OUTPUT_FORMAT_INVALID (line 407)
    with pytest.raises(ProblemException) as exc_fmt:
        await CustomFieldDefinitionService.create_definition(
            db_session,
            caller,
            "S11SVC",
            CustomFieldCreateRequest.model_construct(
                slug="s11-bad-fmt",
                name="Bad Fmt",
                field_kind="scripted",
                tier="wasm",
                output_format="not_a_real_format",
                output_format_metadata={},
                script_source='scalar: "ok"',
                wasm_module_sha256=None,
                target_scope="PROJECT",
                credential_mode="INVOKING_USER",
                egress_allowlist=[],
                is_enabled=True,
                is_required=False,
                show_in_create_modal=False,
                default_value=None,
                sort_order=0,
            ),
        )
    assert exc_fmt.value.code == "OUTPUT_FORMAT_INVALID"

    # Create editable field, update flags/default_value, reject surrogate default_value
    ed = await CustomFieldDefinitionService.create_definition(
        db_session,
        caller,
        "S11SVC",
        CustomFieldCreateRequest(
            slug="s11-ed-field",
            name="Editable S11",
            field_kind="editable",
            output_format="text",
            output_format_metadata={"max_length": 64},
            default_value="initial",
        ),
    )
    ed_upd = await CustomFieldDefinitionService.update_definition(
        db_session,
        caller,
        "S11SVC",
        "s11-ed-field",
        CustomFieldUpdateRequest(
            name="Editable S11 Renamed",
            is_required=True,
            show_in_create_modal=True,
            default_value="updated",
            output_format_metadata={"max_length": 80},
        ),
    )
    assert ed_upd.name == "Editable S11 Renamed"
    assert ed_upd.is_required is True
    assert ed_upd.show_in_create_modal is True

    # Editable field rejects AGFzbQ-prefixed secret in script_source
    with pytest.raises(ProblemException) as exc_ed_sec:
        await CustomFieldDefinitionService.update_definition(
            db_session,
            caller,
            "S11SVC",
            str(ed.id),
            CustomFieldUpdateRequest(script_source=f"AGFzbQ\nAPI_KEY = '{_TEST_STRIPE_SECRET}'"),
        )
    assert exc_ed_sec.value.code == "SECRET_DETECTED_IN_PAYLOAD"

    # Editable field rejects lone surrogate in default_value (line 128)
    with pytest.raises(ProblemException) as exc_ed_surr:
        await CustomFieldDefinitionService.update_definition(
            db_session,
            caller,
            "S11SVC",
            str(ed.id),
            CustomFieldUpdateRequest.model_construct(default_value="bad\ud800val"),
        )
    assert exc_ed_surr.value.code == "INVALID_UTF8_SURROGATE"

    # Scripted field update: no-op, metadata error, egress/sha unchanged & changed, delete
    sc = await CustomFieldDefinitionService.create_definition(
        db_session,
        caller,
        "S11SVC",
        CustomFieldCreateRequest(
            slug="s11-sc-field",
            name="Scripted S11",
            tier="wasm",
            output_format="text",
            output_format_metadata={"max_length": 64},
            script_source='scalar: "v1"',
            egress_allowlist=["/api/v1/issues"],
            wasm_module_sha256="aa" * 32,
        ),
    )
    sc_noop = await CustomFieldDefinitionService.update_definition(
        db_session,
        caller,
        "S11SVC",
        "s11-sc-field",
        CustomFieldUpdateRequest(
            script_source='scalar: "v1"',
            egress_allowlist=["/api/v1/issues"],
            wasm_module_sha256="aa" * 32,
        ),
    )
    assert sc_noop.script_version == 1

    with pytest.raises(ProblemException) as exc_bad_meta:
        await CustomFieldDefinitionService.update_definition(
            db_session,
            caller,
            "S11SVC",
            str(sc.id),
            CustomFieldUpdateRequest.model_construct(
                output_format_metadata={"max_length": "not-an-int"}
            ),
        )
    assert exc_bad_meta.value.code == "OUTPUT_FORMAT_INVALID"

    sc_changed = await CustomFieldDefinitionService.update_definition(
        db_session,
        caller,
        "S11SVC",
        str(sc.id),
        CustomFieldUpdateRequest(
            egress_allowlist=["/api/v1/projects"],
            wasm_module_sha256="bb" * 32,
        ),
    )
    assert sc_changed.script_version == 2

    with pytest.raises(ProblemException) as exc_nf_upd:
        await CustomFieldDefinitionService.update_definition(
            db_session,
            caller,
            "S11SVC",
            "does-not-exist",
            CustomFieldUpdateRequest(name="Missing"),
        )
    assert exc_nf_upd.value.status == 404

    await CustomFieldDefinitionService.delete_definition(
        db_session, caller, "S11SVC", "s11-sc-field"
    )
    with pytest.raises(ProblemException) as exc_nf_del:
        await CustomFieldDefinitionService.delete_definition(
            db_session, caller, "S11SVC", "s11-sc-field"
        )
    assert exc_nf_del.value.status == 404
