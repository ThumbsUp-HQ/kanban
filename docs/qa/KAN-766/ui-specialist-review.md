# UI & UX Specialist Gate Review - KAN-766 (`SEC-WEBUI-003`)

- **Ticket:** `KAN-766` (`[SEC-WEBUI-003][MEDIUM] Write-only admin secrets displayed in cleartext on Firefox and retained in React state across modal close`, `CWE-549`)
- **Reviewed Commit (`main`):** `acaf30f259530686941326f863bbd145570960c6` (`HEAD` `f280adbb354d1d4dfed5d53b3c654ada484482c9`)
- **Specialist Agent:** `ux-architect` (ArchitectUX - Native Read-Only Custom Subagent)
- **Gate Scope:** UI Specialist Gate (Cross-Browser Secret Masking, Password-Manager & Clipboard Suppression, 12-Character ZIP Passphrase UX Parity, Volatile React Secret Wiping, Zero Inline `style={{}}` CSP Audit, and Multi-Viewport Responsive Ergonomics)
- **Verdict:** **APPROVED**

---

## 1. Artifacts & Visual Proof Audited Directly From Disk

1. `kanban/web/src/components/security/maskedSecret.ts` (lines `1-112`)
2. `kanban/web/src/features/admin-auth/AuthCardEditorDrawer.tsx` (lines `1-2102`)
3. `kanban/web/src/features/workflows/GitRepoBindingsSection.tsx` (lines `1-587`)
4. `kanban/web/src/features/views/CsvImportExportModal.tsx` (lines `1-744`)
5. `kanban/web/src/features/reports/ReportExportModal.tsx` (lines `1-538`)
6. `kanban/web/src/features/admin-auth/__tests__/SEC_WEBUI_003.test.tsx` (lines `1-1066`)
7. `docs/qa/KAN-766/git-diff.patch`, `docs/qa/KAN-766/unit-test-results.txt`, `docs/qa/KAN-766/build-check.txt`, and `docs/qa/KAN-766/message-to-reality-checker.md`
8. All 9 Playwright PNG screenshots in `docs/qa/KAN-766/screenshots/` inspected visually via `read_file`:
   - `docs/qa/KAN-766/screenshots/01-auth-card-masked-desktop.png` (`1440x900`)
   - `docs/qa/KAN-766/screenshots/01-auth-card-masked-tablet.png` (`1024x768`)
   - `docs/qa/KAN-766/screenshots/01-auth-card-masked-mobile.png` (`390x844`)
   - `docs/qa/KAN-766/screenshots/02-git-pat-masked-desktop.png` (`1440x900`)
   - `docs/qa/KAN-766/screenshots/02-git-pat-masked-tablet.png` (`1024x768`)
   - `docs/qa/KAN-766/screenshots/02-git-pat-masked-mobile.png` (`390x844`)
   - `docs/qa/KAN-766/screenshots/03-report-12char-validation-desktop.png` (`1440x900`)
   - `docs/qa/KAN-766/screenshots/03-report-12char-validation-tablet.png` (`1024x768`)
   - `docs/qa/KAN-766/screenshots/03-report-12char-validation-mobile.png` (`390x844`)

---

## 2. Secret Input Ergonomics, Clipboard/Manager Hardening & State Wiping Audit

### 2.1 Cross-Browser Secret Masking Without Password-Manager Prompt Regressions
- **Shared Masking Engine (`kanban/web/src/components/security/maskedSecret.ts:12-112`):**
  - `supportsWebkitTextSecurity()` (`lines 18-26`) probes `CSS.supports('-webkit-text-security', 'disc')` and falls back to `false` for Firefox / Gecko user agents when `CSS` is unavailable.
  - On Chromium / WebKit browsers, `type="text"` inputs with `.kb-masked-api-key` continue using native CSS disc masking while suppressing unwanted browser password-save popups on admin credentials.
  - On Firefox / Gecko (`webkitSupported === false`), `getMaskedSecretDisplayValue()` (`lines 87-96`) renders bullet glyphs (`\u2022`) in the DOM `value` so cleartext never enters the DOM or screen, while `computeNextMaskedSecret()` / `resolveNextSecretValue()` (`lines 31-82, 101-112`) accurately reconstructs character appends, middle insertions, cursor-positioned backspaces, and long 256-character pastes.
