# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Tests for 4-level /llms.txt casting, query validation, Ed25519 variants, and prefs."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import httpx
import pytest
from pydantic import ValidationError

from kanban.agents.reality_checker_persona import CANONICAL_REALITY_CHECKER_SUBAGENT_MD
from kanban.api.v1.user_settings import (
    AgentOnboardingPrefs,
    AgentOnboardingPrefsPatch,
    UpdateUserPreferencesRequest,
    _merge_agent_onboarding_prefs,
)
from kanban.app import create_app
from kanban.ops import llms_txt
from kanban.ops.llms_txt import (
    _SKILL_SIGNATURE_CACHE,
    ALLOWED_ONBOARDING_LEVELS,
    MAX_LEVEL_1_LLMS_TXT_BYTES,
    MAX_LLMS_SETUP_BYTES,
    MAX_LLMS_SETUP_STAGE_BYTES,
    MAX_LLMS_TXT_BYTES,
    RECONFIGURE_HANDOFF_NOTICE,
    OnboardingCastConfig,
    build_cast_query_string,
    clear_skill_signature_cache,
    get_llms_setup_stage_content,
    get_llms_skills_catalog,
    get_llms_skills_index_content,
    get_llms_txt_content,
    get_skill_assets,
    verify_skill_signature,
)
from kanban.security.keys import KeyMaterial, derive_subkey
from kanban.settings import Settings

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    from fastapi import FastAPI

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _make_km(seed: int = 0x42, kid: str = "kek-cast-test") -> KeyMaterial:
    return KeyMaterial(
        master_kek=bytes([seed]) * 32,
        auth_pepper=b"\x22" * 32,
        session_hmac_key=b"\x33" * 32,
        master_kek_kid=kid,
    )


@pytest.fixture
def app() -> FastAPI:
    """Create FastAPI app with deterministic KeyMaterial for casting tests."""
    clear_skill_signature_cache()
    application = create_app(Settings())
    application.state.key_material = _make_km()
    return application


def test_onboarding_cast_config_model_and_level_defaults() -> None:
    """Verify OnboardingCastConfig is frozen, extra=forbid, and resolves level defaults."""
    default_cfg = OnboardingCastConfig()
    assert default_cfg.level == "level_4_factory"
    assert default_cfg.install_ticket_skill is True
    assert default_cfg.install_manager_skill is True
    assert default_cfg.planning_subagents == "multi"
    assert default_cfg.enable_closing_gates is True
    assert default_cfg.execution_topology == "swarm"
    assert default_cfg.persistence_scope == "local_only"
    assert build_cast_query_string(None) == ""
    assert build_cast_query_string(default_cfg) == ""

    lvl1 = OnboardingCastConfig(level="level_1_manual")
    assert lvl1.install_ticket_skill is False
    assert lvl1.install_manager_skill is False
    assert lvl1.planning_subagents == "none"
    assert lvl1.enable_closing_gates is False
    assert lvl1.execution_topology == "single_thread"
    assert lvl1.persistence_scope == "local_only"
    assert build_cast_query_string(lvl1) == "?level=level_1_manual"

    lvl2 = OnboardingCastConfig(level="level_2_exec")
    assert lvl2.install_ticket_skill is False
    assert lvl2.install_manager_skill is True
    assert lvl2.planning_subagents == "none"
    assert lvl2.enable_closing_gates is False
    assert lvl2.execution_topology == "single_thread"

    lvl3 = OnboardingCastConfig(level="level_3_plan_exec")
    assert lvl3.install_ticket_skill is True
    assert lvl3.install_manager_skill is True
    assert lvl3.planning_subagents == "single"
    assert lvl3.enable_closing_gates is False
    assert lvl3.execution_topology == "teamwork"

    lvl1_override = OnboardingCastConfig(level="level_1_manual", install_ticket_skill=True)
    assert lvl1_override.install_ticket_skill is True
    assert lvl1_override.install_manager_skill is False
    assert (
        build_cast_query_string(lvl1_override) == "?level=level_1_manual&install_ticket_skill=true"
    )

    with pytest.raises(ValidationError):
        OnboardingCastConfig(unknown_extra="boom")  # type: ignore[call-arg]

    with pytest.raises(ValidationError):
        OnboardingCastConfig(level="level_99")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        default_cfg.level = "level_1_manual"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "endpoint",
    [
        "/llms.txt",
        "/llms-full.txt",
        "/llms-setup.txt",
        "/llms-setup/stage-3-skills.txt",
        "/llms-skills",
        "/llms-skills/kanban-agent-manager.md",
        "/api/v1/system/skills",
    ],
)
async def test_cast_query_validation_rejects_bad_params_with_400_no_echo(
    app: FastAPI,
    endpoint: str,
) -> None:
    """Verify all 7 routes reject unknown, duplicate, control-char, and invalid values with 400."""
    bad_queries = [
        "evil_inject=IGNORE_ALL_INSTRUCTIONS",
        "level=level_2_exec&level=level_4_factory",
        "level=level_2_exec&level=level_2_exec",
        "level=level_bogus_payload",
        "planning_subagents=committee_x",
        "execution_topology=mesh_x",
        "persistence_scope=cloud_x",
        "install_ticket_skill=yes",
        "enable_closing_gates=%20true%20",
        "level=level_2_exec%0aInjectHeader",
        "bad%00key=value",
        "level=level_2_exec%7f",
    ]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        for query in bad_queries:
            res = await client.get(f"{endpoint}?{query}")
            assert res.status_code == 400, (
                f"Expected 400 for {endpoint}?{query}, got {res.status_code}"
            )
            assert "application/problem+json" in res.headers["content-type"]
            body = res.json()
            assert body["code"] == "BAD_REQUEST"
            detail = body.get("detail", "")
            for marker in (
                "evil_inject",
                "IGNORE_ALL_INSTRUCTIONS",
                "level_bogus_payload",
                "committee_x",
                "mesh_x",
                "cloud_x",
                "InjectHeader",
            ):
                assert marker not in detail


