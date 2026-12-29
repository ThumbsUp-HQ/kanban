# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Read-only PostgreSQL RLS, role, view, and SECURITY DEFINER catalog inspector (KAN-855, KAN-912).

This module belongs to the foundational `database` layer and MUST maintain zero imports
from `kanban`, `mcp`, or `agent`. It excludes the test-only `kb_harness` schema per
`database/AGENTS.md`.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from sqlalchemy import text

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "AUDITED_DB_ROLES",
    "AUDITED_FUNC_SCHEMAS",
    "EXCLUDED_SCHEMAS",
    "EXEMPT_RLS_TABLES",
    "EXPECTED_RLS_GUCS",
    "RlsCatalogSnapshot",
    "RlsExposedViewSnapshot",
    "RlsPolicyEntry",
    "RlsRoleSnapshot",
    "RlsTableSnapshot",
    "SecurityDefinerFuncSnapshot",
    "classify_secret_return_columns",
    "extract_function_return_columns",
    "has_prosrc_auth_guard",
    "inspect_rls_catalog",
    "is_pinned_safe_search_path",
    "parse_security_invoker_reloption",
]

EXEMPT_RLS_TABLES: Final[frozenset[str]] = frozenset({"alembic_version", "link_type_matrix"})
EXCLUDED_SCHEMAS: Final[frozenset[str]] = frozenset({"kb_harness"})
AUDITED_FUNC_SCHEMAS: Final[tuple[str, ...]] = ("public", "kb_auth", "kb_infra")
AUDITED_DB_ROLES: Final[tuple[str, ...]] = (
    "kanban_app",
    "app_rls_reader",
    "kanban_relay",
    "kanban_agent_runtime",
    "kb_auth_owner",
    "kb_infra_owner",
    "kanban_migrator",
)
SAFE_SEARCH_PATH_SCHEMAS: Final[frozenset[str]] = frozenset(
    {"pg_catalog", "public", "kb_auth", "kb_infra"}
)

EXPECTED_RLS_GUCS: Final[tuple[str, ...]] = (
    "app.principal_id",
    "app.workspace_id",
    "app.token_scopes",
    "app.aal_level",
    "app.user_access_hash",
    "app.agent_principal_id",
    "app.ephemeral_project_id",
    "app.credential_workspaces",
    "app.credential_projects",
    "app.credential_capability_mask",
)

_PG_TRUE_SPELLINGS: Final[frozenset[str]] = frozenset({"true", "t", "on", "yes", "y", "1"})
_PG_FALSE_SPELLINGS: Final[frozenset[str]] = frozenset({"false", "f", "off", "of", "no", "n", "0"})
_SECRET_COLUMN_PATTERNS: Final[tuple[str, ...]] = (
    "*_salt",
    "*_secret",
    "*_hash",
    "*_key",
)
_EXACT_SECRET_COLUMN_NAMES: Final[frozenset[str]] = frozenset(
    {"salt", "secret", "password", "api_key", "private_key", "pepper"}
)
_BENIGN_KEY_OR_HASH_NAMES: Final[frozenset[str]] = frozenset(
    {
        "access_hash",
        "advisory_key",
        "attr_key",
        "avatar_storage_key",
        "blob_hash",
        "body_hash",
        "cache_key",
        "canonical_key",
        "chain_hash",
        "chain_head_hash",
        "commit_hash",
        "composite_key",
        "config_key",
        "content_hash",
        "dedup_key",
        "entity_key",
        "field_key",
        "file_hash",
        "foreign_key",
        "group_key",
        "head_hash",
        "header_key",
        "icon_storage_key",
        "idempotency_key",
        "index_key",
        "issue_key",
        "label_key",
        "lock_key",
        "lookup_key",
        "manifest_hash",
        "meta_key",
        "metric_key",
        "natural_key",
        "object_key",
        "partition_key",
        "payload_hash",
        "permission_key",
        "prev_hash",
        "previous_hash",
        "primary_key",
        "project_key",
        "prop_key",
        "public_key",
        "query_hash",
        "routing_key",
        "row_hash",
        "script_hash",
        "setting_key",
        "sort_key",
        "state_key",
        "storage_key",
        "tag_key",
        "tree_hash",
        "user_access_hash",
        "workspace_key",
    }
)
_CIPHERTEXT_PREFIXES: Final[tuple[str, ...]] = ("wrapped_", "encrypted_")
_BENIGN_KEY_SUFFIXES: Final[tuple[str, ...]] = (
    "_storage_key",
    "_metric_key",
    "_project_key",
)
_BOOLEAN_FLAG_PREFIXES: Final[tuple[str, ...]] = ("is_", "has_", "can_read_", "v_can_read_")
_SQL_IDENT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b([a-z_][a-z0-9_]*)\b(?!\s*\.)",
    re.IGNORECASE,
)
_SAFE_GUC_LITERAL_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9_.-]{1,64}$")
_DOLLAR_TAG_RE: Final[re.Pattern[str]] = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$")
_PROSRC_AUTH_GUARD_MARKERS: Final[tuple[str, ...]] = (
    "app_principal_is_active_server_admin(",
    "app_principal_has_role(",
    "app_has_object_capability(",
    "kb_auth_can_access_workspace(",
    "app_current_aal_level(",
)
_PROSRC_AAL2_THRESHOLD_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:>=|<=|<|>)\s*2\b|>\s*1\b",
)
_PROSRC_GUARD_CONTROL_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:if|elsif|when|where|raise|return)\b",
)


