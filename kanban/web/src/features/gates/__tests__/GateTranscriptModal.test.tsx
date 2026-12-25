// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import {
  GateTranscriptModal,
  describeGateErrorCode,
  formatTranscriptMarkdown,
} from '../GateTranscriptModal';
import { GateActivityRow } from '../GateActivityRow';
import { GateStatusPill } from '../GateStatusPill';
import { ActivityEventRow, formatEventSummary } from '../../activity/ActivityEventRow';
import type { GateActivityItem, GateTranscriptData } from '../types';
import type { ActivityItem } from '../../activity/activityApi';

vi.mock('../../../api/client', () => ({
  apiClient: {
    get: vi.fn(),
  },
}));

import { apiClient } from '../../../api/client';

const SAMPLE_TRANSCRIPT: GateTranscriptData = {
  execution_id: 'exec-580-1',
  issue_id: 'iss-580',
  issue_key: 'KAN-580',
  project_id: 'proj-1',
  hook_id: 'hook-1',
  hook_name: 'Reality Checker',
  hook_kind: 'agent_interceptor',
  harness_kind: 'in_app_sdk',
  harness_label: 'in_app_sdk (gemini/gemini-2.5-flash)',
  provider_kind: 'gemini',
  model_id: 'gemini-2.5-flash',
  outcome_status: 'approved',
  is_partial: false,
  error_code: null,
  prompt_tokens: 1200,
  completion_tokens: 340,
  turn_count: 2,
  tool_call_count: 1,
  duration_ms: 420,
  harness_metadata: {},
  messages: [
    { turn_index: 0, role: 'system', content: 'Evaluate ticket <script>alert(1)</script>' },
    { turn_index: 1, role: 'assistant', content: 'Approved with Grade A' },
  ],
  tool_calls: [
    {
      call_id: 'call-1',
      turn_index: 1,
      tool_name: 'repo_read_file',
      args_redacted: { path: 'kanban/workflows/engine.py', token: '[REDACTED:KANBAN_KEY]' },
      output_preview: 'def execute_transition(): pass',
      output_bytes: 30,
      duration_ms: 14,
      status: 'ok',
    },
  ],
  transcript_sha256: 'a'.repeat(64),
  started_at: '2026-11-30T20:00:00Z',
  completed_at: '2026-11-30T20:00:01Z',
  created_at: '2026-11-30T20:00:00Z',
};

