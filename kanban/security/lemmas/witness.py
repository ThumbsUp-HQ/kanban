# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Ghosts-of-Departed-Proofs (GDP) sealed LemmaWitness[L] capabilities (KB-LEMMA-SEC-03).

Zero runtime database or sqlalchemy imports so kanban, mcp, and agent share
unforgeable, TOCTOU-bound capability witnesses without violating import-linter
layer boundaries (mcp -/-> database).
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
import uuid  # Required at runtime for dataclass field validation
from collections import OrderedDict
from dataclasses import InitVar, dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Final, Literal, NoReturn, Protocol, final

from kanban.security.lemmas.ast import length_prefixed_bytes, length_prefixed_sha256
from kanban.security.lemmas.catalog import get_canonical_lemma_specs

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = [
    "DEFAULT_WITNESS_TTL_NS",
    "MAX_WITNESS_TTL_NS",
    "AdminAal2Proven",
    "AdminProven",
    "AttenuatedDelegationProven",
    "CommentProven",
    "Conj",
    "DeleteProven",
    "EditProven",
    "LemmaWitness",
    "LinkProven",
    "ProofTag",
    "ShareProven",
    "SupportsSessionInfo",
    "TransitionProven",
    "ViewProven",
    "WitnessBindingError",
    "WitnessForgeryError",
    "combine_witnesses",
]

DEFAULT_WITNESS_TTL_NS: Final[int] = 5_000_000_000
MAX_WITNESS_TTL_NS: Final[int] = 5_000_000_000
_MAX_CAPABILITY_MASK: Final[int] = 0xFF
_MAX_CONJ_DEPTH: Final[int] = 16
_MAX_TRACKED_NONCES: Final[int] = 65_536
_NONCE_LEN: Final[int] = 16
_ALLOWED_WITNESS_SURFACES: Final[frozenset[str]] = frozenset({"agent", "docs", "admin"})
_WITNESS_FP12_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{12}$")

WitnessSurface = Literal["agent", "docs", "admin"]

# Module-private forging capability, process integrity key, and one-shot replay ledger.
# Neither sentinel nor key is ever stored on or referenced by any LemmaWitness instance.
_MINT_CAPABILITY: Final[object] = object()
_UNSET_GUARD: Final[object] = object()
_PROCESS_WITNESS_KEY: Final[bytes] = secrets.token_bytes(32)
_CONSUMED_NONCES_LOCK: Final[threading.Lock] = threading.Lock()
_CONSUMED_WITNESS_NONCES: Final[OrderedDict[bytes, int]] = OrderedDict()


class WitnessForgeryError(RuntimeError):
    """Raised when code attempts to forge, copy, replace, pickle, or subclass LemmaWitness."""


class WitnessBindingError(RuntimeError):
    """Raised when a LemmaWitness fails runtime identity, object, epoch, or TTL verification."""


class SupportsSessionInfo(Protocol):
    """Structural protocol for SQLAlchemy AsyncSession/Session without importing sqlalchemy."""

    @property
    def info(self) -> Mapping[str, object]:
        """Return session metadata mapping holding rls_tx_epoch."""
        ...

    def in_transaction(self) -> bool:
        """Return True when the session currently holds an active transaction."""
        ...


class ProofTag(Protocol):
    """Base phantom proof tag protocol carried statically by LemmaWitness[L]."""

    @property
    def _proof_tag(self) -> str:
        """Distinct literal discriminator preventing structural equivalence under mypy --strict."""
        ...


class ViewProven(ProofTag, Protocol):
    """Phantom proof tag certifying Capability.VIEW."""

    @property
    def _proof_tag(self) -> Literal["VIEW"]:
        """Literal discriminator for VIEW proofs."""
        ...


class CommentProven(ProofTag, Protocol):
    """Phantom proof tag certifying Capability.COMMENT."""

    @property
    def _proof_tag(self) -> Literal["COMMENT"]:
        """Literal discriminator for COMMENT proofs."""
        ...


class EditProven(ProofTag, Protocol):
    """Phantom proof tag certifying Capability.EDIT."""

    @property
    def _proof_tag(self) -> Literal["EDIT"]:
        """Literal discriminator for EDIT proofs."""
        ...


class TransitionProven(ProofTag, Protocol):
    """Phantom proof tag certifying Capability.TRANSITION."""

    @property
    def _proof_tag(self) -> Literal["TRANSITION"]:
        """Literal discriminator for TRANSITION proofs."""
        ...


class LinkProven(ProofTag, Protocol):
    """Phantom proof tag certifying Capability.LINK."""

    @property
    def _proof_tag(self) -> Literal["LINK"]:
        """Literal discriminator for LINK proofs."""
        ...


class ShareProven(ProofTag, Protocol):
    """Phantom proof tag certifying Capability.SHARE."""

    @property
    def _proof_tag(self) -> Literal["SHARE"]:
        """Literal discriminator for SHARE proofs."""
        ...


class AdminProven(ProofTag, Protocol):
    """Phantom proof tag certifying Capability.ADMIN."""

    @property
    def _proof_tag(self) -> Literal["ADMIN"]:
        """Literal discriminator for ADMIN proofs."""
        ...


