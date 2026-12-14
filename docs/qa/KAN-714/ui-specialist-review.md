# UI/UX Specialist Gate Review (Round 2): KAN-714 (`SEC-MCP-009`, `CWE-285` / `CWE-863`)

- **Ticket:** `KAN-714` (`[SEC-MCP-009][MEDIUM] /mcp/admin admin:destructive Scope Enforcement Bypass via legacy_full_mask == 7 and Prefix Heuristics`)
- **Reviewed Commit (Merged on `main`):** `24631b72d77e28ce5f99976b06046798aa59d597` (`HEAD` `39b14e00d9e79e95b01b618d845d64b9629b740e`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX - Native Read-Only Custom Subagent)
- **Verdict:** **`APPROVED`**

---

## 1. Primary Source & QA Artifacts Audited Directly from Disk

1. [McpAccessStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.tsx#L42-L245), [McpAccessStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.tsx#L578-L715), and [McpAccessStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.tsx#L1520-L1964)
2. [McpAccessStudio.css](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.css#L514-L539), [McpAccessStudio.css](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.css#L809-L872), and [McpAccessStudio.css](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.css#L963-L988)
3. [ConnectOAuthAppModal.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/ConnectOAuthAppModal.tsx#L32-L60), [ConnectOAuthAppModal.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/ConnectOAuthAppModal.tsx#L128-L143), and [ConnectOAuthAppModal.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/ConnectOAuthAppModal.tsx#L365-L410)
4. [ConnectOAuthAppModal.css](file:///home/adamoutler/kanban/kanban/web/src/features/settings/ConnectOAuthAppModal.css#L150-L179) and [McpConfigSnippetModal.css](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpConfigSnippetModal.css#L18-L37)
5. [scoping.py](file:///home/adamoutler/kanban/mcp/scoping.py#L735-L862), [protocol.py](file:///home/adamoutler/kanban/mcp/protocol.py#L69-L208), and [manage_ai_and_agent_runners.py](file:///home/adamoutler/kanban/mcp/admin/tools/manage_ai_and_agent_runners.py#L419-L424)
6. [McpAccessStudio.test.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/__tests__/McpAccessStudio.test.tsx#L2839-L3151) and [ConnectOAuthAppModal.test.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/__tests__/ConnectOAuthAppModal.test.tsx#L194-L287)
7. [git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-714/git-diff.patch#L1500-L2490), [unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-714/unit-test-results.txt#L1-L657), [build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-714/build-check.txt#L1-L78), and [changed-files-manifest.txt](file:///home/adamoutler/kanban/docs/qa/KAN-714/changed-files-manifest.txt#L1-L21)

---

## 2. Round-2 Remediation Verification (All 3 Round-1 Findings Resolved)

### Finding 1 Remediated: Explicit `/mcp/admin` Scope Checkboxes & `SERVER_ADMIN` Gating
- **Mint Key Modal Scope Controls:** [McpAccessStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.tsx#L185-L193) and [McpAccessStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.tsx#L1532-L1588) render explicit `/mcp/admin` scope checkboxes (`mint-admin-scope-admin:read`, `mint-admin-scope-admin:write`, `mint-admin-scope-admin:destructive`) whenever `newKeySurface === 'admin'`.
- **Least-Privilege Defaults & Required Read Floor:** `DEFAULT_ADMIN_SCOPES` initializes to `['admin:read', 'admin:write']` (`admin:destructive` unchecked opt-in). `admin:read` displays `(required)` and ignores uncheck events in `handleAdminScopeToggle` ([McpAccessStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.tsx#L622-L624)).
- **Role-Aware `SERVER_ADMIN` Gating:** When `!isServerAdmin`, `mint-admin-scope-admin:destructive` is `disabled` and forced unchecked (`isDestructiveBlocked`), rendering the inline `Requires SERVER_ADMIN + AAL2` indicator (`mint-admin-destructive-hint`) plus form policy hint (`mint-admin-scope-policy-hint`). At submission time, `resolvedScopes` ([McpAccessStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.tsx#L679-L686)) submits `adminScopes` for `isServerAdmin` and filters out `'admin:destructive'` when `!isServerAdmin`.

### Finding 2 Remediated: `/mcp/admin` `capabilityMask` Synchronization & Modal State Reset
- **Surface Switch Synchronization:** `handleMintSurfaceChange` ([McpAccessStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.tsx#L607-L616)) sets `capabilityMask` to `127` (`ADMIN_CAPABILITY_WRITE`: `Capability.ADMIN = 64` set, `Capability.DELETE = 128` cleared) when switching to `'admin'`, ensuring newly minted `/mcp/admin` keys pass `_check_boundary_capability_mask` in [scoping.py](file:///home/adamoutler/kanban/mcp/scoping.py#L835-L862) for non-destructive read/write actions (such as `manage_access_policies(action="grant")`) while blocking destructive actions unless opted in. Switching back to `'agent'` or `'docs'` resets `capabilityMask` to `31`.
- **Bidirectional Scope, Preset & Bitmask Alignment:**
  - Unchecking `admin:write` transitions `adminScopes` to `['admin:read']` and `capabilityMask` to `65` (`VIEW | ADMIN`); re-checking `admin:write` restores `['admin:read', 'admin:write']` and `(prev | 127) & ~128` ([McpAccessStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.tsx#L625-L633)).
  - Checking `admin:destructive` (for `isServerAdmin`) sets `['admin:read', 'admin:write', 'admin:destructive']` and sets `Capability.ADMIN | Capability.DELETE` (`255` from `65`, or `prev | 64 | 128`); unchecking clears bit `128` via `(prev | 64) & ~128` ([McpAccessStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.tsx#L635-L645)).
  - Advanced Capability Ceiling presets for `/mcp/admin` ([McpAccessStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.tsx#L1696-L1736)) offer `65` (`Read-Only Admin`), `127` (`Standard Admin (Read + Write)`), and `255` (`Full Admin + Destructive`, rendered only when `isServerAdmin`), updating `adminScopes` in lockstep; granular bit toggle `cap-bit-128` ([McpAccessStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.tsx#L1775-L1804)) is disabled when `!isServerAdmin` and synchronized with `admin:destructive`.
  - Live `mint-key-summary` preview ([McpAccessStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.tsx#L195-L212)) formats `65` as `Read-Only Admin` and `127` as `Standard Admin`.
  - Both `handleOpenMintModal` ([McpAccessStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.tsx#L594-L600)) and the modal Cancel button ([McpAccessStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.tsx#L1916-L1927)) reset `newKeySurface` to `'agent'`, `capabilityMask` to `31`, and `adminScopes` to `['admin:read', 'admin:write']`.

### Finding 3 Remediated: Canonical 12-Tool `/mcp/admin` Catalog & Least-Privilege OAuth Defaults
- **1:1 Tool Catalog Parity:** `SURFACE_TOOLS.admin` and `WRITE_MCP_TOOLS` ([McpAccessStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.tsx#L68-L81), [McpAccessStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.tsx#L98-L109)) list the exact 12 canonical `/mcp/admin` tools matching `ADMIN_ACTION_REQUIRED_SCOPES` in [protocol.py](file:///home/adamoutler/kanban/mcp/protocol.py#L70-L173), with stale `'audit_links'` removed.
- **Least-Privilege OAuth Connection Snippet Defaults:** `ConnectOAuthAppModal` `handleSurfaceChange('admin')` ([ConnectOAuthAppModal.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/ConnectOAuthAppModal.tsx#L129-L132)) defaults `selectedScopes` to `['admin:read', 'admin:write']` (`scope-check-admin:destructive` unchecked opt-in) and disables `scope-check-admin:destructive` with `Requires SERVER_ADMIN` badge for explicit non-server workspace admins ([ConnectOAuthAppModal.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/ConnectOAuthAppModal.tsx#L38-L42), [ConnectOAuthAppModal.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/settings/ConnectOAuthAppModal.tsx#L369-L400)).

---

## 3. CSS Architecture, Responsive Ergonomics & Test Coverage Verification

1. **Design-Token CSS & Responsive Layout:**
   - All Round-2 styles reside in [McpAccessStudio.css](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.css#L963-L988) (`.kb-mcp-admin-scopes-grid`, `.kb-mcp-tool-checkbox-label--disabled`, `.kb-mcp-scope-required-badge`, `.kb-mcp-scope-requires-hint`, `.kb-mcp-form-hint`) and [ConnectOAuthAppModal.css](file:///home/adamoutler/kanban/kanban/web/src/features/settings/ConnectOAuthAppModal.css#L169-L178) (`.kb-connect-oauth-scope-item--disabled`, `.kb-connect-oauth-scope-requires`), using semantic theme tokens (`--fg-secondary`, `--callout-warning-fg`, `--surface-well`, `--border-subtle`) with zero inline JSX `style={{}}` attributes.
   - `.kb-mcp-tools-grid` collapses cleanly from `repeat(auto-fill, minmax(200px, 1fr))` on desktop to `grid-template-columns: 1fr` at `<= 768px` ([McpAccessStudio.css](file:///home/adamoutler/kanban/kanban/web/src/features/settings/McpAccessStudio.css#L861-L863)), and `.kb-connect-oauth-scopes` wraps via `display: flex; flex-wrap: wrap; gap: 6px;`.
2. **Automated Test & Coverage Proof ([unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-714/unit-test-results.txt#L1-L657)):**
   - Backend MCP suite: `564 passed` (`0` failed, `-W error`), `96%` combined coverage (`mcp/scoping.py` `98%`, `mcp/admin/tools/manage_ai_and_agent_runners.py` `97%`, `mcp/protocol.py` `95%`).
   - Frontend Vitest suite: `91 passed` (`61` in `McpAccessStudio.test.tsx`, `30` in `ConnectOAuthAppModal.test.tsx`), `98.84%` statements, `95%` branches, `99.24%` functions, `99.63%` lines (`ConnectOAuthAppModal.tsx`: `100%` statements / `95.41%` branches; `McpAccessStudio.tsx`: `98.6%` statements / `94.92%` branches / `99.56%` lines).
3. **Static & Lint Gates ([build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-714/build-check.txt#L1-L78)):**
   - `pnpm typecheck`, `pnpm lint` (`--max-warnings 0`), `pnpm check:api`, `pnpm build`, `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, and `scripts.check_no_dashes --all` all exited `0`.

**Final UI/UX Specialist Gate Decision for `KAN-714` at commit `24631b72d77e28ce5f99976b06046798aa59d597` (`HEAD` `39b14e00d9e79e95b01b618d845d64b9629b740e`): `APPROVED`.**
