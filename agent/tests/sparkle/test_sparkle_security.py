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
"""Security & branch-coverage tests for KAN-970 Sparkle hardening (SEC-AISPK-001)."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from starlette.requests import Request

from agent.asgi import create_agent_app
from agent.budget import BudgetExceeded
from agent.providers.base import CompletionRequest, HealthStatus, LLMProvider, StreamChunk
from agent.providers.errors import (
    AllProvidersUnavailable,
    ProviderHTTPError,
    ProviderTimeout,
    ProviderUnavailable,
)
from agent.providers.router import ProviderRouter, RouteCandidate
from agent.sparkle.pipeline import (
    SparkleRequest,
    _adapt_budget_session_factory,
    _build_request_router,
    _classify_router_provider_kind,
    _open_pipeline_session,
    _parse_env_timeout_ms,
    _resolve_active_provider_config_id,
    _resolve_sparkle_model,
    _to_budget_rls_context,
    resolve_sparkle_timeouts,
    run_sparkle_pipeline,
)
from agent.sparkle.retrieval import (
    _is_context_scope_allowed,
    _is_timeout_error,
    _to_rls_context,
    retrieve_context,
)
from agent.sparkle.router import (
    SPARKLE_COMPLETE_IP_POLICY,
    SPARKLE_COMPLETE_PRINCIPAL_POLICY,
    _enforce_sparkle_rate_limits,
    _mint_completion_nonce,
    _resolve_provider_router,
    _resolve_sparkle_client_ip,
    _resolve_workspace_air_gap_mode,
    complete_sparkle,
    verify_csrf,
    verify_sparkle_access,
)
from agent.testing.fixtures import FixtureLLMProvider, load_cassette
from database.session import RLSContext, RLSSessionFactory
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.auth.sessions.csrf import PRE_SESSION_ID, generate_csrf_token
from kanban.security.lemmas.primitives import CredentialBoundary
from kanban.security.ratelimit.base import RateLimitDecision, RateLimitPolicy

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence
    from types import TracebackType

    from sqlalchemy.ext.asyncio import AsyncEngine

_CASSETTES_DIR = Path(__file__).parents[3] / "tests" / "fixtures" / "ai"


def _make_csrf() -> str:
    return generate_csrf_token(PRE_SESSION_ID, b"\x00" * 32)


def _dyn_gh_token() -> str:
    return "ghp_" + ("Ab3Cd4Ef" * 5)


def _dyn_sk_token() -> str:
    return "sk-" + "live-" + ("X9y8Z7w6" * 4)


class _DummyEmbedder:
    """Deterministic local embedder double."""

    def __init__(self, *, fail: bool = False, empty: bool = False) -> None:
        self.fail = fail
        self.empty = empty
        self.call_count = 0

    @property
    def model_id(self) -> str:
        return "mock-bge-small"

    @property
    def dimension(self) -> int:
        return 384

    async def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        self.call_count += len(texts)
        if self.fail:
            msg = "embedder boom"
            raise RuntimeError(msg)
        if self.empty:
            return []
        vec = [0.0] * 384
        vec[0] = 0.5
        return [vec for _ in texts]


class _StaticPrincipalResolver:
    def __init__(self, principal: PrincipalContext) -> None:
        self.principal = principal

    async def resolve(self, request: object) -> PrincipalContext:
        del request
        return self.principal


class _FakeRateLimiter:
    """In-memory deterministic rate limiter for Sparkle security tests."""

    def __init__(
        self,
        *,
        principal_limit: int = 30,
        ip_limit: int = 60,
        fail: bool = False,
    ) -> None:
        self.principal_limit = principal_limit
        self.ip_limit = ip_limit
        self.fail = fail
        self.counts: dict[tuple[str, bytes], int] = {}

    async def hit(self, policy: RateLimitPolicy, key: bytes) -> RateLimitDecision:
        if self.fail:
            msg = "rate limit backend down"
            raise RuntimeError(msg)
        bucket = (policy.name, key)
        count = self.counts.get(bucket, 0) + 1
        self.counts[bucket] = count
        cap = (
            self.principal_limit
            if policy.name == SPARKLE_COMPLETE_PRINCIPAL_POLICY.name
            else self.ip_limit
        )
        if count > cap:
            return RateLimitDecision(allowed=False, remaining=0, retry_after_seconds=42)
        return RateLimitDecision(allowed=True, remaining=cap - count, retry_after_seconds=0)

    async def reset(self, policy: RateLimitPolicy, key: bytes) -> None:
        self.counts.pop((policy.name, key), None)


class _SimpleStreamProvider(LLMProvider):
    """Minimal provider double for residency lock and error branch testing."""

    def __init__(
        self,
        tier: str = "us-east",
        *,
        kind: str = "openai",
        fail_with: Exception | None = None,
        text_chunks: tuple[str, ...] = ("ok",),
        base_url: str | None = None,
    ) -> None:
        self._tier = tier
        self.kind = kind
        self.fail_with = fail_with
        self._chunks = text_chunks
        self.call_count = 0
        self.base_url = base_url

    @property
    def residency_tier(self) -> str:
        return self._tier

    async def stream_complete(self, _req: CompletionRequest) -> AsyncIterator[StreamChunk]:
        self.call_count += 1
        if self.fail_with is not None:
            raise self.fail_with
        for idx, ch in enumerate(self._chunks):
            yield StreamChunk(delta=ch, index=idx, ttft_ms=1.0 if idx == 0 else None)

    async def generate_structured[TModel](self, _req: Any) -> Any:  # noqa: ANN401
        msg = "unused"
        raise NotImplementedError(msg)

    async def embed_batch(self, _req: Any) -> list[list[float]]:  # noqa: ANN401
        return []

    async def health_probe(self) -> HealthStatus:
        return HealthStatus(ok=True, latency_ms=1.0)


def _make_router(
    cassette_name: str,
    ws_id: uuid.UUID,
    *,
    air_gap_mode: bool | None = False,
) -> tuple[ProviderRouter, FixtureLLMProvider]:
    cas = load_cassette(_CASSETTES_DIR / cassette_name)
    provider = FixtureLLMProvider([cas])
    cand = RouteCandidate(
        provider_config_id=uuid.uuid4(),
        provider=provider,
        residency_tier="fixture",
        priority=1,
    )
    return ProviderRouter(ws_id, [cand], air_gap_mode=air_gap_mode), provider


def _make_session_cm(execute_fn: Any, *, with_in_transaction: bool = False) -> Any:  # noqa: ANN401
    class _Sess:
        def __init__(self) -> None:
            self.info: dict[str, Any] = {}
            self.closed = False

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(
            self,
            exc_type: type[BaseException] | None,
            exc_val: BaseException | None,
            exc_tb: TracebackType | None,
        ) -> None:
            self.closed = True

        def begin(self) -> Self:
            return self

        def begin_nested(self) -> Self:
            return self

        async def execute(self, stmt: object, params: object = None) -> Any:  # noqa: ANN401
            return await execute_fn(self, stmt, params)

    if with_in_transaction:

        class _TxSess(_Sess):
            def in_transaction(self) -> bool:
                return True

        return _TxSess()
    return _Sess()


def _make_mock_app(
    _ws_id: uuid.UUID,
    *,
    session_factory: object,
    principal: PrincipalContext,
    router: ProviderRouter | None = None,
    limiter: _FakeRateLimiter | None = None,
) -> Any:  # noqa: ANN401
    app = create_agent_app()
    app.state.principal_resolver = _StaticPrincipalResolver(principal)
    app.state.session_factory = session_factory
    app.state.rate_limiter = limiter or _FakeRateLimiter()
    if router is not None:
        app.state.provider_router = router
    return app


# ---------------------------------------------------------------------------
# 1. Pre-truncation secret scrubbing (pipeline.py & retrieval.py)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pipeline_scrubs_secrets_straddling_prefix_and_suffix_boundaries() -> None:
    """Secrets straddling 1500-char prefix or 500-char suffix slices are fully redacted."""
    ws_id = uuid.uuid4()
    router, provider = _make_router("sparkle_fim_ok.yaml", ws_id)
    embedder = _DummyEmbedder()
    principal = PrincipalContext(principal_id=uuid.uuid4(), workspace_id=ws_id)

    gh_tok = _dyn_gh_token()
    # Place token with word boundaries so its start is before len-1500 and its tail is inside
    straddle_prefix = ("a" * 50) + " " + gh_tok + " " + ("b" * (1500 - 15))
    res_prefix = await run_sparkle_pipeline(
        SparkleRequest(
            project_id=uuid.uuid4(),
            surface="doc",
            prefix=straddle_prefix,
            suffix="",
            client_request_id=uuid.uuid4(),
        ),
        principal_ctx=principal,
        router=router,
        embedder=embedder,
        session_factory=None,
    )
    assert res_prefix.status == "secret_scrubbed"
    assert res_prefix.text == ""
    assert res_prefix.retrieval_status == "skipped"
    assert embedder.call_count == 0
    assert len(provider.call_log) == 0

    # Place token straddling the 500-char suffix slice boundary with word boundaries
    sk_tok = _dyn_sk_token()
    straddle_suffix = ("c" * (500 - 12)) + " " + sk_tok + " " + ("d" * 40)
    res_suffix = await run_sparkle_pipeline(
        SparkleRequest(
            project_id=uuid.uuid4(),
            surface="doc",
            prefix="safe prefix",
            suffix=straddle_suffix,
            client_request_id=uuid.uuid4(),
        ),
        principal_ctx=principal,
        router=router,
        embedder=embedder,
        session_factory=None,
    )
    assert res_suffix.status == "secret_scrubbed"
    assert embedder.call_count == 0
    assert len(provider.call_log) == 0

    # Secret completely in truncated-away prefix region still triggers secret_scrubbed
    early_secret_prefix = sk_tok + " " + ("z" * 1600)
    res_early = await run_sparkle_pipeline(
        SparkleRequest(
            project_id=uuid.uuid4(),
            surface="doc",
            prefix=early_secret_prefix,
            suffix="",
            client_request_id=uuid.uuid4(),
        ),
        principal_ctx=principal,
        router=router,
        embedder=embedder,
        session_factory=None,
    )
    assert res_early.status == "secret_scrubbed"

    # Benign overlong prefix/suffix succeed and truncate cleanly
    benign_prefix = "p" * 1700
    benign_suffix = "s" * 700
    res_ok = await run_sparkle_pipeline(
        SparkleRequest(
            project_id=uuid.uuid4(),
            surface="doc",
            prefix=benign_prefix,
            suffix=benign_suffix,
            client_request_id=uuid.uuid4(),
        ),
        principal_ctx=principal,
        router=router,
        embedder=embedder,
        session_factory=None,
    )
    assert res_ok.status == "ok"
    assert len(provider.call_log) == 1
    assert len(provider.call_log[0]["request"]["prompt"]) == 1500
    assert len(provider.call_log[0]["request"]["suffix"]) == 500


@pytest.mark.asyncio
async def test_retrieval_scrubs_before_400_char_cap_under_kanban_app_rls(
    pg_worker_db: AsyncEngine,
) -> None:
    """Secrets straddling _MAX_SNIPPET_CHARS=400 in PG rows are scrubbed before truncation."""
    ws_id = uuid.uuid4()
    user_id = uuid.uuid4()
    secret_tok = _dyn_gh_token()
    session_factory = RLSSessionFactory(pg_worker_db)

    async with pg_worker_db.begin() as conn:
        await conn.execute(
            text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, 'WS-SEC')"),
            {"id": ws_id, "slug": f"ws-sec-{ws_id.hex[:8]}"},
        )
        await conn.execute(
            text(
                "SELECT register_object("
                "  'user'::object_kind, :ws_id, NULL, :ckey, 'Alice', :uid, :uid"
                ")"
            ),
            {"ws_id": ws_id, "ckey": f"u-{user_id.hex[:8]}", "uid": user_id},
        )
        await conn.execute(
            text(
                "INSERT INTO principals (id, workspace_id, principal_type, display_name) "
                "VALUES (:id, :ws_id, 'USER', 'Alice')"
            ),
            {"id": user_id, "ws_id": ws_id},
        )
        await conn.execute(
            text("INSERT INTO users (id, workspace_id, email) VALUES (:id, :ws_id, :email)"),
            {"id": user_id, "ws_id": ws_id, "email": f"a-{user_id.hex[:6]}@ex.test"},
        )
        proj_id = await conn.scalar(
            text(
                "SELECT register_object("
                "  'project'::object_kind, :ws_id, NULL, 'SRET', 'SecRet', :creator"
                ")"
            ),
            {"ws_id": ws_id, "creator": user_id},
        )
        assert isinstance(proj_id, uuid.UUID)
        await conn.execute(
            text(
                "INSERT INTO projects (id, workspace_id, identifier, name) "
                "VALUES (:id, :ws, 'SRET', 'SecRet')"
            ),
            {"id": proj_id, "ws": ws_id},
        )
        await conn.execute(
            text(
                "INSERT INTO role_bindings "
                "(workspace_id, principal_id, role, scope_type, project_id) "
                "VALUES (:ws, :pid, 'MEMBER', 'project', :proj)"
            ),
            {"ws": ws_id, "pid": user_id, "proj": proj_id},
        )
        state_id = await conn.scalar(
            text(
                "SELECT id FROM workflow_states "
                "WHERE project_id = :pid AND is_default = true LIMIT 1"
            ),
            {"pid": proj_id},
        )
        prio_id = await conn.scalar(
            text(
                "SELECT id FROM project_priorities "
                "WHERE project_id = :pid AND is_default = true LIMIT 1"
            ),
            {"pid": proj_id},
        )

        # Place secret straddling index 400: starts at 385, ends at 429
        straddle_body = ("w" * 384) + " " + secret_tok + " tail"
        seq_id = await conn.scalar(text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj_id})
        issue_id = await conn.scalar(
            text(
                "SELECT register_object(  'issue'::object_kind, :ws, :proj, :ckey, 'Iss', :creator)"
            ),
            {"ws": ws_id, "proj": proj_id, "ckey": f"SRET-{seq_id}", "creator": user_id},
        )
        assert isinstance(issue_id, uuid.UUID)
        await conn.execute(
            text(
                "INSERT INTO issues ("
                "  id, workspace_id, project_id, sequence_id, summary, description_markdown, "
                "  state_id, priority_id, created_by_id, ancestry_path, board_rank"
                ") VALUES ("
                "  :id, :ws, :proj, :seq, 'Iss', :body, :sid, :pid, :uid, :anc, '0|hzzzzz:'"
                ")"
            ),
            {
                "id": issue_id,
                "ws": ws_id,
                "proj": proj_id,
                "seq": seq_id,
                "body": straddle_body,
                "sid": state_id,
                "pid": prio_id,
                "uid": user_id,
                "anc": str(seq_id),
            },
        )

        doc_id = uuid.uuid4()
        await conn.execute(
            text(
                "SELECT register_object("
                "  'doc'::object_kind, :ws, :proj, 'SRET-DOC-1', 'Doc', :uid, :id"
                ")"
            ),
            {"ws": ws_id, "proj": proj_id, "uid": user_id, "id": doc_id},
        )
        await conn.execute(
            text(
                "INSERT INTO docs (id, workspace_id, project_id, title, body_markdown) "
                "VALUES (:id, :ws, :proj, 'Doc', :body)"
            ),
            {"id": doc_id, "ws": ws_id, "proj": proj_id, "body": "Doc safe content"},
        )
        sticky_id = uuid.uuid4()
        await conn.execute(
            text(
                "SELECT register_object("
                "  'sticky'::object_kind, :ws, :proj, 'SRET-STK-1', 'Stk', :uid, :id"
                ")"
            ),
            {"ws": ws_id, "proj": proj_id, "uid": user_id, "id": sticky_id},
        )
        await conn.execute(
            text(
                "INSERT INTO stickies (id, workspace_id, project_id, body_markdown) "
                "VALUES (:id, :ws, :proj, 'Sticky safe content')"
            ),
            {"id": sticky_id, "ws": ws_id, "proj": proj_id},
        )
        page_id = uuid.uuid4()
        await conn.execute(
            text(
                "SELECT register_object("
                "  'page'::object_kind, :ws, :proj, 'SRET-PG-1', 'Pg', :uid, :id"
                ")"
            ),
            {"ws": ws_id, "proj": proj_id, "uid": user_id, "id": page_id},
        )
        await conn.execute(
            text(
                "INSERT INTO pages ("
                "  id, workspace_id, doc_id, title, body_markdown, hierarchy_path"
                ") VALUES (:id, :ws, :doc, 'Pg', 'Page safe content', CAST(:hp AS ltree))"
            ),
            {"id": page_id, "ws": ws_id, "doc": doc_id, "hp": page_id.hex},
        )

        # Also add unknown kind (project) and missing doc row and out-of-range sticky
        missing_doc_id = await conn.scalar(
            text(
                "SELECT register_object("
                "  'doc'::object_kind, :ws, :proj, 'SRET-MISS', 'Miss', :uid"
                ")"
            ),
            {"ws": ws_id, "proj": proj_id, "uid": user_id},
        )
        assert isinstance(missing_doc_id, uuid.UUID)
        vec_str = "[" + ",".join("0.0" for _ in range(384)) + "]"
        for oid, otype, cidx in [
            (issue_id, "issue", 0),
            (doc_id, "doc", 0),
            (sticky_id, "sticky", 0),
            (page_id, "page", 0),
        ]:
            await conn.execute(
                text(
                    "INSERT INTO object_embeddings ("
                    "  object_id, object_type, chunk_index, workspace_id, "
                    "  project_id, content_sha256, model_id, embedding"
                    ") VALUES (:oid, CAST(:ot AS object_kind), :ci, :ws, :proj, :h, 'm', "
                    "CAST(:v AS vector))"
                ),
                {
                    "oid": oid,
                    "ot": otype,
                    "ci": cidx,
                    "ws": ws_id,
                    "proj": proj_id,
                    "h": hashlib.sha256(str(oid).encode()).digest(),
                    "v": vec_str,
                },
            )
        await conn.execute(
            text("SELECT rebuild_effective_access_for_workspace(:ws)"),
            {"ws": ws_id},
        )

    principal = PrincipalContext(principal_id=user_id, workspace_id=ws_id)
    snippets, status = await retrieve_context(
        project_id=proj_id,
        query_vector=[0.0] * 384,
        principal_ctx=principal,
        session_factory=session_factory,
        delimiter_hex="aabbccdd00112233",
    )
    assert status == "ok"
    assert len(snippets) == 4
    joined = "\n".join(snippets)
    # Neither full secret nor its prefix fragment before index 400 may survive
    assert secret_tok not in joined
    assert secret_tok[:12] not in joined
    assert "[REDACTED:" in joined
    for s in snippets:
        inner = "\n".join(s.strip().split("\n")[1:-1])
        assert len(inner) <= 400


@pytest.mark.asyncio
async def test_retrieval_branches_and_scopes() -> None:  # noqa: PLR0915
    """Cover retrieval helpers, scope denials, factory flavors, timeout, and DB errors."""
    ws_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    other_proj = uuid.uuid4()
    uid = uuid.uuid4()

    # _to_rls_context with RLSContext (read_only=True and False) and PrincipalContext
    ro_ctx = RLSContext(principal_id=uid, workspace_id=ws_id, read_only=True)
    assert _to_rls_context(ro_ctx) is ro_ctx
    rw_ctx = RLSContext(
        principal_id=uid,
        workspace_id=ws_id,
        read_only=False,
        ephemeral_project_id=proj_id,
    )
    converted = _to_rls_context(rw_ctx)
    assert converted.read_only is True
    assert converted.ephemeral_project_id == proj_id

    p_scoped = PrincipalContext(principal_id=uid, workspace_id=ws_id, aal_level=2)
    p_rls = _to_rls_context(p_scoped)
    assert p_rls.aal_level == 2
    assert p_rls.user_access_hash is not None

    # Scope denials
    assert not _is_context_scope_allowed(
        RLSContext(principal_id=uid, workspace_id=ws_id, ephemeral_project_id=other_proj),
        proj_id,
    )
    assert not _is_context_scope_allowed(
        RLSContext(
            principal_id=uid,
            workspace_id=ws_id,
            credential_workspaces=frozenset({uuid.uuid4()}),
        ),
        proj_id,
    )
    assert not _is_context_scope_allowed(
        RLSContext(
            principal_id=uid,
            workspace_id=ws_id,
            credential_projects=frozenset({other_proj}),
        ),
        proj_id,
    )
    assert not _is_context_scope_allowed(
        RLSContext(principal_id=uid, workspace_id=ws_id, credential_capability_mask=0),
        proj_id,
    )
    assert await retrieve_context(
        project_id=proj_id,
        query_vector=[0.1],
        principal_ctx=PrincipalContext(principal_id=uid, workspace_id=ws_id),
        session_factory=None,
    ) == ([], "skipped")
    assert await retrieve_context(
        project_id=proj_id,
        query_vector=[0.1],
        principal_ctx=RLSContext(
            principal_id=uid, workspace_id=ws_id, ephemeral_project_id=other_proj
        ),
        session_factory=MagicMock(),
    ) == ([], "skipped")

    # _is_timeout_error branches
    class _Sql57014Error(Exception):
        sqlstate = "57014"

    class _WrapError(Exception):
        orig: Exception | None = _Sql57014Error()

    class _WrapOtherError(Exception):
        orig: Exception | None = ValueError("other")

    assert _is_timeout_error(TimeoutError("t")) is True
    assert _is_timeout_error(_WrapError("w")) is True
    assert _is_timeout_error(_WrapOtherError("w")) is False
    assert _is_timeout_error(Exception("query_canceled")) is True
    assert _is_timeout_error(ValueError("nope")) is False

    # Factory flavors: sessionmaker, callable, direct, plus row skips
    doc_id = uuid.uuid4()
    sticky_id = uuid.uuid4()

    async def _exec_rows(_s: object, stmt: object, _params: object) -> MagicMock:
        sql = str(stmt)
        r = MagicMock()
        if "iterative_scan" in sql:
            msg = "unsupported guc"
            raise RuntimeError(msg)
        if "FROM object_embeddings" in sql:
            r.fetchall.return_value = [
                (uuid.uuid4(), "project", 0),
                (doc_id, "doc", 0),
                (sticky_id, "sticky", 5),
            ]
            return r
        if "FROM docs" in sql:
            r.scalar_one_or_none.return_value = None
            return r
        if "FROM stickies" in sql:
            r.scalar_one_or_none.return_value = "one chunk"
            return r
        r.fetchall.return_value = []
        r.scalar_one_or_none.return_value = None
        return r

    holder = MagicMock()
    holder.sessionmaker.return_value = _make_session_cm(_exec_rows)
    assert await retrieve_context(
        project_id=proj_id,
        query_vector=[0.1],
        principal_ctx=p_scoped,
        session_factory=holder,
    ) == ([], "empty")

    assert await retrieve_context(
        project_id=proj_id,
        query_vector=[0.1],
        principal_ctx=p_scoped,
        session_factory=lambda: _make_session_cm(_exec_rows),
    ) == ([], "empty")

    assert await retrieve_context(
        project_id=proj_id,
        query_vector=[0.1],
        principal_ctx=p_scoped,
        session_factory=_make_session_cm(_exec_rows),
    ) == ([], "empty")

    # Timeout and generic DB errors
    async def _exec_timeout(_s: object, _stmt: object, _params: object) -> object:
        msg = "canceling statement due to statement timeout"
        raise DBAPIError(msg, params=None, orig=_Sql57014Error())

    assert await retrieve_context(
        project_id=proj_id,
        query_vector=[0.1],
        principal_ctx=p_scoped,
        session_factory=_make_session_cm(_exec_timeout),
    ) == ([], "timeout")

    async def _exec_err(_s: object, _stmt: object, _params: object) -> object:
        msg = "boom"
        raise RuntimeError(msg)

    assert await retrieve_context(
        project_id=proj_id,
        query_vector=[0.1],
        principal_ctx=p_scoped,
        session_factory=_make_session_cm(_exec_err),
    ) == ([], "empty")

    # Non-object-with-in_transaction vs with-in_transaction bind path
    with patch("agent.sparkle.retrieval.bind_rls_context", new_callable=AsyncMock) as mock_bind:
        await retrieve_context(
            project_id=proj_id,
            query_vector=[0.1],
            principal_ctx=p_scoped,
            session_factory=_make_session_cm(_exec_rows, with_in_transaction=True),
        )
        mock_bind.assert_awaited_once()

    # PrincipalContext with scoped_project_id (non-boundary)
    class _ScopedPrincipal:
        principal_id = uid
        workspace_id = ws_id
        token_scopes = ("read",)
        aal_level = 1
        user_access_hash = None
        agent_principal_id = None
        ephemeral_project_id = None
        credential_boundary = None
        scoped_project_id = proj_id

    scoped_rls = _to_rls_context(_ScopedPrincipal())  # type: ignore[arg-type]
    assert scoped_rls.credential_projects == (proj_id,)


# ---------------------------------------------------------------------------
# 2. Scoped RLSContext, fail-closed bind_rls_context, no settle refund
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_budget_rls_context_preserves_obo_and_credentials() -> None:
    """_to_budget_rls_context is writable and preserves boundary, ephemeral, agent, and hash."""
    ws_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    uid = uuid.uuid4()
    agent_id = uuid.uuid4()
    uhash = hashlib.sha256(b"u").digest()
    cb = CredentialBoundary(
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=frozenset({proj_id}),
        capability_mask=7,
    )

    ro = RLSContext(
        principal_id=uid,
        workspace_id=ws_id,
        token_scopes=("read",),
        aal_level=2,
        user_access_hash=uhash,
        agent_principal_id=agent_id,
        ephemeral_project_id=proj_id,
        read_only=True,
        credential_boundary=cb,
    )
    bw = _to_budget_rls_context(ro)
    assert bw.read_only is False
    assert bw.credential_boundary is cb
    assert bw.ephemeral_project_id == proj_id
    assert bw.agent_principal_id == agent_id
    assert bw.user_access_hash == uhash
    assert bw.credential_workspaces == (ws_id,)
    assert bw.credential_projects == (proj_id,)
    assert bw.credential_capability_mask == 7
    # Already writable returns same instance
    assert _to_budget_rls_context(bw) is bw

    # Deny-all frozensets preserved across clone
    deny_ro = RLSContext(
        principal_id=uid,
        workspace_id=ws_id,
        read_only=True,
        credential_workspaces=frozenset(),
        credential_projects=frozenset(),
    )
    deny_bw = _to_budget_rls_context(deny_ro)
    assert deny_bw.read_only is False
    assert getattr(deny_bw, "_deny_all_workspaces", False) is True
    assert getattr(deny_bw, "_deny_all_projects", False) is True

    # PrincipalContext conversion with scoped_project_id
    class _ScopedP:
        principal_id = uid
        workspace_id = ws_id
        token_scopes = ("read",)
        aal_level = 2
        user_access_hash = uhash
        agent_principal_id = agent_id
        ephemeral_project_id = proj_id
        credential_boundary = None
        scoped_project_id = proj_id

    bw_p = _to_budget_rls_context(_ScopedP())  # type: ignore[arg-type]
    assert bw_p.read_only is False
    assert bw_p.credential_projects == (proj_id,)
    assert bw_p.user_access_hash == uhash
    assert bw_p.agent_principal_id == agent_id
    assert bw_p.ephemeral_project_id == proj_id


@pytest.mark.asyncio
async def test_pipeline_bind_rls_context_failure_fails_closed() -> None:
    """Failures in bind_rls_context fail closed (never bypass budget or call provider)."""
    ws_id = uuid.uuid4()
    router, provider = _make_router("sparkle_fim_ok.yaml", ws_id)
    principal = PrincipalContext(principal_id=uuid.uuid4(), workspace_id=ws_id)

    async def _noop_exec(_s: object, _stmt: object, _params: object) -> MagicMock:
        r = MagicMock()
        r.scalar_one_or_none.return_value = None
        return r

    class _TxFactory:
        def sessionmaker(self) -> object:
            return _make_session_cm(_noop_exec, with_in_transaction=True)

    with patch(
        "database.rls.context.bind_rls_context",
        new_callable=AsyncMock,
        side_effect=RuntimeError("rls bind exploded"),
    ):
        # Adapter also fails closed (does not swallow bind_rls_context error)
        adapter = _adapt_budget_session_factory(_TxFactory())
        with pytest.raises(RuntimeError, match="rls bind exploded"):
            async with adapter.session(
                RLSContext(principal_id=principal.principal_id, workspace_id=ws_id)
            ):
                pass

        # Pipeline budget check fails closed -> status='budget', ZERO provider calls
        res = await run_sparkle_pipeline(
            SparkleRequest(
                project_id=uuid.uuid4(),
                surface="doc",
                prefix="hello",
                suffix="",
                client_request_id=uuid.uuid4(),
            ),
            principal_ctx=principal,
            router=router,
            embedder=None,
            session_factory=_TxFactory(),
        )
    assert res.status == "budget"
    assert res.text == ""
    assert len(provider.call_log) == 0


@pytest.mark.asyncio
async def test_pipeline_settle_failure_does_not_refund_tokens() -> None:
    """When settle() fails after tokens are produced, release() MUST NOT be called."""
    ws_id = uuid.uuid4()
    cfg_id = uuid.uuid4()
    router, _ = _make_router("sparkle_fim_ok.yaml", ws_id)
    principal = PrincipalContext(principal_id=uuid.uuid4(), workspace_id=ws_id)

    async def _exec(_s: object, stmt: object, _params: object) -> MagicMock:
        sql = str(stmt)
        r = MagicMock()
        if "FROM ai_provider_configs" in sql:
            r.scalar_one_or_none.return_value = cfg_id
        else:
            r.scalar_one_or_none.return_value = None
        return r

    class _Factory:
        @asynccontextmanager
        async def session(self, _ctx: RLSContext) -> AsyncIterator[Any]:
            yield _make_session_cm(_exec)

    fake_res = MagicMock(id=uuid.uuid4())
    with (
        patch("agent.budget.BudgetEnforcer.reserve", new_callable=AsyncMock, return_value=fake_res),
        patch(
            "agent.budget.BudgetEnforcer.settle",
            new_callable=AsyncMock,
            side_effect=RuntimeError("db write failed during settle"),
        ) as mock_settle,
        patch("agent.budget.BudgetEnforcer.release", new_callable=AsyncMock) as mock_release,
    ):
        result = await run_sparkle_pipeline(
            SparkleRequest(
                project_id=uuid.uuid4(),
                surface="doc",
                prefix="def foo():\n    ",
                suffix="",
                client_request_id=uuid.uuid4(),
            ),
            principal_ctx=principal,
            router=router,
            embedder=None,
            session_factory=_Factory(),
        )

    assert result.status == "ok"
    mock_settle.assert_awaited_once()
    # CRITICAL KAN-970 invariant: consumed tokens are NOT refunded as free!
    mock_release.assert_not_awaited()


@pytest.mark.asyncio
async def test_pipeline_helpers_timeouts_and_error_paths(  # noqa: C901, PLR0915
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover timeout resolution, env parsing, config lookup, and stream error branches."""
    ws_id = uuid.uuid4()
    monkeypatch.setenv("KANBAN_SPARKLE_CLOUD_TIMEOUT_MS", "not-an-int")
    assert _parse_env_timeout_ms("KANBAN_SPARKLE_CLOUD_TIMEOUT_MS", 1500) == 1500
    monkeypatch.setenv("KANBAN_SPARKLE_CLOUD_TIMEOUT_MS", "5")
    assert _parse_env_timeout_ms("KANBAN_SPARKLE_CLOUD_TIMEOUT_MS", 1500) == 1500
    monkeypatch.setenv("KANBAN_SPARKLE_CLOUD_TIMEOUT_MS", "2200")
    assert _parse_env_timeout_ms("KANBAN_SPARKLE_CLOUD_TIMEOUT_MS", 1500) == 2200
    monkeypatch.delenv("KANBAN_SPARKLE_CLOUD_TIMEOUT_MS", raising=False)

    ollama_prov = _SimpleStreamProvider(tier="local", kind="ollama")
    cloud_prov = _SimpleStreamProvider(tier="cloud", kind="openai")
    # Provider without .kind attribute exercises class-name fallback
    no_kind_prov = MagicMock(spec=[])
    r_ollama = ProviderRouter(ws_id, [RouteCandidate(uuid.uuid4(), ollama_prov, "local", 0)])
    r_cloud = ProviderRouter(ws_id, [RouteCandidate(uuid.uuid4(), cloud_prov, "cloud", 0)])
    r_fix, _ = _make_router("sparkle_fim_ok.yaml", ws_id)
    r_nokind = ProviderRouter(ws_id, [RouteCandidate(uuid.uuid4(), no_kind_prov, "cloud", 0)])

    assert _classify_router_provider_kind(r_ollama) == "ollama"
    assert _classify_router_provider_kind(r_cloud) == "cloud"
    assert _classify_router_provider_kind(r_fix) == "fixture"
    assert _classify_router_provider_kind(r_nokind) == "cloud"

    assert resolve_sparkle_timeouts(r_fix) == (115, 0.130)
    assert resolve_sparkle_timeouts(r_ollama)[0] == 3000
    assert resolve_sparkle_timeouts(r_cloud)[0] == 1500
    assert resolve_sparkle_timeouts(r_cloud, ttft_deadline_ms=100) == (100, 0.115)
    assert resolve_sparkle_timeouts(r_cloud, ttft_deadline_ms=500, pipeline_timeout_s=0.9) == (
        500,
        0.9,
    )
    assert resolve_sparkle_timeouts(r_cloud, ttft_deadline_ms=500) == (500, 0.75)

    # _resolve_sparkle_model with settings.model_allowlist and fallback
    class _WithSettings:
        _settings = MagicMock(model_allowlist=["gpt-4o-mini"])

    r_model = ProviderRouter(
        ws_id,
        [RouteCandidate(uuid.uuid4(), _WithSettings(), "cloud", 0)],  # type: ignore[arg-type]
    )
    assert _resolve_sparkle_model(r_model) == "gpt-4o-mini"
    assert _resolve_sparkle_model(r_cloud) == "cloud"

    # _build_request_router copy & air_gap tightening without mutating original
    new_cfg = uuid.uuid4()
    copied = _build_request_router(r_cloud, uuid.uuid4(), new_cfg, air_gap_mode=True)
    assert copied is not r_cloud
    assert copied.air_gap_mode is True
    assert r_cloud.air_gap_mode is None
    assert _build_request_router("duck", ws_id) == "duck"

    # _adapt_budget_session_factory & _open_pipeline_session flavors
    class _HasSession:
        def session(self, _ctx: object) -> str:
            return "sess"

    hs = _HasSession()
    assert _adapt_budget_session_factory(hs) is hs
    assert _open_pipeline_session(hs, MagicMock()) == "sess"
    assert _adapt_budget_session_factory(123) == 123
    assert _open_pipeline_session(123, MagicMock()) == 123

    # _resolve_active_provider_config_id branches
    found_id = uuid.uuid4()
    for p_name, expected in [("Ollama", "ollama"), ("OpenAI", "openai"), ("Gemini", "gemini")]:
        prov_cls = type(p_name, (), {})
        cand = RouteCandidate(uuid.uuid4(), prov_cls(), "t", 0)
        seen_sqls: list[str] = []

        async def _fake_exec(
            _s: object,
            stmt: object,
            params: object,
            _seen: list[str] = seen_sqls,
            _exp: str = expected,
        ) -> MagicMock:
            sql = str(stmt)
            _seen.append(sql)
            res = MagicMock()
            if "provider_kind = :kind" in sql:
                assert isinstance(params, dict)
                assert params["kind"] == _exp
                res.scalar_one_or_none.return_value = found_id
            else:
                res.scalar_one_or_none.return_value = None
            return res

        sess = _make_session_cm(_fake_exec)
        assert await _resolve_active_provider_config_id(sess, ws_id, [cand]) == found_id

    # Fallback active config & fallback candidate config ID
    async def _exec_none(_s: object, _stmt: object, _params: object) -> MagicMock:
        r = MagicMock()
        r.scalar_one_or_none.return_value = None
        return r

    c0 = RouteCandidate(found_id, cloud_prov, "cloud", 0)
    assert (
        await _resolve_active_provider_config_id(_make_session_cm(_exec_none), ws_id, [c0])
        == found_id
    )

    # Freeze block (with and without provider_config_id) and BudgetExceeded
    async def _exec_frozen(_s: object, stmt: object, _params: object) -> MagicMock:
        r = MagicMock()
        if "FROM ai_token_ledgers" in str(stmt):
            r.scalar_one_or_none.return_value = found_id
        else:
            r.scalar_one_or_none.return_value = None
        return r

    res_frozen = await run_sparkle_pipeline(
        SparkleRequest(
            project_id=str(uuid.uuid4()),
            surface="doc",
            prefix="hello",
            suffix="",
            client_request_id=uuid.uuid4(),
        ),
        principal_ctx=PrincipalContext(principal_id=uuid.uuid4(), workspace_id=ws_id),
        router=r_fix,
        embedder=_DummyEmbedder(fail=True),
        session_factory=lambda: _make_session_cm(_exec_frozen),
    )
    assert res_frozen.status == "budget"

    async def _exec_with_cfg(_s: object, stmt: object, _params: object) -> MagicMock:
        r = MagicMock()
        r.scalar_one_or_none.return_value = (
            found_id if "FROM ai_provider_configs" in str(stmt) else None
        )
        return r

    with patch(
        "agent.budget.BudgetEnforcer.reserve",
        new_callable=AsyncMock,
        side_effect=BudgetExceeded("daily", "cap reached"),
    ):
        res_exceeded = await run_sparkle_pipeline(
            SparkleRequest(
                project_id=uuid.uuid4(),
                surface="doc",
                prefix="hello",
                suffix="",
                client_request_id=uuid.uuid4(),
            ),
            principal_ctx=PrincipalContext(principal_id=uuid.uuid4(), workspace_id=ws_id),
            router=r_fix,
            embedder=_DummyEmbedder(empty=True),
            session_factory=lambda: _make_session_cm(_exec_with_cfg),
        )
    assert res_exceeded.status == "budget"

    # Stream timeout, ProviderTimeout cause, unavailable, empty filtered output, release on error
    class _DirectErrRouter:
        residency_tier = "fixture"
        last_route_trace: tuple[str, ...] = ("c1",)

        def __init__(self, exc: Exception) -> None:
            self._exc = exc

        def stream_complete(self, _req: object) -> object:
            exc = self._exc

            class _Closable:
                def __aiter__(self) -> Self:
                    return self

                async def __anext__(self) -> object:
                    raise exc

                async def aclose(self) -> None:
                    return None

            return _Closable()

    principal = PrincipalContext(principal_id=uuid.uuid4(), workspace_id=ws_id)
    req = SparkleRequest(
        project_id=uuid.uuid4(), surface="doc", prefix="hi", client_request_id=uuid.uuid4()
    )
    assert (
        await run_sparkle_pipeline(
            req,
            principal_ctx=principal,
            router=_DirectErrRouter(TimeoutError("to")),  # type: ignore[arg-type]
        )
    ).status == "timeout"
    unavail_timeout = AllProvidersUnavailable("ttft breach")
    unavail_timeout.__cause__ = ProviderTimeout("ttft")
    assert (
        await run_sparkle_pipeline(
            req,
            principal_ctx=principal,
            router=_DirectErrRouter(unavail_timeout),  # type: ignore[arg-type]
        )
    ).status == "timeout"
    assert (
        await run_sparkle_pipeline(
            req,
            principal_ctx=principal,
            router=_DirectErrRouter(ProviderUnavailable("down")),  # type: ignore[arg-type]
        )
    ).status == "unavailable"
    assert (
        await run_sparkle_pipeline(
            req,
            principal_ctx=principal,
            router=_DirectErrRouter(ProviderHTTPError("503", 503)),  # type: ignore[arg-type]
        )
    ).status == "unavailable"

    r_empty, _ = _make_router("sparkle_fim_prompt_override.yaml", ws_id)
    assert (
        await run_sparkle_pipeline(req, principal_ctx=principal, router=r_empty)
    ).status == "empty"

    # Non-ok outcome triggers release() cleanly (even if release raises)
    fake_res = MagicMock(id=uuid.uuid4())
    with (
        patch("agent.budget.BudgetEnforcer.reserve", new_callable=AsyncMock, return_value=fake_res),
        patch(
            "agent.budget.BudgetEnforcer.release",
            new_callable=AsyncMock,
            side_effect=RuntimeError("release boom"),
        ) as mock_rel,
    ):
        r_unav = await run_sparkle_pipeline(
            req,
            principal_ctx=principal,
            router=_DirectErrRouter(ProviderUnavailable("down")),  # type: ignore[arg-type]
            session_factory=lambda: _make_session_cm(_exec_with_cfg),
        )
    assert r_unav.status == "unavailable"
    mock_rel.assert_awaited_once()

    # CancelledError during release propagates cleanly
    with (
        patch("agent.budget.BudgetEnforcer.reserve", new_callable=AsyncMock, return_value=fake_res),
        patch(
            "agent.budget.BudgetEnforcer.release",
            new_callable=AsyncMock,
            side_effect=asyncio.CancelledError(),
        ),
        pytest.raises(asyncio.CancelledError),
    ):
        await run_sparkle_pipeline(
            req,
            principal_ctx=principal,
            router=_DirectErrRouter(ProviderUnavailable("down")),  # type: ignore[arg-type]
            session_factory=lambda: _make_session_cm(_exec_with_cfg),
        )