class DeleteProven(ProofTag, Protocol):
    """Phantom proof tag certifying Capability.DELETE."""

    @property
    def _proof_tag(self) -> Literal["DELETE"]:
        """Literal discriminator for DELETE proofs."""
        ...


class AdminAal2Proven(ProofTag, Protocol):
    """Phantom proof tag certifying verified admin role + fresh AAL2 step-up."""

    @property
    def _proof_tag(self) -> Literal["ADMIN_AAL2"]:
        """Literal discriminator for ADMIN_AAL2 proofs."""
        ...


class AttenuatedDelegationProven(ProofTag, Protocol):
    """Phantom proof tag certifying AMEP I1..I6 multi-hop delegation attenuation."""

    @property
    def _proof_tag(self) -> Literal["ATTENUATED_DELEGATION"]:
        """Literal discriminator for ATTENUATED_DELEGATION proofs."""
        ...


class Conj[L1: ProofTag, L2: ProofTag](ProofTag, Protocol):
    """Phantom conjunction proof tag combining two verified proof tags in order."""

    @property
    def _proof_tag(self) -> Literal["CONJ"]:
        """Literal discriminator for CONJ proofs."""
        ...

    @property
    def _conj_left(self) -> L1:
        """Left phantom proof tag."""
        ...

    @property
    def _conj_right(self) -> L2:
        """Right phantom proof tag."""
        ...


@lru_cache(maxsize=1)
def _canonical_spec_hashes() -> Mapping[str, str]:
    """Load and cache canonical lemma specification SHA-256 digests once per process."""
    return {spec.lemma_id: spec.spec_sha256 for spec in get_canonical_lemma_specs()}


def _compare_str_digest(left: object, right: object) -> bool:
    """Compare two UTF-8 strings in constant time without raising TypeError on non-ASCII text."""
    if not isinstance(left, str) or not isinstance(right, str):
        return False
    try:
        return hmac.compare_digest(left.encode(), right.encode())
    except UnicodeEncodeError:
        return False


def _split_conj_operands(inner: str) -> tuple[str, str] | None:
    """Split top-level 'L1,L2' inside CONJ(...) respecting balanced nested parentheses."""
    if not inner:
        return None
    depth = 0
    comma_idx = -1
    for idx, ch in enumerate(inner):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return None
        elif ch == "," and depth == 0:
            if comma_idx != -1:
                return None
            comma_idx = idx
    if depth != 0 or comma_idx <= 0 or comma_idx >= len(inner) - 1:
        return None
    return inner[:comma_idx], inner[comma_idx + 1 :]


def _expected_spec_sha256_for_lemma_id(lemma_id: str, *, _depth: int = 0) -> str | None:
    """Resolve canonical spec_sha256 for registered atomic lemmas or valid CONJ(L1,L2) trees."""
    if _depth > _MAX_CONJ_DEPTH or not lemma_id:
        return None
    canonical = _canonical_spec_hashes().get(lemma_id)
    if canonical is not None:
        return canonical
    if lemma_id.startswith("CONJ(") and lemma_id.endswith(")"):
        parts = _split_conj_operands(lemma_id[5:-1])
        if parts is None:
            return None
        left_sha = _expected_spec_sha256_for_lemma_id(parts[0], _depth=_depth + 1)
        right_sha = _expected_spec_sha256_for_lemma_id(parts[1], _depth=_depth + 1)
        if left_sha is None or right_sha is None:
            return None
        return length_prefixed_sha256(
            b"CONJ",
            left_sha.encode("ascii"),
            right_sha.encode("ascii"),
        )
    return None


def _normalize_uuid(val: object) -> uuid.UUID | None:
    """Coerce UUID subclasses (e.g. asyncpg pgproto.UUID) to exact stdlib uuid.UUID."""
    if val is None:
        return None
    if type(val) is uuid.UUID:
        return val
    if not isinstance(val, uuid.UUID):
        msg = "Expected uuid.UUID instance or None."
        raise WitnessForgeryError(msg)
    return uuid.UUID(bytes=val.bytes)


def _encode_attenuation_sets(
    project_allowlist: frozenset[uuid.UUID] | None,
    allowed_tools: frozenset[str] | None,
) -> tuple[bytes, bytes]:
    """Encode optional project and tool allowlists deterministically for seal hashing."""
    proj_bytes = (
        b"N"
        if project_allowlist is None
        else b"U:" + length_prefixed_bytes(*sorted(u.bytes for u in project_allowlist))
    )
    tool_bytes = (
        b"N"
        if allowed_tools is None
        else b"T:" + length_prefixed_bytes(*(s.encode() for s in sorted(allowed_tools)))
    )
    return proj_bytes, tool_bytes


