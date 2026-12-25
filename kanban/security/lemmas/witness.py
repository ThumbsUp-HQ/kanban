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
import secrets
import time
import uuid  # Required at runtime for dataclass field validation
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

# Module-private forging capability and process integrity key.
# Neither object is ever stored on or referenced by any LemmaWitness instance.
_MINT_CAPABILITY: Final[object] = object()
_UNSET_GUARD: Final[object] = object()
_PROCESS_WITNESS_KEY: Final[bytes] = secrets.token_bytes(32)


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


def _encode_optional_uuid(value: uuid.UUID | None) -> bytes:
    return b"" if value is None else value.bytes


def _encode_optional_int(value: int | None) -> bytes:
    return b"N" if value is None else f"I:{value}".encode("ascii")


def _encode_optional_epoch(value: int | str | None) -> bytes:
    if value is None:
        return b"N"
    if isinstance(value, int) and not isinstance(value, bool):
        return f"I:{value}".encode("ascii")
    return f"S:{value}".encode()


def _normalize_uuid(val: uuid.UUID | None) -> uuid.UUID | None:
    """Coerce UUID subclasses (e.g. asyncpg pgproto.UUID) to exact stdlib uuid.UUID."""
    if val is None or type(val) is uuid.UUID:
        return val
    return uuid.UUID(bytes=val.bytes)


def _compute_witness_seal(  # noqa: PLR0913
    *,
    lemma_id: str,
    spec_sha256: str,
    principal_id: uuid.UUID,
    agent_principal_id: uuid.UUID | None,
    workspace_id: uuid.UUID | None,
    object_id: uuid.UUID | None,
    capability_mask: int,
    fencing_token: int | None,
    rls_tx_epoch: int | str | None,
    request_id: str,
    issued_at_mono_ns: int,
    ttl_ns: int,
) -> bytes:
    """Compute ephemeral process-keyed BLAKE2b seal over all bound witness fields."""
    payload = length_prefixed_bytes(
        b"KB_WITNESS_V1",
        lemma_id.encode(),
        spec_sha256.encode(),
        principal_id.bytes,
        _encode_optional_uuid(agent_principal_id),
        _encode_optional_uuid(workspace_id),
        _encode_optional_uuid(object_id),
        f"{capability_mask}".encode("ascii"),
        _encode_optional_int(fencing_token),
        _encode_optional_epoch(rls_tx_epoch),
        request_id.encode(),
        f"{issued_at_mono_ns}".encode("ascii"),
        f"{ttl_ns}".encode("ascii"),
    )
    return hashlib.blake2b(payload, key=_PROCESS_WITNESS_KEY, digest_size=32).digest()


