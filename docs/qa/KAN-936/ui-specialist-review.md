UX/UI Specialist Review - KAN-936 [DESIGN-AUDIT-13a]
Branch Commit Audited: 019c94561 (feat/KAN-936 pre-merge head; target-file SHA-256 digests anchored in docs/qa/KAN-936/changed-files-manifest.txt)
Verdict: APPROVED

Visual & Source Audit (all 6 PNGs read at high resolution + diff + test/build packet):
1. Footer order `[Cancel] [Primary]`:
   - `AttachHookDialog` (`attach-hook-dark.png`, `attach-hook-light.png`): `[Cancel] [Attach Hook]`.
   - `McpAccessStudio` (`mcp-mint-dark.png`, `mcp-mint-light.png`): `[Cancel] [Mint Key]`.
   - `QuickCreateIssueModal` (`quick-create-dark.png`, `quick-create-light.png`): `[Cancel] [Create Work Item]` (and heading `New Work Item in KAN`).
2. Unified `16x16` inline SVG `X` close button (`aria-label="Close dialog"`):
   - Verified in all 3 headers (plus post-create dialog in `QuickCreateIssueModal.tsx`), zero literal `"x"` or glyph text, crisp alignment and hover/focus styles in both light and dark modes.
3. `McpAccessStudio` copy & progressive disclosure:
   - `(meatloaf-bot)` removed from global title (`Global Cross-Workspace Bot Keys`).
   - Plain warning copy shown in `Overprivileged Key Warning` callout; `bits 64/128` and `mask 31` moved inside collapsed `<AdvancedSection title="Technical details" defaultOpen={false}>`.
4. Hygiene, contrast, and verification packet:
   - Zero "Reconnecting..." or offline toasts in any of the 6 PNGs.
   - Clean WCAG AA contrast across light and dark modes.
   - `docs/qa/KAN-936/unit-test-results.txt`: 12 files passed, 396 passed (396), 98.41% stmts / 95.11% branch / 99.07% funcs / 98.75% lines, literal `EXIT=0`.
   - `docs/qa/KAN-936/build-check.txt`: typecheck, lint, vite build, `check_no_dashes --all`, literal `EXIT=0`.
   - Non-blocking note: on `mcp-mint-*` captures, the scrollable modal body places the `Technical details` toggle right behind the sticky footer at default scroll position; standard scroll reaches it cleanly.