def _compute_witness_seal(w: LemmaWitness[Any], nonce: bytes) -> bytes:
    """Compute ephemeral process-keyed BLAKE2b seal over bound witness and attenuation fields."""
    epoch = w.rls_tx_epoch
    if epoch is None:
        epoch_bytes = b"N"
    elif isinstance(epoch, int) and not isinstance(epoch, bool):
        epoch_bytes = f"I:{epoch}".encode("ascii")
    else:
        epoch_bytes = b"S:" + str(epoch).encode()

    proj_bytes = b"N"
    tool_bytes = b"N"
    if w.project_allowlist is not None or w.allowed_tools is not None:
        proj_bytes, tool_bytes = _encode_attenuation_sets(w.project_allowlist, w.allowed_tools)

    payload = length_prefixed_bytes(
        b"KB_WITNESS_V2",
        w.lemma_id.encode(),
        w.spec_sha256.encode(),
        w.principal_id.bytes,
        b"" if w.agent_principal_id is None else w.agent_principal_id.bytes,
        b"" if w.workspace_id is None else w.workspace_id.bytes,
        b"" if w.object_id is None else w.object_id.bytes,
        f"{w.capability_mask}".encode("ascii"),
        b"N" if w.fencing_token is None else f"I:{w.fencing_token}".encode("ascii"),
        epoch_bytes,
        w.request_id.encode(),
        f"{w.issued_at_mono_ns}".encode("ascii"),
        f"{w.ttl_ns}".encode("ascii"),
        b"N" if w.delegation_depth is None else f"I:{w.delegation_depth}".encode("ascii"),
        b"N" if w.surface is None else b"S:" + w.surface.encode(),
        proj_bytes,
        tool_bytes,
        b"N" if w.remaining_calls is None else f"I:{w.remaining_calls}".encode("ascii"),
        b"N" if w.token_fingerprint_12 is None else b"S:" + w.token_fingerprint_12.encode(),
        nonce,
    )
    return hashlib.blake2b(payload, key=_PROCESS_WITNESS_KEY, digest_size=32).digest()


def _resolve_now_mono_ns(now_mono_ns: int | None) -> int:
    if now_mono_ns is None:
        return time.monotonic_ns()
    raw_now: object = now_mono_ns
    if isinstance(raw_now, bool) or not isinstance(raw_now, int):
        msg = "now_mono_ns must be an integer nanosecond timestamp."
        raise WitnessBindingError(msg)
    return raw_now


def _consume_witness_nonce(nonce: bytes, *, now_ns: int, expires_ns: int) -> None:
    """Atomically record a consumed one-shot witness nonce and reject replay attempts."""
    with _CONSUMED_NONCES_LOCK:
        if nonce in _CONSUMED_WITNESS_NONCES:
            msg = "Witness has already been consumed (replay rejected)."
            raise WitnessBindingError(msg)
        if len(_CONSUMED_WITNESS_NONCES) >= _MAX_TRACKED_NONCES:
            expired = [k for k, exp in _CONSUMED_WITNESS_NONCES.items() if exp < now_ns]
            for k in expired:
                _CONSUMED_WITNESS_NONCES.pop(k, None)
            if len(_CONSUMED_WITNESS_NONCES) >= _MAX_TRACKED_NONCES:
                msg = "Consumed witness nonce replay ledger capacity exceeded."
                raise WitnessBindingError(msg)
        _CONSUMED_WITNESS_NONCES[nonce] = expires_ns


def _validate_witness_epoch_and_fencing(w: LemmaWitness[Any]) -> None:
    """Validate optional rls_tx_epoch and fencing_token types on LemmaWitness."""
    raw_epoch: object = w.rls_tx_epoch
    if raw_epoch is not None and (
        isinstance(raw_epoch, bool) or not isinstance(raw_epoch, (int, str))
    ):
        msg = "Witness rls_tx_epoch must be an integer, string, or None."
        raise WitnessForgeryError(msg)
    if isinstance(raw_epoch, str):
        try:
            raw_epoch.encode()
        except UnicodeEncodeError as exc:
            msg = "Witness string rls_tx_epoch contains invalid UTF-8 surrogate."
            raise WitnessForgeryError(msg) from exc
    raw_fencing: object = w.fencing_token
    if raw_fencing is not None and (
        isinstance(raw_fencing, bool) or not isinstance(raw_fencing, int) or raw_fencing < 0
    ):
        msg = "Witness fencing_token must be a non-negative integer or None."
        raise WitnessForgeryError(msg)


def _validate_witness_core_fields(w: LemmaWitness[Any]) -> None:
    """Validate mandatory identity, digest, scalar, and UTF-8 invariants on LemmaWitness."""
    raw_lid: object = w.lemma_id
    raw_spec: object = w.spec_sha256
    if not isinstance(raw_lid, str) or not isinstance(raw_spec, str):
        msg = "Witness lemma_id and spec_sha256 must be strings."
        raise WitnessForgeryError(msg)
    expected_spec = _expected_spec_sha256_for_lemma_id(raw_lid)
    if expected_spec is None:
        msg = f"Cannot mint witness for unknown lemma_id {raw_lid!r}."
        raise WitnessForgeryError(msg)
    if not _compare_str_digest(raw_spec, expected_spec):
        msg = f"Witness spec_sha256 does not match canonical digest for {raw_lid!r}."
        raise WitnessForgeryError(msg)
    raw_req: object = w.request_id
    if not isinstance(raw_req, str):
        msg = "Witness request_id must be a string."
        raise WitnessForgeryError(msg)
    try:
        raw_req.encode()
    except UnicodeEncodeError as exc:
        msg = "Witness request_id contains invalid UTF-8 surrogate."
        raise WitnessForgeryError(msg) from exc
    raw_ttl: object = w.ttl_ns
    if (
        isinstance(raw_ttl, bool)
        or not isinstance(raw_ttl, int)
        or not (0 < raw_ttl <= MAX_WITNESS_TTL_NS)
    ):
        msg = f"Witness ttl_ns must be in (0, {MAX_WITNESS_TTL_NS}]."
        raise WitnessForgeryError(msg)
    raw_mask: object = w.capability_mask
    if (
        isinstance(raw_mask, bool)
        or not isinstance(raw_mask, int)
        or not (0 <= raw_mask <= _MAX_CAPABILITY_MASK)
    ):
        msg = "Witness capability_mask must be an integer in [0, 255]."
        raise WitnessForgeryError(msg)
    raw_issued: object = w.issued_at_mono_ns
    if isinstance(raw_issued, bool) or not isinstance(raw_issued, int):
        msg = "Witness issued_at_mono_ns must be an integer."
        raise WitnessForgeryError(msg)
    _validate_witness_epoch_and_fencing(w)
    raw_pid: object = w.principal_id
    if raw_pid is None:
        msg = "Witness principal_id cannot be None."
        raise WitnessForgeryError(msg)


