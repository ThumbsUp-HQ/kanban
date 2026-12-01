// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useCallback, useEffect, useRef, useState, type JSX } from 'react';
import { apiClient } from '../../api/client';
import type { GateTranscriptData, GateTranscriptToolCall } from './types';
import './gates.css';

export interface GateTranscriptModalProps {
  executionId: string | null;
  issueKey?: string | undefined;
  onClose: () => void;
}

export function formatTranscriptMarkdown(data: GateTranscriptData): string {
  const lines: string[] = [
    `# Gate Transcript: ${data.hook_name || data.hook_kind}`,
    '',
    `- **Execution ID:** \`${data.execution_id}\``,
    `- **Outcome:** \`${data.outcome_status}\`${data.is_partial ? ' (partial)' : ''}`,
    `- **Harness:** \`${data.harness_label || data.harness_kind}\``,
    `- **Duration:** ${data.duration_ms !== null && data.duration_ms !== undefined ? `${String(data.duration_ms)} ms` : 'N/A'}`,
    `- **Tool Calls:** ${String(data.tool_call_count)}`,
    `- **Turns:** ${String(data.turn_count)}`,
  ];
  if (data.error_code) {
    lines.push(`- **Error Code:** \`${data.error_code}\``);
  }
  if (data.transcript_sha256) {
    lines.push(`- **SHA-256:** \`${data.transcript_sha256}\``);
  }
  lines.push('');

  if (data.tool_calls.length > 0) {
    lines.push('## Tool Calls', '');
    for (const tc of data.tool_calls) {
      lines.push(
        `### [${String(tc.turn_index)}] ${tc.tool_name} (${tc.status}, ${String(tc.duration_ms)} ms)`,
        '',
        '**Args:**',
        '```json',
        JSON.stringify(tc.args_redacted, null, 2),
        '```',
        '',
        '**Output Preview:**',
        '```text',
        tc.output_preview,
        '```',
        ''
      );
    }
  }

  if (data.messages.length > 0) {
    lines.push('## Messages & Streams', '');
    for (const msg of data.messages) {
      lines.push(
        `### Turn ${String(msg.turn_index)} (${msg.role})`,
        '',
        '```text',
        msg.content,
        '```',
        ''
      );
    }
  }

  return lines.join('\n');
}

function triggerDownload(filename: string, content: string, mimeType: string): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

function ToolCallCard({
  call,
  index,
}: {
  readonly call: GateTranscriptToolCall;
  readonly index: number;
}): JSX.Element {
  const [expanded, setExpanded] = useState(index === 0);
  const argsText = JSON.stringify(call.args_redacted, null, 2);

  return (
    <div
      className="gate-transcript-tool-card"
      data-testid={`transcript-tool-card-${call.call_id}`}
    >
      <button
        type="button"
        className="gate-transcript-tool-card__summary"
        aria-expanded={expanded}
        onClick={() => {
          setExpanded((prev) => !prev);
        }}
      >
        <span className="gate-transcript-tool-card__name">{call.tool_name}</span>
        <span className="gate-transcript-tool-card__meta">
          Turn {call.turn_index} | {call.duration_ms} ms | {call.output_bytes} B |{' '}
          <span
            className={`gate-transcript-badge gate-transcript-badge--${call.status === 'ok' ? 'approved' : 'rejected'}`}
          >
            {call.status}
          </span>
        </span>
      </button>
      {expanded && (
        <div className="gate-transcript-tool-card__body">
          <div className="gate-transcript-tool-card__label">Call ID: {call.call_id}</div>
          <div className="gate-transcript-tool-card__label">Arguments (scrubbed)</div>
          <pre className="gate-transcript-pre">
            <code>{argsText}</code>
          </pre>
          <div className="gate-transcript-tool-card__label">Output Preview</div>
          <pre className="gate-transcript-pre">
            <code>{call.output_preview || '(empty)'}</code>
          </pre>
        </div>
      )}
    </div>
  );
}

