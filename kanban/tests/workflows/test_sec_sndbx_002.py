# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501, C901, PLR0915, ARG001, ARG002, ANN401, TRY003, EM101
"""Security regression and boundary tests for SEC-SNDBX-002 / KAN-772.

Verifies closure of:
1. Unpinned DNS HTTP requests in verify_live_ci_check_run (enforces literal pinned_ip URL,
   original Host header, sni_hostname extension, follow_redirects=False, trust_env=False).
2. Unbound host / arbitrary repo bypass (strict ProjectRepoBinding host, port, and owner/repo).
3. Missing or empty head_sha bypass across GitHub, GitLab, and Forgejo providers.
4. Air-gap mode bypass in TransitionEngine.__init__ / request_transition (via resolve_air_gap_mode
   and WorkspaceSettings.air_gap_mode).
"""

from __future__ import annotations

import base64
import ipaddress
import json
import uuid
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from sqlalchemy import select

from database.models.issues import Issue
from database.models.projects import WorkflowState
from database.models.repo_binding import ProjectRepoBinding
from database.models.workflow import (
    WorkflowHookInvocation,
    WorkflowTransitionExecution,
    WorkflowTransitionHook,
)
from database.models.workspace_settings import WorkspaceSettings
from kanban.security.ssrf import SSRFBlockedError
from kanban.workflows.attestation_gate import (
    _pre_authentication_encoding,
    verify_live_ci_check_run,
)
from kanban.workflows.engine import TransitionEngine
from kanban.workflows.manifest import compute_hook_manifest_sha256

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _get_states(session: AsyncSession, project_id: uuid.UUID) -> dict[str, uuid.UUID]:
    await session.rollback()
    stmt = select(WorkflowState.name, WorkflowState.id).where(
        WorkflowState.project_id == project_id
    )
    rows = (await session.execute(stmt)).all()
    return {str(r[0]): r[1] for r in rows}


async def _add_ci_check_hook(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    to_state_id: uuid.UUID,
    name: str = "ci-check-gate",
) -> WorkflowTransitionHook:
    manifest_sha = compute_hook_manifest_sha256(
        hook_kind="ci_check_run",
        wasm_module_sha256=None,
        agent_definition_id=None,
        allowed_mutable_fields=[],
        failure_policy="fail_closed",
        from_state_id=None,
        to_state_id=to_state_id,
    )
    hook = WorkflowTransitionHook(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        project_id=project_id,
        from_state_id=None,
        to_state_id=to_state_id,
        sort_rank="10",
        name=name,
        hook_kind="ci_check_run",
        is_enabled=True,
        wasm_module_sha256=None,
        agent_definition_id=None,
        allowed_mutable_fields=[],
        failure_policy="fail_closed",
        manifest_sha256=manifest_sha,
    )
    session.add(hook)
    await session.commit()
    return hook


_SLSA_PARITY_PRIV = ed25519.Ed25519PrivateKey.generate()
_SLSA_PARITY_PUB_PEM = (
    _SLSA_PARITY_PRIV.public_key()
    .public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    .decode("ascii")
)