def _validate_attenuation_metadata(w: LemmaWitness[Any]) -> frozenset[uuid.UUID] | None:  # noqa: C901, PLR0912
    """Validate optional attenuation fields on LemmaWitness and normalize project UUIDs."""
    raw_depth: object = w.delegation_depth
    if raw_depth is not None and (
        isinstance(raw_depth, bool) or not isinstance(raw_depth, int) or raw_depth < 0
    ):
        msg = "Witness delegation_depth must be a non-negative integer or None."
        raise WitnessForgeryError(msg)
    raw_surf: object = w.surface
    if raw_surf is not None and (
        not isinstance(raw_surf, str) or raw_surf not in _ALLOWED_WITNESS_SURFACES
    ):
        msg = "Witness surface must be 'agent', 'docs', 'admin', or None."
        raise WitnessForgeryError(msg)
    norm_projects: frozenset[uuid.UUID] | None = None
    raw_proj: object = w.project_allowlist
    if raw_proj is not None:
        if isinstance(raw_proj, (str, bytes)) or not isinstance(raw_proj, frozenset):
            msg = "Witness project_allowlist must be a frozenset of UUIDs or None."
            raise WitnessForgeryError(msg)
        normalized_items: list[uuid.UUID] = []
        for item in raw_proj:
            coerced = _normalize_uuid(item)
            if coerced is None:
                msg = "Witness project_allowlist cannot contain None."
                raise WitnessForgeryError(msg)
            normalized_items.append(coerced)
        norm_projects = frozenset(normalized_items)
    raw_tools: object = w.allowed_tools
    if raw_tools is not None:
        if isinstance(raw_tools, (str, bytes)) or not isinstance(raw_tools, frozenset):
            msg = "Witness allowed_tools must be a frozenset of tool names or None."
            raise WitnessForgeryError(msg)
        for tool in raw_tools:
            if not isinstance(tool, str):
                msg = "Witness allowed_tools entries must be strings."
                raise WitnessForgeryError(msg)
            try:
                tool.encode()
            except UnicodeEncodeError as exc:
                msg = "Witness allowed_tools contains invalid UTF-8."
                raise WitnessForgeryError(msg) from exc
    raw_calls: object = w.remaining_calls
    if raw_calls is not None and (
        isinstance(raw_calls, bool) or not isinstance(raw_calls, int) or raw_calls < 0
    ):
        msg = "Witness remaining_calls must be a non-negative integer or None."
        raise WitnessForgeryError(msg)
    raw_fp: object = w.token_fingerprint_12
    if raw_fp is not None and (
        not isinstance(raw_fp, str) or _WITNESS_FP12_RE.fullmatch(raw_fp) is None
    ):
        msg = "Witness token_fingerprint_12 must be 12 lowercase hex characters or None."
        raise WitnessForgeryError(msg)
    return norm_projects


