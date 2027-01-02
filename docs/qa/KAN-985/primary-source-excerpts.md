# KAN-985 Primary Source Excerpts

Generated programmatically from disk (`read_text().splitlines()`, 1-indexed) and verified with `EXCERPT_MISMATCHES=0`.

## Verified Selector & Test Path Discrepancies (Ticket Typos vs Real Repo)

- **Modal backdrop selector:** Real production class is `.clear-veto-modal-backdrop` (`ClearVetoLockModal.tsx:186`, `gates.css:766`).
  - Ticket typo `.veto-clear-modal-backdrop` matches in `kanban/web/src/`: `0`.
- **BoardCard test path:** Actual file is `kanban/web/src/features/board/BoardCard.test.tsx` (co-located convention; NOT `__tests__/BoardCard.test.tsx`). Found: `kanban/web/src/features/board/BoardCard.test.tsx, kanban/web/src/features/board/__tests__/BoardCardColorCodes.test.tsx, kanban/web/src/features/board/__tests__/BoardCardQuickMove.test.tsx`.
- **IssueSurface test path:** Actual file is `kanban/web/src/features/drawer/IssueSurface.test.tsx` (co-located convention; NOT `__tests__/IssueSurface.test.tsx`). Found: `kanban/web/src/features/drawer/IssueSurface.test.tsx, kanban/web/src/features/drawer/IssueSurfaceSplitMasterDetail.test.tsx`.

## OUTSIDE_DISMISS_GUARD_SELECTOR, 6px threshold, and full isEventInsideDismissGuard
Source: `kanban/web/src/features/drawer/IssueSurface.tsx` lines 67-118

```text
67: const OUTSIDE_DISMISS_GUARD_SELECTOR = [
68:   '#kb-hint-root',
69:   '[role="dialog"]',
70:   '[role="alertdialog"]',
71:   '[role="menu"]',
72:   '[role="listbox"]',
73:   '.kb-modal-backdrop',
74:   '.clear-veto-modal-backdrop',
75:   '.kb-command-palette',
76:   '.kb-toast',
77:   '.board-card',
78:   '[data-issue-key]',
79:   '.list-view-row',
80:   '.table-view-row',
81: ].join(', ');
82: 
83: const OUTSIDE_DISMISS_DRAG_THRESHOLD_PX = 6;
84: 
85: interface PointerDownOrigin {
86:   x: number;
87:   y: number;
88:   pointerId: number | null;
89:   insideGuard: boolean;
90:   selectionText: string;
91: }
92: 
93: function isEventInsideDismissGuard(event: Event, root: HTMLElement): boolean {
94:   const path = typeof event.composedPath === 'function' ? event.composedPath() : [];
95:   for (const node of path) {
96:     if (node === root) {
97:       return true;
98:     }
99:     if (node instanceof Element && (root.contains(node) || node.closest(OUTSIDE_DISMISS_GUARD_SELECTOR) !== null)) {
100:       return true;
101:     }
102:   }
103:   const target = event.target;
104:   if (target instanceof Node) {
105:     if (!target.isConnected) {
106:       return true;
107:     }
108:     if (root.contains(target)) {
109:       return true;
110:     }
111:     const el = target instanceof Element ? target : target.parentElement;
112:     if (el && el.closest(OUTSIDE_DISMISS_GUARD_SELECTOR) !== null) {
113:       return true;
114:     }
115:   }
116:   return false;
117: }
118: 
```

## hasOutsideDismissedRef reset on [mode, issueKey] and pointerdown/pointercancel/click listeners
Source: `kanban/web/src/features/drawer/IssueSurface.tsx` lines 653-762