# ---------------------------------------------------------------------------
# 3. Residency lock & per-workspace air-gap enforcement
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("air_gap_mode", [False, None, True])
async def test_provider_router_locks_residency_regardless_of_air_gap_mode(
    air_gap_mode: bool | None,  # noqa: FBT001
) -> None:
    """Primary candidate failure never fails over across residency tiers."""
    ws_id = uuid.uuid4()
    primary = _SimpleStreamProvider(
        tier="local-eu",
        kind="ollama",
        fail_with=ProviderHTTPError("503", status=503),
    )
    same_tier = _SimpleStreamProvider(tier="local-eu", kind="ollama", text_chunks=("same",))
    other_tier_cloud = _SimpleStreamProvider(
        tier="cloud-us", kind="openai", text_chunks=("leaked",)
    )

    # First verify cross-residency candidate is NEVER chosen when same-tier candidate is absent
    router_blocked = ProviderRouter(
        ws_id,
        [
            RouteCandidate(uuid.uuid4(), primary, "local-eu", 0),
            RouteCandidate(uuid.uuid4(), other_tier_cloud, "cloud-us", 1),
        ],
        air_gap_mode=air_gap_mode,
    )
    with pytest.raises(AllProvidersUnavailable):
        async for _ in router_blocked.stream_complete(CompletionRequest(model="m", prompt="hi")):
            pass
    assert primary.call_count == 1
    assert other_tier_cloud.call_count == 0

    # Same-residency failover succeeds while cross-residency candidate stays untouched
    primary2 = _SimpleStreamProvider(
        tier="local-eu",
        kind="ollama",
        fail_with=ProviderHTTPError("503", status=503),
    )
    router_same = ProviderRouter(
        ws_id,
        [
            RouteCandidate(uuid.uuid4(), primary2, "local-eu", 0),
            RouteCandidate(uuid.uuid4(), same_tier, "local-eu", 1),
            RouteCandidate(uuid.uuid4(), other_tier_cloud, "cloud-us", 2),
        ],
        air_gap_mode=air_gap_mode,
    )
    out = [
        c.delta
        async for c in router_same.stream_complete(CompletionRequest(model="m", prompt="hi"))
    ]
    assert "".join(out) == "same"
    assert other_tier_cloud.call_count == 0