@final
@dataclass(frozen=True, slots=True)
class LemmaWitness[L: ProofTag]:
    """Sealed runtime capability witness carrying a static phantom proof tag L."""

    lemma_id: str
    spec_sha256: str
    principal_id: uuid.UUID
    workspace_id: uuid.UUID | None
    object_id: uuid.UUID | None
    capability_mask: int
    fencing_token: int | None
    rls_tx_epoch: int | str | None
    request_id: str
    issued_at_mono_ns: int
    ttl_ns: int
    agent_principal_id: uuid.UUID | None = None
    delegation_depth: int | None = None
    surface: WitnessSurface | None = None
    project_allowlist: frozenset[uuid.UUID] | None = None
    allowed_tools: frozenset[str] | None = None
    remaining_calls: int | None = None
    token_fingerprint_12: str | None = None
    mint_guard: InitVar[object] = _UNSET_GUARD
    _nonce: bytes = field(init=False, repr=False, compare=False, hash=False)
    _seal: bytes = field(init=False, repr=False, compare=False, hash=False)

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:  # noqa: ANN401
        """Forbid subclassing LemmaWitness."""
        del kwargs
        msg = "Subclassing LemmaWitness is forbidden."
        raise WitnessForgeryError(msg)

    def __post_init__(self, mint_guard: object) -> None:
        """Verify private mint capability sentinel and bounds, then compute integrity seal."""
        if mint_guard is not _MINT_CAPABILITY:
            msg = "Direct construction or replacement of LemmaWitness is forbidden."
            raise WitnessForgeryError(msg)
        _validate_witness_core_fields(self)
        norm_projects = _validate_attenuation_metadata(self)
        object.__setattr__(self, "principal_id", _normalize_uuid(self.principal_id))
        object.__setattr__(self, "agent_principal_id", _normalize_uuid(self.agent_principal_id))
        object.__setattr__(self, "workspace_id", _normalize_uuid(self.workspace_id))
        object.__setattr__(self, "object_id", _normalize_uuid(self.object_id))
        object.__setattr__(self, "project_allowlist", norm_projects)
        nonce = secrets.token_bytes(_NONCE_LEN)
        object.__setattr__(self, "_nonce", nonce)
        object.__setattr__(self, "_seal", _compute_witness_seal(self, nonce))

    def __copy__(self) -> NoReturn:
        """Forbid shallow copying of LemmaWitness."""
        msg = "Copying LemmaWitness is forbidden."
        raise WitnessForgeryError(msg)

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        """Forbid deep copying of LemmaWitness."""
        del memo
        msg = "Deep copying LemmaWitness is forbidden."
        raise WitnessForgeryError(msg)

    def __replace__(self, **changes: Any) -> NoReturn:  # noqa: ANN401
        """Forbid copy.replace / dataclasses.replace mutation of LemmaWitness."""
        del changes
        msg = "Replacing fields on LemmaWitness is forbidden."
        raise WitnessForgeryError(msg)

    def __reduce__(self) -> NoReturn:
        """Forbid pickling LemmaWitness."""
        msg = "Pickling LemmaWitness is forbidden."
        raise WitnessForgeryError(msg)

    def __reduce_ex__(self, protocol: object) -> NoReturn:
        """Forbid pickling LemmaWitness via protocol-specific reducer."""
        del protocol
        msg = "Pickling LemmaWitness is forbidden."
        raise WitnessForgeryError(msg)

    def __getstate__(self) -> NoReturn:
        """Forbid state extraction from LemmaWitness."""
        msg = "Extracting state from LemmaWitness is forbidden."
        raise WitnessForgeryError(msg)

    def verify_integrity(self) -> None:
        """Verify process-keyed BLAKE2b integrity seal against object.__new__/slot tampering."""
        try:
            nonce_obj: object = self._nonce
            if not isinstance(nonce_obj, bytes) or len(nonce_obj) != _NONCE_LEN:
                msg = "Uninitialized or tampered LemmaWitness nonce detected."
                raise WitnessForgeryError(msg)
            expected = _compute_witness_seal(self, nonce_obj)
            seal: object = self._seal
        except (AttributeError, TypeError, UnicodeEncodeError) as exc:
            msg = "Uninitialized or tampered LemmaWitness detected."
            raise WitnessForgeryError(msg) from exc
        if not isinstance(seal, bytes) or not hmac.compare_digest(seal, expected):
            msg = "LemmaWitness integrity seal verification failed."
            raise WitnessForgeryError(msg)

    def _assert_session_epoch(self, session: SupportsSessionInfo) -> None:
        """Verify live transaction liveness and rls_tx_epoch match witness binding."""
        if self.rls_tx_epoch is None:
            msg = "Witness is not bound to an rls_tx_epoch."
            raise WitnessBindingError(msg)
        in_tx_fn = getattr(session, "in_transaction", None)
        if not callable(in_tx_fn):
            msg = "Session must expose a callable in_transaction() for rls_tx_epoch verification."
            raise WitnessBindingError(msg)
        in_tx: object = in_tx_fn()
        if not isinstance(in_tx, bool) or not in_tx:
            msg = "Session has no active transaction for witness rls_tx_epoch verification."
            raise WitnessBindingError(msg)
        live_epoch = session.info.get("rls_tx_epoch")
        if isinstance(live_epoch, bool) or live_epoch is None:
            msg = "Session is missing active rls_tx_epoch binding."
            raise WitnessBindingError(msg)
        if type(live_epoch) is not type(self.rls_tx_epoch):
            msg = "Witness rls_tx_epoch does not match active transaction epoch."
            raise WitnessBindingError(msg)
        epoch_match = (
            _compare_str_digest(live_epoch, self.rls_tx_epoch)
            if isinstance(live_epoch, str)
            else live_epoch == self.rls_tx_epoch
        )
        if not epoch_match:
            msg = "Witness rls_tx_epoch does not match active transaction epoch."
            raise WitnessBindingError(msg)

    def _assert_scope_and_mask(  # noqa: C901, PLR0912, PLR0913
        self,
        *,
        workspace_id: uuid.UUID | None,
        object_id: uuid.UUID | None,
        required_mask: int,
        expected_fencing_token: int | None,
        request_id: str | None,
        project_id: uuid.UUID | None,
        tool_name: str | None,
        expected_surface: str | None,
    ) -> None:
        """Verify workspace, object, capability mask, fencing token, request, and attenuation."""
        if workspace_id is not None:
            norm_ws = (
                workspace_id
                if type(workspace_id) is uuid.UUID
                else _normalize_strict_uuid(workspace_id, "workspace_id")
            )
            if self.workspace_id != norm_ws:
                msg = "Witness workspace_id mismatch."
                raise WitnessBindingError(msg)
        if object_id is not None:
            norm_oid = (
                object_id
                if type(object_id) is uuid.UUID
                else _normalize_strict_uuid(object_id, "object_id")
            )
            if self.object_id != norm_oid:
                msg = "Witness object_id mismatch."
                raise WitnessBindingError(msg)
        raw_req_mask: object = required_mask
        if (
            isinstance(raw_req_mask, bool)
            or not isinstance(raw_req_mask, int)
            or not (0 <= raw_req_mask <= _MAX_CAPABILITY_MASK)
        ):
            msg = "required_mask must be an integer in [0, 255]."
            raise WitnessBindingError(msg)
        if (self.capability_mask & raw_req_mask) != raw_req_mask:
            msg = "Witness capability_mask lacks required capability bits."
            raise WitnessBindingError(msg)
        if expected_fencing_token is not None:
            raw_exp_ft: object = expected_fencing_token
            if isinstance(raw_exp_ft, bool) or not isinstance(raw_exp_ft, int) or raw_exp_ft < 0:
                msg = "expected_fencing_token must be a non-negative integer."
                raise WitnessBindingError(msg)
            if self.fencing_token is None or self.fencing_token != raw_exp_ft:
                msg = "Witness fencing_token mismatch."
                raise WitnessBindingError(msg)
        if request_id is not None and not _compare_str_digest(self.request_id, request_id):
            msg = "Witness request_id mismatch."
            raise WitnessBindingError(msg)
        if project_id is not None:
            norm_proj = (
                project_id
                if type(project_id) is uuid.UUID
                else _normalize_strict_uuid(project_id, "project_id")
            )
            if self.project_allowlist is not None and norm_proj not in self.project_allowlist:
                msg = "Witness project_allowlist excludes target project_id."
                raise WitnessBindingError(msg)
        if (
            tool_name is not None
            and self.allowed_tools is not None
            and tool_name not in self.allowed_tools
        ):
            msg = "Witness allowed_tools excludes requested tool."
            raise WitnessBindingError(msg)
        if expected_surface is not None and not _compare_str_digest(self.surface, expected_surface):
            msg = "Witness surface mismatch."
            raise WitnessBindingError(msg)

    def assert_bound(  # noqa: C901, PLR0913
        self,
        *,
        principal_id: uuid.UUID,
        workspace_id: uuid.UUID | None = None,
        object_id: uuid.UUID | None = None,
        required_mask: int = 0,
        expected_fencing_token: int | None = None,
        session: SupportsSessionInfo | None = None,
        request_id: str | None = None,
        now_mono_ns: int | None = None,
        agent_principal_id: uuid.UUID | None = None,
        require_agent_match: bool = True,
        expected_lemma_id: str | None = None,
        expected_spec_sha256: str | None = None,
        consume_nonce: bool = False,
        project_id: uuid.UUID | None = None,
        tool_name: str | None = None,
        expected_surface: str | None = None,
    ) -> None:
        """Assert witness integrity, freshness, replay state, identity, scope, mask, and epoch."""
        raw_consume: object = consume_nonce
        raw_req_agent: object = require_agent_match
        if not isinstance(raw_consume, bool) or not isinstance(raw_req_agent, bool):
            msg = "consume_nonce and require_agent_match must be booleans."
            raise WitnessBindingError(msg)
        self.verify_integrity()
        now = _resolve_now_mono_ns(now_mono_ns)
        if now < self.issued_at_mono_ns:
            msg = "Witness monotonic clock regression detected."
            raise WitnessBindingError(msg)
        if (now - self.issued_at_mono_ns) > self.ttl_ns:
            msg = "Witness TTL has expired."
            raise WitnessBindingError(msg)
        with _CONSUMED_NONCES_LOCK:
            already_consumed = self._nonce in _CONSUMED_WITNESS_NONCES
        if already_consumed:
            msg = "Witness has already been consumed (replay rejected)."
            raise WitnessBindingError(msg)
        norm_pid = (
            principal_id
            if type(principal_id) is uuid.UUID
            else _normalize_strict_uuid(principal_id, "principal_id")
        )
        if self.principal_id != norm_pid:
            msg = "Witness principal_id mismatch."
            raise WitnessBindingError(msg)
        norm_aid = (
            None
            if agent_principal_id is None
            else (
                agent_principal_id
                if type(agent_principal_id) is uuid.UUID
                else _normalize_strict_uuid(agent_principal_id, "agent_principal_id")
            )
        )
        if (raw_req_agent or norm_aid is not None) and self.agent_principal_id != norm_aid:
            msg = "Witness agent_principal_id mismatch."
            raise WitnessBindingError(msg)
        if expected_lemma_id is not None and not _compare_str_digest(
            self.lemma_id, expected_lemma_id
        ):
            msg = "Witness lemma_id mismatch."
            raise WitnessBindingError(msg)
        if expected_spec_sha256 is not None and not _compare_str_digest(
            self.spec_sha256, expected_spec_sha256
        ):
            msg = "Witness spec_sha256 mismatch."
            raise WitnessBindingError(msg)
        self._assert_scope_and_mask(
            workspace_id=workspace_id,
            object_id=object_id,
            required_mask=required_mask,
            expected_fencing_token=expected_fencing_token,
            request_id=request_id,
            project_id=project_id,
            tool_name=tool_name,
            expected_surface=expected_surface,
        )
        if session is not None:
            self._assert_session_epoch(session)
        if raw_consume:
            _consume_witness_nonce(
                self._nonce,
                now_ns=now,
                expires_ns=self.issued_at_mono_ns + self.ttl_ns,
            )


