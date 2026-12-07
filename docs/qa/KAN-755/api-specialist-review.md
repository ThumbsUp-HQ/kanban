# KAN-755 API Specialist Review Note

Status: Pending Coordinator Specialist Gate Execution

Note from swarm worker (`b-sndbx`): Swarm workers do not have direct `invoke_subagent` access to `.agents/agents/backend-architect.md` / `.agents/agents/api-tester.md`. Coordinator-level `invoke_subagent` is required if a formal API Specialist sign-off is desired prior to Dual-Gate ticket closure.

Summary of internal workflow gate hardening in `kanban/workflows/async_gate.py`:
1. Removed `_ensure_agent_acl_and_role` and `_ensure_agent_acl_and_role_best_effort`, eliminating all `INSERT INTO role_bindings (role='MEMBER', scope_type='project')` and all permanent `capability_mask=15` `resource_acl_entries` grants on dispatch, sequential chaining, decision, and failure paths.
2. Added `_post_agent_gate_comment(...)`, a scoped gate write helper using `begin_nested()` SAVEPOINTs to temporarily grant ONLY `READ | COMMENT` (`_GATE_COMMENT_ACL_MASK = 3`) when the agent principal lacks `COMMENT` capability on `issue_id`, switching `app.principal_id` to satisfy `issue_comments_workspace_biu` and `issue_comments_insert_rls`, then immediately restoring `app.principal_id` and deleting (or restoring prior `capability_mask` of) the `resource_acl_entries` row before returning.
3. Any error during comment flush atomically rolls back the SAVEPOINT, leaving zero orphan ACLs or role bindings across approve, reject, fail_closed, fail_open_warn, cancel, timeout, or hook deletion lifecycles.