@pytest.mark.asyncio
async def test_provider_router_open_primary_breaker_never_fails_over_cross_residency() -> None:
    """OPEN breaker on Priority 0 local-eu never fails over to Priority 1 cloud-us."""
    ws_id = uuid.uuid4()
    primary_id = uuid.uuid4()
    primary = _SimpleStreamProvider(tier="local-eu", kind="ollama", text_chunks=("local",))
    cloud = _SimpleStreamProvider(tier="cloud-us", kind="openai", text_chunks=("leaked",))
    router = ProviderRouter(
        ws_id,
        [
            RouteCandidate(primary_id, primary, "local-eu", 0),
            RouteCandidate(uuid.uuid4(), cloud, "cloud-us", 1),
        ],
        air_gap_mode=False,
        required_residency_tier=None,
    )
    # Force Priority 0 circuit breaker OPEN
    for _ in range(5):
        router._breakers.record_failure(ws_id, primary_id)  # noqa: SLF001

    with pytest.raises(AllProvidersUnavailable) as exc_info:
        async for _ in router.stream_complete(CompletionRequest(model="m", prompt="hi")):
            pass

    assert exc_info.value.code == "NO_PROVIDER_IN_RESIDENCY_TIER"
    assert primary.call_count == 0
    assert cloud.call_count == 0


