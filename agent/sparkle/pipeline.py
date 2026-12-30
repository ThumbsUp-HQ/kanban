# Copyright 2026 Kanban Platform Contributors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Sparkle FIM completion pipeline: scrub-first, 18ms retrieval, bounded FIM streaming."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from agent.providers.base import CompletionRequest
from agent.providers.errors import (
    AllProvidersUnavailable,
    ProviderHTTPError,
    ProviderTimeout,
    ProviderUnavailable,
)
from agent.providers.router import ProviderRouter, RouteCandidate
from agent.sparkle.output_filter import filter_completion
from agent.sparkle.retrieval import RetrievalStatus, retrieve_context
from kanban.security.scrubber import outbound_secret_scrubber

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Sequence

    from agent.embeddings.base import Embedder
    from database.session import RLSContext
    from kanban.api.deps import PrincipalContext

__all__ = [
    "DEFAULT_CLOUD_TIMEOUT_MS",
    "DEFAULT_FIXTURE_PIPELINE_TIMEOUT_SECONDS",
    "DEFAULT_FIXTURE_TIMEOUT_MS",
    "DEFAULT_OLLAMA_TIMEOUT_MS",
    "SparkleRequest",
    "SparkleResult",
    "SparkleStatus",
    "resolve_sparkle_timeouts",
    "run_sparkle_pipeline",
]

_logger = logging.getLogger(__name__)

SparkleStatus = Literal["ok", "empty", "timeout", "secret_scrubbed", "unavailable", "budget"]

_MAX_PREFIX_CHARS: Final[int] = 1500
_MAX_SUFFIX_CHARS: Final[int] = 500
_MAX_EMBED_CHARS: Final[int] = 512
_MAX_OUTPUT_TOKENS: Final[int] = 48
_MAX_CHAR_CAP: Final[int] = 400
DEFAULT_CLOUD_TIMEOUT_MS: Final[int] = 1500
DEFAULT_OLLAMA_TIMEOUT_MS: Final[int] = 3000
DEFAULT_FIXTURE_TIMEOUT_MS: Final[int] = 115
DEFAULT_FIXTURE_PIPELINE_TIMEOUT_SECONDS: Final[float] = 0.130
_MIN_CONFIGURED_TIMEOUT_MS: Final[int] = 50
_MAX_CONFIGURED_TIMEOUT_MS: Final[int] = 60_000
_FAST_TIMEOUT_THRESHOLD_MS: Final[int] = 250
_FAST_TAIL_MARGIN_S: Final[float] = 0.015
_DEFAULT_TAIL_MARGIN_S: Final[float] = 0.25
_DEFAULT_TEMPERATURE: Final[float] = 0.15
_AAL_LEVEL_MFA: Final[int] = 2


def _parse_env_timeout_ms(env_var: str, default: int) -> int:
    raw = os.environ.get(env_var)
    if raw is None or not raw.strip():
        return default
    try:
        parsed = int(raw.strip())
    except ValueError:
        _logger.warning("Ignoring non-integer %s=%r; using default %dms", env_var, raw, default)
        return default
    if not (_MIN_CONFIGURED_TIMEOUT_MS <= parsed <= _MAX_CONFIGURED_TIMEOUT_MS):
        _logger.warning(
            "Ignoring out-of-range %s=%d (must be %d..%d); using default %dms",
            env_var,
            parsed,
            _MIN_CONFIGURED_TIMEOUT_MS,
            _MAX_CONFIGURED_TIMEOUT_MS,
            default,
        )
        return default
    return parsed


def _classify_router_provider_kind(router: Any) -> Literal["fixture", "ollama", "cloud"]:  # noqa: ANN401
    candidates = getattr(router, "_candidates", ())
    label = str(getattr(router, "residency_tier", "") or "").lower()
    if candidates:
        primary = min(candidates, key=lambda c: getattr(c, "priority", 0))
        prov = getattr(primary, "provider", None)
        kind_attr = getattr(prov, "kind", None) if prov is not None else None
        if isinstance(kind_attr, str) and kind_attr.strip():
            label = kind_attr.strip().lower()
        else:
            prov_name = type(prov).__name__.lower() if prov is not None else ""
            cand_tier = str(getattr(primary, "residency_tier", "") or "").lower()
            label = f"{prov_name} {cand_tier}"

    if "ollama" in label or "local" in label:
        return "ollama"
    if "fixture" in label:
        return "fixture"
    return "cloud"


