# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Offline CLI command handler for kanban-agent validate-lemmas (KB-LEMMA-SEC-05)."""

from __future__ import annotations

import os
import re
import socket
import stat
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agent.cli_report import (
    ContextScrubber,
    ExitCode,
    ReportMetrics,
    SchemaStatus,
    ValidationReport,
    default_context_scrubber,
)
from agent.providers.base import ToolCallStep
from kanban.security.lemmas.attenuation import (
    MAX_DELEGATION_DEPTH,
    DelegationAttenuationError,
    DelegationRevokedError,
    DelegationStep,
    DelegationStepKind,
    verify_attenuation_chain,
)
from kanban.security.lemmas.catalog import build_canonical_lemma_dag
from kanban.security.lemmas.dag import LemmaDAG
from kanban.security.lemmas.drt import DEFAULT_DRT_SEED, run_drt_suite
from kanban.security.lemmas.primitives import Capability, capabilities_to_names
from kanban.security.lemmas.prover import FiniteDomainProver
from kanban.security.lemmas.receipts import (
    build_lemma_proof_receipt,
    get_cached_catalog_digest_meta,
    verify_lemma_proof_receipt,
)
from kanban.security.lemmas.smt2 import export_lemma_smt2
from kanban.security.scrubber import (
    contains_lone_surrogates,
    outbound_secret_scrubber,
    scrub_text,
)

if TYPE_CHECKING:
    import argparse
    from collections.abc import Iterator, Sequence

__all__ = [
    "MAX_LEMMA_FIXTURE_BYTES",
    "LemmaCassetteCase",
    "LemmaCassetteModel",
    "LemmaCassetteStep",
    "configure_validate_lemmas_parser",
    "handle_validate_lemmas",
]

MAX_LEMMA_FIXTURE_BYTES: Final[int] = 262_144
MAX_YAML_ANCHOR_TOKENS: Final[int] = 16
MIN_DRT_SAMPLES: Final[int] = 16
MAX_DRT_SAMPLES: Final[int] = 2000
DEFAULT_CLI_DRT_SAMPLES: Final[int] = 64
DEFAULT_CLI_PERMUTATIONS: Final[int] = 2
MAX_CLI_PERMUTATIONS: Final[int] = 16
_SAFE_LEMMA_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z0-9_]{3,96}$")
_YAML_ANCHOR_ALIAS_RE: Final[re.Pattern[str]] = re.compile(r"(?:^|\s)[&*][A-Za-z0-9_-]+")
_RAW_SECRET_ARG_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\bkb_[a-z0-9_]+_[A-Za-z0-9_-]{8,}|(?<![A-Za-z0-9_-])shr_[A-Za-z0-9_-]{8,}"
    r"|\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.|-----BEGIN [A-Z0-9 ]*PRIVATE KEY)"
)
_FORBIDDEN_OUTPUT_PARTS: Final[frozenset[str]] = frozenset({".git", ".env", "secrets"})


class _OfflineSocketBlockedError(RuntimeError):
    """Raised if any code path attempts socket creation during offline lemma validation."""


@contextmanager
def _offline_socket_guard() -> Iterator[None]:
    """Block socket.create_connection while remaining compatible with pytest-socket."""
    orig_create_conn = socket.create_connection

    def _deny_connection(*_args: object, **_kwargs: object) -> Any:  # noqa: ANN401
        msg = "SOCKET_DISABLED_VIOLATION: kanban-agent validate-lemmas is strictly offline"
        raise _OfflineSocketBlockedError(msg)

    socket.create_connection = _deny_connection
    try:
        yield
    finally:
        socket.create_connection = orig_create_conn