```text
653:   const pointerDownOriginRef = useRef<PointerDownOrigin | null>(null);
654:   const hasOutsideDismissedRef = useRef(false);
655: 
656:   useEffect(() => {
657:     hasOutsideDismissedRef.current = false;
658:     pointerDownOriginRef.current = null;
659:   }, [mode, issueKey]);
660: 
661:   const hasUnsavedDescriptionEdit =
662:     isEditingDescription && descriptionDraft !== (issue?.description_markdown ?? '');
663: 
664:   useEffect(() => {
665:     if (mode !== 'drawer') {
666:       return;
667:     }
668: 
669:     const handlePointerDownCapture = (event: PointerEvent): void => {
670:       if (!event.isPrimary || event.button !== 0) {
671:         return;
672:       }
673:       const root = rootRef.current;
674:       if (!root) {
675:         return;
676:       }
677:       const selectionText =
678:         typeof window !== 'undefined' && typeof window.getSelection === 'function'
679:           ? (window.getSelection()?.toString() ?? '')
680:           : '';
681:       pointerDownOriginRef.current = {
682:         x: event.clientX,
683:         y: event.clientY,
684:         pointerId: typeof event.pointerId === 'number' ? event.pointerId : null,
685:         insideGuard: isEventInsideDismissGuard(event, root),
686:         selectionText,
687:       };
688:     };
689: 
690:     const handlePointerCancel = (event: PointerEvent): void => {
691:       const origin = pointerDownOriginRef.current;
692:       if (!origin) {
693:         return;
694:       }
695:       if (
696:         origin.pointerId === null ||
697:         typeof event.pointerId !== 'number' ||
698:         event.pointerId === origin.pointerId
699:       ) {
700:         pointerDownOriginRef.current = null;
701:       }
702:     };
703: 
704:     const handleDocumentClick = (event: MouseEvent): void => {
705:       const root = rootRef.current;
706:       if (!root || hasOutsideDismissedRef.current) {
707:         return;
708:       }
709:       if (event.defaultPrevented || event.button !== 0) {
710:         pointerDownOriginRef.current = null;
711:         return;
712:       }
713:       const origin = pointerDownOriginRef.current;
714:       pointerDownOriginRef.current = null;
715: 
716:       if (origin !== null) {
717:         const clickPointerId = (event as PointerEvent).pointerId;
718:         if (
719:           origin.pointerId !== null &&
720:           typeof clickPointerId === 'number' &&
721:           clickPointerId !== origin.pointerId
722:         ) {
723:           return;
724:         }
725:         if (origin.insideGuard) {
726:           return;
727:         }
728:         const distance = Math.hypot(event.clientX - origin.x, event.clientY - origin.y);
729:         if (distance >= OUTSIDE_DISMISS_DRAG_THRESHOLD_PX) {
730:           return;
731:         }
732:       }
733: 
734:       if (isEventInsideDismissGuard(event, root)) {
735:         return;
736:       }
737: 
738:       if (typeof window !== 'undefined' && typeof window.getSelection === 'function') {
739:         const selection = window.getSelection();
740:         if (selection && !selection.isCollapsed && selection.toString().trim().length > 0) {
741:           const anchorNode = selection.anchorNode;
742:           if (anchorNode && root.contains(anchorNode)) {
743:             return;
744:           }
745:           if (origin !== null && selection.toString() !== origin.selectionText) {
746:             return;
747:           }
748:         }
749:       }
750: 
751:       if (hasUnsavedDescriptionEdit) {
752:         return;
753:       }
754: 
755:       hasOutsideDismissedRef.current = true;
756:       closeSurface(false);
757:     };
758: 
759:     document.addEventListener('pointerdown', handlePointerDownCapture, true);
760:     document.addEventListener('pointercancel', handlePointerCancel, true);
761:     document.addEventListener('click', handleDocumentClick, false);
762: 
```

## Real production ClearVetoLockModal backdrop class
Source: `kanban/web/src/features/gates/ClearVetoLockModal.tsx` lines 185-189

```text
185:     <div
186:       className="clear-veto-modal-backdrop"
187:       role="presentation"
188:       data-testid="clear-veto-lock-backdrop"
189:       onClick={(e) => {
```

## Real production gates.css backdrop rule
Source: `kanban/web/src/features/gates/gates.css` lines 765-772

```text
765: 
766: .clear-veto-modal-backdrop {
767:   position: fixed;
768:   inset: 0;
769:   z-index: 10100;
770:   display: flex;
771:   align-items: center;
772:   justify-content: center;
```