describe('GateTranscriptModal', () => {
  const writeTextSpy = vi.fn().mockResolvedValue(undefined);

  beforeEach(() => {
    vi.clearAllMocks();
    Object.assign(navigator, {
      clipboard: { writeText: writeTextSpy },
    });
  });

  it('renders nothing when executionId is null', () => {
    const { container } = render(
      <GateTranscriptModal executionId={null} issueKey="KAN-580" onClose={vi.fn()} />
    );
    expect(container.firstChild).toBeNull();
  });

  it('fetches and renders scrubbed transcript with plain-text <pre><code> and expandable tool cards', async () => {
    vi.mocked(apiClient.get).mockResolvedValueOnce(SAMPLE_TRANSCRIPT);
    render(<GateTranscriptModal executionId="exec-580-1" issueKey="KAN-580" onClose={vi.fn()} />);

    expect(screen.getByTestId('gate-transcript-loading')).toBeTruthy();

    await waitFor(() => {
      expect(screen.getByTestId('gate-transcript-outcome').textContent).toContain('approved');
    });

    // Anti-XSS: <script> rendered as literal text inside <pre><code>, never executed
    expect(screen.getByText(/Evaluate ticket <script>alert\(1\)<\/script>/)).toBeTruthy();
    expect(document.querySelector('script')).toBeNull();

    // Expand/collapse tool card
    const cardBtn = screen.getByRole('button', { name: /repo_read_file/i });
    expect(cardBtn.getAttribute('aria-expanded')).toBe('true');
    fireEvent.click(cardBtn);
    expect(cardBtn.getAttribute('aria-expanded')).toBe('false');

    // Copy JSON & Markdown
    fireEvent.click(screen.getByTestId('transcript-copy-json-btn'));
    expect(writeTextSpy).toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('transcript-copy-md-btn'));
    expect(writeTextSpy).toHaveBeenCalledTimes(2);
  });

  it('closes on Escape in capture phase without propagating to underlying Peek Drawer', async () => {
    vi.mocked(apiClient.get).mockResolvedValueOnce(SAMPLE_TRANSCRIPT);
    const onClose = vi.fn();
    const drawerEscapeSpy = vi.fn();
    window.addEventListener('keydown', drawerEscapeSpy);

    render(<GateTranscriptModal executionId="exec-580-1" issueKey="KAN-580" onClose={onClose} />);
    await waitFor(() => {
      expect(screen.getByTestId('gate-transcript-outcome')).toBeTruthy();
    });

    fireEvent.keyDown(window, { key: 'Escape', bubbles: true, cancelable: true });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(drawerEscapeSpy).not.toHaveBeenCalled();
    window.removeEventListener('keydown', drawerEscapeSpy);
  });

  it('KAN-580 branch coverage: ignores late fetch results after unmount (resolve and reject)', async () => {
    let resolveFn: (v: GateTranscriptData) => void = () => undefined;
    let rejectFn: (e: unknown) => void = () => undefined;
    vi.mocked(apiClient.get).mockReturnValueOnce(
      new Promise((res) => {
        resolveFn = res;
      })
    );
    const a = render(<GateTranscriptModal executionId="late-1" issueKey="KAN-580" onClose={vi.fn()} />);
    a.unmount();
    resolveFn(SAMPLE_TRANSCRIPT);
    vi.mocked(apiClient.get).mockReturnValueOnce(
      new Promise((_res, rej) => {
        rejectFn = rej;
      })
    );
    const b = render(<GateTranscriptModal executionId="late-2" issueKey="KAN-580" onClose={vi.fn()} />);
    b.unmount();
    rejectFn(new Error('late'));
    await Promise.resolve();
    expect(screen.queryByTestId('gate-transcript-error')).toBeNull();
  });

  it('KAN-580 branch coverage: omits Tokens row when both token counts are null and restores focus', async () => {
    vi.mocked(apiClient.get).mockResolvedValueOnce({
      ...SAMPLE_TRANSCRIPT,
      prompt_tokens: null,
      completion_tokens: null,
    });
    const opener = document.createElement('button');
    document.body.appendChild(opener);
    opener.focus();
    const { unmount } = render(
      <GateTranscriptModal executionId="exec-nulltok" issueKey="KAN-580" onClose={vi.fn()} />
    );
    await waitFor(() => {
      expect(screen.queryByText('Tokens')).toBeNull();
      expect(screen.getByTestId('gate-transcript-modal')).toBeTruthy();
    });
    unmount();
    expect(document.activeElement).toBe(opener);
    opener.remove();
  });

  it('KAN-580 branch coverage: renders only prompt tokens with 0 fallback for null completion', async () => {
    vi.mocked(apiClient.get).mockResolvedValueOnce({
      ...SAMPLE_TRANSCRIPT,
      prompt_tokens: 7,
      completion_tokens: null,
    });
    render(<GateTranscriptModal executionId="exec-halftok" issueKey="KAN-580" onClose={vi.fn()} />);
    await waitFor(() => {
      expect(screen.getByText(/7 in \/ 0 out/)).toBeTruthy();
    });
  });

  it('renders error state on 404', async () => {
    vi.mocked(apiClient.get).mockRejectedValueOnce(new Error('Gate transcript not found'));
    render(<GateTranscriptModal executionId="missing-id" issueKey="KAN-580" onClose={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByTestId('gate-transcript-error').textContent).toContain(
        'Gate transcript not found'
      );
    });
  });

  it('formats markdown export cleanly', () => {
    const md = formatTranscriptMarkdown(SAMPLE_TRANSCRIPT);
    expect(md).toContain('# Gate Transcript: Reality Checker');
    expect(md).toContain('repo_read_file');
  });
});

describe('GateActivityRow all 8+ gate event types and transcript links', () => {
  const eventTypes: GateActivityItem['event_type'][] = [
    'GATE_APPROVED',
    'GATE_REJECTED',
    'GATE_ABORTED_STALE',
    'GATE_FAIL_OPEN_WARN',
    'GATE_PENDING',
    'GATE_TIMED_OUT',
    'GATE_CANCELLED',
    'SYNC_HOOK_APPROVED',
    'SYNC_HOOK_REJECTED',
    'HOOK_FAIL_OPEN_WARN',
  ];

  it.each(eventTypes)('renders %s without falling through to running and fires onOpenTranscript', (evt) => {
    const onOpenTranscript = vi.fn();
    const item: GateActivityItem = {
      id: `act-${evt}`,
      category: 'AGENT_GATE',
      event_type: evt,
      actor: { type: 'AGENT', display_name: 'Reality Checker' },
      created_at: '2026-11-30T20:00:00Z',
      payload: {
        hook_name: 'Reality Checker',
        execution_id: 'exec-580-1',
        tool_call_count: 3,
        has_transcript: true,
        reason: 'Needs proof',
        error: 'GATE_TIMEOUT',
      },
    };

    render(<GateActivityRow item={item} onOpenTranscript={onOpenTranscript} />);
    if (evt !== 'GATE_PENDING') {
      expect(screen.queryByText('Transition gate currently running...')).toBeNull();
      const btn = screen.getByTestId(`view-transcript-btn-act-${evt}`);
      expect(btn.textContent).toBe('View transcript (3 tools) ->');
      fireEvent.click(btn);
      expect(onOpenTranscript).toHaveBeenCalledWith('exec-580-1');
    }
  });
});