class LemmaCassetteStep(BaseModel):
    """Pydantic schema for a single secret-free DelegationStep inside a YAML cassette."""

    model_config = ConfigDict(extra="forbid")

    step_kind: DelegationStepKind
    credential_id: str | None = None
    token_fingerprint_12: str | None = None
    principal_id: str
    agent_principal_id: str | None = None
    workspace_allowlist: list[str] | None = None
    project_allowlist: list[str] | None = None
    capability_mask: int = int(Capability.VIEW)
    allowed_tools: list[str] | None = None
    remaining_calls: int | None = None
    issued_at_mono_ns: int | None = None
    expires_at_mono_ns: int | None = None
    depth: int = 0
    max_depth: int = MAX_DELEGATION_DEPTH
    active: bool = True
    surface: str | None = None

    def to_delegation_step(self) -> DelegationStep:
        """Convert validated YAML step model into an immutable DelegationStep."""
        ws_set = (
            frozenset(uuid.UUID(w) for w in self.workspace_allowlist)
            if self.workspace_allowlist is not None
            else None
        )
        proj_set = (
            frozenset(uuid.UUID(p) for p in self.project_allowlist)
            if self.project_allowlist is not None
            else None
        )
        tools_set = frozenset(self.allowed_tools) if self.allowed_tools is not None else None
        return DelegationStep(
            step_kind=self.step_kind,
            credential_id=uuid.UUID(self.credential_id) if self.credential_id else None,
            token_fingerprint_12=self.token_fingerprint_12,
            principal_id=uuid.UUID(self.principal_id),
            agent_principal_id=(
                uuid.UUID(self.agent_principal_id) if self.agent_principal_id else None
            ),
            workspace_allowlist=ws_set,
            project_allowlist=proj_set,
            capability_mask=self.capability_mask,
            allowed_tools=tools_set,
            remaining_calls=self.remaining_calls,
            issued_at_mono_ns=self.issued_at_mono_ns,
            expires_at_mono_ns=self.expires_at_mono_ns,
            depth=self.depth,
            max_depth=self.max_depth,
            active=self.active,
            surface=self.surface,
        )


class LemmaCassetteCase(BaseModel):
    """Single multi-hop delegation chain evaluation scenario inside a YAML cassette."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=512)
    now_mono_ns: int = 1_000_000_000_000
    workspace_id: str | None = None
    expect_outcome: Literal["PROVEN", "DENIED"] = "PROVEN"
    expected_invariant: str | None = None
    expected_step_index: int | None = None
    steps: list[LemmaCassetteStep] = Field(min_length=1, max_length=8)


class LemmaCassetteModel(BaseModel):
    """Top-level schema for offline kb-lemma-cassette/v1 YAML fixtures."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["kb-lemma-cassette/v1"] = "kb-lemma-cassette/v1"
    seed: str | int | None = None
    drt_samples_per_lemma: int | None = Field(default=None, ge=MIN_DRT_SAMPLES, le=MAX_DRT_SAMPLES)
    lemma_ids: list[str] = Field(default_factory=list, max_length=64)
    amep_cases: list[LemmaCassetteCase] = Field(default_factory=list, max_length=128)


def configure_validate_lemmas_parser(parser: argparse.ArgumentParser) -> None:
    """Configure CLI flags for kanban-agent validate-lemmas."""
    parser.add_argument(
        "--fixture",
        type=str,
        default=None,
        help="Optional path to offline kb-lemma-cassette/v1 YAML delegation cassette.",
    )
    parser.add_argument(
        "--lemma-id",
        dest="lemma_ids",
        action="append",
        default=None,
        help="Evaluate a specific security lemma ID (repeatable or comma-separated).",
    )
    parser.add_argument(
        "--drt-samples",
        type=int,
        default=DEFAULT_CLI_DRT_SAMPLES,
        help="Seeded Differential Random Testing samples per lemma (16..2000, default 64).",
    )
    parser.add_argument(
        "--permutations",
        type=int,
        default=DEFAULT_CLI_PERMUTATIONS,
        help="ROBDD variable ordering permutations per lemma (1..16, default 2).",
    )
    parser.add_argument(
        "--emit-smt2",
        type=str,
        default=None,
        help="Optional output directory for SMT-LIB v2.6 QF_BV proof obligations.",
    )
    parser.add_argument(
        "--verbose-tools",
        action="store_true",
        help="Print verbose JSON arguments and results for all verification trace steps.",
    )
    parser.add_argument(
        "--report",
        choices=("text", "json"),
        default="text",
        help="Output report serialization format (text or json).",
    )


def _has_symlink_ancestor_or_self(path: Path) -> bool:
    """Return True if path or any ancestor directory is a symbolic link."""
    candidate = path.absolute()
    if candidate.is_symlink():
        return True
    return any(parent.is_symlink() for parent in candidate.parents)