@pytest.mark.asyncio
async def test_sparkle_reads_workspace_air_gap_mode_and_fails_closed(  # noqa: PLR0915
    pg_worker_db: AsyncEngine,
) -> None:
    """Sparkle enforces WorkspaceSettings.air_gap_mode=True even if app router is air_gap=False."""
    ws_id = uuid.uuid4()
    user_id = uuid.uuid4()
    session_factory = RLSSessionFactory(pg_worker_db)

    async with pg_worker_db.begin() as conn:
        await conn.execute(
            text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, 'WS-AG')"),
            {"id": ws_id, "slug": f"ws-ag-{ws_id.hex[:8]}"},
        )
        await conn.execute(
            text(
                "INSERT INTO workspace_settings (workspace_id, air_gap_mode) "
                "VALUES (:ws, true) "
                "ON CONFLICT (workspace_id) DO UPDATE SET air_gap_mode = true"
            ),
            {"ws": ws_id},
        )
        await conn.execute(
            text(
                "INSERT INTO principals (id, workspace_id, principal_type, display_name) "
                "VALUES (:id, :ws, 'USER', 'Alice')"
            ),
            {"id": user_id, "ws": ws_id},
        )
        proj_id = await conn.scalar(
            text(
                "SELECT register_object("
                "  'project'::object_kind, :ws, NULL, 'AGP', 'AirGapProj', :uid"
                ")"
            ),
            {"ws": ws_id, "uid": user_id},
        )
        assert isinstance(proj_id, uuid.UUID)
        await conn.execute(
            text(
                "INSERT INTO projects (id, workspace_id, identifier, name) "
                "VALUES (:id, :ws, 'AGP', 'AirGapProj')"
            ),
            {"id": proj_id, "ws": ws_id},
        )
        await conn.execute(
            text(
                "INSERT INTO role_bindings "
                "(workspace_id, principal_id, role, scope_type, project_id) "
                "VALUES (:ws, :pid, 'MEMBER', 'project', :proj)"
            ),
            {"ws": ws_id, "pid": user_id, "proj": proj_id},
        )
        await conn.execute(
            text("SELECT rebuild_effective_access_for_workspace(:ws)"),
            {"ws": ws_id},
        )

    cloud_prov = _SimpleStreamProvider(
        tier="cloud", kind="openai", base_url="https://api.openai.com/v1"
    )
    shared_router = ProviderRouter(
        ws_id,
        [RouteCandidate(uuid.uuid4(), cloud_prov, "cloud", 0)],
        air_gap_mode=False,
    )
    principal = PrincipalContext(principal_id=user_id, workspace_id=ws_id)
    app = _make_mock_app(
        ws_id,
        session_factory=session_factory,
        principal=principal,
        router=shared_router,
    )
    csrf = _make_csrf()

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"__Host-kb_csrf": csrf},
    ) as client:
        res = await client.post(
            "/api/v1/sparkle/complete",
            json={
                "project_id": str(proj_id),
                "surface": "doc",
                "prefix": "suggest",
                "suffix": "",
                "client_request_id": str(uuid.uuid4()),
            },
            headers={"X-CSRF-Token": csrf},
        )

    assert res.status_code == 200
    assert "event: completion\n" not in res.text
    assert '"status": "unavailable"' in res.text
    assert cloud_prov.call_count == 0
    # Shared router was NOT mutated
    assert shared_router.air_gap_mode is False

    # Global air_gap_mode=True wins and DB errors fail closed to True
    mock_req = MagicMock(spec=Request)
    mock_req.app.state.air_gap_mode = True
    assert await _resolve_workspace_air_gap_mode(mock_req, principal, None) is True
    mock_req.app.state.air_gap_mode = False
    assert await _resolve_workspace_air_gap_mode(mock_req, principal, None) is True

    async def _exec_false(_s: object, _stmt: object, _params: object) -> MagicMock:
        r = MagicMock()
        r.scalar_one_or_none.return_value = False
        return r

    async def _exec_boom(_s: object, _stmt: object, _params: object) -> object:
        msg = "db read failed"
        raise RuntimeError(msg)

    assert (
        await _resolve_workspace_air_gap_mode(
            mock_req, principal, lambda: _make_session_cm(_exec_false)
        )
        is False
    )
    assert (
        await _resolve_workspace_air_gap_mode(
            mock_req, principal, lambda: _make_session_cm(_exec_boom)
        )
        is True
    )

    class _SessFactory:
        @asynccontextmanager
        async def session(self, _ctx: RLSContext) -> AsyncIterator[Any]:
            yield _make_session_cm(_exec_false)

    assert await _resolve_workspace_air_gap_mode(mock_req, principal, _SessFactory()) is False

    # Direct session object and sessionmaker flavors
    holder = MagicMock()
    holder.sessionmaker.return_value = _make_session_cm(_exec_false)
    assert await _resolve_workspace_air_gap_mode(mock_req, principal, holder) is False
    assert (
        await _resolve_workspace_air_gap_mode(mock_req, principal, _make_session_cm(_exec_false))
        is False
    )

    # _resolve_provider_router with app_router matching vs fallback candidates
    mock_req.app.state.provider_router = shared_router
    assert _resolve_provider_router(mock_req, ws_id, air_gap_mode=False) is shared_router
    tightened = _resolve_provider_router(mock_req, ws_id, air_gap_mode=True)
    assert tightened is not shared_router
    assert tightened.air_gap_mode is True
    mock_req.app.state.provider_router = None
    mock_req.app.state.sparkle_route_candidates = ()
    mock_req.app.state.air_gap_mode = False
    fallback_r = _resolve_provider_router(mock_req, ws_id, air_gap_mode=None)
    assert fallback_r.air_gap_mode is False


