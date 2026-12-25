# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""RLS context and catalog inspection package."""

from database.rls.catalog_inspector import (
    AUDITED_FUNC_SCHEMAS,
    EXCLUDED_SCHEMAS,
    EXEMPT_RLS_TABLES,
    EXPECTED_RLS_GUCS,
    RlsCatalogSnapshot,
    RlsExposedViewSnapshot,
    RlsPolicyEntry,
    RlsRoleSnapshot,
    RlsTableSnapshot,
    SecurityDefinerFuncSnapshot,
    inspect_rls_catalog,
    is_pinned_safe_search_path,
)
from database.rls.context import (
    RLSContext,
    RLSContextError,
    RLSRoleViolationError,
    UnboundRLSSessionError,
    bind_rls_context,
    next_rls_tx_epoch,
)

__all__ = [
    "AUDITED_FUNC_SCHEMAS",
    "EXCLUDED_SCHEMAS",
    "EXEMPT_RLS_TABLES",
    "EXPECTED_RLS_GUCS",
    "RLSContext",
    "RLSContextError",
    "RLSRoleViolationError",
    "RlsCatalogSnapshot",
    "RlsExposedViewSnapshot",
    "RlsPolicyEntry",
    "RlsRoleSnapshot",
    "RlsTableSnapshot",
    "SecurityDefinerFuncSnapshot",
    "UnboundRLSSessionError",
    "bind_rls_context",
    "inspect_rls_catalog",
    "is_pinned_safe_search_path",
    "next_rls_tx_epoch",
]