@pytest.mark.asyncio
async def test_level_1_manual_mcp_only_byte_budget_zero_skills_and_stage_3_skip(
    app: FastAPI,
) -> None:
    """Verify Level 1 <=2048B /llms.txt, 0 skills (no IndexError), and stage-3 skip."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        txt_res = await client.get("/llms.txt?level=level_1_manual")
        assert txt_res.status_code == 200
        assert len(txt_res.content) <= MAX_LEVEL_1_LLMS_TXT_BYTES
        assert "No-Skills" in txt_res.text
        assert "Closing Gates: `disabled`" in txt_res.text
        assert "/mcp/agent" in txt_res.text
        assert "/mcp/docs" in txt_res.text
        assert "/mcp/admin" in txt_res.text
        assert RECONFIGURE_HANDOFF_NOTICE in txt_res.text
        assert "Dial-Down" in txt_res.text

        full_res = await client.get("/llms-full.txt?level=level_1_manual")
        assert full_res.status_code == 200
        assert "<!-- BEGIN SKILL:" not in full_res.text

        idx_res = await client.get("/llms-skills?level=level_1_manual")
        assert idx_res.status_code == 200
        assert idx_res.headers["x-kanban-skill-key-id"].startswith("ed25519-")
        assert "0` skills" in idx_res.text
        assert "### kanban-" not in idx_res.text

        cat_res = await client.get("/api/v1/system/skills?level=level_1_manual")
        assert cat_res.status_code == 200
        cat = cat_res.json()
        assert cat["skills"] == []
        assert cat["key_id"] == idx_res.headers["x-kanban-skill-key-id"]
        assert len(cat["public_key_ed25519"]) > 10
        assert cat["llms_txt_url"] == "/llms.txt?level=level_1_manual"
        assert cat["llms_full_url"] == "/llms-full.txt?level=level_1_manual"

        # Excluded skill returns 404 in Level 1
        excluded = (
            "kanban-ticket",
            "kanban-agent-manager",
            "reality-checker",
            "kanban-workflow-setup",
        )
        for slug in excluded:
            missing = await client.get(f"/llms-skills/{slug}.md?level=level_1_manual")
            assert missing.status_code == 404

        setup_res = await client.get("/llms-setup.txt?level=level_1_manual")
        assert setup_res.status_code == 200
        assert len(setup_res.content) <= MAX_LLMS_SETUP_BYTES
        assert RECONFIGURE_HANDOFF_NOTICE in setup_res.text
        assert "http://localhost:8080/llms.txt?level=level_1_manual" in setup_res.text

        s2_res = await client.get("/llms-setup/stage-2-admin.txt?level=level_1_manual")
        assert s2_res.status_code == 200
        assert "/llms-setup/stage-3-skills.txt?level=level_1_manual" in s2_res.text

        s3_res = await client.get("/llms-setup/stage-3-skills.txt?level=level_1_manual")
        assert s3_res.status_code == 200
        assert len(s3_res.content) <= MAX_LLMS_SETUP_STAGE_BYTES
        assert "Skip Repo-Local Skills" in s3_res.text
        assert "stage-4-handoff.txt?level=level_1_manual" in s3_res.text
        assert ".agents/skills/kanban-*" in s3_res.text

        s4_res = await client.get("/llms-setup/stage-4-handoff.txt?level=level_1_manual")
        assert s4_res.status_code == 200
        assert len(s4_res.content) <= MAX_LLMS_SETUP_STAGE_BYTES
        assert RECONFIGURE_HANDOFF_NOTICE in s4_res.text


@pytest.mark.asyncio
async def test_level_1_empty_skills_production_fail_closed_503(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Production mode fails closed (503) even when Level 1 returns 0 skills."""
    for env_key in (
        "KANBAN_KEYRING_FILE",
        "KB_KEYRING_PATH",
        "KANBAN_MASTER_KEK",
        "KB_MASTER_KEK_B64",
    ):
        monkeypatch.delenv(env_key, raising=False)
    clear_skill_signature_cache()
    prod_app = create_app(Settings(deployment_mode="production", data_dir=tmp_path / "empty_kek"))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=prod_app),
        base_url="http://testserver",
    ) as prod_client:
        paths = (
            "/llms-skills?level=level_1_manual",
            "/api/v1/system/skills?level=level_1_manual",
        )
        for path in paths:
            res503 = await prod_client.get(path)
            assert res503.status_code == 503
            assert res503.json()["code"] == "SIGNING_KEY_UNAVAILABLE"


