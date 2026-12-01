// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { GateTranscriptModal, formatTranscriptMarkdown } from '../GateTranscriptModal';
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

  it.each(['GATE_CANCELLED', 'HOOK_FAIL_OPEN_WARN'])(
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
});
