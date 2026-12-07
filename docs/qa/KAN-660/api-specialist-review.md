# API Specialist Review - KAN-660 (SEC-WEBAUTH-001)

N/A - Pure Frontend Ticket (zero REST, WebSocket, GraphQL, or MCP route, schema, or backend serialization modifications).

All changes are scoped strictly to client-side TypeScript/React auth session teardown, cache clearing, CSRF memory token invalidation, and Passkey auto-prompt suppression:
- `kanban/web/src/api/client.ts`
- `kanban/web/src/app/Topbar.tsx`
- `kanban/web/src/app/CommandPalette.tsx`
- `kanban/web/src/features/auth/LoginPage.tsx`
