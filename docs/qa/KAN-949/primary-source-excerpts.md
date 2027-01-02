# Primary Source Excerpts - KAN-949

Generated programmatically straight from disk on branch `fix/kan949-drift`.

## Immediate projectStates hydration when /states resolves
Source: `kanban/web/src/features/views/viewRegistry.tsx` (`L779-L797` of `2572` lines)

```tsx
 779:         fetchProjectStates(projectKey)
 780:           .then((statesRes) => {
 781:             if (!active || unmountController.signal.aborted) return statesRes;
 782:             if (statesRes.length > 0) {
 783:               queryClient.setQueryData<StateSummary[]>(['states', projectKey], statesRes);
 784:               projectStatesRef.current = statesRes;
 785:               setProjectStates(statesRes);
 786:             }
 787:             return statesRes;
 788:           })
 789:           .catch((): StateSummary[] => []),
 790:       ])
 791:         .then(([issuesRes]) => {
 792:           if (!active || unmountController.signal.aborted) return;
 793:           setIssues(applyPendingPatches(issuesRes.items, refreshStartSeq, true));
 794:           setIsStagedLoading(false);
 795:           setIsInitialLoading(false);
 796:         })
 797:         .catch(() => {
```

## Removal of fabricated WIP 3 fallbacks (populated mapper + pre-load fallback)
Source: `kanban/web/src/features/views/viewRegistry.tsx` (`L1246-L1296` of `2572` lines)

```tsx
1246:   const boardStates: [BoardWorkflowState, ...BoardWorkflowState[]] = useMemo(() => {
1247:     if (projectStates.length > 0) {
1248:       const hasExplicitDefault = projectStates.some((s) => s.is_default === true);
1249:       const defaultCandidateIndex = hasExplicitDefault
1250:         ? -1
1251:         : projectStates.findIndex((s) => normalizeStateKey(s.name) === 'todo' || s.group === 'unstarted');
1252: 
1253:       return projectStates.map((s, idx) => {
1254:         const sAny = s as {
1255:           wip_hard_limit?: number | null;
1256:           wip_hard?: number | null;
1257:           wip_soft_limit?: number | null;
1258:           wip_soft?: number | null;
1259:           issue_count?: number | null;
1260:         };
1261:         const wipHard = sAny.wip_hard_limit !== undefined ? sAny.wip_hard_limit : sAny.wip_hard;
1262:         const wipSoft = sAny.wip_soft_limit !== undefined ? sAny.wip_soft_limit : sAny.wip_soft;
1263:         const issueCount =
1264:           typeof sAny.issue_count === 'number' &&
1265:           Number.isFinite(sAny.issue_count) &&
1266:           sAny.issue_count >= 0
1267:             ? sAny.issue_count
1268:             : undefined;
1269:         const isDefault =
1270:           s.is_default === true ||
1271:           (!hasExplicitDefault && (idx === defaultCandidateIndex || (defaultCandidateIndex === -1 && idx === 0)));
1272:         return {
1273:           id: s.id,
1274:           name: normalizeStateKey(s.name) === 'todo' ? 'Todo' : s.name,
1275:           group: (['backlog', 'unstarted', 'started', 'completed', 'cancelled'].includes(s.group)
1276:             ? s.group
1277:             : 'unstarted') as BoardWorkflowState['group'],
1278:           sort_order: s.sort_order ?? idx + 1,
1279:           emoji: s.emoji ?? null,
1280:           color_hex: s.color_hex ?? null,
1281:           ...(isDefault ? { is_default: true } : (s.is_default === false ? { is_default: false } : {})),
1282:           ...(wipHard != null ? { wip_hard_limit: wipHard } : {}),
1283:           ...(wipSoft != null ? { wip_soft_limit: wipSoft } : {}),
1284:           ...(issueCount !== undefined ? { issue_count: issueCount } : {}),
1285:         };
1286:       }) as unknown as [BoardWorkflowState, ...BoardWorkflowState[]];
1287:     }
1288:     return [
1289:       { id: 'state-backlog', name: 'Backlog', group: 'backlog', sort_order: 1 },
1290:       { id: 'state-todo', name: 'Todo', group: 'unstarted', sort_order: 2, is_default: true },
1291:       { id: 'state-in-progress', name: 'In Progress', group: 'started', sort_order: 3 },
1292:       { id: 'state-in-review', name: 'In Review', group: 'started', sort_order: 4 },
1293:       { id: 'state-done', name: 'Done', group: 'completed', sort_order: 5 },
1294:       { id: 'state-cancelled', name: 'Cancelled', group: 'cancelled', sort_order: 6 },
1295:     ];
1296:   }, [projectStates]);
```

