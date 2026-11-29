# API Specialist Review - KAN-570

Status: N/A - Pure Frontend Topbar, Host-OS Shortcut & Menu Reorganization

## Scope Notes
- KAN-570 introduces no new backend endpoints, database migrations, or OpenAPI schema changes.
- Consumes existing `GET /api/v1/projects` (`id` UUID), `GET /api/v1/objects/{id}/access`, and `GET /api/v1/system/status` endpoints.
- Preserves Invariant #1 (Transparent Access Visibility) for all authenticated viewers and members via the Sidebar `🛡️ Access` action (`sidebar-workspace-access`), only invoking `/api/v1/objects/{id}/access` when a valid project UUID is resolved.
