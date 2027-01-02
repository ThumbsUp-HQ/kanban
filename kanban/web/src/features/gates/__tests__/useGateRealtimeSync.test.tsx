// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { render, renderHook, act, waitFor, screen } from '@testing-library/react';
import { QueryClient } from '@tanstack/react-query';
import {
  useGateRealtimeSync,
  handleGateEvent,
  cancelGateTransitionApi,
  updateBoardIssueWithGate,
  inferStateGroup,
} from '../useGateRealtimeSync';
import type { WorkflowGateEventPayload } from '../types';
import type { BoardIssue } from '../../board/boardApi';
import type { IssueDetail } from '../../drawer/slots';
import type { ActivityResponse } from '../../activity/activityApi';
import {
  IssuesWorkspaceRoute,
  shouldProcessIssueUpdatedEvent,
} from '../../views/viewRegistry';
import type { IssueItem } from '../../views/viewsApi';
import { qk } from '../../../api/queryKeys';
import * as clientModule from '../../../api/client';

describe('useGateRealtimeSync & handleGateEvent (KB-P5-25)', () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    queryClient = new QueryClient({
      defaultOptions: {
        queries: { retry: false },
      },
    });
  });

  afterEach(() => {
    queryClient.clear();
    vi.restoreAllMocks();
  });

  describe('handleGateEvent', () => {
    it('handles workflow.gate.pending and updates issues and issue caches', () => {
      const initialIssue: BoardIssue = {
        id: 'issue-1',
        key: 'KAN-8',
        summary: 'Sliding-window rate limiter',
        state_id: 'state-in-progress',
        board_rank: '0|hzzzzz:',
      };

      queryClient.setQueryData(qk.issues('KAN', {}), [initialIssue]);

      const initialDetail: IssueDetail = {
        key: 'KAN-8',
        project_key: 'KAN',
        summary: 'Sliding-window rate limiter',
        state: { id: 'state-in-progress', name: 'In Progress', group: 'started' },
      };
      queryClient.setQueryData(qk.issue('KAN-8'), initialDetail);

      const onGatePending = vi.fn();
      const payload: WorkflowGateEventPayload = {
        issue_key: 'KAN-8',
        execution_id: 'exec-1',
        hook_name: 'sec-review',
        agent_slug: 'security-agent',
        harness_label: 'cli: agy -p',
        from_state: 'In Progress',
        from_state_id: 'state-in-progress',
        to_state: 'In Review',
        to_state_id: 'state-in-review',
        started_at: '2026-11-14T00:00:00Z',
      };

      handleGateEvent('workflow.gate.pending', payload, queryClient, {
        projectKey: 'KAN',
        onGatePending,
      });

      expect(onGatePending).toHaveBeenCalledWith(payload);

      // Verify board issue cache
      const boardIssues = queryClient.getQueryData<BoardIssue[]>(qk.issues('KAN', {}));
      expect(boardIssues?.[0]?.gate_status).toBe('pending');
      expect(boardIssues?.[0]?.state_id).toBe('state-in-review');
      expect(boardIssues?.[0]?.pending_gate?.execution_id).toBe('exec-1');

      // Verify issue detail cache
      const detail = queryClient.getQueryData<IssueDetail>(qk.issue('KAN-8'));
      expect(detail?.pending_gate?.hook_name).toBe('sec-review');
      expect(detail?.state?.name).toBe('In Review');
    });

    it('handles workflow.gate.approved and updates activity cache with verdict hash', () => {
      const pendingIssue: BoardIssue = {
        id: 'issue-1',
        key: 'KAN-8',
        summary: 'Task',
        state_id: 'state-in-review',
        board_rank: '0|hzzzzz:',
        gate_status: 'pending',
        pending_gate: {
          execution_id: 'exec-1',
          hook_name: 'sec-review',
          agent_slug: 'sec',
          harness_label: 'cli: agy -p',
          started_at: '2026-11-14T00:00:00Z',
        },
      };

      queryClient.setQueryData(qk.issues('KAN', {}), { items: [pendingIssue] });

      const initialDetail: IssueDetail = {
        key: 'KAN-8',
        project_key: 'KAN',
        summary: 'Sliding-window rate limiter',
        state: { id: 'state-in-review', name: 'In Review', group: 'started' },
        pending_gate: {
          execution_id: 'exec-1',
          hook_name: 'sec-review',
          agent_slug: 'sec',
          harness_label: 'cli: agy -p',
          started_at: '2026-11-14T00:00:00Z',
        },
      };
      queryClient.setQueryData(qk.issue('KAN-8'), initialDetail);

      const initialActivity: ActivityResponse = {
        items: [],
        counts: { all: 0, comments: 0, history: 0, gates: 0 },
        next_cursor: null,
      };
      queryClient.setQueryData(qk.activity('KAN-8', 'gates'), initialActivity);

      const onGateApproved = vi.fn();
      const payload: WorkflowGateEventPayload = {
        issue_key: 'KAN-8',
        execution_id: 'exec-1',
        hook_name: 'sec-review',
        to_state: 'Done',
        to_state_id: 'state-done',
        latency_ms: 1420,
        verdict_sha256: '9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08',
      };

      handleGateEvent('workflow.gate.approved', payload, queryClient, {
        projectKey: 'KAN',
        onGateApproved,
      });

      expect(onGateApproved).toHaveBeenCalledWith(payload);

      // Board issue committed to Done
      const cached = queryClient.getQueryData<{ items: BoardIssue[] }>(qk.issues('KAN', {}));
      expect(cached?.items[0]?.gate_status).toBe('approved');
      expect(cached?.items[0]?.state_id).toBe('state-done');
      expect(cached?.items[0]?.pending_gate).toBeNull();
      expect(cached?.items[0]?.latest_gate_verdict?.verdict_sha256).toBe(
        '9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08',
      );

      // Issue detail cache updated
      const detail = queryClient.getQueryData<IssueDetail>(qk.issue('KAN-8'));
      expect(detail?.pending_gate).toBeNull();
      expect(detail?.latest_gate_verdict?.decision).toBe('approve');
      expect(detail?.state?.name).toBe('Done');

      // Activity cache contains GATE_APPROVED record
      const activity = queryClient.getQueryData<ActivityResponse>(qk.activity('KAN-8', 'gates'));
      expect(activity?.counts.gates).toBe(1);
      expect(activity?.items.length).toBe(1);
      expect(activity?.items[0]?.event_type).toBe('GATE_APPROVED');

      // Boundary: duplicate event is idempotent
      handleGateEvent('workflow.gate.approved', payload, queryClient, { projectKey: 'KAN' });
      const activityAfterDup = queryClient.getQueryData<ActivityResponse>(
        qk.activity('KAN-8', 'gates'),
      );
      expect(activityAfterDup?.items.length).toBe(1);

      // KAN-921: optimistic gate activity appends/sorts ASC instead of prepending
      const existingOlder: ActivityResponse = {
        items: [
          {
            id: 'act-older',
            chain_seq: 10,
            category: 'AGENT_GATE',
            event_type: 'GATE_PENDING',
            actor: { type: 'USER', display_name: 'Alice' },
            created_at: '2026-11-14T00:00:00Z',
          },
        ],
        counts: { all: 1, comments: 0, history: 0, gates: 1 },
        next_cursor: null,
      };
      queryClient.setQueryData(qk.activity('KAN-8', 'all'), existingOlder);
      handleGateEvent(
        'workflow.gate.approved',
        {
          ...payload,
          execution_id: 'exec-asc-2',
          verdict_sha256: 'deadbeef921',
          completed_at: '2026-11-14T00:05:00Z',
        },
        queryClient,
        { projectKey: 'KAN' },
      );
      const allAfterAppend = queryClient.getQueryData<ActivityResponse>(qk.activity('KAN-8', 'all'));
      expect(allAfterAppend?.items.map((it) => it.event_type)).toEqual([
        'GATE_PENDING',
        'GATE_APPROVED',
      ]);
    });

    it('handles workflow.gate.rejected, reverts state, and announces polite veto', () => {
      const pendingIssue: BoardIssue = {
        id: 'issue-1',
        key: 'KAN-8',
        summary: 'Task',
        state_id: 'state-in-review',
        board_rank: '0|hzzzzz:',
        gate_status: 'pending',
      };

      queryClient.setQueryData(qk.issues('KAN', {}), [pendingIssue]);

      const initialDetail: IssueDetail = {
        key: 'KAN-8',
        project_key: 'KAN',
        summary: 'Task',
        state: { id: 'state-in-review', name: 'In Review', group: 'started' },
        pending_gate: {
          execution_id: 'exec-1',
          hook_name: 'forensic-code-check',
          agent_slug: 'reality-checker',
          harness_label: 'cli: agy -p',
          started_at: '2026-11-14T00:00:00Z',
        },
      };
      queryClient.setQueryData(qk.issue('KAN-8'), initialDetail);

      const onGateVetoed = vi.fn();
      const payload: WorkflowGateEventPayload = {
        issue_key: 'KAN-8',
        execution_id: 'exec-1',
        hook_name: 'forensic-code-check',
        agent_slug: 'reality-checker',
        from_state: 'In Progress',
        from_state_id: 'state-in-progress',
        to_state: 'In Review',
        to_state_id: 'state-in-review',
        reason_preview: 'Verification proof rejected: missing test results.',
        audit_comment_id: 'comment-123',
      };

      handleGateEvent('workflow.gate.rejected', payload, queryClient, {
        projectKey: 'KAN',
        onGateVetoed,
      });

      expect(onGateVetoed).toHaveBeenCalledWith(payload);

      const boardIssues = queryClient.getQueryData<BoardIssue[]>(qk.issues('KAN', {}));
      expect(boardIssues?.[0]?.gate_status).toBe('rejected');
      expect(boardIssues?.[0]?.state_id).toBe('state-in-progress');
      expect(boardIssues?.[0]?.latest_gate_verdict?.reason_preview).toBe(
        'Verification proof rejected: missing test results.',
      );

      const detail = queryClient.getQueryData<IssueDetail>(qk.issue('KAN-8'));
      expect(detail?.pending_gate).toBeNull();
      expect(detail?.latest_gate_verdict?.decision).toBe('reject');
      expect(detail?.state?.name).toBe('In Progress');
    });

    it('handles issue.transition_rejected event and snaps back state cleanly', () => {
      const pendingIssue: BoardIssue = {
        id: 'issue-1',
        key: 'KAN-8',
        summary: 'Task',
        state_id: 'state-in-review',
        board_rank: '0|hzzzzz:',
        gate_status: 'pending',
      };
      queryClient.setQueryData(qk.issues('KAN', {}), [pendingIssue]);

      const initialDetail: IssueDetail = {
        key: 'KAN-8',
        project_key: 'KAN',
        summary: 'Task',
        state: { id: 'state-in-review', name: 'In Review', group: 'started' },
        pending_gate: {
          execution_id: 'exec-trans-1',
          hook_name: 'forensic-code-check',
          agent_slug: 'reality-checker',
          harness_label: 'cli: agy -p',
          started_at: '2026-11-14T00:00:00Z',
        },
      };
      queryClient.setQueryData(qk.issue('KAN-8'), initialDetail);

      const onGateVetoed = vi.fn();
      const payload: WorkflowGateEventPayload = {
        issue_key: 'KAN-8',
        execution_id: 'exec-trans-1',
        hook_name: 'forensic-code-check',
        agent_slug: 'reality-checker',
        from_state: 'In Progress',
        from_state_id: 'state-in-progress',
        to_state: 'In Review',
        to_state_id: 'state-in-review',
        reason_preview: 'Transition rejected: gate vetoed.',
      };

      handleGateEvent('issue.transition_rejected', payload, queryClient, {
        projectKey: 'KAN',
        onGateVetoed,
      });

      expect(onGateVetoed).toHaveBeenCalledWith(payload);

      const boardIssues = queryClient.getQueryData<BoardIssue[]>(qk.issues('KAN', {}));
      expect(boardIssues?.[0]?.gate_status).toBe('rejected');
      expect(boardIssues?.[0]?.state_id).toBe('state-in-progress');

      const detail = queryClient.getQueryData<IssueDetail>(qk.issue('KAN-8'));
      expect(detail?.pending_gate).toBeNull();
      expect(detail?.latest_gate_verdict?.decision).toBe('reject');
      expect(detail?.state?.name).toBe('In Progress');
    });

    it('handles workflow.gate.timed_out, resets state, and updates caches', () => {
      const pendingIssue: BoardIssue = {
        id: 'issue-1',
        key: 'KAN-8',
        summary: 'Task',
        state_id: 'state-in-review',
        board_rank: '0|hzzzzz:',
        gate_status: 'pending',
      };
      queryClient.setQueryData(qk.issues('KAN', {}), [pendingIssue]);

      const initialDetail: IssueDetail = {
        key: 'KAN-8',
        project_key: 'KAN',
        summary: 'Task',
        state: { id: 'state-in-review', name: 'In Review', group: 'started' },
        pending_gate: {
          execution_id: 'exec-1',
          hook_name: 'forensic-code-check',
          agent_slug: 'reality-checker',
          harness_label: 'cli: agy -p',
          started_at: '2026-11-14T00:00:00Z',
        },
      };
      queryClient.setQueryData(qk.issue('KAN-8'), initialDetail);

      const onGateVetoed = vi.fn();
      const payload: WorkflowGateEventPayload = {
        issue_key: 'KAN-8',
        execution_id: 'exec-1',
        hook_name: 'forensic-code-check',
        reason_preview: 'Timeout waiting for agent verdict (30000ms exceeded).',
      };

      handleGateEvent('workflow.gate.timed_out', payload, queryClient, {
        projectKey: 'KAN',
        onGateVetoed,
      });

      expect(onGateVetoed).toHaveBeenCalledWith(payload);

      const boardIssues = queryClient.getQueryData<BoardIssue[]>(qk.issues('KAN', {}));
      expect(boardIssues?.[0]?.gate_status).toBe('rejected');
      expect(boardIssues?.[0]?.pending_gate).toBeNull();

      const detail = queryClient.getQueryData<IssueDetail>(qk.issue('KAN-8'));
      expect(detail?.pending_gate).toBeNull();
      expect(detail?.latest_gate_verdict?.decision).toBe('reject');
    });

    it('handles workflow.gate.cancelled with STALE_SNAPSHOT and shows toast', () => {
      const pendingIssue: BoardIssue = {
        id: 'issue-1',
        key: 'KAN-8',
        summary: 'Task',
        state_id: 'state-in-review',
        board_rank: '0|hzzzzz:',
        gate_status: 'pending',
      };
      queryClient.setQueryData(qk.issues('KAN', {}), [pendingIssue]);

      const initialDetail: IssueDetail = {
        key: 'KAN-8',
        project_key: 'KAN',
        summary: 'Task',
        state: { id: 'state-in-review', name: 'In Review', group: 'started' },
        pending_gate: {
          execution_id: 'exec-1',
          hook_name: 'engine',
          agent_slug: 'engine',
          harness_label: 'cli: agy -p',
          started_at: '2026-11-14T00:00:00Z',
        },
      };
      queryClient.setQueryData(qk.issue('KAN-8'), initialDetail);

      const onToast = vi.fn();
      const onGateCancelled = vi.fn();

      const payload: WorkflowGateEventPayload = {
        issue_key: 'KAN-8',
        execution_id: 'exec-1',
        hook_name: 'engine',
        from_state: 'In Progress',
        from_state_id: 'state-in-progress',
        reason: 'STALE_SNAPSHOT',
      };

      handleGateEvent('workflow.gate.cancelled', payload, queryClient, {
        projectKey: 'KAN',
        onToast,
        onGateCancelled,
      });

      expect(onToast).toHaveBeenCalledWith(
        'Transition cancelled (ticket changed while gate was running)',
      );
      expect(onGateCancelled).toHaveBeenCalledWith(payload);

      const boardIssues = queryClient.getQueryData<BoardIssue[]>(qk.issues('KAN', {}));
      expect(boardIssues?.[0]?.gate_status).toBeNull();
      expect(boardIssues?.[0]?.state_id).toBe('state-in-progress');

      const detail = queryClient.getQueryData<IssueDetail>(qk.issue('KAN-8'));
      expect(detail?.pending_gate).toBeNull();
      expect(detail?.state?.name).toBe('In Progress');
    });

    it('handles workflow.gate.cancelled with USER_OVERRIDE reason (not stale snapshot)', () => {
      const onToast = vi.fn();
      const onGateCancelled = vi.fn();

      const payload: WorkflowGateEventPayload = {
        issue_key: 'KAN-8',
        execution_id: 'exec-user-override',
        hook_name: 'engine',
        reason: 'USER_OVERRIDE',
      };

      handleGateEvent('workflow.gate.cancelled', payload, queryClient, {
        onToast,
        onGateCancelled,
      });

      expect(onToast).not.toHaveBeenCalled();
      expect(onGateCancelled).toHaveBeenCalledWith(payload);
    });

    it('returns early when payload has no issue_key', () => {
      // @ts-expect-error missing issue_key
      const payload: WorkflowGateEventPayload = {
        execution_id: 'exec-no-key',
        hook_name: 'engine',
      };
      // Should not throw
      expect(() => {
        handleGateEvent('workflow.gate.pending', payload, queryClient);
      }).not.toThrow();
    });

    it('handles unknown gate events and unrecognized query cache shapes gracefully', () => {
      const issueItem: BoardIssue = {
        id: 'issue-1',
        key: 'KAN-8',
        summary: 'Sliding-window rate limiter',
        state_id: 'state-in-progress',
        board_rank: '0|hzzzzz:',
      };
      queryClient.setQueryData(qk.issues('KAN', {}), [issueItem]);
      queryClient.setQueryData(qk.issues('KAN-OTHER', {}), [issueItem]);
      queryClient.setQueryData(qk.issue('KAN-8'), {
        key: 'KAN-8',
        state: { id: 'state-1', name: 'Original', group: 'started' },
      });

      const payload: WorkflowGateEventPayload = {
        issue_key: 'KAN-8',
        execution_id: 'exec-unk',
        hook_name: 'unknown',
      };

      // With projectKey filter
      handleGateEvent('workflow.gate.unrecognized', payload, queryClient, { projectKey: 'KAN' });
      // Without projectKey filter
      handleGateEvent('workflow.gate.unrecognized', payload, queryClient);

      const cache = queryClient.getQueryData<BoardIssue[]>(qk.issues('KAN', {}));
      expect(cache?.[0]?.state_id).toBe('state-in-progress');
    });

    it('covers optional state and timestamp branches when updating issue details', () => {
      const initialDetail: IssueDetail = {
        key: 'KAN-8',
        project_key: 'KAN',
        summary: 'Task',
        state: { id: 's-original', name: 'Original', group: 'started' },
      };
      const boardIssue: BoardIssue = {
        id: 'issue-1',
        key: 'KAN-8',
        summary: 'Task',
        state_id: 's-original',
        board_rank: '0|hzzzzz:',
      };
      queryClient.setQueryData(qk.issues('KAN', {}), [boardIssue]);
      queryClient.setQueryData(qk.issue('KAN-8'), initialDetail);

      // 1. Pending without to_state
      handleGateEvent(
        'workflow.gate.pending',
        {
          issue_key: 'KAN-8',
          execution_id: 'exec-1',
          hook_name: 'hook',
        },
        queryClient,
      );
      let detail = queryClient.getQueryData<IssueDetail>(qk.issue('KAN-8'));
      expect(detail?.state?.name).toBe('Original');

      // 2. Approved without to_state or to_state_id, with completed_at
      handleGateEvent(
        'workflow.gate.approved',
        {
          issue_key: 'KAN-8',
          execution_id: 'exec-1',
          hook_name: 'hook',
          completed_at: '2026-11-14T01:00:00Z',
        },
        queryClient,
      );
      detail = queryClient.getQueryData<IssueDetail>(qk.issue('KAN-8'));
      expect(detail?.state?.name).toBe('Original');

      // 3. Rejected without from_state or from_state_id, with completed_at
      handleGateEvent(
        'workflow.gate.rejected',
        {
          issue_key: 'KAN-8',
          execution_id: 'exec-1',
          hook_name: 'hook',
          completed_at: '2026-11-14T01:00:00Z',
        },
        queryClient,
      );
      detail = queryClient.getQueryData<IssueDetail>(qk.issue('KAN-8'));
      expect(detail?.state?.name).toBe('Original');

      // 4. Cancelled without from_state or from_state_id
      handleGateEvent(
        'workflow.gate.cancelled',
        {
          issue_key: 'KAN-8',
          execution_id: 'exec-1',
          hook_name: 'hook',
        },
        queryClient,
      );
      detail = queryClient.getQueryData<IssueDetail>(qk.issue('KAN-8'));
      expect(detail?.state?.name).toBe('Original');
    });
  });

  describe('useGateRealtimeSync Hook', () => {
    it('subscribes to realtime events and ignores non-gate events', () => {
      let listener: ((evt: { type: string; payload: unknown; id: string }) => void) | null = null;
      const fakeClient = {
        onEvent: vi.fn((cb: (evt: { type: string; payload: unknown; id: string }) => void) => {
          listener = cb;
          return () => {
            listener = null;
          };
        }),
      };

      const onGatePending = vi.fn();
      renderHook(() => {
        useGateRealtimeSync({
          // @ts-expect-error Mock client interface
          client: fakeClient,
          queryClient,
          projectKey: 'KAN',
          onGatePending,
        });
      });

      expect(fakeClient.onEvent).toHaveBeenCalled();

      // Non-gate event ignored
      act(() => {
        listener?.({ id: 'evt-0', type: 'issue.updated', payload: { key: 'KAN-8' } });
      });
      expect(onGatePending).not.toHaveBeenCalled();

      // Gate event processed
      act(() => {
        listener?.({
          id: 'evt-1',
          type: 'workflow.gate.pending',
          payload: {
            issue_key: 'KAN-8',
            execution_id: 'exec-1',
            hook_name: 'sec',
          },
        });
      });
      expect(onGatePending).toHaveBeenCalledTimes(1);

      // Duplicate event with same dedupeKey is ignored
      act(() => {
        listener?.({
          id: 'evt-1',
          type: 'workflow.gate.pending',
          payload: {
            issue_key: 'KAN-8',
            execution_id: 'exec-1',
            hook_name: 'sec',
          },
        });
      });
      expect(onGatePending).toHaveBeenCalledTimes(1);

      // Over 1000 events clears deduplication cache safely
      for (let i = 0; i <= 1005; i++) {
        act(() => {
          listener?.({
            id: `evt-bulk-${String(i)}`,
            type: 'workflow.gate.pending',
            payload: {
              issue_key: 'KAN-8',
              execution_id: `exec-bulk-${String(i)}`,
              hook_name: 'sec',
            },
          });
        });
      }
      expect(onGatePending).toHaveBeenCalledTimes(1007);
    });

    it('dispatches all gate callbacks (approved, vetoed, cancelled) from realtime events', () => {
      let listener: ((evt: { type: string; payload: unknown; id: string }) => void) | null = null;
      const fakeClient = {
        onEvent: vi.fn((cb: (evt: { type: string; payload: unknown; id: string }) => void) => {
          listener = cb;
          return () => {
            listener = null;
          };
        }),
      };

      const onGateApproved = vi.fn();
      const onGateVetoed = vi.fn();
      const onGateCancelled = vi.fn();
      const onToast = vi.fn();

      renderHook(() => {
        useGateRealtimeSync({
          // @ts-expect-error Mock client interface
          client: fakeClient,
          queryClient,
          projectKey: 'KAN',
          onGateApproved,
          onGateVetoed,
          onGateCancelled,
          onToast,
        });
      });

      act(() => {
        listener?.({
          id: 'evt-approved-1',
          type: 'workflow.gate.approved',
          payload: {
            issue_key: 'KAN-8',
            execution_id: 'exec-app-1',
            hook_name: 'test-hook',
          },
        });
      });
      expect(onGateApproved).toHaveBeenCalled();

      act(() => {
        listener?.({
          id: 'evt-vetoed-1',
          type: 'workflow.gate.rejected',
          payload: {
            issue_key: 'KAN-8',
            execution_id: 'exec-vet-1',
            hook_name: 'test-hook',
            reason_preview: 'vetoed',
          },
        });
      });
      expect(onGateVetoed).toHaveBeenCalled();

      act(() => {
        listener?.({
          id: 'evt-cancelled-1',
          type: 'workflow.gate.cancelled',
          payload: {
            issue_key: 'KAN-8',
            execution_id: 'exec-can-1',
            hook_name: 'test-hook',
            reason: 'STALE_SNAPSHOT',
          },
        });
      });
      expect(onGateCancelled).toHaveBeenCalled();
      expect(onToast).toHaveBeenCalledWith(
        'Transition cancelled (ticket changed while gate was running)',
      );
    });

    it('returns early when client is undefined', () => {
      const { result } = renderHook(() => {
        useGateRealtimeSync({
          client: undefined,
          queryClient,
        });
      });
      expect(result.current).toBeUndefined();
    });
  });

  describe('cancelGateTransitionApi', () => {
    it('calls DELETE /api/v1/transitions/{execution_id}', async () => {
      const apiFetchSpy = vi.spyOn(clientModule, 'apiFetch').mockResolvedValue({});
      await cancelGateTransitionApi('exec-abc');

      expect(apiFetchSpy).toHaveBeenCalledWith(
        'DELETE',
        '/api/v1/transitions/{execution_id}',
        expect.objectContaining({
          params: { execution_id: 'exec-abc' },
        }),
      );
    });
  });

  describe('KAN-919 resolveSyncedState real workflow group resolution', () => {
    it('preserves completed group for Done even when cachedStates is absent', () => {
      const issue: BoardIssue = {
        id: 'issue-done-1',
        key: 'KAN-42',
        summary: 'Ship realtime fix',
        state_id: 'state-in-review',
        state: { id: 'state-in-review', name: 'In Review', group: 'started', color_hex: null },
        board_rank: '0|hzzzzz:',
      };

      const updated = updateBoardIssueWithGate(issue, 'workflow.gate.approved', {
        issue_key: 'KAN-42',
        execution_id: 'exec-done',
        hook_name: 'rc-gate',
        to_state: 'Done',
        to_state_id: 'state-done',
      });
      expect(updated.state?.id).toBe('state-done');
      expect(updated.state?.name).toBe('Done');
      expect(updated.state?.group).toBe('completed');

      expect(inferStateGroup('')).toBe('started');
      expect(inferStateGroup('UnrecognizedCustomState', 'backlog')).toBe('backlog');
      expect(inferStateGroup('Cancelled')).toBe('cancelled');
      expect(inferStateGroup('Backlog')).toBe('backlog');
      expect(inferStateGroup('To Do')).toBe('unstarted');

      // Name-fallback match in cachedStates + no-state IssueDetail + no-hyphen issue_key
      const namedStates = [{ id: 'st-x', name: 'Shipped', group: 'completed' }];
      const boardIssue: BoardIssue = {
        id: 'i-named',
        key: 'NOHYPHEN',
        summary: 'Named match',
        state_id: 'st-old',
        board_rank: '0|hzzzzz:',
      };
      const matchedByName = updateBoardIssueWithGate(
        boardIssue,
        'workflow.gate.approved',
        {
          issue_key: 'NOHYPHEN',
          execution_id: 'exec-named',
          hook_name: 'gate',
          to_state: 'Shipped',
          to_state_id: 'st-different-id',
        },
        namedStates,
      );
      expect(matchedByName.state?.id).toBe('st-x');
      expect(matchedByName.state?.group).toBe('completed');

      queryClient.setQueryData<IssueDetail>(qk.issue('NOHYPHEN'), {
        key: 'NOHYPHEN',
        project_key: 'KAN',
        summary: 'No initial state',
      });
      handleGateEvent(
        'workflow.gate.pending',
        {
          issue_key: 'NOHYPHEN',
          execution_id: 'exec-no-state',
          hook_name: 'gate',
          to_state: 'In Review',
          to_state_id: 'st-rev',
        },
        queryClient,
      );
      expect(queryClient.getQueryData<IssueDetail>(qk.issue('NOHYPHEN'))?.state?.group).toBe('started');

      // Absent cachedStates + sameState preserves existing group, name, and color_hex
      const sameStateIssue: BoardIssue = {
        id: 'i-same',
        key: 'KAN-43',
        summary: 'Same state update',
        state_id: 'state-custom',
        state: {
          id: 'state-custom',
          name: 'Custom Review',
          group: 'started',
          color_hex: '#123456',
        },
        board_rank: '0|hzzzzz:',
      };
      const sameStateUpdated = updateBoardIssueWithGate(sameStateIssue, 'workflow.gate.approved', {
        issue_key: 'KAN-43',
        execution_id: 'exec-same',
        hook_name: 'rc-gate',
        to_state_id: 'state-custom',
      });
      expect(sameStateUpdated.state).toEqual({
        id: 'state-custom',
        name: 'Custom Review',
        group: 'started',
        color_hex: '#123456',
      });

      // Absent cachedStates + no issue.state + no fallbackName yields undefined state
      const noStateIssue: BoardIssue = {
        id: 'i-none',
        key: 'KAN-44',
        summary: 'No state or fallback name',
        state_id: 'state-unknown',
        board_rank: '0|hzzzzz:',
      };
      const noStateUpdated = updateBoardIssueWithGate(noStateIssue, 'workflow.gate.approved', {
        issue_key: 'KAN-44',
        execution_id: 'exec-none',
        hook_name: 'rc-gate',
        to_state_id: 'state-unknown',
      });
      expect(noStateUpdated.state).toBeUndefined();
    });

    it('resolves exact state group from cached project states on Backlog -> Todo approval and IssueDetail', () => {
      const states = [
        { id: 'st-backlog', name: 'Backlog', group: 'backlog', color_hex: '#888888' },
        { id: 'st-todo', name: 'Ready For Dev', group: 'unstarted', color_hex: '#3b82f6' },
        { id: 'st-cancel', name: 'Archived', group: 'cancelled', color_hex: '#ef4444' },
      ];
      queryClient.setQueryData(['states', 'KAN'], states);
      queryClient.setQueryData(qk.issues('KAN', {}), [
        {
          id: 'i-99',
          key: 'KAN-99',
          summary: 'Triage item',
          state_id: 'st-backlog',
          state: { id: 'st-backlog', name: 'Backlog', group: 'backlog' },
          board_rank: '0|hzzzzz:',
        },
      ]);
      queryClient.setQueryData<IssueDetail>(qk.issue('KAN-99'), {
        key: 'KAN-99',
        project_key: 'KAN',
        summary: 'Triage item',
        state: { id: 'st-backlog', name: 'Backlog', group: 'backlog' },
      });

      handleGateEvent(
        'workflow.gate.approved',
        {
          issue_key: 'KAN-99',
          execution_id: 'exec-triage',
          hook_name: 'triage-gate',
          from_state: 'Backlog',
          from_state_id: 'st-backlog',
          to_state: 'Ready For Dev',
          to_state_id: 'st-todo',
        },
        queryClient,
        { projectKey: 'KAN' },
      );

      const boardAfter = queryClient.getQueryData<BoardIssue[]>(qk.issues('KAN', {}));
      expect(boardAfter?.[0]?.state?.group).toBe('unstarted');
      expect(boardAfter?.[0]?.state?.name).toBe('Ready For Dev');

      const detailAfter = queryClient.getQueryData<IssueDetail>(qk.issue('KAN-99'));
      expect(detailAfter?.state?.group).toBe('unstarted');
      expect(detailAfter?.state?.name).toBe('Ready For Dev');

      // Fallback via qk.project(projectKey).states when ['states', projectKey] is absent
      queryClient.removeQueries({ queryKey: ['states', 'KAN'] });
      queryClient.setQueryData(qk.project('KAN'), { states });
      handleGateEvent(
        'workflow.gate.rejected',
        {
          issue_key: 'KAN-99',
          execution_id: 'exec-triage-2',
          hook_name: 'triage-gate',
          from_state: 'Archived',
          from_state_id: 'st-cancel',
        },
        queryClient,
        { projectKey: 'KAN' },
      );
      const boardRejected = queryClient.getQueryData<BoardIssue[]>(qk.issues('KAN', {}));
      expect(boardRejected?.[0]?.state?.group).toBe('cancelled');
    });
  });

  describe('KAN-919 IssuesWorkspaceRoute lock-and-trailing-refresh, immediate move, and project filter', () => {
    const originalFetch = globalThis.fetch;

    afterEach(() => {
      globalThis.fetch = originalFetch;
    });

    it('filters cross-project kb:issue-updated events while allowing resync_required', () => {
      expect(
        shouldProcessIssueUpdatedEvent(
          new CustomEvent('kb:issue-updated', {
            detail: { issue_key: 'OTHER-1', project_key: 'OTHER', topic: 'issue.updated' },
          }),
          'KAN',
        ),
      ).toBe(false);

      expect(
        shouldProcessIssueUpdatedEvent(
          new CustomEvent('kb:issue-updated', {
            detail: { issue_key: 'KAN-1', project_key: 'KAN', topic: 'comment.created' },
          }),
          'KAN',
        ),
      ).toBe(true);

      expect(
        shouldProcessIssueUpdatedEvent(
          new CustomEvent('kb:issue-updated', {
            detail: { resync_required: true, topic: 'resync_required' },
          }),
          'KAN',
        ),
      ).toBe(true);
    });

    it('never aborts in-flight fetch on 9-event burst, fires exactly 1 trailing refresh, moves card immediately, and ignores cross-project events', async () => {
      window.history.pushState({}, '', '/projects/KAN/issues?layout=board');
      const statesPayload = [
        { id: 's-backlog', name: 'Backlog', group: 'backlog', sort_order: 10 },
        { id: 's-done', name: 'Done', group: 'completed', sort_order: 20 },
      ];
      let releaseMidRefreshFetch: (() => void) | null = null;
      let issuesFetchCount = 0;
      const observedSignals: AbortSignal[] = [];

      const initialServerItems = [
        {
          id: 'iss-1',
          key: 'KAN-1',
          summary: 'Lock and trailing refresh test card',
          state: { id: 's-backlog', name: 'Backlog', group: 'backlog' },
          priority: { slug: 'medium', label: 'Medium' },
        },
      ];
      const updatedServerItems = [
        {
          id: 'iss-1',
          key: 'KAN-1',
          summary: 'Lock and trailing refresh test card',
          state: { id: 's-done', name: 'Done', group: 'completed' },
          priority: { slug: 'medium', label: 'Medium' },
        },
      ];

      globalThis.fetch = vi.fn().mockImplementation(
        (input: string | URL | Request, init?: RequestInit) => {
          const url =
            typeof input === 'string'
              ? input
              : input instanceof URL
                ? input.toString()
                : input.url;
          if (url.endsWith('/states')) {
            return Promise.resolve({
              ok: true,
              json: () => Promise.resolve({ items: statesPayload }),
            });
          }
          if (!url.includes('/issues')) {
            return Promise.resolve({
              ok: true,
              json: () => Promise.resolve({ items: [], states: statesPayload }),
            });
          }
          issuesFetchCount += 1;
          if (init?.signal) {
            observedSignals.push(init.signal);
          }
          if (issuesFetchCount === 2) {
            return new Promise((resolve) => {
              releaseMidRefreshFetch = () => {
                resolve({
                  ok: true,
                  json: () =>
                    Promise.resolve({
                      items: initialServerItems,
                      next_cursor: null,
                      total: 1,
                    }),
                });
              };
            });
          }
          return Promise.resolve({
            ok: true,
            json: () =>
              Promise.resolve({
                items: issuesFetchCount >= 3 ? updatedServerItems : initialServerItems,
                next_cursor: null,
                total: 1,
              }),
          });
        },
      );

      render(
        <IssuesWorkspaceRoute
          projectKey="KAN"
          initialLayout="board"
          queryClient={queryClient}
        />,
      );

      // Wait for initial board load to settle in Backlog
      await waitFor(() => {
        expect(issuesFetchCount).toBe(1);
        expect(screen.getByLabelText('Backlog lane, 1 issues')).toBeDefined();
      });

      // Start an in-flight refresh (#2) that returns stale Backlog
      act(() => {
        window.dispatchEvent(
          new CustomEvent('kb:issue-updated', {
            detail: {
              issue_key: 'KAN-1',
              project_key: 'KAN',
              topic: 'issue.updated',
            },
          }),
        );
      });

      await waitFor(() => {
        expect(issuesFetchCount).toBe(2);
        expect(releaseMidRefreshFetch).not.toBeNull();
      });

      // Cross-project event during in-flight fetch must be ignored (does not schedule trailing refresh)
      act(() => {
        window.dispatchEvent(
          new CustomEvent('kb:issue-updated', {
            detail: {
              issue_key: 'OTHER-9',
              project_key: 'OTHER',
              topic: 'issue.transitioned',
              to_state_id: 's-done',
              to_state_name: 'Done',
            },
          }),
        );
      });

      // 9-event burst mid-refresh (including immediate state transition on KAN-1)
      act(() => {
        for (let i = 0; i < 8; i += 1) {
          window.dispatchEvent(
            new CustomEvent('kb:issue-updated', {
              detail: {
                issue_key: 'KAN-1',
                project_key: 'KAN',
                topic: i % 2 === 0 ? 'comment.created' : 'link.created',
                activity_event_type: i % 2 === 0 ? 'COMMENT_CREATED' : 'LINK_CREATED',
                actor_label: '@maya',
              },
            }),
          );
        }
        window.dispatchEvent(
          new CustomEvent('kb:issue-updated', {
            detail: {
              issue_key: 'KAN-1',
              project_key: 'KAN',
              topic: 'issue.transitioned',
              activity_event_type: 'ISSUE_STATE_CHANGED',
              to_state_id: 's-done',
              to_state_name: 'Done',
              actor_label: '@maya',
            },
          }),
        );
      });

      // Zero abort-thrashing during the 9-event burst, and immediate local state move
      expect(observedSignals.every((s) => !s.aborted)).toBe(true);
      expect(issuesFetchCount).toBe(2);
      const immediateState = queryClient.getQueryData<IssueItem[]>(qk.issues('KAN', {}));
      expect(immediateState?.[0]?.state.id).toBe('s-done');
      expect(immediateState?.[0]?.state.group).toBe('completed');
      await waitFor(() => {
        expect(screen.getByLabelText('Done lane, 1 issues')).toBeDefined();
        expect(screen.getByLabelText('Backlog lane, 0 issues')).toBeDefined();
      });

      // Complete the in-flight refresh (#2, returning stale Backlog)
      await act(async () => {
        releaseMidRefreshFetch?.();
        await Promise.resolve();
      });

      // Pending patch prevents ping-pong back to Backlog, and exactly 1 trailing refresh (#3) executes
      await waitFor(() => {
        expect(issuesFetchCount).toBe(3);
      });
      expect(observedSignals.every((s) => !s.aborted)).toBe(true);

      const cachedAfter = queryClient.getQueryData<IssueItem[]>(qk.issues('KAN', {}));
      expect(cachedAfter?.[0]?.state.id).toBe('s-done');
      expect(cachedAfter?.[0]?.state.group).toBe('completed');
      expect(screen.getByLabelText('Done lane, 1 issues')).toBeDefined();
    });

    it('ignores foreign project_key events and triggers zero refetches of the DEGEN board', async () => {
      window.history.pushState({}, '', '/projects/DEGEN/issues?layout=board');
      const statesPayload = [
        { id: 's-backlog', name: 'Backlog', group: 'backlog', sort_order: 10 },
        { id: 's-done', name: 'Done', group: 'completed', sort_order: 20 },
      ];
      let issuesFetchCount = 0;
      const degenItems = [
        {
          id: 'iss-degen-1',
          key: 'DEGEN-1',
          summary: 'DEGEN isolation guard card',
          state: { id: 's-backlog', name: 'Backlog', group: 'backlog' },
          priority: { slug: 'medium', label: 'Medium' },
        },
      ];

      globalThis.fetch = vi.fn().mockImplementation((input: string | URL | Request) => {
        const url =
          typeof input === 'string'
            ? input
            : input instanceof URL
              ? input.toString()
              : input.url;
        if (url.endsWith('/states')) {
          return Promise.resolve({
            ok: true,
            json: () => Promise.resolve({ items: statesPayload }),
          });
        }
        if (!url.includes('/issues')) {
          return Promise.resolve({
            ok: true,
            json: () => Promise.resolve({ items: [], states: statesPayload }),
          });
        }
        issuesFetchCount += 1;
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve({ items: degenItems, next_cursor: null, total: 1 }),
        });
      });

      render(
        <IssuesWorkspaceRoute
          projectKey="DEGEN"
          initialLayout="board"
          queryClient={queryClient}
        />,
      );

      await waitFor(() => {
        expect(issuesFetchCount).toBe(1);
        expect(screen.getByLabelText('Backlog lane, 1 issues')).toBeDefined();
      });

      const foreignEvents = [
        { issue_key: 'OTHER-1', project_key: 'OTHER', topic: 'issue.updated' },
        { issue_key: 'OTHER-2', project_key: 'OTHER', topic: 'comment.created' },
        { issue_key: 'OTHER-3', project_key: 'OTHER', topic: 'link.created' },
        {
          issue_key: 'OTHER-4',
          project_key: 'OTHER',
          topic: 'issue.transitioned',
          to_state_id: 's-done',
          to_state_name: 'Done',
        },
      ];

      act(() => {
        for (const detail of foreignEvents) {
          const ev = new CustomEvent('kb:issue-updated', { detail });
          expect(shouldProcessIssueUpdatedEvent(ev, 'DEGEN')).toBe(false);
          window.dispatchEvent(ev);
        }
      });

      await act(async () => {
        await Promise.resolve();
      });

      // Strictly 0 refetches triggered beyond initial mount load, and DEGEN-1 remains in Backlog
      expect(issuesFetchCount).toBe(1);
      const degenCached = queryClient.getQueryData<IssueItem[]>(qk.issues('DEGEN', {}));
      expect(degenCached?.[0]?.state.id).toBe('s-backlog');
      expect(screen.getByLabelText('Backlog lane, 1 issues')).toBeDefined();
      expect(screen.getByLabelText('Done lane, 0 issues')).toBeDefined();
    });
  });

  describe('KAN-984 rework breaker realtime sync', () => {
    it('syncs rework_* fields on workflow.gate.rejected to board list and issue detail caches', () => {
      const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      const initialIssue: BoardIssue = {
        id: 'issue-984',
        key: 'KAN-984',
        summary: 'Breaker sync test',
        state_id: 'state-in-review',
        board_rank: '0|hzzzzz:',
        gate_status: 'pending',
      };
      qc.setQueryData(qk.issues('KAN', {}), [initialIssue]);
      qc.setQueryData<IssueDetail>(qk.issue('KAN-984'), {
        key: 'KAN-984',
        project_key: 'KAN',
        summary: 'Breaker sync test',
        state: { id: 'state-in-review', name: 'In Review', group: 'started' },
      });

      const payload = {
        issue_key: 'KAN-984',
        execution_id: 'exec-984',
        hook_name: 'reality-checker',
        agent_slug: 'reality-checker',
        from_state: 'In Progress',
        from_state_id: 'state-in-progress',
        to_state: 'In Review',
        to_state_id: 'state-in-review',
        reason_preview: 'Third rejection trips breaker.',
        rework_rejection_streak: 3,
        rework_tripped_at: '2026-12-31T12:00:00Z',
        rework_max_attempts: 3,
        rework_remaining_attempts: 0,
      } as WorkflowGateEventPayload;

      handleGateEvent('workflow.gate.rejected', payload, qc, { projectKey: 'KAN' });

      const boardItems = qc.getQueryData<BoardIssue[]>(qk.issues('KAN', {}));
      expect(boardItems?.[0]?.rework_rejection_streak).toBe(3);
      expect(boardItems?.[0]?.rework_tripped_at).toBe('2026-12-31T12:00:00Z');
      expect(boardItems?.[0]?.rework_max_attempts).toBe(3);
      expect(boardItems?.[0]?.rework_remaining_attempts).toBe(0);

      const detail = qc.getQueryData<IssueDetail>(qk.issue('KAN-984'));
      expect(detail?.rework_rejection_streak).toBe(3);
      expect(detail?.rework_tripped_at).toBe('2026-12-31T12:00:00Z');
      expect(detail?.rework_max_attempts).toBe(3);
      expect(detail?.rework_remaining_attempts).toBe(0);
    });
  });
});