describe('GateStatusPill transcript link', () => {
  it('opens transcript from approved pill popover', () => {
    const onOpenTranscript = vi.fn();
    render(
      <GateStatusPill
        status="approved"
        issueKey="KAN-580"
        latestVerdict={{
          decision: 'approve',
          hook_name: 'Reality Checker',
          execution_id: 'exec-580-1',
          latency_ms: 120,
        }}
        onOpenTranscript={onOpenTranscript}
      />
    );
    fireEvent.click(screen.getByTestId('gate-approved-KAN-580'));
    const link = screen.getByTestId('pill-view-transcript-link');
    fireEvent.click(link);
    expect(onOpenTranscript).toHaveBeenCalledWith('exec-580-1');
  });

  it('opens transcript from rejected pill popover', () => {
    const onOpenTranscript = vi.fn();
    render(
      <GateStatusPill
        status="rejected"
        issueKey="KAN-580"
        latestVerdict={{
          decision: 'reject',
          hook_name: 'Reality Checker',
          execution_id: 'exec-580-rej',
          latency_ms: 95,
        }}
        onOpenTranscript={onOpenTranscript}
      />
    );
    fireEvent.click(screen.getByTestId('gate-vetoed-KAN-580'));
    fireEvent.click(screen.getByTestId('pill-view-transcript-link'));
    expect(onOpenTranscript).toHaveBeenCalledWith('exec-580-rej');
  });
});

describe('GateTranscriptModal full interactions', () => {
  it('supports copy JSON/MD, download JSON/MD, backdrop close, tool toggle, and /transitions fallback', async () => {
    const partialTranscript: GateTranscriptData = {
      ...SAMPLE_TRANSCRIPT,
      outcome_status: 'timed_out',
      is_partial: true,
      error_code: 'GATE_TIMEOUT',
      duration_ms: null,
    };
    (apiClient.get as ReturnType<typeof vi.fn>).mockResolvedValueOnce(partialTranscript);

    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    const createObjectURL = vi.fn().mockReturnValue('blob:test-url');
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    const onClose = vi.fn();

    render(
      <div>
        <button type="button" data-testid="opener">Open</button>
        <GateTranscriptModal executionId="exec-580-partial" onClose={onClose} />
      </div>
    );

    await waitFor(() => {
      expect(screen.getByTestId('gate-transcript-outcome')).toBeTruthy();
    });

    expect(apiClient.get).toHaveBeenCalledWith('/api/v1/transitions/{execution_id}/transcript', {
      params: { execution_id: 'exec-580-partial' },
    });
    expect(screen.getByTestId('gate-transcript-outcome').textContent).toContain('(partial)');
    expect(screen.getByText('GATE_TIMEOUT')).toBeTruthy();

    fireEvent.click(screen.getByTestId('transcript-copy-json-btn'));
    expect(writeText).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('transcript-copy-json-btn').textContent).toBe('Copied JSON');

    fireEvent.click(screen.getByTestId('transcript-copy-md-btn'));
    expect(writeText).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId('transcript-copy-md-btn').textContent).toBe('Copied Markdown');

    fireEvent.click(screen.getByTestId('transcript-download-json-btn'));
    fireEvent.click(screen.getByTestId('transcript-download-md-btn'));
    expect(createObjectURL).toHaveBeenCalledTimes(2);
    expect(revokeObjectURL).toHaveBeenCalledTimes(2);

    // Toggle tool card closed and back open
    const toolSummary = screen.getByTestId('transcript-tool-card-call-1').querySelector('button');
    expect(toolSummary).toBeTruthy();
    if (toolSummary) {
      fireEvent.click(toolSummary);
      expect(toolSummary.getAttribute('aria-expanded')).toBe('false');
    }

    // Backdrop click closes modal
    fireEvent.click(screen.getByTestId('gate-transcript-modal-backdrop'));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('handles non-Error rejection, empty output_preview, error tool status, and fallback labels', async () => {
    (apiClient.get as ReturnType<typeof vi.fn>).mockRejectedValueOnce('string-failure');
    const { rerender } = render(
      <GateTranscriptModal executionId="exec-str-err" issueKey="KAN-580" onClose={vi.fn()} />
    );
    await waitFor(() => {
      expect(screen.getByTestId('gate-transcript-error').textContent).toContain(
        'Gate transcript not found or unavailable.'
      );
    });

    const fallbackData: GateTranscriptData = {
      ...SAMPLE_TRANSCRIPT,
      execution_id: 'exec-fallback',
      hook_name: '',
      harness_label: '',
      tool_calls: [
        {
          call_id: 'call-err',
          turn_index: 0,
          tool_name: 'failing_tool',
          args_redacted: {},
          output_preview: '',
          output_bytes: 0,
          duration_ms: 5,
          status: 'error',
        },
      ],
    };
    (apiClient.get as ReturnType<typeof vi.fn>).mockResolvedValueOnce(fallbackData);
    rerender(<GateTranscriptModal executionId="exec-fallback" issueKey="KAN-580" onClose={vi.fn()} />);
    await waitFor(() => {
      expect(screen.getByText('(empty)')).toBeTruthy();
    });
    const md = formatTranscriptMarkdown({
      ...fallbackData,
      duration_ms: null,
      error_code: null,
      transcript_sha256: null,
      tool_calls: [],
      messages: [],
    });
    expect(md).toContain('Duration:** N/A');
  });

  it('renders error state when fetch fails and empty state when no tools/messages', async () => {
    (apiClient.get as ReturnType<typeof vi.fn>).mockRejectedValueOnce(new Error('Transcript not found'));
    const { rerender } = render(
      <GateTranscriptModal executionId="exec-missing" issueKey="KAN-580" onClose={vi.fn()} />
    );
    await waitFor(() => {
      expect(screen.getByTestId('gate-transcript-error').textContent).toContain('Transcript not found');
    });

    (apiClient.get as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      ...SAMPLE_TRANSCRIPT,
      execution_id: 'exec-empty',
      messages: [],
      tool_calls: [],
      prompt_tokens: null,
      completion_tokens: null,
      transcript_sha256: null,
    });
    rerender(<GateTranscriptModal executionId="exec-empty" issueKey="KAN-580" onClose={vi.fn()} />);
    await waitFor(() => {
      expect(screen.getByTestId('gate-transcript-outcome')).toBeTruthy();
    });
    expect(screen.queryByText(/Tool Calls \(/)).toBeNull();
  });
});

