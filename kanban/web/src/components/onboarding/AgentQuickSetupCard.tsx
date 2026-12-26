// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useEffect, useRef, useState, type JSX } from 'react';
import { copyToClipboard } from '../../utils/clipboard';
import { handleRovingTablistKeyDown } from '../../utils/rovingTablist';
import './AgentQuickSetupCard.css';

export interface AgentQuickSetupCardProps {
  variant?: ('hero' | 'setup-recovery') | undefined;
  origin?: string | undefined;
  onNavigate?: ((url: string) => void) | undefined;
}

type SetupTab = 'agent' | 'manual';

export const CANONICAL_AGENT_SETUP_PROMPT = [
  'Goal: set up 👍kanban locally and hand control back to me. Read',
  'https://raw.githubusercontent.com/ThumbsUp-HQ/kanban/main/llms-setup.txt',
  'and execute one step at a time: start Docker, read',
  'http://localhost:8080/llms.txt, tailor my project and repo skills, then open',
  'the password and MCP token tabs.',
].join('\n');

export const MANUAL_SETUP_TOKEN_CMD =
  'docker exec thumbs-up-kanban cat /run/kanban/setup_token';

function buildManualSetupUrlCmd(origin: string): string {
  const cleanOrigin = origin.replace(/\/+$/, '');
  return `printf '${cleanOrigin}/setup?token=%s\\n' "$(${MANUAL_SETUP_TOKEN_CMD})"`;
}

