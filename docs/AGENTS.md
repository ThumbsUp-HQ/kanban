# Documentation & QA Evidence Manifest (`docs`)

## Responsibility
Authoritative architectural, security, design-language, operational, and QA evidence repository for `👍kanban`:
- Core specifications: `ARCHITECTURE_AND_PRODUCT_SPEC.md`, `ARCHITECTURE_DELTA.md`, `SECURITY.md`, `DESIGN_LANGUAGE.md`, `AGENT_RUNTIME_REFERENCE.md`, `PROMOTION_AND_BACKUP.md`, `CI.md`, `CUTOVER.md`, `ENGINEERING_AND_RELEASE_PROCESS.md`, `GATELAB_EVALUATION.md`, `MCP_TOOLS_EVALUATION.md`, `FEATURE_COMPARISON.md`, and `USER_TASKS.md`.
- Structured subdirectories: `docs/adr/` (Architecture Decision Records), `docs/concepts/`, `docs/tickets/`, `docs/workouts/`, and `docs/qa/<TICKET_ID>/` (immutable passive Verification Proof packets for `reality-checker`).

## Depends On
- `kanban`, `database`, `mcp`, `agent`, `deploy`, and `scripts` implementations that specs describe and reference.

## Depended On By
- `scripts/check_docs_taxonomy.py` (`kanban/web/src/features/docs-center/wikiManifest.ts`, `kanban/web/src`, `kanban/api/problems.py`, and optional `--wiki-dir` / `KANBAN_WIKI_PATH`), `scripts/check_no_dashes.py` (`docs/` and `.agents/`), `scripts/tests/test_custom_agent_manifests.py`, `kanban/tests/contracts/test_storage_and_url_contracts.py`, and `reality-checker` QA gates.

## Inbound Contracts
- Plain ASCII hyphens only in instruction/reference docs (`AGENT_RUNTIME_REFERENCE.md` and `AGENTS.md` files forbid `\u2014`/`\u2013` and legacy MCP wrapper tool names).
- Every `docs/qa/<TICKET_ID>/` packet provides raw `unit-test-results.txt`, `build-check.txt`, `git-diff.patch`, `api-specialist-review.md`, `ui-specialist-review.md`, `message-to-reality-checker.md`, and `changed-files-manifest.txt` (`sha256sum` computed last).

## Outbound Contracts
- `PROMOTION_AND_BACKUP.md` Section 6 freezes cascading storage/URI/crypto contracts tested by `test_storage_and_url_contracts.py`.
- `DESIGN_LANGUAGE.md` defines the canonical 4-tier surface hierarchy and strict CSP rules for `kanban/web/`.

## Performance Budgets
- `check_no_dashes.py --all` validates `docs/` and `.agents/` in < 2s; `check_docs_taxonomy.py` validates `wikiManifest.ts`, `kanban/web/src`, `kanban/api/problems.py`, and optional `--wiki-dir` in < 2s.
- QA evidence packets remain concise (`message-to-reality-checker.md` <= 6-row table) to minimize gate context overhead.

## Failure Modes
- Unicode dashes (`\u2014`/`\u2013`) or legacy MCP wrapper tool references in `AGENT_RUNTIME_REFERENCE.md` fail `test_custom_agent_manifests.py`.
- Drift in `PROMOTION_AND_BACKUP.md` Section 6 contract markers fails `test_storage_and_url_contracts.py`.
- Missing or stale `sha256sum` entries in `docs/qa/<TICKET_ID>/changed-files-manifest.txt` trigger `NEEDS_WORK` in `reality-checker`.