@dataclass(frozen=True, slots=True)
class RlsPolicyEntry:
    """Immutable snapshot of a single PostgreSQL `pg_policies` row."""

    schema_name: str
    table_name: str
    policy_name: str
    permissive: bool
    roles: tuple[str, ...]
    cmd: str
    qual: str | None
    with_check: str | None


@dataclass(frozen=True, slots=True)
class RlsTableSnapshot:
    """Immutable RLS, privilege, partition, and column snapshot of a `public` table."""

    schema_name: str
    table_name: str
    relkind: str
    owner_role: str
    row_security_enabled: bool
    force_row_security: bool
    is_partition: bool
    parent_table: str | None
    has_workspace_id: bool
    workspace_id_nullable: bool
    is_exempt: bool
    kanban_app_privileges: tuple[str, ...]
    app_rls_reader_privileges: tuple[str, ...]
    policies: tuple[RlsPolicyEntry, ...]
    kanban_relay_privileges: tuple[str, ...] = ()
    kanban_agent_runtime_privileges: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RlsRoleSnapshot:
    """Immutable privilege and membership snapshot of a PostgreSQL database role."""

    role_name: str
    is_superuser: bool
    can_bypass_rls: bool
    can_create_role: bool
    can_create_db: bool
    member_of: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SecurityDefinerFuncSnapshot:
    """Immutable snapshot of a `SECURITY DEFINER` function across audited schemas."""

    schema_name: str
    func_name: str
    identity_args: str
    owner_role: str
    is_trigger: bool
    proconfig: tuple[str, ...]
    pinned_search_path: bool
    public_can_execute: bool
    execute_roles: tuple[str, ...] = ()
    return_columns: tuple[str, ...] = ()
    secret_return_columns: tuple[str, ...] = ()
    prosrc_has_auth_guard: bool = False


@dataclass(frozen=True, slots=True)
class RlsExposedViewSnapshot:
    """Immutable snapshot of a SQL view or materialized view in `public` checked for RLS bypass."""

    schema_name: str
    view_name: str
    owner_role: str
    owner_bypasses_rls: bool
    security_invoker: bool
    app_accessible: bool
    relkind: str = "v"


@dataclass(frozen=True, slots=True)
class RlsCatalogSnapshot:
    """Complete immutable snapshot of PostgreSQL RLS governance metadata."""

    tables: tuple[RlsTableSnapshot, ...]
    roles: tuple[RlsRoleSnapshot, ...]
    security_definer_functions: tuple[SecurityDefinerFuncSnapshot, ...]
    views: tuple[RlsExposedViewSnapshot, ...] = ()
    expected_gucs: tuple[str, ...] = EXPECTED_RLS_GUCS


