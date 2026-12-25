# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for Gate Runner AMEP witness/receipt & offline kanban-agent validate-lemmas CLI."""

from __future__ import annotations

import asyncio
import io
import json
import socket
import stat
import uuid
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest
import yaml

from agent.cli import get_registered_subcommands, main
from agent.cli_commands.validate_lemmas import (
    MAX_LEMMA_FIXTURE_BYTES,
    _atomic_write_smt2_file,
    _export_smt2_directory,
    _offline_socket_guard,
    _read_fixture_secure,
    handle_validate_lemmas,
)
from agent.cli_report import ExitCode
from agent.context.transition_context import RenderedContext, build_transition_context
from agent.gates.runner import (
    GATE_CONFINEMENT_THEOREM_ID,
    GateAttenuationViolationError,
    _extract_attr_or_key,
    _resolve_ephemeral_tools,
    _resolve_uuid_allowlist,
    attest_gate_dispatch_attenuation,
)
from agent.gates.worker import GateWorker, HarnessRegistry
from kanban.security.lemmas.attenuation import fingerprint_token_12
from kanban.security.lemmas.catalog import build_canonical_lemma_dag
from kanban.security.lemmas.drt import DrtLemmaResult, DrtMismatch, DrtSuiteReport
from kanban.security.lemmas.primitives import Capability
from kanban.security.lemmas.receipts import verify_lemma_proof_receipt
from kanban.security.lemmas.types import ComplexityMetrics, LemmaProofResult, ProofVerdict
from kanban.workflows.transcript_collector import MAX_HARNESS_METADATA_BYTES
from kanban.workflows.transcripts import _bound_transcript_payloads

if TYPE_CHECKING:
    from pathlib import Path


def _syn(*parts: str) -> str:
    """Construct synthetic tokens dynamically without static secret scanner literals."""
    return "".join(parts)


class _RecordingCoordinator:
    """Capture GateWorker decisions, failures, and persisted transcripts in memory."""

    def __init__(self) -> None:
        self.decisions: list[tuple[object, object, object]] = []
        self.failures: list[tuple[object, object, str, str | None]] = []
        self.transcripts: list[dict[str, Any]] = []

    async def record_decision(
        self, execution_id: object, hook_id: object, decision: object
    ) -> None:
        self.decisions.append((execution_id, hook_id, decision))

    async def record_failure(
        self,
        execution_id: object,
        hook_id: object,
        code: str,
        *,
        invocation_id: uuid.UUID | str | None = None,
        detail: str | None = None,
    ) -> None:
        _ = invocation_id
        self.failures.append((execution_id, hook_id, code, detail))

    async def record_transcript(
        self,
        execution_id: object,
        hook_id: object,
        transcript_data: dict[str, Any],
    ) -> None:
        _ = (execution_id, hook_id)
        self.transcripts.append(transcript_data)


class _SpyHarness:
    """Deterministic transition harness recording whether run() was reached."""

    def __init__(self) -> None:
        self.called = False

    async def run(self, ctx: RenderedContext, agent_def: object) -> bytes:
        _ = agent_def
        self.called = True
        payload = {
            "schema": "kb-transition-verdict/v1",
            "nonce": ctx.verdict_nonce,
            "decision": "approve",
            "grade": "A",
            "reason_markdown": "Offline fixture check passed.",
            "cited_files": ["agent/gates/runner.py"],
        }
        return json.dumps(payload).encode("utf-8")


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    """Run agent.cli.main capturing exit code, stdout, and stderr."""
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with redirect_stdout(out_buf), redirect_stderr(err_buf):
        try:
            rc = main(argv)
        except SystemExit as exc:
            rc = int(exc.code) if isinstance(exc.code, int) else 1
    return rc, out_buf.getvalue(), err_buf.getvalue()


