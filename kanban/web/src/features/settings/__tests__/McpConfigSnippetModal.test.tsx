// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import React from 'react';
import { McpConfigSnippetModal } from '../McpConfigSnippetModal';

describe('McpConfigSnippetModal direct unit tests', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('renders fallback placeholder when rawKey is not provided', () => {
    const handleClose = vi.fn();
    render(
      <McpConfigSnippetModal
        surface="agent"
        workspaceSlug="kanban"
        projectKey="KANBA"
        rawKey={undefined}
        onClose={handleClose}
      />,
    );

    const snippet = screen.getByTestId('snippet-code-box');
    expect(snippet.textContent).toContain('<your-mcp-key>');
    expect(screen.queryByTestId('raw-key-banner')).toBeNull();
  });

  it('handles backdrop click, escape key, and modal click', () => {
    const handleClose = vi.fn();
    render(
      <McpConfigSnippetModal
        surface="agent"
        workspaceSlug="kanban"
        projectKey="KANBA"
        rawKey="kb_agt_test_key"
        onClose={handleClose}
      />,
    );

    // Clicking child card should NOT trigger onClose
    const modalCard = screen.getByTestId('mcp-snippet-modal');
    fireEvent.click(modalCard);
    expect(handleClose).not.toHaveBeenCalled();

    // Non-escape key should NOT trigger onClose
    fireEvent.keyDown(window, { key: 'Enter' });
    expect(handleClose).not.toHaveBeenCalled();

    // Escape key triggers onClose
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(handleClose).toHaveBeenCalledTimes(1);

    // Clicking backdrop directly triggers onClose
    const backdrop = screen.getByTestId('mcp-snippet-modal-backdrop');
    fireEvent.click(backdrop);
    expect(handleClose).toHaveBeenCalledTimes(2);
  });

  it('handles clipboard copy and tabs/url scopes cleanly', async () => {
    const handleClose = vi.fn();
    const writeTextMock = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, {
      clipboard: {
        writeText: writeTextMock,
      },
    });

    render(
      <McpConfigSnippetModal
        surface="agent"
        workspaceSlug="kanban"
        projectKey="KANBA"
        rawKey="kb_agt_test_key"
        onClose={handleClose}
      />,
    );

    // Switch tabs
    fireEvent.click(screen.getByTestId('tab-antigravity'));
    const snippetBox = screen.getByTestId('snippet-code-box');
    expect(snippetBox.textContent).toContain('serverUrl');
    expect(snippetBox.textContent).toContain('headers');
    expect(snippetBox.textContent).toContain('agy mcp add --header');

    fireEvent.click(screen.getByTestId('tab-claude'));
    expect(screen.getByTestId('snippet-code-box').textContent).toContain('claude mcp add');

    fireEvent.click(screen.getByTestId('tab-cursor'));
    expect(screen.getByTestId('snippet-code-box').textContent).toContain('"url":');

    fireEvent.click(screen.getByTestId('tab-gemini'));
    expect(screen.getByTestId('snippet-code-box').textContent).toContain('"url":');
    expect(screen.getByTestId('snippet-code-box').textContent).toContain('gemini mcp add --transport http');

    fireEvent.click(screen.getByTestId('tab-antigravity'));
    expect(screen.getByTestId('snippet-code-box').textContent).toContain('serverUrl');
    expect(screen.getByTestId('snippet-code-box').textContent).toContain('agy mcp add --header');

    fireEvent.click(screen.getByTestId('tab-claude'));
    expect(screen.getByTestId('snippet-code-box').textContent).toContain('"type": "http"');

    fireEvent.click(screen.getByTestId('tab-codex'));
    expect(screen.getByTestId('snippet-code-box').textContent).toContain('codex mcp add');

    fireEvent.click(screen.getByTestId('tab-oauth'));
    expect(screen.getByTestId('snippet-code-box').textContent).toContain('OAuth 2.1');

    // Switch url scope
    const urlSelect = screen.getByTestId('url-scope-select');
    fireEvent.change(urlSelect, { target: { value: 'global' } });
    fireEvent.change(urlSelect, { target: { value: 'workspace' } });
    fireEvent.change(urlSelect, { target: { value: 'project' } });

    // Copy buttons
    fireEvent.click(screen.getByTestId('copy-key-button'));
    expect(writeTextMock).toHaveBeenCalledWith('kb_agt_test_key');
    await waitFor(() => {
      expect(screen.getByTestId('copy-key-button').textContent).toBe('Copied!');
    });

    fireEvent.click(screen.getByTestId('copy-snippet-button'));
    expect(writeTextMock).toHaveBeenCalledTimes(2);
    await waitFor(() => {
      expect(screen.getByTestId('copy-snippet-button').textContent).toBe('Copied!');
    });

    // Clipboard copy error fallback
    const writeErrorMock = vi.fn().mockRejectedValue(new Error('copy denied'));
    Object.assign(navigator, {
      clipboard: {
        writeText: writeErrorMock,
      },
    });
    fireEvent.click(screen.getByTestId('copy-key-button'));
  });

  it('renders dynamic projectKey in snippet URLs and omits hardcoded KANBA fallback', () => {
    const handleClose = vi.fn();
    const { unmount } = render(
      <McpConfigSnippetModal
        surface="agent"
        workspaceSlug="engineering"
        projectKey="OPS"
        rawKey="kb_ops_key"
        onClose={handleClose}
      />,
    );

    const snippetBox = screen.getByTestId('snippet-code-box');
    expect(snippetBox.textContent).toContain('/mcp/agent/w/engineering/p/OPS');
    expect(snippetBox.textContent).not.toContain('KANBA');
    unmount();

    // When projectKey is omitted / empty
    render(
      <McpConfigSnippetModal
        surface="agent"
        workspaceSlug="engineering"
        rawKey="kb_anon_key"
        onClose={handleClose}
      />,
    );

    const anonBox = screen.getByTestId('snippet-code-box');
    expect(anonBox.textContent).not.toContain('KANBA');
    expect(anonBox.textContent).toContain('/mcp/agent/w/engineering');
  });

  it('renders recommended agent skills callout and copies skill prompt', async () => {
    const handleClose = vi.fn();
    const writeTextMock = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, {
      clipboard: {
        writeText: writeTextMock,
      },
    });

    render(
      <McpConfigSnippetModal
        surface="agent"
        workspaceSlug="kanban"
        projectKey="KANBA"
        rawKey="kb_agt_test_key"
        onClose={handleClose}
      />,
    );

    const callout = screen.getByTestId('mcp-llms-txt-callout');
    expect(callout).toBeDefined();
    expect(callout.textContent).toContain('Recommended Agent Skills');
    expect(callout.querySelector('a')?.getAttribute('href')).toBe('/llms.txt');

    const copyPromptBtn = screen.getByTestId('mcp-copy-llms-prompt-btn');
    expect(copyPromptBtn).toBeDefined();
    fireEvent.click(copyPromptBtn);
    await waitFor(() => {
      expect(screen.getByText('Copied Prompt!')).toBeDefined();
    });

    expect(writeTextMock).toHaveBeenCalledWith(
      expect.stringContaining("/llms.txt, learn 👍kanban's ticket workflow"),
    );
  });
});