export function GateTranscriptModal({
  executionId,
  issueKey,
  onClose,
}: GateTranscriptModalProps): JSX.Element | null {
  const [fetchState, setFetchState] = useState<{
    forId: string;
    data: GateTranscriptData | null;
    errorMsg: string | null;
  } | null>(null);
  const [copyFeedback, setCopyFeedback] = useState<'json' | 'md' | null>(null);
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!executionId) {
      return undefined;
    }
    const prevFocus =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeBtnRef.current?.focus();
    return () => {
      prevFocus?.focus();
    };
  }, [executionId]);

  useEffect(() => {
    if (!executionId) {
      return undefined;
    }

    let cancelled = false;

    const fetchTranscript = issueKey
      ? apiClient.get(
          '/api/v1/issues/{issue_ref}/gate-executions/{execution_id}/transcript',
          { params: { issue_ref: issueKey, execution_id: executionId } }
        )
      : apiClient.get('/api/v1/transitions/{execution_id}/transcript', {
          params: { execution_id: executionId },
        });

    void (fetchTranscript as unknown as Promise<GateTranscriptData>)
      .then((res: GateTranscriptData) => {
        if (!cancelled) {
          setFetchState({ forId: executionId, data: res, errorMsg: null });
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          const msg =
            err instanceof Error
              ? err.message
              : 'Gate transcript not found or unavailable.';
          setFetchState({ forId: executionId, data: null, errorMsg: msg });
        }
      });

    return () => {
      cancelled = true;
    };
  }, [executionId, issueKey]);

  const isLoading = Boolean(executionId && fetchState?.forId !== executionId);
  const data = fetchState?.forId === executionId ? fetchState.data : null;
  const errorMsg = fetchState?.forId === executionId ? fetchState.errorMsg : null;

  // Layered Escape: capture phase closes modal without dismissing underlying Peek Drawer
  useEffect(() => {
    if (!executionId) {
      return undefined;
    }
    const handleKeyDown = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown, true);
    return () => {
      window.removeEventListener('keydown', handleKeyDown, true);
    };
  }, [executionId, onClose]);

  const handleCopyJson = useCallback(() => {
    if (!data) return;
    void navigator.clipboard.writeText(JSON.stringify(data, null, 2));
    setCopyFeedback('json');
    setTimeout(() => {
      setCopyFeedback(null);
    }, 2000);
  }, [data]);

  const handleCopyMarkdown = useCallback(() => {
    if (!data) return;
    void navigator.clipboard.writeText(formatTranscriptMarkdown(data));
    setCopyFeedback('md');
    setTimeout(() => {
      setCopyFeedback(null);
    }, 2000);
  }, [data]);

  if (!executionId) {
    return null;
  }

  return (
    <div
      className="gate-transcript-backdrop"
      data-testid="gate-transcript-modal-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          onClose();
        }
      }}
    >
      <div
        className="gate-transcript-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="gate-transcript-modal-title"
        data-testid="gate-transcript-modal"
      >
        <header className="gate-transcript-modal__header">
          <div className="gate-transcript-modal__title-wrap">
            <h2 id="gate-transcript-modal-title" className="gate-transcript-modal__title">
              Gate Transcript{data ? `: ${data.hook_name || data.hook_kind}` : ''}
            </h2>
            <span className="gate-transcript-modal__exec-id">Execution {executionId}</span>
          </div>
          <button
            ref={closeBtnRef}
            type="button"
            className="gate-transcript-modal__close"
            data-testid="gate-transcript-close-btn"
            aria-label="Close gate transcript"
            onClick={onClose}
          >
            Close
          </button>
        </header>

        {isLoading && (
          <div className="gate-transcript-modal__state" data-testid="gate-transcript-loading">
            Loading scrubbed gate transcript...
          </div>
        )}

        {!isLoading && errorMsg && (
          <div className="gate-transcript-modal__state gate-transcript-modal__state--error" data-testid="gate-transcript-error">
            {errorMsg}
          </div>
        )}

        {!isLoading && !errorMsg && data && (
          <div className="gate-transcript-modal__body">
            <div className="gate-transcript-summary-grid">
              <div className="gate-transcript-summary-item">
                <span className="gate-transcript-summary-item__label">Outcome</span>
                <span
                  className={`gate-transcript-badge gate-transcript-badge--${data.outcome_status}`}
                  data-testid="gate-transcript-outcome"
                >
                  {data.outcome_status}
                  {data.is_partial ? ' (partial)' : ''}
                </span>
              </div>
              <div className="gate-transcript-summary-item">
                <span className="gate-transcript-summary-item__label">Harness</span>
                <span>{data.harness_label || data.harness_kind}</span>
              </div>
              <div className="gate-transcript-summary-item">
                <span className="gate-transcript-summary-item__label">Duration</span>
                <span>
                  {data.duration_ms !== null && data.duration_ms !== undefined
                    ? `${String(data.duration_ms)} ms`
                    : 'N/A'}
                </span>
              </div>
              <div className="gate-transcript-summary-item">
                <span className="gate-transcript-summary-item__label">Tool Calls / Turns</span>
                <span>
                  {data.tool_call_count} calls / {data.turn_count} turns
                </span>
              </div>
              {(data.prompt_tokens !== null || data.completion_tokens !== null) && (
                <div className="gate-transcript-summary-item">
                  <span className="gate-transcript-summary-item__label">Tokens</span>
                  <span>
                    {data.prompt_tokens ?? 0} in / {data.completion_tokens ?? 0} out
                  </span>
                </div>
              )}
              {data.error_code && (
                <div className="gate-transcript-summary-item">
                  <span className="gate-transcript-summary-item__label">Error Code</span>
                  <code>{data.error_code}</code>
                </div>
              )}
              {data.transcript_sha256 && (
                <div className="gate-transcript-summary-item">
                  <span className="gate-transcript-summary-item__label">Transcript SHA-256</span>
                  <code className="gate-transcript-hash">{data.transcript_sha256}</code>
                </div>
              )}
            </div>

            <div className="gate-transcript-actions">
              <button
                type="button"
                className="gate-transcript-action-btn"
                data-testid="transcript-copy-json-btn"
                onClick={handleCopyJson}
              >
                {copyFeedback === 'json' ? 'Copied JSON' : 'Copy JSON'}
              </button>
              <button
                type="button"
                className="gate-transcript-action-btn"
                data-testid="transcript-copy-md-btn"
                onClick={handleCopyMarkdown}
              >
                {copyFeedback === 'md' ? 'Copied Markdown' : 'Copy Markdown'}
              </button>
              <button
                type="button"
                className="gate-transcript-action-btn"
                data-testid="transcript-download-json-btn"
                onClick={() => {
                  triggerDownload(
                    `gate-transcript-${data.execution_id}.json`,
                    JSON.stringify(data, null, 2),
                    'application/json'
                  );
                }}
              >
                Download JSON
              </button>
              <button
                type="button"
                className="gate-transcript-action-btn"
                data-testid="transcript-download-md-btn"
                onClick={() => {
                  triggerDownload(
                    `gate-transcript-${data.execution_id}.md`,
                    formatTranscriptMarkdown(data),
                    'text/markdown'
                  );
                }}
              >
                Download Markdown
              </button>
            </div>

            {data.tool_calls.length > 0 && (
              <section className="gate-transcript-section">
                <h3 className="gate-transcript-section__title">
                  Tool Calls ({data.tool_calls.length})
                </h3>
                <div className="gate-transcript-tool-list">
                  {data.tool_calls.map((tc, idx) => (
                    <ToolCallCard key={`${tc.call_id}-${String(idx)}`} call={tc} index={idx} />
                  ))}
                </div>
              </section>
            )}

            {data.messages.length > 0 && (
              <section className="gate-transcript-section">
                <h3 className="gate-transcript-section__title">
                  Turns &amp; Streams ({data.messages.length})
                </h3>
                <div className="gate-transcript-message-list">
                  {data.messages.map((msg, idx) => (
                    <div
                      key={`${msg.role}-${String(msg.turn_index)}-${String(idx)}`}
                      className={`gate-transcript-msg gate-transcript-msg--${msg.role}`}
                      data-testid={`transcript-msg-${String(idx)}`}
                    >
                      <div className="gate-transcript-msg__header">
                        <span className="gate-transcript-msg__role">{msg.role}</span>
                        <span className="gate-transcript-msg__turn">Turn {msg.turn_index}</span>
                      </div>
                      <pre className="gate-transcript-pre">
                        <code>{msg.content}</code>
                      </pre>
                    </div>
                  ))}
                </div>
              </section>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
