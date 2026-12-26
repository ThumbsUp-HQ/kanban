## Turn-1 Primary Source Files
- `mcp/lod.py` (`L21-L360`): `SHORT_ETAG_LEN`, `short_etag()`, unified 3-tier `_project_issue_summary` / `_project_issue_standard` / `_project_issue_full`, `_project_child_issue`, `_project_links_field`, `_hydrate_cycle_name`, `_hydrate_module_names`.
- `mcp/surfaces/agent/read_ticket.py` (`L30-L120`, `L307-L537`, `L580-L744`): slim `READ_TICKET_SCHEMA`, `normalize_read_ticket_args()`, `format_compact_comments()`, paginated `_load_comments()`, `_load_workpad_markdown()`, `_load_cycle_name()`, `_load_module_names()`, `asyncio.gather` in `read_ticket()`.
- `mcp/surfaces/agent/__init__.py` (`L17-L76`): registers `pre_validate=normalize_read_ticket_args` on `read_ticket` `ToolSpec`.
- `mcp/surfaces/agent/update_ticket.py` (`L26-L49`, `L190-L275`, `L416-L426`): widens `_ETAG_PATTERN` & `if_match` schema to `^[0-9a-f]{12,64}$`, updates hint, prefix-matches against `current_sha`.
- `mcp/bench/token_benchmark.py` (`L15-L45`): raises `_MIN_TOKEN_REDUCTION_PCT = 85.0`.

# Verification Summary for Reality Checker: KAN-879

## Scope Implemented
- Unified 3-tier `Lod` (`summary`, `standard`, `full`, preserving silent `"low"` -> `"summary"` compatibility) in `mcp/lod.py`, adding `SHORT_ETAG_LEN = 12` and `short_etag()`.
- Removed `issue_key`, `sequence_number`, `stage`, `workspace`, `access`, `access_manifest`, `activity`, and `provenance` from `project_issue()` and `_project_child_issue()`.
- Slimmed `READ_TICKET_SCHEMA` in `mcp/surfaces/agent/read_ticket.py` to `identifier` + `lod`, registered `normalize_read_ticket_args` on `ToolSpec.pre_validate` in `mcp/surfaces/agent/__init__.py`, and invoked it in `read_ticket()`.
- Added concurrent `asyncio.gather` fetching for `links`, `_load_workpad_markdown`, paginated chronological `comments` (`limit=100` + `next_cursor`), and cycle/module name hydration without emitting raw UUIDs.
- Scrubbed `description_markdown`, plain-string `workpad`, and every compact comment `body` via `kanban.security.scrubber.scrub_text()`.
- Implemented `format_compact_comments` with deterministic `#c1..#cN`, `reply_to` on threaded replies, pinned `#c1` + latest 4 at `standard` LOD (capping older bodies at 3,000 chars while keeping `#cN` untruncated), and untruncated `1..N` at `full` LOD.
- Widened `_ETAG_PATTERN` and `if_match` schema pattern in `mcp/surfaces/agent/update_ticket.py` to `^[0-9a-f]{12,64}$` with prefix matching against `current_sha`.

## Proof Artifacts
- `docs/qa/KAN-879/git-diff.patch`
- `docs/qa/KAN-879/unit-test-results.txt`
- `docs/qa/KAN-879/build-check.txt`
- `docs/qa/KAN-879/read-ticket-lod-comparison.yaml`
- `docs/qa/KAN-879/changed-files-manifest.txt`