def _normalize_strict_uuid(val: object, field_name: str) -> uuid.UUID:
    """Validate and normalize a required UUID argument inside assert_bound."""
    if not isinstance(val, uuid.UUID):
        msg = f"{field_name} must be a uuid.UUID."
        raise WitnessBindingError(msg)
    return val if type(val) is uuid.UUID else uuid.UUID(bytes=val.bytes)


def _mint_witness(  # noqa: PLR0913
    *,
    lemma_id: str,
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID | None,
    object_id: uuid.UUID | None,
    capability_mask: int,
    request_id: str,
    fencing_token: int | None = None,
    rls_tx_epoch: int | str | None = None,
    ttl_ns: int = DEFAULT_WITNESS_TTL_NS,
    issued_at_mono_ns: int | None = None,
    spec_sha256: str | None = None,
    agent_principal_id: uuid.UUID | None = None,
    delegation_depth: int | None = None,
    surface: WitnessSurface | None = None,
    project_allowlist: frozenset[uuid.UUID] | None = None,
    allowed_tools: frozenset[str] | None = None,
    remaining_calls: int | None = None,
    token_fingerprint_12: str | None = None,
) -> LemmaWitness[Any]:
    """Package-internal witness mint helper passing the unexposed _MINT_CAPABILITY sentinel."""
    raw_lid: object = lemma_id
    if not isinstance(raw_lid, str):
        msg = "lemma_id must be a string."
        raise WitnessForgeryError(msg)
    canonical_spec = _expected_spec_sha256_for_lemma_id(raw_lid)
    if canonical_spec is None:
        msg = f"Cannot mint witness for unknown lemma_id {raw_lid!r}."
        raise WitnessForgeryError(msg)
    if spec_sha256 is not None and not _compare_str_digest(spec_sha256, canonical_spec):
        msg = f"spec_sha256 does not match canonical catalog digest for {raw_lid!r}."
        raise WitnessForgeryError(msg)
    issued = time.monotonic_ns() if issued_at_mono_ns is None else issued_at_mono_ns
    raw_mask: object = capability_mask
    coerced_mask: Any = (
        int(raw_mask) if isinstance(raw_mask, int) and not isinstance(raw_mask, bool) else raw_mask
    )
    return LemmaWitness(
        lemma_id=raw_lid,
        spec_sha256=canonical_spec,
        principal_id=principal_id,
        workspace_id=workspace_id,
        object_id=object_id,
        capability_mask=coerced_mask,
        fencing_token=fencing_token,
        rls_tx_epoch=rls_tx_epoch,
        request_id=request_id,
        issued_at_mono_ns=issued,
        ttl_ns=ttl_ns,
        agent_principal_id=agent_principal_id,
        delegation_depth=delegation_depth,
        surface=surface,
        project_allowlist=project_allowlist,
        allowed_tools=allowed_tools,
        remaining_calls=remaining_calls,
        token_fingerprint_12=token_fingerprint_12,
        mint_guard=_MINT_CAPABILITY,
    )