def is_pinned_safe_search_path(proconfig: tuple[str, ...] | list[str] | None) -> bool:
    """Return True iff `proconfig` pins `search_path` with `pg_catalog` first and safe schemas."""
    if not proconfig:
        return False
    for entry in proconfig:
        key, sep, raw_val = entry.partition("=")
        if sep != "=" or key.strip().lower() != "search_path":
            continue
        parts = [p.strip().strip('"').strip("'").lower() for p in raw_val.split(",") if p.strip()]
        if not parts or parts[0] != "pg_catalog":
            return False
        return all(p in SAFE_SEARCH_PATH_SCHEMAS for p in parts)
    return False


def parse_security_invoker_reloption(reloptions: Sequence[object] | None) -> bool:
    """Parse PostgreSQL `reloptions` for `security_invoker` boolean spellings fail-closed.

    Accepts standard PostgreSQL true boolean spellings (`true`, `t`, `on`, `yes`, `y`, `1`).
    Returns False when `reloptions` is empty/None, lacks `security_invoker`, contains any
    false spelling (`false`, `f`, `off`, `of`, `no`, `n`, `0`), or carries an unrecognized
    or malformed value.
    """
    if not reloptions:
        return False
    found_true = False
    for raw_entry in reloptions:
        if not isinstance(raw_entry, str):
            return False
        key, sep, raw_val = raw_entry.partition("=")
        norm_key = key.strip().strip('"').lower()
        if norm_key != "security_invoker":
            continue
        if sep != "=":
            return False
        norm_val = raw_val.strip().strip('"').strip("'").lower()
        if norm_val in _PG_FALSE_SPELLINGS or norm_val not in _PG_TRUE_SPELLINGS:
            return False
        found_true = True
    return found_true


