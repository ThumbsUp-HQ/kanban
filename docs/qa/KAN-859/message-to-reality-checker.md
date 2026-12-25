# Forensic Verification Map: KAN-859 ([KB-LEMMA-SEC-06])

- **Ticket:** `KAN-859` (`[KB-LEMMA-SEC-06] Ship Admin Diagnostics SecurityLemmaStudio (📐 Sub-Tab & Safe Mermaid DAG) and Progressive LemmaProofReceiptChip UI`)
- **Scope:** 28 frontend implementation, stylesheet, unit-test, and Playwright E2E files under `kanban/web/` (`0` inline `style={{}}` attributes, `0` Unicode em/en-dashes, `Object.keys(EMOJI_REGISTRY).length === 21` preserved, `ADMIN_TABS === 10` and `.admin-diag-header-actions` `children.length === 4` preserved) + 17 proof artifacts (7 root QA files + 10 annotated multi-viewport PNG screenshots) under `docs/qa/KAN-859/`.

---

## Requirement-to-File & Line Forensic Map

1. **OpenAPI 3.1 Sync, Query Keys, Frozen `EXTENDED_EMOJI_REGISTRY` & Error Catalog:**
   - `kanban/web/openapi.json` & `kanban/web/src/api/schema.gen.ts`: synchronized with `/api/v1/admin/security/lemmas`, `/api/v1/admin/security/lemmas/verify`, `/api/v1/admin/security/lemmas/receipts`, `LemmaProofReceiptOut` (23 fields), `AccessManifest.proof_receipt`, and `AdminDiagnosticsResponse.lemma_security` (verified exit `0` via `pnpm --dir kanban/web check:api` in `docs/qa/KAN-859/build-check.txt`).
   - `kanban/web/src/api/queryKeys.ts` (lines 31-34): registers `adminSecurityLemmas: () => ['admin', 'security-lemmas'] as const` and `adminSecurityLemmaReceipts: (verdict?: string) => ['admin', 'security-lemmas', 'receipts', verdict ?? 'ALL'] as const`.
   - `kanban/web/src/components/emoji/emojiRegistry.ts` (lines 199-207) & `emojiRegistry.test.ts`: keeps `EMOJI_REGISTRY` frozen at strictly `21` keys and adds frozen `EXTENDED_EMOJI_REGISTRY.securityLemma` (`📐`, domain `'Compositional Security Lemma'`, ariaLabel `'Security lemma proof receipt'`).
   - `kanban/web/src/components/help/errorHelpCatalog.ts` (lines 183-223, 327-330) & `ErrorHelpHint.test.tsx`: maps `UNKNOWN_SECURITY_LEMMA`, `INVALID_PROOF_RECEIPT`, `LEMMA_PROOF_FAILED`, and `DELEGATION_ATTENUATION_VIOLATION` to verified `wikiManifest` `#header-anchor` documentation targets.