def _resolve_now_mono_ns(now_mono_ns: int | None) -> int:
    if now_mono_ns is None:
        return time.monotonic_ns()
    if isinstance(now_mono_ns, bool) or not isinstance(now_mono_ns, int):
        msg = "now_mono_ns must be an integer nanosecond timestamp."
        raise WitnessBindingError(msg)
    return now_mono_ns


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
    mint_guard: InitVar[object] = _UNSET_GUARD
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
        if isinstance(self.ttl_ns, bool) or not (0 < self.ttl_ns <= MAX_WITNESS_TTL_NS):
            msg = f"Witness ttl_ns must be in (0, {MAX_WITNESS_TTL_NS}]."
            raise WitnessForgeryError(msg)
        if isinstance(self.capability_mask, bool) or not (
            0 <= self.capability_mask <= _MAX_CAPABILITY_MASK
        ):
            msg = "Witness capability_mask must be an integer in [0, 255]."
            raise WitnessForgeryError(msg)
        if isinstance(self.issued_at_mono_ns, bool) or not isinstance(self.issued_at_mono_ns, int):
            msg = "Witness issued_at_mono_ns must be an integer."
            raise WitnessForgeryError(msg)
        raw_epoch: object = self.rls_tx_epoch
        if raw_epoch is not None and (
            isinstance(raw_epoch, bool) or not isinstance(raw_epoch, (int, str))
        ):
            msg = "Witness rls_tx_epoch must be an integer, string, or None."
            raise WitnessForgeryError(msg)
        raw_fencing: object = self.fencing_token
        if raw_fencing is not None and (
            isinstance(raw_fencing, bool) or not isinstance(raw_fencing, int) or raw_fencing < 0
        ):
            msg = "Witness fencing_token must be a non-negative integer or None."
            raise WitnessForgeryError(msg)
        object.__setattr__(self, "principal_id", _normalize_uuid(self.principal_id))
        object.__setattr__(self, "agent_principal_id", _normalize_uuid(self.agent_principal_id))
        object.__setattr__(self, "workspace_id", _normalize_uuid(self.workspace_id))
        object.__setattr__(self, "object_id", _normalize_uuid(self.object_id))
        seal = _compute_witness_seal(
            lemma_id=self.lemma_id,
            spec_sha256=self.spec_sha256,
            principal_id=self.principal_id,
            agent_principal_id=self.agent_principal_id,
            workspace_id=self.workspace_id,
            object_id=self.object_id,
            capability_mask=self.capability_mask,
            fencing_token=self.fencing_token,
            rls_tx_epoch=self.rls_tx_epoch,
            request_id=self.request_id,
            issued_at_mono_ns=self.issued_at_mono_ns,
            ttl_ns=self.ttl_ns,
        )
        object.__setattr__(self, "_seal", seal)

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
            expected = _compute_witness_seal(
                lemma_id=self.lemma_id,
                spec_sha256=self.spec_sha256,
                principal_id=self.principal_id,
                agent_principal_id=self.agent_principal_id,
                workspace_id=self.workspace_id,
                object_id=self.object_id,
                capability_mask=self.capability_mask,
                fencing_token=self.fencing_token,
                rls_tx_epoch=self.rls_tx_epoch,
                request_id=self.request_id,
                issued_at_mono_ns=self.issued_at_mono_ns,
                ttl_ns=self.ttl_ns,
            )
            seal: object = self._seal
        except (AttributeError, TypeError) as exc:
            msg = "Uninitialized or tampered LemmaWitness detected."
            raise WitnessForgeryError(msg) from exc
        if not isinstance(seal, bytes) or not hmac.compare_digest(seal, expected):
            msg = "LemmaWitness integrity seal verification failed."
            raise WitnessForgeryError(msg)

    def _assert_session_epoch(self, session: SupportsSessionInfo) -> None:
        """Verify live transaction rls_tx_epoch matches witness binding."""
        if self.rls_tx_epoch is None:
            msg = "Witness is not bound to an rls_tx_epoch."
            raise WitnessBindingError(msg)
        in_tx_fn = getattr(session, "in_transaction", None)
        if callable(in_tx_fn) and not in_tx_fn():
            msg = "Session has no active transaction for witness rls_tx_epoch verification."
            raise WitnessBindingError(msg)
        live_epoch = session.info.get("rls_tx_epoch")
        if isinstance(live_epoch, bool) or live_epoch is None:
            msg = "Session is missing active rls_tx_epoch binding."
            raise WitnessBindingError(msg)
        if type(live_epoch) is not type(self.rls_tx_epoch) or live_epoch != self.rls_tx_epoch:
            msg = "Witness rls_tx_epoch does not match active transaction epoch."
            raise WitnessBindingError(msg)

    def _assert_scope_and_mask(
        self,
        *,
        workspace_id: uuid.UUID | None,
        object_id: uuid.UUID | None,
        required_mask: int,
        expected_fencing_token: int | None,
        request_id: str | None,
    ) -> None:
        """Verify workspace, object, capability mask, fencing token, and request bindings."""
        if workspace_id is not None and self.workspace_id != workspace_id:
            msg = "Witness workspace_id mismatch."
            raise WitnessBindingError(msg)
        if object_id is not None and self.object_id != object_id:
            msg = "Witness object_id mismatch."
            raise WitnessBindingError(msg)
        if isinstance(required_mask, bool) or not (0 <= required_mask <= _MAX_CAPABILITY_MASK):
            msg = "required_mask must be an integer in [0, 255]."
            raise WitnessBindingError(msg)
        if (self.capability_mask & required_mask) != required_mask:
            msg = "Witness capability_mask lacks required capability bits."
            raise WitnessBindingError(msg)
        if expected_fencing_token is not None and (
            self.fencing_token is None or self.fencing_token != expected_fencing_token
        ):
            msg = "Witness fencing_token mismatch."
            raise WitnessBindingError(msg)
        if request_id is not None and not hmac.compare_digest(self.request_id, request_id):
            msg = "Witness request_id mismatch."
            raise WitnessBindingError(msg)

    def assert_bound(  # noqa: PLR0913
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
        require_agent_match: bool = False,
    ) -> None:
        """Assert witness integrity, freshness, identity, scope, mask, fencing, and epoch.

        Note: agent_principal_id matching is opt-in; pass agent_principal_id=... or
        require_agent_match=True for strict OBO-agent pinning.
        """
        self.verify_integrity()
        now = _resolve_now_mono_ns(now_mono_ns)
        if now < self.issued_at_mono_ns:
            msg = "Witness monotonic clock regression detected."
            raise WitnessBindingError(msg)
        if (now - self.issued_at_mono_ns) > self.ttl_ns:
            msg = "Witness TTL has expired."
            raise WitnessBindingError(msg)
        if self.principal_id != principal_id:
            msg = "Witness principal_id mismatch."
            raise WitnessBindingError(msg)
        if (require_agent_match or agent_principal_id is not None) and (
            self.agent_principal_id != agent_principal_id
        ):
            msg = "Witness agent_principal_id mismatch."
            raise WitnessBindingError(msg)
        self._assert_scope_and_mask(
            workspace_id=workspace_id,
            object_id=object_id,
            required_mask=required_mask,
            expected_fencing_token=expected_fencing_token,
            request_id=request_id,
        )
        if session is not None:
            self._assert_session_epoch(session)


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
) -> LemmaWitness[Any]:
    """Package-internal witness mint helper passing the unexposed _MINT_CAPABILITY sentinel."""
    resolved_spec = (
        spec_sha256 if spec_sha256 is not None else _canonical_spec_hashes().get(lemma_id, "")
    )
    if not resolved_spec:
        msg = f"Cannot mint witness for unknown lemma_id {lemma_id!r} without spec_sha256."
        raise WitnessForgeryError(msg)
    issued = time.monotonic_ns() if issued_at_mono_ns is None else issued_at_mono_ns
    return LemmaWitness(
        lemma_id=lemma_id,
        spec_sha256=resolved_spec,
        principal_id=principal_id,
        workspace_id=workspace_id,
        object_id=object_id,
        capability_mask=int(capability_mask),
        fencing_token=fencing_token,
        rls_tx_epoch=rls_tx_epoch,
        request_id=request_id,
        issued_at_mono_ns=issued,
        ttl_ns=ttl_ns,
        agent_principal_id=agent_principal_id,
        mint_guard=_MINT_CAPABILITY,
    )