# ---------------------------------------------------------------------------
# 4. Rate limits & surface-matched capability checks (COMMENT vs EDIT vs VIEW)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sparkle_rate_limits_principal_ip_and_fail_closed() -> None:
    """Enforce fail-closed per-principal and per-IP 429 limits plus 503 on limiter failure."""
    ws_id = uuid.uuid4()
    principal = PrincipalContext(principal_id=uuid.uuid4(), workspace_id=ws_id)
    router, _ = _make_router("sparkle_fim_ok.yaml", ws_id)

    async def _auth_exec(_s: object, stmt: object, _params: object) -> MagicMock:
        r = MagicMock()
        r.scalar_one_or_none.return_value = 1 if "effective_resource_access" in str(stmt) else None
        return r

    class _AuthSF:
        def sessionmaker(self) -> object:
            return _make_session_cm(_auth_exec)

    sf = _AuthSF()

    # 1. Per-principal 429
    app_p = _make_mock_app(
        ws_id,
        session_factory=sf,
        principal=principal,
        router=router,
        limiter=_FakeRateLimiter(principal_limit=1, ip_limit=10),
    )
    csrf = _make_csrf()
    body = {
        "project_id": str(uuid.uuid4()),
        "surface": "doc",
        "prefix": "hi",
        "suffix": "",
        "client_request_id": str(uuid.uuid4()),
    }
    async with AsyncClient(
        transport=ASGITransport(app=app_p),
        base_url="http://test",
        cookies={"__Host-kb_csrf": csrf},
    ) as client:
        r1 = await client.post(
            "/api/v1/sparkle/complete", json=body, headers={"X-CSRF-Token": csrf}
        )
        r2 = await client.post(
            "/api/v1/sparkle/complete", json=body, headers={"X-CSRF-Token": csrf}
        )
    assert SPARKLE_COMPLETE_IP_POLICY.fail_mode == "closed"
    assert SPARKLE_COMPLETE_PRINCIPAL_POLICY.fail_mode == "closed"
    assert r1.status_code == 200
    assert r2.status_code == 429
    assert r2.json()["code"] == "RATE_LIMITED"
    assert r2.headers.get("Retry-After") == "42"

    # 2. Per-IP 429 across distinct principals sharing same client IP
    shared_ip_limiter = _FakeRateLimiter(principal_limit=10, ip_limit=1)
    p2 = PrincipalContext(principal_id=uuid.uuid4(), workspace_id=ws_id)
    app_ip = _make_mock_app(
        ws_id,
        session_factory=sf,
        principal=principal,
        router=router,
        limiter=shared_ip_limiter,
    )
    async with AsyncClient(
        transport=ASGITransport(app=app_ip),
        base_url="http://test",
        cookies={"__Host-kb_csrf": csrf},
    ) as client:
        r_ip1 = await client.post(
            "/api/v1/sparkle/complete", json=body, headers={"X-CSRF-Token": csrf}
        )
        app_ip.state.principal_resolver = _StaticPrincipalResolver(p2)
        r_ip2 = await client.post(
            "/api/v1/sparkle/complete", json=body, headers={"X-CSRF-Token": csrf}
        )
    assert r_ip1.status_code == 200
    assert r_ip2.status_code == 429
    assert r_ip2.json()["code"] == "RATE_LIMITED"

    # 3. Backend failure fails closed with 503 RATE_LIMIT_UNAVAILABLE
    app_fail = _make_mock_app(
        ws_id,
        session_factory=sf,
        principal=principal,
        router=router,
        limiter=_FakeRateLimiter(fail=True),
    )
    async with AsyncClient(
        transport=ASGITransport(app=app_fail),
        base_url="http://test",
        cookies={"__Host-kb_csrf": csrf},
    ) as client:
        r_fail = await client.post(
            "/api/v1/sparkle/complete", json=body, headers={"X-CSRF-Token": csrf}
        )
    assert r_fail.status_code == 503
    assert r_fail.json()["code"] == "RATE_LIMIT_UNAVAILABLE"

    # Non-mapping scope returns "unknown" (matches client_ip.py fail-closed contract)
    # and enforces the shared IP bucket rather than bypassing rate limits.
    no_scope_req = MagicMock(spec=Request)
    no_scope_req.scope = None
    assert _resolve_sparkle_client_ip(no_scope_req) == "unknown"
    shared_unknown_limiter = _FakeRateLimiter(principal_limit=10, ip_limit=1)
    no_scope_req.app = _make_mock_app(
        ws_id,
        session_factory=sf,
        principal=principal,
        router=router,
        limiter=shared_unknown_limiter,
    )
    await _enforce_sparkle_rate_limits(no_scope_req, principal)
    with pytest.raises(ProblemException) as exc_unknown:
        await _enforce_sparkle_rate_limits(no_scope_req, p2)
    assert exc_unknown.value.status == 429
    assert exc_unknown.value.code == "RATE_LIMITED"