def resolve_sparkle_timeouts(
    router: Any,  # noqa: ANN401
    *,
    ttft_deadline_ms: int | None = None,
    pipeline_timeout_s: float | None = None,
) -> tuple[int, float]:
    """Resolve provider-aware (ttft_deadline_ms, pipeline_timeout_s) for Sparkle.

    Defaults:
    - Cloud providers (OpenAI, Gemini, unknown): 1,500ms TTFT / 1.75s pipeline
    - Local Ollama: 3,000ms TTFT / 3.25s pipeline
    - Deterministic fixture providers: 115ms TTFT / 0.130s pipeline
    Explicit ttft_deadline_ms and pipeline_timeout_s arguments override defaults.
    """
    provider_kind = _classify_router_provider_kind(router)
    if provider_kind == "fixture":
        default_ttft_ms = DEFAULT_FIXTURE_TIMEOUT_MS
        default_pipeline_s = DEFAULT_FIXTURE_PIPELINE_TIMEOUT_SECONDS
    elif provider_kind == "ollama":
        default_ttft_ms = _parse_env_timeout_ms(
            "KANBAN_SPARKLE_OLLAMA_TIMEOUT_MS", DEFAULT_OLLAMA_TIMEOUT_MS
        )
        default_pipeline_s = round(default_ttft_ms / 1000.0 + _DEFAULT_TAIL_MARGIN_S, 3)
    else:
        default_ttft_ms = _parse_env_timeout_ms(
            "KANBAN_SPARKLE_CLOUD_TIMEOUT_MS", DEFAULT_CLOUD_TIMEOUT_MS
        )
        default_pipeline_s = round(default_ttft_ms / 1000.0 + _DEFAULT_TAIL_MARGIN_S, 3)

    resolved_ttft_ms = ttft_deadline_ms if ttft_deadline_ms is not None else default_ttft_ms
    if pipeline_timeout_s is not None:
        resolved_pipeline_s = pipeline_timeout_s
    elif ttft_deadline_ms is not None:
        tail_margin = (
            _FAST_TAIL_MARGIN_S
            if ttft_deadline_ms <= _FAST_TIMEOUT_THRESHOLD_MS
            else _DEFAULT_TAIL_MARGIN_S
        )
        resolved_pipeline_s = round(ttft_deadline_ms / 1000.0 + tail_margin, 3)
    else:
        resolved_pipeline_s = default_pipeline_s

    return resolved_ttft_ms, resolved_pipeline_s


def _resolve_sparkle_model(router: Any) -> str:  # noqa: ANN401
    """Resolve the target model name from primary candidate settings or router tier."""
    candidates = getattr(router, "_candidates", ())
    if candidates:
        primary = min(candidates, key=lambda c: getattr(c, "priority", 0))
        prov = getattr(primary, "provider", None)
        settings = getattr(prov, "_settings", None)
        allowlist = getattr(settings, "model_allowlist", None)
        if (
            isinstance(allowlist, (tuple, list))
            and len(allowlist) > 0
            and isinstance(allowlist[0], str)
            and allowlist[0].strip()
        ):
            return allowlist[0].strip()
    return str(getattr(router, "residency_tier", "default"))


def _build_request_router(
    router: Any,  # noqa: ANN401
    workspace_id: UUID | None,
    provider_config_id: UUID | None = None,
    *,
    air_gap_mode: bool | None = None,
) -> Any:  # noqa: ANN401
    """Return a request-scoped ProviderRouter copy so shared routers are never mutated."""
    if not isinstance(router, ProviderRouter):
        return router

    copied_candidates = list(getattr(router, "_candidates", ()))
    if (
        provider_config_id is not None
        and copied_candidates
        and copied_candidates[0].provider_config_id != provider_config_id
    ):
        c0 = copied_candidates[0]
        copied_candidates[0] = RouteCandidate(
            provider_config_id=provider_config_id,
            provider=c0.provider,
            residency_tier=c0.residency_tier,
            priority=c0.priority,
        )

    target_ws_id = workspace_id if workspace_id is not None else router.workspace_id
    effective_air_gap = (
        True
        if router.air_gap_mode is True or air_gap_mode is True
        else (air_gap_mode if air_gap_mode is not None else router.air_gap_mode)
    )
    return ProviderRouter(
        workspace_id=target_ws_id,
        candidates=copied_candidates,
        air_gap_mode=effective_air_gap,
        required_residency_tier=router.required_residency_tier,
        breakers=router._breakers,  # noqa: SLF001
        clock=router._clock,  # noqa: SLF001
    )


