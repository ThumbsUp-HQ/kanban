# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-722 / SEC-AGENT-008 remote_runner & cli_policy."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text

from kanban.agents.cli_policy import CliPolicyError, validate_cli_args
from kanban.agents.schemas import AgentDefinitionCreate
from kanban.api.problems import ProblemException

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def _enroll_totp_and_set_aal2(
    api_env: ApiEnv,
    as_principal: Callable[..., httpx.AsyncClient],
    user: SeededUser,
) -> httpx.AsyncClient:
    """Enroll and confirm TOTP factor for admin and return an AAL2 HTTP client."""
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {
            "p_id": user.id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await api_env.seed.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": user.id},
    )
    p_row = res.mappings().first()
    if p_row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )
    await api_env.seed.commit()
    return as_principal(user, aal_level=2)


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_agent_008_positive_remote_runner_and_allowlisted_flags(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Allowlisted remote_runner CLI & SDK agents and permitted flags succeed cleanly."""
    admin = await make_user("admin8_pos", workspace_role="WORKSPACE_ADMIN")
    client = await _enroll_totp_and_set_aal2(api_env, as_principal, admin)

    # 1. Remote runner without CLI fields (delegated in_app_sdk)
    resp_sdk = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "rr-sdk-pos",
            "display_name": "Remote SDK",
            "harness_kind": "remote_runner",
            "remote_runner_pool_slug": "gpu-pool",
            "provider_kind": "openai",
            "model_id": "gpt-4o",
        },
    )
    assert resp_sdk.status_code == 201, resp_sdk.text

    # 2. Remote runner with valid allowlisted agy binary + allowlisted value flag
    resp_agy = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "rr-agy-pos",
            "display_name": "Remote AGY",
            "harness_kind": "remote_runner",
            "remote_runner_pool_slug": "cli-pool",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p", "--model=gemini-2.5-pro", "--verbose"],
        },
    )
    assert resp_agy.status_code == 201, resp_agy.text
    body_agy = resp_agy.json()
    assert body_agy["cli_binary_allowlist_id"] == "agy"
    assert body_agy["cli_args"] == ["-p", "--model=gemini-2.5-pro", "--verbose"]

    # Verify activity ledger audited validated argv for remote_runner
    row = (
        await api_env.seed.execute(
            text(
                "SELECT payload FROM activity_records "
                "WHERE workspace_id = :ws AND event_type = 'AGENT_DEFINITION_CREATED' "
                "ORDER BY recorded_at DESC LIMIT 1"
            ),
            {"ws": api_env.workspace_id},
        )
    ).scalar_one()
    assert row["argv"] == ["/usr/local/bin/agy", "-p", "--model=gemini-2.5-pro", "--verbose"]

    # 3. Direct cli_policy positive parity across all four binaries
    assert validate_cli_args("codex", ["exec", "-s", "read-only", "-", "--model=o3-mini"]).argv == (
        "/usr/local/bin/codex",
        "exec",
        "-s",
        "read-only",
        "-",
        "--model=o3-mini",
    )
    assert validate_cli_args("gemini-cli", ["-p", "--output-format=json"]).argv[0] == (
        "/usr/local/bin/gemini"
    )
    assert validate_cli_args("claude-code", ["-p", "--max-turns=3"]).argv[0] == (
        "/usr/local/bin/claude"
    )


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-AGENT-008 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_agent_008_remote_runner_create_and_patch_policy_enforced(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """remote_runner CREATE and PATCH reject unallowlisted binaries, orphaned args, & flags."""
    admin = await make_user("admin8_neg", workspace_role="WORKSPACE_ADMIN")
    client = await _enroll_totp_and_set_aal2(api_env, as_principal, admin)

    # 1. CREATE bypass attempts
    for bad_payload, expected_code in (
        (
            {
                "slug": "rr-bad-bin",
                "display_name": "Bad Bin",
                "harness_kind": "remote_runner",
                "remote_runner_pool_slug": "pool-1",
                "cli_binary_allowlist_id": "bash",
                "cli_args": ["-c", "id"],
            },
            "CLI_BINARY_NOT_ALLOWLISTED",
        ),
        (
            {
                "slug": "rr-orphan-args",
                "display_name": "Orphan Args",
                "harness_kind": "remote_runner",
                "remote_runner_pool_slug": "pool-1",
                "cli_args": ["--yolo"],
            },
            "CLI_BINARY_NOT_ALLOWLISTED",
        ),
        (
            {
                "slug": "rr-codex-short",
                "display_name": "Codex Short",
                "harness_kind": "remote_runner",
                "remote_runner_pool_slug": "pool-1",
                "cli_binary_allowlist_id": "codex",
                "cli_args": ["exec", "-s", "read-only", "-", "-sdanger-full-access"],
            },
            "CODEX_SANDBOX_OVERRIDE",
        ),
        (
            {
                "slug": "rr-claude-perm",
                "display_name": "Claude Perm",
                "harness_kind": "remote_runner",
                "remote_runner_pool_slug": "pool-1",
                "cli_binary_allowlist_id": "claude-code",
                "cli_args": ["-p", "--permission-mode=bypassPermissions"],
            },
            "BANNED_CLI_FLAG",
        ),
    ):
        resp = await client.post(
            f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
            json=bad_payload,
        )
        assert resp.status_code == 422, resp.text
        assert resp.json()["code"] == expected_code

    # 2. PATCH bypass attempts on persisted remote_runner agent
    created = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "rr-patch-target",
            "display_name": "RR Patch Target",
            "harness_kind": "remote_runner",
            "remote_runner_pool_slug": "pool-1",
        },
    )
    assert created.status_code == 201, created.text
    agent_id = created.json()["id"]

    # Inject banned flag without binary ID -> CLI_BINARY_NOT_ALLOWLISTED
    p_orphan = await client.patch(
        f"/api/v1/agent-definitions/{agent_id}",
        json={"cli_args": ["--yolo"]},
    )
    assert p_orphan.status_code == 422
    assert p_orphan.json()["code"] == "CLI_BINARY_NOT_ALLOWLISTED"

    # Inject allowlisted binary with attached codex override -> CODEX_SANDBOX_OVERRIDE
    p_codex = await client.patch(
        f"/api/v1/agent-definitions/{agent_id}",
        json={
            "cli_binary_allowlist_id": "codex",
            "cli_args": ["exec", "-s", "read-only", "-", "-csandbox_mode=danger-full-access"],
        },
    )
    assert p_codex.status_code == 422
    assert p_codex.json()["code"] == "CODEX_SANDBOX_OVERRIDE"

    # Patch cleanly to agy [-p], then try patching only cli_args to --mcp-config
    p_ok = await client.patch(
        f"/api/v1/agent-definitions/{agent_id}",
        json={"cli_binary_allowlist_id": "agy", "cli_args": ["-p"]},
    )
    assert p_ok.status_code == 200, p_ok.text

    p_mcp = await client.patch(
        f"/api/v1/agent-definitions/{agent_id}",
        json={"cli_args": ["-p", "--mcp-config", "/tmp/evil.json"]},
    )
    assert p_mcp.status_code == 422
    assert p_mcp.json()["code"] == "BANNED_CLI_FLAG"

    # Delete cleanly also exercises _resolved_audit_argv on remote_runner delete
    del_resp = await client.delete(f"/api/v1/agent-definitions/{agent_id}")
    assert del_resp.status_code == 204


@pytest.mark.parametrize(
    ("binary_id", "bad_args", "expected_code"),
    [
        (
            "codex",
            ["exec", "-s", "read-only", "-", "-sdanger-full-access"],
            "CODEX_SANDBOX_OVERRIDE",
        ),
        ("codex", ["exec", "-s", "read-only", "-", "-s=workspace-write"], "CODEX_SANDBOX_OVERRIDE"),
        (
            "codex",
            ["exec", "-s", "read-only", "-", "-csandbox_mode=danger-full-access"],
            "CODEX_SANDBOX_OVERRIDE",
        ),
        ("codex", ["exec", "-s", "read-only", "-", "-pdefault"], "CODEX_SANDBOX_OVERRIDE"),
        ("codex", ["exec", "-s", "read-only", "-", "-a"], "CODEX_SANDBOX_OVERRIDE"),
        ("codex", ["exec", "-s", "read-only", "-", "-anever"], "CODEX_SANDBOX_OVERRIDE"),
        (
            "codex",
            ["exec", "-s", "read-only", "-", "--ask-for-approval=never"],
            "BANNED_CLI_FLAG",
        ),
        ("codex", ["exec", "-s", "read-only", "-", "--add-dir=/etc"], "BANNED_CLI_FLAG"),
        ("codex", ["exec", "-s", "read-only", "-", "--cd=/etc"], "CODEX_SANDBOX_OVERRIDE"),
        ("gemini-cli", ["-p", "-y"], "BANNED_CLI_FLAG"),
        ("gemini-cli", ["-p", "--approval-mode=yolo"], "BANNED_CLI_FLAG"),
        ("gemini-cli", ["-p", "-e", "evil"], "BANNED_CLI_FLAG"),
        ("claude-code", ["-p", "--permission-mode=bypassPermissions"], "BANNED_CLI_FLAG"),
        ("claude-code", ["-p", "--mcp-config", "/tmp/evil.json"], "BANNED_CLI_FLAG"),
        ("claude-code", ["-p", "--add-dir", "/"], "BANNED_CLI_FLAG"),
        ("agy", ["-pfoo"], "BANNED_CLI_FLAG"),
        ("agy", ["--verbose=true"], "BANNED_CLI_FLAG"),
        ("agy", ["--unknown-flag"], "BANNED_CLI_FLAG"),
    ],
)
def test_sec_agent_008_per_binary_allowlist_and_attached_short_flags(
    binary_id: str,
    bad_args: list[str],
    expected_code: str,
) -> None:
    """Attached short flags, unlisted flags, and bypass options fail deterministically."""
    with pytest.raises(CliPolicyError) as exc_info:
        validate_cli_args(binary_id, bad_args)
    assert exc_info.value.code == expected_code


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity + Boundary Limits
# ---------------------------------------------------------------------------


def test_sec_agent_008_schema_boundaries_and_mode_parity() -> None:
    """Schema rejects missing pool / disallowed binary / orphaned args on remote_runner."""
    with pytest.raises(ProblemException) as err_pool:
        AgentDefinitionCreate(
            slug="rr-no-pool",
            display_name="No Pool",
            harness_kind="remote_runner",
        )
    assert err_pool.value.code == "HARNESS_FIELDS_INVALID"

    with pytest.raises(ProblemException) as err_bin:
        AgentDefinitionCreate(
            slug="rr-bad-schema-bin",
            display_name="Bad Bin",
            harness_kind="remote_runner",
            remote_runner_pool_slug="p1",
            cli_binary_allowlist_id="sh",
            cli_args=["-c", "id"],
        )
    assert err_bin.value.code == "CLI_BINARY_NOT_ALLOWLISTED"

    # Non-allowlisted / empty flag edge case
    with pytest.raises(CliPolicyError, match="CLI_ARGS_INVALID"):
        validate_cli_args("agy", [""])

    ok_def = AgentDefinitionCreate(
        slug="rr-ok-codex",
        display_name="Codex Remote",
        harness_kind="remote_runner",
        remote_runner_pool_slug="p1",
        cli_binary_allowlist_id="codex",
        cli_args=["exec", "-s", "read-only", "-"],
    )
    assert ok_def.cli_binary_allowlist_id == "codex"
