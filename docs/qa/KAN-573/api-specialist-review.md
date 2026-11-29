# API Specialist Review - KAN-573

Status: N/A - Pure Frontend Navigation Shell & Topbar Cleanup

## Scope Notes
- KAN-573 introduces no backend REST endpoints, WebSocket events, database migrations, or OpenAPI schema changes.
- Consumes existing `GET /api/v1/projects`, `GET /api/v1/workspaces`, `GET /api/v1/auth/me`, `GET /api/v1/objects/{id}/access`, and `GET /api/v1/system/status` endpoints.
- Preserves role and capability gating across `Sidebar`, `Topbar`, and `AppShell` (`VIEWER`, `WORKSPACE_GUEST`, `workspace_capabilities`, and project-level `capabilities`).