def _to_budget_rls_context(principal_ctx: PrincipalContext | RLSContext) -> RLSContext:
    """Build a scoped writable RLSContext preserving all credential and OBO attributes."""
    from database.session import RLSContext as _RLSContext  # noqa: PLC0415

    if isinstance(principal_ctx, _RLSContext):
        if not principal_ctx.read_only:
            return principal_ctx
        ws_allow = (
            frozenset()
            if getattr(principal_ctx, "_deny_all_workspaces", False)
            else principal_ctx.credential_workspaces
        )
        proj_allow = (
            frozenset()
            if getattr(principal_ctx, "_deny_all_projects", False)
            else principal_ctx.credential_projects
        )
        return _RLSContext(
            principal_id=principal_ctx.principal_id,
            workspace_id=principal_ctx.workspace_id,
            token_scopes=principal_ctx.token_scopes,
            aal_level=principal_ctx.aal_level,
            user_access_hash=principal_ctx.user_access_hash,
            agent_principal_id=principal_ctx.agent_principal_id,
            ephemeral_project_id=principal_ctx.ephemeral_project_id,
            read_only=False,
            credential_workspaces=ws_allow,
            credential_projects=proj_allow,
            credential_capability_mask=principal_ctx.credential_capability_mask,
            credential_boundary=principal_ctx.credential_boundary,
        )

    user_access_hash = getattr(principal_ctx, "user_access_hash", None)
    scopes = tuple(getattr(principal_ctx, "token_scopes", ()))
    boundary = getattr(principal_ctx, "credential_boundary", None)
    scoped_proj = getattr(principal_ctx, "scoped_project_id", None)
    cred_projects: tuple[UUID, ...] = ()
    if boundary is None and scoped_proj is not None:
        cred_projects = (scoped_proj,)

    raw_aal = getattr(principal_ctx, "aal_level", 1)
    aal_level: Literal[1, 2] = 2 if raw_aal == _AAL_LEVEL_MFA else 1
    return _RLSContext(
        principal_id=principal_ctx.principal_id,
        workspace_id=principal_ctx.workspace_id,
        token_scopes=scopes,
        aal_level=aal_level,
        user_access_hash=user_access_hash,
        agent_principal_id=getattr(principal_ctx, "agent_principal_id", None),
        ephemeral_project_id=getattr(principal_ctx, "ephemeral_project_id", None),
        read_only=False,
        credential_projects=cred_projects,
        credential_boundary=boundary,
    )


class _SessionFactoryAdapter:
    """Adapt sessionmaker or callable factories to RLSSessionFactory.session(ctx)."""

    def __init__(self, raw_factory: Any) -> None:  # noqa: ANN401
        self._raw = raw_factory

    @contextlib.asynccontextmanager
    async def session(self, rls_ctx: RLSContext) -> AsyncIterator[Any]:
        sessionmaker_method = getattr(self._raw, "sessionmaker", None)
        cm = sessionmaker_method() if callable(sessionmaker_method) else self._raw()
        async with cm as sess:
            in_tx = hasattr(sess, "in_transaction") and sess.in_transaction()
            trans_cm = (
                contextlib.nullcontext() if in_tx or not hasattr(sess, "begin") else sess.begin()
            )
            async with trans_cm:
                if (
                    hasattr(sess, "info")
                    and hasattr(sess, "in_transaction")
                    and not sess.info.get("rls_bound", False)
                ):
                    from database.rls.context import bind_rls_context  # noqa: PLC0415

                    await bind_rls_context(sess, rls_ctx)
                yield sess


def _adapt_budget_session_factory(session_factory: Any) -> Any:  # noqa: ANN401
    """Ensure BudgetEnforcer receives a factory exposing callable .session(ctx)."""
    if callable(getattr(session_factory, "session", None)):
        return session_factory
    if callable(getattr(session_factory, "sessionmaker", None)) or callable(session_factory):
        return _SessionFactoryAdapter(session_factory)
    return session_factory