def _valid_3hop_steps(  # noqa: PLR0913
    *,
    principal_id: str,
    agent_id: str,
    ws_id: str,
    proj_id: str,
    leaf_mask: int = int(Capability.VIEW),
    leaf_tools: list[str] | None = None,
    root_active: bool = True,
    leaf_depth: int = 2,
) -> list[dict[str, Any]]:
    """Construct a canonical 3-hop Invocation -> Project Scope -> Ephemeral Token chain."""
    eff_tools = leaf_tools if leaf_tools is not None else ["search_tickets", "read_ticket"]
    return [
        {
            "step_kind": "workflow_execution",
            "credential_id": str(uuid.uuid4()),
            "token_fingerprint_12": None,
            "principal_id": principal_id,
            "agent_principal_id": agent_id,
            "workspace_allowlist": [ws_id],
            "project_allowlist": [proj_id],
            "capability_mask": int(Capability.VIEW),
            "allowed_tools": [
                "search_tickets",
                "read_ticket",
                "search_knowledge",
                "read_doc",
                "search",
            ],
            "remaining_calls": 25,
            "issued_at_mono_ns": 1_000_000_000_000,
            "expires_at_mono_ns": 1_120_000_000_000,
            "depth": 0,
            "max_depth": 4,
            "active": root_active,
        },
        {
            "step_kind": "connection_scope",
            "credential_id": str(uuid.uuid4()),
            "token_fingerprint_12": None,
            "principal_id": principal_id,
            "agent_principal_id": agent_id,
            "workspace_allowlist": [ws_id],
            "project_allowlist": [proj_id],
            "capability_mask": int(Capability.VIEW),
            "allowed_tools": [
                "search_tickets",
                "read_ticket",
                "search_knowledge",
                "read_doc",
            ],
            "remaining_calls": 25,
            "issued_at_mono_ns": 1_000_000_000_000,
            "expires_at_mono_ns": 1_060_000_000_000,
            "depth": 1,
            "max_depth": 4,
            "active": True,
        },
        {
            "step_kind": "ephemeral_token",
            "credential_id": str(uuid.uuid4()),
            "token_fingerprint_12": "a1b2c3d4e5f6",
            "principal_id": principal_id,
            "agent_principal_id": agent_id,
            "workspace_allowlist": [ws_id],
            "project_allowlist": [proj_id],
            "capability_mask": leaf_mask,
            "allowed_tools": eff_tools,
            "remaining_calls": 10,
            "issued_at_mono_ns": 1_000_000_000_000,
            "expires_at_mono_ns": 1_060_000_000_000,
            "depth": leaf_depth,
            "max_depth": 4,
            "active": True,
        },
    ]


