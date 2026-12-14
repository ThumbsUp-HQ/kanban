## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/web/src/components/security/maskedSecret.ts` | `L1-L112` | Primary Source |
| `kanban/web/src/features/admin-auth/AuthCardEditorDrawer.tsx` | `L1-L2094` | Primary Source |
| `kanban/web/src/features/admin-auth/__tests__/SEC_WEBUI_003.test.tsx` | `L1-L1066` | Test |
| `kanban/web/src/features/reports/ReportExportModal.tsx` | `L8-L506` | Primary Source |
| `kanban/web/src/features/reports/__tests__/ReportExportModal.test.tsx` | `L627-L636` | Test |
| `kanban/web/src/features/views/CsvImportExportModal.tsx` | `L7-L600` | Primary Source |
| `kanban/web/src/features/workflows/GitRepoBindingsSection.tsx` | `L1-L19, L57-L122, L357-L382, L505-L516, L529-L553` | Primary Source |

---
# KAN-766 (SEC-WEBUI-003) Verification Proof Packet

## Ticket Summary
- **Ticket:** `KAN-766` (`SEC-WEBUI-003`, `CWE-549`)
- **Title:** Write-only admin secrets displayed in cleartext on Firefox and retained in React state across modal close
- **Branch:** `fix/KAN-766-sec`
- **Scope:** Pure frontend hardening (`kanban/web/` + `docs/qa/KAN-766/`). Zero REST/WebSocket/MCP routes, database schemas, or backend modules were modified. Zero inline JSX `style={{}}` attributes.

## Hardened Modules
1. **Shared Cross-Browser Masking Helper:** [maskedSecret.ts](kanban/web/src/components/security/maskedSecret.ts)
   - `supportsWebkitTextSecurity()`: detects CSS `-webkit-text-security: disc` support via `CSS.supports` (and fails closed for Firefox user agents when `CSS` is undefined).
   - `computeNextMaskedSecret()`, `getMaskedSecretDisplayValue()`, `resolveNextSecretValue()`: substitutes `SECRET_MASK_BULLET` (`\u2022`) in DOM `value` on non-WebKit browsers (Firefox / Gecko) while reconstructing exact plaintext state across insertions, middle edits, deletions, and pasting.
2. **Auth Card Editor Drawer:** [AuthCardEditorDrawer.tsx](kanban/web/src/features/admin-auth/AuthCardEditorDrawer.tsx)
   - Masked both OIDC/OAuth2 Client Secret (`#card-secret`) and LDAP Bind DN Password (`#card-secret`) on non-WebKit browsers using `getMaskedSecretDisplayValue` / `resolveNextSecretValue` while preserving `.kb-masked-api-key`, `type="text"`, `autoComplete="off"`, `data-1p-ignore="true"`, `data-lpignore="true"`, `data-bwignore="true"`, `data-form-type="other"` (preserving `KAN-407` contracts) and adding `spellCheck={false}`, `autoCorrect="off"`, `autoCapitalize="off"`, `inputMode="text"`, `onCopy`/`onCut` prevention, and `<form autoComplete="off" data-form-type="other">`.
   - Unconditionally wipes `secretInput`, `replaceSecret`, `googleJsonPasteText`, `googleJsonError`, and file input on `isOpen` transition to `false`, close button click, Cancel click, Escape key, backdrop dismiss, unmount cleanup, and save completion.
3. **Git Repo Bindings Section:** [GitRepoBindingsSection.tsx](kanban/web/src/features/workflows/GitRepoBindingsSection.tsx)
   - Masked `repo-pat-input` on non-WebKit browsers using `getMaskedSecretDisplayValue` / `resolveNextSecretValue` while preserving `.kb-masked-api-key`, `type="text"`, `autoComplete="off"`, and password-manager suppression attributes, plus `spellCheck={false}`, `autoCorrect="off"`, `autoCapitalize="off"`, `onCopy`/`onCut` prevention, and `<form autoComplete="off" data-form-type="other">`.
   - Added Escape key dismissal (yielding to top-level overlays), backdrop click dismissal, credential-switch clearing (clearing `patToken` when leaving `workspace-pat`), and unmount cleanup in addition to cancel/close/submit wiping.