describe('GateActivityRow copy hash and jump to comment', () => {
  it('copies hash on approved row and jumps to comment on rejected row', () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    const onJumpToComment = vi.fn();
    const approvedItem: GateActivityItem = {
      id: 'act-hash-1',
      category: 'AGENT_GATE',
      event_type: 'GATE_APPROVED',
      actor: { type: 'AGENT', display_name: 'Reality Checker' },
      created_at: '2026-11-30T20:00:00Z',
      payload: {
        hook_name: 'Reality Checker',
        execution_id: 'exec-580-1',
        verdict_sha256: 'deadbeef1234567890abcdef',
      },
    };
    const { rerender } = render(<GateActivityRow item={approvedItem} />);
    fireEvent.click(screen.getByTestId('activity-copy-hash-btn'));
    expect(writeText).toHaveBeenCalledWith('deadbeef1234567890abcdef');

    const rejectedItem: GateActivityItem = {
      ...approvedItem,
      id: 'act-rej-1',
      event_type: 'GATE_REJECTED',
      payload: {
        hook_name: 'Reality Checker',
        execution_id: 'exec-580-1',
        audit_comment_id: 'cmt-99',
      },
    };
    rerender(<GateActivityRow item={rejectedItem} onJumpToComment={onJumpToComment} />);
    fireEvent.click(screen.getByTestId('jump-comment-btn-act-rej-1'));
    expect(onJumpToComment).toHaveBeenCalledWith('cmt-99');
  });
});