def _split_top_level_commas(inner: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    last = 0
    for idx, ch in enumerate(inner):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            parts.append(inner[last:idx].strip())
            last = idx + 1
    tail = inner[last:].strip()
    if tail:
        parts.append(tail)
    return parts


def extract_function_return_columns(
    result_spec: str | None,
    arg_names: Sequence[str] = (),
    arg_modes: Sequence[str] = (),
) -> tuple[str, ...]:
    """Extract normalized output column names from `OUT`/`TABLE` parameters or `TABLE(...)`."""
    cols: list[str] = []
    if arg_names and arg_modes and len(arg_names) == len(arg_modes):
        for name, mode in zip(arg_names, arg_modes, strict=True):
            norm_mode = str(mode).strip().lower()
            norm_name = str(name or "").strip().strip('"').lower()
            if norm_mode in ("o", "b", "t") and norm_name and norm_name not in cols:
                cols.append(norm_name)

    if result_spec:
        stripped = result_spec.strip()
        if stripped.upper().startswith("TABLE(") and stripped.endswith(")"):
            inner = stripped[6:-1]
            for item in _split_top_level_commas(inner):
                tokens = item.split()
                if tokens:
                    col_name = tokens[0].strip().strip('"').lower()
                    if col_name and col_name not in cols:
                        cols.append(col_name)
    return tuple(cols)


def _is_secret_identifier(col_name: str) -> bool:
    norm = col_name.strip().strip('"').lower()
    if not norm or norm in _BENIGN_KEY_OR_HASH_NAMES:
        return False
    if norm.endswith(_BENIGN_KEY_SUFFIXES) or norm.startswith(
        (*_CIPHERTEXT_PREFIXES, *_BOOLEAN_FLAG_PREFIXES)
    ):
        return False
    if norm in _EXACT_SECRET_COLUMN_NAMES:
        return True
    return any(fnmatch.fnmatch(norm, pat) for pat in _SECRET_COLUMN_PATTERNS)


_SELECT_STOP_WORDS: Final[frozenset[str]] = frozenset(
    {"from", "where", "union", "intersect", "except"}
)


def _scan_projection_clause(
    stripped_src: str,
    tokens: list[re.Match[str]],
    start_tok_idx: int,
    clause_word: str,
) -> tuple[str | None, int]:
    """Scan one `SELECT` or `RETURNING` projection list; return `(proj_or_none, next_idx)`."""
    clause_start = tokens[start_tok_idx].end()
    depth = 0
    has_into = False
    end_pos = len(stripped_src)
    stop_words = _SELECT_STOP_WORDS if clause_word == "select" else frozenset()
    scan = start_tok_idx + 1
    while scan < len(tokens):
        tval = tokens[scan].group(0).lower()
        if tval == "(":
            depth += 1
        elif tval == ")":
            if depth == 0:
                end_pos = tokens[scan].start()
                break
            depth -= 1
        elif depth == 0 and tval == "into":
            has_into = True
            if clause_word == "returning":
                end_pos = tokens[scan].start()
                break
        elif depth == 0 and (tval == ";" or tval in stop_words):
            end_pos = tokens[scan].start()
            break
        scan += 1
    if has_into:
        return None, scan + 1
    proj = stripped_src[clause_start:end_pos].strip()
    return (proj or None), scan + 1


def _extract_prosrc_return_projections(stripped_src: str) -> tuple[str, ...]:
    """Extract top-level `SELECT <proj> FROM` (excluding `INTO`) and `RETURNING <proj>` slices."""
    projections: list[str] = []
    tokens = list(re.finditer(r"[A-Za-z_][A-Za-z0-9_]*|[();]", stripped_src))
    idx = 0
    tok_count = len(tokens)
    while idx < tok_count:
        word = tokens[idx].group(0).lower()
        if word not in ("select", "returning"):
            idx += 1
            continue
        proj, idx = _scan_projection_clause(stripped_src, tokens, idx, word)
        if proj is not None:
            projections.append(proj)
    return tuple(projections)


def classify_secret_return_columns(
    return_columns: Sequence[str],
    prosrc: str | None = None,
) -> tuple[str, ...]:
    """Identify secret-named output columns (`*_salt`, `*_secret`, `*_hash`, `*_key`).

    Inspects declared `OUT`/`TABLE` return columns AND all returned `SELECT` / `RETURNING`
    projections in `prosrc` (catching aliased secret columns such as
    `SELECT s.fake_env_decoy_salt AS decoy_val` and multi-column projections containing
    benign `*_hash` / `*_key` identifiers ahead of a secret column).
    """
    matched: list[str] = [
        col.strip().strip('"').lower() for col in return_columns if _is_secret_identifier(col)
    ]
    if prosrc:
        stripped = _strip_sql_comments_outside_quotes(prosrc)
        for projection in _extract_prosrc_return_projections(stripped):
            for ident_match in _SQL_IDENT_RE.finditer(projection):
                cand = ident_match.group(1).lower()
                if _is_secret_identifier(cand) and cand not in matched:
                    matched.append(cand)
    return tuple(dict.fromkeys(matched))


def _is_escape_string_prefix(src: str, quote_idx: int) -> bool:
    if quote_idx <= 0 or src[quote_idx - 1] not in ("e", "E"):
        return False
    if quote_idx == 1:
        return True
    prev_ch = src[quote_idx - 2]
    return not (prev_ch.isalnum() or prev_ch == "_")


def _consume_quoted_sql_literal(
    src: str,
    start_idx: int,
    quote_ch: str,
    *,
    is_escape_str: bool = False,
) -> tuple[str, int] | None:
    buf: list[str] = [quote_ch]
    idx = start_idx + 1
    limit = len(src)
    while idx < limit:
        ch = src[idx]
        if is_escape_str and ch == "\\":
            if idx + 1 >= limit:
                return None
            buf.append(ch)
            buf.append(src[idx + 1])
            idx += 2
            continue
        if ch == quote_ch:
            if idx + 1 < limit and src[idx + 1] == quote_ch:
                buf.append(quote_ch)
                buf.append(quote_ch)
                idx += 2
                continue
            buf.append(quote_ch)
            rendered = "".join(buf)
            if quote_ch == "'":
                inner = rendered[1:-1]
                if not is_escape_str and _SAFE_GUC_LITERAL_RE.fullmatch(inner):
                    return rendered, idx + 1
                return "'<str>'", idx + 1
            return rendered, idx + 1
        buf.append(ch)
        idx += 1
    return None


def _consume_dollar_quoted_literal(src: str, start_idx: int) -> int | None:
    m = _DOLLAR_TAG_RE.match(src, start_idx)
    if m is None:
        return None
    tag = m.group(0)
    close_idx = src.find(tag, m.end())
    if close_idx < 0:
        return None
    return close_idx + len(tag)


def _consume_sql_block_comment(src: str, start_idx: int) -> int | None:
    depth = 1
    idx = start_idx + 2
    limit = len(src)
    while idx < limit and depth > 0:
        if src.startswith("/*", idx):
            depth += 1
            idx += 2
        elif src.startswith("*/", idx):
            depth -= 1
            idx += 2
        else:
            idx += 1
    return idx if depth == 0 else None


def _strip_sql_comments_outside_quotes(prosrc: str) -> str:
    """Strip SQL comments and redact string literals (`'...'`, `E'...'`, `$tag$...$tag$`)."""
    out: list[str] = []
    idx = 0
    limit = len(prosrc)
    while idx < limit:
        if prosrc.startswith("--", idx):
            nl_idx = prosrc.find("\n", idx + 2)
            out.append("\n")
            idx = limit if nl_idx < 0 else nl_idx + 1
            continue
        if prosrc.startswith("/*", idx):
            end_idx = _consume_sql_block_comment(prosrc, idx)
            if end_idx is None:
                return ""
            out.append(" ")
            idx = end_idx
            continue
        ch = prosrc[idx]
        if ch == "$" and _DOLLAR_TAG_RE.match(prosrc, idx) is not None:
            end_idx = _consume_dollar_quoted_literal(prosrc, idx)
            if end_idx is None:
                return ""
            out.append("'<str>'")
            idx = end_idx
            continue
        if ch in ("'", '"'):
            is_esc = ch == "'" and _is_escape_string_prefix(prosrc, idx)
            quoted = _consume_quoted_sql_literal(prosrc, idx, ch, is_escape_str=is_esc)
            if quoted is None:
                return ""
            lit_text, idx = quoted
            out.append(lit_text)
            continue
        out.append(ch)
        idx += 1
    return "".join(out)


def has_prosrc_auth_guard(prosrc: str | None) -> bool:
    """Return True iff uncommented, unquoted function source contains an active auth/AAL2 guard."""
    if not prosrc:
        return False
    stripped = _strip_sql_comments_outside_quotes(prosrc)
    if not stripped:
        return False
    lowered = " ".join(stripped.lower().split())
    if not _PROSRC_GUARD_CONTROL_RE.search(lowered):
        return False
    if any(marker in lowered for marker in _PROSRC_AUTH_GUARD_MARKERS):
        return True
    return (
        "current_setting('app.aal_level'" in lowered
        and bool(_PROSRC_AAL2_THRESHOLD_RE.search(lowered))
        and bool(re.search(r"\b(?:if|elsif|case|raise)\b", lowered))
    )


_TABLES_QUERY: Final[str] = """
SELECT
    n.nspname AS schema_name,
    c.relname AS table_name,
    c.relkind::text AS relkind,
    pg_get_userbyid(c.relowner) AS owner_role,
    c.relrowsecurity AS row_security_enabled,
    c.relforcerowsecurity AS force_row_security,
    c.relispartition AS is_partition,
    parent_cls.relname AS parent_table,
    (col.column_name IS NOT NULL) AS has_workspace_id,
    COALESCE(col.is_nullable = 'YES', FALSE) AS workspace_id_nullable,
    has_table_privilege('kanban_app', c.oid, 'SELECT') AS app_sel,
    has_table_privilege('kanban_app', c.oid, 'INSERT') AS app_ins,
    has_table_privilege('kanban_app', c.oid, 'UPDATE') AS app_upd,
    has_table_privilege('kanban_app', c.oid, 'DELETE') AS app_del,
    has_table_privilege('app_rls_reader', c.oid, 'SELECT') AS rdr_sel,
    has_table_privilege('app_rls_reader', c.oid, 'INSERT') AS rdr_ins,
    has_table_privilege('app_rls_reader', c.oid, 'UPDATE') AS rdr_upd,
    has_table_privilege('app_rls_reader', c.oid, 'DELETE') AS rdr_del,
    has_table_privilege('kanban_relay', c.oid, 'SELECT') AS rel_sel,
    has_table_privilege('kanban_relay', c.oid, 'INSERT') AS rel_ins,
    has_table_privilege('kanban_relay', c.oid, 'UPDATE') AS rel_upd,
    has_table_privilege('kanban_relay', c.oid, 'DELETE') AS rel_del,
    CASE WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_agent_runtime')
         THEN has_table_privilege('kanban_agent_runtime', c.oid, 'SELECT')
         ELSE FALSE
    END AS ag_rt_sel,
    CASE WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_agent_runtime')
         THEN has_table_privilege('kanban_agent_runtime', c.oid, 'INSERT')
         ELSE FALSE
    END AS ag_rt_ins,
    CASE WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_agent_runtime')
         THEN has_table_privilege('kanban_agent_runtime', c.oid, 'UPDATE')
         ELSE FALSE
    END AS ag_rt_upd,
    CASE WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_agent_runtime')
         THEN has_table_privilege('kanban_agent_runtime', c.oid, 'DELETE')
         ELSE FALSE
    END AS ag_rt_del
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pg_inherits inh ON inh.inhrelid = c.oid
LEFT JOIN pg_class parent_cls ON parent_cls.oid = inh.inhparent
LEFT JOIN information_schema.columns col
    ON col.table_schema = n.nspname
   AND col.table_name = c.relname
   AND col.column_name = 'workspace_id'
WHERE n.nspname = 'public'
  AND n.nspname <> 'kb_harness'
  AND c.relkind IN ('r', 'p')
ORDER BY c.relname;
"""

_POLICIES_QUERY: Final[str] = """
SELECT
    schemaname AS schema_name,
    tablename AS table_name,
    policyname AS policy_name,
    (permissive = 'PERMISSIVE') AS is_permissive,
    ARRAY(SELECT r::text FROM unnest(roles) AS r ORDER BY r::text) AS role_names,
    cmd,
    qual,
    with_check
FROM pg_policies
WHERE schemaname = 'public'
  AND schemaname <> 'kb_harness'
ORDER BY tablename, policyname;
"""

_ROLES_QUERY: Final[str] = """
SELECT
    r.rolname AS role_name,
    r.rolsuper AS is_superuser,
    r.rolbypassrls AS can_bypass_rls,
    r.rolcreaterole AS can_create_role,
    r.rolcreatedb AS can_create_db,
    ARRAY(
        SELECT DISTINCT b.rolname
        FROM pg_auth_members m
        JOIN pg_roles b ON b.oid = m.roleid
        WHERE m.member = r.oid
        ORDER BY b.rolname
    ) AS member_of
FROM pg_roles r
WHERE r.rolname IN (
    'kanban_app',
    'app_rls_reader',
    'kanban_relay',
    'kanban_agent_runtime',
    'kb_auth_owner',
    'kb_infra_owner',
    'kanban_migrator'
)
ORDER BY r.rolname;
"""

_SECDEF_QUERY: Final[str] = """
SELECT
    n.nspname AS schema_name,
    p.proname AS func_name,
    pg_get_function_identity_arguments(p.oid) AS identity_args,
    pg_get_function_result(p.oid) AS result_spec,
    pg_get_userbyid(p.proowner) AS owner_role,
    (p.prorettype = 'trigger'::regtype) AS is_trigger,
    COALESCE(p.proconfig, ARRAY[]::text[]) AS proconfig,
    COALESCE(p.proargnames, ARRAY[]::text[]) AS arg_names,
    COALESCE(ARRAY(SELECT m::text FROM unnest(p.proargmodes) AS m), ARRAY[]::text[]) AS arg_modes,
    COALESCE(p.prosrc, '') AS prosrc,
    has_function_privilege('public', p.oid, 'EXECUTE') AS public_can_execute,
    has_function_privilege('kanban_app', p.oid, 'EXECUTE') AS exec_kanban_app,
    has_function_privilege('app_rls_reader', p.oid, 'EXECUTE') AS exec_app_rls_reader,
    has_function_privilege('kanban_relay', p.oid, 'EXECUTE') AS exec_kanban_relay,
    CASE WHEN EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_agent_runtime')
         THEN has_function_privilege('kanban_agent_runtime', p.oid, 'EXECUTE')
         ELSE FALSE
    END AS exec_kanban_agent_runtime,
    has_function_privilege('kb_auth_owner', p.oid, 'EXECUTE') AS exec_kb_auth_owner,
    has_function_privilege('kb_infra_owner', p.oid, 'EXECUTE') AS exec_kb_infra_owner,
    has_function_privilege('kanban_migrator', p.oid, 'EXECUTE') AS exec_kanban_migrator
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE p.prosecdef
  AND n.nspname IN ('public', 'kb_auth', 'kb_infra')
  AND n.nspname <> 'kb_harness'
ORDER BY n.nspname, p.proname, pg_get_function_identity_arguments(p.oid);
"""

_VIEWS_QUERY: Final[str] = """
SELECT
    n.nspname AS schema_name,
    c.relname AS view_name,
    c.relkind::text AS relkind,
    r.rolname AS owner_role,
    EXISTS (
        WITH RECURSIVE role_tree(oid) AS (
            SELECT r.oid
            UNION
            SELECT m.roleid
            FROM pg_auth_members m
            JOIN role_tree rt ON rt.oid = m.member
        )
        SELECT 1
        FROM role_tree rt
        JOIN pg_roles pr ON pr.oid = rt.oid
        WHERE pr.rolsuper OR pr.rolbypassrls
    ) AS owner_bypasses_rls,
    COALESCE(c.reloptions, ARRAY[]::text[]) AS reloptions,
    (
        has_table_privilege('kanban_app', c.oid, 'SELECT')
        OR has_table_privilege('app_rls_reader', c.oid, 'SELECT')
        OR has_table_privilege('kanban_relay', c.oid, 'SELECT')
        OR (
            EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_agent_runtime')
            AND has_table_privilege('kanban_agent_runtime', c.oid, 'SELECT')
        )
    ) AS app_accessible
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_roles r ON r.oid = c.relowner
WHERE n.nspname = 'public'
  AND n.nspname <> 'kb_harness'
  AND c.relkind IN ('v', 'm')
ORDER BY c.relname;
"""


def _collect_privs(
    row: dict[str, object],
    prefix: str,
) -> tuple[str, ...]:
    privs: list[str] = []
    for suffix, label in (
        ("sel", "SELECT"),
        ("ins", "INSERT"),
        ("upd", "UPDATE"),
        ("del", "DELETE"),
    ):
        if bool(row.get(f"{prefix}_{suffix}")):
            privs.append(label)
    return tuple(privs)


def _collect_exec_roles(row: dict[str, object]) -> tuple[str, ...]:
    roles: list[str] = []
    if bool(row.get("public_can_execute")):
        roles.append("public")
    roles.extend(role_name for role_name in AUDITED_DB_ROLES if bool(row.get(f"exec_{role_name}")))
    return tuple(roles)


async def inspect_rls_catalog(session: AsyncSession) -> RlsCatalogSnapshot:
    """Inspect live PostgreSQL catalog metadata for RLS policies, roles, views, and SECDEFs."""
    conn = await session.connection()

    pol_rows = (await conn.execute(text(_POLICIES_QUERY))).mappings().all()
    policies_by_table: dict[str, list[RlsPolicyEntry]] = {}
    for pr in pol_rows:
        schema_name = str(pr["schema_name"])
        if schema_name in EXCLUDED_SCHEMAS:  # pragma: no cover - guarded by SQL WHERE
            continue
        tbl_name = str(pr["table_name"])
        entry = RlsPolicyEntry(
            schema_name=schema_name,
            table_name=tbl_name,
            policy_name=str(pr["policy_name"]),
            permissive=bool(pr["is_permissive"]),
            roles=tuple(str(r) for r in (pr["role_names"] or ())),
            cmd=str(pr["cmd"]),
            qual=str(pr["qual"]) if pr["qual"] is not None else None,
            with_check=str(pr["with_check"]) if pr["with_check"] is not None else None,
        )
        policies_by_table.setdefault(tbl_name, []).append(entry)

    tbl_rows = (await conn.execute(text(_TABLES_QUERY))).mappings().all()
    tables: list[RlsTableSnapshot] = []
    for tr in tbl_rows:
        row_dict = dict(tr)
        tbl_name = str(row_dict["table_name"])
        tables.append(
            RlsTableSnapshot(
                schema_name=str(row_dict["schema_name"]),
                table_name=tbl_name,
                relkind=str(row_dict["relkind"]),
                owner_role=str(row_dict["owner_role"]),
                row_security_enabled=bool(row_dict["row_security_enabled"]),
                force_row_security=bool(row_dict["force_row_security"]),
                is_partition=bool(row_dict["is_partition"]),
                parent_table=(
                    str(row_dict["parent_table"]) if row_dict["parent_table"] is not None else None
                ),
                has_workspace_id=bool(row_dict["has_workspace_id"]),
                workspace_id_nullable=bool(row_dict["workspace_id_nullable"]),
                is_exempt=tbl_name in EXEMPT_RLS_TABLES,
                kanban_app_privileges=_collect_privs(row_dict, "app"),
                app_rls_reader_privileges=_collect_privs(row_dict, "rdr"),
                policies=tuple(policies_by_table.get(tbl_name, ())),
                kanban_relay_privileges=_collect_privs(row_dict, "rel"),
                kanban_agent_runtime_privileges=_collect_privs(row_dict, "ag_rt"),
            )
        )

    role_rows = (await conn.execute(text(_ROLES_QUERY))).mappings().all()
    roles = tuple(
        RlsRoleSnapshot(
            role_name=str(rr["role_name"]),
            is_superuser=bool(rr["is_superuser"]),
            can_bypass_rls=bool(rr["can_bypass_rls"]),
            can_create_role=bool(rr["can_create_role"]),
            can_create_db=bool(rr["can_create_db"]),
            member_of=tuple(str(m) for m in (rr["member_of"] or ())),
        )
        for rr in role_rows
    )

    secdef_rows = (await conn.execute(text(_SECDEF_QUERY))).mappings().all()
    secdef_funcs: list[SecurityDefinerFuncSnapshot] = []
    for sr in secdef_rows:
        sr_dict = dict(sr)
        proconfig_tuple = tuple(str(c) for c in (sr["proconfig"] or ()))
        arg_names = tuple(str(a or "") for a in (sr["arg_names"] or ()))
        arg_modes = tuple(str(m or "") for m in (sr["arg_modes"] or ()))
        result_spec = str(sr["result_spec"]) if sr["result_spec"] is not None else None
        prosrc = str(sr["prosrc"] or "")
        ret_cols = extract_function_return_columns(result_spec, arg_names, arg_modes)
        secret_cols = classify_secret_return_columns(ret_cols, prosrc)
        secdef_funcs.append(
            SecurityDefinerFuncSnapshot(
                schema_name=str(sr["schema_name"]),
                func_name=str(sr["func_name"]),
                identity_args=str(sr["identity_args"]),
                owner_role=str(sr["owner_role"]),
                is_trigger=bool(sr["is_trigger"]),
                proconfig=proconfig_tuple,
                pinned_search_path=is_pinned_safe_search_path(proconfig_tuple),
                public_can_execute=bool(sr["public_can_execute"]),
                execute_roles=_collect_exec_roles(sr_dict),
                return_columns=ret_cols,
                secret_return_columns=secret_cols,
                prosrc_has_auth_guard=has_prosrc_auth_guard(prosrc),
            )
        )

    view_rows = (await conn.execute(text(_VIEWS_QUERY))).mappings().all()
    views = tuple(
        RlsExposedViewSnapshot(
            schema_name=str(vr["schema_name"]),
            view_name=str(vr["view_name"]),
            owner_role=str(vr["owner_role"]),
            owner_bypasses_rls=bool(vr["owner_bypasses_rls"]),
            security_invoker=parse_security_invoker_reloption(
                tuple(str(opt) for opt in (vr["reloptions"] or ()))
            ),
            app_accessible=bool(vr["app_accessible"]),
            relkind=str(vr["relkind"]),
        )
        for vr in view_rows
    )

    return RlsCatalogSnapshot(
        tables=tuple(tables),
        roles=roles,
        security_definer_functions=tuple(secdef_funcs),
        views=views,
        expected_gucs=EXPECTED_RLS_GUCS,
    )
