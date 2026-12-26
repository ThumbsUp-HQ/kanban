# API & Backend Architecture Specialist Gate Review: KAN-879

- **Ticket:** `KAN-879` (`[KB-MCP-AX-03] Unify 3-Tier Issue LOD Projection, Trim Redundant Metadata, Inline Agent Workpad & Format Compact Comments in read_ticket`)
- **Reviewed Commit:** `fb5063384bbd8da72bb3f63b92f665e047800fe2` (remediated from `1b02d76c7f71aa402b99370e6f1746289d776b8c`)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-879-6c8fe1e8`
- **Reviewer:** `backend-architect` (Native Custom Subagent)

---

## 1. Executive Summary

Both QA proof-packet formatting items raised on `1b02d76c7f71aa402b99370e6f1746289d776b8c` have been resolved cleanly in `fb5063384bbd8da72bb3f63b92f665e047800fe2`:

1. **`docs/qa/KAN-879/message-to-reality-checker.md`:** Opens with `## Turn-1 Primary Source Files` listing all 5 primary source files (`mcp/lod.py`, `mcp/surfaces/agent/read_ticket.py`, `mcp/surfaces/agent/__init__.py`, `mcp/surfaces/agent/update_ticket.py`, `mcp/bench/token_benchmark.py`) with bounded `L<start>-L<end>` ranges inside actual file lengths.
2. **`docs/qa/KAN-879/changed-files-manifest.txt`:** Contains strictly canonical `<64-hex>  <repo_relpath>` entries with zero Markdown header lines.

The implementation meets all token-efficiency, 3-tier LOD projection, short-ETag CAS safety, secret-scrubbing, and privacy-masking invariants.

---

## 2. Detailed Code & Security Verification

### 2.1 Unified 3-Tier `Lod` Projection & Redundant Metadata Removal (PASS)
- **`mcp/lod.py:26-105, 130-358, 463-485`:**
  - `parse_lod()` preserves silent `"low"` -> `Lod.SUMMARY` backward compatibility and rejects unknown LOD tiers with `VALIDATION_FAILED`.
  - `short_etag()` emits a 12-character lowercase hex prefix (`SHORT_ETAG_LEN = 12`).
  - Redundant keys (`issue_key`, `sequence_number`, `stage`, `workspace`, `access`, `access_manifest`, `activity`, `provenance`) are stripped from `project_issue()` and `_project_child_issue()`.
  - `RESTRICTED` privacy sentinels (`{"restricted": True, "label": ...}`) are preserved across `_project_parent_ref`, `_project_child_issue`, and `_sanitize_link_endpoint`, and `_project_links_field` omits endpoint summaries when total links exceed 4 (`_LINK_SUMMARY_THRESHOLD = 4`).
  - `_hydrate_cycle_name` and `_hydrate_module_names` filter out raw UUIDs via `_UUID_RE`.

### 2.2 `read_ticket` Concurrent Hydration, Secret Scrubbing & Compact Comment Windowing (PASS)
- **`mcp/surfaces/agent/read_ticket.py:40-96, 336-500, 650-744` & `mcp/surfaces/agent/__init__.py:70-77`:**
  - `READ_TICKET_SCHEMA` exposes only `identifier` and `lod` (`summary` | `standard` | `full`, default `standard`), while `normalize_read_ticket_args` on `ToolSpec.pre_validate` (and inside `read_ticket()`) accepts legacy `ticket_id`, `ticket`, `workspace`, `comments_limit`, and `lod="low"` while failing closed on conflicting dual identifiers.
  - `description_markdown`, plain-string non-empty `workpad`, and every comment `body` are scrubbed via `kanban.security.scrubber.scrub_text()`.
  - `format_compact_comments()` assigns deterministic `#c1..#cN` refs with `reply_to` pointers on flattened replies; at `standard` LOD with `> 5` comments it pins `#c1`, inserts `{"omitted": "+K middle comments; pass lod='full' for all"}`, and emits the latest 4 comments, capping older bodies at `3,000` characters while keeping the latest tail comment (`window[-1]`) untruncated; at `full` LOD all `#c1..#cN` comments are emitted untruncated.
  - `_load_comments()` paginates up to 25 pages (`limit=100` with cursor loop protection) concurrently via `asyncio.gather` alongside `_load_links`, `_load_workpad_markdown`, `_load_cycle_name`, and `_load_module_names`.

### 2.3 `update_ticket` Short-ETag CAS Compatibility & Token Efficiency (PASS)
- **`mcp/surfaces/agent/update_ticket.py:29-42, 191-201, 424-433`:**
  - `_ETAG_PATTERN` and `UPDATE_TICKET_SCHEMA["properties"]["if_match"]["pattern"]` accept `^[0-9a-f]{12,64}$`.
  - When a 12..63-char hex prefix matches `current_sha.lower().startswith(clean_if_match.lower())`, `If-Match` expands to `f'"{current_sha}"'`, preserving atomic server-side CAS protection against concurrent updates between `GET` and `PATCH` while rejecting mismatched short prefixes with `412 CONFLICT_ETAG`.
- **`mcp/bench/token_benchmark.py:20`, `docs/qa/KAN-879/read-ticket-lod-comparison.yaml`, & `docs/qa/KAN-879/unit-test-results.txt`:**
  - `_MIN_TOKEN_REDUCTION_PCT` raised to `85.0%` (`test_token_benchmark.py` PASS), non-prose `standard` metadata envelope bytes reduced `83.2%` (`1,420B -> 238B`), full `mcp/tests/` passed (`609 passed` under `-W error`), and line/branch coverage is `97%` on both `mcp/lod.py` and `mcp/surfaces/agent/read_ticket.py`.

Verdict: APPROVED
