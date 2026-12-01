// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { GateTranscriptModal, formatTranscriptMarkdown } from '../GateTranscriptModal';
import { GateActivityRow } from '../GateActivityRow';
import { GateStatusPill } from '../GateStatusPill';
import type { GateActivityItem, GateTranscriptData } from '../types';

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
});
