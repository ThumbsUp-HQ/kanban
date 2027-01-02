import React, { useContext, useEffect, useLayoutEffect, useRef, useState, type JSX } from 'react';
import { QueryClientContext } from '@tanstack/react-query';
import {
  draggable,
  dropTargetForElements,
} from '@atlaskit/pragmatic-drag-and-drop/element/adapter';
import { EmojiHint } from '../../components/emoji/EmojiHint.tsx';
import { UserAvatar } from '../../components/user/UserAvatar.tsx';
import { GateStatusPill } from '../gates/GateStatusPill.tsx';
import { ClearVetoLockModal } from '../gates/ClearVetoLockModal.tsx';
import { qk } from '../../api/queryKeys.ts';
import { setOpenerElement } from '../drawer/IssueKeyLink.tsx';
import { QuickFieldPopover } from '../views/QuickFieldPopover.tsx';
import { useTouchDragSensor } from '../views/useTouchDragSensor.ts';
import { TouchReorderPopover } from '../views/TouchReorderPopover.tsx';
import type { IssueItem } from '../views/viewsApi.ts';
import type { BoardAssignee, BoardIssue, BoardPriority, BoardWorkflowState, StateGroup } from './boardApi.ts';
import type { CardLiveVisualState } from './useBoardRealtimeActivity.ts';

export interface BoardCardProps {
  issue: BoardIssue;
  stateGroup: StateGroup;
  workspaceSlug?: string | undefined;
  projectKey?: string | undefined;
  onOpenPeek?: ((issueKey: string | null) => void) | undefined;
  onKeyboardMove?: ((issue: BoardIssue, direction: 'up' | 'down' | 'left' | 'right') => void) | undefined;
  isDragging?: boolean | undefined;
  isActive?: boolean | undefined;
  dropEdge?: 'top' | 'bottom' | null | undefined;
  canCancelGate?: boolean | undefined;
  onCancelGate?: ((executionId: string) => void | Promise<void>) | undefined;
  onJumpToComment?: ((commentId: string) => void) | undefined;
  draggableFactory?: typeof draggable | undefined;
  dropTargetFactory?: typeof dropTargetForElements | undefined;
  onStateTransition?: ((issueKey: string, targetStateId: string) => void) | undefined;
  projectStates?: BoardWorkflowState[] | undefined;
  currentUserCapabilities?: string[] | undefined;
  columnP85AgeHours?: number | undefined;
  ageInCurrentStateHours?: number | undefined;
  isAgingWarning?: boolean | undefined;
  liveActivity?: CardLiveVisualState | undefined;
  onSweepComplete?: ((issueKey: string, seq: number) => void) | undefined;
  onArrivalComplete?: ((issueKey: string) => void) | undefined;
  isHumanUser?: boolean | undefined;
  onVetoLockCleared?: ((issueKey: string) => void) | undefined;
}

export function getCardDragData(issue: BoardIssue) {
  return {
    type: 'card' as const,
    issueKey: issue.key,
    stateId: issue.state_id,
    rank: issue.board_rank,
  };
}

export function getCardDropData(
  element: HTMLElement,
  clientY: number,
  issue: BoardIssue,
) {
  const rect = element.getBoundingClientRect();
  const midY = rect.top + rect.height / 2;
  const edge = clientY < midY ? 'top' : 'bottom';
  return {
    type: 'card' as const,
    issueKey: issue.key,
    stateId: issue.state_id,
    rank: issue.board_rank,
    edge,
  };
}

function formatDueDate(rawDate: string): string {
  const d = new Date(rawDate);
  if (Number.isNaN(d.getTime())) return rawDate;
  return new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' }).format(d);
}

function checkIsOverdue(rawDate: string): boolean {
  const d = new Date(rawDate);
  const time = d.getTime();
  if (Number.isNaN(time)) return false;
  return time < Date.now();
}

type PriorityLevel = 'urgent' | 'high' | 'medium' | 'low';

function getPriorityLevel(priority: BoardPriority | null | undefined): PriorityLevel | null {
  if (!priority) return null;
  const slug = (priority.slug || priority.label).toLowerCase();
  if (slug.includes('urgent')) return 'urgent';
  if (slug.includes('high')) return 'high';
  if (slug.includes('low')) return 'low';
  return 'medium';
}

