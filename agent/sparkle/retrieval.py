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
"""Sparkle FIM RLS-pinned 18ms context retrieval engine."""

from __future__ import annotations

import hashlib
import logging
import secrets
from typing import TYPE_CHECKING, Any, Final, Literal
from uuid import UUID  # noqa: TC003  # Type annotation on project_id parameter

from sqlalchemy import text

from agent.embeddings.indexer import chunk_markdown
from database.rls.context import RLSContext, _build_rls_bind_stmt_and_params, bind_rls_context
from kanban.security.scrubber import outbound_secret_scrubber

if TYPE_CHECKING:
    from collections.abc import Sequence

    from kanban.api.deps import PrincipalContext

__all__ = ["retrieve_context"]

_logger = logging.getLogger(__name__)

RetrievalStatus = Literal["ok", "timeout", "empty", "skipped"]

_MAX_SNIPPET_CHARS: Final[int] = 400
_STATEMENT_TIMEOUT_SETTING: Final[str] = "SET LOCAL statement_timeout = '18ms'"
_AAL_LEVEL_MFA: Final[int] = 2


def _to_rls_context(principal_ctx: PrincipalContext | RLSContext) -> RLSContext:
    """Normalize PrincipalContext or RLSContext into a read-only RLSContext."""
    if isinstance(principal_ctx, RLSContext):
        if principal_ctx.read_only:
            return principal_ctx
        return RLSContext(
            principal_id=principal_ctx.principal_id,
            workspace_id=principal_ctx.workspace_id,
            token_scopes=principal_ctx.token_scopes,
            aal_level=principal_ctx.aal_level,
            user_access_hash=principal_ctx.user_access_hash,
            agent_principal_id=principal_ctx.agent_principal_id,
            ephemeral_project_id=principal_ctx.ephemeral_project_id,
            read_only=True,
            credential_workspaces=principal_ctx.credential_workspaces,
            credential_projects=principal_ctx.credential_projects,
            credential_capability_mask=principal_ctx.credential_capability_mask,
            credential_boundary=principal_ctx.credential_boundary,
        )

    user_access_hash = getattr(principal_ctx, "user_access_hash", None)
    scopes = tuple(getattr(principal_ctx, "token_scopes", ()))
    if user_access_hash is None:
        scopes_str = ",".join(sorted(scopes))
        raw = f"{principal_ctx.workspace_id}:{principal_ctx.principal_id}:{scopes_str}".encode()
        user_access_hash = hashlib.sha256(raw).digest()

    boundary = getattr(principal_ctx, "credential_boundary", None)
    scoped_proj = getattr(principal_ctx, "scoped_project_id", None)
    cred_projects: tuple[UUID, ...] = ()
    if boundary is None and scoped_proj is not None:
        cred_projects = (scoped_proj,)

    raw_aal = getattr(principal_ctx, "aal_level", 1)
    aal: Literal[1, 2] = 2 if raw_aal == _AAL_LEVEL_MFA else 1
    return RLSContext(
        principal_id=principal_ctx.principal_id,
        workspace_id=principal_ctx.workspace_id,
        token_scopes=scopes,
        aal_level=aal,
        user_access_hash=user_access_hash,
        agent_principal_id=getattr(principal_ctx, "agent_principal_id", None),
        ephemeral_project_id=getattr(principal_ctx, "ephemeral_project_id", None),
        read_only=True,
        credential_projects=cred_projects,
        credential_boundary=boundary,
    )


def _format_vector_literal(vector: Sequence[float]) -> str:
    """Format float sequence into a PostgreSQL pgvector literal."""
    return "[" + ",".join(f"{x:.6f}" for x in vector) + "]"


def _is_timeout_error(exc: Exception) -> bool:
    """Detect PostgreSQL statement_timeout or QueryCanceled conditions."""
    name = exc.__class__.__name__
    if "QueryCanceled" in name or "Timeout" in name:
        return True
    orig = getattr(exc, "orig", None)
    if orig is not None:
        orig_name = orig.__class__.__name__
        if "QueryCanceled" in orig_name or "Timeout" in orig_name:
            return True
        sqlstate = getattr(orig, "sqlstate", None)
        if sqlstate == "57014":  # query_canceled
            return True
    msg = str(exc).lower()
    return "query_canceled" in msg or "canceling statement due to statement timeout" in msg


def _is_context_scope_allowed(rls_ctx: RLSContext, project_id: UUID) -> bool:
    """Enforce scoped credential and ephemeral project boundaries before DB retrieval."""
    if rls_ctx.ephemeral_project_id is not None and project_id != rls_ctx.ephemeral_project_id:
        return False
    if rls_ctx.credential_workspaces and rls_ctx.workspace_id not in rls_ctx.credential_workspaces:
        return False
    if rls_ctx.credential_projects and project_id not in rls_ctx.credential_projects:
        return False
    return not (
        rls_ctx.credential_capability_mask is not None
        and (rls_ctx.credential_capability_mask & 1) != 1
    )


