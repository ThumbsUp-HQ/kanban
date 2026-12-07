# KAN-663 (SEC-WEBUI-001) Verification Packet Summary for Reality Checker

Branch: `fix/KAN-663-media-url-airgap-xss` (branched from `e815794a`)
Ticket: `KAN-663` (`SEC-WEBUI-001` - `[HIGH] mediaUrlResolver.ts proxy substring spoofing, attachment:// path traversal, data:image/svg+xml pass-through, and unwired airGapMode`)

## Requirement-to-Proof Matrix

1. **Close external `media-proxy` substring spoofing in `resolveMediaUrl`**
   - Implementation: [`kanban/web/src/editor/media/mediaUrlResolver.ts`](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-infra-fea48e82/kanban/web/src/editor/media/mediaUrlResolver.ts) (`resolveMediaUrl`, L39-148) removes the external-URL `trimmed.includes('/api/v1/media-proxy')` pass-through branch so `https://evil.example/api/v1/media-proxy?x=1.pdf` always routes through `/api/v1/media-proxy?u=...` (or `airgap-blocked` when `airGapMode` is true).
   - Proof: `SEC_WEBUI_001.test.tsx` Case 2 (`kanban/web/src/editor/media/__tests__/SEC_WEBUI_001.test.tsx`, L79-90) and `mediaUrlResolver.test.ts` (`fullExternal` test).

2. **Strict `attachment://` UUID validation + path traversal prevention + `/\` rejection**
   - Implementation: [`kanban/web/src/editor/media/mediaUrlResolver.ts`](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-infra-fea48e82/kanban/web/src/editor/media/mediaUrlResolver.ts) enforces `ATTACHMENT_UUID_RE` (L33-34, L82) + `encodeURIComponent(cleanId)` for `attachment://` URIs, rejecting `attachment://../../etc/passwd` and non-UUID segments (`kind: 'invalid'`), and rejects backslash-prefixed `/\` relative paths.
   - Proof: `SEC_WEBUI_001.test.tsx` Case 1 (L45-58), Case 2 (L95-115), Case 4 (L196).

3. **Block `data:image/svg+xml` pass-through**
   - Implementation: [`kanban/web/src/editor/media/mediaUrlResolver.ts`](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-infra-fea48e82/kanban/web/src/editor/media/mediaUrlResolver.ts) restricts data URIs via `SAFE_RASTER_DATA_IMAGE_RE = /^data:image\/(?:png|jpeg|jpg|webp|gif)(?:;|,)/i` (L32, L66), rejecting `data:image/svg+xml`.
   - Proof: `SEC_WEBUI_001.test.tsx` Case 2 (L106-111) and Case 1 raster parity.

4. **Strict PDF attachment card & `PdfAttachmentCard` URL validation**
   - Implementation:
     - [`kanban/web/src/features/activity/SafeMarkdownPreview.tsx`](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-infra-fea48e82/kanban/web/src/features/activity/SafeMarkdownPreview.tsx) (`isPdfAttachment`, L226-255) restricts PDF card rendering strictly to `attachment://` (`resolved.kind === 'attachment'`) or same-origin relative `/api/v1/attachments/` paths (rejecting `//` and `\`).
     - [`kanban/web/src/components/attachments/PdfAttachmentCard.tsx`](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-infra-fea48e82/kanban/web/src/components/attachments/PdfAttachmentCard.tsx) exports `isSafePdfDownloadUrl` (L18) and gates both `/meta` fetch and `<a download>` rendering on `safeDownloadUrl` (L55), rendering a blocked placeholder span (`data-testid="${testId}-blocked"`) on unsafe URLs.
   - Proof: `SEC_WEBUI_001.test.tsx` Case 2 (L117-146) and Playwright E2E `kanban/web/e2e/sec-webui-001.spec.ts` (L165-214).

5. **Wire `airGapMode` into `SafeMarkdownPreview` and `MarkdownEditor`**
   - Implementation:
     - [`kanban/web/src/app/useSystemStatus.ts`](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-infra-fea48e82/kanban/web/src/app/useSystemStatus.ts) adds `useCachedAirGapMode()` (L86), subscribing reactively to `qk.systemStatus()` (`enabled: false`) with zero unsolicited network fetches.
     - [`kanban/web/src/features/activity/SafeMarkdownPreview.tsx`](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-infra-fea48e82/kanban/web/src/features/activity/SafeMarkdownPreview.tsx) propagates `effectiveAirGapMode = airGapModeProp ?? cachedAirGapMode` (L812-832) through `RenderContext`, `InlineOptions`, `inlineOptsFromCtx` (L406), `<MediaViewport>` (L203), and `resolveMediaUrl` (L232-254).
     - [`kanban/web/src/editor/MarkdownEditor.tsx`](file:///home/adamoutler/.gemini/antigravity-cli/worktrees/127e1607-79a5-458d-a3f4-7dd2bce80a10/swarm-b-infra-fea48e82/kanban/web/src/editor/MarkdownEditor.tsx) wires `effectiveAirGapMode = airGapModeProp ?? cachedAirGapMode` (L83-87) into `createMediaNodeViews({ airGapMode: effectiveAirGapMode })` (L193) and `EditorView` dependencies (L229).
   - Proof: `SEC_WEBUI_001.test.tsx` Case 2 (L147-164) + Case 3 mode override parity (L166-195), and Playwright E2E screenshots (`01-sec-webui-001-desktop.png`, `01-sec-webui-001-tablet.png`, `01-sec-webui-001-mobile.png`).

## Verification Summary

- **Unit & Coverage (`docs/qa/KAN-663/unit-test-results.txt`):**
  - Targeted 14-file coverage run: `All files` 98.75% Stmts / 95.38% Branch / 98.7% Funcs / 98.72% Lines (`useSystemStatus.ts` 100%, `mediaUrlResolver.ts` 100%, `PdfAttachmentCard.tsx` 100% stmts / 96.72% branch, `SafeMarkdownPreview.tsx` 100% stmts / 97.2% branch, `MarkdownEditor.tsx` 96.86% stmts / 89.13% branch).
  - Full Web Unit Regression (`vitest run --run --silent --reporter=dot`): `324 passed (324)` test files, `5055 passed (5055)` tests, exit code `0`.
- **Playwright Visual E2E (`docs/qa/KAN-663/playwright-e2e.txt` + `docs/qa/KAN-663/screenshots/`):**
  - `e2e/sec-webui-001.spec.ts` passed `3/3` (`desktop` 1440x900, `tablet` 1024x768, `mobile` 390x844) in `40.7s`.
- **Static & Build Gates (`docs/qa/KAN-663/build-check.txt`):**
  - `pnpm typecheck`, `eslint . --max-warnings 0`, `pnpm check:api`, `pnpm build`, and `python -m scripts.check_no_dashes --all` all exited `0`.
- **Specialist Gate Notes:**
  - `docs/qa/KAN-663/api-specialist-review.md`: `N/A - Pure Frontend Ticket` (zero REST, WebSocket, or MCP schema/endpoint modifications).
  - `docs/qa/KAN-663/ui-specialist-review.md`: Requires coordinator-level `invoke_subagent(TypeName="ui-designer" | "ux-architect")` (subagents cannot be invoked inside a swarm worker).