2. **Admin Diagnostics `'lemmas'` Sub-Tab, S3.4 Uniform `404` & `<SecurityLemmaStudio />`:**
   - `kanban/web/src/features/admin/AdminDiagnosticsStudio.tsx` (lines 190-290, 580-685, 1030-1038), `kanban/web/src/app/routes.tsx` (lines 2398-2429, 2889-2905), & `kanban/web/src/app/AppShell.tsx`:
     - Preserves top-level `ADMIN_TABS` at `10` tabs and `.admin-diag-header-actions` at `4` children (`KAN-532` cadence invariant).
     - Adds `<button role="tab" data-testid="tab-lemmas">📐 Security Lemmas</button>` and route `{ path: 'lemmas', element: <AdminDiagnosticsStudio defaultTab="lemmas" /> }` under `<AdminRouteGuard>` (returning uniform S3.4 `<NotFoundView />` `404` to non-admins).
     - Mounts `<SecurityLemmaStudio />` lazily only when `activeTab === 'lemmas'` and upgrades System Health to 8 subsystems (`lemma_security`).
   - `kanban/web/src/features/admin/SecurityLemmaStudio.tsx` (lines 1-1083) & `SecurityLemmaStudio.css` (lines 1-597):
     - Renders inside `<section data-testid="panel-lemmas">` with `0` inline `style={{}}` attributes and `0` Unicode em/en-dashes (`cssTokensAudit.test.ts` verified `0` undefined CSS variables).
     - Panel header: `lemma-suite-status-badge` (`ALL PROVEN` / `STALE DEPENDENCY` / `COUNTEREXAMPLE DETECTED`), `lemma-copy-manifest-btn`, AAL2 primary CTA `rerun-formal-proof-suite-btn` (`POST /api/v1/admin/security/lemmas/verify` with `<WebSudoModalHost />` step-up replay, silent `isAal2StepUpCancelled` abort, and disabled read-only `<FieldHelpHint>` state for Workspace Admins), and `lemma-studio-doc-link`.
     - Honest TCB Grounding Callout: `<Callout role="note" testId="lemma-posture-callout">` (never `role="alert"`) explicitly stating what finite-domain `QF_BV` ROBDD, DRT, and `pg_catalog` `FORCE RLS` checks prove vs what remains enforced by runtime TCB guards.
     - 4-card posture strip: `lemma-summary-theorems`, `lemma-summary-rls-equivalence` (`PROVEN | LEAK | POSSIBLE | UNKNOWN`), `lemma-summary-drt-trials`, and `lemma-summary-spec-tree`.
     - Filter & view toolbar: `lemma-search-input`, `lemma-domain-select`, `lemma-tier-filter-group` (`lemma-tier-pill-all|sources|reuse|invariant|theorem`), `lemma-status-select`, and `lemma-dag-view-toggle` (`lemma-view-btn-matrix` | `lemma-view-btn-mermaid`).
     - Dual DAG Explorer: (a) 4-column accessible CSS matrix (`lemma-lineage-matrix`, native `<button type="button" data-testid="lemma-node-card-<ID>">` cards with `aria-pressed`, `min-height: 44px`, and pure-CSS `[data-lineage="selected" | "upstream" | "downstream" | "unrelated"]` highlighting); (b) safe Web-Worker Mermaid DAG (`<MermaidBlockView readOnly testId="lemma-mermaid-dag" />` fed by injection-safe `buildLemmaMermaidSource.ts` capped at `<= 120` nodes and `<= 360` edges, plus BT.601 dark hex luma detection in `kanban/web/src/editor/mermaid/mermaid.worker.ts` lines 36-53).
     - Forensic Node Inspector & Receipt Ledger: `lemma-inspector-panel`, `lemma-inspector-model-only-badge`, `lemma-inspector-smt-predicate` (`var(--surface-well)`), `lemma-counterexample-well` (honoring `counterexample_redacted` for Workspace Admins), `RLS_CATALOG_EQUIVALENCE` sentinel scroll/highlight, and scrubbed receipt ledger trusting server `item.integrity_verified` with `'Redacted Agent (Out of Workspace)'` anti-enumeration labeling.

3. **Non-Intrusive `<LemmaProofReceiptChip />` in `AccessInspectorPopover` & `GateTranscriptModal`:**
   - `0` lemma chips rendered on Kanban board cards, list rows, stickies grid cards, or topbar header pills.
   - `kanban/web/src/features/security-lemmas/types.ts` (lines 1-360), `LemmaProofReceiptChip.tsx` (lines 1-368), & `LemmaProofReceiptChip.css` (lines 1-170): validates unified 23-field `kb-lemma-receipt/v1` payloads via `extractSafeProofReceipt`, renders collapsed 1-line `"📐 Verified by N Security Lemmas"` toggle (`access-lemma-receipt-toggle` / `gate-lemma-receipt-toggle`) with `<EmojiHint kind="securityLemma" />` and latency badge (`Pre-verified catalog digest (<1 ms)` when `duration_us === 0`), and gates `/admin/lemmas?lemma=<theorem_id>` links exclusively to admin viewers.
   - `kanban/web/src/features/access/types.ts` & `AccessInspectorPopover.tsx` (lines 506-516) / `.css`: docks `<LemmaProofReceiptChip surface="access-inspector" />` inside `.access-inspector__proof-footer` across desktop popover and mobile `390x844` bottom sheet.
   - `kanban/web/src/features/gates/types.ts` & `GateTranscriptModal.tsx` (lines 57-61, 202-236, 816-828): docks `<LemmaProofReceiptChip surface="gate-transcript" />` in `.gate-transcript-budget-header`, expands `gate-transcript-lemma-callout` (`role="note"`), and appends `## Security Lemma Proof Receipt` to `formatTranscriptMarkdown()`.

---

## 10 Annotated Zero-Mock Multi-Viewport Screenshots (`docs/qa/KAN-859/screenshots/`)

Captured by `kanban/web/e2e/security-lemmas.spec.ts` against a live Uvicorn FastAPI (`create_app()` + strict CSP) and ephemeral PostgreSQL `kanban_template` clone connected as `kanban_app` (`FORCE ROW LEVEL SECURITY` active, `0` `page.route` / `mockApi` stubs, `0` CSP console errors):

