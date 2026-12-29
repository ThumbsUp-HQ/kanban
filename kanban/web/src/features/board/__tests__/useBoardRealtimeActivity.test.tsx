// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { IssueUpdatedEventDetail, RealtimeClient, RealtimeEvent, RealtimeEventHandler } from '../../../api/realtime.ts';
import type { BoardIssue, BoardWorkflowState } from '../boardApi.ts';
import {
  ARRIVAL_DURATION_MS,
  BULK_STORM_THRESHOLD,
  LOCAL_MOVE_WINDOW_MS,
  PILL_TTL_MS,
  SWEEP_DURATION_MS,
  useBoardRealtimeActivity,
} from '../useBoardRealtimeActivity.ts';

const mockStates: BoardWorkflowState[] = [
  { id: 'st-backlog', name: 'Backlog', group: 'backlog', sort_order: 1 },
  { id: 'st-todo', name: 'Todo', group: 'unstarted', sort_order: 2 },
  { id: 'st-progress', name: 'In Progress', group: 'started', sort_order: 3 },
  { id: 'st-review', name: 'In Review', group: 'started', sort_order: 4 },
  { id: 'st-done', name: 'Done', group: 'completed', sort_order: 5 },
];

function createMockRealtime(): {
  client: RealtimeClient;
  emit: (event: RealtimeEvent) => void;
} {
  const handlers = new Set<RealtimeEventHandler>();
  const client = {
    state: 'open' as const,
    onEvent: vi.fn((handler: RealtimeEventHandler) => {
      handlers.add(handler);
      return () => {
        handlers.delete(handler);
      };
    }),
  } as unknown as RealtimeClient;
  return {
    client,
    emit: (event: RealtimeEvent) => {
      for (const h of handlers) {
        h(event);
      }
    },
  };
}

function dispatchIssueUpdated(detail: Partial<IssueUpdatedEventDetail>) {
  window.dispatchEvent(new CustomEvent('kb:issue-updated', { detail }));
}