export function AgentQuickSetupCard({
  variant = 'setup-recovery',
  origin,
  onNavigate,
}: AgentQuickSetupCardProps): JSX.Element {
  const resolvedOrigin =
    origin ??
    (typeof window !== 'undefined' && window.location.origin
      ? window.location.origin
      : 'http://localhost:8080');

  const [activeTab, setActiveTab] = useState<SetupTab>('agent');
  const [copyStatus, setCopyStatus] = useState<'idle' | 'copied' | 'failed'>('idle');
  const [manualCopyStatus, setManualCopyStatus] = useState<'idle' | 'copied' | 'failed'>('idle');
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const manualTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) {
        clearTimeout(timerRef.current);
      }
      if (manualTimerRef.current !== null) {
        clearTimeout(manualTimerRef.current);
      }
    };
  }, []);

  const handleCopyPrompt = async (): Promise<void> => {
    const ok = await copyToClipboard(CANONICAL_AGENT_SETUP_PROMPT);
    setCopyStatus(ok ? 'copied' : 'failed');
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
    }
    timerRef.current = setTimeout(() => {
      setCopyStatus('idle');
      timerRef.current = null;
    }, 2500);
  };

  const handleCopyManualCommand = async (): Promise<void> => {
    const ok = await copyToClipboard(buildManualSetupUrlCmd(resolvedOrigin));
    setManualCopyStatus(ok ? 'copied' : 'failed');
    if (manualTimerRef.current !== null) {
      clearTimeout(manualTimerRef.current);
    }
    manualTimerRef.current = setTimeout(() => {
      setManualCopyStatus('idle');
      manualTimerRef.current = null;
    }, 2500);
  };

  const isRecovery = variant === 'setup-recovery';
  const headingText = isRecovery
    ? 'Setup: Just copy it to your agent (or recover token)'
    : 'Setup: Just copy it to your agent';

  const copyLabel =
    copyStatus === 'copied'
      ? 'Copied!'
      : copyStatus === 'failed'
        ? 'Copy failed'
        : 'Copy prompt';

  const manualCopyLabel =
    manualCopyStatus === 'copied'
      ? 'Copied!'
      : manualCopyStatus === 'failed'
        ? 'Copy failed'
        : 'Copy command';

  return (
    <section
      className="kb-agent-quick-setup-card"
      data-testid="agent-quick-setup-card"
      aria-labelledby="agent-quick-setup-heading"
    >
      <div className="kb-agent-quick-setup-header">
        <h2 id="agent-quick-setup-heading" className="kb-agent-quick-setup-title">
          {headingText}
        </h2>
        <p className="kb-agent-quick-setup-subtitle">
          {isRecovery
            ? 'First-boot setup tokens are redacted from container logs and live only in /run/kanban/setup_token. Paste this prompt into your coding agent or print the URL manually.'
            : 'Paste one prompt into your coding agent to boot 👍kanban on 127.0.0.1:8080, tailor your project, and hand custody back to you in 2 browser tabs.'}
        </p>
      </div>

      <div
        className="kb-agent-quick-setup-tablist"
        role="tablist"
        aria-label="Setup mode"
        onKeyDown={handleRovingTablistKeyDown}
      >
        <button
          type="button"
          role="tab"
          id="agent-setup-tab-agent-btn"
          aria-controls="agent-setup-panel-agent"
          aria-selected={activeTab === 'agent'}
          tabIndex={activeTab === 'agent' ? 0 : -1}
          data-testid="agent-setup-tab-agent"
          className={`kb-agent-quick-setup-tab ${activeTab === 'agent' ? 'kb-agent-quick-setup-tab--active' : ''}`}
          onClick={() => {
            setActiveTab('agent');
          }}
        >
          1. Copy to Agent
        </button>
        <button
          type="button"
          role="tab"
          id="agent-setup-tab-manual-btn"
          aria-controls="agent-setup-panel-manual"
          aria-selected={activeTab === 'manual'}
          tabIndex={activeTab === 'manual' ? 0 : -1}
          data-testid="agent-setup-tab-manual"
          className={`kb-agent-quick-setup-tab ${activeTab === 'manual' ? 'kb-agent-quick-setup-tab--active' : ''}`}
          onClick={() => {
            setActiveTab('manual');
          }}
        >
          2. Manual Token Command
        </button>
      </div>

      {activeTab === 'agent' ? (
        <div
          role="tabpanel"
          id="agent-setup-panel-agent"
          aria-labelledby="agent-setup-tab-agent-btn"
          className="kb-agent-quick-setup-panel"
          data-testid="agent-setup-panel-agent"
        >
          <pre className="kb-agent-quick-setup-pre" data-testid="agent-quick-setup-prompt">
            <code>{CANONICAL_AGENT_SETUP_PROMPT}</code>
          </pre>
          <div className="kb-agent-quick-setup-actions">
            <button
              type="button"
              className="kb-agent-quick-setup-copy-btn"
              data-testid="agent-quick-setup-copy-btn"
              onClick={() => {
                void handleCopyPrompt();
              }}
            >
              <span className="kb-agent-quick-setup-copy-label">{copyLabel}</span>
            </button>
            <span role="status" aria-live="polite" className="sr-only">
              {copyStatus === 'copied'
                ? 'Agent setup prompt copied to clipboard.'
                : copyStatus === 'failed'
                  ? 'Clipboard copy failed. Select and copy the prompt manually.'
                  : ''}
            </span>
          </div>
        </div>
      ) : (
        <div
          role="tabpanel"
          id="agent-setup-panel-manual"
          aria-labelledby="agent-setup-tab-manual-btn"
          className="kb-agent-quick-setup-panel"
          data-testid="agent-setup-panel-manual"
        >
          <p className="kb-agent-quick-setup-hint">
            Read the single-use setup token inside the running container:
          </p>
          <pre className="kb-agent-quick-setup-pre">
            <code data-testid="setup-manual-token-cmd">{MANUAL_SETUP_TOKEN_CMD}</code>
          </pre>
          <p className="kb-agent-quick-setup-hint">
            Or print the full claim URL directly:
          </p>
          <pre className="kb-agent-quick-setup-pre">
            <code>{buildManualSetupUrlCmd(resolvedOrigin)}</code>
          </pre>
          <div className="kb-agent-quick-setup-actions">
            <button
              type="button"
              className="kb-agent-quick-setup-copy-btn"
              data-testid="setup-manual-copy-btn"
              onClick={() => {
                void handleCopyManualCommand();
              }}
            >
              <span className="kb-agent-quick-setup-copy-label">{manualCopyLabel}</span>
            </button>
            <span role="status" aria-live="polite" className="sr-only">
              {manualCopyStatus === 'copied'
                ? 'Manual setup command copied to clipboard.'
                : manualCopyStatus === 'failed'
                  ? 'Clipboard copy failed. Copy the command manually.'
                  : ''}
            </span>
          </div>
        </div>
      )}

      <p
        className="kb-agent-quick-setup-reconfigure-hint"
        data-testid="agent-quick-setup-reconfigure-hint"
      >
        Automation Levels 1-4: tell your agent &quot;point me at the llms.txt at anytime to
        reconfigure&quot; whenever you want to adjust skills, planning fan-out, or closing gates.
      </p>

      {isRecovery ? (
        <div className="kb-agent-quick-setup-footer">
          <a
            href="/login"
            className="kb-agent-quick-setup-signin-link"
            data-testid="setup-recovery-signin-link"
            onClick={(e) => {
              if (onNavigate) {
                e.preventDefault();
                onNavigate('/login');
              }
            }}
          >
            Already completed setup? Sign in -&gt;
          </a>
        </div>
      ) : null}
    </section>
  );
}