## Optional totalCount prop on BoardColumnProps
Source: `kanban/web/src/features/board/BoardColumn.tsx` (`L10-L18` of `343` lines)

```tsx
  10: export interface BoardColumnProps {
  11:   state: BoardWorkflowState;
  12:   issues: BoardIssue[];
  13:   totalCount?: number | undefined;
  14:   workspaceSlug?: string | undefined;
  15:   projectKey?: string | undefined;
  16:   draggingKey?: string | null | undefined;
  17:   activeKey?: string | null | undefined;
  18:   dropTargetKey?: string | null | undefined;
```

## Authoritative count calculation and dual Soft/Hard WIP classes
Source: `kanban/web/src/features/board/BoardColumn.tsx` (`L122-L163` of `343` lines)

```tsx
 122:   const glyph = STATE_GLYPHS[state.group];
 123:   const rawStateIssueCount = (state as { issue_count?: number | null }).issue_count;
 124:   const hasStateIssueCount =
 125:     typeof rawStateIssueCount === 'number' &&
 126:     Number.isFinite(rawStateIssueCount) &&
 127:     rawStateIssueCount >= 0;
 128:   const count =
 129:     totalCount ??
 130:     (hasStateIssueCount ? Math.max(rawStateIssueCount, issues.length) : issues.length);
 131:   const pendingGateCount = issues.filter(
 132:     (i) => i.gate_status === 'pending' || Boolean(i.pending_gate),
 133:   ).length;
 134: 
 135:   const isSoftWipExceeded = Boolean(state.wip_soft_limit && count > state.wip_soft_limit);
 136:   const isHardWipExceeded = Boolean(state.wip_hard_limit && count >= state.wip_hard_limit);
 137:   const isWipExceeded = isSoftWipExceeded || isHardWipExceeded;
 138: 
 139:   let wipLabel: string | null = null;
 140:   if (state.wip_soft_limit != null && state.wip_hard_limit != null) {
 141:     wipLabel = `(WIP ${String(state.wip_soft_limit)} / max ${String(state.wip_hard_limit)})`;
 142:   } else if (state.wip_hard_limit != null) {
 143:     wipLabel = `(WIP ${String(state.wip_hard_limit)})`;
 144:   } else if (state.wip_soft_limit != null) {
 145:     wipLabel = `(WIP ${String(state.wip_soft_limit)})`;
 146:   }
 147: 
 148:   let wipTooltipContent = '';
 149:   if (isHardWipExceeded) {
 150:     wipTooltipContent = `Hard WIP limit reached (${String(count)}/${String(state.wip_hard_limit)}) on ${state.name}. Ask a Project Admin to raise the limit or override.`;
 151:   } else if (isSoftWipExceeded) {
 152:     wipTooltipContent =
 153:       state.wip_hard_limit != null
 154:         ? `Soft WIP limit exceeded (${String(count)} / ${String(state.wip_soft_limit)}, hard max ${String(state.wip_hard_limit)}). Transitions remain allowed.`
 155:         : `Soft WIP limit exceeded (${String(count)} / ${String(state.wip_soft_limit)}). Transitions remain allowed.`;
 156:   }
 157: 
 158:   let wipColumnClass = '';
 159:   if (isHardWipExceeded) {
 160:     wipColumnClass = 'board-column--warn board-column--wip-hard';
 161:   } else if (isSoftWipExceeded) {
 162:     wipColumnClass = 'board-column--warn board-column--wip-soft';
 163:   }
```

## Out-of-scope standalone DEFAULT_STATES (note: still retains wip_soft_limit: 3 on state-in-progress and wip_hard_limit: 3 on state-in-review when rendered standalone without a states prop)
Source: `kanban/web/src/features/board/BoardView.tsx` (`L47-L53` of `724` lines)