@pytest.mark.asyncio
async def test_retrieve_context_rls_bind_error_fails_closed_and_logs_type(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """RLS binding error returns ([], 'empty') with zero snippets and logs exception type."""
    proj_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    p_ctx = PrincipalContext(principal_id=uuid.uuid4(), workspace_id=ws_id)

    async def _exec_ok(_s: object, _stmt: object, _params: object) -> object:
        return MagicMock(fetchall=list, scalar_one_or_none=lambda: None)

    class _FakeRLSBindingError(RuntimeError):
        pass

    with (
        patch(
            "agent.sparkle.retrieval.bind_rls_context",
            new_callable=AsyncMock,
            side_effect=_FakeRLSBindingError("rls bind denied"),
        ),
        caplog.at_level("WARNING", logger="agent.sparkle.retrieval"),
    ):
        snippets, status = await retrieve_context(
            project_id=proj_id,
            query_vector=[0.1],
            principal_ctx=p_ctx,
            session_factory=_make_session_cm(_exec_ok, with_in_transaction=True),
        )
    assert snippets == []
    assert status == "empty"
    assert "_FakeRLSBindingError" in caplog.text


@pytest.mark.asyncio
async def test_sparkle_surface_matched_capabilities_real_rls(  # noqa: PLR0915
    pg_worker_db: AsyncEngine,
) -> None:
    """VIEWER gets 403 (0 budget), COMMENTER passes comment only, MEMBER passes all."""
    ws_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    commenter_id = uuid.uuid4()
    member_id = uuid.uuid4()
    session_factory = RLSSessionFactory(pg_worker_db)

    async with pg_worker_db.begin() as conn:
        await conn.execute(
            text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, 'WS-CAP')"),
            {"id": ws_id, "slug": f"ws-cap-{ws_id.hex[:8]}"},
        )
        for pid, name in [
            (viewer_id, "Viewer"),
            (commenter_id, "Commenter"),
            (member_id, "Member"),
        ]:
            await conn.execute(
                text(
                    "INSERT INTO principals (id, workspace_id, principal_type, display_name) "
                    "VALUES (:id, :ws, 'USER', :name)"
                ),
                {"id": pid, "ws": ws_id, "name": name},
            )
        proj_id = await conn.scalar(
            text(
                "SELECT register_object("
                "  'project'::object_kind, :ws, NULL, 'CAP', 'CapProj', :uid"
                ")"
            ),
            {"ws": ws_id, "uid": member_id},
        )
        assert isinstance(proj_id, uuid.UUID)
        await conn.execute(
            text(
                "INSERT INTO projects (id, workspace_id, identifier, name) "
                "VALUES (:id, :ws, 'CAP', 'CapProj')"
            ),
            {"id": proj_id, "ws": ws_id},
        )
        sticky_id = uuid.uuid4()
        await conn.execute(
            text(
                "SELECT register_object("
                "  'sticky'::object_kind, :ws, :proj, 'CAP-STK-1', 'Stk', :uid, :id"
                ")"
            ),
            {"ws": ws_id, "proj": proj_id, "uid": member_id, "id": sticky_id},
        )
        await conn.execute(
            text(
                "INSERT INTO stickies (id, workspace_id, project_id, body_markdown) "
                "VALUES (:id, :ws, :proj, 'hi')"
            ),
            {"id": sticky_id, "ws": ws_id, "proj": proj_id},
        )
        # Viewer: VIEW only via role_bindings; Member: MEMBER role
        await conn.execute(
            text(
                "INSERT INTO role_bindings "
                "(workspace_id, principal_id, role, scope_type, project_id) "
                "VALUES (:ws, :pid, 'VIEWER', 'project', :proj)"
            ),
            {"ws": ws_id, "pid": viewer_id, "proj": proj_id},
        )
        await conn.execute(
            text(
                "INSERT INTO role_bindings "
                "(workspace_id, principal_id, role, scope_type, project_id) "
                "VALUES (:ws, :pid, 'MEMBER', 'project', :proj)"
            ),
            {"ws": ws_id, "pid": member_id, "proj": proj_id},
        )
        # Commenter: VIEW + COMMENT (mask=3) on project and sticky, NO EDIT (4)
        await conn.execute(
            text(
                "INSERT INTO role_bindings "
                "(workspace_id, principal_id, role, scope_type, project_id) "
                "VALUES (:ws, :pid, 'VIEWER', 'project', :proj)"
            ),
            {"ws": ws_id, "pid": commenter_id, "proj": proj_id},
        )
        for oid in (proj_id, sticky_id):
            await conn.execute(
                text(
                    "INSERT INTO resource_acl_entries "
                    "(workspace_id, object_id, principal_id, effect, "
                    "capability_mask, created_by_id) "
                    "VALUES (:ws, :oid, :pid, 'ALLOW', 3, :admin)"
                ),
                {"ws": ws_id, "oid": oid, "pid": commenter_id, "admin": member_id},
            )
        # Add DENY mask=6 (COMMENT|EDIT) for a strict VIEW-only ACL caller
        view_only_id = uuid.uuid4()
        await conn.execute(
            text(
                "INSERT INTO principals (id, workspace_id, principal_type, display_name) "
                "VALUES (:id, :ws, 'USER', 'StrictViewOnly')"
            ),
            {"id": view_only_id, "ws": ws_id},
        )
        await conn.execute(
            text(
                "INSERT INTO role_bindings "
                "(workspace_id, principal_id, role, scope_type, project_id) "
                "VALUES (:ws, :pid, 'VIEWER', 'project', :proj)"
            ),
            {"ws": ws_id, "pid": view_only_id, "proj": proj_id},
        )
        for oid in (proj_id, sticky_id):
            await conn.execute(
                text(
                    "INSERT INTO resource_acl_entries "
                    "(workspace_id, object_id, principal_id, effect, "
                    "capability_mask, created_by_id) "
                    "VALUES (:ws, :oid, :pid, 'DENY', 6, :admin)"
                ),
                {"ws": ws_id, "oid": oid, "pid": view_only_id, "admin": member_id},
            )
        await conn.execute(
            text("SELECT rebuild_effective_access_for_workspace(:ws)"),
            {"ws": ws_id},
        )

    router, provider = _make_router("sparkle_fim_ok.yaml", ws_id)
    csrf = _make_csrf()

    async def _post_as(
        p: PrincipalContext,
        surface: str,
        *,
        project_id: str | None = None,
        object_id: str | None = None,
    ) -> Any:  # noqa: ANN401
        app = _make_mock_app(ws_id, session_factory=session_factory, principal=p, router=router)
        payload: dict[str, Any] = {
            "surface": surface,
            "prefix": "hi",
            "suffix": "",
            "client_request_id": str(uuid.uuid4()),
        }
        if project_id is not None:
            payload["project_id"] = project_id
        if object_id is not None:
            payload["object_id"] = object_id
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            cookies={"__Host-kb_csrf": csrf},
        ) as client:
            return await client.post(
                "/api/v1/sparkle/complete", json=payload, headers={"X-CSRF-Token": csrf}
            )

    p_viewer = PrincipalContext(principal_id=viewer_id, workspace_id=ws_id)
    p_strict_view = PrincipalContext(principal_id=view_only_id, workspace_id=ws_id)
    p_commenter = PrincipalContext(principal_id=commenter_id, workspace_id=ws_id)
    p_member = PrincipalContext(principal_id=member_id, workspace_id=ws_id)

    # Strict VIEW-only caller denied with 403 on ALL 5 surfaces (including comment), 0 LLM calls
    for surf in ("doc", "sticky", "summary", "description", "comment"):
        res_v = await _post_as(p_strict_view, surf, project_id=str(proj_id))
        assert res_v.status_code == 403
        assert res_v.json()["code"] == "FORBIDDEN"
    res_v_obj = await _post_as(
        p_strict_view, "sticky", project_id=str(proj_id), object_id=str(sticky_id)
    )
    assert res_v_obj.status_code == 403
    # RBAC VIEWER role (VIEW|COMMENT) is denied 403 on EDIT surfaces, allowed on comment
    assert (await _post_as(p_viewer, "doc", project_id=str(proj_id))).status_code == 403
    assert len(provider.call_log) == 0

    # COMMENTER allowed on comment, denied 403 on EDIT surfaces
    res_c_ok = await _post_as(
        p_commenter, "comment", project_id=str(proj_id), object_id=str(sticky_id)
    )
    assert res_c_ok.status_code == 200
    assert "event: completion\n" in res_c_ok.text
    res_c_deny = await _post_as(
        p_commenter, "sticky", project_id=str(proj_id), object_id=str(sticky_id)
    )
    assert res_c_deny.status_code == 403

    # MEMBER allowed on EDIT and COMMENT, plus project key string lookup
    res_m_key = await _post_as(p_member, "doc", project_id="CAP")
    assert res_m_key.status_code == 200
    res_m_obj = await _post_as(p_member, "sticky", object_id=str(sticky_id))
    assert res_m_obj.status_code == 200

    # CredentialBoundary: mask=1 -> 403, mask=3 comment -> 200, mask=3 doc -> 403, mask=0 -> 404
    p_cb_view = PrincipalContext(
        principal_id=member_id,
        workspace_id=ws_id,
        credential_boundary=CredentialBoundary(
            workspace_allowlist=frozenset({ws_id}),
            project_allowlist=frozenset({proj_id}),
            capability_mask=1,
        ),
    )
    assert (await _post_as(p_cb_view, "doc", project_id=str(proj_id))).status_code == 403

    p_cb_comment = PrincipalContext(
        principal_id=member_id,
        workspace_id=ws_id,
        credential_boundary=CredentialBoundary(
            workspace_allowlist=frozenset({ws_id}),
            project_allowlist=frozenset({proj_id}),
            capability_mask=3,
        ),
    )
    assert (await _post_as(p_cb_comment, "comment", project_id=str(proj_id))).status_code == 200
    assert (await _post_as(p_cb_comment, "doc", project_id=str(proj_id))).status_code == 403

    p_cb_zero = PrincipalContext(
        principal_id=member_id,
        workspace_id=ws_id,
        credential_boundary=CredentialBoundary(capability_mask=0),
    )
    assert (await _post_as(p_cb_zero, "doc", project_id=str(proj_id))).status_code in (403, 404)
    with pytest.raises(ProblemException) as e_zero:
        await verify_sparkle_access(
            SparkleRequest(
                project_id=proj_id, surface="doc", prefix="hi", client_request_id=uuid.uuid4()
            ),
            p_cb_zero,
            session_factory,
        )
    assert e_zero.value.status == 404

    # Unknown project key, wrong workspace, ephemeral project mismatch, object mismatch, empty req
    assert (await _post_as(p_member, "doc", project_id="NOPE")).status_code == 404
    assert (await _post_as(p_member, "doc")).status_code == 404
    assert (
        await _post_as(p_member, "doc", project_id=str(uuid.uuid4()), object_id=str(sticky_id))
    ).status_code == 404

    p_wrong_ws = PrincipalContext(
        principal_id=member_id,
        workspace_id=ws_id,
        credential_boundary=CredentialBoundary(workspace_allowlist=frozenset({uuid.uuid4()})),
    )
    with pytest.raises(ProblemException) as e_wws:
        await verify_sparkle_access(
            SparkleRequest(
                project_id=proj_id, surface="doc", prefix="hi", client_request_id=uuid.uuid4()
            ),
            p_wrong_ws,
            session_factory,
        )
    assert e_wws.value.status == 404

    p_eph = PrincipalContext(
        principal_id=member_id,
        workspace_id=ws_id,
        ephemeral_project_id=uuid.uuid4(),
    )
    assert (await _post_as(p_eph, "doc", project_id=str(proj_id))).status_code == 404