describe('ActivityEventRow gate events and transcript links', () => {
  const gateEventsWithLink = [
    'GATE_APPROVED',
    'SYNC_HOOK_APPROVED',
    'GATE_REJECTED',
    'SYNC_HOOK_REJECTED',
    'GATE_TIMED_OUT',
  ];

  it.each(gateEventsWithLink)('renders %s and opens transcript link', (evt) => {
    const onOpenTranscript = vi.fn();
    const item: ActivityItem = {
      id: `ev-${evt}`,
      category: 'AGENT_GATE',
      event_type: evt,
      actor: { type: 'AGENT', display_name: 'Gate Runner' },
      created_at: '2026-11-30T20:00:00Z',
      payload: {
        hook_name: 'Gate Runner',
        execution_id: 'exec-ev-1',
        tool_call_count: 2,
        has_transcript: true,
        reason: 'Missing proof',
      },
    };
    render(<ActivityEventRow item={item} onOpenTranscript={onOpenTranscript} />);
    const link = screen.getByTestId(`activity-view-transcript-ev-${evt}`);
    expect(link.textContent).toBe('View transcript ->');
    fireEvent.click(link);
    expect(onOpenTranscript).toHaveBeenCalledWith('exec-ev-1');
    expect(formatEventSummary(item)).toBeTruthy();
  });

  it('dispatches custom event when onOpenTranscript is omitted on ActivityEventRow', () => {
    const listener = vi.fn();
    window.addEventListener('kb:open-gate-transcript', listener);
    const approved: ActivityItem = {
      id: 'ev-disp-1',
      category: 'AGENT_GATE',
      event_type: 'GATE_APPROVED',
      actor: { type: 'AGENT', display_name: 'Gate Runner' },
      created_at: '2026-11-30T20:00:00Z',
      payload: { hook_name: 'Gate Runner', execution_id: 'exec-disp-1' },
    };
    const { rerender } = render(<ActivityEventRow item={approved} />);
    fireEvent.click(screen.getByTestId('activity-view-transcript-ev-disp-1'));

    const rejected: ActivityItem = {
      ...approved,
      id: 'ev-disp-2',
      event_type: 'GATE_REJECTED',
    };
    rerender(<ActivityEventRow item={rejected} />);
    fireEvent.click(screen.getByTestId('activity-view-transcript-ev-disp-2'));
    expect(listener).toHaveBeenCalledTimes(2);
    window.removeEventListener('kb:open-gate-transcript', listener);
  });

    it.each(['GATE_CANCELLED', 'HOOK_FAIL_OPEN_WARN', 'GATE_FAIL_OPEN_WARN'])(
      'renders %s without crashing',
      (evt) => {
        const item: ActivityItem = {
          id: `ev-${evt}`,
          category: 'AGENT_GATE',
          event_type: evt,
          actor: { type: 'AGENT', display_name: 'Gate Runner' },
          created_at: '2026-11-30T20:00:00Z',
          payload: {
            hook_name: 'Gate Runner',
            execution_id: 'exec-ev-1',
          },
        };
        render(<ActivityEventRow item={item} />);
        expect(screen.getByTestId('history-row')).toBeTruthy();
      }
    );

    it('KAN-580 branch coverage: covers fallback labels, SDK harness variants, pill/row event dispatch, and modal non-Escape/token branches', async () => {
      // ActivityEventRow fallback hook_name & timeout error variants + GATE_PENDING SDK variants
      const variants: ActivityItem[] = [
        {
          id: 'ev-to-empty',
          category: 'AGENT_GATE',
          event_type: 'GATE_TIMED_OUT',
          actor: { type: 'AGENT', display_name: 'Gate' },
          created_at: '2026-11-30T20:00:00Z',
          payload: {},
        },
        {
          id: 'ev-to-err',
          category: 'AGENT_GATE',
          event_type: 'GATE_TIMED_OUT',
          actor: { type: 'AGENT', display_name: 'Gate' },
          created_at: '2026-11-30T20:00:00Z',
          payload: { error: 'CUSTOM_TIMEOUT' },
        },
        {
          id: 'ev-warn-empty',
          category: 'AGENT_GATE',
          event_type: 'GATE_FAIL_OPEN_WARN',
          actor: { type: 'AGENT', display_name: 'Gate' },
          created_at: '2026-11-30T20:00:00Z',
          payload: {},
        },
        {
          id: 'ev-pend-formatted',
          category: 'AGENT_GATE',
          event_type: 'GATE_PENDING',
          actor: { type: 'AGENT', display_name: 'Gate' },
          created_at: '2026-11-30T20:00:00Z',
          payload: { harness_label: 'in_app_sdk (gemini/2.5-flash)' },
        },
        {
          id: 'ev-pend-sdk',
          category: 'AGENT_GATE',
          event_type: 'GATE_PENDING',
          actor: { type: 'AGENT', display_name: 'Gate' },
          created_at: '2026-11-30T20:00:00Z',
          payload: { harness_label: 'sdk' },
        },
        {
          id: 'ev-pend-custom-sdk',
          category: 'AGENT_GATE',
          event_type: 'GATE_PENDING',
          actor: { type: 'AGENT', display_name: 'Gate' },
          created_at: '2026-11-30T20:00:00Z',
          payload: { harness_label: 'custom_sdk', harness_kind: 'in_app_sdk' },
        },
      ];
      for (const v of variants) {
        const { unmount } = render(<ActivityEventRow item={v} />);
        expect(formatEventSummary(v)).toBeTruthy();
        unmount();
      }

      // GateActivityRow redacted fallback + custom event dispatch + GATE_TIMED_OUT empty payload
      const listener = vi.fn();
      window.addEventListener('kb:open-gate-transcript', listener);
      const redactedApproved: GateActivityItem = {
        id: 'gar-redacted',
        category: 'AGENT_GATE',
        event_type: 'GATE_APPROVED',
        actor: { type: 'USER', redacted: true },
        created_at: '2026-11-30T20:00:00Z',
        payload: { execution_id: 'exec-gar-1' },
      };
      const { rerender: rerenderGar, unmount: unmountGar } = render(
        <GateActivityRow item={redactedApproved} />
      );
      fireEvent.click(screen.getByTestId('view-transcript-btn-gar-redacted'));
      expect(listener).toHaveBeenCalledTimes(1);

      rerenderGar(
        <GateActivityRow
          item={{
            id: 'gar-to-empty',
            category: 'AGENT_GATE',
            event_type: 'GATE_TIMED_OUT',
            actor: { type: 'AGENT', display_name: 'Gate' },
            created_at: '2026-11-30T20:00:00Z',
            payload: {},
          }}
        />
      );
      expect(screen.getByTestId('gate-activity-timed-out-gar-to-empty')).toBeTruthy();
      unmountGar();

      // GateStatusPill: pending without issueKey + repeated visibility hidden + approved/rejected without onOpenTranscript
      const onCancel = vi.fn();
      const { unmount: unmountPend } = render(
        <GateStatusPill
          status="pending"
          canCancel
          onCancelGate={onCancel}
          pendingGate={{
            hook_name: 'Reality Checker',
            agent_slug: 'reality-checker',
            harness_label: 'cli: agy -p',
            execution_id: 'exec-pend-1',
            started_at: '2026-11-30T20:00:00Z',
          }}
        />
      );
      Object.defineProperty(document, 'hidden', { configurable: true, value: true });
      document.dispatchEvent(new Event('visibilitychange'));
      document.dispatchEvent(new Event('visibilitychange'));
      Object.defineProperty(document, 'hidden', { configurable: true, value: false });
      document.dispatchEvent(new Event('visibilitychange'));
      fireEvent.click(screen.getByTestId('gate-pending-pill'));
      fireEvent.click(screen.getByTestId('cancel-gate-button'));
      expect(onCancel).toHaveBeenCalledWith('exec-pend-1');
      unmountPend();

      const { unmount: unmountRej } = render(
        <GateStatusPill
          status="rejected"
          latestVerdict={{
            decision: 'reject',
            hook_name: 'Reality Checker',
            execution_id: 'exec-pill-rej',
          }}
        />
      );
      fireEvent.click(screen.getByTestId('gate-vetoed-pill'));
      fireEvent.click(screen.getByTestId('pill-view-transcript-link'));
      unmountRej();

      const { unmount: unmountApp } = render(
        <GateStatusPill
          status="approved"
          latestVerdict={{
            decision: 'approve',
            hook_name: 'Reality Checker',
            execution_id: 'exec-pill-app',
          }}
        />
      );
      fireEvent.click(screen.getByTestId('gate-approved-pill'));
      fireEvent.click(screen.getByTestId('pill-view-transcript-link'));
      expect(listener).toHaveBeenCalledTimes(3);
      unmountApp();
      window.removeEventListener('kb:open-gate-transcript', listener);

      // GateTranscriptModal: null activeElement, non-Escape keydown, null prompt_tokens with completion_tokens
      const activeSpy = vi.spyOn(document, 'activeElement', 'get').mockReturnValueOnce(null);
      const onCloseModal = vi.fn();
      vi.mocked(apiClient.get).mockResolvedValueOnce({
        ...SAMPLE_TRANSCRIPT,
        prompt_tokens: null,
        completion_tokens: 12,
      });
      const { unmount: unmountModal } = render(
        <GateTranscriptModal executionId="exec-comp-only" issueKey="KAN-580" onClose={onCloseModal} />
      );
      await waitFor(() => {
        expect(screen.getByText(/0 in \/ 12 out/)).toBeTruthy();
      });
      fireEvent.keyDown(window, { key: 'Enter' });
      expect(onCloseModal).not.toHaveBeenCalled();
      unmountModal();
      activeSpy.mockRestore();
    });
  });