@pytest.mark.asyncio
async def test_gate_runner_attaches_scrubbed_proof_receipt_and_survives_truncation() -> None:  # noqa: PLR0915
    """Verify valid gate dispatch mints witness, scrubs kb_agt_eph_* token, and keeps receipt."""
    registry = HarnessRegistry()
    spy = _SpyHarness()
    registry.register("fixture", spy)
    coord = _RecordingCoordinator()
    worker = GateWorker(registry=registry, coordinator=coord)

    ws_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    issue_id = uuid.uuid4()
    exec_id = uuid.uuid4()
    hook_id = uuid.uuid4()
    inv_pid = uuid.uuid4()
    agent_pid = uuid.uuid4()

    await worker.handle_dispatch(
        {
            "execution_id": str(exec_id),
            "hook_id": str(hook_id),
            "workspace_id": str(ws_id),
            "execution": {
                "id": str(exec_id),
                "workspace_id": str(ws_id),
                "project_id": str(proj_id),
                "issue_id": str(issue_id),
                "invoking_principal_id": str(inv_pid),
                "execution_status": "pending_async",
                "hop_depth": 0,
                "project_key": "KAN",
                "from_state": "In Progress",
                "to_state": "Done",
            },
            "issue": {"id": str(issue_id), "key": "KAN-858", "summary": "Test"},
            "agent_def": {
                "slug": "reality-checker",
                "harness_kind": "fixture",
                "agent_principal_id": str(agent_pid),
                "agent_workspace_id": str(ws_id),
                "mcp_allowed_tools": ["search_tickets", "read_ticket"],
                "timeout_ms": 30_000,
            },
        }
    )

    assert spy.called is True
    assert len(coord.decisions) == 1
    assert len(coord.failures) == 0
    assert len(coord.transcripts) == 1

    persisted = coord.transcripts[0]
    serialized_tx = json.dumps(persisted, default=str)
    assert _syn("kb", "_agt_", "eph_") not in serialized_tx

    proof_receipt = persisted["harness_metadata"]["proof_receipt"]
    assert proof_receipt["schema_version"] == "kb-lemma-receipt/v1"
    assert proof_receipt["theorem_id"] == GATE_CONFINEMENT_THEOREM_ID
    assert proof_receipt["verdict"] == "PROVEN"
    assert proof_receipt["delegation_depth"] == 2
    assert proof_receipt["capabilities"] == ["VIEW"]
    assert verify_lemma_proof_receipt(proof_receipt) is True

    # Verify proof_receipt survives MAX_HARNESS_METADATA_BYTES truncation in both paths
    raw_eph = _syn("kb", "_agt_", "eph_", "z" * 43)
    ctx = build_transition_context(
        {"id": str(exec_id)},
        {"key": "KAN-858"},
        {"slug": "reality-checker"},
        ephemeral_token=raw_eph.encode("ascii"),
    )
    res = attest_gate_dispatch_attenuation(
        ctx=ctx,
        execution={"id": str(exec_id), "workspace_id": str(ws_id), "project_id": str(proj_id)},
        issue={"id": str(issue_id)},
        agent_def={"slug": "reality-checker"},
    )
    assert res.receipt.credential_fingerprint_12 == fingerprint_token_12(raw_eph)
    tc = ctx.transcript_collector
    assert tc is not None
    tc.harness_metadata["huge_blob"] = "X" * (MAX_HARNESS_METADATA_BYTES + 4096)
    truncated_fields = tc.to_persisted_fields(
        ephemeral_token=ctx.ephemeral_token,
        verdict_nonce=ctx.verdict_nonce,
    )
    assert truncated_fields["harness_metadata"]["truncated"] is True
    assert verify_lemma_proof_receipt(truncated_fields["harness_metadata"]["proof_receipt"]) is True

    bounded_meta, _, _ = _bound_transcript_payloads(
        {
            "proof_receipt": res.receipt.to_dict(),
            "huge_blob": "Y" * (MAX_HARNESS_METADATA_BYTES + 4096),
            "messages_truncated": True,
        },
        [],
        [],
    )
    assert bounded_meta["truncated"] is True
    assert verify_lemma_proof_receipt(bounded_meta["proof_receipt"]) is True
    ctx.destroy()

    # Cover helper edge cases (_extract_attr_or_key, _resolve_uuid_allowlist, expires_at_mono_ns)
    ns_obj = SimpleNamespace(id="exec-ns", mcp_allowed_tools=["read_ticket"])
    assert _extract_attr_or_key(ns_obj, "id") == "exec-ns"
    assert _extract_attr_or_key(MagicMock(), "workspace_id") is None
    assert _resolve_uuid_allowlist("*", kind="ws", default_uuid=ws_id) is None
    assert _resolve_uuid_allowlist(ws_id, kind="ws", default_uuid=ws_id) == frozenset({ws_id})
    assert _resolve_uuid_allowlist(123, kind="ws", default_uuid=ws_id) == frozenset({ws_id})
    assert _resolve_ephemeral_tools({"allowed_tools": None}, ns_obj) is None
    assert _resolve_ephemeral_tools({"allowed_tools": 123}, ns_obj) == frozenset()
    ctx_exp = build_transition_context({"id": "e2"}, {"key": "KAN-1"}, {"slug": "rc"})
    with pytest.raises(GateAttenuationViolationError):
        attest_gate_dispatch_attenuation(
            ctx=ctx_exp,
            execution=ns_obj,
            issue=SimpleNamespace(key="KAN-1"),
            agent_def=ns_obj,
            payload={"ephemeral_claims": {"expires_at_mono_ns": None}},
        )
    ctx_exp.destroy()

    # Verify cascaded child workflow transitions (hop_depth 0..3) and /mcp/docs 'search' tool pass
    for valid_hop_depth in (0, 1, 2, 3):
        registry_hop = HarnessRegistry()
        spy_hop = _SpyHarness()
        registry_hop.register("fixture", spy_hop)
        coord_hop = _RecordingCoordinator()
        worker_hop = GateWorker(registry=registry_hop, coordinator=coord_hop)
        await worker_hop.handle_dispatch(
            {
                "execution_id": str(uuid.uuid4()),
                "hook_id": str(uuid.uuid4()),
                "execution": {
                    "workspace_id": str(ws_id),
                    "project_id": str(proj_id),
                    "project_key": "KAN",
                    "hop_depth": valid_hop_depth,
                },
                "issue": {"id": str(issue_id), "key": "KAN-858"},
                "agent_def": {
                    "slug": "reality-checker",
                    "harness_kind": "fixture",
                    "mcp_allowed_tools": [
                        "search_tickets",
                        "read_ticket",
                        "search",
                        "read_doc",
                    ],
                },
            }
        )
        assert spy_hop.called is True
        assert len(coord_hop.decisions) == 1
        assert len(coord_hop.failures) == 0
        hop_receipt = coord_hop.transcripts[0]["harness_metadata"]["proof_receipt"]
        assert hop_receipt["verdict"] == "PROVEN"
        assert hop_receipt["delegation_depth"] == 2
        assert verify_lemma_proof_receipt(hop_receipt) is True

    # Verify out-of-range or malformed hop_depth (-1, 4, non-int) fails closed pre-harness (AMEP_I1)
    for invalid_hop_depth in (-1, 4, "bad", True):
        registry_bad_hop = HarnessRegistry()
        spy_bad_hop = _SpyHarness()
        registry_bad_hop.register("fixture", spy_bad_hop)
        coord_bad_hop = _RecordingCoordinator()
        worker_bad_hop = GateWorker(registry=registry_bad_hop, coordinator=coord_bad_hop)
        await worker_bad_hop.handle_dispatch(
            {
                "execution_id": str(uuid.uuid4()),
                "hook_id": str(uuid.uuid4()),
                "execution": {
                    "workspace_id": str(ws_id),
                    "project_id": str(proj_id),
                    "project_key": "KAN",
                    "hop_depth": invalid_hop_depth,
                },
                "issue": {"id": str(issue_id), "key": "KAN-858"},
                "agent_def": {
                    "slug": "reality-checker",
                    "harness_kind": "fixture",
                    "mcp_allowed_tools": ["read_ticket"],
                },
            }
        )
        assert spy_bad_hop.called is False
        assert len(coord_bad_hop.failures) == 1
        assert coord_bad_hop.failures[0][2] == "DELEGATION_ATTENUATION_VIOLATION"
        bad_hop_receipt = coord_bad_hop.transcripts[0]["harness_metadata"]["proof_receipt"]
        assert bad_hop_receipt["verdict"] == "COUNTEREXAMPLE"
        assert bad_hop_receipt["failed_lemma"] == "INV_AMEP_DELEGATION_ATTENUATION_CHAIN"
        assert verify_lemma_proof_receipt(bad_hop_receipt) is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("bad_claims", "agent_tools", "expected_code", "expected_failed_lemma"),
    [
        (
            {"depth": 4},
            ["read_ticket"],
            "DELEGATION_ATTENUATION_VIOLATION",
            "INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
        ),
        (
            {"project_allowlist": [str(uuid.uuid4())]},
            ["read_ticket"],
            "DELEGATION_ATTENUATION_VIOLATION",
            "INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
        ),
        (
            {"capability_mask": int(Capability.VIEW | Capability.EDIT)},
            ["read_ticket"],
            "DELEGATION_ATTENUATION_VIOLATION",
            "INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
        ),
        (
            {},
            ["read_ticket", "create_ticket"],
            "DELEGATION_ATTENUATION_VIOLATION",
            "INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
        ),
        (
            {"allowed_tools": []},
            [],
            "DELEGATION_ATTENUATION_VIOLATION",
            "INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
        ),
        (
            {"ttl_ns": 300_000_000_000},
            ["read_ticket"],
            "DELEGATION_ATTENUATION_VIOLATION",
            "INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
        ),
        (
            {"remaining_calls": 99},
            ["read_ticket"],
            "DELEGATION_ATTENUATION_VIOLATION",
            "INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
        ),
        (
            {"root_active": False},
            ["read_ticket"],
            "DELEGATION_CHAIN_REVOKED",
            "INV_AMEP_ROOT_AUTHORITY_REVOCATION_LIVENESS",
        ),
        (
            {"token_fingerprint_12": "NOT_HEX_12!!"},
            ["read_ticket"],
            "DELEGATION_ATTENUATION_VIOLATION",
            "INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
        ),
    ],
)
async def test_gate_runner_aborts_fail_closed_before_harness_on_amep_violations(
    bad_claims: dict[str, Any],
    agent_tools: list[str],
    expected_code: str,
    expected_failed_lemma: str,
) -> None:
    """Verify AMEP I1..I6 violations abort BEFORE harness.run and record COUNTEREXAMPLE receipt."""
    registry = HarnessRegistry()
    spy = _SpyHarness()
    registry.register("fixture", spy)
    coord = _RecordingCoordinator()
    worker = GateWorker(registry=registry, coordinator=coord)

    ws_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    await worker.handle_dispatch(
        {
            "execution_id": str(uuid.uuid4()),
            "hook_id": str(uuid.uuid4()),
            "ephemeral_claims": bad_claims,
            "execution": {
                "workspace_id": str(ws_id),
                "project_id": str(proj_id),
                "project_key": "KAN",
            },
            "issue": {"key": "KAN-858"},
            "agent_def": {
                "slug": "reality-checker",
                "harness_kind": "fixture",
                "mcp_allowed_tools": agent_tools,
            },
        }
    )

    assert spy.called is False
    assert len(coord.decisions) == 0
    assert len(coord.failures) == 1
    assert coord.failures[0][2] == expected_code
    assert len(coord.transcripts) == 1

    fail_receipt = coord.transcripts[0]["harness_metadata"]["proof_receipt"]
    assert fail_receipt["verdict"] == "COUNTEREXAMPLE"
    assert fail_receipt["failed_lemma"] == expected_failed_lemma
    assert verify_lemma_proof_receipt(fail_receipt) is True


