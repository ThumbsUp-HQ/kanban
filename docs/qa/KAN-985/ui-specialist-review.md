## Round-3 UI/UX Re-Audit (23aa08638): APPROVED

- Real `.clear-veto-modal-backdrop` (`ClearVetoLockModal.tsx:185-188`, `gates.css:766-768`, `TYPO_GREP_CHECK=PASS` zero `.veto-clear-modal-backdrop` matches).
- Pre-existing co-located `kanban/web/src/features/drawer/IssueSurface.test.tsx` convention (not `__tests__/`).
- `!target.isConnected` (`:105`) and `hasOutsideDismissedRef` (`:654-659, 706, 755`, reset on `[mode, issueKey]`) safety rationale verified.
- Positive second-card `?peek=` switch test (`KAN-142` -> `KAN-143`, `onClose` NOT called, summary updates to `Verify LDAPS certificate pinning`, subsequent whitespace click calls `onClose` once).
- 9/9 visually inspected clean screenshots including `desktop-light-04-second-card-switch.png` and `desktop-light-05-full-mode-persists.png`, `playwright-run.log` (`console_errors=0 page_errors=0 realtime_chips=0`, `PLAYWRIGHT_EXIT=0`), `unit-test-results.txt` (7/7 files, 178/178 passed, `OVERALL_EXIT=0`), `build-check.txt` (`OVERALL_EXIT=0`).

---

# UI/UX Specialist Review: KAN-985 (Local main `efc5fe1cd343aed6d62568de348e923fd85b1149`)

## Source Verification
- `kanban/web/src/features/board/BoardCard.tsx`:
  - `L127`: `draggable={false}` on `PriorityIcon` (`.board-card-priority-icon`).
  - `L193`: `const didDragRef = useRef(false);`
  - `L276-L289`: `handleAnchorClick` suppresses navigation/peek toggle when `e.defaultPrevented || didDragRef.current` and resets `didDragRef.current = false`, while preserving normal left-click peek toggle and modifier/right-click native anchor behavior.
  - `L343-L345`: Pragmatic DnD `onDragStart` sets `didDragRef.current = true`.
  - `L413-L417`: `handleCardClick` ignores synthetic post-drag clicks when `e.defaultPrevented || didDragRef.current`.
  - `L525-L530`: card root `onPointerDown` resets `didDragRef.current = false`; native `onDragStart` sets `didDragRef.current = true`.
  - `L564`: `draggable={false}` on `.board-card-key` anchor.
  - `L659`: `draggable={false}` on `.board-card-summary-link` anchor.
- `kanban/web/src/features/drawer/IssueSurface.tsx`:
  - `L67-L81`: `OUTSIDE_DISMISS_GUARD_SELECTOR` covers `#kb-hint-root`, `[role="dialog"]`, `[role="alertdialog"]`, `[role="menu"]`, `[role="listbox"]`, `.kb-modal-backdrop`, `.veto-clear-modal-backdrop`, `.kb-command-palette`, `.kb-toast`, `.board-card`, `[data-issue-key]`, `.list-view-row`, `.table-view-row`.
  - `L720-L768`: `mode === 'drawer'` capture `pointerdown` + `pointercancel` + bubble `click` outside-dismiss verifies pointerId match, `!origin.insideGuard`, drag distance `< OUTSIDE_DISMISS_DRAG_THRESHOLD_PX` (`6px`), `!isEventInsideDismissGuard(event, root)`, collapsed/unrelated selection, and `!hasUnsavedDescriptionEdit`, then calls `closeSurface(false)` (no focus theft on outside click).
  - Hardening note (non-blocking): `OUTSIDE_DISMISS_GUARD_SELECTOR` (`L74`) lists `.veto-clear-modal-backdrop`, whereas `gates.css` defines `.clear-veto-modal-backdrop` (`[role="dialog"]` still guards clicks inside the modal body, so consider aligning the backdrop class name in a follow-up).

## Visual Inspection (`docs/qa/KAN-985/screenshots/`, all 5 PNGs inspected)
- `desktop-01-peek-open.png`: `KAN-101` drawer opens cleanly over Board; shows a `"Live updates via fallback channel"` toast along the bottom edge.
- `desktop-02-peek-dismissed.png`: Whitespace click cleanly dismisses the peek drawer back to the Board; `"Reconnecting..."` chip appears at bottom-left.
- `desktop-03-card-drag-from-summary.png`: Shows `KAN-101` lifted/faded in a mid-drag state initiated from the summary text; `"Reconnecting..."` chip appears at bottom-left.
- `mobile-01-board.png`: Clean mobile `390x844` Board with `KAN-101`/`KAN-102`, quick-move `⇅` and state buttons, zero horizontal overflow; `"Reconnecting..."` chip at bottom-left.
- `mobile-02-peek-open.png`: Clean mobile `390x844` full-width peek view with crisp hierarchy and spacing; `"Reconnecting..."` chip overlaps the bottom comment header.

Verdict: APPROVED (drag-from-summary, post-drag click guard, and outside-dismiss ergonomics verified at `efc5fe1cd343aed6d62568de348e923fd85b1149`; minor non-blocking notes on `.clear-veto-modal-backdrop` selector alias and WS fallback/reconnecting chips in QA captures)

## Round-2 UI/UX Re-Audit (47783b7b9)

Verdict: **APPROVED**

- `IssueSurface.tsx:74` uses real `.clear-veto-modal-backdrop` (no fake alias); `IssueSurface.test.tsx` renders `.clear-veto-modal-backdrop` (typo removed).
- Explicit `6px` boundary + `8px` negative-boundary drag-bail test verified.
- `playwright-run.log` (`console_errors=0 page_errors=0 realtime_chips=0`, `PLAYWRIGHT_EXIT=0`) and all 7 cross-device screenshots visually inspected (clean Light/Dark/Tablet/Mobile, zero overflow, zero "Reconnecting..." chips).
