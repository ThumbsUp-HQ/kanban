# Verification Proof Packet - KAN-935 (Round 2)

- **Ticket:** KAN-935 (`[DESIGN-AUDIT-12] Pin sticky scroll body/footer in AI Provider and Agent drawers and align Auth Card footer baseline`)
- **Branch:** `fix/kan935-r2` (branched from local `main` at `efc5fe1cd`)
- **Scope:** Round-2 remediation of all 3 Grade B- defects while remaining strictly disjoint from `AuthCardEditorDrawer.tsx` and KAN-937 test blocks. Zero inline `style={{}}` added. Zero changes outside authorized target CSS/test files and `docs/qa/KAN-935/`.
- **API Review:** `docs/qa/KAN-935/api-specialist-review.md` (`N/A - UI-Only Ticket`)

## Round-2 Defect Fixes

1. **`<= 90dvh` `.kb-modal-card` Max-Height Enforcement:**
   - Verified literal `max-height: min(90dvh, calc(100dvh - 32px));` on `.kb-modal-card` in `kanban/web/src/features/admin-ai/aiStudio.css` (`L243`), `kanban/web/src/features/admin-agents/agentStudio.css` (`L291`), and `.auth-modal-dialog` in `kanban/web/src/features/admin-auth/adminAuth.css` (`L882`).
   - Updated the two overriding `max-height: 94vh;` rules in `kanban/web/src/features/admin-runners/runnerStudio.css` (`L132`, `L568`) to `max-height: min(90dvh, calc(100dvh - 32px));` so the production Vite bundle no longer inflates `.kb-modal-card` to `94vh`.
   - Verified live Chromium telemetry: `drawerHeight = 810px / 900px (90%)` on desktop `1440x900` and `691.19px / 768px (90%)` on tablet `1024x768` across all 8 AI Provider and Agent Definition captures.
2. **Pinned Auth Card Drawer Header (CSS-Only Shell):**
   - Updated `.auth-editor-drawer` in `kanban/web/src/features/admin-auth/adminAuth.css` to a flex-column shell with `height: 100vh; height: 100dvh; overflow: hidden;`, added `.auth-editor-drawer > form { display: flex; flex-direction: column; flex: 1 1 auto; min-height: 0; overflow-y: auto; }`, and set `flex-shrink: 0;` on `.auth-editor-header`, `.auth-editor-error`, `.auth-presets-bar`, and `.auth-editor-actions` (`margin-top: auto; position: sticky; bottom: 0;`).
   - Verified live Chromium telemetry: `headerRect.top = 32px (>= 0)` and `footerRect.bottom = 899.66 / 900` (desktop) and `767.66 / 768` (tablet) across all 4 Auth Card captures.
3. **Literal `min-height: 36px` Equalized Button Height Spec:**
   - Updated `.auth-editor-actions .auth-studio-add-btn, .auth-editor-actions .auth-btn-secondary` in `kanban/web/src/features/admin-auth/adminAuth.css` to `height: 36px; min-height: 36px; box-sizing: border-box; display: inline-flex; align-items: center; justify-content: center; line-height: 1.25;`.
   - Updated the matching KAN-935 CSS contract test in `kanban/web/src/features/admin-auth/AuthCardEditorDrawer.test.tsx` (`L3108-L3132`) to assert the pinned header flex-column shell and `height: 36px; min-height: 36px;`.
   - Verified live Chromium telemetry: `Test Handshake`, `Cancel`, and `Create Card` all measure `height: 36px`, `primaryVsCancelHeightDelta = 0`, `primaryVsHandshakeHeightDelta = 0`, and `0px` top/bottom deltas across all 4 Auth Card captures.

## Turn-1 Primary Source & Evidence Files

