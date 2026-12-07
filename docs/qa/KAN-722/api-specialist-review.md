N/A - Non-UI / Non-API Internal Ticket

KAN-722 (`SEC-AGENT-008`) enforces existing CLI allowlist policy on `remote_runner` definitions and runtime execution (`kanban/agents/cli_policy.py`, `kanban/agents/schemas.py`, `kanban/agents/service.py`, `agent/harnesses/remote_runner.py`) without altering REST/WebSocket/MCP endpoint routes or DTO shapes.