describe('useBoardRealtimeActivity (KAN-920)', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-29T00:00:00.000Z'));
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('enforces exact lock-and-trailing-replay timeline t=0/100/200/300/900ms with highest-severity tint and idempotent unlock', () => {
    const { client, emit } = createMockRealtime();
    const initialIssues: BoardIssue[] = [
      { id: 'i1', key: 'KAN-1', summary: 'One', state_id: 'st-review', board_rank: '01' },
    ];

    const { result, unmount } = renderHook(() =>
      useBoardRealtimeActivity({
        projectKey: 'KAN',
        issues: initialIssues,
        states: mockStates,
        realtimeClient: client,
      }),
    );

    // t = 0ms: initial event starts sweep seq=1 ('a'), locked
    act(() => {
      emit({
        id: 'ev-0',
        channel: 'project:KAN',
        type: 'comment.created',
        payload: { issue_key: 'KAN-1', project_key: 'KAN', activity_event_type: 'COMMENT_CREATED' },
      });
    });
    expect(result.current.activityByKey.get('KAN-1')).toEqual({
      sweepSeq: 1,
      sweepPhase: 'a',
      tint: 'update',
      pillLabel: 'Comment',
      arrived: false,
      isTtlActive: true,
    });
    expect(vi.getTimerCount()).toBe(1);

    // t = 100ms: intervening link event does NOT restart or stack animation
    act(() => {
      vi.advanceTimersByTime(100);
      emit({
        id: 'ev-100',
        channel: 'project:KAN',
        type: 'link.created',
        payload: { issue_key: 'KAN-1', project_key: 'KAN', activity_event_type: 'LINK_CREATED' },
      });
    });
    expect(result.current.activityByKey.get('KAN-1')?.sweepSeq).toBe(1);
    expect(result.current.activityByKey.get('KAN-1')?.sweepPhase).toBe('a');

    // t = 200ms: intervening gate veto (highest severity danger) recorded in pendingNote
    act(() => {
      vi.advanceTimersByTime(100);
      emit({
        id: 'ev-200',
        channel: 'project:KAN',
        type: 'workflow.gate.rejected',
        payload: {
          issue_key: 'KAN-1',
          project_key: 'KAN',
          activity_event_type: 'GATE_REJECTED',
          from_state_id: 'st-todo',
          from_state: 'Todo',
        },
      });
    });
    expect(result.current.activityByKey.get('KAN-1')?.sweepSeq).toBe(1);

    // t = 300ms: intervening transition to Todo + lower-severity update keeps danger tint and coalesces label
    act(() => {
      vi.advanceTimersByTime(100);
      emit({
        id: 'ev-300a',
        channel: 'project:KAN',
        type: 'issue.transitioned',
        payload: {
          issue_key: 'KAN-1',
          project_key: 'KAN',
          activity_event_type: 'ISSUE_STATE_CHANGED',
          to_state_id: 'st-todo',
          to_state_name: 'Todo',
        },
      });
      emit({
        id: 'ev-300b',
        channel: 'project:KAN',
        type: 'issue.updated',
        payload: { issue_key: 'KAN-1', project_key: 'KAN' },
      });
    });
    expect(result.current.activityByKey.get('KAN-1')?.sweepSeq).toBe(1);
    expect(vi.getTimerCount()).toBe(1);

    // t = 900ms: animationend unlocks seq=1 and triggers ONE trailing sweep seq=2 ('b')
    act(() => {
      vi.advanceTimersByTime(600);
      result.current.notifySweepComplete('KAN-1', 1);
    });
    expect(result.current.activityByKey.get('KAN-1')).toEqual({
      sweepSeq: 2,
      sweepPhase: 'b',
      tint: 'gate_rejected',
      pillLabel: 'Gate vetoed - Moved to Todo',
      arrived: false,
      isTtlActive: true,
    });

    // Idempotent duplicate notifySweepComplete(KAN-1, 1) is a no-op
    act(() => {
      result.current.notifySweepComplete('KAN-1', 1);
    });
    expect(result.current.activityByKey.get('KAN-1')?.sweepSeq).toBe(2);

    // Reaper unlocks seq=2 after 900ms while pill remains for TTL
    act(() => {
      vi.advanceTimersByTime(SWEEP_DURATION_MS);
    });
    expect(result.current.activityByKey.get('KAN-1')?.sweepSeq).toBeNull();
    expect(result.current.activityByKey.get('KAN-1')?.pillLabel).toBe('Gate vetoed - Moved to Todo');
    expect(result.current.activityByKey.get('KAN-1')?.isTtlActive).toBe(true);

    // Pill expires at PILL_TTL_MS from t=900ms (remaining = 2500 - 900 = 1600ms)
    act(() => {
      vi.advanceTimersByTime(PILL_TTL_MS - SWEEP_DURATION_MS);
    });
    expect(result.current.activityByKey.size).toBe(0);
    expect(vi.getTimerCount()).toBe(0);

    // Forward cross-column arrival settles after ARRIVAL_DURATION_MS (260ms)
    act(() => {
      emit({
        id: 'ev-forward-move',
        channel: 'project:KAN',
        type: 'issue.transitioned',
        payload: {
          issue_key: 'KAN-1',
          project_key: 'KAN',
          to_state_id: 'st-progress',
          to_state_name: 'In Progress',
        },
      });
    });
    expect(result.current.activityByKey.get('KAN-1')?.arrived).toBe(true);
    act(() => {
      vi.advanceTimersByTime(ARRIVAL_DURATION_MS);
    });
    expect(result.current.activityByKey.get('KAN-1')?.arrived).toBe(false);

    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  it('coalesces 5 link events into "+5 links" and cleans timers unconditionally on unmount', () => {
    const { client, emit } = createMockRealtime();
    const issues: BoardIssue[] = [
      { id: 'i1', key: 'KAN-1', summary: 'One', state_id: 'st-todo', board_rank: '01' },
    ];

    const { result, unmount } = renderHook(() =>
      useBoardRealtimeActivity({
        projectKey: 'KAN',
        issues,
        states: mockStates,
        realtimeClient: client,
      }),
    );

    act(() => {
      emit({
        id: 'ev-start',
        channel: 'project:KAN',
        type: 'comment.created',
        payload: { issue_key: 'KAN-1', project_key: 'KAN' },
      });
      for (let i = 0; i < 5; i++) {
        emit({
          id: `ev-link-${String(i)}`,
          channel: 'project:KAN',
          type: 'link.created',
          payload: { issue_key: 'KAN-1', project_key: 'KAN' },
        });
      }
    });

    // At t=900ms reaper promotes coalesced "+5 links"
    act(() => {
      vi.advanceTimersByTime(SWEEP_DURATION_MS);
    });
    expect(result.current.activityByKey.get('KAN-1')?.pillLabel).toBe('+5 links');
    expect(result.current.activityByKey.get('KAN-1')?.sweepSeq).toBe(2);

    // Unmount mid-flight leaves zero dangling timers
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  it('covers all 5 event tint classes, gate labels, and coalesced comments/updates', () => {
    const { client, emit } = createMockRealtime();
    const issues: BoardIssue[] = [
      { id: 'i1', key: 'KAN-1', summary: 'One', state_id: 'st-todo', board_rank: '01' },
      { id: 'i2', key: 'KAN-2', summary: 'Two', state_id: 'st-todo', board_rank: '02' },
      { id: 'i3', key: 'KAN-3', summary: 'Three', state_id: 'st-todo', board_rank: '03' },
      { id: 'i4', key: 'KAN-4', summary: 'Four', state_id: 'st-todo', board_rank: '04' },
    ];

    const { result } = renderHook(() =>
      useBoardRealtimeActivity({
        projectKey: 'KAN',
        issues,
        states: mockStates,
        realtimeClient: client,
      }),
    );

    act(() => {
      emit({
        id: 'e-created',
        channel: 'project:KAN',
        type: 'issue.created',
        payload: { issue_key: 'KAN-1', project_key: 'KAN', to_state_id: 'st-todo' },
      });
      emit({
        id: 'e-pending',
        channel: 'project:KAN',
        type: 'workflow.gate.pending',
        payload: { issue_key: 'KAN-2', project_key: 'KAN', to_state_id: 'st-review' },
      });
      emit({
        id: 'e-approved',
        channel: 'project:KAN',
        type: 'workflow.gate.approved',
        payload: { issue_key: 'KAN-3', project_key: 'KAN', to_state_id: 'st-done' },
      });
      emit({
        id: 'e-timeout',
        channel: 'project:KAN',
        type: 'workflow.gate.timed_out',
        payload: { issue_key: 'KAN-4', project_key: 'KAN' },
      });
    });

    expect(result.current.activityByKey.get('KAN-1')).toMatchObject({ tint: 'created', pillLabel: 'Created', arrived: true });
    expect(result.current.activityByKey.get('KAN-2')).toMatchObject({ tint: 'gate_pending', pillLabel: 'Gate running', arrived: true });
    expect(result.current.activityByKey.get('KAN-3')).toMatchObject({ tint: 'gate_approved', pillLabel: 'Gate passed', arrived: true });
    expect(result.current.activityByKey.get('KAN-4')).toMatchObject({ tint: 'gate_rejected', pillLabel: 'Gate timed out', arrived: false });

    // Coalesce multiple comments on KAN-1 and multiple generic updates on KAN-4
    act(() => {
      emit({ id: 'c1', channel: 'project:KAN', type: 'comment.created', payload: { issue_key: 'KAN-1' } });
      emit({ id: 'c2', channel: 'project:KAN', type: 'comment.updated', payload: { issue_key: 'KAN-1' } });
      emit({ id: 'u1', channel: 'project:KAN', type: 'issue.updated', payload: { issue_key: 'KAN-4' } });
      emit({ id: 'u2', channel: 'project:KAN', type: 'issue.updated', payload: { issue_key: 'KAN-4' } });
      vi.advanceTimersByTime(SWEEP_DURATION_MS);
    });
    expect(result.current.activityByKey.get('KAN-1')?.pillLabel).toBe('+2 comments');
    expect(result.current.activityByKey.get('KAN-4')?.pillLabel).toBe('+2 updates');

    // Explicit notifyArrivalComplete
    act(() => {
      emit({
        id: 'c-cancel',
        channel: 'project:KAN',
        type: 'workflow.gate.cancelled',
        payload: { issue_key: 'KAN-2', activity_event_type: 'GATE_ABORTED_STALE' },
      });
      result.current.notifyArrivalComplete('KAN-1');
    });
    expect(result.current.activityByKey.get('KAN-1')?.arrived).toBe(false);
    // Repeated notifyArrivalComplete is safe no-op
    act(() => {
      result.current.notifyArrivalComplete('KAN-1');
    });
  });

  it('seeds initial state map only after non-empty hydration settles (not on empty issues=[])', () => {
    const initialEmpty: BoardIssue[] = [];
    const hydratedIssues: BoardIssue[] = [
      { id: 'i1', key: 'KAN-1', summary: 'One', state_id: 'st-todo', board_rank: '01' },
      { id: 'i2', key: 'KAN-2', summary: 'Two', state_id: 'st-progress', board_rank: '02' },
    ];

    const { result, rerender } = renderHook(
      ({ issues }: { issues: BoardIssue[] }) =>
        useBoardRealtimeActivity({
          projectKey: 'KAN',
          issues,
          states: mockStates,
        }),
      { initialProps: { issues: initialEmpty } },
    );

    expect(result.current.activityByKey.size).toBe(0);

    // First non-empty render seeds quietly with zero sweeps/arrivals
    rerender({ issues: hydratedIssues });
    expect(result.current.activityByKey.size).toBe(0);

    // Subsequent remote addition + state change triggers created + moved arrivals
    rerender({
      issues: [
        { id: 'i1', key: 'KAN-1', summary: 'One', state_id: 'st-progress', board_rank: '01' },
        { id: 'i2', key: 'KAN-2', summary: 'Two', state_id: 'st-todo', board_rank: '02', gate_status: 'rejected' },
        { id: 'i3', key: 'KAN-3', summary: 'Three', state_id: 'st-backlog', board_rank: '03' },
      ],
    });

    expect(result.current.activityByKey.get('KAN-1')).toMatchObject({
      tint: 'update',
      pillLabel: 'Moved to In Progress',
      arrived: true,
    });
    expect(result.current.activityByKey.get('KAN-2')).toMatchObject({
      tint: 'gate_rejected',
      pillLabel: 'Gate vetoed - Moved to Todo',
      arrived: false,
    });
    expect(result.current.activityByKey.get('KAN-3')).toMatchObject({
      tint: 'created',
      pillLabel: 'Created',
      arrived: true,
    });
  });

  it('suppresses self-echoes within 1500ms of markLocalMove and resumes after window expires', () => {
    const { client, emit } = createMockRealtime();
    const baseIssues: BoardIssue[] = [
      { id: 'i1', key: 'KAN-1', summary: 'One', state_id: 'st-todo', board_rank: '01' },
    ];

    const { result, rerender } = renderHook(
      ({ issues }: { issues: BoardIssue[] }) =>
        useBoardRealtimeActivity({
          projectKey: 'KAN',
          issues,
          states: mockStates,
          realtimeClient: client,
        }),
      { initialProps: { issues: baseIssues } },
    );

    act(() => {
      result.current.markLocalMove('KAN-1');
    });

    // Local optimistic prop change and server echo within 1500ms are suppressed
    rerender({
      issues: [{ id: 'i1', key: 'KAN-1', summary: 'One', state_id: 'st-progress', board_rank: '01' }],
    });
    act(() => {
      vi.advanceTimersByTime(200);
      emit({
        id: 'echo-1',
        channel: 'project:KAN',
        type: 'issue.transitioned',
        payload: { issue_key: 'KAN-1', project_key: 'KAN', to_state_id: 'st-progress' },
      });
      emit({
        id: 'echo-2',
        channel: 'project:KAN',
        type: 'issue.updated',
        payload: { issue_key: 'KAN-1', project_key: 'KAN' },
      });
    });
    expect(result.current.activityByKey.size).toBe(0);

    // After 1500ms window expires, remote transitions animate normally
    act(() => {
      vi.advanceTimersByTime(LOCAL_MOVE_WINDOW_MS);
      emit({
        id: 'remote-1',
        channel: 'project:KAN',
        type: 'issue.transitioned',
        payload: { issue_key: 'KAN-1', project_key: 'KAN', to_state_id: 'st-done', to_state_name: 'Done' },
      });
    });
    expect(result.current.activityByKey.get('KAN-1')).toMatchObject({
      tint: 'update',
      pillLabel: 'Moved to Done',
      arrived: true,
    });
  });

  it('activates bulk storm guard for > 8 distinct cards in 250ms, resync_required, and deduplicates shared payload objects', () => {
    const { client, emit } = createMockRealtime();
    const issues: BoardIssue[] = Array.from({ length: 12 }, (_, idx) => ({
      id: `i-${String(idx)}`,
      key: `KAN-${String(idx + 1)}`,
      summary: `Card ${String(idx + 1)}`,
      state_id: 'st-todo',
      board_rank: String(idx).padStart(4, '0'),
    }));

    const { result, rerender } = renderHook(
      ({ projectKey, items }: { projectKey: string; items: BoardIssue[] }) =>
        useBoardRealtimeActivity({
          projectKey,
          issues: items,
          states: mockStates,
          realtimeClient: client,
        }),
      { initialProps: { projectKey: 'KAN', items: issues } },
    );

    // Cross-project event is ignored
    act(() => {
      dispatchIssueUpdated({
        issue_key: 'OTHER-1',
        project_key: 'OTHER',
        topic: 'comment.created',
        payload: { issue_key: 'OTHER-1', project_key: 'OTHER' },
      });
    });
    expect(result.current.activityByKey.size).toBe(0);

    // Same payload reference delivered to both onEvent and kb:issue-updated is processed once
    const sharedPayload = { issue_key: 'KAN-1', project_key: 'KAN' };
    act(() => {
      emit({
        id: 'dup-1',
        channel: 'project:KAN',
        type: 'comment.created',
        payload: sharedPayload,
      });
      dispatchIssueUpdated({
        issue_key: 'KAN-1',
        project_key: 'KAN',
        topic: 'comment.created',
        payload: sharedPayload,
      });
    });
    expect(result.current.activityByKey.get('KAN-1')?.sweepSeq).toBe(1);
    act(() => {
      vi.advanceTimersByTime(SWEEP_DURATION_MS);
    });
    // Must not have queued a trailing sweep seq=2 from duplicate delivery
    expect(result.current.activityByKey.get('KAN-1')?.sweepSeq).toBeNull();

    // Clear TTL before storm test
    act(() => {
      vi.advanceTimersByTime(PILL_TTL_MS);
    });
    expect(result.current.activityByKey.size).toBe(0);

    // Bulk storm (> 8 distinct cards in 250ms): 9th..12th suppressed
    act(() => {
      for (let i = 1; i <= BULK_STORM_THRESHOLD + 4; i++) {
        emit({
          id: `storm-${String(i)}`,
          channel: 'project:KAN',
          type: 'issue.updated',
          payload: { issue_key: `KAN-${String(i)}`, project_key: 'KAN' },
        });
      }
    });
    expect(result.current.activityByKey.size).toBe(BULK_STORM_THRESHOLD);
    expect(result.current.activityByKey.has('KAN-9')).toBe(false);
    expect(result.current.activityByKey.has('KAN-12')).toBe(false);

    // resync_required suppresses sweeps and clears pending queues
    act(() => {
      vi.advanceTimersByTime(300);
      dispatchIssueUpdated({
        resync_required: true,
        topic: 'resync_required',
        payload: {},
      });
      emit({
        id: 'post-resync',
        channel: 'project:KAN',
        type: 'comment.created',
        payload: { issue_key: 'KAN-10', project_key: 'KAN' },
      });
    });
    expect(result.current.activityByKey.has('KAN-10')).toBe(false);

    // Bulk prop state change (> 8 cards at once) suppresses sweeps
    rerender({
      projectKey: 'KAN',
      items: issues.map((it) => ({ ...it, state_id: 'st-done' })),
    });
    expect(result.current.activityByKey.has('KAN-11')).toBe(false);

    // Switching projectKey resets map and clears timers
    rerender({ projectKey: 'PROJ2', items: [] });
    expect(result.current.activityByKey.size).toBe(0);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('covers notifySweepComplete without pendingNote, edge-case payloads, coalesced gate+comment, and local-move diff suppression', () => {
    const { client, emit } = createMockRealtime();
    const initialIssues: BoardIssue[] = [
      { id: 'i1', key: 'KAN-1', summary: 'One', state_id: 'st-todo', board_rank: '01' },
    ];

    const { result, rerender } = renderHook(
      ({ items }: { items: BoardIssue[] }) =>
        useBoardRealtimeActivity({
          projectKey: 'KAN',
          issues: items,
          states: mockStates,
          realtimeClient: client,
        }),
      { initialProps: { items: initialIssues } },
    );

    // Ignored / malformed signals
    act(() => {
      window.dispatchEvent(new Event('kb:issue-updated'));
      dispatchIssueUpdated('bad-detail' as unknown as Partial<IssueUpdatedEventDetail>);
      dispatchIssueUpdated({ topic: 'sticky.created', payload: { issue_key: 'KAN-1', project_key: 'KAN' } });
      emit({ id: 'no-key', channel: 'project:KAN', type: 'issue.updated', payload: { project_key: 'KAN' } });
      result.current.notifyArrivalComplete('KAN-MISSING');
      result.current.notifySweepComplete('KAN-MISSING', 1);
    });
    expect(result.current.activityByKey.size).toBe(0);

    // Standalone sweep unlock via notifySweepComplete when pendingNote is null
    act(() => {
      emit({ id: 'g-upd', channel: 'project:KAN', type: 'gate.updated', payload: { issue_key: 'KAN-1' } });
    });
    expect(result.current.activityByKey.get('KAN-1')?.pillLabel).toBe('Updated');
    act(() => {
      result.current.notifySweepComplete('KAN-1', 1);
    });
    expect(result.current.activityByKey.get('KAN-1')?.sweepSeq).toBeNull();

    // Coalesce gate_pending + comment -> "Gate running (+1)", and move without state name -> "Moved"
    act(() => {
      emit({ id: 's-1', channel: 'project:KAN', type: 'issue.transitioned', payload: { issue_key: 'KAN-1' } });
      emit({ id: 's-2', channel: 'project:KAN', type: 'workflow.gate.pending', payload: { issue_key: 'KAN-1' } });
      emit({ id: 's-3', channel: 'project:KAN', type: 'comment.created', payload: { issue_key: 'KAN-1' } });
      vi.advanceTimersByTime(SWEEP_DURATION_MS);
    });
    expect(result.current.activityByKey.get('KAN-1')?.pillLabel).toBe('Gate running (+1)');

    // Move-only pending note coalesced label ("Moved to Done")
    act(() => {
      emit({
        id: 'm-1',
        channel: 'project:KAN',
        type: 'issue.transitioned',
        payload: { issue_key: 'KAN-1', to_state_id: 'st-done' },
      });
      vi.advanceTimersByTime(SWEEP_DURATION_MS);
    });
    expect(result.current.activityByKey.get('KAN-1')?.pillLabel).toBe('Moved to Done');

    // Local move suppresses newly created card in issues diff within 1500ms
    act(() => {
      result.current.markLocalMove('KAN-LOCAL-NEW');
    });
    rerender({
      items: [
        ...initialIssues,
        { id: 'i-new', key: 'KAN-LOCAL-NEW', summary: 'Local new', state_id: 'st-todo', board_rank: '02' },
      ],
    });
    expect(result.current.activityByKey.has('KAN-LOCAL-NEW')).toBe(false);

    // Lower-severity gate_approved after gate_pending preserves higher-severity warning tint
    act(() => {
      emit({ id: 'lock-start', channel: 'project:KAN', type: 'comment.created', payload: { issue_key: 'KAN-1' } });
      emit({ id: 'g-pend', channel: 'project:KAN', type: 'workflow.gate.pending', payload: { issue_key: 'KAN-1' } });
      emit({ id: 'g-app', channel: 'project:KAN', type: 'workflow.gate.approved', payload: { issue_key: 'KAN-1' } });
      vi.advanceTimersByTime(SWEEP_DURATION_MS);
    });
    expect(result.current.activityByKey.get('KAN-1')?.tint).toBe('gate_pending');

    // Duplicate payload delivered to kb:issue-updated first, then onEvent is deduplicated
    const reverseOrderPayload = { issue_key: 'KAN-1', project_key: 'KAN' };
    act(() => {
      vi.advanceTimersByTime(SWEEP_DURATION_MS + PILL_TTL_MS);
      dispatchIssueUpdated({
        issue_key: 'KAN-1',
        project_key: 'KAN',
        topic: 'comment.created',
        payload: reverseOrderPayload,
      });
      emit({
        id: 'dup-rev',
        channel: 'project:KAN',
        type: 'comment.created',
        payload: reverseOrderPayload,
      });
      vi.advanceTimersByTime(SWEEP_DURATION_MS);
    });
    expect(result.current.activityByKey.get('KAN-1')?.sweepSeq).toBeNull();

    // Jumping system time past TTL without firing timer causes buildVisualSnapshot to omit expired entry
    act(() => {
      emit({ id: 'jump-1', channel: 'project:KAN', type: 'comment.created', payload: { issue_key: 'KAN-1' } });
      vi.setSystemTime(Date.now() + PILL_TTL_MS + 1000);
      emit({ id: 'jump-2', channel: 'project:KAN', type: 'comment.created', payload: { issue_key: 'KAN-LOCAL-NEW' } });
    });
    expect(result.current.activityByKey.has('KAN-1')).toBe(false);
    expect(result.current.activityByKey.has('KAN-LOCAL-NEW')).toBe(true);
  });
});