```tsx
  47: const DEFAULT_STATES: BoardWorkflowState[] = [
  48:   { id: 'state-backlog', name: 'Backlog', group: 'backlog', sort_order: 1 },
  49:   { id: 'state-todo', name: 'To Do', group: 'unstarted', sort_order: 2 },
  50:   { id: 'state-in-progress', name: 'In Progress', group: 'started', sort_order: 3, wip_soft_limit: 3 },
  51:   { id: 'state-in-review', name: 'In Review', group: 'started', sort_order: 4, wip_hard_limit: 3 },
  52:   { id: 'state-done', name: 'Done', group: 'completed', sort_order: 5 },
  53: ];
```

## KAN-949 BoardColumn unit tests (totalCount, issue_count, Math.max, null limits)
Source: `kanban/web/src/features/board/BoardColumn.test.tsx` (`L377-L435` of `435` lines)

```tsx
 377:   it('keeps authoritative WIP warning visible across pagination using totalCount and state.issue_count (KAN-949)', () => {
 378:     const softState: BoardWorkflowState = {
 379:       ...baseState,
 380:       wip_soft_limit: 3,
 381:       wip_hard_limit: null,
 382:     };
 383:     const { rerender } = render(
 384:       <BoardColumn state={softState} issues={generateIssues(2)} totalCount={5} />,
 385:     );
 386:     const col = screen.getByTestId('board-column-state-started');
 387:     expect(col.classList.contains('board-column--warn')).toBe(true);
 388:     expect(col.classList.contains('board-column--wip-soft')).toBe(true);
 389:     expect(screen.getByText('(WIP 3)')).toBeDefined();
 390:     expect(screen.getByText('5')).toBeDefined();
 391:     expect(screen.getByTestId('wip-warning-state-started')).toBeDefined();
 392: 
 393:     // Pagination page 2 adds more loaded issues (4 loaded, still 5 total)
 394:     rerender(<BoardColumn state={softState} issues={generateIssues(4)} totalCount={5} />);
 395:     expect(col.classList.contains('board-column--warn')).toBe(true);
 396:     expect(col.classList.contains('board-column--wip-soft')).toBe(true);
 397:     expect(screen.getByText('(WIP 3)')).toBeDefined();
 398:     expect(screen.getByText('5')).toBeDefined();
 399:     expect(screen.getByTestId('wip-warning-state-started')).toBeDefined();
 400: 
 401:     // Authoritative server issue_count fallback when totalCount prop is omitted
 402:     const stateWithIssueCount = {
 403:       ...softState,
 404:       issue_count: 5,
 405:     } as BoardWorkflowState;
 406:     rerender(<BoardColumn state={stateWithIssueCount} issues={generateIssues(2)} />);
 407:     expect(col.classList.contains('board-column--warn')).toBe(true);
 408:     expect(col.classList.contains('board-column--wip-soft')).toBe(true);
 409:     expect(screen.getByText('(WIP 3)')).toBeDefined();
 410:     expect(screen.getByText('5')).toBeDefined();
 411:     expect(screen.getByTestId('wip-warning-state-started')).toBeDefined();
 412: 
 413:     // Loaded issues exceeding stale issue_count uses Math.max(issue_count, issues.length)
 414:     rerender(<BoardColumn state={stateWithIssueCount} issues={generateIssues(6)} />);
 415:     expect(screen.getByText('6')).toBeDefined();
 416:     expect(col.classList.contains('board-column--warn')).toBe(true);
 417:   });
 418: 
 419:   it('displays no WIP badge and no warning border tint when both WIP limits are null (KAN-949)', () => {
 420:     const nullLimitState: BoardWorkflowState = {
 421:       ...baseState,
 422:       wip_soft_limit: null,
 423:       wip_hard_limit: null,
 424:     };
 425:     const { container } = render(
 426:       <BoardColumn state={nullLimitState} issues={generateIssues(10)} totalCount={10} />,
 427:     );
 428:     const col = screen.getByTestId('board-column-state-started');
 429:     expect(col.classList.contains('board-column--warn')).toBe(false);
 430:     expect(col.classList.contains('board-column--wip-soft')).toBe(false);
 431:     expect(col.classList.contains('board-column--wip-hard')).toBe(false);
 432:     expect(container.querySelector('.board-column-wip')).toBeNull();
 433:     expect(screen.queryByTestId('wip-warning-state-started')).toBeNull();
 434:   });
 435: });
```