function PriorityIcon({ level, label, testId }: { level: PriorityLevel; label: string; testId: string }): JSX.Element {
  return (
    <span
      className="board-card-priority-icon"
      role="img"
      aria-label={label}
      data-testid={testId}
      data-priority-icon={level}
      draggable={false}
    >
      <svg
        width="12"
        height="12"
        viewBox="0 0 12 12"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        {level === 'urgent' && (
          <>
            <path d="M6 1.5L10.5 9.75H1.5L6 1.5Z" />
            <path d="M6 4.75V7" />
            <circle cx="6" cy="8.4" r="0.35" fill="currentColor" stroke="none" />
          </>
        )}
        {level === 'high' && (
          <>
            <path d="M3 6.25L6 3.25L9 6.25" />
            <path d="M3 9.5L6 6.5L9 9.5" />
          </>
        )}
        {level === 'medium' && <path d="M2.5 6H9.5" />}
        {level === 'low' && <path d="M3 4.5L6 7.5L9 4.5" />}
      </svg>
    </span>
  );
}

export function normalizeHandle(handle: string): string {
  return handle.trim().replace(/^@+/, '');
}

function getAssigneeLabel(a: BoardAssignee): string {
  const display = a.display_name?.trim();
  if (display) return display;
  const name = a.name?.trim();
  if (name) return name;
  const cleanHandle = a.handle ? normalizeHandle(a.handle) : '';
  return cleanHandle ? `@${cleanHandle}` : 'Agent';
}

function getUserHandle(a: BoardAssignee): string {
  for (const candidate of [a.handle, a.display_name, a.name]) {
    if (typeof candidate === 'string') {
      const clean = normalizeHandle(candidate);
      if (clean) return clean;
    }
  }
  return 'user';
}

/**
 * Accessible, draggable enterprise Kanban card (KB-P3-37, S6.3).
 */
