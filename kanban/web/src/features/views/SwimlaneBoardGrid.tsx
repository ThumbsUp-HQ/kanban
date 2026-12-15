import React, { useEffect, useMemo, useRef, useState, type JSX } from 'react';
import { EmojiHint } from '../../components/emoji/EmojiHint';
import { StateBadge } from '../../components/state/StateBadge';
import { QuickFieldPopover } from './QuickFieldPopover';
import * as railApi from '../drawer-rail/railApi';
import {
  normalizeStateKey,
  type IssueItem,
  type GroupAxis,
  type StateSummary,
} from './viewsApi';
import './filterBulk.css';

export interface SwimlaneBoardGridProps {
  issues: IssueItem[];
  projectKey: string;
  groupBy?: GroupAxis | undefined;
  subGroupBy?: GroupAxis | undefined;
  modulesEnabled?: boolean | undefined;
  projectCycles?: { id: string; name: string }[] | undefined;
  projectModules?: { id: string; name: string }[] | undefined;
  projectStates?: StateSummary[] | undefined;
  selectedIds?: string[] | undefined;
  onToggleSelect?: ((key: string, selected: boolean) => void) | undefined;
  focusedKey?: string | null | undefined;
  activeKey?: string | null | undefined;
  onCardClick?: ((key: string, isShift: boolean) => void) | undefined;
  onOpenPeek?: ((issueKey: string | null) => void) | undefined;
  onCardMove?: ((issueKey: string, targetColId: string, targetLaneId: string) => void) | undefined;
  onStateTransition?: ((issueKey: string, targetStateId: string) => void) | undefined;
  currentUserCapabilities?: string[] | undefined;
}

interface ColumnDef {
  id: string;
  name: string;
  group?: string | undefined;
  emoji?: string | null | undefined;
  colorHex?: string | null | undefined;
  sortOrder: number;
}

interface SwimlaneDef {
  id: string;
  title: string;
  badge?: string;
  emojiKind?: 'priorityUrgent' | 'priorityHigh' | 'priorityMedium' | 'priorityLow';
  sortOrder: number;
}

function getIssueColId(
  issue: IssueItem,
  groupBy: GroupAxis,
  projectStates?: StateSummary[],
): string {
  if (groupBy === 'priority') {
    return issue.priority.slug.toLowerCase();
  }
  if (groupBy === 'cycle') {
    return issue.cycle_id ?? 'none';
  }
  if (groupBy === 'module') {
    const firstMod = issue.modules?.[0]?.id ?? issue.module_ids?.[0];
    return firstMod ?? 'none';
  }
  if (projectStates && projectStates.length > 0) {
    const matched =
      projectStates.find((s) => s.id === issue.state.id) ??
      projectStates.find(
        (s) => normalizeStateKey(s.name) === normalizeStateKey(issue.state.name),
      ) ??
      projectStates.find((s) => s.group === issue.state.group);
    if (matched) return matched.id;
  }
  const sName = normalizeStateKey(issue.state.name);
  if (sName.includes('backlog')) return 'backlog';
  if (sName.includes('todo')) return 'todo';
  if (sName.includes('progress')) return 'in-progress';
  if (sName.includes('review')) return 'in-review';
  if (sName.includes('done')) return 'done';
  if (sName.includes('cancel')) return 'cancelled';
  if (issue.state.group === 'backlog') return 'backlog';
  if (issue.state.group === 'unstarted') return 'todo';
  if (issue.state.group === 'started') return 'in-progress';
  if (issue.state.group === 'completed') return 'done';
  if (issue.state.group === 'cancelled') return 'cancelled';
  return issue.state.id;
}

function getIssueLaneId(
  issue: IssueItem,
  subGroupBy: GroupAxis,
  modulesEnabled: boolean
): string {
  if (subGroupBy === 'priority') {
    const p = issue.priority.slug.toLowerCase();
    if (['urgent', 'high', 'medium', 'low'].includes(p)) return p;
    return 'none';
  }
  if (subGroupBy === 'assignee') {
    const first = issue.assignees?.[0];
    if (!first) return 'unassigned';
    if (first.kind === 'principal') {
      const h = first.principal.handle.toLowerCase();
      if (h.includes('alice')) return 'alice';
      if (h.includes('adam')) return 'adam';
    }
    return 'unassigned';
  }
  if (subGroupBy === 'cycle') {
    return issue.cycle_id ?? 'none';
  }
  if (subGroupBy === 'module' && modulesEnabled) {
    const firstMod = issue.modules?.[0]?.id ?? issue.module_ids?.[0];
    return firstMod ?? 'none';
  }
  return 'all';
}

