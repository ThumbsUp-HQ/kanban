"""RLS session binding, context management, and fail-closed security guards."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import ORMExecuteState, Session, SessionTransaction

from database.rls.context import (
    RLSContext,
    RLSContextError,
    RLSRoleViolationError,
    UnboundRLSSessionError,
    bind_rls_context,
    bind_rls_context_sync,
    next_rls_tx_epoch,
)

__all__ = [
    "RLSAsyncSession",
    "RLSContext",
    "RLSContextError",
    "RLSRoleViolationError",
    "RLSSessionFactory",
    "RLSSyncSession",
    "UnboundRLSSessionError",
    "bind_rls_context",
    "create_rls_engine",
    "next_rls_tx_epoch",
]


class RLSSyncSession(Session):
    """Internal synchronous Session subclass with RLS event enforcement."""


class RLSAsyncSession(AsyncSession):
    """Asynchronous session subclass enforcing RLS context binding."""

    sync_session_class = RLSSyncSession


def _do_orm_execute(orm_execute_state: ORMExecuteState) -> None:
    session = orm_execute_state.session
    if session.info.get("_binding_in_progress", False):
        return
    if (
        not session.info.get("rls_bound", False)
        and session.info.get("rls_managed_session", False)
        and not session.in_transaction()
    ):
        # Mid-session commit()/rollback() clears rls_bound; checking out a connection
        # starts a new transaction so after_begin -> _rebind_on_begin binds GUCs once.
        session.connection()
    if not session.info.get("rls_bound", False):
        msg = (
            "Executing query on unbound RLS session is forbidden. "
            "Bind RLS context with bind_rls_context(session, ctx) inside an active transaction."
        )
        raise UnboundRLSSessionError(msg)


def _after_nested_begin(
    session: Session,
    transaction: SessionTransaction,
) -> None:
    if transaction.parent is not None:
        snapshots = session.info.setdefault("_rls_savepoint_snapshots", {})
        if isinstance(snapshots, dict):
            snapshots[id(transaction)] = (
                bool(session.info.get("rls_bound", False)),
                session.info.get("rls_context"),
                session.info.get("rls_tx_epoch"),
            )


def _after_soft_rollback(session: Session, previous_transaction: SessionTransaction) -> None:
    if previous_transaction.parent is None:
        return
    snapshots = session.info.get("_rls_savepoint_snapshots")
    snap = snapshots.pop(id(previous_transaction), None) if isinstance(snapshots, dict) else None
    if snap is None:
        ended_snaps = session.info.get("_rls_ended_sp_snaps")
        if isinstance(ended_snaps, dict):
            snap = ended_snaps.pop(id(previous_transaction), None)
    if snap is None:
        return
    prev_bound, prev_ctx, prev_epoch = snap
    cur_bound = bool(session.info.get("rls_bound", False))
    if session.info.get("rls_tx_epoch") != prev_epoch or cur_bound != prev_bound:
        # Rotate epoch on nested rollback so witnesses minted under rolled-back
        # elevated GUCs cannot survive in the outer transaction; fail closed to
        # unbound when the outer transaction had no RLS binding.
        if not prev_bound or prev_ctx is None:
            session.info.pop("rls_bound", None)
            session.info.pop("rls_context", None)
            session.info.pop("rls_tx_epoch", None)
        else:
            session.info["rls_bound"] = True
            session.info["rls_context"] = prev_ctx
            session.info["rls_tx_epoch"] = next_rls_tx_epoch()


def _after_transaction_end(session: Session, transaction: SessionTransaction) -> None:
    if transaction.parent is None:
        session.info.pop("rls_bound", None)
        session.info.pop("rls_context", None)
        session.info.pop("rls_tx_epoch", None)
        session.info.pop("_rls_savepoint_snapshots", None)
        session.info.pop("_rls_ended_sp_snaps", None)
        session.info.pop("witness_request_id", None)
    else:
        snapshots = session.info.get("_rls_savepoint_snapshots")
        if isinstance(snapshots, dict):
            snap = snapshots.pop(id(transaction), None)
            if snap is not None:
                # SQLAlchemy emits after_transaction_end before after_soft_rollback;
                # retain ended nested snapshots keyed by transaction id for rollback matching.
                ended_snaps = session.info.setdefault("_rls_ended_sp_snaps", {})
                if isinstance(ended_snaps, dict):
                    ended_snaps[id(transaction)] = snap


event.listen(RLSSyncSession, "do_orm_execute", _do_orm_execute)
event.listen(RLSSyncSession, "after_transaction_create", _after_nested_begin)
event.listen(RLSSyncSession, "after_soft_rollback", _after_soft_rollback)
event.listen(RLSSyncSession, "after_transaction_end", _after_transaction_end)


def create_rls_engine(
    dsn: str,
    *,
    pool_size: int = 10,
    max_overflow: int = 10,
    **kwargs: Any,  # noqa: ANN401
) -> AsyncEngine:
    """Create an AsyncEngine configured for RLS connection management."""
    return create_async_engine(
        dsn,
        pool_size=pool_size,
        max_overflow=max_overflow,
        **kwargs,
    )


class RLSSessionFactory:
    """Factory producing RLS-bound AsyncSessions with fail-closed security guards."""

    def __init__(self, engine: AsyncEngine) -> None:
        """Initialize session factory with an AsyncEngine."""
        self._engine = engine
        self._sessionmaker: async_sessionmaker[RLSAsyncSession] = async_sessionmaker(
            engine,
            class_=RLSAsyncSession,
            expire_on_commit=False,
        )

    @property
    def engine(self) -> AsyncEngine:
        """The underlying database engine."""
        return self._engine

    @property
    def sessionmaker(self) -> async_sessionmaker[RLSAsyncSession]:
        """The async sessionmaker bound to RLSAsyncSession."""
        return self._sessionmaker

    @classmethod
    def create_rls_engine(
        cls,
        dsn: str,
        *,
        pool_size: int = 10,
        max_overflow: int = 10,
        **kwargs: Any,  # noqa: ANN401
    ) -> AsyncEngine:
        """Create an AsyncEngine via classmethod."""
        return create_rls_engine(dsn, pool_size=pool_size, max_overflow=max_overflow, **kwargs)

    _FORBIDDEN_INHERITED_ROLES: frozenset[str] = frozenset(
        {
            "agent-runtime",
            "kanban_agent_runtime",
            "kb_auth_owner",
            "kb_infra_owner",
            "kanban_migrator",
            "kanban_relay",
        }
    )

    async def verify_non_bypass_role(self) -> None:
        """Verify connection role (and inherited roles) lacks SUPERUSER/BYPASSRLS/CREATEROLE."""
        async with self._engine.connect() as conn:
            result = await conn.execute(
                text(
                    "WITH RECURSIVE role_memberships AS ("
                    "    SELECT r.oid, r.rolname, r.rolsuper, r.rolbypassrls, r.rolcreaterole"
                    "    FROM pg_roles r"
                    "    WHERE r.rolname = current_user"
                    "    UNION"
                    "    SELECT p.oid, p.rolname, p.rolsuper, p.rolbypassrls, p.rolcreaterole"
                    "    FROM pg_roles p"
                    "    JOIN pg_auth_members am ON am.roleid = p.oid"
                    "    JOIN role_memberships rm ON rm.oid = am.member"
                    ") "
                    "SELECT rolname, rolsuper, rolbypassrls, rolcreaterole "
                    "FROM role_memberships "
                    "ORDER BY (rolname = current_user) DESC, rolname"
                )
            )
            rows = result.all()
            if not rows:
                msg = "Could not verify current_user privileges in pg_roles; failing closed."
                raise RLSRoleViolationError(msg)
            current_role_name = str(rows[0][0])
            for rolname, rolsuper, rolbypassrls, rolcreaterole in rows:
                is_super = bool(rolsuper)
                is_bypass = bool(rolbypassrls)
                is_createrole = bool(rolcreaterole)
                is_forbidden_inherited = (
                    str(rolname) != current_role_name
                    and str(rolname) in self._FORBIDDEN_INHERITED_ROLES
                )
                if is_super or is_bypass or is_createrole or is_forbidden_inherited:
                    msg = (
                        f"Database role has bypass privileges via {str(rolname)!r} "
                        f"(rolsuper={is_super}, rolbypassrls={is_bypass}, "
                        f"rolcreaterole={is_createrole}). Production queries must run under "
                        "a non-bypass role such as kanban_app."
                    )
                    raise RLSRoleViolationError(msg)

    @asynccontextmanager
    async def session(self, ctx: RLSContext) -> AsyncIterator[RLSAsyncSession]:
        """Async context manager yielding an RLS-bound session inside a transaction."""
        sess = self._sessionmaker()
        sess.info["rls_managed_session"] = True

        def _rebind_on_begin(
            sync_sess: Session,
            trans: SessionTransaction,
            conn: Any,  # noqa: ANN401
        ) -> None:
            # Only bind on top-level transaction begin; SAVEPOINTs (begin_nested)
            # inherit the active transaction's GUCs without clobbering scoped overrides.
            if trans.parent is not None:
                return
            sync_sess.info.pop("rls_bound", None)
            sync_sess.info.pop("rls_context", None)
            sync_sess.info.pop("rls_tx_epoch", None)
            sync_sess.info.pop("_rls_savepoint_snapshots", None)
            sync_sess.info.pop("_rls_ended_sp_snaps", None)
            sync_sess.info.pop("witness_request_id", None)
            if conn is None:
                return
            sync_sess.info["_binding_in_progress"] = True
            try:
                bind_rls_context_sync(conn, ctx)
            finally:
                sync_sess.info.pop("_binding_in_progress", None)
            sync_sess.info["rls_bound"] = True
            sync_sess.info["rls_context"] = ctx
            conn_info = getattr(conn, "info", None)
            conn_epoch = conn_info.get("rls_tx_epoch") if isinstance(conn_info, dict) else None
            sync_sess.info["rls_tx_epoch"] = (
                conn_epoch
                if isinstance(conn_epoch, int) and not isinstance(conn_epoch, bool)
                else next_rls_tx_epoch()
            )

        event.listen(sess.sync_session, "after_begin", _rebind_on_begin)
        try:
            await sess.begin()
            await sess.connection()
            if not sess.info.get("rls_bound", False):
                msg = "Failed to bind RLS context on managed session transaction begin."
                raise UnboundRLSSessionError(msg)
            try:
                yield sess
            except BaseException:
                if sess.in_transaction():
                    await sess.rollback()
                raise
            else:
                if sess.in_transaction():
                    await sess.commit()
        finally:
            event.remove(sess.sync_session, "after_begin", _rebind_on_begin)
            sess.info.pop("rls_managed_session", None)
            sess.info.pop("rls_bound", None)
            sess.info.pop("rls_context", None)
            sess.info.pop("rls_tx_epoch", None)
            sess.info.pop("_rls_savepoint_snapshots", None)
            sess.info.pop("_rls_ended_sp_snaps", None)
            sess.info.pop("witness_request_id", None)
            await sess.close()
