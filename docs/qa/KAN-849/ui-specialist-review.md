# UI & Accessibility Specialist Review: KAN-849 (`[KB-TRUST-SONAR-WEB-10]`)

## Scope & Inspected Artifacts
Note: Four files in the codebase reside in different feature subdirectories than listed in the brief (`CsvImportExportModal.tsx` and `SwimlaneBoardGrid.tsx` are in `features/views/`, `TimelineView.tsx` is in `features/timeline/`, and `GateTranscriptModal.tsx` is in `features/gates/`). All actual workspace files were inspected directly:
- [docs/qa/KAN-849/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-849/git-diff.patch)
- [SparkleOverlayPortal.tsx](file:///home/adamoutler/kanban/kanban/web/src/editor/sparkle/SparkleOverlayPortal.tsx#L1-L166) & [sparkle.css](file:///home/adamoutler/kanban/kanban/web/src/editor/sparkle/sparkle.css#L1-L80)
- [ManageAccessModal.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/access/ManageAccessModal.tsx#L1-L640) & [ManageAccessModal.css](file:///home/adamoutler/kanban/kanban/web/src/features/access/ManageAccessModal.css#L1-L426)
- [HardWipOverrideModal.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/board/HardWipOverrideModal.tsx#L1-L127)
- [OAuthClientGovernanceStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/oauth/OAuthClientGovernanceStudio.tsx#L1-L1556) & [OAuthClientGovernanceStudio.css](file:///home/adamoutler/kanban/kanban/web/src/features/oauth/OAuthClientGovernanceStudio.css#L1-L800)
- [TouchReorderPopover.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/views/TouchReorderPopover.tsx#L1-L241)
- [CommandPalette.tsx](file:///home/adamoutler/kanban/kanban/web/src/app/CommandPalette.tsx#L1-L1067)
- [InPlaceSwitcherDropdown.tsx](file:///home/adamoutler/kanban/kanban/web/src/components/entity/InPlaceSwitcherDropdown.tsx#L1-L282)
- [CommentComposer.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/activity/CommentComposer.tsx#L1-L904)
- [CustomFieldDefinitionEditor.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/custom-fields/CustomFieldDefinitionEditor.tsx#L1-L2616) & [custom-fields.css](file:///home/adamoutler/kanban/kanban/web/src/features/custom-fields/custom-fields.css#L1-L2120)
- [board.css](file:///home/adamoutler/kanban/kanban/web/src/features/board/board.css#L1-L901), [BoardCard.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/board/BoardCard.tsx#L1-L595), & [BoardCard.test.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/board/BoardCard.test.tsx#L1-L200)
- [PlaneImportStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/admin-imports/PlaneImportStudio.tsx#L1-L1016) & [PlaneImportStudio.css](file:///home/adamoutler/kanban/kanban/web/src/features/admin-imports/PlaneImportStudio.css#L1-L490)
- [CsvImportExportModal.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/views/CsvImportExportModal.tsx#L1-L757)
- [OutlineAndVersionsRail.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/docs/OutlineAndVersionsRail.tsx#L1-L828), [DocsTreeNav.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/docs/DocsTreeNav.tsx#L1-L597), & [DocsWorkspaceView.css](file:///home/adamoutler/kanban/kanban/web/src/features/docs/DocsWorkspaceView.css#L1-L1306)
- [YourWorkView.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/your-work/YourWorkView.tsx#L1-L421)
- [TimelineView.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/timeline/TimelineView.tsx#L1-L838)
- [GateTranscriptModal.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/gates/GateTranscriptModal.tsx#L1-L1031) & [gates.css](file:///home/adamoutler/kanban/kanban/web/src/features/gates/gates.css#L1-L677)
- [ActivitySection.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/activity/ActivitySection.tsx#L1-L465)
- [SwimlaneBoardGrid.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/views/SwimlaneBoardGrid.tsx#L1-L682)
- [useBackdropDismiss.ts](file:///home/adamoutler/kanban/kanban/web/src/hooks/useBackdropDismiss.ts#L1-L242)
- [hiddenDomPruner.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/clipboard/hiddenDomPruner.ts#L1-L512), [mermaidClient.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/mermaid/mermaidClient.ts#L1-L291), [documentTitle.ts](file:///home/adamoutler/kanban/kanban/web/src/app/documentTitle.ts#L1-L69), & [styleProbe.ts](file:///home/adamoutler/kanban/kanban/web/e2e/support/styleProbe.ts#L1-L114)
- [ManageAccessModal.a11y.test.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/access/__tests__/ManageAccessModal.a11y.test.tsx#L1-L439)
- [kan-849-a11y-screenshots.spec.ts](file:///home/adamoutler/kanban/kanban/web/e2e/qa/kan-849-a11y-screenshots.spec.ts#L1-L203)
- Multi-Viewport Visual Screenshots:
  - [01-board-card-key-target-desktop.png](file:///home/adamoutler/kanban/docs/qa/KAN-849/screenshots/01-board-card-key-target-desktop.png)
  - [01-board-card-key-target-tablet.png](file:///home/adamoutler/kanban/docs/qa/KAN-849/screenshots/01-board-card-key-target-tablet.png)
  - [01-board-card-key-target-mobile.png](file:///home/adamoutler/kanban/docs/qa/KAN-849/screenshots/01-board-card-key-target-mobile.png)
  - [02-custom-fields-a11y-desktop.png](file:///home/adamoutler/kanban/docs/qa/KAN-849/screenshots/02-custom-fields-a11y-desktop.png)
  - [02-custom-fields-a11y-tablet.png](file:///home/adamoutler/kanban/docs/qa/KAN-849/screenshots/02-custom-fields-a11y-tablet.png)
  - [02-custom-fields-a11y-mobile.png](file:///home/adamoutler/kanban/docs/qa/KAN-849/screenshots/02-custom-fields-a11y-mobile.png)

## Technical & UX Assessment

### 1. Inline Completion Portal (`SparkleOverlayPortal.tsx` & `sparkle.css`)
- [SparkleOverlayPortal.tsx](file:///home/adamoutler/kanban/kanban/web/src/editor/sparkle/SparkleOverlayPortal.tsx#L142-L163) replaces the non-semantic trigger with `<button type="button" ref={badgeRef} className={...} aria-label="Accept AI suggestion (Tab)" tabIndex={-1} data-testid={testId} onClick={handleClick} onPointerDown={handlePointerDown} onContextMenu={handleContextMenu}>`.
- `tabIndex={-1}` preserves non-focus-stealing inline editing UX while semantic `<button type="button">` natively handles Enter/Space and resolves Sonar S1082 + jsx-a11y findings. A `sparkle-sr-only` polite live region announces completions cleanly (`L155-L163`).
- Positioning relies strictly on CSSOM `style.transform` and `style.display` (CSP compliant). [sparkle.css](file:///home/adamoutler/kanban/kanban/web/src/editor/sparkle/sparkle.css#L6-L61) cleanly resets button chrome (`18x18px`, `border: none; padding: 0; background: transparent;`) and disables animation/transition under `prefers-reduced-motion: reduce` (`opacity: 1 !important`).

### 2. Dialog Backdrop, Escape Dismissal & Nested Event Propagation
- [HardWipOverrideModal.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/board/HardWipOverrideModal.tsx#L27-L72) wires `useBackdropDismiss`, binds a window `Escape` listener gated by `!isTopLevelOverlayOpen()`, marks `.hard-wip-modal-overlay` with `role="presentation"`, and removes `onClick` `stopPropagation` from the inner `role="dialog"`.
- [TouchReorderPopover.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/views/TouchReorderPopover.tsx#L112-L135) handles `Escape` (plus `stopPropagation`) on `.touch-reorder-overlay` and marks `.touch-reorder-backdrop` `role="presentation"`.
- [GateTranscriptModal.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/gates/GateTranscriptModal.tsx#L484-L631) sets `role="presentation"` on `.gate-transcript-backdrop` paired with `useBackdropDismiss`.
- [OAuthClientGovernanceStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/oauth/OAuthClientGovernanceStudio.tsx#L964-L977) applies `role="presentation"` to `inspect-modal-backdrop` and removes `onClick` `stopPropagation` from `inspect-modal-card` (`role="dialog" aria-modal="true" aria-label="OAuth Client Details"`).
- Similarly verified across [docs/qa/KAN-849/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-849/git-diff.patch): redundant dialog `onClick` `stopPropagation` handlers were removed from `AuthCardEditorDrawer.tsx`, `DeleteBlastRadiusModal.tsx`, `MakeCopyDialog.tsx`, `StickyPromotePreviewModal.tsx`, `AttachHookDialog.tsx`, `DefaultWorkflowHooksStudio.tsx`, `DryRunDrawer.tsx`, and `GitRepoBindingsSection.tsx`.
- [DocsTreeNav.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/docs/DocsTreeNav.tsx#L440-L482) moves `e.stopPropagation()` onto semantic `<button>` controls instead of wrapper `<div>` elements.
- [ActivitySection.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/activity/ActivitySection.tsx#L100-L128) delegates link-copy clicks via `sectionRef` inside `useEffect` instead of attaching an interactive `onClick` to JSX `<section>`.
- [SwimlaneBoardGrid.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/views/SwimlaneBoardGrid.tsx#L556-L586) guards selection-checkbox clicks inside card `onClick` instead of keeping `onClick` `stopPropagation` on `<label>`.

### 3. Listbox/Option Keyboard Semantics, Focus Rings & Responsive Overflow
- [ManageAccessModal.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/access/ManageAccessModal.tsx#L343-L370) & [ManageAccessModal.css](file:///home/adamoutler/kanban/kanban/web/src/features/access/ManageAccessModal.css#L195-L425): Principal search results expose `role="listbox"`, `role="option"`, `aria-selected`, `tabIndex={0}`, `Enter`/`' '` `onKeyDown` handlers, visible `:focus-visible` inset ring (`outline: 2px solid var(--accent-primary, #3b82f6); outline-offset: -2px;`), and 44px touch targets on mobile/coarse pointers.
- [CommandPalette.tsx](file:///home/adamoutler/kanban/kanban/web/src/app/CommandPalette.tsx#L152-L228) & [CommandPalette.tsx](file:///home/adamoutler/kanban/kanban/web/src/app/CommandPalette.tsx#L998-L1013): `wsFeatures` and `projEffective` short-circuit cleanly when `!isOpen || cacheEpoch < 0`; `<li role="option" aria-selected={isSelected} aria-label={opt.title} tabIndex={-1}` adds `Enter`/`Space` `onKeyDown` invoking `executeOption(opt)` alongside combobox `aria-activedescendant`.
- [InPlaceSwitcherDropdown.tsx](file:///home/adamoutler/kanban/kanban/web/src/components/entity/InPlaceSwitcherDropdown.tsx#L124-L258): `item`, `show-more`, and `action` `role="option"` elements include `tabIndex={-1}` and `Enter`/`Space` `onKeyDown`.
- [CommentComposer.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/activity/CommentComposer.tsx#L771-L790): `@mention` autocomplete `li[role="option"]` adds `tabIndex={-1}` and `Enter`/`Space` `onKeyDown` calling `applyMention(item.handle)`.
- [CustomFieldDefinitionEditor.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/custom-fields/CustomFieldDefinitionEditor.tsx#L905-L942) & [custom-fields.css](file:///home/adamoutler/kanban/kanban/web/src/features/custom-fields/custom-fields.css#L477-L967): `<ul className="custom-fields-def-list" role="listbox" aria-label="Custom field definitions">` and `<li role="option" aria-selected={isSelected} tabIndex={0}` with `Enter`/`Space` `onKeyDown`, `.custom-fields-def-item:focus-visible` ring, and mobile `@media (max-width: 768px)` `.custom-fields-editor-layout { overflow-x: hidden; overflow-y: visible; }` preventing horizontal overflow while keeping stacked sticky/tall blocks unobstructed.
- [OutlineAndVersionsRail.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/docs/OutlineAndVersionsRail.tsx#L595-L702) & [DocsWorkspaceView.css](file:///home/adamoutler/kanban/kanban/web/src/features/docs/DocsWorkspaceView.css#L762-L984): `docs-issue-picker-list` and `docs-version-list` implement `role="listbox"` with `aria-label`, `role="option"` + `aria-selected` + `tabIndex={0}` + `Enter`/`Space`, and `:focus-visible` focus rings.
- [PlaneImportStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/admin-imports/PlaneImportStudio.tsx#L504-L529), [PlaneImportStudio.css](file:///home/adamoutler/kanban/kanban/web/src/features/admin-imports/PlaneImportStudio.css#L110-L113), & [CsvImportExportModal.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/views/CsvImportExportModal.tsx#L552-L568): file dropzones implement `role="button"`, `tabIndex={0}`, `aria-label`, `e.target !== fileInputRef.current` click guards, `Enter`/`Space` keyboard activation, and `:focus-visible` outlines.
- [YourWorkView.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/your-work/YourWorkView.tsx#L343-L355): composite `article.your-work-card` guards `if (e.target !== e.currentTarget) return;` in `onKeyDown` so nested interactive descendants do not trigger parent card `handleOpenPeek`.
- [TimelineView.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/timeline/TimelineView.tsx#L759-L784): unscheduled `timeline-track-row` conditionally sets `tabIndex={!geom ? 0 : undefined}`, `aria-label`, and `Enter`/`Space` `onKeyDown` only when `!issue.start_date && !issue.due_date`.

### 4. WCAG 2.5.8 Target Size, ReDoS, Cache & TS Reliability
- [board.css](file:///home/adamoutler/kanban/kanban/web/src/features/board/board.css#L492-L506): `.board-card-key` removes `min-width: 0;` and sets `min-height: 24px; min-width: 24px; padding: 2px 4px; box-sizing: border-box;` to guarantee WCAG 2.5.8 24x24px target size without distorting card headers.
- [hiddenDomPruner.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/clipboard/hiddenDomPruner.ts#L174-L198): `hasZeroScaleTransform` replaces backtracking regex constructs with linear `SCALE_FN_RE` + `CSS_NUMERIC_ARG_RE` scanning (S5852).
- [documentTitle.ts](file:///home/adamoutler/kanban/kanban/web/src/app/documentTitle.ts#L16): `stripLeadingThumb` uses non-overlapping alternation `/^(?:\s|\u{1F44D}\u{FE0F}?)+/u` (S5868).
- [mermaidClient.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/mermaid/mermaidClient.ts#L181-L191): direct `this.cache.keys().next().value` eviction eliminates `for...of` `break` (S1751).
- [styleProbe.ts](file:///home/adamoutler/kanban/kanban/web/e2e/support/styleProbe.ts#L44): deterministic `localeCompare` sorting in `mergeStyleData`.
- [ManageAccessModal.a11y.test.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/access/__tests__/ManageAccessModal.a11y.test.tsx#L1-L439) and [kan-849-a11y-screenshots.spec.ts](file:///home/adamoutler/kanban/kanban/web/e2e/qa/kan-849-a11y-screenshots.spec.ts#L1-L203) contain dedicated test assertions for keyboard option activation, dropzone activation, Escape dismissal, composite card bubbling guard, linear ReDoS pruning, LRU cache eviction, >=24x24px key target boxes, and zero horizontal overflow across viewports. (Verified by reading the test specs; not executed directly during this read-only audit.)

### 5. Visual Verification Across Desktop (1440x900), Tablet (1024x768) & Mobile (390x844)
- **Board Card Key Target (`01-board-card-key-target-{desktop,tablet,mobile}.png`):**
  - Across all 3 viewports, `.board-card-key` (`KAN-142`) renders cleanly inside the board card header row with an obvious blue `:focus-visible` outline (`64x26px >= 24x24px` target box).
  - On tablet and mobile, the 44px touch action button (`⇅`) and state buttons align cleanly inside the card row with zero overlap, truncation defects, or horizontal overflow.
  - Note: the red Playwright callout badge (`1`) slightly overlaps the letter `K` of `KAN-142` as a test-harness screenshot annotation overlay, not component CSS.
- **Custom Fields Editor (`02-custom-fields-a11y-{desktop,tablet,mobile}.png`):**
  - `CVSS Score` (`cvss-score`, `SEVERITY_PILL`) shows active `aria-selected="true"` styling and a crisp `:focus-visible` focus outline.
  - Desktop (`1440x900`) and tablet (`1024x768`) show breathable two-column separation (`180px`+ sidebar and spacious main form). Mobile (`390x844`) stacks the list cleanly above the editor form with zero horizontal overflow (`scrollWidth <= clientWidth`).

## Non-Blocking Advisory Notes (Future Polish)
1. [ManageAccessModal.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/access/ManageAccessModal.tsx#L343): `role="listbox"` relies on the adjacent `aria-label="Search principals"` input (`L318`) rather than carrying its own `aria-label="Principal search results"`.
2. [OAuthClientGovernanceStudio.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/oauth/OAuthClientGovernanceStudio.tsx#L574): `role="radiogroup"` filter pill `<button>` children omit explicit `role="radio"` / `aria-checked`, and `register-modal-backdrop` (`L1055`) / `edit-uris-modal-backdrop` (`L1464`) omit `role="presentation"` even though they spread `*BackdropProps`.
3. [custom-fields.css](file:///home/adamoutler/kanban/kanban/web/src/features/custom-fields/custom-fields.css#L534-L538): Adding `flex-wrap: wrap; gap: 8px;` to `.custom-fields-editor-main__header` would give `Edit: CVSS Score` and the `SHA256` badge extra breathing room on `390px` mobile screens.

None of these 3 advisory items cause keyboard traps, lost functionality, horizontal overflow, or WCAG failures.

**Verdict: APPROVED**
