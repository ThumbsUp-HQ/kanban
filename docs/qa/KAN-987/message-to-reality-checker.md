# Context for Reality Checker (KAN-987)

This ticket updates internal agent/skill documentation and manifest validation tests only.
No API endpoints, MCP schemas, database migrations, or UI components were modified.

- `docs/qa/KAN-987/api-specialist-review.md`: `N/A - Non-API Internal Docs & Test Ticket`
- `docs/qa/KAN-987/ui-specialist-review.md`: `N/A - Non-UI Internal Docs & Test Ticket`
- `.agents/skills/kanban-agent-manager/references/reality-checker.md` was NOT modified (`git diff` is empty), verified by `agent/tests/harnesses/test_reality_checker_anti_rubber_stamp.py`.
- All 7 target files use plain ASCII hyphens only (no Unicode em/en-dashes) and contain zero stale `call_mcp_tool` references.
- `docs/qa/KAN-987/changed-files-manifest.txt` is computed last and passes `sha256sum -c`.