4. **CSV Import/Export Modal:** [CsvImportExportModal.tsx](kanban/web/src/features/views/CsvImportExportModal.tsx)
   - Hardened `export-zip-password-input` and `import-zip-password-input` (`type="password"`) with `autoComplete="new-password"`, `data-1p-ignore="true"`, `data-lpignore="true"`, `data-bwignore="true"`, `data-form-type="other"`, `spellCheck={false}`, `autoCorrect="off"`, `autoCapitalize="off"`, and `onCopy`/`onCut` prevention.
   - Unconditionally wipes `exportPassword` and `importPassword` on `isOpen` transition to `false`, close button, Cancel button, Escape key, backdrop dismiss, tab switch, unmount cleanup, export completion, format switch back to `csv`, non-ZIP file selection, and final commit import completion (`dryRun === false`).
5. **Report Export Modal:** [ReportExportModal.tsx](kanban/web/src/features/reports/ReportExportModal.tsx)
   - Raised minimum ZIP password length from `4` to `12` characters (`MIN_ZIP_PASSWORD_LENGTH = 12`, `MAX_ZIP_PASSWORD_LENGTH = 128`, matching backend `ReportGenerateRequest.zip_password`), updated validation errors and placeholder (`Enter encryption passphrase (min 12 characters)`), and added live length hint (`reports-zip-password-hint`).
   - Hardened `reports-zip-password-input` (`type="password"`) with `autoComplete="new-password"`, `data-1p-ignore="true"`, `data-lpignore="true"`, `data-bwignore="true"`, `data-form-type="other"`, `spellCheck={false}`, `autoCorrect="off"`, `autoCapitalize="off"`, and `onCopy`/`onCut` prevention.
   - Unconditionally wipes `zipPassword` on `isOpen` transition to `false`, close button, Cancel button, Escape key, backdrop dismiss, unchecking encryption toggle, unmount cleanup, and export completion.
6. **Tests:**
   - Added 4-category security regression suite [SEC_WEBUI_003.test.tsx](kanban/web/src/features/admin-auth/__tests__/SEC_WEBUI_003.test.tsx).
   - Updated [ReportExportModal.test.tsx](kanban/web/src/features/reports/__tests__/ReportExportModal.test.tsx) lines 629-633 from 4-char expectation to 12-char password expectation (`Secret123456!`).

## Automated Verification Evidence
- **Unit Tests & Coverage (`docs/qa/KAN-766/unit-test-results.txt`):**
  - `5` test files passed, `146/146` tests passed (`SEC_WEBUI_003.test.tsx`, `AuthCardEditorDrawer.test.tsx`, `GitRepoBindingsSection.test.tsx`, `ReportExportModal.test.tsx`, `CsvImportExportModal.test.tsx`).
  - V8 Coverage across touched modules: `99.39%` Statements, `95.98%` Branches, `99.06%` Functions, `99.35%` Lines (`maskedSecret.ts`: `100%`, `AuthCardEditorDrawer.tsx`: `99.22%`/`95.65%`/`98.14%`/`99.14%`, `ReportExportModal.tsx`: `99.20%`/`96.73%`/`100%`/`99.15%`, `CsvImportExportModal.tsx`: `99.41%`/`96.55%`/`100%`/`99.40%`, `GitRepoBindingsSection.tsx`: `100%`/`95.09%`/`100%`/`100%`).
- **Build, Lint, Typecheck, API Check & Dash Hygiene (`docs/qa/KAN-766/build-check.txt`):**
  - `pnpm --dir kanban/web typecheck` -> exit `0`
  - `pnpm --dir kanban/web lint` (`eslint . --max-warnings 0`) -> exit `0`
  - `pnpm --dir kanban/web check:api` -> exit `0`
  - `pnpm --dir kanban/web build` -> exit `0`
  - `uv run python -m scripts.check_no_dashes --all` -> exit `0`
- **Multi-Viewport Playwright Visual Proofs (`docs/qa/KAN-766/screenshots/`):**
  - Captured and visually inspected across `desktop` (`1440x900`), `tablet` (`1024x768`), and `mobile` (`390x844`) against local `vite preview` (`127.0.0.1:4179`) with Firefox `CSS.supports('-webkit-text-security', 'disc') === false` simulation:
    - `01-auth-card-masked-{desktop,tablet,mobile}.png`
    - `02-git-pat-masked-{desktop,tablet,mobile}.png`
    - `03-report-12char-validation-{desktop,tablet,mobile}.png`
- **API Specialist Review (`docs/qa/KAN-766/api-specialist-review.md`):**
  - `N/A - Pure Frontend Ticket (zero REST/WS/MCP route or schema modifications)`