def _resolve_non_promoting_value(left: Any, right: Any, field_name: str) -> Any:  # noqa: ANN401
    """Meet two optional bindings: reject non-None conflicts and never promote None to concrete."""
    if left is not None and right is not None:
        if type(left) is not type(right) or left != right:
            msg = f"Cannot combine witnesses with conflicting {field_name}."
            raise WitnessBindingError(msg)
        return left
    return None


def _intersect_optional_sets[T](
    left: frozenset[T] | None,
    right: frozenset[T] | None,
) -> frozenset[T] | None:
    """Intersect two optional allowlists where None denotes no allowlist constraint."""
    if left is None:
        return right
    if right is None:
        return left
    return left & right


def _combine_attenuation_fields(
    w1: LemmaWitness[Any],
    w2: LemmaWitness[Any],
) -> tuple[
    int | None,
    WitnessSurface | None,
    frozenset[uuid.UUID] | None,
    frozenset[str] | None,
    int | None,
    str | None,
]:
    """Narrow attenuation metadata monotonically across two combined witnesses."""
    if (
        w1.surface is not None
        and w2.surface is not None
        and not _compare_str_digest(w1.surface, w2.surface)
    ):
        msg = "Cannot combine witnesses with conflicting surface."
        raise WitnessBindingError(msg)
    surface: WitnessSurface | None = w1.surface if w1.surface is not None else w2.surface

    if (
        w1.token_fingerprint_12 is not None
        and w2.token_fingerprint_12 is not None
        and not _compare_str_digest(w1.token_fingerprint_12, w2.token_fingerprint_12)
    ):
        msg = "Cannot combine witnesses with conflicting token_fingerprint_12."
        raise WitnessBindingError(msg)
    fp12 = (
        w1.token_fingerprint_12 if w1.token_fingerprint_12 is not None else w2.token_fingerprint_12
    )

    if w1.delegation_depth is None:
        depth = w2.delegation_depth
    elif w2.delegation_depth is None:
        depth = w1.delegation_depth
    else:
        depth = max(w1.delegation_depth, w2.delegation_depth)

    if w1.remaining_calls is None:
        rem_calls = w2.remaining_calls
    elif w2.remaining_calls is None:
        rem_calls = w1.remaining_calls
    else:
        rem_calls = min(w1.remaining_calls, w2.remaining_calls)

    proj_allow = _intersect_optional_sets(w1.project_allowlist, w2.project_allowlist)
    tools_allow = _intersect_optional_sets(w1.allowed_tools, w2.allowed_tools)
    return depth, surface, proj_allow, tools_allow, rem_calls, fp12