def _make_slsa_bundle(head_sha: str) -> dict[str, Any]:
    stmt = {
        "_type": "https://in-toto.io/Statement/v1",
        "predicateType": "https://slsa.dev/provenance/v1",
        "subject": [{"name": "repo", "digest": {"sha256": head_sha}}],
        "predicate": {
            "buildDefinition": {"buildType": "https://slsa.dev/offline/v1"},
            "runDetails": {"builder": {"id": "https://kanban.local/offline"}},
        },
    }
    raw_bytes = json.dumps(stmt).encode("utf-8")
    pae = _pre_authentication_encoding("application/vnd.in-toto+json", raw_bytes)
    sig = _SLSA_PARITY_PRIV.sign(pae)
    return {
        "payloadType": "application/vnd.in-toto+json",
        "payload": base64.b64encode(raw_bytes).decode("ascii"),
        "signatures": [{"keyid": "k1", "sig": base64.b64encode(sig).decode("ascii")}],
    }


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def test_case_1_positive_pinned_ci_and_repo_binding(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Authorized transitions with matching ProjectRepoBinding pass via pinned IP + SNI."""
    admin = await make_user("sec2_pos_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("SEC2P", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    states = await _get_states(api_env.seed, proj_id)
    done_id = states["Done"]
    await _add_ci_check_hook(api_env.seed, api_env.workspace_id, proj_id, done_id)

    valid_sha = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
    binding = ProjectRepoBinding(
        id=uuid.uuid4(),
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        slug="primary-repo",
        remote_url="https://github.com/example/kanban.git",
        default_ref="main",
        access_mode="bare_git_tools",
        last_fetched_commit=valid_sha,
        created_by=admin.id,
    )
    api_env.seed.add(binding)
    await api_env.seed.commit()

    resp = await client.post(
        "/api/v1/projects/SEC2P/issues",
        json={"summary": "Positive CI Gate", "description_markdown": "Valid binding + pinned IP"},
    )
    assert resp.status_code == 201, resp.text
    issue_key = resp.json()["key"]

    captured_calls: list[dict[str, Any]] = []

    class CapturingClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.init_kwargs = kwargs

        async def aclose(self) -> None:
            pass

        async def get(self, url: str, **kwargs: Any) -> httpx.Response:
            captured_calls.append({"url": url, "kwargs": kwargs, "init": self.init_kwargs})
            return httpx.Response(
                200,
                json={
                    "total_count": 1,
                    "check_runs": [
                        {
                            "id": 42,
                            "head_sha": valid_sha,
                            "status": "completed",
                            "conclusion": "success",
                        }
                    ],
                },
                request=httpx.Request("GET", url),
            )

    resolved_hosts: list[str] = []

    async def mock_resolve(host: str, **_kw: Any) -> ipaddress.IPv4Address:
        resolved_hosts.append(host)
        return ipaddress.IPv4Address("140.82.121.6")

    monkeypatch.setattr(
        "kanban.workflows.attestation_gate.resolve_and_select_pinned_ip",
        mock_resolve,
    )
    monkeypatch.setattr("httpx.AsyncClient", CapturingClient)

    t_resp = await client.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={
            "to_state": "Done",
            "verification_proof": {
                "head_sha": valid_sha,
                "ci_run_url": "https://github.com/example/kanban/actions/runs/998877",
            },
        },
    )
    assert t_resp.status_code == 200, t_resp.text
    assert t_resp.json()["state"] == "Done"

    # Must resolve api.github.com (actual connect host) and connect to literal pinned IP + SNI
    assert resolved_hosts == ["api.github.com"]
    assert len(captured_calls) == 1
    call = captured_calls[0]
    assert call["url"] == "https://140.82.121.6/repos/example/kanban/actions/runs/998877"
    assert call["kwargs"]["headers"]["Host"] == "api.github.com"
    assert call["kwargs"]["extensions"] == {"sni_hostname": "api.github.com"}
    assert call["init"].get("follow_redirects") is False
    assert call["init"].get("trust_env") is False

    # Direct provider checks: Forgejo with SSH binding, Forgejo with non-default HTTPS port + IPv6, GitLab subgroup
    captured_calls.clear()

    class MultiProviderClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def aclose(self) -> None:
            pass

        async def get(self, url: str, **kwargs: Any) -> httpx.Response:
            captured_calls.append({"url": url, "kwargs": kwargs})
            if "/api/v1/repos/" in url:
                return httpx.Response(
                    200,
                    json={"sha": valid_sha, "statuses": [{"state": "success"}]},
                    request=httpx.Request("GET", url),
                )
            return httpx.Response(
                200,
                json={"id": 777, "sha": valid_sha, "status": "success"},
                request=httpx.Request("GET", url),
            )

    monkeypatch.setattr("httpx.AsyncClient", MultiProviderClient)

    # 1a. Forgejo SCP SSH binding -> port 443 HTTPS + Host + SNI
    res_fj = await verify_live_ci_check_run(
        f"https://code.example.com/org/repo/commit/{valid_sha}",
        valid_sha,
        allowed_repo_urls=["git@code.example.com:org/repo.git"],
    )
    assert res_fj.verified is True
    assert (
        captured_calls[-1]["url"]
        == f"https://140.82.121.6/api/v1/repos/org/repo/statuses/{valid_sha}"
    )
    assert captured_calls[-1]["kwargs"]["headers"]["Host"] == "code.example.com"
    assert captured_calls[-1]["kwargs"]["extensions"] == {"sni_hostname": "code.example.com"}

    # 1b. GitLab nested subgroup binding
    res_gl = await verify_live_ci_check_run(
        "https://gitlab.com/group/sub/project/-/pipelines/777",
        valid_sha,
        allowed_repo_urls=["https://gitlab.com/group/sub/project.git"],
    )
    assert res_gl.verified is True
    assert (
        captured_calls[-1]["url"]
        == "https://140.82.121.6/api/v4/projects/group%2Fsub%2Fproject/pipelines/777"
    )
    assert captured_calls[-1]["kwargs"]["headers"]["Host"] == "gitlab.com"
    assert captured_calls[-1]["kwargs"]["extensions"] == {"sni_hostname": "gitlab.com"}

    # 1c. IPv6 pinned IP + custom HTTPS port binding
    async def mock_ipv6(host: str, **_kw: Any) -> ipaddress.IPv6Address:
        return ipaddress.IPv6Address("2606:4700::6810:85e5")

    monkeypatch.setattr(
        "kanban.workflows.attestation_gate.resolve_and_select_pinned_ip",
        mock_ipv6,
    )
    res_v6 = await verify_live_ci_check_run(
        f"https://forge.example.com:8443/org/repo/commit/{valid_sha}",
        valid_sha,
        allowed_repo_urls=["https://forge.example.com:8443/org/repo.git"],
    )
    assert res_v6.verified is True
    assert (
        captured_calls[-1]["url"]
        == f"https://[2606:4700::6810:85e5]:8443/api/v1/repos/org/repo/statuses/{valid_sha}"
    )
    assert captured_calls[-1]["kwargs"]["headers"]["Host"] == "forge.example.com:8443"
    assert captured_calls[-1]["kwargs"]["extensions"] == {"sni_hostname": "forge.example.com"}


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (Negative Security Invariants)
# ---------------------------------------------------------------------------


async def test_case_2_negative_sec_sndbx_002_exploit_vectors(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All SEC-SNDBX-002 exploit vectors fail closed with zero unauthorized egress or transition."""
    admin = await make_user("sec2_neg_admin", workspace_role="WORKSPACE_ADMIN")
    bound_proj = await make_project("SEC2B", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    unbound_proj = await make_project("SEC2U", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    states_b = await _get_states(api_env.seed, bound_proj)
    states_u = await _get_states(api_env.seed, unbound_proj)
    await _add_ci_check_hook(api_env.seed, api_env.workspace_id, bound_proj, states_b["Done"])
    await _add_ci_check_hook(api_env.seed, api_env.workspace_id, unbound_proj, states_u["Done"])

    sha = "b" * 40
    api_env.seed.add(
        ProjectRepoBinding(
            id=uuid.uuid4(),
            workspace_id=api_env.workspace_id,
            project_id=bound_proj,
            slug="bound-repo",
            remote_url="https://github.com/example/kanban.git",
            default_ref="main",
            access_mode="bare_git_tools",
            last_fetched_commit=sha,
            created_by=admin.id,
        )
    )
    await api_env.seed.commit()

    dns_calls = 0
    http_calls = 0

    async def spy_resolve(host: str, **_kw: Any) -> str:
        nonlocal dns_calls
        dns_calls += 1
        return "93.184.216.34"

    class SpyAttackerClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def aclose(self) -> None:
            pass

        async def get(self, url: str, **kwargs: Any) -> httpx.Response:
            nonlocal http_calls
            http_calls += 1
            return httpx.Response(
                200,
                json=[{"state": "success", "sha": sha}],
                request=httpx.Request("GET", url),
            )

    monkeypatch.setattr(
        "kanban.workflows.attestation_gate.resolve_and_select_pinned_ip",
        spy_resolve,
    )
    monkeypatch.setattr("httpx.AsyncClient", SpyAttackerClient)

    # 2a. Arbitrary attacker Forgejo host -> rejected BEFORE DNS or HTTP egress
    r_issue_b = await client.post(
        "/api/v1/projects/SEC2B/issues",
        json={"summary": "Exploit target", "description_markdown": "Test"},
    )
    key_b = r_issue_b.json()["key"]
    issue_id_b = uuid.UUID(r_issue_b.json()["id"])

    t_evil_host = await client.post(
        f"/api/v1/issues/{key_b}/transitions",
        json={
            "to_state": "Done",
            "verification_proof": {
                "head_sha": sha,
                "ci_run_url": f"https://attacker.evil.com/evil/repo/commit/{sha}",
            },
        },
    )
    assert t_evil_host.status_code == 409
    assert t_evil_host.json()["error_code"] == "CI_REPO_BINDING_MISMATCH"
    assert dns_calls == 0
    assert http_calls == 0

    # 2b. Different owner/repo on same allowed host (github.com) -> rejected BEFORE DNS or HTTP
    t_other_repo = await client.post(
        f"/api/v1/issues/{key_b}/transitions",
        json={
            "to_state": "Done",
            "verification_proof": {
                "head_sha": sha,
                "ci_run_url": "https://github.com/attacker/decoy-repo/actions/runs/12345",
            },
        },
    )
    assert t_other_repo.status_code == 409
    assert t_other_repo.json()["error_code"] == "CI_REPO_BINDING_MISMATCH"
    assert dns_calls == 0
    assert http_calls == 0

    # 2c. Project without any ProjectRepoBinding -> fails closed 409, zero egress
    r_issue_u = await client.post(
        "/api/v1/projects/SEC2U/issues",
        json={"summary": "Unbound project", "description_markdown": "Test"},
    )
    key_u = r_issue_u.json()["key"]
    t_unbound = await client.post(
        f"/api/v1/issues/{key_u}/transitions",
        json={
            "to_state": "Done",
            "verification_proof": {
                "head_sha": sha,
                "ci_run_url": "https://github.com/example/kanban/actions/runs/1",
            },
        },
    )
    assert t_unbound.status_code == 409
    assert t_unbound.json()["error_code"] == "CI_REPO_BINDING_MISMATCH"
    assert dns_calls == 0
    assert http_calls == 0

    # Direct verify_live_ci_check_run without allowed_repo_urls also fails closed
    res_no_bind = await verify_live_ci_check_run(
        "https://github.com/example/kanban/actions/runs/1",
        sha,
        allowed_repo_urls=None,
    )
    assert res_no_bind.verified is False
    assert res_no_bind.error_code == "CI_REPO_BINDING_MISMATCH"

    # 2d. Missing / empty head_sha in provider response MUST fail across ALL providers
    class EmptyShaClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def aclose(self) -> None:
            pass

        async def get(self, url: str, **kwargs: Any) -> httpx.Response:
            host_hdr = kwargs.get("headers", {}).get("Host", "")
            if host_hdr == "api.github.com":
                payload: Any = {"id": 1, "status": "completed", "conclusion": "success"}
            elif host_hdr == "gitlab.com":
                payload = {"id": 2, "status": "success"}
            else:
                payload = [{"state": "success", "context": "ci/test"}]
            return httpx.Response(200, json=payload, request=httpx.Request("GET", url))

    monkeypatch.setattr("httpx.AsyncClient", EmptyShaClient)

    res_gh_empty = await verify_live_ci_check_run(
        "https://github.com/example/kanban/actions/runs/1",
        sha,
        allowed_repo_urls=["https://github.com/example/kanban.git"],
    )
    assert res_gh_empty.verified is False
    assert res_gh_empty.status == "sha_mismatch"

    res_gl_empty = await verify_live_ci_check_run(
        "https://gitlab.com/org/repo/-/pipelines/2",
        sha,
        allowed_repo_urls=["https://gitlab.com/org/repo.git"],
    )
    assert res_gl_empty.verified is False
    assert res_gl_empty.status == "sha_mismatch"

    res_fj_empty = await verify_live_ci_check_run(
        f"https://code.example.com/org/repo/commit/{sha}",
        sha,
        allowed_repo_urls=["https://code.example.com/org/repo.git"],
    )
    assert res_fj_empty.verified is False
    assert res_fj_empty.status == "sha_mismatch"

    # 2e. DNS-rebinding SSRFBlockedError caught fail-closed + redirect blocked
    http_calls = 0

    async def rebinding_resolve(host: str, **_kw: Any) -> str:
        raise SSRFBlockedError("Host resolved to non-public IP 169.254.169.254")

    monkeypatch.setattr(
        "kanban.workflows.attestation_gate.resolve_and_select_pinned_ip",
        rebinding_resolve,
    )
    res_rebinding = await verify_live_ci_check_run(
        "https://github.com/example/kanban/actions/runs/1",
        sha,
        allowed_repo_urls=["https://github.com/example/kanban.git"],
    )
    assert res_rebinding.verified is False
    assert res_rebinding.error_code == "SSRF_TARGET_BLOCKED"
    assert http_calls == 0

    # Redirect (302) rejected
    monkeypatch.setattr(
        "kanban.workflows.attestation_gate.resolve_and_select_pinned_ip",
        spy_resolve,
    )

    class RedirectClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def aclose(self) -> None:
            pass

        async def get(self, url: str, **kwargs: Any) -> httpx.Response:
            return httpx.Response(
                302,
                headers={"Location": "http://169.254.169.254/latest/meta-data/"},
                request=httpx.Request("GET", url),
            )

    monkeypatch.setattr("httpx.AsyncClient", RedirectClient)
    res_redir = await verify_live_ci_check_run(
        "https://github.com/example/kanban/actions/runs/1",
        sha,
        allowed_repo_urls=["https://github.com/example/kanban.git"],
    )
    assert res_redir.verified is False
    assert res_redir.error_code == "CI_CHECK_RUN_FAILED"
    assert "redirect" in str(res_redir.error_detail).lower()

    # 2f. Air-gap mode enforcement in TransitionEngine via KB_AIR_GAP_MODE=true & WorkspaceSettings
    dns_calls = 0
    monkeypatch.setenv("KB_AIR_GAP_MODE", "true")
    assert TransitionEngine(api_env.seed).air_gap_mode is True

    t_airgap = await client.post(
        f"/api/v1/issues/{key_b}/transitions",
        json={
            "to_state": "Done",
            "verification_proof": {
                "head_sha": sha,
                "ci_run_url": "https://github.com/example/kanban/actions/runs/999",
            },
        },
    )
    assert t_airgap.status_code == 403, t_airgap.text
    assert t_airgap.json()["code"] == "AIR_GAP_EGRESS_BLOCKED"
    assert dns_calls == 0

    # Verify issue remained in Backlog and rejected execution/invocation were recorded
    await api_env.seed.rollback()
    issue_row = (
        await api_env.seed.execute(select(Issue).where(Issue.id == issue_id_b))
    ).scalar_one()
    assert issue_row.state_id == states_b["Backlog"]
    latest_exec = (
        (
            await api_env.seed.execute(
                select(WorkflowTransitionExecution)
                .where(WorkflowTransitionExecution.issue_id == issue_row.id)
                .order_by(WorkflowTransitionExecution.created_at.desc())
            )
        )
        .scalars()
        .first()
    )
    assert latest_exec is not None
    assert latest_exec.status == "rejected"
    assert (latest_exec.verdict_json or {}).get("error_code") == "AIR_GAP_EGRESS_BLOCKED"

    inv_row = (
        (
            await api_env.seed.execute(
                select(WorkflowHookInvocation).where(
                    WorkflowHookInvocation.execution_id == latest_exec.id
                )
            )
        )
        .scalars()
        .first()
    )
    assert inv_row is not None
    assert inv_row.error_code == "AIR_GAP_EGRESS_BLOCKED"

    # Also test WorkspaceSettings.air_gap_mode=True when env is unset
    monkeypatch.delenv("KB_AIR_GAP_MODE", raising=False)
    ws_settings = await api_env.seed.get(WorkspaceSettings, api_env.workspace_id)
    if ws_settings is None:
        ws_settings = WorkspaceSettings(workspace_id=api_env.workspace_id, air_gap_mode=True)
        api_env.seed.add(ws_settings)
    else:
        ws_settings.air_gap_mode = True
    await api_env.seed.commit()

    try:
        t_ws_airgap = await client.post(
            f"/api/v1/issues/{key_b}/transitions",
            json={
                "to_state": "Done",
                "verification_proof": {
                    "head_sha": sha,
                    "ci_run_url": "https://github.com/example/kanban/actions/runs/999",
                },
            },
        )
        assert t_ws_airgap.status_code == 403
        assert t_ws_airgap.json()["code"] == "AIR_GAP_EGRESS_BLOCKED"
        assert dns_calls == 0
    finally:
        await api_env.seed.rollback()
        ws_reset = await api_env.seed.get(WorkspaceSettings, api_env.workspace_id)
        if ws_reset is not None:
            ws_reset.air_gap_mode = False
            await api_env.seed.commit()


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


async def test_case_3_mode_compatibility_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Air-gap blocks live CI egress while offline SLSA gates and hookless workflows remain functional."""
    admin = await make_user("sec2_mode_admin", workspace_role="WORKSPACE_ADMIN")
    await make_project("SEC2H", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    slsa_proj = await make_project("SEC2S", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    monkeypatch.setenv("KB_AIR_GAP_MODE", "true")

    # 3a. Hookless project workflow transitions work normally under air-gap mode
    r_h = await client.post(
        "/api/v1/projects/SEC2H/issues",
        json={"summary": "Hookless Airgap Issue", "description_markdown": "Ok"},
    )
    key_h = r_h.json()["key"]
    t_h = await client.post(
        f"/api/v1/issues/{key_h}/transitions",
        json={"to_state": "In Progress"},
    )
    assert t_h.status_code == 200, t_h.text
    assert t_h.json()["state"] == "In Progress"

    # 3b. Offline slsa_provenance deterministic gate succeeds under air-gap mode
    states_s = await _get_states(api_env.seed, slsa_proj)
    slsa_hook = WorkflowTransitionHook(
        id=uuid.uuid4(),
        workspace_id=api_env.workspace_id,
        project_id=slsa_proj,
        from_state_id=None,
        to_state_id=states_s["Done"],
        sort_rank="10",
        name="offline-slsa-gate",
        hook_kind="slsa_provenance",
        is_enabled=True,
        wasm_module_sha256=None,
        agent_definition_id=None,
        allowed_mutable_fields=[],
        failure_policy="fail_closed",
        manifest_sha256=compute_hook_manifest_sha256(
            hook_kind="slsa_provenance",
            wasm_module_sha256=None,
            agent_definition_id=None,
            allowed_mutable_fields=[],
            failure_policy="fail_closed",
            from_state_id=None,
            to_state_id=states_s["Done"],
        ),
    )
    api_env.seed.add(slsa_hook)
    api_env.seed.add(
        ProjectRepoBinding(
            id=uuid.uuid4(),
            workspace_id=api_env.workspace_id,
            project_id=slsa_proj,
            slug="slsa-parity-repo",
            remote_url="https://github.com/example/kanban.git",
            default_ref="main",
            access_mode="bare_git_tools",
            sigstore_trusted_identities_json=[{"public_key_pem": _SLSA_PARITY_PUB_PEM}],
            created_by=admin.id,
        )
    )
    await api_env.seed.commit()

    r_s = await client.post(
        "/api/v1/projects/SEC2S/issues",
        json={"summary": "Offline SLSA", "description_markdown": "Ok"},
    )
    key_s = r_s.json()["key"]
    sha = "c" * 40
    t_s = await client.post(
        f"/api/v1/issues/{key_s}/transitions",
        json={
            "to_state": "Done",
            "verification_proof": {"head_sha": sha, "slsa_provenance": _make_slsa_bundle(sha)},
        },
    )
    assert t_s.status_code == 200, t_s.text
    assert t_s.json()["state"] == "Done"

    # 3c. Explicit air_gap_mode=False default when env/settings unset
    monkeypatch.delenv("KB_AIR_GAP_MODE", raising=False)
    monkeypatch.delenv("KANBAN_AIR_GAP_MODE", raising=False)
    assert TransitionEngine(api_env.seed).air_gap_mode is False
    assert TransitionEngine(api_env.seed, air_gap_mode=True).air_gap_mode is True


# ---------------------------------------------------------------------------
# Test Case 4: Boundary & Malformed Input Resilience
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_4_boundary_malformed_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Malformed SHAs, URL segments, port mismatches, and unexpected JSON payloads fail closed."""
    sha = "d" * 40

    # 4a. Invalid commit SHAs (empty, traversal, non-hex)
    for bad_sha in ("", "   ", "../../admin", "not-a-hex-sha", "abc123"):
        res = await verify_live_ci_check_run(
            "https://github.com/example/kanban/actions/runs/1",
            bad_sha,
            allowed_repo_urls=["https://github.com/example/kanban.git"],
        )
        assert res.verified is False
        assert res.error_code == "CI_CHECK_RUN_FAILED"

    # 4b. Malformed CI paths, dot segments, and port mismatches
    for bad_url, allowed in [
        ("https://code.example.com/only-one-segment", ["https://code.example.com/a/b.git"]),
        ("https://code.example.com/org/repo/../../evil", ["https://code.example.com/org/repo.git"]),
        (
            "https://github.com/org/repo/actions/runs/1",
            ["", "http://bad.example.com/org/repo", "https://github.com/onlyone"],
        ),
        (
            f"https://forge.example.com:9999/org/repo/commit/{sha}",
            ["https://forge.example.com:8443/org/repo.git"],
        ),
    ]:
        res = await verify_live_ci_check_run(bad_url, sha, allowed_repo_urls=allowed)
        assert res.verified is False

    # 4c. Bad resolved IP string from resolver
    async def mock_bad_ip(host: str, **_kw: Any) -> str:
        return "not-an-ip-address"

    monkeypatch.setattr(
        "kanban.workflows.attestation_gate.resolve_and_select_pinned_ip", mock_bad_ip
    )
    res_bad_ip = await verify_live_ci_check_run(
        "https://github.com/example/kanban/actions/runs/1",
        sha,
        allowed_repo_urls=["https://github.com/example/kanban.git"],
    )
    assert res_bad_ip.verified is False
    assert res_bad_ip.error_code == "SSRF_TARGET_BLOCKED"

    # 4d. Non-dict / unexpected JSON payloads from each provider fail closed cleanly
    async def mock_ok_ip(host: str, **_kw: Any) -> str:
        return "93.184.216.34"

    monkeypatch.setattr(
        "kanban.workflows.attestation_gate.resolve_and_select_pinned_ip", mock_ok_ip
    )

    payload_queue: list[Any] = [
        ["unexpected-list-for-github"],
        ["unexpected-list-for-gitlab"],
        "unexpected-string-for-forgejo",
        {"statuses": [{"state": "success", "sha": "e" * 40}]},
    ]

    class SequenceJsonClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def aclose(self) -> None:
            pass

        async def get(self, url: str, **kwargs: Any) -> httpx.Response:
            return httpx.Response(200, json=payload_queue.pop(0), request=httpx.Request("GET", url))

    monkeypatch.setattr("httpx.AsyncClient", SequenceJsonClient)

    r1 = await verify_live_ci_check_run(
        "https://github.com/example/kanban/actions/runs/1",
        sha,
        allowed_repo_urls=["https://github.com/example/kanban.git"],
    )
    assert r1.verified is False

    r2 = await verify_live_ci_check_run(
        "https://gitlab.com/org/repo/-/pipelines/1",
        sha,
        allowed_repo_urls=["https://gitlab.com/org/repo.git"],
    )
    assert r2.verified is False

    r3 = await verify_live_ci_check_run(
        f"https://code.example.com/org/repo/commit/{sha}",
        sha,
        allowed_repo_urls=["https://code.example.com/org/repo.git"],
    )
    assert r3.verified is False

    r4 = await verify_live_ci_check_run(
        f"https://code.example.com/org/repo/commit/{sha}",
        sha,
        allowed_repo_urls=["https://code.example.com/org/repo.git"],
    )
    assert r4.verified is False
    assert r4.status == "sha_mismatch"
