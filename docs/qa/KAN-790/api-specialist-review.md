# API Specialist Review - KAN-790 (SEC-DBRLS-010)

N/A - Non-UI / Non-API Internal Ticket.

KAN-790 hardens internal PostgreSQL RBAC triggers, `effective_resource_access` row-level security, `report_templates` and `issue_leases` RLS scope arguments, and internal caller queries across existing service helpers (`assignees.py`, `modules.py`, `issue_provenance.py`, `tree_service.py`, `notifications.py`, `activity_feed.py`, `rls_filter.py`). No REST routes, OpenAPI schemas, WebSocket payloads, or MCP tool interfaces were added or modified.
