# API Specialist Review - KAN-786

N/A - Non-UI / Non-API Internal Ticket

## Justification
KAN-786 (`[SEC-DBRLS-006][HIGH]`) revokes inherited `"agent-runtime"` privileges from `kanban_app`, introduces dedicated non-inherited role `kanban_agent_runtime`, hardens `public.ai_provider_secret(UUID)` with `app_current_workspace_id()` and principal/admin authorization checks, and guards `kanban/ai_config/service.py` so keyless probes skip secret unwrapping. All HTTP routes, OpenAPI schemas, and DTO shapes remain unchanged.