@pytest.mark.asyncio
async def test_sparkle_router_edge_branches() -> None:  # noqa: PLR0915
    """Cover CSRF, 413, 422, 503, disconnect, cancellation, nonce, and session flavors."""
    ws_id = uuid.uuid4()
    uid = uuid.uuid4()
    principal = PrincipalContext(principal_id=uid, workspace_id=ws_id)
    router, _ = _make_router("sparkle_fim_ok.yaml", ws_id)

    # verify_csrf branches
    req0 = Request({"type": "http", "method": "POST", "headers": []})
    with pytest.raises(ProblemException) as e_miss:
        await verify_csrf(req0, None, None)
    assert e_miss.value.code == "CSRF_TOKEN_MISSING"
    with pytest.raises(ProblemException) as e_bad:
        await verify_csrf(req0, "a", "b")
    assert e_bad.value.code == "CSRF_TOKEN_INVALID"
    await verify_csrf(req0, "same", "same")

    # verify_sparkle_access with None session_factory -> 503
    sreq = SparkleRequest(
        project_id=uuid.uuid4(), surface="doc", prefix="hi", client_request_id=uuid.uuid4()
    )
    with pytest.raises(ProblemException) as e_503:
        await verify_sparkle_access(sreq, principal, None)
    assert e_503.value.status == 503

    # verify_sparkle_access with missing project key raising SQLAlchemyError in fallback
    async def _exec_key_err(_s: object, stmt: object, _params: object) -> MagicMock:
        if "resolve_project_id_by_key_or_id" in str(stmt):
            msg = "no fn"
            raise RuntimeError(msg)
        r = MagicMock()
        r.scalar_one_or_none.return_value = None
        return r

    with pytest.raises(ProblemException) as e_nf:
        await verify_sparkle_access(
            SparkleRequest(
                project_id="MISSING", surface="doc", prefix="hi", client_request_id=uuid.uuid4()
            ),
            principal,
            lambda: _make_session_cm(_exec_key_err),
        )
    assert e_nf.value.status == 404

    # verify_sparkle_access factory flavors: direct, .session(), with_in_transaction
    async def _exec_ok(_s: object, stmt: object, _params: object) -> MagicMock:
        r = MagicMock()
        r.scalar_one_or_none.return_value = 1 if "effective_resource_access" in str(stmt) else None
        return r

    class _SessFact:
        def session(self, _ctx: RLSContext) -> object:
            return _make_session_cm(_exec_ok, with_in_transaction=True)

    await verify_sparkle_access(sreq, principal, _SessFact())
    await verify_sparkle_access(sreq, principal, _make_session_cm(_exec_ok))

    # _mint_completion_nonce: no session attr, success, failure
    await _mint_completion_nonce(None, principal, "c1")
    with patch("agent.sparkle.router.mint_sparkle_nonce", new_callable=AsyncMock) as mock_mint:
        await _mint_completion_nonce(_SessFact(), principal, "c1")
        mock_mint.assert_awaited_once()
    with patch(
        "agent.sparkle.router.mint_sparkle_nonce",
        new_callable=AsyncMock,
        side_effect=RuntimeError("nonce fail"),
    ):
        await _mint_completion_nonce(_SessFact(), principal, "c1")

    # 413 (header & streaming) and 422 validation failure
    csrf = _make_csrf()
    app = _make_mock_app(ws_id, session_factory=_SessFact(), principal=principal, router=router)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        cookies={"__Host-kb_csrf": csrf},
    ) as client:
        r_413 = await client.post(
            "/api/v1/sparkle/complete",
            json={
                "project_id": str(uuid.uuid4()),
                "surface": "doc",
                "prefix": "x" * 17000,
                "suffix": "",
                "client_request_id": str(uuid.uuid4()),
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert r_413.status_code == 413
        r_422 = await client.post(
            "/api/v1/sparkle/complete",
            content=b"{bad json",
            headers={"X-CSRF-Token": csrf, "Content-Type": "application/json"},
        )
        assert r_422.status_code == 422

    # Disconnect & CancelledError branches inside complete_sparkle
    body_bytes = (
        b'{"project_id":"'
        + str(uuid.uuid4()).encode()
        + b'","surface":"doc","prefix":"hi","suffix":"","client_request_id":"'
        + str(uuid.uuid4()).encode()
        + b'"}'
    )

    def _stream(chunks: list[bytes]) -> object:
        async def _g() -> AsyncIterator[bytes]:
            for c in chunks:
                yield c

        return _g()

    mreq = MagicMock(spec=Request)
    mreq.headers = {}
    mreq.scope = None
    mreq.app.state.key_material = None
    mreq.app.state.rate_limiter = _FakeRateLimiter()
    mreq.app.state.session_factory = _SessFact()
    mreq.app.state.provider_router = router
    mreq.app.state.air_gap_mode = False
    mreq.stream = MagicMock(side_effect=lambda: _stream([body_bytes]))
    mreq.is_disconnected = AsyncMock(side_effect=[True, True])
    resp_d1 = await complete_sparkle(mreq, principal=principal, _=None)
    assert [c async for c in resp_d1.body_iterator] == []

    mreq.is_disconnected = AsyncMock(side_effect=[False, True])
    resp_d2 = await complete_sparkle(mreq, principal=principal, _=None)
    items_d2 = [c async for c in resp_d2.body_iterator]
    assert len(items_d2) == 1

    # Streaming payload exceeding 16 KiB without Content-Length header
    mreq.stream = MagicMock(side_effect=lambda: _stream([b"a" * 9000, b"b" * 9000]))
    with pytest.raises(ProblemException) as e_stream413:
        await complete_sparkle(mreq, principal=principal, _=None)
    assert e_stream413.value.status == 413

    mreq.stream = MagicMock(side_effect=lambda: _stream([body_bytes]))
    with patch("agent.sparkle.router.run_sparkle_pipeline", side_effect=asyncio.CancelledError):
        resp_c = await complete_sparkle(mreq, principal=principal, _=None)
        with pytest.raises(asyncio.CancelledError):
            async for _ in resp_c.body_iterator:
                pass

    # _enforce_sparkle_rate_limits called cleanly via mock request
    await _enforce_sparkle_rate_limits(mreq, principal)