def _resolve_compatible_value(left: Any, right: Any, field_name: str) -> Any:  # noqa: ANN401
    """Narrow two optional values, rejecting non-None conflicts."""
    if left is not None and right is not None and (type(left) is not type(right) or left != right):
        msg = f"Cannot combine witnesses with conflicting {field_name}."
        raise WitnessBindingError(msg)
    return left if left is not None else right


def combine_witnesses[L1: ProofTag, L2: ProofTag](
    w1: LemmaWitness[L1],
    w2: LemmaWitness[L2],
    *,
    now_mono_ns: int | None = None,
) -> LemmaWitness[Conj[L1, L2]]:
    """Combine two compatible live witnesses into a Conj[L1, L2] witness without widening."""
    now = _resolve_now_mono_ns(now_mono_ns)
    w1.assert_bound(principal_id=w1.principal_id, now_mono_ns=now)
    w2.assert_bound(principal_id=w2.principal_id, now_mono_ns=now)

    if w1.principal_id != w2.principal_id:
        msg = "Cannot combine witnesses with conflicting principal_id."
        raise WitnessBindingError(msg)
    if w1.agent_principal_id != w2.agent_principal_id:
        msg = "Cannot combine witnesses with conflicting agent_principal_id."
        raise WitnessBindingError(msg)
    if not hmac.compare_digest(w1.request_id, w2.request_id):
        msg = "Cannot combine witnesses with conflicting request_id."
        raise WitnessBindingError(msg)

    workspace_id = _resolve_compatible_value(w1.workspace_id, w2.workspace_id, "workspace_id")
    object_id = _resolve_compatible_value(w1.object_id, w2.object_id, "object_id")
    rls_tx_epoch = _resolve_compatible_value(w1.rls_tx_epoch, w2.rls_tx_epoch, "rls_tx_epoch")
    fencing_token = _resolve_compatible_value(w1.fencing_token, w2.fencing_token, "fencing_token")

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
    )
