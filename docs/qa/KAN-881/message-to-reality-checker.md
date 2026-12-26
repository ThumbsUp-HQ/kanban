## Turn-1 Primary Source Files

| File Path | Line Range | What to Verify |
| :--- | :---: | :--- |
| `mcp/surfaces/agent/_common.py` | `L25-L90`, `L92-L165` | `ForwardedArgsDict`, `merge_forwarded_args()`, `assert_no_surrogates()`, `validate_text_field()` (bytes, UTF-16 surrogates, `scan_text_for_secrets()`), fail-closed `apply_alias()`, and `parse_batch_identifiers()` (`max_batch=25`) |
| `mcp/surfaces/agent/__init__.py` | `L50-L135`, `L136-L170` | Registers 9 `/mcp/agent` tools (removing `update_workpad`) with `pre_validate` hooks on `create_ticket`, `update_ticket`, `begin_work`, `transition_ticket`, `complete_work`, `add_comment`, `link_objects` |
| `mcp/surfaces/agent/update_ticket.py` | `L55-L120`, `L122-L215`, `L216-L300` | Slim `UPDATE_TICKET_SCHEMA`, `pre_validate_update_ticket()` (`if_match -> etag`, `workpad_markdown -> workpad`, `description_markdown + description_mode="append"` without `etag` -> `append`, forwards pruned dates/modules/fencing/lease), and upfront scalar/secret validation |
| `mcp/surfaces/agent/update_ticket.py` | `L301-L390`, `L391-L480`, `L481-L575` | `_extract_project_ref()`, `_raise_patch_target_error()` (`SequenceMatcher` `closest_match` & `line_hints`), `_apply_append_operation()` (`append_after_snippet` + trailing-suffix dedup), `_compute_description_patch()`, and `EntityResolver` cycle/label delta resolution |
| `mcp/surfaces/agent/update_ticket.py` | `L720-L815`, `L816-L905`, `L906-L938` | `update_ticket()` orchestration, single-retry CAS over `If-Match`, inline `PUT /api/v1/issues/{key}/workpad`, and slim `{key, changed, etag?}` receipt (12-char `etag` only when description changed) |
| `mcp/surfaces/agent/workpad.py` | `L45-L135` | Retains `update_workpad` CLI shim handler with `validate_text_field()` secret/surrogate/byte checks and slim `{key, revision}` receipt |
| `mcp/surfaces/agent/begin_work.py` | `L45-L130`, `L132-L220`, `L221-L303` | Slim `BEGIN_WORK_SCHEMA` (`identifier` `string|array`, optional `plan`), `pre_validate_begin_work()`, batch execution, omits empty `plan_markdown` upstream, and returns `{key, state, assignees?, cycle?, etag}` or `{started, state, cycle?}` |
| `mcp/surfaces/agent/transition_ticket.py` | `L45-L125`, `L126-L220`, `L221-L294` | Slim `TRANSITION_TICKET_SCHEMA` (`identifier`, `to_state`, `comment`), `pre_validate_transition_ticket()`, `wait_timeout_ms=45000` (`timeout_s=52.0`), `hydrate_verification_proof()`, and slim `{key, state}` receipt |
| `mcp/surfaces/agent/complete_work.py` | `L45-L140`, `L141-L235`, `L236-L337` | Slim `COMPLETE_WORK_SCHEMA`, `pre_validate_complete_work()`, removal of client-side H2 policing, `hydrate_verification_proof()`, `wait_timeout_ms=45000`, and `{key, status: "pending_gate", execution_id}` / `{key, state, verdict?, grade?}` / rejection receipts |
| `mcp/surfaces/agent/proof.py` | `L1-L67` | Slim `VERIFICATION_PROOF_SCHEMA` (`{ci_run_url, artifacts, reality_checker?: {verdict, grade}}`) and `hydrate_verification_proof` re-export |
| `mcp/surfaces/agent/create_ticket.py` | `L45-L135`, `L136-L225`, `L295-L361` | Pruned `CREATE_TICKET_SCHEMA` (`description`, zero `modules`/`start_date`/`due_date`), recursive `pre_validate_create_ticket()` (`description_markdown`/`title`/`state_name`), upstream `description_markdown` translation, `{key}` / `{key, children}` receipt |
| `mcp/surfaces/agent/add_comment.py` | `L35-L120`, `L121-L199` | Slim `(identifier, body)` schema, `pre_validate_add_comment()`, `validate_text_field()`, zero description ETag checks, `{comment: "KEY#c-shortid"}` receipt |
| `mcp/surfaces/agent/link_objects.py` | `L25-L120`, `L121-L220`, `L221-L256` | Lowercase `link_type` schema enum, case-normalizing `pre_validate_link_objects()`, `{linked}` / `{unlinked}` receipts |
| `mcp/lod.py` | `L25-L70` | `verify_short_or_full_etag()` 12..64 hex prefix verification (stripping quotes and `W/` weak prefix) |
| `mcp/scoping.py` | `L525-L560`, `L710-L745` | Iterates list/tuple targets in `_enforce_nested_targets()` and adds `"identifiers"` list/tuple support in `_extract_project_targets()` |
| `mcp/cli/schema_cli.py` | `L45-L125`, `L250-L345`, `L765-L845` | New prose flags/sibling files, hidden `--if-match`/`--description-markdown` legacy flags, `string|array` `--identifier` parsing, and hidden `update-workpad` shim without exposing `update_workpad` in MCP |
| `mcp/protocol.py` | `L1589-L1601` | Updates `Surface.AGENT` `instructions` for 9 tools within 600 bytes |
| `mcp/help.py` | `L33-L71` | Updates `_TOOL_PARAM_DEFAULTS` for slim parameters and `verified_by_doc` link type |
| `kanban/issues/proof.py` | `L225-L315` | `_validate_raw_artifact_entry()` & `hydrate_verification_proof()` failing closed on empty, control/surrogate, backslash, `%2e`/`%2f`/`%5c`, `//`, leading/trailing `/`, `:`, and `.`/`..` BEFORE prepending `docs/qa/<KEY>/` |
| `kanban/api/v1/issue_workflow.py` | `L130-L155`, `L185-L215` | Makes `BeginWorkRequest.plan_markdown: str | None = None` |
| `kanban/issues/workflow_service.py` | `L545-L600`, `L735-L780` | `begin_work()` preserves existing `IssueWorkpad` when `plan_markdown` is omitted/empty; `complete_work()` hydrates slim proofs |
| `kanban/ops/llms_txt.py` | `L1005-L1045`, `L1638-L1650`, `L1770-L1785`, `L1855-L1870` | Syncs 9 `/mcp/agent` tools (`24` total across 3 surfaces) and `search_tickets(query="project:KEY")` |
| `llms.txt` | `L1-L40` | Synced static `/llms.txt` matching `get_llms_txt_content()` |
| `mcp/tests/test_schema_budget.py` | `L13-L60` | Asserts 9 agent tools, `<= 1,350` approx tokens, and `< 4,800` compact wire bytes |

