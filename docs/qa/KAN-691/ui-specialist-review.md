# UI Specialist Review: KAN-691

- **Scope:** Backend ACL authority & agent kill-switch hardening (`kanban/admin/acl_service.py`, `kanban/api/v1/objects_access.py`) verified against frontend consumer (`kanban/web/src/features/access/ManageAccessModal.tsx`)
- **Verdict:** **APPROVED**

## Frontend, Wire & Error-Contract Audit
- **Zero Frontend / CSS Regressions:** Zero files under `kanban/web/` are modified. `ManageAccessModal.tsx` layout, focus trap, backdrop dismiss, capability presets (`Viewer`, `Commenter`, `Editor`, `Full Admin`), and `AgentKillSwitchControl` integration remain completely intact.
- **`AccessManifest` Wire Compatibility (`GET/POST/DELETE /api/v1/objects/{id}/access*`):**
  - All endpoints (`get_object_access_manifest`, `grant_object_acl_entry`, `revoke_object_acl_entry`, `agent_kill_switch`) return the unchanged `AccessManifest` Pydantic model (`users`, `groups`, `deny_overrides`, `agents`), preserving 100% compatibility with `ManageAccessModal.tsx#L250-L252` and `L612-L623`.
- **`POST /api/v1/objects/{id}/access/entries` Compatibility (`ManageAccessModal.tsx#L120-L147`):**
  - Frontend payload `{ principal_id, effect, capabilities }` matches `ObjectAclGrantRequest` (`ConfigDict(extra="forbid")`, `min_length=1, max_length=8`).
  - When a `SHARE`-only caller attempts to grant `DENY`, grant `ADMIN`/`DELETE`, grant unheld capabilities, or modify an existing `ADMIN`/`DELETE`/out-of-authority entry (`_assert_grant_authority` / `_assert_existing_entry_mutable`), the backend returns a deterministic RFC 7807 `403 INSUFFICIENT_CAPABILITY` with clear human-readable `detail`. `apiFetch` propagates `detail` into `err.message`, and `grantMutation.onError` renders it immediately inside the modal's top alert banner (`[data-testid="manage-access-alert"]`, `.manage-access-alert--error`).
- **`DELETE /api/v1/objects/{id}/access/entries` Compatibility (`ManageAccessModal.tsx#L150-L172`):**
  - Frontend payload `{ principal_id, effect }` matches `ObjectAclRevokeRequest` (`ConfigDict(extra="forbid")`).
  - When a `SHARE`-only caller attempts to revoke a `DENY` override or revoke an existing entry holding `ADMIN`, `DELETE`, or out-of-authority capabilities (`_assert_existing_entry_mutable(..., verb="revoke")`), the backend fails closed with RFC 7807 `403 INSUFFICIENT_CAPABILITY` (`"Cannot revoke an ACL entry holding ADMIN, DELETE, or capabilities outside caller authority"`), and `revokeMutation.onError` displays the message cleanly inside `[data-testid="manage-access-alert"]` without dismissing the modal or corrupting cached state.
- **`POST /api/v1/objects/{id}/access/agent-kill-switch` Compatibility (`ManageAccessModal.tsx#L604-L627`):**
  - `agent_kill_switch` continues returning the refreshed `AccessManifest` after upserting `DENY` (mask `255`) for all active agents resolved via `list_active_object_agents_for_kill_switch(:obj_id)`, keeping `AgentKillSwitchControl` and `manifest.agents.length` synchronized.
- **Non-Blocking UX Enhancement Note:** As a future ergonomic polish (outside `KAN-691` scope), `ManageAccessModal.tsx` could proactively disable the `DENY` radio and `ADMIN`/`DELETE` checkboxes when the caller lacks `ADMIN` capability; the current server-side `403` enforcement paired with the in-modal `[data-testid="manage-access-alert"]` error banner is already clear, accessible (`role="status"`), and safe.