def test_validate_lemmas_cli_offline_positive_smt2_and_amep_violations(
    tmp_path: Path,
) -> None:
    """Verify kanban-agent validate-lemmas under offline socket guard across valid/invalid YAML."""
    assert "validate-lemmas" in get_registered_subcommands()

    # Verify _offline_socket_guard blocks socket.create_connection
    with _offline_socket_guard(), pytest.raises(RuntimeError, match="SOCKET_DISABLED_VIOLATION"):
        socket.create_connection(("127.0.0.1", 80), timeout=0.1)

    pid = str(uuid.uuid4())
    aid = str(uuid.uuid4())
    ws_id = str(uuid.uuid4())
    proj_id = str(uuid.uuid4())

    valid_cassette = {
        "schema_version": "kb-lemma-cassette/v1",
        "seed": "0x5f3759df00000001",
        "drt_samples_per_lemma": 16,
        "lemma_ids": ["THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION"],
        "amep_cases": [
            {
                "case_id": "valid_gate_3hop_readonly",
                "description": "Valid narrowed 3-hop read-only gate token",
                "now_mono_ns": 1_000_000_000_000,
                "workspace_id": ws_id,
                "expect_outcome": "PROVEN",
                "steps": _valid_3hop_steps(
                    principal_id=pid,
                    agent_id=aid,
                    ws_id=ws_id,
                    proj_id=proj_id,
                ),
            },
            {
                "case_id": "expected_deny_widened_edit",
                "description": "Expected AMEP_I3 denial on EDIT widening",
                "now_mono_ns": 1_000_000_000_000,
                "workspace_id": ws_id,
                "expect_outcome": "DENIED",
                "expected_invariant": "AMEP_I3",
                "expected_step_index": 2,
                "steps": _valid_3hop_steps(
                    principal_id=pid,
                    agent_id=aid,
                    ws_id=ws_id,
                    proj_id=proj_id,
                    leaf_mask=int(Capability.VIEW | Capability.EDIT),
                ),
            },
        ],
    }
    valid_path = tmp_path / "valid_cassette.yaml"
    valid_path.write_text(yaml.safe_dump(valid_cassette, sort_keys=False), encoding="utf-8")
    smt2_dir = tmp_path / "smt2_out"

    rc_ok, out_ok, err_ok = _run_cli(
        [
            "validate-lemmas",
            "--fixture",
            str(valid_path),
            "--emit-smt2",
            str(smt2_dir),
            "--verbose-tools",
            "--report",
            "text",
        ]
    )
    assert rc_ok == ExitCode.OK.value
    assert err_ok == ""
    assert "=== 1. RENDERED CONTEXT ===" in out_ok
    assert "=== 2. TOOL TRACE ===" in out_ok
    assert "=== 3. LATENCY & TOKENS ===" in out_ok
    assert "=== 4. SCHEMA & POLICY STATUS ===" in out_ok
    assert "Status: PROVEN" in out_ok

    emitted_files = list(smt2_dir.glob("*.smt2"))
    assert len(emitted_files) >= 1
    assert stat.S_IMODE(emitted_files[0].stat().st_mode) == 0o600

    # Re-run --emit-smt2 over existing directory to cover overwrite of existing 0600 regular files
    rc_ok2, _, _ = _run_cli(
        [
            "validate-lemmas",
            "--lemma-id",
            "THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK,THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION",
            "--drt-samples",
            "16",
            "--emit-smt2",
            str(smt2_dir),
        ]
    )
    assert rc_ok2 == ExitCode.OK.value

    # Full-catalog default run without --lemma-id or --fixture
    rc_all, out_all, _ = _run_cli(["validate-lemmas", "--drt-samples", "16", "--permutations", "1"])
    assert rc_all == ExitCode.OK.value
    assert "32/32 PROVEN" in out_all
    rc_json, out_json, _ = _run_cli(
        [
            "validate-lemmas",
            "--lemma-id",
            "SRC_E1_EDGE_HEADER_ORIGIN",
            "--drt-samples",
            "16",
            "--report",
            "json",
        ]
    )
    assert rc_json == ExitCode.OK.value
    parsed_json = json.loads(out_json)
    assert parsed_json["command"] == "validate-lemmas"
    assert parsed_json["schema_status"]["valid"] is True

    # Negative cassette 1: capability widening (AMEP_I3) -> exit 2
    widening_path = tmp_path / "widening.yaml"
    widening_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": "kb-lemma-cassette/v1",
                "lemma_ids": ["SRC_E1_EDGE_HEADER_ORIGIN"],
                "amep_cases": [
                    {
                        "case_id": "unapproved_edit_widening",
                        "workspace_id": ws_id,
                        "expect_outcome": "PROVEN",
                        "steps": _valid_3hop_steps(
                            principal_id=pid,
                            agent_id=aid,
                            ws_id=ws_id,
                            proj_id=proj_id,
                            leaf_mask=int(Capability.VIEW | Capability.EDIT),
                        ),
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    rc_widen, out_widen, _ = _run_cli(
        ["validate-lemmas", "--fixture", str(widening_path), "--drt-samples", "16"]
    )
    assert rc_widen == ExitCode.SCHEMA_OR_POLICY_VIOLATION.value
    assert "DELEGATION_ATTENUATION_VIOLATION" in out_widen
    assert "AMEP_I3" in out_widen

    # Negative cassette 2: two failures (root revoked + capability widening) & receipt verify fail
    revoked_path = tmp_path / "revoked.yaml"
    revoked_path.write_text(
        yaml.safe_dump(
            {
                "schema_version": "kb-lemma-cassette/v1",
                "lemma_ids": ["SRC_E1_EDGE_HEADER_ORIGIN"],
                "amep_cases": [
                    {
                        "case_id": "root_revoked_chain",
                        "workspace_id": ws_id,
                        "expect_outcome": "PROVEN",
                        "steps": _valid_3hop_steps(
                            principal_id=pid,
                            agent_id=aid,
                            ws_id=ws_id,
                            proj_id=proj_id,
                            root_active=False,
                        ),
                    },
                    {
                        "case_id": "second_fail_chain",
                        "workspace_id": ws_id,
                        "expect_outcome": "PROVEN",
                        "steps": _valid_3hop_steps(
                            principal_id=pid,
                            agent_id=aid,
                            ws_id=ws_id,
                            proj_id=proj_id,
                            leaf_mask=int(Capability.VIEW | Capability.EDIT),
                        ),
                    },
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    rc_rev, out_rev, _ = _run_cli(
        ["validate-lemmas", "--fixture", str(revoked_path), "--drt-samples", "16"]
    )
    assert rc_rev == ExitCode.SCHEMA_OR_POLICY_VIOLATION.value
    assert "DELEGATION_CHAIN_REVOKED" in out_rev
    assert "AMEP_I6" in out_rev

    with patch(
        "agent.cli_commands.validate_lemmas.verify_lemma_proof_receipt",
        return_value=False,
    ):
        rc_bad_rec, out_bad_rec, _ = _run_cli(
            ["validate-lemmas", "--fixture", str(valid_path), "--drt-samples", "16"]
        )
    assert rc_bad_rec == ExitCode.SCHEMA_OR_POLICY_VIOLATION.value
    assert "receipt integrity check failed" in out_bad_rec


def test_validate_lemmas_cli_negative_hygiene_io_and_solver_branches(  # noqa: PLR0915
    tmp_path: Path,
) -> None:
    """Exercise CLI arg hygiene, symlink/size/schema errors, and solver/DRT failure branches."""
    pid = str(uuid.uuid4())
    aid = str(uuid.uuid4())
    ws_id = str(uuid.uuid4())
    proj_id = str(uuid.uuid4())

    # 1. Arg hygiene: secret in argv, newline, out-of-range drt-samples/permutations, unknown ID
    raw_secret_arg = _syn("kb", "_adm_", "leak_", "9" * 32)
    rc_sec, out_sec, _ = _run_cli(["validate-lemmas", "--fixture", raw_secret_arg])
    assert rc_sec == ExitCode.SCHEMA_OR_POLICY_VIOLATION.value
    assert raw_secret_arg not in out_sec
    assert "CLI_SECRET_IN_ARGV_FORBIDDEN" in out_sec

    rc_ctrl, _, _ = _run_cli(["validate-lemmas", "--lemma-id", "BAD\nID"])
    assert rc_ctrl == ExitCode.SCHEMA_OR_POLICY_VIOLATION.value

    class _SurrogateArgs:
        fixture = "bad\ud800path"
        emit_smt2 = None
        lemma_ids = None
        drt_samples = 16
        permutations = 2

    rep_sur, code_sur = asyncio.run(handle_validate_lemmas(_SurrogateArgs()))  # type: ignore[arg-type]
    assert code_sur == ExitCode.SCHEMA_OR_POLICY_VIOLATION
    assert rep_sur.schema_status.error_code == "INVALID_UTF8_SURROGATE"

    assert _run_cli(["validate-lemmas", "--drt-samples", "4"])[0] == 2
    assert _run_cli(["validate-lemmas", "--permutations", "99"])[0] == 2
    assert _run_cli(["validate-lemmas", "--lemma-id", "UNKNOWN_LEMMA_XYZ"])[0] == 2

    # 2. Missing fixture -> exit 1; non-mapping YAML / invalid schema -> exit 2
    assert _run_cli(["validate-lemmas", "--fixture", str(tmp_path / "missing.yaml")])[0] == 1

    non_map = tmp_path / "list.yaml"
    non_map.write_text("- item1\n- item2\n", encoding="utf-8")
    assert _run_cli(["validate-lemmas", "--fixture", str(non_map)])[0] == 2

    bad_schema = tmp_path / "bad_schema.yaml"
    bad_schema.write_text("schema_version: wrong/v0\n", encoding="utf-8")
    assert _run_cli(["validate-lemmas", "--fixture", str(bad_schema)])[0] == 2

    # 3. Symlinked fixture & raw secret in fixture -> exit 2; oversized & anchor bomb -> exit 1
    sym_fix = tmp_path / "sym_fixture.yaml"
    sym_fix.symlink_to(non_map)
    assert _run_cli(["validate-lemmas", "--fixture", str(sym_fix)])[0] == 2

    secret_fix = tmp_path / "secret_fixture.yaml"
    secret_fix.write_text(f"note: {_syn('kb', '_adm_', 'tok_', '7' * 32)}\n", encoding="utf-8")
    assert _run_cli(["validate-lemmas", "--fixture", str(secret_fix)])[0] == 2

    oversized_fix = tmp_path / "huge.yaml"
    oversized_fix.write_bytes(b"a" * (MAX_LEMMA_FIXTURE_BYTES + 10))
    assert _run_cli(["validate-lemmas", "--fixture", str(oversized_fix)])[0] == 1

    anchor_fix = tmp_path / "anchors.yaml"
    anchors = "\n".join(f"k{i}: &a{i} v{i}" for i in range(20))
    anchor_fix.write_text(anchors + "\n", encoding="utf-8")
    assert _run_cli(["validate-lemmas", "--fixture", str(anchor_fix)])[0] == 1

    # 4. Expected DENIED case that unexpectedly passes -> exit 2
    unexp_pass = tmp_path / "unexpected_pass.yaml"
    unexp_pass.write_text(
        yaml.safe_dump(
            {
                "schema_version": "kb-lemma-cassette/v1",
                "seed": 42,
                "lemma_ids": ["SRC_E1_EDGE_HEADER_ORIGIN"],
                "amep_cases": [
                    {
                        "case_id": "should_have_denied",
                        "expect_outcome": "DENIED",
                        "expected_invariant": "AMEP_I3",
                        "steps": _valid_3hop_steps(
                            principal_id=pid,
                            agent_id=aid,
                            ws_id=ws_id,
                            proj_id=proj_id,
                        ),
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    assert (
        _run_cli(["validate-lemmas", "--fixture", str(unexp_pass), "--drt-samples", "16"])[0] == 2
    )

    # 5. Unsafe --emit-smt2 path (.git / ..) -> exit 2; symlink --emit-smt2 -> exit 1
    assert (
        _run_cli(
            [
                "validate-lemmas",
                "--lemma-id",
                "SRC_E1_EDGE_HEADER_ORIGIN",
                "--drt-samples",
                "16",
                "--emit-smt2",
                str(tmp_path / ".git" / "smt"),
            ]
        )[0]
        == 2
    )
    real_dir = tmp_path / "real_out"
    real_dir.mkdir()
    sym_dir = tmp_path / "sym_out"
    sym_dir.symlink_to(real_dir)
    assert (
        _run_cli(
            [
                "validate-lemmas",
                "--lemma-id",
                "SRC_E1_EDGE_HEADER_ORIGIN",
                "--drt-samples",
                "16",
                "--emit-smt2",
                str(sym_dir),
            ]
        )[0]
        == 1
    )

    # 6. Solver counterexample and DRT mismatch branches -> exit 2 (LEMMA_PROOF_FAILED)
    dag = build_canonical_lemma_dag()
    spec_e1 = dag.get("SRC_E1_EDGE_HEADER_ORIGIN")
    fake_fail_res = LemmaProofResult(
        lemma_id=spec_e1.lemma_id,
        tier=spec_e1.tier,
        domain=spec_e1.domain,
        spec_sha256=spec_e1.spec_sha256,
        merkle_sha256=spec_e1.spec_sha256,
        verdict=ProofVerdict.COUNTEREXAMPLE,
        non_vacuous_witness=None,
        counterexample=None,
        complexity=ComplexityMetrics(
            permutations_checked=1,
            seed_node_counts=(4,),
            max_bdd_nodes=4,
            mean_bdd_nodes=4.0,
            node_count_cv=0.0,
            solve_time_ms=0.1,
            stable=True,
        ),
        canaries_killed=0,
        canaries_total=0,
        stale_reasons=(),
    )
    with patch("kanban.security.lemmas.dag.LemmaDAG.prove_all") as mock_prove:
        mock_prove.return_value.all_proven = False
        mock_prove.return_value.results = (fake_fail_res,)
        rc_pf, out_pf, _ = _run_cli(
            ["validate-lemmas", "--lemma-id", "SRC_E1_EDGE_HEADER_ORIGIN", "--drt-samples", "16"]
        )
    assert rc_pf == 2
    assert "LEMMA_PROOF_FAILED" in out_pf

    fake_drt = DrtSuiteReport(
        seed_hex="0x1",
        samples_per_lemma=16,
        all_passed=False,
        total_samples_checked=16,
        duration_ms=0.1,
        results=(
            DrtLemmaResult(
                lemma_id="SRC_E1_EDGE_HEADER_ORIGIN",
                oracle_id="fake",
                seed_hex="0x1",
                samples_checked=16,
                sample_trace_sha256="0" * 64,
                passed=False,
                mismatch=DrtMismatch(
                    lemma_id="SRC_E1_EDGE_HEADER_ORIGIN",
                    oracle_id="fake",
                    original_vector=(1,),
                    shrunk_vector=(0,),
                    shrunk_assignments={},
                ),
            ),
        ),
    )
    with patch("agent.cli_commands.validate_lemmas.run_drt_suite", return_value=fake_drt):
        rc_drt, out_drt, _ = _run_cli(
            ["validate-lemmas", "--lemma-id", "SRC_E1_EDGE_HEADER_ORIGIN", "--drt-samples", "16"]
        )
    assert rc_drt == 2
    assert "DRT oracle mismatch" in out_drt

    # 7. Low-level _read_fixture_secure / _atomic_write_smt2_file / _export_smt2_directory guards
    with pytest.raises(ValueError, match="NUL byte"):
        _read_fixture_secure(tmp_path / "bad\x00file.yaml")
    dir_as_fix = tmp_path / "dir_fixture"
    dir_as_fix.mkdir()
    with pytest.raises(ValueError, match="not a regular file"):
        _read_fixture_secure(dir_as_fix)
    with (
        patch("agent.cli_commands.validate_lemmas.contains_lone_surrogates", return_value=True),
        pytest.raises(ValueError, match="lone surrogate"),
    ):
        _read_fixture_secure(non_map)

    sym_file_out = tmp_path / "sym_target.smt2"
    sym_file_out.symlink_to(non_map)
    with pytest.raises(OSError, match="symbolic link"):
        _atomic_write_smt2_file(sym_file_out, "(check-sat)\n")
    with pytest.raises(OSError, match="non-regular file"):
        _atomic_write_smt2_file(dir_as_fix, "(check-sat)\n")
    with (
        patch("os.fchmod", side_effect=OSError("chmod denied")),
        pytest.raises(OSError, match="chmod denied"),
    ):
        _atomic_write_smt2_file(tmp_path / "fail_chmod.smt2", "(check-sat)\n")
    with pytest.raises(ValueError, match="Unsafe lemma identifier"):
        _export_smt2_directory(dag, ["bad/id"], str(tmp_path / "safe_smt"))
