// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useState, useEffect, type JSX } from 'react';
import {
  validateAgentDefinition,
  type AgentDefinitionResponse,
  type AgentValidationResponse,
} from './agentDefinitionsApi';

interface AgentValidationModalProps {
  isOpen: boolean;
  onClose: () => void;
  agent: AgentDefinitionResponse | null;
}

function AgentValidationContent({
  onClose,
  agent,
}: {
  onClose: () => void;
  agent: AgentDefinitionResponse;
}): JSX.Element {
  const [result, setResult] = useState<AgentValidationResponse | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [runCounter, setRunCounter] = useState<number>(0);

  useEffect(() => {
    const controller = new AbortController();

    async function runVal() {
      try {
        const res = await validateAgentDefinition(agent.id, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setResult(res);
      } catch (err: unknown) {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : 'Validation failed');
      } finally {
        if (!controller.signal.aborted) {
          setIsLoading(false);
        }
      }
    }

    void runVal();

    return () => {
      controller.abort();
    };
  }, [agent.id, runCounter]);

  const handleRerun = () => {
    setIsLoading(true);
    setError(null);
    setResult(null);
    setRunCounter((c) => c + 1);
  };

  const toolCallsCount = result?.tool_calls_count ?? 0;
  const canaryVerified = result?.canary_verified === true;
  const sessionKilledCleanly = result?.session_killed_cleanly === true;
  const isPass =
    result !== null &&
    result.valid &&
    canaryVerified &&
    toolCallsCount === 1 &&
    sessionKilledCleanly;

  return (
    <div className="kb-modal-card kb-validation-modal-card">
      <div className="kb-modal-header">
        <h2 id="agent-val-title">Test Validation: {agent.display_name}</h2>
        <button
          type="button"
          className="kb-btn kb-btn-secondary"
          onClick={onClose}
          aria-label="Close dialog"
          data-testid="close-validation-modal-btn"
        >
          ✕
        </button>
      </div>

      <div className="kb-validation-modal-body">
        <p className="kb-agent-studio-subtitle">
          Executing live canary probe (<code>kanban-agent validate-tool-call</code>) for{' '}
          <code>@{agent.slug}</code> using single tool <code>kanban_validation_ping</code> with zero
          workspace data access and immediate session kill.
        </p>

        {error && (
          <div className="kb-form-hint kb-validation-error-banner" data-testid="validation-error">
            {error}
          </div>
        )}

        {isLoading ? (
          <div
            className="kb-loading-state kb-validation-loading-state"
            data-testid="validation-loading"
          >
            Running kanban-agent validate-tool-call (canary tool probe)...
          </div>
        ) : result ? (
          <>
            <div className="kb-validation-summary-card" data-testid="validation-summary">
              <div>
                <span
                  className={`kb-verdict-badge ${
                    isPass ? 'kb-verdict-badge--success' : 'kb-verdict-badge--error'
                  }`}
                  data-testid="validation-verdict-badge"
                >
                  {isPass
                    ? '✓ PASS (Tool Call Verified)'
                    : `✗ FAIL (Exit ${String(result.exit_code)})`}
                </span>
                <div className="kb-validation-status-meta">
                  Status: <strong>{result.status}</strong>
                </div>
              </div>

              <div className="kb-validation-metrics-col">
                <div>
                  Latency: <strong>{result.latency_ms.toFixed(1)} ms</strong>
                </div>
                <div>
                  Tokens:{' '}
                  <strong>
                    {String(result.tokens_in)} in / {String(result.tokens_out)} out
                  </strong>
                </div>
              </div>
            </div>

            <div className="kb-validation-pills" data-testid="validation-summary-pills">
              <span
                className={`kb-validation-pill ${
                  toolCallsCount === 1 ? 'kb-validation-pill--ok' : 'kb-validation-pill--fail'
                }`}
                data-testid="validation-pill-tool-calls"
              >
                Tool Calls: {String(toolCallsCount)}/1
              </span>
              <span
                className={`kb-validation-pill ${
                  canaryVerified ? 'kb-validation-pill--ok' : 'kb-validation-pill--fail'
                }`}
                data-testid="validation-pill-canary"
              >
                Canary: {canaryVerified ? 'Verified' : 'Failed'}
              </span>
              <span
                className={`kb-validation-pill ${
                  sessionKilledCleanly ? 'kb-validation-pill--ok' : 'kb-validation-pill--fail'
                }`}
                data-testid="validation-pill-termination"
              >
                Session Termination: {sessionKilledCleanly ? 'Killed Cleanly' : 'Unclean / Timed Out'}
              </span>
            </div>

            {!isPass && (result.error_code ?? result.remediation_hint) && (
              <div
                className="kb-validation-remediation-box"
                role="status"
                data-testid="validation-remediation-box"
              >
                {result.error_code && (
                  <div className="kb-validation-remediation-code">
                    Error Code: <code>{result.error_code}</code>
                  </div>
                )}
                {result.remediation_hint && (
                  <div className="kb-validation-remediation-hint">{result.remediation_hint}</div>
                )}
              </div>
            )}

            <div className="kb-form-group">
              <label className="kb-form-label">Forensic 4-Section Validation Report</label>
              <pre className="kb-validation-report" data-testid="validation-report-output">
                {result.report_text}
              </pre>
            </div>
          </>
        ) : null}
      </div>

      <div className="kb-modal-footer">
        <button
          type="button"
          className="kb-btn kb-btn-secondary"
          onClick={handleRerun}
          disabled={isLoading}
          data-testid="rerun-validation-btn"
        >
          Re-run Probe
        </button>
        <button
          type="button"
          className="kb-btn kb-btn-primary"
          onClick={onClose}
          data-testid="dismiss-validation-btn"
        >
          Done
        </button>
      </div>
    </div>
  );
}

export function AgentValidationModal({
  isOpen,
  onClose,
  agent,
}: AgentValidationModalProps): JSX.Element | null {
  if (!isOpen || !agent) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="agent-val-title"
      className="kb-modal-backdrop"
      data-testid="agent-validation-modal"
    >
      <AgentValidationContent
        key={agent.id}
        onClose={onClose}
        agent={agent}
      />
    </div>
  );
}
