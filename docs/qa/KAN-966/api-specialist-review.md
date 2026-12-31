# API Specialist Review: KAN-966 ([SEC-RTIME-001] Scrub Public Share Fields, History, Attachment Links, and Cross-Tenant Analytics Cache)

Verdict: APPROVED
**Reviewer:** backend-architect (Native Custom Subagent)
**Ticket:** KAN-966
**Audited Commit:** `b13439a0495a7af42ac3a24f5e8ba4065549ca09` (Dual-Approved by `backend-architect` + Round-2 `security-engineer`)

## Architectural & Security Verification

1. **Strict Positive Allowlists, Secret Scrubbing, & Unconditional `avatar_url` Omission (`kanban/services/public_share_service.py:915-945, 972-1097, 2712-2877, 3005-3019`; `kanban/api/v1/schemas/public_share.py:394-408, 479-502, 640-659`; `kanban/api/v1/public_shares.py:551-924`):**
   - `_SENSITIVE_DICT_KEYS` blocklist in `_sanitize_cf_dict` is replaced by strict positive allowlists (`_PUBLIC_USER_DICT_KEYS` for principal dicts and `_PUBLIC_DISPLAY_DICT_KEYS` for non-principal option/link dicts). Both dictionary keys and scalar string values run through `_scrub_public_cf_string` (`scrub_text`, `_RE_EMAIL_ADDR` redaction, and disabled-attachment stripping).
   - `avatar_url` is removed from `_PUBLIC_USER_DICT_KEYS` (while retained in `_PRINCIPAL_DICT_MARKERS` so principal-shaped dicts are omitted when `show_assignees=False`) and explicitly rejected at the Pydantic schema boundary via `_FORBIDDEN_PUBLIC_CF_DICT_KEYS`.
   - `_sanitize_history_record` and `list_public_issue_history` pass all emitted history strings, list values, and `actor_display_name` through `_scrub_history_str` / `_scrub_history_payload` (`scrub_text`, email redaction, and attachment URI stripping) while rejecting non-string nested objects.
   - Read-only verification of `kanban/api/v1/public_shares.py` and `kanban/web/src/features/public-share/publicShareApi.ts` confirms every JSON route declares a `ConfigDict(extra="forbid")` `PublicShare*` `response_model` DTO, zero routes emit `avatar_url` or private principal UUIDs, and SPA TypeScript contracts remain backward-compatible.

2. **UTF-8 Byte Caps Across Custom Field Strings, Values, & Issue Aggregates:**
   - Enforces `MAX_PUBLIC_CUSTOM_FIELD_STRING_BYTES` (`16,384` bytes), `MAX_PUBLIC_CUSTOM_FIELD_VALUE_BYTES` (`32,768` bytes), and `MAX_PUBLIC_ISSUE_CUSTOM_FIELDS_BYTES` (`65,536` bytes per issue) at both the service hydration layer (`_truncate_utf8_bytes` without splitting multi-byte UTF-8 codepoints) and the Pydantic schema layer.

3. **Saved-View Same-Project Visibility & Filter UUID Filtering:**
   - `list_public_views` enforces `View.workspace_id == bundle.share.workspace_id`, `View.project_id == bundle.project.id`, `ObjectRecord.project_id == bundle.project.id`, and `View.visibility.in_(("project",))` (excluding private views), intersecting filter UUID arrays strictly against live same-project UUID sets.

4. **Comprehensive `URI-02` Attachment URL Stripping:**
   - `_decode_bounded_html_and_percent` and `_is_attachment_uri` apply bounded HTML-entity and percent decoding, ASCII control-character removal, `urlsplit` extraction on absolute `http(s)://` and protocol-relative `//host/...` URLs, slash/backslash collapse, and `posixpath.normpath` dot-segment normalization across Markdown links/reference links/autolinks, HTML attributes, CSS `url(...)`/`image-set(...)`, and bare URIs.

5. **Tenant- & Policy-Scoped `_PUBLIC_ANALYTICS_CACHE` with Per-Workspace Anti-Eviction & Mutation Invalidation:**
   - Keys `_PUBLIC_ANALYTICS_CACHE` by `(workspace_id, project_id, share_id, policy_hash, query_params)` with `PUBLIC_SHARE_ANALYTICS_CACHE_MAX_ENTRIES_PER_WORKSPACE = 64` and `256`-entry global ceiling, deep-copying cached models and invalidating on update/rotate/revoke/revoke-all.

6. **Non-Superuser `FORCE RLS` Test Coverage & QA Packet Line-Range Audit:**
   - `119 passed` under `-W error` (`96%` coverage on `schemas/public_share.py`, `96%` on `public_share_service.py`, `95%` `TOTAL`).
   - `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `check_no_dashes --all` all exit `0`.