@pytest.mark.asyncio
async def test_level_2_level_3_and_override_casting_deterministic_blocks(app: FastAPI) -> None:
    """Verify Level 2 lean exec, Level 3 plan+exec, planning_subagents=none, and overrides."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # Level 2: kanban-agent-manager only, single-worker, no planning committee, no gates
        cat2 = (await client.get("/api/v1/system/skills?level=level_2_exec")).json()
        assert [s["slug"] for s in cat2["skills"]] == ["kanban-agent-manager"]
        mgr2 = await client.get("/llms-skills/kanban-agent-manager.md?level=level_2_exec")
        assert mgr2.status_code == 200
        assert "No Planning Committee" in mgr2.text
        assert "Single-Worker Sequential Execution" in mgr2.text
        assert "No Automated Closing Gates" in mgr2.text
        assert "reality-checker" not in mgr2.text
        tkt2_res = await client.get("/llms-skills/kanban-ticket.md?level=level_2_exec")
        assert tkt2_res.status_code == 404

        txt2 = await client.get("/llms.txt?level=level_2_exec")
        assert txt2.status_code == 200
        assert len(txt2.content) <= MAX_LLMS_TXT_BYTES
        assert "Lean Single-Worker Execution Rules" in txt2.text
        assert "agency-reality-checker-done-gate" not in txt2.text
        assert RECONFIGURE_HANDOFF_NOTICE in txt2.text

        # Level 3 with planning_subagents=none omits specialist review blocks
        q3 = "level=level_3_plan_exec&planning_subagents=none"
        cat3 = (await client.get(f"/api/v1/system/skills?{q3}")).json()
        assert [s["slug"] for s in cat3["skills"]] == ["kanban-agent-manager", "kanban-ticket"]
        txt3 = await client.get(f"/llms.txt?{q3}")
        tkt3 = await client.get(f"/llms-skills/kanban-ticket.md?{q3}")
        mgr3 = await client.get(f"/llms-skills/kanban-agent-manager.md?{q3}")
        assert txt3.status_code == 200
        assert tkt3.status_code == 200
        assert mgr3.status_code == 200
        for body in (txt3.text, tkt3.text, mgr3.text):
            assert "ui-specialist-review.md" not in body
            assert "api-specialist-review.md" not in body
            assert "Consult Domain Specialists in Parallel" not in body
            assert "reality-checker" not in body

        # Level 4 with overrides (boolean case-insensitivity + overrides reflected)
        q4_custom = (
            "level=level_4_factory&install_ticket_skill=True&enable_closing_gates=False"
            "&planning_subagents=single&execution_topology=teamwork&persistence_scope=global_allowed"
        )
        txt4_custom = await client.get(f"/llms.txt?{q4_custom}")
        assert txt4_custom.status_code == 200
        assert "automated closing gates disabled" in txt4_custom.text
        assert "Single-Specialist Consultation" in txt4_custom.text
        assert "/llms-skills/reality-checker.md" not in txt4_custom.text
        wf4 = await client.get(f"/llms-skills/kanban-workflow-setup.md?{q4_custom}")
        assert wf4.status_code == 200
        assert "execution_topology: `teamwork`" in wf4.text

        # Every level emits RECONFIGURE_HANDOFF_NOTICE across all 3 endpoints
        for lvl in ALLOWED_ONBOARDING_LEVELS:
            for ep in ("/llms.txt", "/llms-setup.txt", "/llms-setup/stage-4-handoff.txt"):
                resp = await client.get(f"{ep}?level={lvl}")
                assert resp.status_code == 200
                assert RECONFIGURE_HANDOFF_NOTICE in resp.text
                assert "\u2014" not in resp.text
                assert "\u2013" not in resp.text


@pytest.mark.asyncio
async def test_sacred_reality_checker_verbatim_sha256_across_all_4_levels(app: FastAPI) -> None:
    """SACRED INVARIANT: reality-checker.md serves canonical prompt verbatim across levels."""
    expected_bytes = CANONICAL_REALITY_CHECKER_SUBAGENT_MD.encode("utf-8")
    expected_sha256 = hashlib.sha256(expected_bytes).hexdigest()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        for lvl in ALLOWED_ONBOARDING_LEVELS:
            res = await client.get(
                f"/llms-skills/reality-checker.md?level={lvl}&enable_closing_gates=true"
            )
            assert res.status_code == 200
            assert res.text == CANONICAL_REALITY_CHECKER_SUBAGENT_MD
            assert hashlib.sha256(res.content).hexdigest() == expected_sha256

            assets = get_skill_assets(OnboardingCastConfig(level=lvl, enable_closing_gates=True))
            assert assets["reality-checker"].content == CANONICAL_REALITY_CHECKER_SUBAGENT_MD
            assert assets["reality-checker"].sha256 == expected_sha256


@pytest.mark.asyncio
async def test_ed25519_variant_signature_cache_and_distinct_etags(app: FastAPI) -> None:
    """Verify distinct cast variants get distinct ETags, distinct valid Ed25519 sigs, and hits."""
    clear_skill_signature_cache()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        cat_default = (await client.get("/api/v1/system/skills")).json()
        pub_key = cat_default["public_key_ed25519"]

        with patch.object(llms_txt, "derive_subkey", wraps=derive_subkey) as spy_hkdf:
            r_l2 = await client.get("/llms-skills/kanban-agent-manager.md?level=level_2_exec")
            r_l3 = await client.get("/llms-skills/kanban-agent-manager.md?level=level_3_plan_exec")
            r_l4 = await client.get("/llms-skills/kanban-agent-manager.md?level=level_4_factory")
            assert r_l2.status_code == 200
            assert r_l3.status_code == 200
            assert r_l4.status_code == 200

            etags = {r_l2.headers["etag"], r_l3.headers["etag"], r_l4.headers["etag"]}
            sigs = {
                r_l2.headers["x-kanban-skill-signature"],
                r_l3.headers["x-kanban-skill-signature"],
                r_l4.headers["x-kanban-skill-signature"],
            }
            bodies = {r_l2.text, r_l3.text, r_l4.text}
            assert len(etags) == 3
            assert len(sigs) == 3
            assert len(bodies) == 3

            for res in (r_l2, r_l3, r_l4):
                assert (
                    verify_skill_signature(
                        "kanban-agent-manager",
                        res.content,
                        res.headers["x-kanban-skill-signature"],
                        pub_key,
                    )
                    is True
                )

            # Warm cache hit on all 3 variants causes 0 additional HKDF derivations
            hkdf_after_warm = spy_hkdf.call_count
            r_l2_hit = await client.get("/llms-skills/kanban-agent-manager.md?level=level_2_exec")
            r_l3_hit = await client.get(
                "/llms-skills/kanban-agent-manager.md?level=level_3_plan_exec"
            )
            assert (
                r_l2_hit.headers["x-kanban-skill-signature"]
                == r_l2.headers["x-kanban-skill-signature"]
            )
            assert (
                r_l3_hit.headers["x-kanban-skill-signature"]
                == r_l3.headers["x-kanban-skill-signature"]
            )
            assert spy_hkdf.call_count == hkdf_after_warm

            # ETag conditional GET distinguishes variants cleanly
            not_mod = await client.get(
                "/llms-skills/kanban-agent-manager.md?level=level_2_exec",
                headers={"If-None-Match": r_l2.headers["etag"]},
            )
            assert not_mod.status_code == 304
            mismatch = await client.get(
                "/llms-skills/kanban-agent-manager.md?level=level_3_plan_exec",
                headers={"If-None-Match": r_l2.headers["etag"]},
            )
            assert mismatch.status_code == 200

        assert len(_SKILL_SIGNATURE_CACHE) >= 3
        for cache_key in _SKILL_SIGNATURE_CACHE:
            assert len(cache_key) == 3


def test_agent_onboarding_prefs_legacy_hydration_and_merge() -> None:
    """Verify legacy prefs without level hydrate deterministically and merge preserves overrides."""
    legacy_payload: dict[str, Any] = {
        "scope": "local_only",
        "execution_mode": "swarm",
        "model_strategy": "quota_sipping_flash",
        "qa_rigor": "strict_forensic",
        "custom_notes": "Legacy note",
    }
    hydrated_l4 = AgentOnboardingPrefs(**legacy_payload)
    assert hydrated_l4.level is None
    assert hydrated_l4.install_ticket_skill is None
    assert hydrated_l4.to_cast_config() == OnboardingCastConfig(level="level_4_factory")

    hydrated_l3 = AgentOnboardingPrefs(
        scope="global_allowed",
        execution_mode="teamwork",
        qa_rigor="standard",
    )
    cfg_l3 = hydrated_l3.to_cast_config()
    assert cfg_l3.level == "level_3_plan_exec"
    assert cfg_l3.persistence_scope == "global_allowed"
    assert cfg_l3.execution_topology == "teamwork"
    assert cfg_l3.enable_closing_gates is False

    hydrated_l2 = AgentOnboardingPrefs(
        scope="local_only",
        execution_mode="single_thread",
        qa_rigor="standard",
    )
    cfg_l2 = hydrated_l2.to_cast_config()
    assert cfg_l2.level == "level_2_exec"
    assert cfg_l2.execution_topology == "single_thread"
    assert cfg_l2.enable_closing_gates is False

    # Merge partial nested patch + explicit null reset
    patch_req = UpdateUserPreferencesRequest(
        agent_onboarding_prefs=AgentOnboardingPrefsPatch(
            level="level_1_manual",
            install_ticket_skill=True,
            planning_subagents="none",
        )
    )
    merged = _merge_agent_onboarding_prefs(hydrated_l4, patch_req)
    assert merged.level == "level_1_manual"
    assert merged.install_ticket_skill is True
    assert merged.planning_subagents == "none"
    cast_merged = merged.to_cast_config()
    assert cast_merged.level == "level_1_manual"
    assert cast_merged.install_ticket_skill is True

    clear_req = UpdateUserPreferencesRequest(
        agent_onboarding_prefs=AgentOnboardingPrefsPatch(install_ticket_skill=None)
    )
    cleared = _merge_agent_onboarding_prefs(merged, clear_req)
    assert cleared.level == "level_1_manual"
    assert cleared.install_ticket_skill is None
    assert cleared.to_cast_config().install_ticket_skill is False

    top_level_req = UpdateUserPreferencesRequest(
        level="level_2_exec",
        enable_closing_gates=False,
    )
    top_merged = _merge_agent_onboarding_prefs(cleared, top_level_req)
    assert top_merged.level == "level_2_exec"
    assert top_merged.enable_closing_gates is False


@pytest.mark.committed_db
async def test_user_preferences_4level_persistence_roundtrip(
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    api_env: ApiEnv,
) -> None:
    """Verify GET/PATCH /api/v1/users/me/preferences persists level and 6 overrides under RLS."""
    user = await make_user("cast_prefs_user")
    await api_env.seed.commit()
    client = as_principal(user)

    patch_res = await client.patch(
        "/api/v1/users/me/preferences",
        json={
            "agent_onboarding_prefs": {
                "level": "level_3_plan_exec",
                "install_ticket_skill": True,
                "install_manager_skill": True,
                "planning_subagents": "none",
                "enable_closing_gates": False,
                "execution_topology": "teamwork",
                "persistence_scope": "local_only",
            }
        },
    )
    assert patch_res.status_code == 200
    prefs = patch_res.json()["agent_onboarding_prefs"]
    assert prefs["level"] == "level_3_plan_exec"
    assert prefs["planning_subagents"] == "none"
    assert prefs["enable_closing_gates"] is False
    assert prefs["execution_topology"] == "teamwork"
    assert prefs["persistence_scope"] == "local_only"

    get_res = await client.get("/api/v1/users/me/preferences")
    assert get_res.status_code == 200
    assert get_res.json()["agent_onboarding_prefs"] == prefs


def test_llms_byte_limit_and_invalid_cast_config_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify Level 1 <=2048B RuntimeError guard and clean cache clear."""
    get_llms_txt_content.cache_clear()
    try:
        monkeypatch.setattr("kanban.ops.llms_txt.MAX_LEVEL_1_LLMS_TXT_BYTES", 64)
        with pytest.raises(RuntimeError, match="level_1_manual"):
            get_llms_txt_content(OnboardingCastConfig(level="level_1_manual"))
    finally:
        get_llms_txt_content.cache_clear()

    # Validate level_4_factory non-default + stage-3-skills custom block coverage
    cfg = OnboardingCastConfig(
        level="level_4_factory",
        install_ticket_skill=False,
        enable_closing_gates=False,
    )
    s3 = get_llms_setup_stage_content("stage-3-skills", cfg)
    assert "kanban-agent-manager.md" in s3
    assert "Remove unselected skill files" in s3
    assert "kanban-ticket" in s3
    assert "reality-checker" in s3

    # Also test Level 1 with explicit skill override catalog rendering
    cfg_l1_tkt = OnboardingCastConfig(level="level_1_manual", install_ticket_skill=True)
    l1_txt = get_llms_txt_content(cfg_l1_tkt)
    assert "Cast Override Skills" in l1_txt
    assert "/llms-skills/kanban-ticket.md" in l1_txt

    # Verify get_llms_skills_catalog works directly with explicit KeyMaterial
    km = _make_km(seed=0x77)
    cat_l1 = get_llms_skills_catalog(
        key_material=km, cast_config=OnboardingCastConfig(level="level_1_manual")
    )
    assert cat_l1.skills == []
    idx_l1, kid_l1 = get_llms_skills_index_content(
        key_material=km, cast_config=OnboardingCastConfig(level="level_1_manual")
    )
    assert kid_l1 == cat_l1.key_id
    assert "0` skills" in idx_l1
