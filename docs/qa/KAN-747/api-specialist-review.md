# API Specialist Review - KAN-747

N/A - Non-UI / Non-API Internal Ticket

## Justification
KAN-747 (`[SEC-DBRLS-004][HIGH]`) hardens internal PostgreSQL stored procedures (`kb_auth.identity_provision_new_user` and `public.kb_auth_switch_workspace`) via forward Alembic migration `p6_41_harden_email_automerge_and_switch`. No REST routes, request/response schemas, OpenAPI definitions, WebSocket events, or MCP tool signatures are changed; existing API consumers (`kanban/auth/identity_service.py` and `kanban/api/v1/workspaces.py`) retain exact calling and error-mapping contracts (`IDENTITY_LINK_REQUIRED` -> HTTP 409, `FORBIDDEN_WORKSPACE_SWITCH` -> HTTP 403).