def combine_witnesses[L1: ProofTag, L2: ProofTag](
    w1: LemmaWitness[L1],
    w2: LemmaWitness[L2],
    *,
    now_mono_ns: int | None = None,
) -> LemmaWitness[Conj[L1, L2]]:
    """Combine two compatible live witnesses into a Conj[L1, L2] witness without widening."""
    now = _resolve_now_mono_ns(now_mono_ns)
    w1.assert_bound(
        principal_id=w1.principal_id,
        agent_principal_id=w1.agent_principal_id,
        now_mono_ns=now,
    )
    w2.assert_bound(
        principal_id=w2.principal_id,
        agent_principal_id=w2.agent_principal_id,
        now_mono_ns=now,
    )

    exp_spec_1 = _expected_spec_sha256_for_lemma_id(w1.lemma_id)
    exp_spec_2 = _expected_spec_sha256_for_lemma_id(w2.lemma_id)
    if (
        exp_spec_1 is None
        or not _compare_str_digest(w1.spec_sha256, exp_spec_1)
        or exp_spec_2 is None
        or not _compare_str_digest(w2.spec_sha256, exp_spec_2)
    ):
        msg = "Cannot combine witnesses with non-canonical or stale catalog spec_sha256."
        raise WitnessBindingError(msg)

    if w1.principal_id != w2.principal_id:
        msg = "Cannot combine witnesses with conflicting principal_id."
        raise WitnessBindingError(msg)
    if w1.agent_principal_id != w2.agent_principal_id:
        msg = "Cannot combine witnesses with conflicting agent_principal_id."
        raise WitnessBindingError(msg)
    if not _compare_str_digest(w1.request_id, w2.request_id):
        msg = "Cannot combine witnesses with conflicting request_id."
        raise WitnessBindingError(msg)

    workspace_id = _resolve_non_promoting_value(w1.workspace_id, w2.workspace_id, "workspace_id")
    object_id = _resolve_non_promoting_value(w1.object_id, w2.object_id, "object_id")
    rls_tx_epoch = _resolve_non_promoting_value(w1.rls_tx_epoch, w2.rls_tx_epoch, "rls_tx_epoch")
    fencing_token = _resolve_non_promoting_value(
        w1.fencing_token, w2.fencing_token, "fencing_token"
    )
    depth, surface, proj_allow, tools_allow, rem_calls, fp12 = _combine_attenuation_fields(w1, w2)

    combined_issued = max(w1.issued_at_mono_ns, w2.issued_at_mono_ns)
    combined_exp = min(w1.issued_at_mono_ns + w1.ttl_ns, w2.issued_at_mono_ns + w2.ttl_ns)
    if combined_exp <= combined_issued or now > combined_exp:
        msg = "Cannot combine witnesses whose overlapping validity window has expired."
        raise WitnessBindingError(msg)
    combined_ttl = min(MAX_WITNESS_TTL_NS, combined_exp - combined_issued)

    if w1.object_id is not None and w1.object_id == w2.object_id:
        capability_mask = (w1.capability_mask | w2.capability_mask) & _MAX_CAPABILITY_MASK
    else:
        capability_mask = (w1.capability_mask & w2.capability_mask) & _MAX_CAPABILITY_MASK

    conj_spec = length_prefixed_sha256(
        b"CONJ",
        w1.spec_sha256.encode("ascii"),
        w2.spec_sha256.encode("ascii"),
    )
    return _mint_witness(
        lemma_id=f"CONJ({w1.lemma_id},{w2.lemma_id})",
        spec_sha256=conj_spec,
        principal_id=w1.principal_id,
        agent_principal_id=w1.agent_principal_id,
        workspace_id=workspace_id,
        object_id=object_id,
        capability_mask=capability_mask,
        fencing_token=fencing_token,
        rls_tx_epoch=rls_tx_epoch,
        request_id=w1.request_id,
        issued_at_mono_ns=combined_issued,
        ttl_ns=combined_ttl,
        delegation_depth=depth,
        surface=surface,
        project_allowlist=proj_allow,
        allowed_tools=tools_allow,
        remaining_calls=rem_calls,
        token_fingerprint_12=fp12,
    )