def _open_pipeline_session(session_factory: Any, rls_ctx: RLSContext) -> Any:  # noqa: ANN401
    """Open an async session context manager from supported factory flavors."""
    session_method = getattr(session_factory, "session", None)
    if callable(session_method):
        return session_method(rls_ctx)
    sessionmaker_method = getattr(session_factory, "sessionmaker", None)
    if callable(sessionmaker_method):
        return sessionmaker_method()
    if callable(session_factory):
        return session_factory()
    return session_factory


async def _resolve_active_provider_config_id(
    session: Any,  # noqa: ANN401
    workspace_id: UUID,
    candidates: Sequence[RouteCandidate],
) -> UUID | None:
    """Resolve active workspace provider_config_id without mutating shared router state."""
    candidate_cfg_id = candidates[0].provider_config_id if candidates else None
    provider_config_id: UUID | None = None

    if candidate_cfg_id is not None:
        stmt_check = text(
            "SELECT id FROM ai_provider_configs "
            "WHERE workspace_id = :ws_id AND id = :cfg_id "
            "  AND is_enabled = true LIMIT 1"
        )
        res_check = await session.execute(
            stmt_check,
            {"ws_id": workspace_id, "cfg_id": candidate_cfg_id},
        )
        provider_config_id = res_check.scalar_one_or_none()

    if provider_config_id is None and candidates:
        prov = getattr(candidates[0], "provider", None)
        prov_type = type(prov).__name__.lower() if prov else ""
        kind = None
        if "ollama" in prov_type:
            kind = "ollama"
        elif "openai" in prov_type:
            kind = "openai"
        elif "gemini" in prov_type:
            kind = "gemini"

        if kind is not None:
            stmt_kind = text(
                "SELECT id FROM ai_provider_configs "
                "WHERE workspace_id = :ws_id AND provider_kind = :kind "
                "  AND is_enabled = true "
                "ORDER BY priority ASC, created_at ASC LIMIT 1"
            )
            res_kind = await session.execute(
                stmt_kind,
                {"ws_id": workspace_id, "kind": kind},
            )
            provider_config_id = res_kind.scalar_one_or_none()

    if provider_config_id is None:
        stmt_active = text(
            "SELECT id FROM ai_provider_configs "
            "WHERE workspace_id = :ws_id AND is_enabled = true "
            "ORDER BY priority ASC, created_at ASC LIMIT 1"
        )
        res_active = await session.execute(
            stmt_active,
            {"ws_id": workspace_id},
        )
        provider_config_id = res_active.scalar_one_or_none()

    if provider_config_id is None:
        provider_config_id = candidate_cfg_id

    return provider_config_id