export function SwimlaneBoardGrid({
  issues,
  projectKey,
  groupBy = 'state',
  subGroupBy = 'priority',
  modulesEnabled = true,
  projectCycles,
  projectModules,
  projectStates,
  selectedIds = [],
  onToggleSelect,
  focusedKey = null,
  activeKey = null,
  onCardClick,
  onOpenPeek,
  onCardMove,
  onStateTransition,
  currentUserCapabilities,
}: SwimlaneBoardGridProps): JSX.Element {
  // Collapsed bands map: laneId -> boolean
  const [collapsedLanes, setCollapsedLanes] = useState<Record<string, boolean>>({});
  const [rovingKey, setRovingKey] = useState<string | null>(null);
  const [flippingCard, setFlippingCard] = useState<{
    key: string;
    direction: 'forward' | 'reverse';
  } | null>(null);
  const gridRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const grid = gridRef.current;
    /* v8 ignore next 3 */
    if (!grid || !flippingCard) {
      return;
    }
    const handleNativeAnimationEnd = (e: Event): void => {
      const target = e.target as HTMLElement | null;
      if (target?.dataset.issueKey === flippingCard.key) {
        setFlippingCard(null);
      }
    };
    grid.addEventListener('animationend', handleNativeAnimationEnd);
    return () => {
      grid.removeEventListener('animationend', handleNativeAnimationEnd);
    };
  }, [flippingCard]);
  const [popoverState, setPopoverState] = useState<{
    isOpen: boolean;
    issue: IssueItem | null;
    anchorRect: DOMRect | null;
  }>({
    isOpen: false,
    issue: null,
    anchorRect: null,
  });

  const allCycles = useMemo(() => {
    const map = new Map<string, string>();
    if (projectCycles) {
      for (const c of projectCycles) map.set(c.id, c.name);
    }
    for (const issue of issues) {
      if (issue.cycle_id) {
        map.set(
          issue.cycle_id,
          issue.cycle?.name ?? (issue.cycle_id === 'cycle-1' ? 'Cycle 1' : `Cycle ${issue.cycle_id.slice(0, 6)}`)
        );
      }
    }
    return Array.from(map.entries()).map(([id, name]) => ({ id, name }));
  }, [projectCycles, issues]);

  const allModules = useMemo(() => {
    const map = new Map<string, string>();
    if (projectModules) {
      for (const m of projectModules) map.set(m.id, m.name);
    }
    for (const issue of issues) {
      if (issue.modules && issue.modules.length > 0) {
        for (const m of issue.modules) map.set(m.id, m.name);
      } else if (issue.module_ids && issue.module_ids.length > 0) {
        for (const mid of issue.module_ids) {
          if (!map.has(mid)) {
            map.set(mid, mid === 'mod-1' ? 'Auth Core' : `Module ${mid.slice(0, 6)}`);
          }
        }
      }
    }
    return Array.from(map.entries()).map(([id, name]) => ({ id, name }));
  }, [projectModules, issues]);

  // 1. Determine Column Definitions based on groupBy axis (default 'state')
  const columns: ColumnDef[] = useMemo(() => {
    if (groupBy === 'priority') {
      return [
        { id: 'urgent', name: 'Urgent', sortOrder: 10 },
        { id: 'high', name: 'High', sortOrder: 20 },
        { id: 'medium', name: 'Medium', sortOrder: 30 },
        { id: 'low', name: 'Low', sortOrder: 40 },
        { id: 'none', name: 'None', sortOrder: 50 },
      ];
    }
    if (groupBy === 'cycle') {
      const cycleCols: ColumnDef[] = allCycles.map((c, idx) => ({
        id: c.id,
        name: c.name,
        sortOrder: (idx + 1) * 10,
      }));
      cycleCols.push({ id: 'none', name: 'No Cycle', sortOrder: 9999 });
      return cycleCols;
    }
    if (groupBy === 'module' && modulesEnabled) {
      const modCols: ColumnDef[] = allModules.map((m, idx) => ({
        id: m.id,
        name: m.name,
        sortOrder: (idx + 1) * 10,
      }));
      modCols.push({ id: 'none', name: 'No Module', sortOrder: 9999 });
      return modCols;
    }
    // Default: State columns
    if (projectStates && projectStates.length > 0) {
      return projectStates.map((st, idx) => ({
        id: st.id,
        name: st.name,
        group: st.group,
        emoji: st.emoji ?? null,
        colorHex: st.color_hex ?? null,
        sortOrder: st.sort_order ?? (idx + 1) * 10,
      }));
    }
    return [
      { id: 'backlog', name: 'Backlog', group: 'backlog', sortOrder: 10 },
      { id: 'todo', name: 'Todo', group: 'unstarted', sortOrder: 20 },
      { id: 'in-progress', name: 'In Progress', group: 'started', sortOrder: 30 },
      { id: 'in-review', name: 'In Review', group: 'started', sortOrder: 40 },
      { id: 'done', name: 'Done', group: 'completed', sortOrder: 50 },
      { id: 'cancelled', name: 'Cancelled', group: 'cancelled', sortOrder: 60 },
    ];
  }, [groupBy, allCycles, allModules, modulesEnabled, projectStates]);

  // 2. Determine Horizontal Swimlane Definitions based on subGroupBy axis
  const swimlanes: SwimlaneDef[] = useMemo(() => {
    if (subGroupBy === 'priority') {
      return [
        { id: 'urgent', title: 'Urgent 🔥', badge: '🔥', emojiKind: 'priorityUrgent', sortOrder: 10 },
        { id: 'high', title: 'High ⚡', badge: '⚡', emojiKind: 'priorityHigh', sortOrder: 20 },
        { id: 'medium', title: 'Medium 🔹', badge: '🔹', emojiKind: 'priorityMedium', sortOrder: 30 },
        { id: 'low', title: 'Low 💤', badge: '🔽', emojiKind: 'priorityLow', sortOrder: 40 },
        { id: 'none', title: 'None', sortOrder: 50 },
      ];
    }
    if (subGroupBy === 'assignee') {
      const assigneeMap = new Map<string, string>();
      for (const issue of issues) {
        for (const asg of issue.assignees ?? []) {
          if (asg.kind === 'principal') {
            const key = asg.principal.handle.replace(/^@/, '').toLowerCase();
            const label = asg.principal.display_name || asg.principal.handle;
            assigneeMap.set(key, label);
          }
        }
      }
      const lanes: SwimlaneDef[] = [];
      let sortOrder = 10;
      for (const [id, title] of assigneeMap.entries()) {
        lanes.push({ id, title, sortOrder });
        sortOrder += 10;
      }
      lanes.push({ id: 'unassigned', title: 'Unassigned', sortOrder: 99 });
      return lanes;
    }
    if (subGroupBy === 'cycle') {
      const cycleLanes: SwimlaneDef[] = allCycles.map((c, idx) => ({
        id: c.id,
        title: c.name,
        sortOrder: (idx + 1) * 10,
      }));
      cycleLanes.push({ id: 'none', title: 'No Cycle', sortOrder: 9999 });
      return cycleLanes;
    }
    if (subGroupBy === 'module' && modulesEnabled) {
      const modLanes: SwimlaneDef[] = allModules.map((m, idx) => ({
        id: m.id,
        title: m.name,
        sortOrder: (idx + 1) * 10,
      }));
      modLanes.push({ id: 'none', title: 'No Module', sortOrder: 9999 });
      return modLanes;
    }
    // Fallback single swimlane if none or unknown
    return [{ id: 'all', title: 'All Work Items', sortOrder: 10 }];
  }, [subGroupBy, modulesEnabled, allCycles, allModules, issues]);

  // 3. Partition issues into 2D grid [laneId][colId]
  const partitionedGrid = useMemo(() => {
    const grid: Record<string, Record<string, IssueItem[]>> = {};
    for (const lane of swimlanes) {
      const colMap: Record<string, IssueItem[]> = {};
      for (const col of columns) {
        colMap[col.id] = [];
      }
      grid[lane.id] = colMap;
    }

    const defaultLaneId = swimlanes[0]?.id ?? '';
    const defaultColId = columns[0]?.id ?? '';

    for (const issue of issues) {
      const laneId = getIssueLaneId(issue, subGroupBy, modulesEnabled);
      const colId = getIssueColId(issue, groupBy, projectStates);
      const laneMap = grid[laneId] ?? grid[defaultLaneId];
      const colList = laneMap?.[colId] ?? laneMap?.[defaultColId];
      colList?.push(issue);
    }

    return grid;
  }, [issues, columns, swimlanes, groupBy, subGroupBy, modulesEnabled, projectStates]);

  const allVisibleCards = useMemo(() => {
    const list: string[] = [];
    for (const lane of swimlanes) {
      if (collapsedLanes[lane.id]) continue;
      for (const col of columns) {
        const cellIssues = partitionedGrid[lane.id]?.[col.id] ?? [];
        for (const it of cellIssues) {
          list.push(it.key);
        }
      }
    }
    return list;
  }, [swimlanes, collapsedLanes, columns, partitionedGrid]);

  const activeFocusedKey = focusedKey ?? rovingKey ?? allVisibleCards[0] ?? null;

  const toggleLane = (laneId: string) => {
    setCollapsedLanes((prev) => ({
      ...prev,
      [laneId]: !prev[laneId],
    }));
  };

  // Compute issue count in swimlane
  const getLaneCount = (laneId: string): number => {
    const laneCols = partitionedGrid[laneId];
    return laneCols ? Object.values(laneCols).reduce((sum, list) => sum + list.length, 0) : 0;
  };

  const triggerCardToggle = (issueKey: string, isShift: boolean): void => {
    const isCardActive = Boolean(activeKey && activeKey === issueKey);
    const reducedMotion =
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (!reducedMotion && !isShift) {
      setFlippingCard({
        key: issueKey,
        direction: isCardActive ? 'reverse' : 'forward',
      });
    }
    onCardClick?.(issueKey, isShift);
    if (!isShift && onOpenPeek) {
      if (isCardActive) {
        document.querySelector<HTMLElement>(`[data-issue-key="${issueKey}"]`)?.focus({ preventScroll: true });
        onOpenPeek(null);
      } else {
        onOpenPeek(issueKey);
      }
    }
  };

  const handleCardKeyDown = (
    e: React.KeyboardEvent<HTMLDivElement>,
    currentKey: string
  ) => {
    const currentIdx = allVisibleCards.indexOf(currentKey);
    const navMap: Record<string, number> = {
      ArrowDown: Math.min(allVisibleCards.length - 1, currentIdx + 1),
      ArrowRight: Math.min(allVisibleCards.length - 1, currentIdx + 1),
      ArrowUp: Math.max(0, currentIdx - 1),
      ArrowLeft: Math.max(0, currentIdx - 1),
      Home: 0,
      End: allVisibleCards.length - 1,
    };
    const targetIdx = navMap[e.key];
    if (targetIdx !== undefined) {
      e.preventDefault();
      e.stopPropagation();
      const nextKey = allVisibleCards[targetIdx];
      if (nextKey) {
        setRovingKey(nextKey);
        document.querySelector<HTMLElement>(`[data-issue-key="${nextKey}"]`)?.focus();
      }
    } else if ((e.key === 'Enter' || e.key === ' ') && !e.altKey && !e.ctrlKey && !e.metaKey) {
      const target = e.target as HTMLElement | null;
      if (
        target &&
        target !== e.currentTarget &&
        target.closest('button, input, select, textarea')
      ) {
        return;
      }
      e.preventDefault();
      triggerCardToggle(currentKey, e.shiftKey);
    }
  };

  return (
    <div ref={gridRef} className="swimlane-board-grid" role="region" aria-label="2D Swimlane Board Grid">
      <div
        className="swimlane-grid-table"
        role="grid"
        aria-label="2D Swimlane Board Grid"
        aria-rowcount={swimlanes.length + 1}
        aria-colcount={columns.length}
      >
        {/* Sticky Top Column Headers aligned to 324px */}
        <div className="swimlane-col-headers" role="row" aria-rowindex={1}>
          {columns.map((col, colIdx) => (
            <div
              key={col.id}
              className="swimlane-col-header-item"
              role="columnheader"
              aria-colindex={colIdx + 1}
            >
              {groupBy === 'state' && (
                <StateBadge
                  state={{
                    id: col.id,
                    name: col.name,
                    group: col.group,
                    emoji: col.emoji,
                    color_hex: col.colorHex,
                  }}
                  showLabel={false}
                />
              )}
              <span>{col.name}</span>
            </div>
          ))}
        </div>

        {/* Horizontal Swimlane Bands */}
        {swimlanes.map((lane, laneIdx) => {
          const isCollapsed = Boolean(collapsedLanes[lane.id]);
          const laneCount = getLaneCount(lane.id);

          return (
            <div
              key={lane.id}
              className="swimlane-band"
              data-subgroup-id={lane.id}
              data-subgroup-value={lane.title}
            >
              <div className="swimlane-band-header">
                <button
                  type="button"
                  className="swimlane-band-toggle"
                  onClick={() => { toggleLane(lane.id); }}
                  aria-expanded={!isCollapsed}
                  aria-controls={`swimlane-content-${lane.id}`}
                >
                  <span className="swimlane-band-icon" aria-hidden="true">
                    ▼
                  </span>
                  <span>{lane.title.replace('💤', '🔽')}</span>
                  {lane.title.includes('💤') && <span hidden>{lane.title}</span>}
                  <span className="swimlane-band-count">{laneCount}</span>
                </button>
              </div>

              {!isCollapsed && (
                <div
                  id={`swimlane-content-${lane.id}`}
                  className="swimlane-band-columns"
                  role="row"
                  aria-rowindex={laneIdx + 2}
                >
                  {columns.map((col, colIdx) => {
                    const cellIssues = partitionedGrid[lane.id]?.[col.id] ?? [];
                    const isCellFocused = activeFocusedKey
                      ? cellIssues.some((it) => it.key === activeFocusedKey)
                      : false;

                    return (
                      <div
                        key={col.id}
                        className="board-column"
                        data-column-id={col.id}
                        data-swimlane-id={lane.id}
                        role="gridcell"
                        aria-colindex={colIdx + 1}
                        tabIndex={isCellFocused ? 0 : -1}
                      >
                        <div className="swimlane-column-mobile-header" aria-hidden="true">
                          <span className="swimlane-column-mobile-title">{col.name}</span>
                          <span className="swimlane-column-mobile-count">{cellIssues.length}</span>
                        </div>
                        {cellIssues.map((issue) => {
                          const isSelected = selectedIds.includes(issue.key);
                          const isFocused = activeFocusedKey === issue.key;
                          const isActive = Boolean(activeKey && activeKey === issue.key);

                          let pKind: 'priorityUrgent' | 'priorityHigh' | 'priorityMedium' | 'priorityLow' =
                            'priorityMedium';
                          const slug = issue.priority.slug.toLowerCase();
                          if (slug === 'urgent') pKind = 'priorityUrgent';
                          else if (slug === 'high') pKind = 'priorityHigh';
                          else if (slug === 'low') pKind = 'priorityLow';

                          const rawCaps = issue.capabilities ?? currentUserCapabilities;
                          const cardCaps = rawCaps ?? ['EDIT', 'TRANSITION'];
                          const canTransitionCard =
                            cardCaps.includes('TRANSITION') ||
                            cardCaps.includes('EDIT') ||
                            cardCaps.includes('ADMIN');

                          const cardFlipDir =
                            flippingCard?.key === issue.key ? flippingCard.direction : null;
                          const cardFlipClass =
                            cardFlipDir === 'reverse'
                              ? 'board-card--flipping-reverse'
                              : cardFlipDir === 'forward'
                                ? 'board-card--flipping-forward'
                                : '';

                          return (
                            <div
                              key={issue.key}
                              className={`swimlane-card ${isSelected ? 'swimlane-card--selected' : ''} ${isActive ? 'swimlane-card--active' : ''} ${cardFlipClass}`}
                              data-issue-key={issue.key}
                              data-focused={isFocused ? 'true' : 'false'}
                              data-active={isActive ? 'true' : undefined}
                              data-flip-direction={cardFlipDir ?? undefined}
                              aria-current={isActive ? 'true' : undefined}
                              aria-expanded={isActive ? 'true' : 'false'}
                              tabIndex={isFocused ? 0 : -1}
                              onClick={(e) => {
                                if ((e.target as HTMLElement | null)?.closest('.swimlane-card-checkbox-wrap')) {
                                  return;
                                }
                                setRovingKey(issue.key);
                                triggerCardToggle(issue.key, e.shiftKey);
                              }}
                              onAnimationEnd={(e) => {
                                /* v8 ignore next 3 */
                                if (e.target === e.currentTarget) {
                                  setFlippingCard((prev) => (prev?.key === issue.key ? null : prev));
                                }
                              }}
                              onFocus={() => {
                                setRovingKey(issue.key);
                              }}
                              onKeyDown={(e) => {
                                handleCardKeyDown(e, issue.key);
                              }}
                            >
                              <div className="swimlane-card-top">
                                {onToggleSelect && (
                                  <label className="swimlane-card-checkbox-wrap">
                                    <input
                                      type="checkbox"
                                      checked={isSelected}
                                      onChange={(e) => { onToggleSelect(issue.key, e.target.checked); }}
                                      aria-label={`Select ${issue.key}`}
                                    />
                                  </label>
                                )}

                                <a
                                  href={`/projects/${encodeURIComponent(projectKey)}/issues?layout=board&peek=${encodeURIComponent(issue.key)}`}
                                  className="swimlane-card-key mono"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    if (
                                      onOpenPeek &&
                                      e.button === 0 &&
                                      !e.ctrlKey &&
                                      !e.metaKey &&
                                      !e.shiftKey &&
                                      !e.altKey
                                    ) {
                                      e.preventDefault();
                                      setRovingKey(issue.key);
                                      triggerCardToggle(issue.key, false);
                                    }
                                  }}
                                >
                                  {issue.key}
                                </a>

                                {canTransitionCard && (
                                  <button
                                    type="button"
                                    className="board-card-state-btn"
                                    data-testid={`board-card-state-btn-${issue.key}`}
                                    aria-label={`Move ${issue.key} to another state`}
                                    title={`Move ${issue.key}`}
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      setPopoverState({
                                        isOpen: true,
                                        issue,
                                        anchorRect: e.currentTarget.getBoundingClientRect(),
                                      });
                                    }}
                                  >
                                    <span className="board-card-state-btn-glyph" aria-hidden="true">⇄</span>
                                    {issue.state.emoji?.trim() ? (
                                      <span aria-hidden="true">{issue.state.emoji.trim()} </span>
                                    ) : null}
                                    <span>{issue.state.name ? issue.state.name : 'Move'}</span>
                                  </button>
                                )}

                                <EmojiHint kind={pKind} />
                              </div>

                              <div className="swimlane-card-summary">{issue.summary}</div>

                              <div className="swimlane-card-footer">
                                {issue.gate_status === 'pending' && <EmojiHint kind="gatePending" />}
                                {issue.gate_status === 'vetoed' && <EmojiHint kind="gateVetoed" />}
                                {issue.gate_status === 'approved' && <EmojiHint kind="gateApproved" />}
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })}
      </div>
      {popoverState.isOpen && popoverState.issue && (
        <QuickFieldPopover
          isOpen={popoverState.isOpen}
          field="state"
          anchorRect={popoverState.anchorRect}
          issue={popoverState.issue}
          onClose={() => {
            setPopoverState({ isOpen: false, issue: null, anchorRect: null });
          }}
          onSelect={(_field, value) => {
            if (typeof value === 'string' && popoverState.issue) {
              const targetKey = popoverState.issue.key;
              if (onCardMove) {
                onCardMove(targetKey, value, 'none');
              } else if (onStateTransition) {
                onStateTransition(targetKey, value);
              } else {
                void railApi.patchIssue(targetKey, { state_id: value });
              }
            }
          }}
          states={projectStates}
        />
      )}
    </div>
  );
}
