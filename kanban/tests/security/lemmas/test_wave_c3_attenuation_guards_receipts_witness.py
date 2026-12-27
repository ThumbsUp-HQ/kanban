# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: PLR0915
"""Wave C3 security hardening tests for attenuation, guards, receipts, and witness (KAN-913)."""

from __future__ import annotations

import ast
import base64
import re
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import httpx
import pytest
from fastapi import Depends, FastAPI
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

import kanban.security.lemmas as lemmas_pkg
import kanban.security.lemmas.witness as witness_mod
from database.rls.context import next_rls_tx_epoch
from kanban.api.deps import PrincipalContext, get_principal, get_rls_session
from kanban.api.problems import ProblemException, problem_exception_handler
from kanban.auth.mfa.policy import require_admin_aal2
from kanban.security.boundary import CredentialBoundary
from kanban.security.lemmas.attenuation import (
    ALLOWED_EPHEMERAL_TOOLS,
    CREDENTIAL_STEP_KINDS,
    MAX_DELEGATION_DEPTH,
    MAX_EPHEMERAL_CALLS,
    MAX_EPHEMERAL_TTL_NS,
    SURFACE_ALLOWED_TOOLS,
    DelegationAttenuationError,
    DelegationRevokedError,
    DelegationStep,
    fingerprint_token_12,
    verify_attenuation_chain,
)
from kanban.security.lemmas.guards import (
    _collect_header_fencing_tokens,
    _collect_query_values,
    _extract_fencing_token,
    _extract_target_object_id,
    _resolve_admin_witness_workspace_id,
    require_admin_aal2_tx_witness,
    require_admin_aal2_witness,
    require_capability_witness,
)
from kanban.security.lemmas.primitives import Capability
from kanban.security.lemmas.receipts import (
    LemmaProofReceiptOut,
    ReceiptValidationError,
    _assert_no_caller_secret_leak,
    _compute_receipt_hmac,
    _compute_receipt_sha256,
    _encoded_secret_variants,
    _verify_receipt_hmac,
    build_lemma_proof_receipt,
    get_cached_catalog_digest_meta,
    redact_sensitive_payload,
    verify_lemma_proof_receipt,
)
from kanban.security.lemmas.witness import (
    MAX_WITNESS_TTL_NS,
    AdminAal2Proven,
    AttenuatedDelegationProven,
    EditProven,
    LemmaWitness,
    ViewProven,
    WitnessBindingError,
    WitnessForgeryError,
    _expected_spec_sha256_for_lemma_id,
    _mint_witness,
    combine_witnesses,
)
from kanban.tests.security.helpers import (
    add_role_binding,
    create_project,
    create_registered_object,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

_LEMMAS_DIR = Path(lemmas_pkg.__file__).resolve().parent


def _syn(*parts: str) -> str:
    """Assemble synthetic credential/nonce strings at runtime without literal tokens."""
    return "".join(parts)


class _UuidSubclass(uuid.UUID):
    """UUID subclass mimicking asyncpg pgproto.UUID coercion behavior."""


class _TxSession:
    """Structural SupportsSessionInfo test double with boolean in_transaction()."""

    def __init__(self, info: dict[str, object], *, in_tx: bool = True) -> None:
        self._info = info
        self._in_tx = in_tx

    @property
    def info(self) -> dict[str, object]:
        return self._info

    def in_transaction(self) -> bool:
        return self._in_tx


class _NonBoolInTxSession:
    """Session stub whose in_transaction() returns a non-boolean truthy value."""

    def __init__(self, info: dict[str, object]) -> None:
        self._info = info

    @property
    def info(self) -> dict[str, object]:
        return self._info

    def in_transaction(self) -> str:
        return "truthy-string"


class _NoInTxSession:
    """Session stub omitting callable in_transaction()."""

    def __init__(self, info: dict[str, object]) -> None:
        self._info = info

    @property
    def info(self) -> dict[str, object]:
        return self._info


def _assert_ast_excludes_roots(
    tree: ast.AST,
    *,
    mod_name: str,
    forbidden_roots: set[str],
    forbid_services: bool = False,
    forbidden_substrings: tuple[str, ...] = (),
) -> None:
    """Assert AST Import and ImportFrom nodes exclude forbidden module roots/prefixes."""
    targets: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            targets.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            targets.append(node.module)
    for target in targets:
        root = target.split(".", 1)[0]
        assert root not in forbidden_roots, f"{mod_name} imports {target}"
        if forbid_services:
            assert not target.startswith("kanban.services"), f"{mod_name} imports {target}"
        for sub in forbidden_substrings:
            assert sub not in target, f"{mod_name} imports {target}"


def test_zero_database_imports_across_attenuation_receipts_witness_and_guards() -> None:
    """Enforce zero database/sqlalchemy/mcp/services AST imports in pure lemma modules."""
    forbidden_roots = {"database", "sqlalchemy", "mcp"}
    for mod_name in ("attenuation.py", "receipts.py", "witness.py"):
        tree = ast.parse((_LEMMAS_DIR / mod_name).read_text(encoding="utf-8"), filename=mod_name)
        _assert_ast_excludes_roots(
            tree,
            mod_name=mod_name,
            forbidden_roots=forbidden_roots,
            forbid_services=True,
        )

    # guards.py must have zero direct `database` imports and remain unexported in __init__.py
    guards_tree = ast.parse((_LEMMAS_DIR / "guards.py").read_text(encoding="utf-8"))
    _assert_ast_excludes_roots(guards_tree, mod_name="guards.py", forbidden_roots={"database"})

    init_tree = ast.parse((_LEMMAS_DIR / "__init__.py").read_text(encoding="utf-8"))
    _assert_ast_excludes_roots(
        init_tree,
        mod_name="__init__.py",
        forbidden_roots=set(),
        forbidden_substrings=("guards",),
    )
    assert "guards" not in lemmas_pkg.__all__
    assert "require_capability_witness" not in lemmas_pkg.__all__


# ---------------------------------------------------------------------------
# 1. AMEP Attenuation Hardening & Hypothesis Multi-Hop Property Suite
# ---------------------------------------------------------------------------

_WS_POOL = tuple(uuid.UUID(int=0x100 + i) for i in range(4))
_PROJ_POOL = tuple(uuid.UUID(int=0x200 + i) for i in range(4))
_AGENT_TOOLS_TUPLE = tuple(sorted(SURFACE_ALLOWED_TOOLS["agent"]))
_DOCS_TOOLS_TUPLE = tuple(sorted(SURFACE_ALLOWED_TOOLS["docs"]))
_ADMIN_TOOLS_TUPLE = tuple(sorted(SURFACE_ALLOWED_TOOLS["admin"]))


def _apply_widening_mutation(
    steps: list[DelegationStep],
    *,
    widen_kind: str,
    surface: str,
) -> None:
    """Apply a single monotonic-narrowing violation to steps[-2:] in place."""
    parent = steps[-2]
    leaf = steps[-1]
    base_kwargs: dict[str, Any] = {k: getattr(leaf, k) for k in leaf.__slots__}
    if widen_kind == "mask":
        steps[-2] = DelegationStep(
            **{
                **{k: getattr(parent, k) for k in parent.__slots__},
                "capability_mask": parent.capability_mask & ~int(Capability.DELETE),
            }
        )
        base_kwargs["capability_mask"] = leaf.capability_mask | int(Capability.DELETE)
    elif widen_kind == "expiry":
        assert parent.expires_at_mono_ns is not None
        base_kwargs["expires_at_mono_ns"] = parent.expires_at_mono_ns + 1
    elif widen_kind == "calls":
        assert parent.remaining_calls is not None
        base_kwargs["remaining_calls"] = parent.remaining_calls + 1
    elif widen_kind == "ws":
        base_kwargs["workspace_allowlist"] = frozenset({uuid.UUID(int=0x999)})
    elif widen_kind == "surface":
        other_surf = "docs" if (parent.surface or surface) != "docs" else "agent"
        steps[-2] = DelegationStep(
            **{
                **{k: getattr(parent, k) for k in parent.__slots__},
                "surface": surface,
                "allowed_tools": None,
            }
        )
        base_kwargs["surface"] = other_surf
        base_kwargs["allowed_tools"] = None
    steps[-1] = DelegationStep(**base_kwargs)


@given(
    spec=st.tuples(
        st.integers(min_value=1, max_value=5),
        st.sampled_from(("agent", "docs", "admin")),
        st.lists(st.integers(min_value=1, max_value=255), min_size=5, max_size=5),
        st.lists(
            st.integers(min_value=1_000_000_000, max_value=600_000_000_000),
            min_size=5,
            max_size=5,
        ),
        st.lists(st.integers(min_value=0, max_value=5), min_size=5, max_size=5),
        st.sampled_from(("none", "mask", "expiry", "calls", "ws", "surface", "revoked")),
    )
)
@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
def test_hypothesis_multihop_attenuation_monotonicity(
    spec: tuple[int, str, list[int], list[int], list[int], str],
) -> None:
    """Property test: valid 1..5-hop chains mint bound witnesses; any widening fails closed."""
    hop_count, surface, masks, ttl_deltas, call_deltas, widen_kind = spec
    now_ns = 50_000_000_000
    pid = uuid.UUID(int=1)
    aid = uuid.UUID(int=2)
    surface_pool = {
        "agent": _AGENT_TOOLS_TUPLE,
        "docs": _DOCS_TOOLS_TUPLE,
        "admin": _ADMIN_TOOLS_TUPLE,
    }[surface]

    cur_mask = 0xFF
    cur_exp = now_ns + sum(ttl_deltas)
    cur_calls = 25
    steps: list[DelegationStep] = []
    for idx in range(hop_count):
        cur_mask = (cur_mask & masks[idx]) | int(Capability.VIEW)
        if idx > 0:
            cur_exp -= ttl_deltas[idx - 1] // 2
            cur_calls = max(1, cur_calls - call_deltas[idx])
        ws_slice = frozenset(_WS_POOL[: max(1, 4 - idx)])
        proj_slice = frozenset(_PROJ_POOL[: max(1, 4 - idx)])
        tool_slice = frozenset(surface_pool[: max(1, min(len(surface_pool), 5 - idx))])
        kind = "session" if idx == 0 else ("mcp_api_key" if idx == 1 else "connection_scope")
        fp = fingerprint_token_12(f"tok-{idx}".encode()) if kind in CREDENTIAL_STEP_KINDS else None
        steps.append(
            DelegationStep(
                step_kind=kind,  # type: ignore[arg-type]
                credential_id=uuid.UUID(int=10 + idx),
                token_fingerprint_12=fp,
                principal_id=pid,
                agent_principal_id=None if idx == 0 else aid,
                workspace_allowlist=ws_slice,
                project_allowlist=proj_slice,
                capability_mask=cur_mask,
                allowed_tools=None if idx == 0 else tool_slice,
                remaining_calls=cur_calls,
                issued_at_mono_ns=now_ns,
                expires_at_mono_ns=cur_exp,
                depth=idx,
                max_depth=MAX_DELEGATION_DEPTH,
                active=True,
                surface=None if idx == 0 else surface,
            )
        )

    if widen_kind == "none" or (hop_count == 1 and widen_kind != "revoked"):
        target_ws = next(iter(steps[-1].workspace_allowlist or ()))
        w = verify_attenuation_chain(steps, now_mono_ns=now_ns, workspace_id=target_ws)
        assert w.delegation_depth == steps[-1].depth
        assert w.surface == steps[-1].surface
        assert w.project_allowlist == steps[-1].project_allowlist
        assert w.allowed_tools == steps[-1].allowed_tools
        assert w.remaining_calls == steps[-1].remaining_calls
        assert w.token_fingerprint_12 == steps[-1].token_fingerprint_12
        return

    if widen_kind == "revoked":
        last = steps[-1]
        steps[-1] = DelegationStep(
            **{**{k: getattr(last, k) for k in last.__slots__}, "active": False}
        )
        with pytest.raises(DelegationRevokedError):
            verify_attenuation_chain(steps, now_mono_ns=now_ns)
        return

    _apply_widening_mutation(steps, widen_kind=widen_kind, surface=surface)
    with pytest.raises(DelegationAttenuationError):
        verify_attenuation_chain(steps, now_mono_ns=now_ns)


def test_attenuation_ephemeral_issued_at_surface_tools_fingerprints_and_ws_binding() -> None:
    """Verify Spec C3 item 1 fail-closed checks on attenuation.py."""
    now_ns = 20_000_000_000_000
    pid = uuid.uuid4()
    aid = uuid.uuid4()
    ws_a = uuid.uuid4()
    ws_b = uuid.uuid4()
    proj = uuid.uuid4()
    fp = fingerprint_token_12("eph-material")

    # 1. Invalid step_kind, surface, and active types fail closed on construction
    with pytest.raises(ValueError, match="Invalid step_kind"):
        DelegationStep(
            step_kind="bogus_kind",  # type: ignore[arg-type]
            credential_id=None,
            token_fingerprint_12=None,
            principal_id=pid,
        )
    with pytest.raises(ValueError, match="surface must be one of"):
        DelegationStep(
            step_kind="session",
            credential_id=None,
            token_fingerprint_12=None,
            principal_id=pid,
            surface="internal",
        )
    with pytest.raises(TypeError, match="surface must be a string"):
        DelegationStep(
            step_kind="session",
            credential_id=None,
            token_fingerprint_12=None,
            principal_id=pid,
            surface=123,  # type: ignore[arg-type]
        )
    with pytest.raises(TypeError, match="active must be a boolean"):
        DelegationStep(
            step_kind="session",
            credential_id=None,
            token_fingerprint_12=None,
            principal_id=pid,
            active=1,  # type: ignore[arg-type]
        )

    root_exec = DelegationStep(
        step_kind="workflow_execution",
        credential_id=uuid.uuid4(),
        token_fingerprint_12=None,
        principal_id=pid,
        agent_principal_id=aid,
        workspace_allowlist=frozenset({ws_a}),
        project_allowlist=frozenset({proj}),
        capability_mask=int(Capability.VIEW),
        allowed_tools=ALLOWED_EPHEMERAL_TOOLS,
        remaining_calls=MAX_EPHEMERAL_CALLS,
        issued_at_mono_ns=now_ns - 10_000_000_000,
        expires_at_mono_ns=now_ns + 7_200_000_000_000,
        depth=0,
        max_depth=4,
        surface="agent",
    )

    # 2. Ephemeral issued_at_mono_ns: missing, future, >= expires_at, and renewal > 3600s rejected
    for bad_issued, bad_expires in (
        (None, now_ns + 60_000_000_000),
        (now_ns + 1, now_ns + 60_000_000_000),
        (now_ns, now_ns),
        (now_ns - 5, now_ns - 10),
        (now_ns - 1_800_000_000_000, now_ns + 1_800_000_000_001),  # 3600s + 1ns total lifetime!
    ):
        eph_bad = DelegationStep(
            step_kind="ephemeral_token",
            credential_id=uuid.uuid4(),
            token_fingerprint_12=fp,
            principal_id=pid,
            agent_principal_id=aid,
            workspace_allowlist=frozenset({ws_a}),
            project_allowlist=frozenset({proj}),
            capability_mask=int(Capability.VIEW),
            allowed_tools=frozenset({"read_ticket"}),
            remaining_calls=5,
            issued_at_mono_ns=bad_issued,
            expires_at_mono_ns=bad_expires,
            depth=1,
            max_depth=4,
            surface="agent",
        )
        with pytest.raises(DelegationAttenuationError) as exc_eph:
            verify_attenuation_chain((root_exec, eph_bad), now_mono_ns=now_ns)
        assert exc_eph.value.invariant_id == "AMEP_I5"

    # Non-ephemeral future issued_at and issued_at >= expires_at also rejected
    for non_eph_issued, non_eph_exp in ((now_ns + 5, now_ns + 100), (now_ns - 5, now_ns + 100)):
        if non_eph_issued > now_ns:
            bad_root = DelegationStep(
                step_kind="session",
                credential_id=None,
                token_fingerprint_12=None,
                principal_id=pid,
                issued_at_mono_ns=non_eph_issued,
                expires_at_mono_ns=non_eph_exp,
            )
            with pytest.raises(DelegationAttenuationError) as exc_ne:
                verify_attenuation_chain((bad_root,), now_mono_ns=now_ns)
            assert exc_ne.value.invariant_id == "AMEP_I5"

    # Non-expired future expires_at with issued_at >= expires_at? No, if issued_at <= now < expires,
    # issued_at < expires holds; test issued_at == expires_at when expires_at > now via root:
    # (already covered by issued_at > now, and expires_at <= now).

    # Exact 3600s ephemeral lifetime boundary succeeds and binds attenuation metadata
    eph_exact = DelegationStep(
        step_kind="ephemeral_token",
        credential_id=uuid.uuid4(),
        token_fingerprint_12=fp,
        principal_id=pid,
        agent_principal_id=aid,
        workspace_allowlist=frozenset({ws_a}),
        project_allowlist=frozenset({proj}),
        capability_mask=int(Capability.VIEW),
        allowed_tools=frozenset({"read_ticket"}),
        remaining_calls=5,
        issued_at_mono_ns=now_ns - 600_000_000_000,
        expires_at_mono_ns=now_ns - 600_000_000_000 + MAX_EPHEMERAL_TTL_NS,
        depth=1,
        max_depth=4,
        surface="agent",
    )
    w_ok = verify_attenuation_chain(
        (root_exec, eph_exact),
        now_mono_ns=now_ns,
        workspace_id=_UuidSubclass(bytes=ws_a.bytes),
    )
    assert type(w_ok.workspace_id) is uuid.UUID
    assert w_ok.workspace_id == ws_a
    assert w_ok.delegation_depth == 1
    assert w_ok.surface == "agent"
    assert w_ok.project_allowlist == frozenset({proj})
    assert w_ok.allowed_tools == frozenset({"read_ticket"})
    assert w_ok.remaining_calls == 5
    assert w_ok.token_fingerprint_12 == fp
    w_ok.assert_bound(
        principal_id=pid,
        agent_principal_id=aid,
        workspace_id=ws_a,
        project_id=proj,
        tool_name="read_ticket",
        expected_surface="agent",
        now_mono_ns=now_ns,
    )
    with pytest.raises(WitnessBindingError, match="project_allowlist"):
        w_ok.assert_bound(
            principal_id=pid, agent_principal_id=aid, project_id=uuid.uuid4(), now_mono_ns=now_ns
        )
    with pytest.raises(WitnessBindingError, match="allowed_tools"):
        w_ok.assert_bound(
            principal_id=pid,
            agent_principal_id=aid,
            tool_name="create_ticket",
            now_mono_ns=now_ns,
        )
    with pytest.raises(WitnessBindingError, match="surface"):
        w_ok.assert_bound(
            principal_id=pid,
            agent_principal_id=aid,
            expected_surface="docs",
            now_mono_ns=now_ns,
        )

    # 3. Caller workspace_id outside leaf.workspace_allowlist or non-UUID fails closed (AMEP_I2)
    with pytest.raises(DelegationAttenuationError) as exc_ws:
        verify_attenuation_chain((root_exec, eph_exact), now_mono_ns=now_ns, workspace_id=ws_b)
    assert exc_ws.value.invariant_id == "AMEP_I2"
    with pytest.raises(DelegationAttenuationError) as exc_ws_type:
        verify_attenuation_chain(
            (root_exec, eph_exact),
            now_mono_ns=now_ns,
            workspace_id="not-a-uuid",  # type: ignore[arg-type]
        )
    assert exc_ws_type.value.invariant_id == "AMEP_I2"

    # 4. Credential steps require non-None token_fingerprint_12
    for cred_kind in CREDENTIAL_STEP_KINDS:
        step_no_fp = DelegationStep(
            step_kind=cred_kind,  # type: ignore[arg-type]
            credential_id=uuid.uuid4(),
            token_fingerprint_12=None,
            principal_id=pid,
            capability_mask=int(Capability.VIEW),
            allowed_tools=frozenset({"read_ticket"}),
            remaining_calls=5,
            issued_at_mono_ns=now_ns,
            expires_at_mono_ns=now_ns + 60_000_000_000,
            depth=0,
            surface="agent",
        )
        with pytest.raises(DelegationAttenuationError) as exc_fp:
            verify_attenuation_chain((step_no_fp,), now_mono_ns=now_ns)
        assert exc_fp.value.invariant_id == "AMEP_I2"

    # 5. Surface-specific tool allowlists and parent.surface is None -> 'admin' confinement
    root_sess = DelegationStep(
        step_kind="session",
        credential_id=None,
        token_fingerprint_12=None,
        principal_id=pid,
        depth=0,
        surface=None,
    )
    adm_key = DelegationStep(
        step_kind="mcp_api_key",
        credential_id=uuid.uuid4(),
        token_fingerprint_12=fp,
        principal_id=pid,
        allowed_tools=frozenset({"configure_workspace"}),
        depth=1,
        surface="admin",
    )
    assert verify_attenuation_chain((root_sess, adm_key), now_mono_ns=now_ns).surface == "admin"

    # Non-session unsurfaced parents and depth>=1 session CANNOT escalate None -> 'admin'
    non_session_kinds: tuple[Any, ...] = (
        "oauth_grant",
        "workload_policy",
        "workflow_execution",
        "connection_scope",
    )
    for bad_parent_kind in non_session_kinds:
        unsurf_p = DelegationStep(
            step_kind=bad_parent_kind,
            credential_id=None,
            token_fingerprint_12=None,
            principal_id=pid,
            depth=0,
            surface=None,
        )
        with pytest.raises(DelegationAttenuationError) as exc_adm:
            verify_attenuation_chain((unsurf_p, adm_key), now_mono_ns=now_ns)
        assert exc_adm.value.invariant_id == "AMEP_I2"

    mid_sess = DelegationStep(
        step_kind="session",
        credential_id=None,
        token_fingerprint_12=None,
        principal_id=pid,
        depth=1,
        surface=None,
    )
    adm_key_d2 = DelegationStep(
        step_kind="mcp_api_key",
        credential_id=uuid.uuid4(),
        token_fingerprint_12=fp,
        principal_id=pid,
        depth=2,
        surface="admin",
    )
    with pytest.raises(DelegationAttenuationError) as exc_mid_adm:
        verify_attenuation_chain((root_sess, mid_sess, adm_key_d2), now_mono_ns=now_ns)
    assert exc_mid_adm.value.invariant_id == "AMEP_I2"

    # Wrong-surface tools rejected across mcp_api_key, workflow_execution, and ephemeral_token
    for bad_surf, bad_tool in (
        ("agent", "read_doc"),
        ("docs", "create_ticket"),
        ("admin", "search_tickets"),
    ):
        bad_key = DelegationStep(
            step_kind="mcp_api_key",
            credential_id=uuid.uuid4(),
            token_fingerprint_12=fp,
            principal_id=pid,
            allowed_tools=frozenset({bad_tool}),
            depth=0,
            surface=bad_surf,
        )
        with pytest.raises(DelegationAttenuationError) as exc_st:
            verify_attenuation_chain((bad_key,), now_mono_ns=now_ns)
        assert exc_st.value.invariant_id == "AMEP_I4"

    wf_admin = DelegationStep(
        step_kind="workflow_execution",
        credential_id=None,
        token_fingerprint_12=None,
        principal_id=pid,
        depth=0,
        surface="admin",
    )
    with pytest.raises(DelegationAttenuationError) as exc_wfa:
        verify_attenuation_chain((wf_admin,), now_mono_ns=now_ns)
    assert exc_wfa.value.invariant_id == "AMEP_I2"

    wf_no_tools = DelegationStep(
        step_kind="workflow_execution",
        credential_id=None,
        token_fingerprint_12=None,
        principal_id=pid,
        allowed_tools=None,
        depth=0,
        surface="agent",
    )
    assert verify_attenuation_chain((wf_no_tools,), now_mono_ns=now_ns).surface == "agent"

    wf_bad_tool = DelegationStep(
        step_kind="workflow_execution",
        credential_id=None,
        token_fingerprint_12=None,
        principal_id=pid,
        allowed_tools=frozenset({"destructive_lifecycle"}),
        depth=0,
        surface="agent",
    )
    with pytest.raises(DelegationAttenuationError) as exc_wft:
        verify_attenuation_chain((wf_bad_tool,), now_mono_ns=now_ns)
    assert exc_wft.value.invariant_id == "AMEP_I4"

    eph_disjoint_docs = DelegationStep(
        step_kind="ephemeral_token",
        credential_id=uuid.uuid4(),
        token_fingerprint_12=fp,
        principal_id=pid,
        capability_mask=int(Capability.VIEW),
        allowed_tools=frozenset({"read_ticket"}),
        remaining_calls=3,
        issued_at_mono_ns=now_ns,
        expires_at_mono_ns=now_ns + 10_000_000_000,
        depth=0,
        surface="docs",
    )
    with pytest.raises(DelegationAttenuationError) as exc_disj:
        verify_attenuation_chain((eph_disjoint_docs,), now_mono_ns=now_ns)
    assert exc_disj.value.invariant_id == "AMEP_I4"


# ---------------------------------------------------------------------------
# 2. FastAPI Witness Guards: admin:read clamping, conflicts, fencing, timing
# ---------------------------------------------------------------------------


async def _assert_scope_workspace_header_fail_closed(
    app: FastAPI,
    client: httpx.AsyncClient,
    state_holder: dict[str, PrincipalContext],
    ids: tuple[uuid.UUID, uuid.UUID, uuid.UUID],
) -> None:
    """Verify raw X-KB-Scope-Workspace fails closed without session_factory and works with one."""
    admin_u, ws_a, ws_b = ids
    for label_p in (
        PrincipalContext(
            principal_id=admin_u,
            workspace_id=ws_a,
            token_scopes=("session",),
            aal_level=2,
            credential_boundary=None,
        ),
        PrincipalContext(
            principal_id=admin_u,
            workspace_id=ws_a,
            token_scopes=("session",),
            aal_level=2,
            credential_boundary=CredentialBoundary(
                scope_tier="global",
                surface="admin",
                workspace_allowlist=frozenset(),
                capability_mask=255,
                has_aal2_provenance=True,
            ),
        ),
    ):
        state_holder["p"] = label_p
        r_spoof = await client.get(
            "/api/v1/admin/read-check",
            headers={"X-KB-Scope-Workspace": str(ws_b)},
        )
        assert r_spoof.status_code == 403
        assert r_spoof.json()["code"] == "INSUFFICIENT_CAPABILITY"

        r_same = await client.get(
            "/api/v1/admin/read-check",
            headers={"X-KB-Scope-Workspace": str(ws_a)},
        )
        assert r_same.status_code == 200

        r_oversized = await client.get(
            "/api/v1/admin/read-check",
            headers={"X-KB-Scope-Workspace": "a" * 300},
        )
        assert r_oversized.status_code == 400
        assert r_oversized.json()["code"] == "VALIDATION_FAILED"

    ctrl_req: Any = type(
        "_CtrlReq",
        (),
        {
            "app": type("_App", (), {"state": type("_AppSt", (), {})()})(),
            "state": type("_St", (), {"scoped_workspace_id": ws_a})(),
            "headers": {"x-kb-scope-workspace": f"{ws_a}\r\nX-Inject: 1"},
        },
    )()
    with pytest.raises(ProblemException) as exc_ctrl:
        await _resolve_admin_witness_workspace_id(ctrl_req, state_holder["p"])
    assert exc_ctrl.value.status == 400
    assert exc_ctrl.value.code == "VALIDATION_FAILED"

    mismatch_state_req: Any = type(
        "_MismatchStateReq",
        (),
        {
            "app": type("_App", (), {"state": type("_AppSt", (), {})()})(),
            "state": type("_St", (), {"scoped_workspace_id": ws_a})(),
            "headers": {"x-kb-scope-workspace": str(ws_b)},
        },
    )()
    with pytest.raises(ProblemException) as exc_mismatch:
        await _resolve_admin_witness_workspace_id(mismatch_state_req, state_holder["p"])
    assert exc_mismatch.value.status == 403

    class _DummyResult:
        def scalar_one(self) -> bool:
            return True

    class _DummySession:
        async def execute(self, *_args: object, **_kwargs: object) -> _DummyResult:
            return _DummyResult()

    class _DummyAsyncCtx:
        async def __aenter__(self) -> _DummySession:
            return _DummySession()

        async def __aexit__(self, *_exc: object) -> None:
            return None

    class _DummySessionFactory:
        def session(self, _ctx: object) -> _DummyAsyncCtx:
            return _DummyAsyncCtx()

    app.state.session_factory = _DummySessionFactory()
    try:
        state_holder["p"] = PrincipalContext(
            principal_id=admin_u,
            workspace_id=ws_a,
            token_scopes=("session",),
            aal_level=2,
        )
        r_sf_ok = await client.get(
            "/api/v1/admin/read-check",
            headers={"X-KB-Scope-Workspace": str(ws_b)},
        )
        assert r_sf_ok.status_code == 200
    finally:
        delattr(app.state, "session_factory")


@pytest.mark.asyncio
async def test_guards_admin_scope_clamping_timing_floor_conflicts_and_fencing(
    db_session: AsyncSession,
) -> None:
    """Verify Spec C3 item 2 hardening across all FastAPI witness guards."""
    ws_a = await create_workspace(db_session, name="C3 Guard WS A")
    ws_b = await create_workspace(db_session, name="C3 Guard WS B")
    admin_u = await create_user(db_session, ws_a, handle="@c3_adm", display_name="C3 Admin")
    proj_a = await create_project(db_session, ws_a, identifier="C3A", created_by_id=admin_u)
    await add_role_binding(
        db_session, ws_a, admin_u, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await add_role_binding(
        db_session, ws_a, admin_u, role="PROJECT_ADMIN", scope_type="project", project_id=proj_a
    )
    iss_1 = await create_registered_object(
        db_session, ws_a, kind="issue", key="C3A-1", project_id=proj_a, created_by_id=admin_u
    )
    iss_2 = await create_registered_object(
        db_session, ws_a, kind="issue", key="C3A-2", project_id=proj_a, created_by_id=admin_u
    )
    await rebuild_era(db_session, ws_a)
    db_session.info["rls_tx_epoch"] = next_rls_tx_epoch()
    db_session.info["workspace_id"] = ws_a

    state_holder: dict[str, PrincipalContext] = {
        "p": PrincipalContext(
            principal_id=admin_u,
            workspace_id=ws_a,
            token_scopes=("admin:read",),
            aal_level=2,
        )
    }

    app = FastAPI()
    app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
    app.dependency_overrides[get_principal] = lambda: state_holder["p"]
    app.dependency_overrides[require_admin_aal2] = lambda: state_holder["p"]
    app.dependency_overrides[get_rls_session] = lambda: db_session

    @app.get("/api/v1/admin/read-check")
    async def _adm_amb(
        w: Annotated[LemmaWitness[AdminAal2Proven], Depends(require_admin_aal2_witness)],
    ) -> dict[str, Any]:
        return {"mask": w.capability_mask, "fencing": w.fencing_token, "ws": str(w.workspace_id)}

    @app.get("/api/v1/admin/tx-check")
    async def _adm_tx(
        w: Annotated[LemmaWitness[AdminAal2Proven], Depends(require_admin_aal2_tx_witness)],
    ) -> dict[str, Any]:
        return {"mask": w.capability_mask, "fencing": w.fencing_token, "ws": str(w.workspace_id)}

    @app.post("/objects/{object_id}")
    async def _mut_obj(
        object_id: uuid.UUID,
        w: Annotated[
            LemmaWitness[EditProven],
            Depends(require_capability_witness(Capability.EDIT, body_attr="target_id")),
        ],
    ) -> dict[str, Any]:
        w.assert_bound(
            principal_id=admin_u,
            workspace_id=ws_a,
            object_id=object_id,
            required_mask=int(Capability.EDIT),
            expected_fencing_token=w.fencing_token,
            session=db_session,
        )
        return {"oid": str(w.object_id), "fencing": w.fencing_token}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. admin:read clamps capability_mask to VIEW (1) with >= 25.0ms timing floor!
        t0 = time.monotonic()
        r_amb = await client.get(
            "/api/v1/admin/read-check",
            headers={"X-Kanban-Fencing-Token": "14"},
        )
        elapsed_amb_ms = (time.monotonic() - t0) * 1000.0
        assert r_amb.status_code == 200
        assert r_amb.json()["mask"] == int(Capability.VIEW)
        assert r_amb.json()["fencing"] == 14
        assert elapsed_amb_ms >= 24.0

        t1 = time.monotonic()
        r_tx = await client.get("/api/v1/admin/tx-check?fencing_token=21")
        elapsed_tx_ms = (time.monotonic() - t1) * 1000.0
        assert r_tx.status_code == 200
        assert r_tx.json()["mask"] == int(Capability.VIEW)
        assert r_tx.json()["fencing"] == 21
        assert elapsed_tx_ms >= 24.0

        # Empty token_scopes=() fails closed to Capability.NONE (0); admin:write clamps out DELETE
        state_holder["p"] = PrincipalContext(
            principal_id=admin_u, workspace_id=ws_a, token_scopes=(), aal_level=2
        )
        assert (await client.get("/api/v1/admin/read-check")).json()["mask"] == 0
        state_holder["p"] = PrincipalContext(
            principal_id=admin_u, workspace_id=ws_a, token_scopes=("admin:write",), aal_level=2
        )
        assert (await client.get("/api/v1/admin/tx-check")).json()["mask"] == 127

        # 2. credential_boundary.allows_workspace enforced in both admin witness guards
        state_holder["p"] = PrincipalContext(
            principal_id=admin_u,
            workspace_id=ws_a,
            token_scopes=("session",),
            aal_level=2,
            credential_boundary=CredentialBoundary(
                scope_tier="workspace",
                surface="admin",
                workspace_allowlist=frozenset({ws_a}),
                capability_mask=255,
                has_aal2_provenance=True,
            ),
        )
        r_bad_ws_hdr = await client.get(
            "/api/v1/admin/read-check",
            headers={"X-KB-Scope-Workspace": str(ws_b)},
        )
        assert r_bad_ws_hdr.status_code == 403
        assert r_bad_ws_hdr.json()["code"] == "CREDENTIAL_SCOPE_VIOLATION"

        r_malformed_ws_hdr = await client.get(
            "/api/v1/admin/read-check",
            headers={"X-KB-Scope-Workspace": "not-a-uuid"},
        )
        assert r_malformed_ws_hdr.status_code == 400

        db_session.info["workspace_id"] = ws_b
        try:
            r_tx_bad_ws = await client.get("/api/v1/admin/tx-check")
            assert r_tx_bad_ws.status_code == 403
            assert r_tx_bad_ws.json()["code"] == "CREDENTIAL_SCOPE_VIOLATION"
        finally:
            db_session.info["workspace_id"] = ws_a

        scoped_req: Any = type(
            "_ScopedReq",
            (),
            {
                "app": type("_App", (), {"state": type("_AppSt", (), {})()})(),
                "state": type("_St", (), {"scoped_workspace_id": ws_b})(),
                "headers": {},
            },
        )()
        with pytest.raises(ProblemException) as exc_bws:
            await _resolve_admin_witness_workspace_id(scoped_req, state_holder["p"])
        assert exc_bws.value.status == 403
        assert (await _resolve_admin_witness_workspace_id(None, state_holder["p"])) == ws_a

        await _assert_scope_workspace_header_fail_closed(
            app, client, state_holder, (admin_u, ws_a, ws_b)
        )

        # 3. Conflicting path/query/body object IDs rejected 422; matching IDs & fencing succeed
        state_holder["p"] = PrincipalContext(
            principal_id=admin_u, workspace_id=ws_a, token_scopes=("session",), aal_level=2
        )
        r_conflict_q = await client.post(
            f"/objects/{iss_1}?object_id={iss_2}",
            json={"target_id": str(iss_1)},
        )
        assert r_conflict_q.status_code == 422
        assert r_conflict_q.json()["code"] == "VALIDATION_FAILED"

        r_conflict_body = await client.post(
            f"/objects/{iss_1}",
            json={"target_id": str(iss_2)},
        )
        assert r_conflict_body.status_code == 422

        r_conflict_obj_key = await client.post(
            f"/objects/{iss_1}",
            json={"object_id": str(iss_2)},
        )
        assert r_conflict_obj_key.status_code == 422

        r_conflict_malformed = await client.post(
            f"/objects/{iss_1}",
            json={"target_id": "not-a-uuid"},
        )
        assert r_conflict_malformed.status_code == 422

        r_conflict_fencing = await client.post(
            f"/objects/{iss_1}",
            headers={"X-Kanban-Fencing-Token": "5"},
            json={"target_id": str(iss_1), "fencing_token": 6},
        )
        assert r_conflict_fencing.status_code == 422

        for bad_ft in (-1, True, "abc"):
            r_bad_ft = await client.post(
                f"/objects/{iss_1}",
                json={"target_id": str(iss_1), "fencing_token": bad_ft},
            )
            assert r_bad_ft.status_code == 422

        r_consistent = await client.post(
            f"/objects/{iss_1}?object_id={iss_1}&fencing_token=33",
            headers={"X-KB-Fencing-Token": "33"},
            json={"target_id": str(iss_1), "fencing_token": 33},
        )
        assert r_consistent.status_code == 200
        assert r_consistent.json() == {"oid": str(iss_1), "fencing": 33}

    # Direct helper edge cases
    class _GetOnlyQuery:
        def get(self, key: str) -> str | None:
            return str(iss_1) if key == "object_id" else None

    custom_req: Any = type(
        "_CustomReq",
        (),
        {
            "path_params": {"object_id": _UuidSubclass(bytes=iss_1.bytes)},
            "query_params": _GetOnlyQuery(),
            "headers": {"x-kanban-fencing-token": "12"},
            "state": type("_St", (), {"fencing_token": 12})(),
            "method": "POST",
        },
    )()
    extracted_id = await _extract_target_object_id(
        custom_req,
        object_param="object_id",
        body_attr=None,
    )
    assert type(extracted_id) is uuid.UUID
    assert extracted_id == iss_1
    assert await _extract_fencing_token(custom_req) == 12
    assert _collect_query_values(None, "object_id") == []
    assert _collect_header_fencing_tokens(object()) == []

    none_q_req: Any = type(
        "_NoneQReq",
        (),
        {
            "path_params": {"object_id": str(iss_1)},
            "query_params": object(),
            "headers": {"content-type": "application/json"},
            "method": "POST",
        },
    )()
    assert (
        await _extract_target_object_id(
            none_q_req,
            object_param="object_id",
            body_attr=None,
        )
        == iss_1
    )
    bool_body_req: Any = type(
        "_BoolBodyReq",
        (),
        {
            "path_params": {},
            "query_params": {},
            "state": type("_St", (), {"_witness_cached_json": {"target_id": True}})(),
        },
    )()
    with pytest.raises(ProblemException) as exc_404:
        await _extract_target_object_id(
            bool_body_req,
            object_param="object_id",
            body_attr="target_id",
        )
    assert exc_404.value.status == 404


# ---------------------------------------------------------------------------
# 3. Witness Hardening: non-ASCII, strict agent, None-promotion, replay, CONJ
# ---------------------------------------------------------------------------


def test_witness_non_ascii_strict_agent_replay_conj_and_none_promotion() -> None:
    """Verify Spec C3 item 3 hardening across witness.py."""
    pid = uuid.uuid4()
    aid = uuid.uuid4()
    ws_id = uuid.uuid4()
    oid = uuid.uuid4()
    proj_id = uuid.uuid4()
    fp_main = fingerprint_token_12("tok-main")
    fp_other = fingerprint_token_12("tok-other")
    unicode_req = "req-caf\u00e9-\u65e5\u672c\u8a9e-\U0001f512"

    # 1. Non-ASCII request_id compares cleanly in assert_bound and combine_witnesses (no TypeError)
    w_uni: LemmaWitness[EditProven] = _mint_witness(
        lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
        principal_id=_UuidSubclass(bytes=pid.bytes),
        agent_principal_id=_UuidSubclass(bytes=aid.bytes),
        workspace_id=ws_id,
        object_id=oid,
        capability_mask=int(Capability.VIEW | Capability.EDIT),
        fencing_token=9,
        rls_tx_epoch=77,
        request_id=unicode_req,
        issued_at_mono_ns=5_000,
        ttl_ns=1_000,
        delegation_depth=2,
        surface="agent",
        project_allowlist=frozenset({_UuidSubclass(bytes=proj_id.bytes)}),
        allowed_tools=frozenset({"read_ticket", "update_ticket"}),
        remaining_calls=12,
        token_fingerprint_12=fp_main,
    )
    w_uni.assert_bound(
        principal_id=_UuidSubclass(bytes=pid.bytes),
        agent_principal_id=_UuidSubclass(bytes=aid.bytes),
        workspace_id=_UuidSubclass(bytes=ws_id.bytes),
        object_id=_UuidSubclass(bytes=oid.bytes),
        project_id=_UuidSubclass(bytes=proj_id.bytes),
        required_mask=int(Capability.EDIT),
        expected_fencing_token=9,
        session=_TxSession({"rls_tx_epoch": 77}),
        request_id=unicode_req,
        expected_lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
        expected_spec_sha256=w_uni.spec_sha256,
        now_mono_ns=5_100,
    )
    with pytest.raises(WitnessBindingError, match="request_id"):
        w_uni.assert_bound(
            principal_id=pid,
            agent_principal_id=aid,
            request_id="req-ascii-different",
            now_mono_ns=5_100,
        )
    with pytest.raises(WitnessBindingError, match="request_id"):
        w_uni.assert_bound(
            principal_id=pid,
            agent_principal_id=aid,
            request_id="bad\ud800surrogate",
            now_mono_ns=5_100,
        )

    # 2. Strict agent_principal_id matching by default (OBO witness fails when agent omitted!)
    with pytest.raises(WitnessBindingError, match="agent_principal_id"):
        w_uni.assert_bound(principal_id=pid, now_mono_ns=5_100)
    w_uni.assert_bound(principal_id=pid, require_agent_match=False, now_mono_ns=5_100)
    with pytest.raises(WitnessBindingError, match="agent_principal_id"):
        w_uni.assert_bound(
            principal_id=pid,
            agent_principal_id=uuid.uuid4(),
            require_agent_match=False,
            now_mono_ns=5_100,
        )

    # 3. expected_lemma_id, expected_spec_sha256, non-UUID arguments, and boolean flags
    with pytest.raises(WitnessBindingError, match="lemma_id"):
        w_uni.assert_bound(
            principal_id=pid,
            agent_principal_id=aid,
            expected_lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
            now_mono_ns=5_100,
        )
    with pytest.raises(WitnessBindingError, match="spec_sha256"):
        w_uni.assert_bound(
            principal_id=pid,
            agent_principal_id=aid,
            expected_spec_sha256="0" * 64,
            now_mono_ns=5_100,
        )
    bad_bool: Any = 1
    with pytest.raises(WitnessBindingError, match="booleans"):
        w_uni.assert_bound(
            principal_id=pid,
            agent_principal_id=aid,
            consume_nonce=bad_bool,
            now_mono_ns=5_100,
        )
    with pytest.raises(WitnessBindingError, match="expected_fencing_token"):
        w_uni.assert_bound(
            principal_id=pid,
            agent_principal_id=aid,
            expected_fencing_token=True,
            now_mono_ns=5_100,
        )
    bad_uuid: Any = "not-uuid"
    for bad_field in ("principal_id", "workspace_id", "object_id", "project_id"):
        kwargs_uuid: dict[str, Any] = {
            "principal_id": pid,
            "agent_principal_id": aid,
            "now_mono_ns": 5_100,
            bad_field: bad_uuid,
        }
        with pytest.raises(WitnessBindingError, match="must be a uuid"):
            w_uni.assert_bound(**kwargs_uuid)

    # 4. session.in_transaction required callable returning True
    no_tx_sess: Any = _NoInTxSession({"rls_tx_epoch": 77})
    with pytest.raises(WitnessBindingError, match="callable in_transaction"):
        w_uni.assert_bound(
            principal_id=pid,
            agent_principal_id=aid,
            session=no_tx_sess,
            now_mono_ns=5_100,
        )
    non_bool_sess: Any = _NonBoolInTxSession({"rls_tx_epoch": 77})
    with pytest.raises(WitnessBindingError, match="no active transaction"):
        w_uni.assert_bound(
            principal_id=pid,
            agent_principal_id=aid,
            session=non_bool_sess,
            now_mono_ns=5_100,
        )

    # 5. One-shot consume_nonce replay protection (including slot-cloning resistance)
    w_once = _mint_witness(
        lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
        principal_id=pid,
        workspace_id=ws_id,
        object_id=None,
        capability_mask=int(Capability.ALL),
        request_id=unicode_req,
        issued_at_mono_ns=5_000,
        ttl_ns=1_000,
    )
    slot_clone = object.__new__(LemmaWitness)
    for slot_name in w_once.__slots__:
        object.__setattr__(slot_clone, slot_name, getattr(w_once, slot_name))

    w_once.assert_bound(principal_id=pid, now_mono_ns=5_100, consume_nonce=True)
    with pytest.raises(WitnessBindingError, match="already been consumed"):
        w_once.assert_bound(principal_id=pid, now_mono_ns=5_100, consume_nonce=False)
    with pytest.raises(WitnessBindingError, match="already been consumed"):
        w_once.assert_bound(principal_id=pid, now_mono_ns=5_100, consume_nonce=True)
    with pytest.raises(WitnessBindingError, match="already been consumed"):
        slot_clone.assert_bound(principal_id=pid, now_mono_ns=5_100)

    # 6. combine_witnesses forbids None-promotion on rls_tx_epoch, workspace_id, object_id, fencing
    w_unbound: LemmaWitness[AdminAal2Proven] = _mint_witness(
        lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
        principal_id=pid,
        agent_principal_id=aid,
        workspace_id=None,
        object_id=None,
        capability_mask=int(Capability.ALL),
        fencing_token=None,
        rls_tx_epoch=None,
        request_id=unicode_req,
        issued_at_mono_ns=5_000,
        ttl_ns=1_000,
    )
    for conj_pair in ((w_unbound, w_uni), (w_uni, w_unbound)):
        conj_np = combine_witnesses(conj_pair[0], conj_pair[1], now_mono_ns=5_100)
        assert conj_np.workspace_id is None
        assert conj_np.object_id is None
        assert conj_np.rls_tx_epoch is None
        assert conj_np.fencing_token is None
        assert conj_np.surface == "agent"
        assert conj_np.delegation_depth == 2
        assert conj_np.remaining_calls == 12
        assert conj_np.project_allowlist == frozenset({proj_id})
        assert conj_np.allowed_tools == frozenset({"read_ticket", "update_ticket"})
        assert conj_np.token_fingerprint_12 == fp_main
        with pytest.raises(WitnessBindingError, match="workspace_id"):
            conj_np.assert_bound(
                principal_id=pid, agent_principal_id=aid, workspace_id=ws_id, now_mono_ns=5_100
            )
        with pytest.raises(WitnessBindingError, match="object_id"):
            conj_np.assert_bound(
                principal_id=pid, agent_principal_id=aid, object_id=oid, now_mono_ns=5_100
            )
        with pytest.raises(WitnessBindingError, match="not bound to an rls_tx_epoch"):
            conj_np.assert_bound(
                principal_id=pid,
                agent_principal_id=aid,
                session=_TxSession({"rls_tx_epoch": 77}),
                now_mono_ns=5_100,
            )
        with pytest.raises(WitnessBindingError, match="fencing_token"):
            conj_np.assert_bound(
                principal_id=pid,
                agent_principal_id=aid,
                expected_fencing_token=9,
                now_mono_ns=5_100,
            )

    # Nested CONJ(CONJ(A,B),C) preserves matching concrete bindings & narrows attenuation sets
    w_del: LemmaWitness[AttenuatedDelegationProven] = _mint_witness(
        lemma_id="INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
        principal_id=pid,
        agent_principal_id=aid,
        workspace_id=ws_id,
        object_id=oid,
        capability_mask=int(Capability.VIEW),
        fencing_token=9,
        rls_tx_epoch=77,
        request_id=unicode_req,
        issued_at_mono_ns=5_000,
        ttl_ns=1_000,
        delegation_depth=3,
        surface="agent",
        project_allowlist=frozenset({proj_id, uuid.uuid4()}),
        allowed_tools=frozenset({"read_ticket"}),
        remaining_calls=4,
        token_fingerprint_12=fp_main,
    )
    conj_12 = combine_witnesses(w_uni, w_del, now_mono_ns=5_100)
    w_view: LemmaWitness[ViewProven] = _mint_witness(
        lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
        principal_id=pid,
        agent_principal_id=aid,
        workspace_id=ws_id,
        object_id=oid,
        capability_mask=int(Capability.VIEW),
        fencing_token=9,
        rls_tx_epoch=77,
        request_id=unicode_req,
        issued_at_mono_ns=5_000,
        ttl_ns=1_000,
    )
    conj_nested = combine_witnesses(conj_12, w_view, now_mono_ns=5_100)
    assert conj_nested.workspace_id == ws_id
    assert conj_nested.object_id == oid
    assert conj_nested.rls_tx_epoch == 77
    assert conj_nested.fencing_token == 9
    assert conj_nested.delegation_depth == 3
    assert conj_nested.remaining_calls == 4
    assert conj_nested.allowed_tools == frozenset({"read_ticket"})
    assert conj_nested.project_allowlist == frozenset({proj_id})

    # Conflicting surface or token_fingerprint_12 in combine_witnesses fails closed
    w_docs = _mint_witness(
        lemma_id="INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
        principal_id=pid,
        agent_principal_id=aid,
        workspace_id=ws_id,
        object_id=None,
        capability_mask=1,
        request_id=unicode_req,
        issued_at_mono_ns=5_000,
        ttl_ns=1_000,
        surface="docs",
    )
    with pytest.raises(WitnessBindingError, match="conflicting surface"):
        combine_witnesses(w_uni, w_docs, now_mono_ns=5_100)

    w_diff_fp = _mint_witness(
        lemma_id="INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
        principal_id=pid,
        agent_principal_id=aid,
        workspace_id=ws_id,
        object_id=None,
        capability_mask=1,
        request_id=unicode_req,
        issued_at_mono_ns=5_000,
        ttl_ns=1_000,
        token_fingerprint_12=fp_other,
    )
    with pytest.raises(WitnessBindingError, match="conflicting token_fingerprint_12"):
        combine_witnesses(w_uni, w_diff_fp, now_mono_ns=5_100)

    # 7. _mint_witness rejects unregistered lemma_id (even with spec_sha256!) & bad CONJ(...)
    for bad_lid in (
        "UNREGISTERED_CUSTOM_LEMMA",
        "CONJ()",
        "CONJ(LEM_ADMIN_ROUTE_AAL2_TOTALITY)",
        "CONJ(LEM_ADMIN_ROUTE_AAL2_TOTALITY,UNKNOWN_RIGHT)",
        "CONJ(LEM_ADMIN_ROUTE_AAL2_TOTALITY,LEM_ADMIN_ROUTE_AAL2_TOTALITY,EXTRA)",
        "CONJ()bad,LEM_ADMIN_ROUTE_AAL2_TOTALITY)",
        "CONJ((LEM_ADMIN_ROUTE_AAL2_TOTALITY,LEM_ADMIN_ROUTE_AAL2_TOTALITY)",
    ):
        with pytest.raises(WitnessForgeryError):
            _mint_witness(
                lemma_id=bad_lid,
                spec_sha256="a" * 64,
                principal_id=pid,
                workspace_id=None,
                object_id=None,
                capability_mask=1,
                request_id="r",
            )
    assert _expected_spec_sha256_for_lemma_id("LEM_ADMIN_ROUTE_AAL2_TOTALITY", _depth=20) is None
    with pytest.raises(WitnessForgeryError, match="canonical catalog digest"):
        _mint_witness(
            lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
            spec_sha256="0" * 64,
            principal_id=pid,
            workspace_id=None,
            object_id=None,
            capability_mask=1,
            request_id="r",
        )

    for bad_kwargs in (
        {"lemma_id": 123},
        {"request_id": 123},
        {"request_id": "surr\ud800"},
        {"rls_tx_epoch": "surr\ud800"},
        {"principal_id": None},
        {"principal_id": "not-a-uuid"},
        {"delegation_depth": -1},
        {"surface": "invalid"},
        {"project_allowlist": "not-frozenset"},
        {"project_allowlist": frozenset({None})},
        {"allowed_tools": "not-frozenset"},
        {"allowed_tools": frozenset({123})},
        {"allowed_tools": frozenset({"bad\ud800"})},
        {"remaining_calls": -1},
        {"token_fingerprint_12": "NOTHEX"},
    ):
        merged: dict[str, Any] = {
            "lemma_id": "LEM_ADMIN_ROUTE_AAL2_TOTALITY",
            "principal_id": pid,
            "workspace_id": None,
            "object_id": None,
            "capability_mask": 1,
            "request_id": "r",
            **bad_kwargs,
        }
        with pytest.raises(WitnessForgeryError):
            _mint_witness(**merged)


def test_witness_nonce_replay_ledger_eviction_and_capacity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify replay ledger prunes expired entries and fails closed when saturated by live ones."""
    monkeypatch.setattr(witness_mod, "_MAX_TRACKED_NONCES", 2)
    witness_mod._CONSUMED_WITNESS_NONCES.clear()  # noqa: SLF001
    try:
        pid = uuid.uuid4()
        w1 = _mint_witness(
            lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
            principal_id=pid,
            workspace_id=None,
            object_id=None,
            capability_mask=1,
            request_id="r1",
            issued_at_mono_ns=1_000,
            ttl_ns=100,
        )
        w2 = _mint_witness(
            lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
            principal_id=pid,
            workspace_id=None,
            object_id=None,
            capability_mask=1,
            request_id="r2",
            issued_at_mono_ns=2_000,
            ttl_ns=MAX_WITNESS_TTL_NS,
        )
        w3 = _mint_witness(
            lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
            principal_id=pid,
            workspace_id=None,
            object_id=None,
            capability_mask=1,
            request_id="r3",
            issued_at_mono_ns=2_000,
            ttl_ns=MAX_WITNESS_TTL_NS,
        )
        w4 = _mint_witness(
            lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
            principal_id=pid,
            workspace_id=None,
            object_id=None,
            capability_mask=1,
            request_id="r4",
            issued_at_mono_ns=2_000,
            ttl_ns=MAX_WITNESS_TTL_NS,
        )
        w1.assert_bound(principal_id=pid, now_mono_ns=1_050, consume_nonce=True)
        w2.assert_bound(principal_id=pid, now_mono_ns=2_050, consume_nonce=True)
        w3.assert_bound(principal_id=pid, now_mono_ns=2_050, consume_nonce=True)
        with pytest.raises(WitnessBindingError, match="capacity exceeded"):
            w4.assert_bound(principal_id=pid, now_mono_ns=2_050, consume_nonce=True)
    finally:
        witness_mod._CONSUMED_WITNESS_NONCES.clear()  # noqa: SLF001


# ---------------------------------------------------------------------------
# 4. Receipt Hardening: HMAC length-prefix/fail-closed, TTL, mask<=255, secrets
# ---------------------------------------------------------------------------


def test_receipts_hmac_length_prefix_ttl_constants_invariants_and_encoded_secrets() -> None:
    """Verify Spec C3 item 4 hardening across receipts.py."""
    root_sha, reflected_sha, _ = get_cached_catalog_digest_meta()
    kek = bytes(range(32))
    ws_id = uuid.uuid4()
    now_s = int(time.time())

    # 1. Length-prefixed HMAC defeats boundary-shift / None-vs-empty collisions
    dig_a = "a" * 64
    hmac_shift_1 = _compute_receipt_hmac(
        master_kek=kek, receipt_sha256=dig_a, workspace_id="ws-a", receipt_key_id="bc"
    )
    hmac_shift_2 = _compute_receipt_hmac(
        master_kek=kek, receipt_sha256=dig_a, workspace_id="ws-ab", receipt_key_id="c"
    )
    assert hmac_shift_1 != hmac_shift_2

    hmac_none = _compute_receipt_hmac(
        master_kek=kek, receipt_sha256=dig_a, workspace_id=None, receipt_key_id=None
    )
    hmac_empty = _compute_receipt_hmac(
        master_kek=kek, receipt_sha256=dig_a, workspace_id="", receipt_key_id=""
    )
    assert hmac_none != hmac_empty

    assert (
        _verify_receipt_hmac(
            {"receipt_hmac_sha256": "a" * 64, "workspace_id": "ws\x00bad"},
            raw_sha=dig_a,
            master_kek=kek,
        )
        is False
    )
    assert (
        _verify_receipt_hmac(
            {
                "receipt_hmac_sha256": "a" * 64,
                "workspace_id": str(ws_id),
                "receipt_key_id": "k\x00",
            },
            raw_sha=dig_a,
            master_kek=kek,
        )
        is False
    )

    # 2. Signed receipt fails closed when master_kek=None (default require_hmac=True)
    signed = build_lemma_proof_receipt(
        theorem_id="THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK",
        discharged_lemmas=("LEM_RLS_RESTRICTIVE_ISOLATION_AND_SYMMETRY",),
        spec_tree_sha256=root_sha,
        verdict="PROVEN",
        failed_lemma=None,
        workspace_id=ws_id,
        capability_mask=255,
        master_kek=kek,
        master_kek_kid="kid-prod-1",
        issued_at_unix_s=now_s,
        reflected_constants_sha256=reflected_sha,
    )
    s_dict = signed.to_dict()
    assert LemmaProofReceiptOut.from_receipt(signed).issued_at_unix_s == now_s
    assert verify_lemma_proof_receipt(s_dict) is False
    assert verify_lemma_proof_receipt(s_dict, master_kek=None) is False
    bad_req_hmac: Any = "yes"
    assert verify_lemma_proof_receipt(s_dict, require_hmac=bad_req_hmac) is False
    assert (
        verify_lemma_proof_receipt(
            s_dict,
            master_kek=kek,
            expected_workspace_id=ws_id,
            max_age_s=60,
            now_unix_s=now_s + 30,
            verify_reflected_constants=True,
        )
        is True
    )
    assert (
        verify_lemma_proof_receipt(
            s_dict,
            master_kek=kek,
            max_age_s=120,
            expected_reflected_constants_sha256=reflected_sha,
        )
        is True
    )

    # Unsigned receipt with require_hmac=True or forged receipt_key_id-only fails closed
    unsigned = build_lemma_proof_receipt(
        theorem_id="THM_UNSIGNED",
        discharged_lemmas=("LEM_A",),
        spec_tree_sha256=root_sha,
        verdict="PROVEN",
    )
    u_dict = unsigned.to_dict()
    assert verify_lemma_proof_receipt(u_dict) is True
    assert verify_lemma_proof_receipt(u_dict, require_hmac=True) is False
    kid_only = {**u_dict, "receipt_key_id": "kid-orphan"}
    kid_only["receipt_sha256"] = _compute_receipt_sha256(kid_only)
    assert verify_lemma_proof_receipt(kid_only) is False
    assert verify_lemma_proof_receipt(kid_only, require_hmac=False) is False

    # 3. TTL max_age_s & reflected_constants_sha256 failure branches
    assert verify_lemma_proof_receipt(u_dict, max_age_s=60, now_unix_s=now_s) is False
    assert (
        verify_lemma_proof_receipt(s_dict, master_kek=kek, max_age_s=60, now_unix_s=now_s + 61)
        is False
    )
    assert (
        verify_lemma_proof_receipt(s_dict, master_kek=kek, max_age_s=60, now_unix_s=now_s - 1)
        is False
    )
    for bad_age in (-1, True, float("nan"), "60"):
        bad_age_any: Any = bad_age
        assert (
            verify_lemma_proof_receipt(
                s_dict,
                master_kek=kek,
                max_age_s=bad_age_any,
                now_unix_s=now_s,
            )
            is False
        )
    for bad_now in (True, float("inf"), "now"):
        bad_now_any: Any = bad_now
        assert (
            verify_lemma_proof_receipt(
                s_dict,
                master_kek=kek,
                max_age_s=60,
                now_unix_s=bad_now_any,
            )
            is False
        )
    bad_vrc: Any = "yes"
    assert (
        verify_lemma_proof_receipt(s_dict, master_kek=kek, verify_reflected_constants=bad_vrc)
        is False
    )
    assert verify_lemma_proof_receipt(u_dict, verify_reflected_constants=True) is False
    assert (
        verify_lemma_proof_receipt(
            s_dict, master_kek=kek, expected_reflected_constants_sha256="f" * 64
        )
        is False
    )
    assert (
        verify_lemma_proof_receipt(
            s_dict, master_kek=kek, expected_reflected_constants_sha256="not-hex"
        )
        is False
    )

    # 4. capability_mask <= 255, non-empty receipt_id, PROVEN iff failed_lemma is None,
    #    and NUL/control chars in receipt_key_id/workspace_id rejected at build AND verify time!
    invalid_build_cases: list[dict[str, Any]] = [
        {"capability_mask": 256},
        {"receipt_id": ""},
        {"receipt_id": "   "},
        {"receipt_id": "id\x00nul"},
        {"receipt_id": 12345},
        {"theorem_id": "   "},
        {"verdict": "PROVEN", "failed_lemma": "LEM_SHOULD_BE_NONE"},
        {"verdict": "COUNTEREXAMPLE", "failed_lemma": None},
        {"verdict": "UNVERIFIED", "failed_lemma": "   "},
        {"workspace_id": "ws\x00injected"},
        {"workspace_id": "ws\r\ninjected"},
        {"workspace_id": "ws\x85c1"},
        {"workspace_id": "ws\u202ebidi"},
        {"workspace_id": "   "},
        {"workspace_id": 999},
        {"master_kek": kek, "master_kek_kid": "kid\x00shift"},
        {"master_kek": kek, "master_kek_kid": "kid\nnewline"},
        {"master_kek": kek, "master_kek_kid": ""},
        {"issued_at_unix_s": -1},
        {"issued_at_unix_s": True},
        {"reflected_constants_sha256": "not-64-hex"},
        {"spec_tree_sha256": 12345},
    ]
    for case_patch in invalid_build_cases:
        call_kwargs: dict[str, Any] = {
            "theorem_id": "THM_VALID",
            "discharged_lemmas": ("LEM_A",),
            "spec_tree_sha256": root_sha,
            "verdict": "PROVEN",
            **case_patch,
        }
        with pytest.raises(ReceiptValidationError):
            build_lemma_proof_receipt(**call_kwargs)

    for tamper_patch in (
        {"capability_mask": 256},
        {"receipt_id": "   "},
        {"verdict": "PROVEN", "failed_lemma": "LEM_X"},
        {"verdict": "COUNTEREXAMPLE", "failed_lemma": None},
        {"workspace_id": "ws\x00nul"},
        {"receipt_key_id": "kid\x00nul", "receipt_hmac_sha256": "a" * 64},
        {"receipt_hmac_sha256": "not-64-hex"},
        {"issued_at_unix_s": -5},
        {"reflected_constants_sha256": "bad"},
    ):
        tampered = {**u_dict, **tamper_patch}
        tampered["receipt_sha256"] = _compute_receipt_sha256(tampered)
        assert verify_lemma_proof_receipt(tampered, require_hmac=False) is False

    cex_rec = build_lemma_proof_receipt(
        theorem_id="THM_CEX",
        discharged_lemmas=(),
        failed_lemma="INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
        spec_tree_sha256=root_sha,
        verdict="COUNTEREXAMPLE",
    )
    assert verify_lemma_proof_receipt(cex_rec.to_dict()) is True

    # 5. Expanded _SENSITIVE_KEY_NAMES pre-redaction preserves safe receipt token keys
    nested_payload = {
        "X-API-Key": _syn("custom-", "key-value"),
        "x-kb-subject-token": _syn("sub-", "tok-val"),
        "csrf-token": _syn("csrf-", "val-99"),
        "__Host-kb_csrf": _syn("host-", "csrf-val"),
        "master_kek": _syn("raw-", "kek-material"),
        "auth_pepper": _syn("raw-", "pepper-material"),
        "db_password": _syn("super-", "secret-pw"),
        "oauth_client_secret": _syn("oauth-", "sec-1"),
        "fencing_token": 42,
        "credential_fingerprint_12": fingerprint_token_12("fp-safe"),
    }
    redacted = redact_sensitive_payload(nested_payload)
    assert redacted["X-API-Key"] == "[REDACTED:SENSITIVE_KEY]"
    assert redacted["x-kb-subject-token"] == "[REDACTED:SENSITIVE_KEY]"
    assert redacted["csrf-token"] == "[REDACTED:SENSITIVE_KEY]"
    assert redacted["__Host-kb_csrf"] == "[REDACTED:SENSITIVE_KEY]"
    assert redacted["master_kek"] == "[REDACTED:SENSITIVE_KEY]"
    assert redacted["auth_pepper"] == "[REDACTED:SENSITIVE_KEY]"
    assert redacted["db_password"] == "[REDACTED:SENSITIVE_KEY]"
    assert redacted["oauth_client_secret"] == "[REDACTED:SENSITIVE_KEY]"
    assert redacted["fencing_token"] == 42
    assert redacted["credential_fingerprint_12"] == fingerprint_token_12("fp-safe")

    # 6. URL-encoded and Base64/Base64URL-encoded verdict_nonce and extra_secrets detection
    long_nonce = _syn("nonce/", "alpha+beta=99?x y")
    long_extra = _syn("extra_", "secret/token+v1=ok")
    encoded_samples = (
        urllib.parse.quote(long_nonce, safe=""),
        urllib.parse.quote(long_nonce, safe="").lower(),
        urllib.parse.quote(urllib.parse.quote(long_nonce, safe=""), safe=""),
        urllib.parse.quote_plus(long_nonce, safe=""),
        base64.b64encode(long_nonce.encode()).decode("ascii"),
        base64.b64encode(long_nonce.encode()).decode("ascii").rstrip("="),
        base64.urlsafe_b64encode(long_extra.encode()).decode("ascii").rstrip("="),
    )
    for sample in encoded_samples:
        rec_scrubbed = build_lemma_proof_receipt(
            theorem_id="THM_ENCODED_SCRUB",
            discharged_lemmas=("LEM_A",),
            spec_tree_sha256=root_sha,
            verdict="PROVEN",
            request_id=f"req:{sample}",
            verdict_nonce=long_nonce,
            extra_secrets=(long_extra,),
        )
        assert sample not in str(rec_scrubbed.request_id)
        assert "[REDACTED:" in str(rec_scrubbed.request_id)

    # Short (< 6 char) secret or embedded unaligned base64/percent-hex secret fails closed!
    short_nonce = _syn("v", "n", "-7?")
    pct_hex_short = "".join(f"%{b:02x}" for b in short_nonce.encode("utf-8"))
    b64_short = base64.b64encode(short_nonce.encode("utf-8")).decode("ascii").rstrip("=")
    b64url_embedded = (
        base64.urlsafe_b64encode(f"hdr:{short_nonce}:end".encode()).decode("ascii").rstrip("=")
    )
    b64_url_wrapped = (
        base64.b64encode(urllib.parse.quote(short_nonce, safe="").encode("ascii"))
        .decode("ascii")
        .rstrip("=")
    )

    for smuggled in (pct_hex_short, b64_short, b64url_embedded, b64_url_wrapped):
        with pytest.raises(ReceiptValidationError) as exc_enc:
            build_lemma_proof_receipt(
                theorem_id="THM_SMUGGLED",
                discharged_lemmas=("LEM_A",),
                spec_tree_sha256=root_sha,
                verdict="PROVEN",
                request_id=f"smuggle-{smuggled}",
                verdict_nonce=short_nonce,
            )
        assert exc_enc.value.code == "RECEIPT_SECRET_FORBIDDEN"

        forged_enc = {**u_dict, "request_id": f"smuggle-{smuggled}"}
        forged_enc["receipt_sha256"] = _compute_receipt_sha256(forged_enc)
        assert verify_lemma_proof_receipt(forged_enc, verdict_nonce=short_nonce) is False

    # 7. Pydantic LemmaProofReceiptOut wire serialization roundtrip & null-downgrade tamper fail
    pyd_unauthenticated = LemmaProofReceiptOut.from_receipt(unsigned).model_dump()
    assert pyd_unauthenticated["issued_at_unix_s"] is None
    assert pyd_unauthenticated["reflected_constants_sha256"] is None
    assert verify_lemma_proof_receipt(pyd_unauthenticated) is True

    pyd_signed = LemmaProofReceiptOut.from_receipt(signed).model_dump()
    assert (
        verify_lemma_proof_receipt(
            pyd_signed,
            master_kek=kek,
            max_age_s=60.0,
            now_unix_s=float(now_s + 20),
            verify_reflected_constants=True,
        )
        is True
    )
    assert (
        verify_lemma_proof_receipt({**pyd_signed, "issued_at_unix_s": None}, master_kek=kek)
        is False
    )
    assert (
        verify_lemma_proof_receipt(
            {**pyd_signed, "reflected_constants_sha256": None},
            master_kek=kek,
        )
        is False
    )


def test_receipts_urlencoded_b64_and_pad_len_1_regression() -> None:
    """Reject URL-encoded Base64 caller secrets across unquote views and fix pad_len=1 slice."""
    root_sha, _, _ = get_cached_catalog_digest_meta()
    base_receipt = build_lemma_proof_receipt(
        theorem_id="THM_URL_B64",
        discharged_lemmas=("LEM_A",),
        spec_tree_sha256=root_sha,
        verdict="PROVEN",
        request_id="clean-req",
    ).to_dict()

    # RC R1 counterexample: quote(b64_std("nonce?>")) == "bm9uY2U%2FPg%3D%3D"
    nonce_q = _syn("nonce", "?>")
    b64_std_n = base64.b64encode(nonce_q.encode("utf-8")).decode("ascii")
    b64_url_n = base64.urlsafe_b64encode(f"a?{nonce_q}".encode()).decode("ascii")
    b64_quoted = urllib.parse.quote(b64_std_n, safe="")
    b64_quoted_lower = "".join(
        tok.lower() if tok.startswith("%") else tok
        for tok in re.split(r"(%[0-9A-F]{2})", b64_quoted)
    )
    url_b64_samples = (
        b64_quoted,
        b64_quoted_lower,
        urllib.parse.quote(b64_quoted, safe=""),
        urllib.parse.quote_plus(b64_std_n, safe=""),
        urllib.parse.quote(b64_url_n, safe=""),
        urllib.parse.quote(urllib.parse.quote(b64_url_n, safe=""), safe=""),
    )
    for sample in url_b64_samples:
        rec = build_lemma_proof_receipt(
            theorem_id="THM_URL_B64",
            discharged_lemmas=("LEM_A",),
            spec_tree_sha256=root_sha,
            verdict="PROVEN",
            request_id=sample,
            verdict_nonce=nonce_q,
        )
        assert sample not in str(rec.request_id)
        assert "[REDACTED:" in str(rec.request_id)

        forged = {**base_receipt, "request_id": sample}
        forged["receipt_sha256"] = _compute_receipt_sha256(forged)
        assert verify_lemma_proof_receipt(forged, verdict_nonce=nonce_q) is False

    # Short (< 6 char) caller secret smuggled via unquoted_1, unquoted_2, and unquoted_plus
    short_s = _syn("n?", "a>1")
    short_b64 = base64.b64encode(short_s.encode("utf-8")).decode("ascii")
    short_url_b64 = base64.urlsafe_b64encode(f"x{short_s}y".encode()).decode("ascii")
    short_smuggled = (
        urllib.parse.quote(short_b64, safe=""),  # unquoted_1
        urllib.parse.quote(urllib.parse.quote(short_b64, safe=""), safe=""),  # unquoted_2
        urllib.parse.quote_plus(short_url_b64, safe=""),  # unquoted_plus
    )
    for smuggled in short_smuggled:
        with pytest.raises(ReceiptValidationError) as exc_s:
            build_lemma_proof_receipt(
                theorem_id="THM_URL_B64_SHORT",
                discharged_lemmas=("LEM_A",),
                spec_tree_sha256=root_sha,
                verdict="PROVEN",
                request_id=f"req-{smuggled}",
                verdict_nonce=short_s,
            )
        assert exc_s.value.code == "RECEIPT_SECRET_FORBIDDEN"

        forged_s = {**base_receipt, "request_id": f"req-{smuggled}"}
        forged_s["receipt_sha256"] = _compute_receipt_sha256(forged_s)
        assert verify_lemma_proof_receipt(forged_s, verdict_nonce=short_s) is False

    # Direct check that unquoted_plus view catches '+'-encoded spaces in raw secrets
    space_secret = _syn("s ", "k=1")
    with pytest.raises(ReceiptValidationError) as exc_plus:
        _assert_no_caller_secret_leak('{"request_id":"s+k=1"}', (space_secret,))
    assert exc_plus.value.code == "RECEIPT_SECRET_FORBIDDEN"

    # Explicit pad_len=1 slice regression check (len(raw_bytes) == 6)
    six_byte_secret = _syn("non", "ce?")
    assert len(six_byte_secret.encode("utf-8")) == 6
    variants = _encoded_secret_variants(six_byte_secret)
    assert "5vbmNlP" in variants
    unaligned_pad1 = base64.b64encode(f"X{six_byte_secret}Y".encode()).decode("ascii")
    assert "5vbmNlP" in unaligned_pad1
    rec_pad1 = build_lemma_proof_receipt(
        theorem_id="THM_PAD1",
        discharged_lemmas=("LEM_A",),
        spec_tree_sha256=root_sha,
        verdict="PROVEN",
        request_id=unaligned_pad1,
        verdict_nonce=six_byte_secret,
    )
    assert "5vbmNlP" not in str(rec_pad1.request_id)
    assert "[REDACTED:" in str(rec_pad1.request_id)

    forged_pad1 = {**base_receipt, "request_id": unaligned_pad1}
    forged_pad1["receipt_sha256"] = _compute_receipt_sha256(forged_pad1)
    assert verify_lemma_proof_receipt(forged_pad1, verdict_nonce=six_byte_secret) is False


def test_witness_string_epoch_constant_time_and_non_ascii_mismatch() -> None:
    """Verify string rls_tx_epoch comparison handles ASCII match/mismatch and non-ASCII cleanly."""
    pid = uuid.uuid4()
    epoch_a = "tx-epoch-\u03b11"
    epoch_b = "tx-epoch-\u03b22"
    w = _mint_witness(
        lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
        principal_id=pid,
        workspace_id=uuid.uuid4(),
        object_id=None,
        capability_mask=int(Capability.VIEW),
        rls_tx_epoch=epoch_a,
        request_id="epoch-check",
    )

    class _FakeSess:
        def __init__(self, epoch: object) -> None:
            self.info = {"rls_tx_epoch": epoch}

        def in_transaction(self) -> bool:
            return True

    w.assert_bound(principal_id=pid, session=_FakeSess(epoch_a))
    with pytest.raises(WitnessBindingError):
        w.assert_bound(principal_id=pid, session=_FakeSess(epoch_b))
    with pytest.raises(WitnessBindingError):
        w.assert_bound(principal_id=pid, session=_FakeSess(123))
