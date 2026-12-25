// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useCallback, useEffect, useMemo, useRef, useState, type JSX } from 'react';
import { createPortal } from 'react-dom';
import { apiClient } from '../../api/client';
import {
  isTopLevelOverlayOpen,
  useBackdropDismiss,
} from '../../hooks/useBackdropDismiss';
import type {
  GateCompressionEvent,
  GateTranscriptData,
  GateTranscriptMessage,
  GateTranscriptToolCall,
} from './types';
import {
  GateTranscriptLemmaCallout,
  LemmaProofReceiptChip,
} from '../security-lemmas/LemmaProofReceiptChip';
import { extractSafeProofReceipt } from '../security-lemmas/types';
import './gates.css';

export interface GateTranscriptModalProps {
  executionId: string | null;
  issueKey?: string | undefined;
  onClose: () => void;
}

type TranscriptViewTab = 'all' | 'timeline' | 'errors';

const ERROR_CODE_EXPLANATIONS: Record<string, string> = {
  GATE_TIMEOUT:
    'Gate execution exceeded the configured timeout before completing a final verdict.',
  TIMEOUT:
    'Provider request timed out before completing a final verdict.',
  MODEL_INELIGIBLE_FOR_TASK:
    'The configured model is ineligible for transition gate evaluation (missing tool-calling/structured output support or insufficient context window).',
  TOOL_LOOP_LIMIT_EXCEEDED:
    'The agent reached the maximum turn or tool-call loop budget without emitting a final verdict.',
  MCP_CALL_CAP_EXCEEDED:
    'The agent exceeded the maximum per-execution read-only MCP tool call cap.',
  TOOL_NOT_PERMITTED:
    'The agent attempted to invoke a tool outside its read-only permission boundary.',
  REPO_SECRET_PATH_DENIED:
    'Access to a sensitive or secret repository path (.env, keys, or credentials) was blocked by policy.',
  MCP_TRANSPORT_UNAVAILABLE:
    'The internal read-only MCP transport was unavailable during gate execution.',
  HARNESS_ERROR:
    'The transition gate harness encountered an unexpected runtime error.',
  VERDICT_MALFORMED:
    'The agent output did not contain a valid kb-transition-verdict/v1 JSON payload.',
  VERDICT_NONCE_MISMATCH:
    'The verdict nonce did not match the anti-forgery nonce issued for this transition.',
  VERDICT_FIELD_NOT_ALLOWED:
    'The verdict attempted to mutate an issue field outside allowed_mutable_fields.',
  VERDICT_AMBIGUOUS:
    'Multiple conflicting verdict decisions were emitted in the same gate output.',
  DELEGATION_ATTENUATION_VIOLATION:
    'Pre-launch AMEP I1..I6 delegation attenuation check blocked execution because child ephemeral claims exceeded parent scope, capabilities, tools, or TTL.',
  DELEGATION_CHAIN_REVOKED:
    'Pre-launch AMEP I6 check blocked execution because the root or parent delegation principal/grant is no longer active.',
  TOOL_DELIVERY_MISMATCH:
    'Re-executed tool output SHA-256 did not match the recorded transcript delivery hash.',
};

export function describeGateErrorCode(
  errorCode: string | null | undefined,
  outcomeStatus?: string | null,
  isPartial?: boolean
): string {
  const normalizedCode = errorCode ? errorCode.trim().toUpperCase() : '';
  const base = normalizedCode ? ERROR_CODE_EXPLANATIONS[normalizedCode] : undefined;
  if (base) {
    return isPartial ? `${base} Partial transcript captured prior to interruption.` : base;
  }
  if (normalizedCode) {
    const suffix = isPartial ? ' Partial transcript captured prior to interruption.' : '';
    return `Gate execution stopped with diagnostic code ${normalizedCode}.${suffix}`;
  }
  if (outcomeStatus === 'timed_out') {
    return 'Gate execution timed out before finalizing a verdict.';
  }
  if (outcomeStatus === 'error') {
    return 'Gate execution failed with an unspecified harness error.';
  }
  if (outcomeStatus === 'cancelled') {
    return 'Gate execution was cancelled before completion.';
  }
  if (outcomeStatus === 'aborted_stale') {
    return 'Gate execution was aborted because the issue state changed before completion.';
  }
  if (isPartial) {
    return 'Partial transcript captured before gate execution completed.';
  }
  return '';
}

