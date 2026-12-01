# UI Specialist Review - KAN-584

- **Ticket:** `KAN-584` (`[KB-STORAGE-CONTRACTS-AND-PERSISTENCE] Fix /tmp Attachment & Backup Data-Loss Bugs, Mount Compose Volumes & Enforce CASCADING CONTRACT Guardrails`)
- **Reviewer:** `ui-spec-3` (UI/UX, Accessibility & Visual Polish Specialist)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/swarm-b-kan584-410bed75`
- **Branch / Commit:** `feat/KAN-584-storage-contracts-persistence` @ `35b1eaff6e973890bd4776c71fbd766bb69af626`
- **Verdict:** **APPROVED**

---

## 1. CSS Design System, Tokens & CSP Compliance

- **`kanban/web/src/styles/tokens.css`:** Untouched in `git diff main..HEAD`. `cssTokensAudit.test.ts` passed (`8/8` tests).
- **Zero Inline JSX Styles:** Verified `style={{` is absent from all touched TypeScript/TSX files (`autoConvertPaste.ts`, `useSystemStatus.ts`, `SafeMarkdownPreview.tsx` - line 4 is a doc comment only).
- **Build & Lint (`docs/qa/KAN-584/build-check.txt`):** `eslint . --max-warnings 0` exit `0`, `tsc -b && vite build` exit `0`.

## 2. Attachment URI Normalization & Backward Compatibility (`URI-02`)

- **`kanban/web/src/editor/clipboard/autoConvertPaste.ts`:**
  - Lines 252-255 normalize uploaded paste fallback URIs to `attachment://att_${cleanResultId}` (stripping any duplicate `att_` prefix via `result.id.replace(/^att_/, '')`), annotated with `// CASCADING CONTRACT [URI-02]:`.
- **Legacy URI Backward Compatibility:**
  - `kanban/web/src/editor/media/mediaUrlResolver.ts` (lines 73-91) resolves both `attachment://att_<uuid>` and legacy `attachment://<uuid>`, while step 3 preserves `/api/v1/attachments/<uuid>` relative paths.
  - `kanban/web/src/editor/schema.ts` (lines 39-40) and `kanban/web/src/features/activity/SafeMarkdownPreview.tsx` (line 60) carry `// CASCADING CONTRACT [URI-02]:` markers and permit all 3 historical URI forms.

## 3. OpenAPI & System Status Contract Alignment

- **`kanban/web/openapi.json` & `kanban/web/src/api/schema.gen.ts`:** Synchronized with `ephemeral_storage_warnings?: string[]` on `SystemStatusResponse` (`npm --prefix kanban/web run check:api` exit `0`).
- **`kanban/web/src/app/useSystemStatus.ts`:** Exposes `readonly ephemeral_storage_warnings?: readonly string[]` on `SystemStatus` (line 40), covered by `kanban/web/src/app/useSystemStatus.test.tsx`.

## 4. Automated Test & Coverage Gate (`docs/qa/KAN-584/unit-test-results.txt`)

- **7 test files, 95 tests passed (`FRONTEND_COVERAGE_EXIT_CODE=0`):**
  - `useSystemStatus.ts`: `100%` statements / `100%` branches / `100%` functions / `100%` lines
  - `schema.ts`: `100%` statements / `100%` branches / `100%` functions / `100%` lines
  - `autoConvertPaste.ts`: `100%` statements / `98.61%` branches / `100%` functions / `100%` lines
  - `mediaUrlResolver.ts`: `100%` statements / `100%` branches / `100%` functions / `100%` lines
  - `SafeMarkdownPreview.tsx`: `100%` statements / `98.59%` branches / `100%` functions / `100%` lines
- **Screenshots:** N/A (Non-UI storage, backup, paste URI, and OpenAPI contract ticket).