| File | Total Lines | Verified Range(s) | What Changed / Proves |
| :--- | :---: | :--- | :--- |
| `kanban/web/src/features/admin-ai/aiStudio.css` | 1291 | `L231-L296` | Literal `max-height: min(90dvh, calc(100dvh - 32px));` on `.kb-modal-card` and flex-column scroll shell. |
| `kanban/web/src/features/admin-agents/agentStudio.css` | 801 | `L279-L354` | Matching `max-height: min(90dvh, calc(100dvh - 32px));` and flex-column scroll shell. |
| `kanban/web/src/features/admin-runners/runnerStudio.css` | 661 | `L132`, `L568` | Replaced overriding `max-height: 94vh;` with `max-height: min(90dvh, calc(100dvh - 32px));`. |
| `kanban/web/src/features/admin-auth/adminAuth.css` | 1384 | `L421-L455`, `L585-L615` | Pinned `.auth-editor-drawer` flex-column shell (`overflow: hidden`), scrollable `> form`, `flex-shrink: 0` header/footer, and `height: 36px; min-height: 36px;` equalized buttons. |
| `kanban/web/src/features/admin-auth/AuthCardEditorDrawer.test.tsx` | 3132 | `L3108-L3132` | KAN-935 CSS assertions updated for pinned drawer shell and `36px` equalized button spec. |
| `docs/qa/KAN-935/unit-test-results.txt` | 26 | `L1-L26` | Verbatim Vitest output: 3 test files passed, 169 passed, 0 failed (`EXIT_CODE=0`). |
| `docs/qa/KAN-935/build-check.txt` | 36 | `L1-L36` | Verbatim `typecheck`, scoped `eslint --max-warnings 0`, `vite build`, and `check_no_dashes.py --all` output (`EXIT_CODE=0`). |
| `docs/qa/KAN-935/visual-telemetry.json` | 774 | `L1-L774` | Live Chromium DOM rects and computed styles for all 12 captures. |
| `docs/qa/KAN-935/git-diff.patch` | 104 | `L1-L104` | Round-2 code diff scoped to `kanban/web/src/`. |

## Turn-2 Visual Proof Screenshots (12 Captures)

All 12 screenshots were captured via headless Chromium against the production `vite preview` build (`dist/`) with hermetic local `/api/v1/*` fixtures and WebSocket stub (never touching `192.168.1.101` or `k.hackedyour.info`), with Advanced Settings expanded on every drawer. A dimmed background offline sync indicator appears behind the modal backdrop in the hermetic offline preview; it does not affect drawer layout, scroll behavior, or button alignment.

- `docs/qa/KAN-935/screenshots/ai-provider-drawer-light-desktop.png` (1440x900 Light, `hdrTop=62`, `ftrBot=838/900`, `drawerH=810/900 (90%)`)
- `docs/qa/KAN-935/screenshots/ai-provider-drawer-dark-desktop.png` (1440x900 Dark, `hdrTop=62`, `ftrBot=838/900`, `drawerH=810/900 (90%)`)
- `docs/qa/KAN-935/screenshots/ai-provider-drawer-light-tablet.png` (1024x768 Light, `hdrTop=55.41`, `ftrBot=712.59/768`, `drawerH=691.19/768 (90%)`)
- `docs/qa/KAN-935/screenshots/ai-provider-drawer-dark-tablet.png` (1024x768 Dark, `hdrTop=55.41`, `ftrBot=712.59/768`, `drawerH=691.19/768 (90%)`)
- `docs/qa/KAN-935/screenshots/agent-definition-drawer-light-desktop.png` (1440x900 Light, `hdrTop=62`, `ftrBot=838/900`, `drawerH=810/900 (90%)`)
- `docs/qa/KAN-935/screenshots/agent-definition-drawer-dark-desktop.png` (1440x900 Dark, `hdrTop=62`, `ftrBot=838/900`, `drawerH=810/900 (90%)`)
- `docs/qa/KAN-935/screenshots/agent-definition-drawer-light-tablet.png` (1024x768 Light, `hdrTop=55.41`, `ftrBot=712.59/768`, `drawerH=691.19/768 (90%)`)
- `docs/qa/KAN-935/screenshots/agent-definition-drawer-dark-tablet.png` (1024x768 Dark, `hdrTop=55.41`, `ftrBot=712.59/768`, `drawerH=691.19/768 (90%)`)
- `docs/qa/KAN-935/screenshots/auth-card-drawer-light-desktop.png` (1440x900 Light, `hdrTop=32`, `ftrBot=899.66/900`, `btns=36/36/36`, `dH=0`)
- `docs/qa/KAN-935/screenshots/auth-card-drawer-dark-desktop.png` (1440x900 Dark, `hdrTop=32`, `ftrBot=899.66/900`, `btns=36/36/36`, `dH=0`)
- `docs/qa/KAN-935/screenshots/auth-card-drawer-light-tablet.png` (1024x768 Light, `hdrTop=32`, `ftrBot=767.66/768`, `btns=36/36/36`, `dH=0`)
- `docs/qa/KAN-935/screenshots/auth-card-drawer-dark-tablet.png` (1024x768 Dark, `hdrTop=32`, `ftrBot=767.66/768`, `btns=36/36/36`, `dH=0`)