function isCallTruncated(call: GateTranscriptToolCall): boolean {
  return (
    (call.truncated ?? false) ||
    call.output_preview.includes('[TRUNCATED') ||
    call.output_preview.includes('[TURN_TOOL_OUTPUT_BUDGET_REACHED')
  );
}

function extractPrimaryTarget(args: Record<string, unknown>): string | null {
  const pathVal = typeof args.path === 'string' && args.path.trim() ? args.path.trim() : null;
  if (pathVal) {
    const start = typeof args.start_line === 'number' ? args.start_line : null;
    const end = typeof args.end_line === 'number' ? args.end_line : null;
    if (start !== null && end !== null) {
      return `${pathVal}:${String(start)}-${String(end)}`;
    }
    return pathVal;
  }
  if (typeof args.pattern === 'string' && args.pattern.trim()) {
    const pat = args.pattern.trim();
    return pat.length > 36 ? `pattern="${pat.slice(0, 33)}..."` : `pattern="${pat}"`;
  }
  if (typeof args.identifier === 'string' && args.identifier.trim()) {
    return args.identifier.trim();
  }
  if (typeof args.slug === 'string' && args.slug.trim()) {
    return args.slug.trim();
  }
  if (typeof args.query === 'string' && args.query.trim()) {
    const q = args.query.trim();
    return q.length > 36 ? `query="${q.slice(0, 33)}..."` : `query="${q}"`;
  }
  if (typeof args.base_ref === 'string' && args.base_ref.trim()) {
    return `base=${args.base_ref.trim()}`;
  }
  return null;
}

function summarizeCompression(data: GateTranscriptData): {
  hasCompression: boolean;
  compressedMessages: number;
  evictedImages: number;
  passes: number;
} {
  const meta = data.harness_metadata;
  const events: GateCompressionEvent[] = Array.isArray(meta.compression_events)
    ? meta.compression_events
    : [];
  const passes = typeof meta.compression_passes === 'number' ? meta.compression_passes : events.length;
  let compressedMessages = 0;
  let evictedImages = 0;
  for (const ev of events) {
    if (typeof ev.compressed_messages === 'number') {
      compressedMessages += ev.compressed_messages;
    }
    if (typeof ev.evicted_images === 'number') {
      evictedImages += ev.evicted_images;
    }
  }
  return {
    hasCompression: events.length > 0 || passes > 0,
    compressedMessages,
    evictedImages,
    passes,
  };
}