## KAN-949 viewRegistry neutral pre-load and null-limit tests
Source: `kanban/web/src/features/views/viewRegistry.test.tsx` (`L3714-L3795` of `4227` lines)

```tsx
3714: 
3715:   describe('KAN-949 Authoritative Board WIP Limits & Pagination Hydration', () => {
3716:     const originalFetch = globalThis.fetch;
3717: 
3718:     afterEach(() => {
3719:       globalThis.fetch = originalFetch;
3720:     });
3721: 
3722:     it('renders neutral columns without fake WIP 3 badges when projectStates have not loaded yet', () => {
3723:       const preLoadIssues: IssueItem[] = Array.from({ length: 4 }, (_, i) => ({
3724:         id: `pre-${String(i)}`,
3725:         key: `KAN-PRE-${String(i + 1)}`,
3726:         summary: `Preload item ${String(i + 1)}`,
3727:         state: {
3728:           id: i < 2 ? 'state-in-progress' : 'state-in-review',
3729:           name: i < 2 ? 'In Progress' : 'In Review',
3730:           group: 'started',
3731:         },
3732:         priority: { slug: 'medium', label: 'Medium' },
3733:       }));
3734: 
3735:       const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
3736:       const { container } = render(
3737:         <IssuesWorkspaceRoute
3738:           projectKey="KAN"
3739:           initialLayout="board"
3740:           initialIssues={preLoadIssues}
3741:           queryClient={qc}
3742:         />,
3743:       );
3744: 
3745:       expect(container.querySelectorAll('.board-column-wip').length).toBe(0);
3746:       expect(container.querySelectorAll('.board-column--warn').length).toBe(0);
3747:       expect(screen.queryByTestId('wip-warning-state-in-progress')).toBeNull();
3748:       expect(screen.queryByTestId('wip-warning-state-in-review')).toBeNull();
3749:     });
3750: 
3751:     it('displays no WIP badge or warning border when server returns null limits for state-in-progress and state-in-review', async () => {
3752:       const nullLimitStates = [
3753:         { id: 'state-in-progress', name: 'In Progress', group: 'started', sort_order: 1, wip_soft_limit: null, wip_hard_limit: null, issue_count: 5 },
3754:         { id: 'state-in-review', name: 'In Review', group: 'started', sort_order: 2, wip_soft_limit: null, wip_hard_limit: null, issue_count: 4 },
3755:       ];
3756:       const serverIssues = Array.from({ length: 5 }, (_, i) => ({
3757:         id: `null-${String(i)}`,
3758:         key: `KAN-NULL-${String(i + 1)}`,
3759:         summary: `Null WIP issue ${String(i + 1)}`,
3760:         state: { id: 'state-in-progress', name: 'In Progress', group: 'started' },
3761:         priority: { slug: 'low', label: 'Low' },
3762:       }));
3763: 
3764:       globalThis.fetch = vi.fn().mockImplementation((input: string | URL | Request) => {
3765:         const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
3766:         if (url.endsWith('/states')) {
3767:           return Promise.resolve({
3768:             ok: true,
3769:             json: () => Promise.resolve({ items: nullLimitStates }),
3770:           });
3771:         }
3772:         return Promise.resolve({
3773:           ok: true,
3774:           json: () => Promise.resolve({ items: serverIssues, next_cursor: null, total: 5 }),
3775:         });
3776:       });
3777: 
3778:       const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
3779:       const { container } = render(
3780:         <IssuesWorkspaceRoute projectKey="KAN" initialLayout="board" queryClient={qc} />,
3781:       );
3782: 
3783:       await waitFor(() => {
3784:         expect(screen.getByTestId('board-column-state-in-progress')).toBeDefined();
3785:       });
3786:       await waitFor(() => {
3787:         expect(screen.getByText('5')).toBeDefined();
3788:       });
3789: 
3790:       expect(container.querySelectorAll('.board-column-wip').length).toBe(0);
3791:       expect(container.querySelectorAll('.board-column--warn').length).toBe(0);
3792:       expect(screen.queryByTestId('wip-warning-state-in-progress')).toBeNull();
3793:       expect(screen.queryByTestId('wip-warning-state-in-review')).toBeNull();
3794:     });
3795: 
```

EXCERPT_MISMATCHES=0