export function BoardCard({
  issue,
  stateGroup,
  workspaceSlug,
  projectKey,
  onOpenPeek,
  onKeyboardMove,
  isDragging = false,
  isActive = false,
  dropEdge = null,
  canCancelGate = true,
  onCancelGate,
  onJumpToComment,
  draggableFactory = draggable,
  dropTargetFactory = dropTargetForElements,
  onStateTransition,
  projectStates,
  currentUserCapabilities,
  columnP85AgeHours,
  ageInCurrentStateHours,
  isAgingWarning,
  liveActivity,
  onSweepComplete,
  onArrivalComplete,
  isHumanUser,
  onVetoLockCleared,
}: BoardCardProps): JSX.Element {
  const cardRef = useRef<HTMLDivElement | null>(null);
  const didDragRef = useRef(false);
  const queryClient = useContext(QueryClientContext);
  const isGatePending = issue.gate_status === 'pending' || Boolean(issue.pending_gate);
  const isReworkTripped = Boolean(issue.rework_tripped_at);
  const [isClearVetoModalOpen, setIsClearVetoModalOpen] = useState(false);
  const [isStatePopoverOpen, setIsStatePopoverOpen] = useState(false);
  const [popoverAnchor, setPopoverAnchor] = useState<DOMRect | null>(null);
  const [isTouchPopoverOpen, setIsTouchPopoverOpen] = useState(false);
  const [flipDirection, setFlipDirection] = useState<'forward' | 'reverse' | null>(null);
  const { isTouchLifted, touchHandlers, isScrollingRef } = useTouchDragSensor({
    delay: 200,
    tolerance: 8,
  });

  const currentAgeHours =
    typeof issue.age_in_current_state_hours === 'number'
      ? issue.age_in_current_state_hours
      : ageInCurrentStateHours;
  const thresholdP85 =
    columnP85AgeHours ??
    (typeof issue.column_p85_age_hours === 'number'
      ? issue.column_p85_age_hours
      : undefined);
  const showAgingWip =
    (isAgingWarning ?? false) ||
    Boolean(issue.is_aging_wip) ||
    (stateGroup === 'started' &&
      currentAgeHours !== undefined &&
      thresholdP85 !== undefined &&
      currentAgeHours > thresholdP85);

  const rawCaps = (issue.capabilities as string[] | undefined) ?? currentUserCapabilities;
  const capabilities = rawCaps ?? ['EDIT', 'TRANSITION'];
  const canTransition =
    capabilities.includes('TRANSITION') ||
    capabilities.includes('EDIT') ||
    capabilities.includes('ADMIN');

  const cachedMe = queryClient?.getQueryData<{
    principal_type?: string | null;
    type?: string | null;
    is_agent?: boolean | null;
  }>(qk.me());
  const isCachedAgent =
    cachedMe?.principal_type?.toUpperCase() === 'AGENT' ||
    cachedMe?.type?.toUpperCase() === 'AGENT' ||
    cachedMe?.is_agent === true;
  const effectiveIsHumanUser = isHumanUser ?? !isCachedAgent;
  const canClearVetoLock = effectiveIsHumanUser && canTransition;

  const resolvedStateName =
    issue.state?.name ??
    projectStates?.find((s) => s.id === issue.state_id)?.name ??
    'Move';

  const handleStateBtnClick = (e: React.MouseEvent<HTMLButtonElement>): void => {
    e.preventDefault();
    e.stopPropagation();
    setPopoverAnchor(e.currentTarget.getBoundingClientRect());
    setIsStatePopoverOpen(true);
  };

  const resolvedProjectKey =
    projectKey ?? issue.project_key ?? (issue.key ? issue.key.split('-')[0] : 'KAN') ?? 'KAN';
  const resolvedWorkspaceSlug =
    workspaceSlug ??
    (/^\/w\/([^/]+)/.exec(typeof window !== 'undefined' ? window.location.pathname : '')?.[1] ??
      'default');
  const canonicalHref = `/w/${encodeURIComponent(resolvedWorkspaceSlug)}/p/${encodeURIComponent(resolvedProjectKey)}/issues/${encodeURIComponent(issue.key)}`;

  const triggerFlip = (direction: 'forward' | 'reverse'): void => {
    if (isDragging) {
      return;
    }
    const reducedMotion =
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (!reducedMotion) {
      setFlipDirection(direction);
    }
  };

  const handleAnchorClick = (e: React.MouseEvent<HTMLAnchorElement>): void => {
    if (e.defaultPrevented || didDragRef.current) {
      e.preventDefault();
      e.stopPropagation();
      didDragRef.current = false;
      return;
    }
    // Normal left-click without modifier keys toggles peek drawer in-page
    if (e.button === 0 && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      togglePeekFromCard(e.currentTarget);
    }
  };

  const sweepSeq = liveActivity?.sweepSeq ?? null;
  const sweepPhase = liveActivity?.sweepPhase ?? null;
  const liveTint = liveActivity?.tint ?? null;
  const livePillLabel = liveActivity?.pillLabel ?? null;
  const isLiveTtlActive = Boolean(liveActivity?.isTtlActive);

  const liveActivityRef = useRef({
    issueKey: issue.key,
    sweepSeq,
    onSweepComplete,
    onArrivalComplete,
  });

  useEffect(() => {
    liveActivityRef.current = {
      issueKey: issue.key,
      sweepSeq,
      onSweepComplete,
      onArrivalComplete,
    };
  }, [issue.key, sweepSeq, onSweepComplete, onArrivalComplete]);

  // Synchronize custom state color accent on card container (KAN-383)
  useLayoutEffect(() => {
    const el = cardRef.current;
    /* v8 ignore next 3 */
    if (!el) {
      return;
    }
    const colorHex = issue.state?.color_hex;
    const safeHex =
      colorHex && /^#[0-9A-Fa-f]{6}$/.test(colorHex.trim())
        ? colorHex.trim()
        : null;
    if (safeHex) {
      el.style.setProperty('--card-state-accent', safeHex);
    } else {
      el.style.removeProperty('--card-state-accent');
    }
  }, [issue.state?.color_hex]);

  useEffect(() => {
    const el = cardRef.current;
    /* v8 ignore next 3 */
    if (!el) {
      return;
    }

    const cleanupDraggable = draggableFactory({
      element: el,
      canDrag: () => !isGatePending && !isScrollingRef.current,
      getInitialData: () => getCardDragData(issue),
      onDragStart: () => {
        didDragRef.current = true;
      },
    });

    const cleanupDropTarget = dropTargetFactory({
      element: el,
      getData: ({ input, element }) => getCardDropData(element as HTMLElement, input.clientY, issue),
    });

    const onNativeAnimationEnd = (e: Event): void => {
      const animName = (e as AnimationEvent).animationName || '';
      if (e.target === e.currentTarget && animName.startsWith('kb-board-card-flip')) {
        setFlipDirection(null);
      } else if (e.target === e.currentTarget && animName === 'kb-card-arrive') {
        liveActivityRef.current.onArrivalComplete?.(liveActivityRef.current.issueKey);
      } else if (
        animName.startsWith('kb-card-sweep') &&
        liveActivityRef.current.sweepSeq !== null
      ) {
        liveActivityRef.current.onSweepComplete?.(
          liveActivityRef.current.issueKey,
          liveActivityRef.current.sweepSeq,
        );
      }
    };
    el.addEventListener('animationend', onNativeAnimationEnd);

    return () => {
      el.removeEventListener('animationend', onNativeAnimationEnd);
      cleanupDraggable();
      cleanupDropTarget();
    };
  }, [issue, isGatePending, draggableFactory, dropTargetFactory, isScrollingRef]);

  const handleOpenPeek = (targetEl?: HTMLElement | null): void => {
    setOpenerElement(targetEl ?? cardRef.current);
    if (onOpenPeek) {
      onOpenPeek(issue.key);
    } else {
      const url = new URL(window.location.href);
      url.searchParams.set('layout', 'board');
      url.searchParams.set('peek', issue.key);
      window.history.pushState({}, '', url.toString());
      window.dispatchEvent(new PopStateEvent('popstate'));
    }
  };

  const handleClosePeek = (): void => {
    cardRef.current?.focus({ preventScroll: true });
    if (onOpenPeek) {
      onOpenPeek(null);
    } else {
      const url = new URL(window.location.href);
      url.searchParams.delete('peek');
      window.history.pushState({ suppressAutoPeek: true }, '', url.toString());
      window.dispatchEvent(new PopStateEvent('popstate'));
    }
  };

  const togglePeekFromCard = (targetEl?: HTMLElement | null): void => {
    if (isActive) {
      triggerFlip('reverse');
      handleClosePeek();
    } else {
      triggerFlip('forward');
      handleOpenPeek(targetEl);
    }
  };

  const handleCardClick = (e: React.MouseEvent<HTMLDivElement>): void => {
    if (e.defaultPrevented || didDragRef.current) {
      didDragRef.current = false;
      return;
    }
    const target = e.target as HTMLElement | null;
    if (
      target?.closest(
        'button, input, select, textarea, a, [role="button"]:not(.board-card)',
      )
    ) {
      return;
    }
    togglePeekFromCard(cardRef.current);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>): void => {
    if ((e.key === 'Enter' || e.key === ' ') && !e.altKey && !e.ctrlKey && !e.metaKey) {
      const target = e.target as HTMLElement | null;
      if (
        target &&
        target !== e.currentTarget &&
        target.closest('button, input, select, textarea')
      ) {
        return;
      }
      e.preventDefault();
      togglePeekFromCard(cardRef.current);
      return;
    }

    if (e.altKey && onKeyboardMove) {
      if (e.key === 'ArrowUp') {
        e.preventDefault();
        onKeyboardMove(issue, 'up');
      } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        onKeyboardMove(issue, 'down');
      } else if (e.key === 'ArrowLeft') {
        e.preventDefault();
        onKeyboardMove(issue, 'left');
      } else if (e.key === 'ArrowRight') {
        e.preventDefault();
        onKeyboardMove(issue, 'right');
      }
    }
  };

  const priorityLevel = getPriorityLevel(issue.priority);

  // Overdue style suppressed when completed or cancelled (S7.2 8e)
  const isOverdue = Boolean(issue.due_date && checkIsOverdue(issue.due_date));
  const showOverdueStyle = isOverdue && stateGroup !== 'completed' && stateGroup !== 'cancelled';

  const handleAnimationEnd = (
    e: React.AnimationEvent<HTMLDivElement>,
  ): void => {
    const nativeAnimName =
      (e.nativeEvent as unknown as { animationName?: string }).animationName ?? '';
    const animName = e.animationName.length > 0 ? e.animationName : nativeAnimName;
    if (e.target === e.currentTarget) {
      if (animName.startsWith('kb-board-card-flip')) {
        setFlipDirection(null);
      } else if (animName === 'kb-card-arrive') {
        onArrivalComplete?.(issue.key);
      }
    }
  };

  const activeFlipDirection = flipDirection && !isDragging ? flipDirection : null;
  const flipClassName =
    activeFlipDirection === 'reverse'
      ? 'board-card--flipping-reverse'
      : activeFlipDirection === 'forward'
        ? 'board-card--flipping-forward'
        : '';

  const showArrived = Boolean(
    liveActivity?.arrived &&
      !isDragging &&
      !isTouchLifted &&
      !activeFlipDirection,
  );
  const tintSlug = liveTint ? liveTint.replace('_', '-') : null;
  const sweepTintClass =
    tintSlug && (sweepSeq !== null || isLiveTtlActive)
      ? `board-card--sweep-tint-${tintSlug}`
      : '';
  const arrivedClass = showArrived ? 'board-card--arrived' : '';

  return (
    <div
      ref={cardRef}
      role="button"
      tabIndex={0}
      className={`board-card board-card--state-${stateGroup} ${isGatePending ? 'board-card--pending-gate' : ''} ${isTouchLifted ? 'board-card--touch-lifted' : ''} ${isActive ? 'board-card--active' : ''} ${flipClassName} ${sweepTintClass} ${arrivedClass}`}
      data-testid={`board-card-${issue.key}`}
      data-issue-key={issue.key}
      data-state-group={stateGroup}
      data-priority={issue.priority?.slug ?? 'none'}
      data-gate-pending={isGatePending ? 'true' : undefined}
      aria-disabled={isGatePending ? 'true' : undefined}
      title={isGatePending ? 'Transition gate in progress' : undefined}
      data-dragging={isDragging ? 'true' : undefined}
      data-active={isActive ? 'true' : undefined}
      data-flip-direction={activeFlipDirection ?? undefined}
      data-arrived={showArrived ? 'true' : undefined}
      aria-current={isActive ? 'true' : undefined}
      aria-expanded={isActive ? 'true' : 'false'}
      data-drop-target={dropEdge ?? undefined}
      data-touch-lifted={isTouchLifted ? 'true' : undefined}
      onKeyDown={handleKeyDown}
      onPointerDown={() => {
        didDragRef.current = false;
      }}
      onDragStart={() => {
        didDragRef.current = true;
      }}
      onClick={handleCardClick}
      onAnimationEnd={handleAnimationEnd}
      aria-label={`${issue.key} ${issue.summary}`.trim()}
      {...touchHandlers}
    >
      {sweepSeq !== null && sweepPhase !== null && (
        <div
          className="board-card-sweep-layer"
          aria-hidden="true"
          data-testid={`board-card-sweep-${issue.key}`}
          data-sweep-seq={String(sweepSeq)}
          data-sweep-phase={sweepPhase}
          data-sweep-tint={liveTint ?? 'update'}
        >
          <div
            className={`board-card-sweep-sheen board-card-sweep-sheen--${sweepPhase}`}
            onAnimationEnd={(e) => {
              const nativeAnimName =
                (e.nativeEvent as unknown as { animationName?: string }).animationName ?? '';
              const animName = e.animationName.length > 0 ? e.animationName : nativeAnimName;
              if (animName.startsWith('kb-card-sweep')) {
                e.stopPropagation();
                onSweepComplete?.(issue.key, sweepSeq);
              }
            }}
          />
        </div>
      )}
      <div className="board-card-top">
        <a
          href={canonicalHref}
          className="board-card-key mono"
          data-testid={`board-card-key-${issue.key}`}
          draggable={false}
          onClick={handleAnchorClick}
        >
          {issue.key}
        </a>
        <div className="board-card-top-badges">
          {canTransition && (
            <>
              <button
                type="button"
                className="board-card-touch-action-btn board-card-touch-reorder-btn"
                data-testid={`board-card-touch-action-${issue.key}`}
                aria-label={`Quick move ${issue.key}`}
                title={`Quick move ${issue.key}`}
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  setIsTouchPopoverOpen(true);
                }}
              >
                <span className="board-card-touch-glyph" aria-hidden="true">⇅</span>
                <span className="visually-hidden">Quick move</span>
              </button>
              <button
                type="button"
                className="board-card-state-btn"
                data-testid={`board-card-state-btn-${issue.key}`}
                aria-label={`Move ${issue.key} to another state`}
                title={`Move ${issue.key}`}
                onClick={handleStateBtnClick}
              >
                <span className="board-card-state-btn-dot" aria-hidden="true" />
                <span className="board-card-state-btn-glyph" aria-hidden="true">⇄</span>
                <span>{resolvedStateName}</span>
              </button>
            </>
          )}
          {isReworkTripped && (
            <span
              className="board-card-tripped-pill-guard"
              onClick={(e) => { e.stopPropagation(); }}
              onPointerDown={(e) => { e.stopPropagation(); }}
              onKeyDown={(e) => { e.stopPropagation(); }}
            >
              <GateStatusPill
                status="tripped"
                issueKey={issue.key}
                reworkRejectionStreak={issue.rework_rejection_streak}
                reworkMaxAttempts={issue.rework_max_attempts}
                canClearVetoLock={canClearVetoLock}
                onClearVetoLock={() => { setIsClearVetoModalOpen(true); }}
              />
            </span>
          )}
          {!isReworkTripped && isGatePending && (
            <GateStatusPill
              status="pending"
              pendingGate={issue.pending_gate}
              issueKey={issue.key}
              canCancel={canCancelGate}
              onCancelGate={onCancelGate}
            />
          )}
          {!isReworkTripped &&
            !isGatePending &&
            (issue.gate_status === 'rejected' ||
              issue.latest_gate_verdict?.decision === 'reject') && (
              <GateStatusPill
                status="rejected"
                latestVerdict={issue.latest_gate_verdict}
                issueKey={issue.key}
                reworkRemainingAttempts={issue.rework_remaining_attempts}
                onJumpToComment={onJumpToComment}
              />
            )}
          {!isReworkTripped &&
            !isGatePending &&
            (issue.gate_status === 'approved' ||
              issue.latest_gate_verdict?.decision === 'approve') && (
              <GateStatusPill
                status="approved"
                latestVerdict={issue.latest_gate_verdict}
                issueKey={issue.key}
              />
            )}
          {issue.has_explicit_acl && (
            <EmojiHint kind="access" label="Access scope" testId={`acl-badge-${issue.key}`} />
          )}
        </div>
      </div>

      <a
        href={canonicalHref}
        className="board-card-summary-link"
        data-testid={`board-card-summary-${issue.key}`}
        draggable={false}
        onClick={handleAnchorClick}
      >
        <div className="board-card-summary">{issue.summary}</div>
      </a>

      <div className="board-card-meta">
        {priorityLevel && (
          <span
            className={`board-card-chip board-card-priority-pill board-card-priority-pill--${(issue.priority?.slug ?? 'none').toLowerCase()}`}
            data-testid={`priority-pill-${issue.key}`}
            title={`Priority: ${issue.priority?.label ?? priorityLevel}`}
          >
            <PriorityIcon
              level={priorityLevel}
              label={issue.priority?.label ?? 'Priority'}
              testId={`priority-${issue.key}`}
            />
            {issue.priority?.label && (
              <span className="board-card-priority-label">{issue.priority.label}</span>
            )}
          </span>
        )}

        {issue.assignees?.map((a, idx) => {
          const chipKey = a.id || String(idx);
          const isAgent =
            a.is_agent === true || (a as BoardAssignee & { type?: string }).type === 'AGENT';
          if (isAgent) {
            const agentName = getAssigneeLabel(a);
            const cleanHandle = a.handle ? normalizeHandle(a.handle) : '';
            const normalizedHandle = cleanHandle ? `@${cleanHandle}` : '';
            const agentTooltip =
              normalizedHandle && normalizedHandle !== agentName
                ? `${agentName} (${normalizedHandle})`
                : agentName;
            return (
              <span key={chipKey} className="board-card-chip" title={agentTooltip}>
                <EmojiHint kind="agent" label={agentTooltip} />
                <span>{agentName}</span>
              </span>
            );
          }
          if (a.free_text) {
            return (
              <span
                key={chipKey}
                className="board-card-chip board-card-chip--external assignee-chip--external"
                data-testid={`external-assignee-${issue.key}`}
              >
                <EmojiHint kind="externalAssignee" label="External free-text assignee" />
                <span>{a.free_text}</span>
              </span>
            );
          }
          const userHandle = getUserHandle(a);
          return (
            <span key={chipKey} className="board-card-chip">
              <UserAvatar
                size="xs"
                avatarUrl={a.avatar_url}
                displayName={a.display_name ?? a.name}
                handle={a.handle ? normalizeHandle(a.handle) || undefined : undefined}
                principalId={a.id}
              />
              <span>@{userHandle}</span>
            </span>
          );
        })}

        {issue.due_date && (
          <span
            className={`board-card-chip ${showOverdueStyle ? 'board-card-chip--due-overdue' : ''}`}
            data-testid={`due-date-${issue.key}`}
          >
            📅 {formatDueDate(issue.due_date)}
          </span>
        )}

        {issue.cycle && (
          <span className="board-card-chip" data-testid={`cycle-${issue.key}`}>
            🔄 {issue.cycle.name}
          </span>
        )}

        {showAgingWip && (
          <span
            className="board-card-chip board-card-chip--aging-wip"
            data-testid={`aging-wip-${issue.key}`}
            aria-label={`Aging WIP warning: issue has been in progress for ${currentAgeHours !== undefined ? String(Math.round(currentAgeHours)) : ''} hours`}
          >
            ⏱️ Aging WIP{currentAgeHours !== undefined ? ` (${String(Math.round(currentAgeHours))}h)` : ''}
          </span>
        )}
      </div>
      {isStatePopoverOpen && (
        <QuickFieldPopover
          isOpen={isStatePopoverOpen}
          field="state"
          anchorRect={popoverAnchor}
          issue={{
            id: issue.id,
            key: issue.key,
            summary: issue.summary,
            state: issue.state ?? {
              id: issue.state_id,
              name: resolvedStateName !== 'Move' ? resolvedStateName : issue.state_id,
              group: stateGroup,
            },
            priority: issue.priority ? { id: issue.priority.id, label: issue.priority.label, slug: issue.priority.slug } : { id: 'none', label: 'None', slug: 'none' },
          } as unknown as IssueItem}
          onClose={() => { setIsStatePopoverOpen(false); }}
          onSelect={(field, value) => {
            if (field === 'state' && typeof value === 'string') {
              onStateTransition?.(issue.key, value);
            }
          }}
          states={projectStates}
        />
      )}
      {isTouchPopoverOpen && (
        <TouchReorderPopover
          isOpen={isTouchPopoverOpen}
          itemKey={issue.key}
          itemSummary={issue.summary}
          currentStateId={issue.state_id}
          states={projectStates && projectStates.length > 0 ? projectStates : [
            { id: 'state-backlog', name: 'Backlog', group: 'backlog' },
            { id: 'state-todo', name: 'To Do', group: 'unstarted' },
            { id: 'state-in-progress', name: 'In Progress', group: 'started' },
            { id: 'state-in-review', name: 'In Review', group: 'started' },
            { id: 'state-done', name: 'Done', group: 'completed' },
          ]}
          kind="issue"
          onClose={() => { setIsTouchPopoverOpen(false); }}
          onSelectState={(targetStateId) => {
            onStateTransition?.(issue.key, targetStateId);
            setIsTouchPopoverOpen(false);
          }}
          onApplyMove={(targetStateId, rank) => {
            onStateTransition?.(issue.key, targetStateId);
            if (rank && onKeyboardMove) {
              onKeyboardMove(issue, rank === 'top' ? 'up' : 'down');
            }
            setIsTouchPopoverOpen(false);
          }}
        />
      )}
      {isClearVetoModalOpen && (
        <ClearVetoLockModal
          isOpen={isClearVetoModalOpen}
          issueKey={issue.key}
          onClose={() => { setIsClearVetoModalOpen(false); }}
          onCleared={() => {
            onVetoLockCleared?.(issue.key);
            if (queryClient) {
              void queryClient.invalidateQueries({ queryKey: ['issues'] });
              void queryClient.invalidateQueries({ queryKey: qk.issue(issue.key) });
            }
            window.dispatchEvent(new CustomEvent('kb:issue-updated'));
          }}
        />
      )}
      {livePillLabel && (
        <span
          className={`board-card-live-pill ${tintSlug ? `board-card-live-pill--${tintSlug}` : ''}`}
          data-testid={`board-card-live-pill-${issue.key}`}
          data-live-tint={liveTint ?? 'update'}
          aria-hidden="true"
        >
          {livePillLabel}
        </span>
      )}
    </div>
  );
}