def _check_cli_arg_hygiene(values: Sequence[str | None]) -> tuple[str, str] | None:
    """Detect lone surrogates, control characters, or raw secrets in CLI flag strings."""
    for val in values:
        if val is None:
            continue
        if contains_lone_surrogates(val):
            return (
                "INVALID_UTF8_SURROGATE",
                "CLI argument contains forbidden UTF-16 lone surrogate code point.",
            )
        if "\x00" in val or "\r" in val or "\n" in val:
            return (
                "INVALID_CLI_ARGUMENT",
                "CLI argument contains forbidden NUL or newline control character.",
            )
        if _RAW_SECRET_ARG_RE.search(val) or outbound_secret_scrubber(val).redacted:
            return (
                "CLI_SECRET_IN_ARGV_FORBIDDEN",
                "Raw secret or token material is forbidden in CLI arguments.",
            )
    return None


def _read_fixture_secure(fixture_path: Path) -> str:
    """Read YAML fixture via O_NOFOLLOW refusing symlinks, non-regular files, and >256 KiB."""
    raw_path_str = str(fixture_path)
    if "\x00" in raw_path_str:
        msg = "Fixture path contains forbidden NUL byte"
        raise ValueError(msg)
    if _has_symlink_ancestor_or_self(fixture_path):
        msg = f"Refusing to read fixture through symbolic link: {fixture_path}"
        raise PermissionError(msg)

    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(raw_path_str, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            msg = f"Fixture path is not a regular file: {fixture_path}"
            raise ValueError(msg)
        raw_bytes = os.read(fd, MAX_LEMMA_FIXTURE_BYTES + 1)
    finally:
        os.close(fd)

    if len(raw_bytes) > MAX_LEMMA_FIXTURE_BYTES:
        msg = f"Fixture exceeds maximum {MAX_LEMMA_FIXTURE_BYTES} byte limit"
        raise ValueError(msg)
    decoded = raw_bytes.decode("utf-8")
    if contains_lone_surrogates(decoded):
        msg = "Fixture contains forbidden UTF-16 lone surrogate"
        raise ValueError(msg)
    if _RAW_SECRET_ARG_RE.search(decoded) or outbound_secret_scrubber(decoded).redacted:
        msg = "Fixture contains forbidden raw credential or token material"
        raise PermissionError(msg)
    if len(_YAML_ANCHOR_ALIAS_RE.findall(decoded)) > MAX_YAML_ANCHOR_TOKENS:
        msg = "Fixture exceeds YAML anchor/alias complexity cap"
        raise ValueError(msg)
    return decoded


def _atomic_write_smt2_file(target: Path, content: str) -> None:
    """Atomically write an SMT-LIB2 file with 0600 permissions refusing symlinks."""
    if _has_symlink_ancestor_or_self(target):
        msg = f"Refusing to write SMT2 output through symbolic link: {target}"
        raise OSError(msg)
    parent = target.absolute().parent
    parent.mkdir(parents=True, exist_ok=True)
    if _has_symlink_ancestor_or_self(parent):
        msg = f"Refusing to write SMT2 output inside symlink directory: {parent}"
        raise OSError(msg)
    if target.exists() or target.is_symlink():
        st = os.lstat(target)
        if not stat.S_ISREG(st.st_mode):
            msg = f"Refusing to overwrite non-regular file: {target}"
            raise OSError(msg)

    fd, tmp_name = tempfile.mkstemp(prefix=".kb_agent_smt2_", dir=str(parent))
    tmp_path = Path(tmp_name)
    fd_owned = True
    try:
        os.fchmod(fd, 0o600)
        fh = os.fdopen(fd, "w", encoding="utf-8")
        fd_owned = False
        with fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        tmp_path.replace(target)
    except Exception:
        if fd_owned:
            os.close(fd)
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _export_smt2_directory(
    dag: LemmaDAG,
    selected_ids: Sequence[str],
    out_dir_str: str,
) -> list[str]:
    """Validate target directory and export <LEMMA_ID>.smt2 files safely."""
    raw_parts = Path(out_dir_str).parts
    if ".." in raw_parts or any(part in _FORBIDDEN_OUTPUT_PARTS for part in raw_parts):
        msg = f"Refusing unsafe SMT2 output path: {out_dir_str}"
        raise ValueError(msg)
    out_dir = Path(out_dir_str)
    if _has_symlink_ancestor_or_self(out_dir):
        msg = f"Refusing symlinked SMT2 output path: {out_dir}"
        raise OSError(msg)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for lid in selected_ids:
        if _SAFE_LEMMA_ID_RE.fullmatch(lid) is None:
            msg = f"Unsafe lemma identifier for SMT2 filename: {lid!r}"
            raise ValueError(msg)
        dest = out_dir / f"{lid}.smt2"
        _atomic_write_smt2_file(dest, export_lemma_smt2(dag.get(lid)))
        written.append(str(dest))
    return written


def _parse_lemma_id_args(raw_ids: Sequence[str] | None) -> list[str]:
    """Flatten repeatable and comma-separated --lemma-id arguments."""
    if not raw_ids:
        return []
    ordered: list[str] = []
    seen: set[str] = set()
    for raw in raw_ids:
        for part in raw.split(","):
            cleaned = part.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                ordered.append(cleaned)
    return ordered


def _dependency_closure(dag: LemmaDAG, requested_ids: Sequence[str]) -> list[str]:
    """Return dependency-closed topological lemma IDs for requested_ids."""
    needed: set[str] = set()
    stack = list(requested_ids)
    while stack:
        lid = stack.pop()
        if lid in needed:
            continue
        spec = dag.get(lid)
        needed.add(lid)
        stack.extend(spec.depends_on)
    return [spec.lemma_id for spec in dag.topological_specs() if spec.lemma_id in needed]


def _resolve_seed(raw_seed: str | int | None) -> int:
    """Resolve optional hex string or integer DRT seed."""
    if raw_seed is None:
        return DEFAULT_DRT_SEED
    if isinstance(raw_seed, int) and not isinstance(raw_seed, bool):
        return raw_seed
    text_val = str(raw_seed).strip()
    return int(text_val, 16) if text_val.lower().startswith("0x") else int(text_val)


def _evaluate_amep_case(
    case: LemmaCassetteCase,
    *,
    spec_tree_sha256: str,
) -> tuple[bool, str, str | None, ToolCallStep]:
    """Evaluate one multi-hop AMEP delegation case and verify receipt integrity."""
    ws_uuid = uuid.UUID(case.workspace_id) if case.workspace_id else None
    req_id = f"validate-lemmas:{case.case_id}"
    try:
        steps = [s.to_delegation_step() for s in case.steps]
        witness = verify_attenuation_chain(
            steps,
            now_mono_ns=case.now_mono_ns,
            workspace_id=ws_uuid,
            request_id=req_id,
        )
        leaf = steps[-1]
        witness.assert_bound(
            principal_id=leaf.principal_id,
            agent_principal_id=leaf.agent_principal_id,
            require_agent_match=leaf.agent_principal_id is not None,
            workspace_id=ws_uuid,
            required_mask=leaf.capability_mask,
            request_id=req_id,
            now_mono_ns=case.now_mono_ns,
        )
        receipt = build_lemma_proof_receipt(
            theorem_id="THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION",
            discharged_lemmas=(
                "INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
                "INV_AMEP_ROOT_AUTHORITY_REVOCATION_LIVENESS",
                "THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION",
            ),
            spec_tree_sha256=spec_tree_sha256,
            verdict="PROVEN",
            request_id=req_id,
            principal_id=leaf.principal_id,
            agent_principal_id=leaf.agent_principal_id,
            workspace_id=ws_uuid,
            capability_mask=leaf.capability_mask,
            capabilities=capabilities_to_names(Capability(leaf.capability_mask)),
            delegation_depth=leaf.depth,
            credential_fingerprint_12=leaf.token_fingerprint_12,
        )
        receipt_ok = verify_lemma_proof_receipt(receipt.to_dict())
    except (DelegationRevokedError, DelegationAttenuationError) as exc:
        inv_id = exc.invariant_id
        step_idx = exc.step_index
        err_code = (
            "DELEGATION_CHAIN_REVOKED"
            if isinstance(exc, DelegationRevokedError)
            else "DELEGATION_ATTENUATION_VIOLATION"
        )
        matched_expectation = (
            case.expect_outcome == "DENIED"
            and (case.expected_invariant is None or case.expected_invariant == inv_id)
            and (case.expected_step_index is None or case.expected_step_index == step_idx)
        )
        step_trace = ToolCallStep(
            tool="amep.verify_attenuation_chain",
            args={"case_id": case.case_id, "steps": len(case.steps)},
            result={
                "verdict": "DENIED",
                "invariant_id": inv_id,
                "step_index": step_idx,
                "matched_expectation": matched_expectation,
            },
        )
        if matched_expectation:
            line = (
                f"  - [PASS] {case.case_id}: expected DENIED ({inv_id} at step {step_idx}) "
                f"- {exc.detail}"
            )
            return True, line, None, step_trace
        line = f"  - [FAIL] {case.case_id}: {inv_id} at step {step_idx} - {exc.detail}"
        return False, line, err_code, step_trace

    if not receipt_ok:
        step_trace = ToolCallStep(
            tool="amep.verify_attenuation_chain",
            args={"case_id": case.case_id, "steps": len(case.steps)},
            result={"verdict": "INVALID_RECEIPT", "matched_expectation": False},
        )
        return (
            False,
            f"  - [FAIL] {case.case_id}: receipt integrity check failed",
            "LEMMA_PROOF_FAILED",
            step_trace,
        )

    if case.expect_outcome == "DENIED":
        step_trace = ToolCallStep(
            tool="amep.verify_attenuation_chain",
            args={"case_id": case.case_id, "steps": len(case.steps)},
            result={"verdict": "PROVEN", "matched_expectation": False},
        )
        return (
            False,
            (
                f"  - [FAIL] {case.case_id}: expected DENIED "
                f"({case.expected_invariant or 'AMEP'}), but chain proved valid"
            ),
            "DELEGATION_ATTENUATION_VIOLATION",
            step_trace,
        )

    step_trace = ToolCallStep(
        tool="amep.verify_attenuation_chain",
        args={"case_id": case.case_id, "steps": len(case.steps)},
        result={
            "verdict": "PROVEN",
            "witness_lemma": witness.lemma_id,
            "receipt_sha256": receipt.receipt_sha256,
            "matched_expectation": True,
        },
    )
    caps_str = ",".join(receipt.capabilities) or "NONE"
    line = (
        f"  - [PASS] {case.case_id} (depth={receipt.delegation_depth}, "
        f"mask=0x{receipt.capability_mask:02x} [{caps_str}], "
        f"receipt_sha12={receipt.receipt_sha256[:12]})"
    )
    return True, line, None, step_trace


def _build_failure_report(  # noqa: PLR0913
    *,
    rendered: str,
    tool_trace: Sequence[ToolCallStep],
    t0: float,
    status: str,
    error_code: str,
    detail: str,
    scrubber: ContextScrubber,
) -> ValidationReport:
    """Build a scrubbed failure ValidationReport."""
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return ValidationReport(
        command="validate-lemmas",
        rendered_context=scrubber(scrub_text(rendered)),
        tool_trace=tuple(tool_trace),
        metrics=ReportMetrics(ttft_ms=None, total_latency_ms=elapsed_ms),
        schema_status=SchemaStatus(
            valid=False,
            status=status,
            error_code=error_code,
            detail=scrubber(scrub_text(detail)),
        ),
    )


def _load_cassette_argument(
    raw_fixture: str | None,
) -> tuple[LemmaCassetteModel | None, ExitCode | None, str | None, str | None]:
    """Load and validate optional --fixture YAML cassette returning typed failure info."""
    if not raw_fixture:
        return None, None, None, None
    fixture_path = Path(raw_fixture)
    if not fixture_path.exists():
        return (
            None,
            ExitCode.RUNTIME_ERROR,
            "FILE_NOT_FOUND",
            f"Fixture file does not exist: {fixture_path}",
        )
    try:
        raw_yaml = _read_fixture_secure(fixture_path)
    except PermissionError as err:
        return None, ExitCode.SCHEMA_OR_POLICY_VIOLATION, "FIXTURE_POLICY_DENIED", str(err)
    except (OSError, UnicodeDecodeError, ValueError) as err:
        return None, ExitCode.RUNTIME_ERROR, "INVALID_FIXTURE_FILE", str(err)

    try:
        parsed_raw = yaml.safe_load(raw_yaml)
        if not isinstance(parsed_raw, dict):
            msg = "Cassette root must be a YAML mapping."
            raise TypeError(msg)  # noqa: TRY301
        cassette = LemmaCassetteModel.model_validate(parsed_raw)
    except (yaml.YAMLError, ValidationError, TypeError, ValueError) as err:
        return (
            None,
            ExitCode.SCHEMA_OR_POLICY_VIOLATION,
            "INVALID_CASSETTE_SCHEMA",
            f"Cassette schema validation failed: {err}",
        )
    return cassette, None, None, None


async def handle_validate_lemmas(  # noqa: C901, PLR0911, PLR0912, PLR0915
    args: argparse.Namespace,
    *,
    scrubber: ContextScrubber = default_context_scrubber,
) -> tuple[ValidationReport, ExitCode]:
    """Execute offline ROBDD proof, DRT oracle suite, SMT2 export, and AMEP YAML cassettes."""
    t0 = time.perf_counter()
    raw_fixture: str | None = getattr(args, "fixture", None)
    raw_emit_smt2: str | None = getattr(args, "emit_smt2", None)
    raw_lemma_ids: list[str] | None = getattr(args, "lemma_ids", None)
    drt_samples = int(getattr(args, "drt_samples", DEFAULT_CLI_DRT_SAMPLES))
    permutations = int(getattr(args, "permutations", DEFAULT_CLI_PERMUTATIONS))

    arg_strings: list[str | None] = [raw_fixture, raw_emit_smt2, *(raw_lemma_ids or [])]
    hygiene_err = _check_cli_arg_hygiene(arg_strings)
    if hygiene_err is not None:
        err_code, err_detail = hygiene_err
        return (
            _build_failure_report(
                rendered=f"Argument hygiene check rejected invocation ({err_code}).",
                tool_trace=(),
                t0=t0,
                status="VIOLATION",
                error_code=err_code,
                detail=err_detail,
                scrubber=scrubber,
            ),
            ExitCode.SCHEMA_OR_POLICY_VIOLATION,
        )

    if not (MIN_DRT_SAMPLES <= drt_samples <= MAX_DRT_SAMPLES):
        return (
            _build_failure_report(
                rendered=f"Invalid --drt-samples={drt_samples} (allowed 16..2000).",
                tool_trace=(),
                t0=t0,
                status="VIOLATION",
                error_code="INVALID_DRT_SAMPLES",
                detail="--drt-samples must be between 16 and 2000.",
                scrubber=scrubber,
            ),
            ExitCode.SCHEMA_OR_POLICY_VIOLATION,
        )

    if not (1 <= permutations <= MAX_CLI_PERMUTATIONS):
        return (
            _build_failure_report(
                rendered=f"Invalid --permutations={permutations} (allowed 1..16).",
                tool_trace=(),
                t0=t0,
                status="VIOLATION",
                error_code="INVALID_PERMUTATIONS",
                detail="--permutations must be between 1 and 16.",
                scrubber=scrubber,
            ),
            ExitCode.SCHEMA_OR_POLICY_VIOLATION,
        )

    tool_steps: list[ToolCallStep] = []
    with _offline_socket_guard():
        cassette, cas_exit, cas_code, cas_detail = _load_cassette_argument(raw_fixture)
        if cas_exit is not None:
            status_label = "runtime_error" if cas_exit == ExitCode.RUNTIME_ERROR else "VIOLATION"
            return (
                _build_failure_report(
                    rendered=f"Fixture load failed: {cas_code} - {cas_detail}",
                    tool_trace=(),
                    t0=t0,
                    status=status_label,
                    error_code=cas_code or "FIXTURE_LOAD_FAILED",
                    detail=cas_detail or "Failed to load fixture",
                    scrubber=scrubber,
                ),
                cas_exit,
            )

        effective_drt = (
            cassette.drt_samples_per_lemma
            if cassette is not None and cassette.drt_samples_per_lemma is not None
            else drt_samples
        )
        effective_seed = _resolve_seed(cassette.seed if cassette is not None else None)
        requested_ids = _parse_lemma_id_args(raw_lemma_ids)
        if not requested_ids and cassette is not None and cassette.lemma_ids:
            requested_ids = _parse_lemma_id_args(cassette.lemma_ids)

        full_dag = build_canonical_lemma_dag()
        known_ids = {s.lemma_id for s in full_dag.topological_specs()}
        unknown_ids = [lid for lid in requested_ids if lid not in known_ids]
        if unknown_ids:
            detail = f"Unknown security lemma ID(s): {', '.join(unknown_ids)}"
            return (
                _build_failure_report(
                    rendered=detail,
                    tool_trace=(),
                    t0=t0,
                    status="VIOLATION",
                    error_code="UNKNOWN_SECURITY_LEMMA",
                    detail=detail,
                    scrubber=scrubber,
                ),
                ExitCode.SCHEMA_OR_POLICY_VIOLATION,
            )

        if requested_ids:
            closure_ids = _dependency_closure(full_dag, requested_ids)
            eval_dag = LemmaDAG([full_dag.get(lid) for lid in closure_ids])
        else:
            closure_ids = [s.lemma_id for s in full_dag.topological_specs()]
            eval_dag = full_dag

        prover = FiniteDomainProver(permutations=permutations)
        proof_report = eval_dag.prove_all(prover=prover, verify_canaries=True)
        proven_count = sum(1 for r in proof_report.results if r.verdict == "PROVEN")
        total_lemmas = len(proof_report.results)
        canaries_killed = sum(r.canaries_killed for r in proof_report.results)
        canaries_total = sum(r.canaries_total for r in proof_report.results)
        first_failed = next(
            (r.lemma_id for r in proof_report.results if r.verdict != "PROVEN"),
            None,
        )
        tool_steps.append(
            ToolCallStep(
                tool="lemma_dag.prove_all",
                args={"lemma_count": total_lemmas, "permutations": permutations},
                result={
                    "all_proven": proof_report.all_proven,
                    "proven_count": proven_count,
                    "total_lemmas": total_lemmas,
                    "canaries_killed": canaries_killed,
                    "failed_lemma": first_failed,
                },
            )
        )

        drt_report = run_drt_suite(
            eval_dag,
            seed=effective_seed,
            samples_per_lemma=effective_drt,
        )
        drt_samples_total = sum(r.samples_checked for r in drt_report.results)
        drt_mismatches = sum(1 for r in drt_report.results if not r.passed)
        tool_steps.append(
            ToolCallStep(
                tool="lemma_drt.run_suite",
                args={"samples_per_lemma": effective_drt, "seed": hex(effective_seed)},
                result={
                    "all_passed": drt_report.all_passed,
                    "samples_total": drt_samples_total,
                    "mismatches": drt_mismatches,
                },
            )
        )

        catalog_root_sha = get_cached_catalog_digest_meta()[0]
        case_lines: list[str] = []
        amep_failures: list[str] = []
        first_amep_code: str | None = None
        if cassette is not None:
            for case in cassette.amep_cases:
                ok, line, case_err_code, step_trace = _evaluate_amep_case(
                    case,
                    spec_tree_sha256=catalog_root_sha,
                )
                case_lines.append(line)
                tool_steps.append(step_trace)
                if not ok:
                    amep_failures.append(line.strip())
                    if first_amep_code is None and case_err_code is not None:
                        first_amep_code = case_err_code

        smt2_written: list[str] = []
        if raw_emit_smt2:
            try:
                smt2_written = _export_smt2_directory(eval_dag, closure_ids, raw_emit_smt2)
            except ValueError as err:
                return (
                    _build_failure_report(
                        rendered=f"SMT2 export rejected: {err}",
                        tool_trace=tool_steps,
                        t0=t0,
                        status="VIOLATION",
                        error_code="SMT2_PATH_VIOLATION",
                        detail=str(err),
                        scrubber=scrubber,
                    ),
                    ExitCode.SCHEMA_OR_POLICY_VIOLATION,
                )
            except OSError as err:
                return (
                    _build_failure_report(
                        rendered=f"SMT2 export failed: {err}",
                        tool_trace=tool_steps,
                        t0=t0,
                        status="runtime_error",
                        error_code="SMT2_WRITE_ERROR",
                        detail=str(err),
                        scrubber=scrubber,
                    ),
                    ExitCode.RUNTIME_ERROR,
                )
            tool_steps.append(
                ToolCallStep(
                    tool="lemma_smt2.export",
                    args={"output_dir": raw_emit_smt2},
                    result={"files_written": len(smt2_written)},
                )
            )

        all_suite_ok = proof_report.all_proven and drt_report.all_passed and not amep_failures
        first_failed_drt = next((r.lemma_id for r in drt_report.results if not r.passed), None)
        amep_failed_lemma = (
            "INV_AMEP_ROOT_AUTHORITY_REVOCATION_LIVENESS"
            if first_amep_code == "DELEGATION_CHAIN_REVOKED"
            else "INV_AMEP_DELEGATION_ATTENUATION_CHAIN"
        )
        suite_failed_lemma = (
            None if all_suite_ok else (first_failed or first_failed_drt or amep_failed_lemma)
        )
        suite_receipt = build_lemma_proof_receipt(
            theorem_id=requested_ids[0]
            if len(requested_ids) == 1
            else "ADMIN_SECURITY_LEMMA_SUITE",
            discharged_lemmas=tuple(
                r.lemma_id for r in proof_report.results if r.verdict == "PROVEN"
            ),
            failed_lemma=suite_failed_lemma,
            spec_tree_sha256=catalog_root_sha,
            verdict="PROVEN" if all_suite_ok else "COUNTEREXAMPLE",
            request_id="cli-validate-lemmas",
        )

    context_lines = [
        f"Catalog: kb-lemma-report/v1 | spec_tree_sha256: {catalog_root_sha}",
        (
            f"Lemmas Evaluated: {proven_count}/{total_lemmas} PROVEN | "
            f"Canaries Killed: {canaries_killed}/{canaries_total} | "
            f"DRT: {drt_samples_total} samples ({drt_mismatches} mismatches)"
        ),
        (
            f"Fixture: {raw_fixture or '(none)'} "
            f"({len(cassette.amep_cases) if cassette else 0} chains, "
            f"{len(amep_failures)} violations)"
        ),
        (
            f"Receipt: {suite_receipt.schema_version} | "
            f"sha256={suite_receipt.receipt_sha256} | verdict={suite_receipt.verdict}"
        ),
        f"SMT-LIB2 Export: {len(smt2_written)} file(s)"
        if smt2_written
        else "SMT-LIB2 Export: (none)",
    ]
    if case_lines:
        context_lines.append("Chains:")
        context_lines.extend(case_lines)

    rendered_ctx = scrubber(scrub_text("\n".join(context_lines)))
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    all_ok = proof_report.all_proven and drt_report.all_passed and not amep_failures
    if all_ok:
        detail = (
            f"{proven_count}/{total_lemmas} lemmas proven; "
            f"{canaries_killed}/{canaries_total} canaries killed; "
            f"{len(cassette.amep_cases) if cassette else 0} AMEP chains verified"
        )
        return (
            ValidationReport(
                command="validate-lemmas",
                rendered_context=rendered_ctx,
                tool_trace=tuple(tool_steps),
                metrics=ReportMetrics(ttft_ms=None, total_latency_ms=elapsed_ms),
                schema_status=SchemaStatus(
                    valid=True,
                    status="PROVEN",
                    error_code=None,
                    detail=detail,
                ),
            ),
            ExitCode.OK,
        )

    if amep_failures:
        err_code = first_amep_code or "DELEGATION_ATTENUATION_VIOLATION"
        fail_detail = f"AMEP delegation violation: {'; '.join(amep_failures)}"
    elif not proof_report.all_proven:
        err_code = "LEMMA_PROOF_FAILED"
        fail_detail = f"Lemma proof failed at {first_failed or 'unknown'}"
    else:
        err_code = "LEMMA_PROOF_FAILED"
        fail_detail = f"DRT oracle mismatch ({drt_mismatches} failing oracle(s))"

    return (
        ValidationReport(
            command="validate-lemmas",
            rendered_context=rendered_ctx,
            tool_trace=tuple(tool_steps),
            metrics=ReportMetrics(ttft_ms=None, total_latency_ms=elapsed_ms),
            schema_status=SchemaStatus(
                valid=False,
                status="VIOLATION",
                error_code=err_code,
                detail=scrubber(scrub_text(fail_detail)),
            ),
        ),
        ExitCode.SCHEMA_OR_POLICY_VIOLATION,
    )
