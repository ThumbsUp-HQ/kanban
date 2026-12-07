# KAN-732 UI Specialist Review Note

Status: Pending Coordinator Specialist Gate Execution

Note from swarm worker (`b-sndbx`): This ticket modifies backend sandbox rendering (`kanban/reports/sandbox.py`, `kanban/reports/__init__.py`) and backend REST error mapping / project ownership checks (`kanban/api/v1/reports.py`), with zero frontend template/CSS/TypeScript file changes. Because swarm workers do not have direct `invoke_subagent` access to native read-only specialist definitions (`.agents/agents/ui-designer.md` / `.agents/agents/ux-architect.md`), coordinator-level `invoke_subagent` is required if a formal UI specialist sign-off is desired prior to ticket closure.

Contract parity notes verified via tests:
- Preview and generate report endpoints preserve existing `200`/`201` JSON and download response shapes for valid templates.
- Error conditions (`TimeoutError`, `SecurityError`, `ValueError`, cross-workspace `project_id`) return deterministic RFC 7807 `ProblemException` JSON payloads (`422 REPORT_RENDER_TIMEOUT`, `422 UNSAFE_REPORT_TEMPLATE`, `422 REPORT_LIMIT_EXCEEDED`, `404 NOT_FOUND`) without unhandled `500` responses or event-loop hangs.