async def retrieve_context(  # noqa: C901, PLR0912, PLR0915  # Database transaction and base-table dispatch
    *,
    project_id: UUID,
    query_vector: Sequence[float],
    principal_ctx: PrincipalContext | RLSContext,
    session_factory: Any,  # noqa: ANN401
    delimiter_hex: str | None = None,
) -> tuple[list[str], RetrievalStatus]:
    """Retrieve nearest context chunks under app_rls_reader within an 18ms budget.

    Security invariants:
    1. Dedicated connection executing as least-privilege role app_rls_reader.
    2. Enforces SET LOCAL TRANSACTION READ ONLY.
    3. Enforces SET LOCAL statement_timeout = '18ms'.
    4. Binds full canonical RLS context (including credential_boundary, ephemeral_project_id,
       agent_principal_id, and user_access_hash) strictly from verified principal_ctx.
    5. Queries object_embeddings filtered by project_id and app_has_object_capability(object_id, 1).
    6. Resolves text content through RLS-protected base tables (issues, docs, stickies, pages).
    7. Catches query timeouts (statement_timeout / 57014), continuing gracefully
       with zero snippets and status 'timeout'.
    8. Scrubs full raw chunk with outbound_secret_scrubber BEFORE capping at
       400 characters so secrets straddling slice boundaries are redacted,
       and wraps in per-request random delimiters <<<UNTRUSTED_CONTEXT_<16 hex>>>>.

    Returns:
        Tuple of (formatted_snippets, retrieval_status).

    """
    if session_factory is None:
        return [], "skipped"

    rls_ctx = _to_rls_context(principal_ctx)
    if not _is_context_scope_allowed(rls_ctx, project_id):
        return [], "skipped"

    token = delimiter_hex if delimiter_hex is not None else secrets.token_hex(8)
    delimiter = f"<<<UNTRUSTED_CONTEXT_{token}>>>"

    # Acquire session instance from factory or callable
    sessionmaker_method = getattr(session_factory, "sessionmaker", None)
    if callable(sessionmaker_method):
        session_cm = sessionmaker_method()
    elif callable(session_factory):
        session_cm = session_factory()
    else:
        session_cm = session_factory

    snippets: list[str] = []

    try:
        async with session_cm as session, session.begin():
            session.info["_binding_in_progress"] = True
            try:
                # Enforce role boundary and read-only 18ms execution constraints
                await session.execute(text("SET LOCAL ROLE app_rls_reader"))
                await session.execute(text("SET LOCAL TRANSACTION READ ONLY"))
                await session.execute(text(_STATEMENT_TIMEOUT_SETTING))

                # Bind canonical RLS context strictly from principal_ctx
                if hasattr(session, "in_transaction"):
                    await bind_rls_context(session, rls_ctx)
                else:
                    stmt_bind, params_bind = _build_rls_bind_stmt_and_params(rls_ctx)
                    await session.execute(stmt_bind, params_bind)
                    session.info["rls_bound"] = True
                    session.info["rls_context"] = rls_ctx
            finally:
                session.info.pop("_binding_in_progress", None)

            # Enable hnsw.iterative_scan for pgvector RLS recall with safe fallback
            try:
                async with session.begin_nested():
                    await session.execute(text("SET LOCAL hnsw.iterative_scan = 'relaxed_order'"))
            except Exception:  # noqa: BLE001, S110
                pass

            # Query nearest embeddings in same project
            q_literal = _format_vector_literal(query_vector)
            knn_stmt = text(
                "SELECT object_id, CAST(object_type AS text) AS obj_type, chunk_index "
                "FROM object_embeddings "
                "WHERE project_id = :proj_id "
                "  AND app_has_object_capability(object_id, 1) "
                "ORDER BY embedding <=> CAST(:query_vec AS vector) "
                "LIMIT 4"
            )
            result = await session.execute(
                knn_stmt,
                {"proj_id": project_id, "query_vec": q_literal},
            )
            rows = result.fetchall()

            # Fetch chunk content through RLS-protected base tables
            for row in rows:
                obj_id: UUID = row[0]
                obj_type: str = str(row[1]).lower()
                chunk_idx: int = int(row[2])

                table_query = None
                if obj_type in ("issue", "issues"):
                    table_query = text("SELECT description_markdown FROM issues WHERE id = :id")
                elif obj_type in ("doc", "docs"):
                    table_query = text("SELECT body_markdown FROM docs WHERE id = :id")
                elif obj_type in ("sticky", "stickies"):
                    table_query = text("SELECT body_markdown FROM stickies WHERE id = :id")
                elif obj_type in ("page", "pages"):
                    table_query = text("SELECT body_markdown FROM pages WHERE id = :id")

                if table_query is None:
                    continue

                base_res = await session.execute(table_query, {"id": obj_id})
                raw_markdown = base_res.scalar_one_or_none()
                if not raw_markdown:
                    continue

                chunks = chunk_markdown(raw_markdown)
                if 0 <= chunk_idx < len(chunks):
                    raw_chunk = chunks[chunk_idx]
                    scrub_result = outbound_secret_scrubber(raw_chunk)
                    snippet_text = scrub_result.text[:_MAX_SNIPPET_CHARS]
                    snippets.append(f"{delimiter}\n{snippet_text}\n{delimiter}")

    # Fail closed with zero snippets on timeouts, driver cancellations, or RLS
    # binding errors so Sparkle never queries without bound RLS context while
    # preserving graceful empty degradation required by callers/tests.
    except Exception as exc:  # noqa: BLE001
        if _is_timeout_error(exc):
            _logger.info("Sparkle context retrieval statement_timeout triggered (18ms budget)")
            return [], "timeout"
        _logger.warning("Sparkle context retrieval error (%s): %s", type(exc).__name__, exc)
        return [], "empty"

    status: RetrievalStatus = "ok" if snippets else "empty"
    return snippets, status