class SparkleRequest(BaseModel):
    """Inbound request contract for Sparkle FIM suggestion."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    project_id: UUID | str | None = None
    object_id: UUID | None = None
    surface: Literal["summary", "description", "comment", "sticky", "doc"]
    prefix: str = Field(..., max_length=6000)
    suffix: str = Field(default="", max_length=2000)
    client_request_id: UUID


@dataclass(frozen=True, slots=True)
class SparkleResult:
    """Outcome and telemetry of a Sparkle FIM execution."""

    status: SparkleStatus
    text: str = ""
    ttft_ms: float = 0.0
    total_ms: float = 0.0
    tokens: int = 0
    retrieval_status: RetrievalStatus = "empty"
    route_trace: list[dict[str, Any]] = field(default_factory=list)


async def run_sparkle_pipeline(  # noqa: C901, PLR0911, PLR0912, PLR0913, PLR0915  # End-to-end pipeline orchestrator
    req: SparkleRequest,
    *,
    principal_ctx: PrincipalContext | RLSContext,
    router: ProviderRouter,
    embedder: Embedder | None = None,
    session_factory: Any = None,  # noqa: ANN401
    clock: Callable[[], float] = time.monotonic,
    ttft_deadline_ms: int | None = None,
    pipeline_timeout_s: float | None = None,
) -> SparkleResult:
    """Execute the end-to-end Sparkle completion pipeline in strict order.

    Order of Operations:
    1. Run outbound_secret_scrubber on full unsliced prefix and suffix BEFORE
       truncation so secrets straddling slice boundaries cannot bypass redaction.
       If ANY credential or token is detected, return status='secret_scrubbed'
       immediately with ZERO embedder, DB, or provider calls.
    2. Truncate scrubbed prefix/suffix to last 1,500 and first 500 characters.
    3. Embed the last 512 characters of the scrubbed prefix via the local embedder.
    4. Retrieve context under app_rls_reader (read_only=True) bounded by an 18ms
       statement_timeout.
    5. Run budget check/reservation in a separate writable RLSContext transaction.
    6. Stream completion from ProviderRouter bounded by provider-aware budgets
       (1,500ms cloud default, 3,000ms local Ollama default, 115ms/130ms fixture
       or explicit fast-timeout override hooks).
    7. Buffer up to 48 tokens, sanitize through filter_completion(), and settle
       the reservation without refunding consumed tokens on settlement failure.
    8. Return SparkleResult with telemetry and route trace.
    """
    t0 = clock()

    # Step 1: Outbound secret scrubber on full unsliced input before truncation
    scrub_prefix = outbound_secret_scrubber(req.prefix)
    scrub_suffix = outbound_secret_scrubber(req.suffix)
    if scrub_prefix.redacted or scrub_suffix.redacted:
        elapsed = (clock() - t0) * 1000.0
        return SparkleResult(
            status="secret_scrubbed",
            text="",
            ttft_ms=0.0,
            total_ms=elapsed,
            tokens=0,
            retrieval_status="skipped",
            route_trace=[],
        )

    # Step 2: Truncate scrubbed prefix to last 1,500 chars and suffix to first 500 chars
    clean_prefix = (
        scrub_prefix.text[-_MAX_PREFIX_CHARS:]
        if len(scrub_prefix.text) > _MAX_PREFIX_CHARS
        else scrub_prefix.text
    )
    clean_suffix = (
        scrub_suffix.text[:_MAX_SUFFIX_CHARS]
        if len(scrub_suffix.text) > _MAX_SUFFIX_CHARS
        else scrub_suffix.text
    )

    # Step 3: Embed last 512 chars of scrubbed prefix
    query_vector: Sequence[float] = ()
    if embedder is not None:
        embed_input = clean_prefix[-_MAX_EMBED_CHARS:]
        try:
            vectors = await embedder.embed_batch([embed_input])
            if vectors:
                query_vector = vectors[0]
        except Exception as exc:  # noqa: BLE001
            _logger.warning("Local embedder failure during Sparkle retrieval: %s", exc)

    # Step 4: Context retrieval under app_rls_reader (18ms budget)
    snippets: list[str] = []
    ret_status: RetrievalStatus = "skipped"
    resolved_proj_uuid: UUID | None = None
    if isinstance(req.project_id, UUID):
        resolved_proj_uuid = req.project_id
    elif isinstance(req.project_id, str):
        with contextlib.suppress(ValueError):
            resolved_proj_uuid = UUID(req.project_id)

    if query_vector and session_factory is not None and resolved_proj_uuid is not None:
        snippets, ret_status = await retrieve_context(
            project_id=resolved_proj_uuid,
            query_vector=query_vector,
            principal_ctx=principal_ctx,
            session_factory=session_factory,
        )

    # Compose final prompt (untrusted context prepended if present)
    prompt_text = "\n\n".join(snippets) + "\n\n" + clean_prefix if snippets else clean_prefix

    # Step 4b: Check token budget reservation if session_factory is available
    reservation = None
    budget_enforcer = None
    resolved_provider_config_id: UUID | None = None
    principal_ws_id: UUID | None = getattr(principal_ctx, "workspace_id", None)
    has_ws = bool(principal_ws_id)
    if session_factory is not None and has_ws:
        try:
            from agent.budget import (  # noqa: PLC0415
                BudgetEnforcer,
                BudgetExceeded,
                get_current_period_dates,
            )

            rls_ctx = _to_budget_rls_context(principal_ctx)
            budget_enforcer = BudgetEnforcer(
                session_factory=_adapt_budget_session_factory(session_factory),
                rls_context=rls_ctx,
            )
            session_cm = _open_pipeline_session(session_factory, rls_ctx)

            async with session_cm as session:
                in_tx = hasattr(session, "in_transaction") and session.in_transaction()
                trans_cm = (
                    contextlib.nullcontext()
                    if in_tx or not hasattr(session, "begin")
                    else session.begin()
                )
                async with trans_cm:
                    if hasattr(session, "info") and hasattr(session, "in_transaction"):
                        from database.rls.context import bind_rls_context  # noqa: PLC0415

                        await bind_rls_context(session, rls_ctx)

                    candidates = getattr(router, "_candidates", ())
                    provider_config_id = await _resolve_active_provider_config_id(
                        session,
                        principal_ctx.workspace_id,
                        candidates,
                    )
                    resolved_provider_config_id = provider_config_id

                    # Check if provider is frozen (token_cap = 0) or budget is exhausted
                    # strictly for active daily/monthly periods (ignore historical periods)
                    daily_start, monthly_start = get_current_period_dates()
                    if provider_config_id is not None:
                        stmt_freeze = text(
                            "SELECT provider_config_id FROM ai_token_ledgers "
                            "WHERE workspace_id = :ws_id "
                            "  AND provider_config_id = :cfg_id "
                            "  AND ( "
                            "      (period_kind = 'daily' AND period_start = :daily_start) "
                            "      OR "
                            "      (period_kind = 'monthly' AND period_start = :monthly_start) "
                            "  ) "
                            "  AND ( "
                            "      token_cap = 0 OR (token_cap > 0 AND tokens_used >= token_cap) "
                            "  ) "
                            "LIMIT 1"
                        )
                        res_freeze = await session.execute(
                            stmt_freeze,
                            {
                                "ws_id": principal_ctx.workspace_id,
                                "cfg_id": provider_config_id,
                                "daily_start": daily_start,
                                "monthly_start": monthly_start,
                            },
                        )
                    else:
                        stmt_freeze = text(
                            "SELECT provider_config_id FROM ai_token_ledgers "
                            "WHERE workspace_id = :ws_id "
                            "  AND ( "
                            "      (period_kind = 'daily' AND period_start = :daily_start) "
                            "      OR "
                            "      (period_kind = 'monthly' AND period_start = :monthly_start) "
                            "  ) "
                            "  AND ( "
                            "      token_cap = 0 OR (token_cap > 0 AND tokens_used >= token_cap) "
                            "  ) "
                            "LIMIT 1"
                        )
                        res_freeze = await session.execute(
                            stmt_freeze,
                            {
                                "ws_id": principal_ctx.workspace_id,
                                "daily_start": daily_start,
                                "monthly_start": monthly_start,
                            },
                        )

                    frozen_provider_id = res_freeze.scalar_one_or_none()
                    if frozen_provider_id is not None:
                        _logger.warning(
                            "Sparkle completion blocked: provider %s is frozen or budget exhausted",
                            frozen_provider_id,
                        )
                        elapsed = (clock() - t0) * 1000.0
                        return SparkleResult(
                            status="budget",
                            text="",
                            ttft_ms=0.0,
                            total_ms=elapsed,
                            tokens=0,
                            retrieval_status=ret_status,
                            route_trace=[],
                        )

                    if provider_config_id is not None:
                        reservation = await budget_enforcer.reserve(
                            principal_ctx.workspace_id,
                            None,
                            provider_config_id,
                            estimate_tokens=_MAX_OUTPUT_TOKENS,
                            session=session,
                        )
        except BudgetExceeded as exc:
            _logger.warning("Sparkle completion blocked by budget cap: %s", exc)
            elapsed = (clock() - t0) * 1000.0
            return SparkleResult(
                status="budget",
                text="",
                ttft_ms=0.0,
                total_ms=elapsed,
                tokens=0,
                retrieval_status=ret_status,
                route_trace=[],
            )
        except Exception:
            _logger.exception("Sparkle budget enforcement check failed")
            elapsed = (clock() - t0) * 1000.0
            return SparkleResult(
                status="budget",
                text="",
                ttft_ms=0.0,
                total_ms=elapsed,
                tokens=0,
                retrieval_status=ret_status,
                route_trace=[],
            )

    # Step 5: Streaming completion bounded by provider-aware timeout and TTFT budget
    stream_iter = None
    chunks: list[str] = []
    ttft_ms = 0.0
    reservation_finalized = False

    try:
        request_router = _build_request_router(
            router,
            workspace_id=principal_ws_id,
            provider_config_id=resolved_provider_config_id,
        )
        resolved_ttft_ms, resolved_pipeline_s = resolve_sparkle_timeouts(
            request_router,
            ttft_deadline_ms=ttft_deadline_ms,
            pipeline_timeout_s=pipeline_timeout_s,
        )

        try:
            async with asyncio.timeout(resolved_pipeline_s):
                compl_req = CompletionRequest(
                    model=_resolve_sparkle_model(request_router),
                    prompt=prompt_text,
                    suffix=clean_suffix,
                    temperature=_DEFAULT_TEMPERATURE,
                    max_output_tokens=_MAX_OUTPUT_TOKENS,
                    ttft_deadline_ms=resolved_ttft_ms,
                )
                stream_iter = request_router.stream_complete(compl_req)

                async for chunk in stream_iter:
                    if not chunks:
                        ttft_ms = (clock() - t0) * 1000.0
                    chunks.append(chunk.delta)
                    if len(chunks) >= _MAX_OUTPUT_TOKENS:
                        break

        except (TimeoutError, ProviderTimeout) as exc:
            _logger.info("Sparkle FIM stream timeout: %s", exc)
            elapsed = (clock() - t0) * 1000.0
            return SparkleResult(
                status="timeout",
                text="",
                ttft_ms=ttft_ms,
                total_ms=elapsed,
                tokens=0,
                retrieval_status=ret_status,
                route_trace=list(getattr(request_router, "last_route_trace", [])),
            )
        except (AllProvidersUnavailable, ProviderUnavailable, ProviderHTTPError) as exc:
            cause = getattr(exc, "__cause__", None)
            is_timeout = (
                isinstance(cause, (TimeoutError, ProviderTimeout))
                or "timeout" in str(exc).lower()
                or "ttft" in str(exc).lower()
            )
            status_val: SparkleStatus = "timeout" if is_timeout else "unavailable"
            _logger.warning("Sparkle FIM provider %s: %s", status_val, exc)
            elapsed = (clock() - t0) * 1000.0
            return SparkleResult(
                status=status_val,
                text="",
                ttft_ms=ttft_ms,
                total_ms=elapsed,
                tokens=0,
                retrieval_status=ret_status,
                route_trace=list(getattr(request_router, "last_route_trace", [])),
            )

        # Step 6: Buffer and sanitize completion
        raw_completion = "".join(chunks[:_MAX_OUTPUT_TOKENS])
        filtered_text = filter_completion(
            raw_completion, max_tokens=_MAX_OUTPUT_TOKENS, max_chars=_MAX_CHAR_CAP
        )
        token_count = len(chunks[:_MAX_OUTPUT_TOKENS])

        elapsed = (clock() - t0) * 1000.0

        if not filtered_text:
            return SparkleResult(
                status="empty",
                text="",
                ttft_ms=ttft_ms,
                total_ms=elapsed,
                tokens=0,
                retrieval_status=ret_status,
                route_trace=list(getattr(request_router, "last_route_trace", [])),
            )

        # Step 7: Settle budget and return success.
        # Mark finalized BEFORE calling settle() so a failed settlement NEVER
        # releases/refunds already-consumed tokens as free in the finally block.
        if reservation is not None and budget_enforcer is not None:
            reservation_finalized = True
            try:
                await budget_enforcer.settle(reservation, actual_tokens=token_count)
            except Exception:
                _logger.exception(
                    "Sparkle budget settlement failed for reservation %s (tokens=%d); "
                    "keeping reservation held without refund",
                    reservation.id,
                    token_count,
                )

        return SparkleResult(
            status="ok",
            text=filtered_text,
            ttft_ms=ttft_ms,
            total_ms=elapsed,
            tokens=token_count,
            retrieval_status=ret_status,
            route_trace=list(getattr(request_router, "last_route_trace", [])),
        )
    finally:
        try:
            if stream_iter is not None and hasattr(stream_iter, "aclose"):
                with contextlib.suppress(Exception):
                    await stream_iter.aclose()
        finally:
            if (
                not reservation_finalized
                and reservation is not None
                and budget_enforcer is not None
            ):
                try:
                    await asyncio.shield(budget_enforcer.release(reservation))
                except asyncio.CancelledError:
                    _logger.warning("Sparkle budget release interrupted by nested cancellation")
                    raise
                except Exception:
                    _logger.exception("Sparkle budget reservation release failed")