# Reality Checker Forensic Verification Packet - KAN-881

**Scope:** `N/A - Non-UI Ticket` (`[KB-MCP-AX-05] Add Surgical Snippet & Workpad Patching to update_ticket, Zero-Ceremony Lifecycle Verbs, Slim Write Receipts & <=1,350-Token Schema Budget`).

## Summary of Proof & Security Notes

- **Surgical Patching, ETag-Free Append & `workpad` Folding (`mcp/surfaces/agent/update_ticket.py`):**
  - Supports ETag-free `original_text` + `replacement_text` (`0` matches -> `PATCH_TARGET_NOT_FOUND` with `difflib.SequenceMatcher` `closest_match`; `>1` matches -> `PATCH_TARGET_AMBIGUOUS` with `line_hints`; internal single-retry CAS over `If-Match`).
  - Supports ETag-free `append` (+ optional `append_after_snippet` anchor and trailing-suffix deduplication), plus `pre_validate` translation of legacy `description_markdown` + `description_mode="append"` without `etag` to `append`.
  - Requires `etag` (`12..64` hex matched via `verify_short_or_full_etag`, aliasing `if_match`) strictly on full-body `description` replacement (`description_markdown` aliased to `description`).
  - Folds inline `workpad` (`maxLength: 65536`, `""` clears, aliasing `workpad_markdown`) into `PUT /api/v1/issues/{key}/workpad`, resolves non-UUID `cycle` and `labels_add`/`labels_remove` names via `EntityResolver`, forwards pruned `start_date`/`due_date`/`modules_*`/`fencing_token`/`lease_action` in `pre_validate`, and returns compact `{key, changed, etag?}` (`12`-char hex `etag` only when description changed).
  - Removed `update_workpad` from `create_agent_registry()` (**9** registered `/mcp/agent` tools) while keeping `workpad.py` (slim `{key, revision}`) and a hidden `update-workpad` CLI shim in `mcp/cli/schema_cli.py`.