- **Password-Manager, IME & Clipboard Suppression Across All 4 Surfaces:**
  - `AuthCardEditorDrawer.tsx` OIDC/OAuth2 `Client Secret` (`lines 1145-1174`) and LDAP `Bind DN Password` (`lines 1277-1306`) as well as `GitRepoBindingsSection.tsx` `Personal Access Token (PAT)` (`lines 526-555`) enforce `autoComplete="off"`, `spellCheck={false}`, `autoCorrect="off"`, `autoCapitalize="off"`, `inputMode="text"`, `data-1p-ignore="true"`, `data-lpignore="true"`, `data-bwignore="true"`, `data-form-type="other"`, `<form autoComplete="off" data-form-type="other">`, and `onCopy` / `onCut` `e.preventDefault()` clipboard exfiltration guards.
  - `CsvImportExportModal.tsx` (`lines 480-499, 580-598`) and `ReportExportModal.tsx` (`lines 435-456`) enforce native `type="password"` with `autoComplete="new-password"`, `spellCheck={false}`, `autoCorrect="off"`, `autoCapitalize="off"`, `data-1p-ignore="true"`, `data-lpignore="true"`, `data-bwignore="true"`, `data-form-type="other"`, and `onCopy` / `onCut` prevention.

### 2.2 12-Character Minimum ZIP Passphrase Alignment in `ReportExportModal`
- **Backend & CSV Modal Parity (`ReportExportModal.tsx:41-42, 227-236, 440-461`):**
  - Raised `MIN_ZIP_PASSWORD_LENGTH` from `4` to `12` (`MAX_ZIP_PASSWORD_LENGTH = 128`), matching `CsvImportExportModal.tsx:155` and backend `ReportGenerateRequest.zip_password`.
  - Updated placeholder (`Enter encryption passphrase (min 12 characters)`), validation banner (`Password protection requires at least 12 characters.`), and live character progress hint (`data-testid="reports-zip-password-hint"`, `Minimum 12 characters required (X/12).` -> `Password meets minimum length (12+ characters).`), preventing frustrating client-vs-server validation mismatches.

### 2.3 Unconditional Volatile Secret Wiping Across Dismissal & Completion Paths
- **`AuthCardEditorDrawer.tsx` (`lines 244-274, 337-345, 718, 800, 1195, 1327, 2091`):** Wipes `secretInput`, `replaceSecret`, `googleJsonPasteText`, `googleJsonError`, and `fileInputRef` on `isOpen` transition to `false`, header close, footer `Cancel`, `Escape` key (`useFocusTrap`), backdrop click (`useBackdropDismiss`), unchecking `Replace Stored Secret`, `card` prop change, save completion, and unmount.
- **`GitRepoBindingsSection.tsx` (`lines 70-120, 223, 508-513, 568`):** Wipes `patToken` on `Cancel`, `Escape` key (yielding when `isTopLevelOverlayOpen()` is active), backdrop click, switching `credential` away from `workspace-pat`, modal re-open, bind completion, and unmount.
- **`CsvImportExportModal.tsx` (`lines 101-162, 193, 262, 275-277, 336, 379, 442-445, 515`):** Wipes `exportPassword` and `importPassword` on `isOpen` transition to `false`, header close, `Cancel`, `Escape` key, backdrop click, Export/Import tab switch, format switch to `csv`, non-`.zip` file selection, export/template download completion, and final `Confirm Import` (`dryRun === false`), while thoughtfully retaining `importPassword` across `Preview Import` (`dryRun === true`) so operators do not have to re-enter the decryption passphrase between Dry-Run Preview and Confirm Import.
- **`ReportExportModal.tsx` (`lines 81-120, 260, 306, 413-418, 503`):** Wipes `zipPassword` on `isOpen` transition to `false`, header close, `Cancel`, `Escape` key, backdrop click, unchecking the AES-256 ZIP checkbox, export download completion, and unmount.

---

## 3. CSS Architecture, Zero Inline `style={{}}` & Multi-Viewport Visual Audit