export function formatTranscriptMarkdown(data: GateTranscriptData): string {
  const llmTurns =
    typeof data.harness_metadata.llm_turn_count === 'number'
      ? data.harness_metadata.llm_turn_count
      : typeof data.harness_metadata.llm_turns === 'number'
        ? data.harness_metadata.llm_turns
        : null;

  const lines: string[] = [
    `# Gate Transcript: ${data.hook_name || data.hook_kind}`,
    '',
    `- **Execution ID:** \`${data.execution_id}\``,
    `- **Outcome:** \`${data.outcome_status}\`${data.is_partial ? ' (partial)' : ''}`,
    `- **Harness:** \`${data.harness_label || data.harness_kind}\``,
    `- **Duration:** ${data.duration_ms !== null && data.duration_ms !== undefined ? `${String(data.duration_ms)} ms` : 'N/A'}`,
    `- **Tool Calls:** ${String(data.tool_call_count)}`,
    `- **Turns:** ${llmTurns !== null ? `${String(llmTurns)} LLM turns (${String(data.messages.length)} msgs)` : String(data.turn_count)}`,
  ];

  const budget = data.harness_metadata.context_budget;
  if (budget) {
    const effCtx = budget.effective_num_ctx ?? budget.effective_ctx_tokens;
    const effOut = budget.effective_max_output_tokens;
    const watermark = budget.watermark_tokens;
    const parts: string[] = [];
    if (typeof effCtx === 'number') parts.push(`ctx=${String(effCtx)}`);
    if (typeof effOut === 'number') parts.push(`max_out=${String(effOut)}`);
    if (typeof watermark === 'number') parts.push(`watermark=${String(watermark)}`);
    if (parts.length > 0) {
      lines.push(`- **Context Budget:** ${parts.join(', ')}`);
    }
  }

  if (data.error_code) {
    lines.push(`- **Error Code:** \`${data.error_code}\``);
  }
  const explanation = describeGateErrorCode(data.error_code, data.outcome_status, data.is_partial);
  if (explanation) {
    lines.push(`- **Diagnostic:** ${explanation}`);
  }
  if (data.transcript_sha256) {
    lines.push(`- **SHA-256:** \`${data.transcript_sha256}\``);
  }
  lines.push('');

  const safeReceipt = extractSafeProofReceipt(data.harness_metadata.proof_receipt);
  if (safeReceipt) {
    lines.push(
      '## Security Lemma Proof Receipt',
      '',
      `- **Schema:** \`${safeReceipt.schema_version}\``,
      `- **Theorem:** \`${safeReceipt.theorem_id}\``,
      `- **Verdict:** \`${safeReceipt.verdict}\``,
    );
    if (safeReceipt.failed_lemma) {
      lines.push(`- **Failed Lemma:** \`${safeReceipt.failed_lemma}\``);
    }
    lines.push(
      `- **Discharged Lemmas (${String(safeReceipt.discharged_lemmas.length)}):** ${
        safeReceipt.discharged_lemmas.length > 0
          ? safeReceipt.discharged_lemmas.map((id) => `\`${id}\``).join(', ')
          : 'none'
      }`,
      `- **Delegation Depth:** ${String(safeReceipt.delegation_depth)}`,
    );
    if (safeReceipt.capabilities.length > 0) {
      lines.push(
        `- **Capabilities:** ${safeReceipt.capabilities.map((c) => `\`${c}\``).join(', ')} (mask \`0x${safeReceipt.capability_mask.toString(16).padStart(2, '0')}\`)`,
      );
    }
    if (safeReceipt.credential_fingerprint_12) {
      lines.push(`- **Credential Fingerprint:** \`${safeReceipt.credential_fingerprint_12}\``);
    }
    lines.push(
      `- **Spec Tree SHA-256:** \`${safeReceipt.spec_tree_sha256}\``,
      `- **Receipt SHA-256:** \`${safeReceipt.receipt_sha256}\``,
      '',
    );
  }

  if (data.tool_calls.length > 0) {
    lines.push('## Tool Calls', '');
    for (const tc of data.tool_calls) {
      const deliveredBytes = tc.delivered_bytes ?? tc.output_bytes;
      const truncatedFlag = isCallTruncated(tc);
      lines.push(
        `### [${String(tc.turn_index)}] ${tc.tool_name} (${tc.status}, ${String(tc.duration_ms)} ms, delivered=${String(deliveredBytes)} B${tc.raw_output_bytes !== undefined && tc.raw_output_bytes > deliveredBytes ? ` / raw=${String(tc.raw_output_bytes)} B` : ''}${truncatedFlag ? ', TRUNCATED' : ''})`,
        ''
      );
      if (tc.delivered_sha256) {
        lines.push(`- **Delivered SHA-256:** \`${tc.delivered_sha256}\``);
      }
      if (tc.image_dims) {
        lines.push(
          `- **Image:** ${tc.image_dims}${tc.image_mime ? ` (${tc.image_mime})` : ''}`
        );
      }
      lines.push(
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
  expanded,
  onToggle,
}: {
  readonly call: GateTranscriptToolCall;
  readonly expanded: boolean;
  readonly onToggle: () => void;
}): JSX.Element {
  const [shaCopied, setShaCopied] = useState(false);
  const argsText = JSON.stringify(call.args_redacted, null, 2);
  const deliveredBytes = call.delivered_bytes ?? call.output_bytes;
  const showRawRatio =
    call.raw_output_bytes !== undefined && call.raw_output_bytes > deliveredBytes;
  const truncated = isCallTruncated(call);
  const targetChip = extractPrimaryTarget(call.args_redacted);
  const shaToDisplay = call.delivered_sha256 ?? call.image_sha256;

  const handleCopySha = (): void => {
    if (!shaToDisplay) return;
    void navigator.clipboard.writeText(shaToDisplay);
    setShaCopied(true);
    setTimeout(() => {
      setShaCopied(false);
    }, 2000);
  };

  return (
    <div
      className="gate-transcript-tool-card"
      data-testid={`transcript-tool-card-${call.call_id}`}
    >
      <button
        type="button"
        className="gate-transcript-tool-card__summary"
        aria-expanded={expanded}
        onClick={onToggle}
      >
        <span className="gate-transcript-tool-card__title-group">
          <span className="gate-transcript-tool-card__name">{call.tool_name}</span>
          {targetChip && <code className="gate-transcript-target-chip">{targetChip}</code>}
        </span>
        <span className="gate-transcript-tool-card__meta">
          Turn {call.turn_index} | {call.duration_ms} ms |{' '}
          {showRawRatio
            ? `${String(deliveredBytes)} / ${String(call.raw_output_bytes)} B`
            : `${String(deliveredBytes)} B`}
          {truncated && (
            <>
              {' '}
              <span className="gate-transcript-badge gate-transcript-badge--truncated">
                TRUNCATED
              </span>
            </>
          )}
          {(call.image_dims ?? call.image_mime) && (
            <>
              {' '}
              <span className="gate-transcript-badge gate-transcript-badge--info">
                {[call.image_dims, call.image_mime].filter(Boolean).join(' ')}
              </span>
            </>
          )}{' '}
          |{' '}
          <span
            className={`gate-transcript-badge gate-transcript-badge--${call.status === 'ok' ? 'approved' : 'rejected'}`}
          >
            {call.status}
          </span>
        </span>
      </button>
      {expanded && (
        <div className="gate-transcript-tool-card__body">
          <div className="gate-transcript-tool-card__meta-row">
            <span className="gate-transcript-tool-card__label">Call ID: {call.call_id}</span>
            {call.framing_verified && (
              <span className="gate-transcript-badge gate-transcript-badge--ok">
                framing verified
              </span>
            )}
            {call.compressed_in_later_turn && (
              <span className="gate-transcript-badge gate-transcript-badge--partial">
                compressed in later turn
              </span>
            )}
            {call.truncation_reason && (
              <span className="gate-transcript-badge gate-transcript-badge--warning">
                {call.truncation_reason}
              </span>
            )}
          </div>
          {shaToDisplay && (
            <div
              className="gate-transcript-sha-row"
              data-testid={`transcript-tool-sha-${call.call_id}`}
            >
              <code className="gate-transcript-hash">
                sha256: {shaToDisplay.slice(0, 12)}
              </code>
              <button
                type="button"
                className="gate-transcript-copy-sha-btn"
                data-testid={`transcript-copy-sha-${call.call_id}`}
                onClick={handleCopySha}
              >
                {shaCopied ? 'Copied SHA' : 'Copy SHA'}
              </button>
            </div>
          )}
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

function MessageCard({
  msg,
  idx,
}: {
  readonly msg: GateTranscriptMessage;
  readonly idx: number;
}): JSX.Element {
  return (
    <div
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
  const [lemmaCalloutOpen, setLemmaCalloutOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<TranscriptViewTab>('all');
  const [expandedByKey, setExpandedByKey] = useState<Record<string, boolean>>({});
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);
  const modalRef = useRef<HTMLDivElement | null>(null);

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
          const initialExpanded: Record<string, boolean> = {};
          res.tool_calls.forEach((tc, idx) => {
            initialExpanded[`${tc.call_id}-${String(idx)}`] = idx === 0;
          });
          setExpandedByKey(initialExpanded);
          setActiveTab('all');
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

  const backdropDismissProps = useBackdropDismiss(onClose, {
    enabled: Boolean(executionId),
    shouldDismiss: () => !isTopLevelOverlayOpen(),
  });

  // Layered Escape + Tab focus trap inside dialog
  useEffect(() => {
    if (!executionId) {
      return undefined;
    }
    const handleKeyDown = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        onClose();
        return;
      }
      if (e.key === 'Tab' && modalRef.current) {
        const focusables = Array.from(
          modalRef.current.querySelectorAll<HTMLElement>(
            'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
          )
        );
        if (focusables.length === 0) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last?.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first?.focus();
        }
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

  const allExpanded = useMemo(() => {
    if (!data || data.tool_calls.length === 0) return false;
    return data.tool_calls.every((tc, idx) => Boolean(expandedByKey[`${tc.call_id}-${String(idx)}`]));
  }, [data, expandedByKey]);

  const toggleAllCalls = useCallback(() => {
    if (!data) return;
    const nextState = !allExpanded;
    const nextMap: Record<string, boolean> = {};
    data.tool_calls.forEach((tc, idx) => {
      nextMap[`${tc.call_id}-${String(idx)}`] = nextState;
    });
    setExpandedByKey(nextMap);
  }, [allExpanded, data]);

  const timelineItems = useMemo(() => {
    if (!data) return [];
    const items: (
      | { kind: 'msg'; turn: number; order: number; msg: GateTranscriptMessage; idx: number }
      | { kind: 'tool'; turn: number; order: number; call: GateTranscriptToolCall; idx: number }
    )[] = [];
    data.messages.forEach((msg, idx) => {
      items.push({ kind: 'msg', turn: msg.turn_index, order: 0, msg, idx });
    });
    data.tool_calls.forEach((call, idx) => {
      items.push({ kind: 'tool', turn: call.turn_index, order: 1, call, idx });
    });
    items.sort((a, b) => a.turn - b.turn || a.order - b.order || a.idx - b.idx);
    return items;
  }, [data]);

  const filteredErrors = useMemo(() => {
    if (!data) return { tools: [], msgs: [] };
    const tools = data.tool_calls
      .map((call, idx) => ({ call, idx }))
      .filter(({ call }) => call.status !== 'ok' || isCallTruncated(call));
    const msgs = data.messages
      .map((msg, idx) => ({ msg, idx }))
      .filter(
        ({ msg }) =>
          msg.role === 'stderr' ||
          msg.role === 'error' ||
          Boolean(msg.metadata?.is_partial) ||
          msg.content.includes('TOOL_ERROR') ||
          msg.content.includes('[TRUNCATED')
      );
    return { tools, msgs };
  }, [data]);

  if (!executionId) {
    return null;
  }

  const diagnosticText = data
    ? describeGateErrorCode(data.error_code, data.outcome_status, data.is_partial)
    : '';
  const showDiagnosticBanner = Boolean(
    data &&
      (data.outcome_status === 'error' ||
        data.outcome_status === 'timed_out' ||
        data.outcome_status === 'cancelled' ||
        data.outcome_status === 'aborted_stale' ||
        data.is_partial ||
        data.error_code)
  );
  const preVerdict = data?.harness_metadata.pre_final_verdict;
  const finalVerdict = data?.harness_metadata.final_verdict;
  const showVerdictDiff = Boolean(
    preVerdict &&
      finalVerdict &&
      (preVerdict.grade !== finalVerdict.grade || preVerdict.decision !== finalVerdict.decision)
  );

  const llmTurnsRaw =
    data?.harness_metadata.llm_turn_count ?? data?.harness_metadata.llm_turns;
  const llmTurns = typeof llmTurnsRaw === 'number' ? llmTurnsRaw : null;
  const budget = data?.harness_metadata.context_budget;
  const effCtx = budget?.effective_num_ctx ?? budget?.effective_ctx_tokens;
  const effOut = budget?.effective_max_output_tokens;
  const watermark = budget?.watermark_tokens;
  const compression = data ? summarizeCompression(data) : null;
  const safeProofReceipt = data
    ? extractSafeProofReceipt(data.harness_metadata.proof_receipt)
    : null;

  const modalNode = (
    <div
      className="gate-transcript-backdrop"
      role="presentation"
      data-testid="gate-transcript-modal-backdrop"
      {...backdropDismissProps}
    >
      <div
        ref={modalRef}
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
          <div
            className="gate-transcript-modal__state gate-transcript-modal__state--error"
            data-testid="gate-transcript-error"
          >
            {errorMsg}
          </div>
        )}

        {!isLoading && !errorMsg && data && (
          <div className="gate-transcript-modal__body">
            {showDiagnosticBanner && (
              <div
                className={`gate-transcript-diagnostic-banner gate-transcript-diagnostic-banner--${
                  data.outcome_status === 'error' || data.outcome_status === 'timed_out'
                    ? 'error'
                    : 'warning'
                }`}
                data-testid="gate-transcript-diagnostic-banner"
                role="status"
              >
                <strong>
                  {data.error_code
                    ? `Diagnostic (${data.error_code}):`
                    : `Outcome (${data.outcome_status}${data.is_partial ? ', partial' : ''}):`}
                </strong>{' '}
                <span>{diagnosticText}</span>
              </div>
            )}

            {showVerdictDiff && preVerdict && finalVerdict && (
              <div
                className="gate-transcript-verdict-diff"
                data-testid="gate-transcript-verdict-diff"
              >
                <strong>Verdict Shift:</strong>{' '}
                <span>
                  Pre-final {preVerdict.decision ?? 'unknown'}
                  {preVerdict.grade ? ` (Grade ${preVerdict.grade})` : ''} -&gt; Final{' '}
                  {finalVerdict.decision ?? 'unknown'}
                  {finalVerdict.grade ? ` (Grade ${finalVerdict.grade})` : ''}
                </span>
              </div>
            )}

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
                  {data.tool_call_count} calls /{' '}
                  {llmTurns !== null
                    ? `${String(llmTurns)} LLM turns (${String(data.messages.length)} msgs)`
                    : `${String(data.turn_count)} turns`}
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

            <div
              className="gate-transcript-budget-header"
              data-testid="gate-transcript-budget-header"
            >
              <span className="gate-transcript-budget-pill">
                {llmTurns !== null
                  ? `${String(llmTurns)} LLM turns / ${String(data.messages.length)} msgs`
                  : `${String(data.turn_count)} turns / ${String(data.messages.length)} msgs`}
              </span>
              {typeof effCtx === 'number' && (
                <span className="gate-transcript-budget-pill">
                  Ctx Window: {effCtx.toLocaleString()}
                </span>
              )}
              {typeof effOut === 'number' && (
                <span className="gate-transcript-budget-pill">
                  Max Output: {effOut.toLocaleString()}
                </span>
              )}
              {typeof watermark === 'number' && (
                <span className="gate-transcript-budget-pill">
                  Watermark: {watermark.toLocaleString()}
                </span>
              )}
              {compression?.hasCompression && (
                <span className="gate-transcript-budget-pill gate-transcript-budget-pill--warn">
                  Compressed {compression.compressedMessages} msgs / Evicted{' '}
                  {compression.evictedImages} images
                </span>
              )}
              {data.harness_metadata.legacy_turn_cap_stripped && (
                <span className="gate-transcript-budget-pill">Legacy turn cap stripped</span>
              )}
              {safeProofReceipt && (
                <LemmaProofReceiptChip
                  receipt={safeProofReceipt}
                  surface="gate-transcript"
                  expanded={lemmaCalloutOpen}
                  onExpandedChange={setLemmaCalloutOpen}
                  renderTriggerOnly={true}
                />
              )}
            </div>

            {safeProofReceipt && lemmaCalloutOpen && (
              <GateTranscriptLemmaCallout receipt={safeProofReceipt} />
            )}

            <div className="gate-transcript-toolbar">
              <div className="gate-transcript-tabs" role="tablist" aria-label="Transcript views">
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === 'all'}
                  className={`gate-transcript-tab${activeTab === 'all' ? ' gate-transcript-tab--active' : ''}`}
                  data-testid="transcript-tab-all"
                  onClick={() => {
                    setActiveTab('all');
                  }}
                >
                  All
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === 'timeline'}
                  className={`gate-transcript-tab${activeTab === 'timeline' ? ' gate-transcript-tab--active' : ''}`}
                  data-testid="transcript-tab-timeline"
                  onClick={() => {
                    setActiveTab('timeline');
                  }}
                >
                  Timeline
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === 'errors'}
                  className={`gate-transcript-tab${activeTab === 'errors' ? ' gate-transcript-tab--active' : ''}`}
                  data-testid="transcript-tab-errors"
                  onClick={() => {
                    setActiveTab('errors');
                  }}
                >
                  Errors / Truncated ({filteredErrors.tools.length + filteredErrors.msgs.length})
                </button>
              </div>

              <div className="gate-transcript-actions">
                {data.tool_calls.length > 0 && (
                  <button
                    type="button"
                    className="gate-transcript-action-btn"
                    data-testid="transcript-expand-all-btn"
                    onClick={toggleAllCalls}
                  >
                    {allExpanded ? 'Collapse All' : 'Expand All'}
                  </button>
                )}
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
            </div>

            {activeTab === 'all' && (
              <>
                {data.tool_calls.length > 0 && (
                  <section className="gate-transcript-section">
                    <h3 className="gate-transcript-section__title">
                      Tool Calls ({data.tool_calls.length})
                    </h3>
                    <div className="gate-transcript-tool-list">
                      {data.tool_calls.map((tc, idx) => {
                        const key = `${tc.call_id}-${String(idx)}`;
                        return (
                          <ToolCallCard
                            key={key}
                            call={tc}
                            expanded={Boolean(expandedByKey[key])}
                            onToggle={() => {
                              setExpandedByKey((prev) => ({
                                ...prev,
                                [key]: !prev[key],
                              }));
                            }}
                          />
                        );
                      })}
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
                        <MessageCard
                          key={`${msg.role}-${String(msg.turn_index)}-${String(idx)}`}
                          msg={msg}
                          idx={idx}
                        />
                      ))}
                    </div>
                  </section>
                )}
              </>
            )}

            {activeTab === 'timeline' && (
              <section className="gate-transcript-section" data-testid="transcript-timeline-view">
                <h3 className="gate-transcript-section__title">
                  Chronological Timeline ({timelineItems.length})
                </h3>
                {timelineItems.length === 0 ? (
                  <div className="gate-transcript-empty-filter">
                    No turns or tool calls recorded.
                  </div>
                ) : (
                  <div className="gate-transcript-tool-list">
                    {timelineItems.map((item) => {
                      if (item.kind === 'msg') {
                        return (
                          <MessageCard
                            key={`tl-msg-${String(item.idx)}`}
                            msg={item.msg}
                            idx={item.idx}
                          />
                        );
                      }
                      const key = `${item.call.call_id}-${String(item.idx)}`;
                      return (
                        <ToolCallCard
                          key={`tl-tool-${key}`}
                          call={item.call}
                          expanded={Boolean(expandedByKey[key])}
                          onToggle={() => {
                            setExpandedByKey((prev) => ({
                              ...prev,
                              [key]: !prev[key],
                            }));
                          }}
                        />
                      );
                    })}
                  </div>
                )}
              </section>
            )}

            {activeTab === 'errors' && (
              <section className="gate-transcript-section" data-testid="transcript-errors-view">
                <h3 className="gate-transcript-section__title">
                  Errors &amp; Truncated Outputs (
                  {filteredErrors.tools.length + filteredErrors.msgs.length})
                </h3>
                {filteredErrors.tools.length === 0 && filteredErrors.msgs.length === 0 ? (
                  <div className="gate-transcript-empty-filter">
                    No errors or truncated tool outputs recorded.
                  </div>
                ) : (
                  <div className="gate-transcript-tool-list">
                    {filteredErrors.tools.map(({ call, idx }) => {
                      const key = `${call.call_id}-${String(idx)}`;
                      return (
                        <ToolCallCard
                          key={`err-tool-${key}`}
                          call={call}
                          expanded={Boolean(expandedByKey[key])}
                          onToggle={() => {
                            setExpandedByKey((prev) => ({
                              ...prev,
                              [key]: !prev[key],
                            }));
                          }}
                        />
                      );
                    })}
                    {filteredErrors.msgs.map(({ msg, idx }) => (
                      <MessageCard
                        key={`err-msg-${String(idx)}`}
                        msg={msg}
                        idx={idx}
                      />
                    ))}
                  </div>
                )}
              </section>
            )}
          </div>
        )}
      </div>
    </div>
  );

  return createPortal(modalNode, document.body);
}