- **Zero-Ceremony Lifecycle Verbs & Auto-Hydrated Proofs (`begin_work.py`, `transition_ticket.py`, `complete_work.py`, `kanban/issues/proof.py`):**
  - `begin_work`: `plan` is optional (`BeginWorkRequest.plan_markdown: str | None = None`), preserving any pre-existing `IssueWorkpad` when omitted/empty; `identifier` supports single string or batch list (`<=25`, aliasing `identifiers`); returns `{key, state, assignees?, cycle?, etag}` or `{started, state, cycle?}`.
  - `transition_ticket` & `complete_work`: slim schemas, `wait_timeout_ms=45000` (`timeout_s=52.0`), removed client-side H2 summary policing, and compact receipts (`{key, state}`, `{key, status: "pending_gate", execution_id}`, `{key, state, verdict?, grade?}`, full rejection findings).
  - `hydrate_verification_proof()` rejects empty strings, control/surrogate characters, `\`, `%2e`/`%2f`/`%5c`, `//`, leading/trailing `/`, `:`, and `.`/`..` segments BEFORE prepending `docs/qa/<KEY>/` and passes existing `docs/qa/...` prefixes untouched so foreign ticket keys fail closed in `validate_proof_ticket_key()`.
- **Mandatory Security Invariants Preserved:**
  - `update_workpad` kept in `mcp/auth.py` `SCOPE_REQUIREMENTS` and `kanban/security/lemmas/primitives.py` (ROBDD lemma digest untouched).
  - Added `"identifiers"` and list/tuple iteration to `mcp/scoping.py` `_extract_project_targets()` and `_enforce_nested_targets()`.
  - Enforced UTF-16 lone-surrogate rejection, byte bounds, and `scan_text_for_secrets()` across `summary`, `description`, `replacement_text`, `append`, **post-patch merged description**, `workpad`, `plan`, `comment`, and `body`.
  - Updated `/llms.txt` (`kanban/ops/llms_txt.py` and static `llms.txt`) to document **9** `/mcp/agent` tools (**24** total tools across the 3 surfaces: `9 + 3 + 12 = 24`) and `search_tickets(query="project:KEY")`.
- **Schema & Receipt Budget (`docs/qa/KAN-881/schema-and-receipt-budget.yaml`):**
  - Registered `/mcp/agent` tools: **9** (`search_tickets`, `read_ticket`, `create_ticket`, `update_ticket`, `begin_work`, `transition_ticket`, `complete_work`, `add_comment`, `link_objects`).
  - Wire `tools/list` compact JSON size: **`4,711` bytes** (`< 4,800` byte ceiling); default JSON size **`5,141` bytes** (`1,285` approx tokens `<= 1,350` token ceiling).
- **Tests, Coverage & Static Gates (`docs/qa/KAN-881/unit-test-results.txt`, `docs/qa/KAN-881/build-check.txt`):**
  - Full `pytest -W error -q` across `mcp/tests/`, `kanban/tests/api/test_llms_txt.py`, `kanban/tests/api/test_issue_patch_etag_parity.py`, `kanban/tests/test_feature_comparison_parity.py`, `kanban/tests/issues/`, and `kanban/tests/oauth/test_kan586_mcp_bearer_oauth2_e2e.py`: **718 passed** (`0` failed, `0` warnings).
  - Branch coverage on agent/MCP modules: `__init__.py` `100%`, `add_comment.py` `100%`, `proof.py` `100%`, `_common.py` `99%`, `begin_work.py` `99%`, `link_objects.py` `99%`, `create_ticket.py` `98%`, `read_ticket.py` `98%`, `search_tickets.py` `98%`, `scoping.py` `97%`, `transition_ticket.py` `97%`, `complete_work.py` `96%`, `update_ticket.py` `96%`, `workpad.py` `96%`, `lod.py` `96%`, `schema_cli.py` `96%`; new `hydrate_verification_proof()` statements `100%`.
  - `ruff check`, `ruff format --check` (`1,106` files), `mypy` (`1,102` source files, zero errors), `lint-imports` (`1,688` files, 2 contracts kept), `check_no_dashes --all`, and `secret_scan_gate.py --staged` all exit `0`.
  - **Screenshots:** `N/A - Non-UI Ticket`.