1. `docs/qa/KAN-859/screenshots/01-lemma-studio-proven-desktop-light.png` (`1440x900` Light - `ALL PROVEN` header, `role="note"` TCB grounding callout, 4-card posture strip, filter bar)
2. `docs/qa/KAN-859/screenshots/02-lemma-studio-proven-desktop-dark.png` (`1440x900` Dark - WCAG AA dark-theme 4-card posture strip and TCB callout)
3. `docs/qa/KAN-859/screenshots/03-lemma-studio-mermaid-dag-desktop-dark.png` (`1440x900` Dark - isolated Web-Worker sanitized `blob:` SVG Mermaid 4-tier DAG + forensic node inspector)
4. `docs/qa/KAN-859/screenshots/04-lemma-studio-counterexample-desktop-light.png` (`1440x900` Light - Workspace Admin redacted counterexample witness well, `COUNTEREXAMPLE DETECTED` badge, disabled CTA, and `SHA-256 Verified` receipt ledger)
5. `docs/qa/KAN-859/screenshots/05-lemma-studio-aal2-websudo-stepup-desktop.png` (`1440x900` Light - in-place AAL2 WebSudo step-up challenge modal on `"Re-run Formal Proof Suite"`)
6. `docs/qa/KAN-859/screenshots/06-lemma-studio-tablet-portrait-light.png` (`768x1024` Light - `2x2` tablet portrait posture strip & matrix, `scrollWidth <= 768`)
7. `docs/qa/KAN-859/screenshots/07-lemma-studio-mobile-dark.png` (`390x844` Dark - `1fr` vertical mobile stack, `16px` inputs, `>= 44px` touch targets, `scrollWidth <= 390`)
8. `docs/qa/KAN-859/screenshots/08-access-inspector-receipt-desktop-light.png` (`1440x900` Light - `🛡️` `AccessInspectorPopover` with expanded `access-lemma-receipt-drawer` and Studio deep link)
9. `docs/qa/KAN-859/screenshots/09-access-inspector-receipt-mobile-bottomsheet.png` (`390x844` Light - mobile bottom-sheet `AccessInspectorPopover` with `>= 44px` receipt toggle & expanded drawer)
10. `docs/qa/KAN-859/screenshots/10-gate-transcript-receipt-desktop-dark.png` (`1440x900` Dark - `GateTranscriptModal` budget header chip & expanded `role="note"` `gate-transcript-lemma-callout`)

---

## Verification Proof Bundle Summary (`docs/qa/KAN-859/`)

1. `docs/qa/KAN-859/git-diff.patch` - Commit-scoped unified `git diff` (`5,911` lines) across all 28 `KAN-859` frontend files.
2. `docs/qa/KAN-859/unit-test-results.txt` - `TEST_EXIT=0`: `346` passed Vitest files (`5,253` passed tests; `98.83%` statements / `95.44%` branches overall; `100%` `types.ts`, `100%` / `98.68%` `LemmaProofReceiptChip.tsx`, `97.32%` / `96.55%` `buildLemmaMermaidSource.ts`, `99.04%` / `95.52%` `SecurityLemmaStudio.tsx`, `97.72%` / `95.89%` `AdminDiagnosticsStudio.tsx`, `99.13%` / `95.27%` `AccessInspectorPopover.tsx`, `100%` `emojiRegistry.ts`, `100%` / `95.91%` `errorHelpCatalog.ts`, `100%` / `96.77%` `mermaid.worker.ts`) + `5 passed` Playwright multi-viewport E2E runs (`e2e/security-lemmas.spec.ts`).
3. `docs/qa/KAN-859/build-check.txt` - `BUILD_EXIT=0`: `pnpm --dir kanban/web typecheck`, `lint` (`--max-warnings 0`), `check:api`, `build`, and `uv run python -m scripts.check_no_dashes --all`.
4. `docs/qa/KAN-859/screenshots/` - All 10 annotated PNG visual proof screenshots listed above.
5. `docs/qa/KAN-859/ui-specialist-review.md` - Attached and `APPROVED` by natively invoked `ui-designer`.
6. `docs/qa/KAN-859/api-specialist-review.md` - Attached and `APPROVED` by natively invoked `backend-architect`.
7. `docs/qa/KAN-859/changed-files-manifest.txt` - `sha256sum` manifest verified with `sha256sum -c --quiet`.
8. `docs/qa/KAN-859/message-to-reality-checker.md` - This forensic verification map.