- **Zero Inline `style={{}}` Attributes:** Audited all 5 touched source files (`maskedSecret.ts`, `AuthCardEditorDrawer.tsx`, `GitRepoBindingsSection.tsx`, `CsvImportExportModal.tsx`, `ReportExportModal.tsx`) and confirmed **zero** inline `style=` JSX attributes anywhere (`SEC_WEBUI_003.test.tsx:969-970` also verifies `container.querySelectorAll('[style]').length === 0` under `[data-theme="dark"]`).
- **Multi-Viewport Visual Proof Inspection (`docs/qa/KAN-766/screenshots/` under Firefox `CSS.supports('-webkit-text-security', 'disc') === false`):**
  1. **Auth Card Editor Drawer (`01-auth-card-masked-{desktop,tablet,mobile}.png`):**
     - Across `1440x900` desktop and `1024x768` tablet, the right-hand `Add Authentication Card` drawer maintains clean two-column label/control alignment, clear focus ring around `Client Secret`, and crisp bullet masking with zero cleartext exposure.
     - On `390x844` mobile, fields stack cleanly into a single full-width column with full-width touch-friendly footer buttons (`Cancel`, `Create Card`, `Test Handshake`) and zero horizontal overflow.
  2. **Bind Git Repository Modal (`02-git-pat-masked-{desktop,tablet,mobile}.png`):**
     - Across `1440x900`, `1024x768`, and `390x844`, the `Bind Git Repository (:ro Bare Mirror)` dialog renders the SSRF security callout, credential selector (`Workspace Personal Access Token (PAT)`), bullet-masked `Personal Access Token (PAT)` field, and sticky `Cancel` / `Bind Repository` footer cleanly within viewport bounds.
  3. **Report Export 12-Char Validation (`03-report-12char-validation-{desktop,tablet,mobile}.png`):**
     - Across `1440x900`, `1024x768`, and `390x844`, `Export Report` displays the top validation alert (`Password protection requires at least 12 characters.`), format pills (wrapping cleanly into two rows on `390x844` mobile), checked AES-256 encryption card with masked 11-character input and live `Minimum 12 characters required (11/12).` counter, and responsive action footer (2x2 button grid on `390x844` mobile) with zero horizontal clipping.

---

## 4. Test Coverage & Static Build Gate Verification

- **Unit & Non-Regression Tests (`docs/qa/KAN-766/unit-test-results.txt`):**
  - `5` test suites (`SEC_WEBUI_003.test.tsx`, `AuthCardEditorDrawer.test.tsx`, `GitRepoBindingsSection.test.tsx`, `ReportExportModal.test.tsx`, `CsvImportExportModal.test.tsx`), `146 passed (146)` in `22.34s`.
  - V8 coverage across all 5 modules: **`99.39%` Statements / `95.98%` Branches / `99.06%` Functions / `99.35%` Lines** (`maskedSecret.ts`: `100%` across all metrics; `AuthCardEditorDrawer.tsx`: `99.22%` Stmts / `95.65%` Branch; `ReportExportModal.tsx`: `99.20%` Stmts / `96.73%` Branch; `CsvImportExportModal.tsx`: `99.41%` Stmts / `96.55%` Branch; `GitRepoBindingsSection.tsx`: `100%` Stmts / `95.09%` Branch), exceeding `>=95%` on every module.
- **Static & Build Gates (`docs/qa/KAN-766/build-check.txt`):**
  - `tsc -b --noEmit`, `eslint . --max-warnings 0`, `check:api`, `vite build`, and `scripts.check_no_dashes --all` all passed with `0` errors and `0` warnings.

---

## 5. Gate Decision

**Verdict: `APPROVED`**

Commit `acaf30f259530686941326f863bbd145570960c6` (`HEAD` `f280adbb354d1d4dfed5d53b3c654ada484482c9`) closes `SEC-WEBUI-003` (`CWE-549`) additively across `maskedSecret.ts`, `AuthCardEditorDrawer.tsx`, `GitRepoBindingsSection.tsx`, `CsvImportExportModal.tsx`, and `ReportExportModal.tsx` with cross-browser Firefox/Chromium secret masking, password-manager and clipboard suppression, 12-character ZIP passphrase parity, unconditional volatile secret wiping, zero inline `style={{}}` attributes, verified multi-viewport responsive ergonomics (`1440x900`, `1024x768`, `390x844`), and `99.39%` statement / `95.98%` branch test coverage.