describe('KAN-626 GateTranscriptModal forensics, diagnostics, budget strip, tabs, and SHA copy', () => {
  it('describeGateErrorCode maps known codes, unknown codes, outcomes, and partial flags', () => {
    expect(describeGateErrorCode('GATE_TIMEOUT', 'timed_out', true)).toContain('timeout');
    expect(describeGateErrorCode('GATE_TIMEOUT', 'timed_out', true)).toContain('Partial transcript');
    expect(describeGateErrorCode('MODEL_INELIGIBLE_FOR_TASK')).toContain('ineligible');
    expect(describeGateErrorCode('TOOL_LOOP_LIMIT_EXCEEDED')).toContain('loop budget');
    expect(describeGateErrorCode('MCP_CALL_CAP_EXCEEDED')).toContain('MCP tool call cap');
    expect(describeGateErrorCode('TOOL_NOT_PERMITTED')).toContain('permission boundary');
    expect(describeGateErrorCode('REPO_SECRET_PATH_DENIED')).toContain('secret repository path');
    expect(describeGateErrorCode('MCP_TRANSPORT_UNAVAILABLE')).toContain('MCP transport');
    expect(describeGateErrorCode('HARNESS_ERROR')).toContain('unexpected runtime error');
    expect(describeGateErrorCode('TOOL_DELIVERY_MISMATCH')).toContain('SHA-256');
    expect(describeGateErrorCode('CUSTOM_UNKNOWN_CODE', 'error', true)).toContain('CUSTOM_UNKNOWN_CODE');
    expect(describeGateErrorCode('CUSTOM_UNKNOWN_CODE', 'error', false)).toContain('CUSTOM_UNKNOWN_CODE');
    expect(describeGateErrorCode(null, 'timed_out', false)).toContain('timed out');
    expect(describeGateErrorCode(null, 'error', false)).toContain('unspecified harness error');
    expect(describeGateErrorCode(null, 'cancelled', false)).toContain('cancelled');
    expect(describeGateErrorCode(null, 'aborted_stale', false)).toContain('state changed');
    expect(describeGateErrorCode(null, 'running', true)).toContain('Partial transcript');
    expect(describeGateErrorCode(null, 'approved', false)).toBe('');
  });

  it('renders diagnostic banner, verdict shift diff, budget strip, tabs, expand/collapse all, SHA copy, and Tab focus trap', async () => {
    const richTranscript: GateTranscriptData = {
      ...SAMPLE_TRANSCRIPT,
      execution_id: 'exec-kan626-rich',
      outcome_status: 'timed_out',
      is_partial: true,
      error_code: 'MODEL_INELIGIBLE_FOR_TASK',
      harness_metadata: {
        llm_turn_count: 3,
        context_budget: {
          effective_num_ctx: 65536,
          effective_max_output_tokens: 8192,
          watermark_tokens: 44743,
        },
        compression_events: [
          { turn_index: 2, compressed_messages: 4, evicted_images: 2 },
        ],
        pre_final_verdict: { decision: 'approve', grade: 'B+' },
        final_verdict: { decision: 'reject', grade: 'C' },
        legacy_turn_cap_stripped: true,
      },
      messages: [
        { turn_index: 0, role: 'system', content: 'System prompt' },
        { turn_index: 1, role: 'assistant', content: 'Inspecting files' },
        {
          turn_index: 2,
          role: 'stderr',
          content: 'TOOL_ERROR REPO_SECRET_PATH_DENIED: blocked',
          metadata: { is_partial: true },
        },
      ],
      tool_calls: [
        {
          call_id: 'tc-read',
          turn_index: 1,
          tool_name: 'repo_read_file',
          args_redacted: { path: 'agent/harnesses/in_app_sdk.py', start_line: 1, end_line: 120 },
          output_preview: 'truncated content\n[TRUNCATED - narrow your path or pattern]',
          output_bytes: 32768,
          delivered_bytes: 32768,
          raw_output_bytes: 49152,
          delivered_sha256: 'deadbeef'.repeat(8),
          truncated: true,
          truncation_reason: 'MAX_TOOL_OUTPUT_BYTES',
          framing_verified: true,
          compressed_in_later_turn: true,
          duration_ms: 18,
          status: 'ok',
        },
        {
          call_id: 'tc-img',
          turn_index: 1,
          tool_name: 'repo_view_image',
          args_redacted: { path: 'docs/qa/KAN-626/screenshots/01.png' },
          output_preview: 'IMAGE_ATTACHED path=docs/qa/KAN-626/screenshots/01.png',
          output_bytes: 120,
          delivered_bytes: 120,
          image_sha256: 'cafebabe'.repeat(8),
          image_dims: '1440x900',
          image_mime: 'image/png',
          duration_ms: 9,
          status: 'ok',
        },
        {
          call_id: 'tc-grep',
          turn_index: 2,
          tool_name: 'repo_grep',
          args_redacted: { pattern: 'very_long_search_pattern_exceeding_thirty_six_characters_limit' },
          output_preview: 'TOOL_ERROR REPO_SECRET_PATH_DENIED',
          output_bytes: 34,
          duration_ms: 4,
          status: 'error',
        },
        {
          call_id: 'tc-ticket',
          turn_index: 2,
          tool_name: 'read_ticket',
          args_redacted: { identifier: 'KAN-626' },
          output_preview: 'ok',
          output_bytes: 2,
          duration_ms: 3,
          status: 'ok',
        },
        {
          call_id: 'tc-doc',
          turn_index: 2,
          tool_name: 'read_doc',
          args_redacted: { slug: 'architecture-spec' },
          output_preview: 'doc',
          output_bytes: 3,
          duration_ms: 2,
          status: 'ok',
        },
        {
          call_id: 'tc-search',
          turn_index: 2,
          tool_name: 'search_knowledge',
          args_redacted: { query: 'a_very_long_search_query_exceeding_thirty_six_characters_here' },
          output_preview: 'hits',
          output_bytes: 4,
          duration_ms: 2,
          status: 'ok',
        },
        {
          call_id: 'tc-diff',
          turn_index: 2,
          tool_name: 'repo_git_diff',
          args_redacted: { base_ref: 'main' },
          output_preview: 'diff',
          output_bytes: 4,
          duration_ms: 2,
          status: 'ok',
        },
      ],
    };

    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    vi.mocked(apiClient.get).mockResolvedValueOnce(richTranscript);

    render(<GateTranscriptModal executionId="exec-kan626-rich" issueKey="KAN-626" onClose={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByTestId('gate-transcript-diagnostic-banner')).toBeTruthy();
    });

    expect(screen.getByTestId('gate-transcript-diagnostic-banner').textContent).toContain('ineligible');
    expect(screen.getByTestId('gate-transcript-verdict-diff').textContent).toContain('Grade B+');
    expect(screen.getByTestId('gate-transcript-verdict-diff').textContent).toContain('Grade C');

    const budgetHeader = screen.getByTestId('gate-transcript-budget-header');
    expect(budgetHeader.textContent).toContain('3 LLM turns / 3 msgs');
    expect(budgetHeader.textContent).toContain('65,536');
    expect(budgetHeader.textContent).toContain('8,192');
    expect(budgetHeader.textContent).toContain('44,743');
    expect(budgetHeader.textContent).toContain('Compressed 4 msgs / Evicted 2 images');
    expect(budgetHeader.textContent).toContain('Legacy turn cap stripped');

    // Target chips, raw ratio, TRUNCATED, image dims, framing_verified, SHA copy
    const firstCard = screen.getByTestId('transcript-tool-card-tc-read');
    expect(firstCard.textContent).toContain('agent/harnesses/in_app_sdk.py:1-120');
    expect(firstCard.textContent).toContain('32768 / 49152 B');
    expect(firstCard.textContent).toContain('TRUNCATED');
    expect(firstCard.textContent).toContain('framing verified');
    expect(firstCard.textContent).toContain('compressed in later turn');
    expect(firstCard.textContent).toContain('MAX_TOOL_OUTPUT_BYTES');

    expect(screen.getByTestId('transcript-tool-card-tc-img').textContent).toContain('1440x900 image/png');

    fireEvent.click(screen.getByTestId('transcript-copy-sha-tc-read'));
    expect(writeText).toHaveBeenCalledWith('deadbeef'.repeat(8));
    expect(screen.getByTestId('transcript-copy-sha-tc-read').textContent).toBe('Copied SHA');

    // Expand All / Collapse All
    const expandAllBtn = screen.getByTestId('transcript-expand-all-btn');
    expect(expandAllBtn.textContent).toBe('Expand All');
    fireEvent.click(expandAllBtn);
    expect(expandAllBtn.textContent).toBe('Collapse All');
    fireEvent.click(expandAllBtn);
    expect(expandAllBtn.textContent).toBe('Expand All');

    // Timeline tab
    fireEvent.click(screen.getByTestId('transcript-tab-timeline'));
    expect(screen.getByTestId('transcript-timeline-view')).toBeTruthy();

    // Errors / Truncated tab
    fireEvent.click(screen.getByTestId('transcript-tab-errors'));
    const errorsView = screen.getByTestId('transcript-errors-view');
    expect(errorsView.querySelector('[data-testid="transcript-tool-card-tc-read"]')).toBeTruthy();
    expect(errorsView.querySelector('[data-testid="transcript-tool-card-tc-grep"]')).toBeTruthy();

    // Switch back to All
    fireEvent.click(screen.getByTestId('transcript-tab-all'));
    expect(screen.getByTestId('transcript-tool-card-tc-doc')).toBeTruthy();

    // Tab focus trap wraps forward and backward
    const modal = screen.getByTestId('gate-transcript-modal');
    const buttons = modal.querySelectorAll('button');
    const firstBtn = buttons[0];
    const lastBtn = buttons[buttons.length - 1];
    lastBtn?.focus();
    fireEvent.keyDown(window, { key: 'Tab' });
    expect(document.activeElement).toBe(firstBtn);
    firstBtn?.focus();
    fireEvent.keyDown(window, { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(lastBtn);

    // Markdown export contains enriched forensics
    const md = formatTranscriptMarkdown(richTranscript);
    expect(md).toContain('Delivered SHA-256');
    expect(md).toContain('Context Budget');
    expect(md).toContain('1440x900 (image/png)');
    expect(md).toContain('TRUNCATED');
  });

  it('renders clean empty states on Timeline and Errors tabs when transcript has no messages/errors', async () => {
    vi.mocked(apiClient.get).mockResolvedValueOnce({
      ...SAMPLE_TRANSCRIPT,
      execution_id: 'exec-clean-empty',
      messages: [],
      tool_calls: [],
      harness_metadata: { llm_turns: 1 },
    });
    render(<GateTranscriptModal executionId="exec-clean-empty" issueKey="KAN-626" onClose={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByTestId('gate-transcript-budget-header')).toBeTruthy();
    });
    expect(screen.getByTestId('gate-transcript-budget-header').textContent).toContain('1 LLM turns / 0 msgs');

    fireEvent.click(screen.getByTestId('transcript-tab-timeline'));
    expect(screen.getByText('No turns or tool calls recorded.')).toBeTruthy();

    fireEvent.click(screen.getByTestId('transcript-tab-errors'));
    expect(screen.getByText('No errors or truncated tool outputs recorded.')).toBeTruthy();
  });

  it('renders progressive LemmaProofReceiptChip and role=note Callout when harness_metadata.proof_receipt is present (KAN-859)', async () => {
    vi.mocked(apiClient.get).mockResolvedValueOnce({
      ...SAMPLE_TRANSCRIPT,
      execution_id: 'exec-lemma-859',
      harness_metadata: {
        llm_turns: 2,
        proof_receipt: {
          schema_version: 'kb-lemma-receipt/v1',
          receipt_id: '01950000-0000-7000-8000-000000000088',
          receipt_sha256: 'c'.repeat(64),
          theorem_id: 'THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION',
          discharged_lemmas: ['SRC_E4_REALTIME_AND_RUNNER_POP_ORIGIN', 'INV_AMEP_MONOTONIC'],
          failed_lemma: null,
          spec_tree_sha256: 'd'.repeat(64),
          capability_mask: 1,
          capabilities: ['VIEW'],
          delegation_depth: 2,
          credential_fingerprint_12: 'deadbeef0123',
          verdict: 'PROVEN',
          duration_us: 1420,
        },
      },
    });

    render(<GateTranscriptModal executionId="exec-lemma-859" issueKey="KAN-859" onClose={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByTestId('gate-lemma-receipt-toggle')).toBeTruthy();
    });
    expect(screen.queryByTestId('gate-transcript-lemma-callout')).toBeNull();

    fireEvent.click(screen.getByTestId('gate-lemma-receipt-toggle'));
    const callout = screen.getByTestId('gate-transcript-lemma-callout');
    expect(callout.getAttribute('role')).toBe('note');
    expect(callout.textContent).toContain('THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION');
  });
});
