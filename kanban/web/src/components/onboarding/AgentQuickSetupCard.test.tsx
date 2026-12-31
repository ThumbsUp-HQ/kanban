// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import React from 'react';
import {
  AgentQuickSetupCard,
  CANONICAL_AGENT_SETUP_PROMPT,
  MANUAL_SETUP_TOKEN_CMD,
} from './AgentQuickSetupCard';

describe('AgentQuickSetupCard (KAN-853)', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    Object.defineProperty(window, 'isSecureContext', {
      value: true,
      configurable: true,
      writable: true,
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('renders canonical 38-word wrapped prompt (<=77 chars/line) with zero inline styles', () => {
    const { container } = render(<AgentQuickSetupCard variant="hero" origin="http://localhost:8080" />);

    expect(screen.getByTestId('agent-quick-setup-card')).toBeDefined();
    expect(screen.queryByTestId('setup-recovery-signin-link')).toBeNull();

    const promptLines = CANONICAL_AGENT_SETUP_PROMPT.split('\n');
    expect(promptLines.every((line) => line.length <= 77)).toBe(true);
    expect(CANONICAL_AGENT_SETUP_PROMPT.split(/\s+/).length).toBe(38);

    const pre = screen.getByTestId('agent-quick-setup-prompt');
    expect(pre.textContent).toBe(CANONICAL_AGENT_SETUP_PROMPT);
    const reconfigureHint = screen.getByTestId('agent-quick-setup-reconfigure-hint');
    expect(reconfigureHint.textContent).toContain('Levels 1-4');
    expect(reconfigureHint.textContent).toContain('point me at /llms.txt at any time to reconfigure');
    expect(reconfigureHint.textContent).not.toContain('at anytime');
    expect(container.querySelector('[style]')).toBeNull();
  });

  it('copies prompt to clipboard, announces status via aria-live, and resets label after timeout', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const writeTextSpy = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: writeTextSpy },
      configurable: true,
      writable: true,
    });

    render(<AgentQuickSetupCard variant="setup-recovery" origin="http://localhost:8080" />);

    const copyBtn = screen.getByTestId('agent-quick-setup-copy-btn');
    fireEvent.click(copyBtn);

    await waitFor(() => {
      expect(writeTextSpy).toHaveBeenCalledWith(CANONICAL_AGENT_SETUP_PROMPT);
      expect(copyBtn.textContent).toContain('Copied!');
      expect(screen.getByText('Agent setup prompt copied to clipboard.')).toBeDefined();
    });

    act(() => {
      vi.advanceTimersByTime(2600);
    });
    expect(copyBtn.textContent).toContain('Copy prompt');
  });

  it('surfaces Copy failed status when clipboard and execCommand fallback fail on plain HTTP', async () => {
    Object.defineProperty(window, 'isSecureContext', {
      value: false,
      configurable: true,
      writable: true,
    });
    // eslint-disable-next-line @typescript-eslint/no-deprecated
    document.execCommand = vi.fn().mockReturnValue(false);

    render(<AgentQuickSetupCard variant="setup-recovery" origin="http://localhost:8080" />);

    const copyBtn = screen.getByTestId('agent-quick-setup-copy-btn');
    fireEvent.click(copyBtn);
    await waitFor(() => {
      expect(copyBtn.textContent).toContain('Copy failed');
      expect(screen.getByText(/Clipboard copy failed/i)).toBeDefined();
    });
  });

  it('supports WAI-ARIA roving keyboard navigation and manual recovery token command tab', async () => {
    const writeTextSpy = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: writeTextSpy },
      configurable: true,
      writable: true,
    });

    const onNavigate = vi.fn();
    render(
      <AgentQuickSetupCard
        variant="setup-recovery"
        origin="http://127.0.0.1:8080/"
        onNavigate={onNavigate}
      />,
    );

    const agentTab = screen.getByTestId('agent-setup-tab-agent');
    const manualTab = screen.getByTestId('agent-setup-tab-manual');

    expect(agentTab.getAttribute('aria-selected')).toBe('true');
    expect(manualTab.getAttribute('aria-selected')).toBe('false');

    const tablist = screen.getByRole('tablist', { name: /Setup mode/i });
    agentTab.focus();
    fireEvent.keyDown(tablist, { key: 'ArrowRight' });

    await waitFor(() => {
      expect(manualTab.getAttribute('aria-selected')).toBe('true');
      expect(screen.getByTestId('setup-manual-token-cmd').textContent).toBe(
        MANUAL_SETUP_TOKEN_CMD,
      );
    });

    const manualCopyBtn = screen.getByTestId('setup-manual-copy-btn');
    fireEvent.click(manualCopyBtn);

    await waitFor(() => {
      expect(writeTextSpy).toHaveBeenCalledWith(
        `printf 'http://127.0.0.1:8080/setup?token=%s\\n' "$(${MANUAL_SETUP_TOKEN_CMD})"`,
      );
      expect(manualCopyBtn.textContent).toContain('Copied!');
    });

    fireEvent.keyDown(tablist, { key: 'Home' });
    await waitFor(() => {
      expect(agentTab.getAttribute('aria-selected')).toBe('true');
    });

    const signinLink = screen.getByTestId('setup-recovery-signin-link');
    expect(signinLink.getAttribute('href')).toBe('/login');
    fireEvent.click(signinLink);
    expect(onNavigate).toHaveBeenCalledWith('/login');
  });

  it('handles manual copy failure and rapid repeated clicks without timer leaks', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    Object.defineProperty(window, 'isSecureContext', {
      value: false,
      configurable: true,
      writable: true,
    });
    // eslint-disable-next-line @typescript-eslint/no-deprecated
    document.execCommand = vi.fn().mockReturnValue(false);

    render(<AgentQuickSetupCard variant="setup-recovery" origin="http://localhost:8080" />);

    // Double-click prompt copy to exercise timer clear branch
    const copyBtn = screen.getByTestId('agent-quick-setup-copy-btn');
    fireEvent.click(copyBtn);
    fireEvent.click(copyBtn);
    await waitFor(() => {
      expect(copyBtn.textContent).toContain('Copy failed');
    });

    // Switch to manual tab and test failed + reset
    fireEvent.click(screen.getByTestId('agent-setup-tab-manual'));
    const manualCopyBtn = screen.getByTestId('setup-manual-copy-btn');
    fireEvent.click(manualCopyBtn);
    fireEvent.click(manualCopyBtn);

    await waitFor(() => {
      expect(manualCopyBtn.textContent).toContain('Copy failed');
      expect(screen.getByText(/Clipboard copy failed\. Copy the command manually\./i)).toBeDefined();
    });

    act(() => {
      vi.advanceTimersByTime(2600);
    });
    expect(manualCopyBtn.textContent).toContain('Copy command');
  });
});
