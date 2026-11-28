# KAN-551 UI Specialist Review

Verdict: APPROVED

Consumers (WorkflowHooksStudio, activity and comment stream, MCP transition_ticket and complete_work) receive `status: "failed"`, `verdict: "error"`, `system_error: true`, and `error_code` as a short bounded token with scrubbed detail in `comment`. The warning-prefixed gate comment reads "encountered a system error (CODE) ... (not a QA content veto)", which is clearly distinct from the veto comment. Existing status handling needs no change.

Browser screenshots: N/A - Non-UI Ticket
