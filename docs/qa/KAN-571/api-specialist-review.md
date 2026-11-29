# API Specialist Review - KAN-571

Status: N/A - Pure Frontend CSS & Floating Status Pill Component

## Scope Notes
- KAN-571 introduces zero backend API, database schema/migration, WebSocket, or MCP changes.
- Only touches frontend view rendering (`kanban/web/src/features/views/viewRegistry.tsx`), view stylesheet (`kanban/web/src/features/views/filterBulk.css`), unit tests (`kanban/web/src/features/views/viewRegistry.test.tsx`), and Playwright E2E spec (`kanban/web/e2e/floating-loading-pill.spec.ts`).
- Continues to consume existing `GET /api/v1/projects/{project_ref}/issues` cursor pagination via `fetchStagedProjectIssues` without altering request parameters or response contracts.
