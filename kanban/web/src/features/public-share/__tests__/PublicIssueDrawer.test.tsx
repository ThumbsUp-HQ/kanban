// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import fs from 'node:fs';
import path from 'node:path';
import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { PublicIssueDrawer } from '../PublicIssueDrawer';
import { SafeMarkdownPreview } from '../../activity/SafeMarkdownPreview';
import type { PublicShareIssueSummary, PublicShareMetadataPolicy } from '../publicShareApi';

const FULL_POLICY: PublicShareMetadataPolicy = {
  show_descriptions: true,
  show_fields: true,
  show_assignees: true,
  show_comments: true,
  show_reactions: true,
  show_history: true,
  show_attachments: true,
};

const RICH_ISSUE: PublicShareIssueSummary = {
  key: 'KAN-883',
  sequence_id: 883,
  summary:
    'SuperLongUnbrokenProjectWorkItemSummaryTokenWithoutSpaces_1234567890_ABCDEFGHIJKLMNOPQRST',
  description_markdown: [
    '# Layout Regression Check',
    '',
    'See [documentation](https://example.com/docs/public-share-viewport) and `inline_token_that_is_very_long_without_spaces`.',
    '',
    '```ts',
    'const veryLongSingleLineCodeToken = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";',
    '```',
    '',
    '| Col1 | Col2 | Col3 | Col4 | Col5 |',
    '| :--- | :--- | :--- | :--- | :--- |',
    '| alpha | beta | gamma | delta | epsilon |',
    '',
    '![diagram](attachment://att_11111111-1111-1111-1111-111111111111)',
  ].join('\n'),
  state: {
    id: 'st-started',
    name: 'In Progress',
    state_group: 'started',
    emoji: '🚧',
    color_hex: '#f59e0b',
    sort_order: 20,
    is_default: false,
  },
  priority: {
    id: 'pr-high',
    slug: 'high',
    label: 'High',
    emoji: '⚡',
    color_hex: '#dc2626',
    sort_order: 20,
    is_default: false,
  },
  labels: [{ id: 'lbl-1', name: 'public-share', color_hex: '#2563eb', exclusive_group: null }],
  assignees: [{ display_name: 'External Reviewer', kind: 'external' }],
  cycle_id: 'cyc-1',
  cycle_name: 'Sprint 42',
  module_ids: ['mod-1'],
  module_names: ['Public Viewer'],
  parent_issue_key: 'KAN-100',
  start_date: '2026-12-01',
  due_date: '2026-12-28',
  board_rank: 'a0',
  custom_fields: [
    {
      slug: 'notes',
      name: 'Notes',
      output_format: 'text',
      value: 'UnbrokenCustomFieldValue_0123456789_ABCDEFGHIJKLMNOPQRSTUVWXYZ',
    },
  ],
  created_at: '2026-12-01T10:00:00Z',
  updated_at: '2026-12-06T12:00:00Z',
};

function renderWithQuery(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe('PublicIssueDrawer & SafeMarkdownPreview layout contracts (KAN-883)', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('maintains valid aria-labelledby during loading, not-found, network-error fallback, and loaded states', async () => {
    let resolveIssue!: (res: Response) => void;
    const pendingIssue = new Promise<Response>((resolve) => {
      resolveIssue = resolve;
    });

    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.endsWith('/issues/KAN-883')) {
        return pendingIssue;
      }
      return Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 }));
    });

    const onClose = vi.fn();
    const onShareRevoked = vi.fn();
    const { rerender } = renderWithQuery(
      <PublicIssueDrawer
        token="shr_test"
        issueKey="KAN-883"
        policy={FULL_POLICY}
        onClose={onClose}
        onShareRevoked={onShareRevoked}
      />,
    );

    const dialog = screen.getByTestId('public-issue-drawer');
    const labelledId = dialog.getAttribute('aria-labelledby');
    expect(labelledId).toBe('public-issue-drawer-title');
    // Loading state still satisfies aria-labelledby
    expect(document.getElementById('public-issue-drawer-title')?.textContent).toContain('KAN-883');

    // Keyboard-focusable scroll container
    const contentEl = dialog.querySelector('.kb-public-drawer__content');
    expect(contentEl?.getAttribute('tabindex')).toBe('0');

    // Resolve issue and verify heading updates cleanly with zero inline styles on drawer/markdown
    resolveIssue(new Response(JSON.stringify(RICH_ISSUE), { status: 200 }));
    await waitFor(() => {
      expect(document.getElementById('public-issue-drawer-title')?.textContent).toBe(
        RICH_ISSUE.summary,
      );
    });
    expect(
      dialog.querySelector('.kb-public-drawer__markdown')?.className,
    ).toContain('safe-md-preview');
    expect(
      dialog.querySelectorAll('[style]:not(.media-viewport__img)').length,
    ).toBe(0);

    // Clicking inside drawer content does not trigger backdrop close; clicking backdrop does
    fireEvent.mouseDown(dialog);
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.mouseDown(screen.getByTestId('public-issue-drawer-backdrop'));
    expect(onClose).toHaveBeenCalledTimes(1);

    // Switch to missing key returning 404 -> valid aria-labelledby on not-found
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.endsWith('/issues/KAN-404')) {
        return Promise.resolve(new Response('{}', { status: 404 }));
      }
      return Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 }));
    });
    const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    rerender(
      <QueryClientProvider client={qc2}>
        <PublicIssueDrawer
          token="shr_test"
          issueKey="KAN-404"
          policy={FULL_POLICY}
          onClose={onClose}
          onShareRevoked={onShareRevoked}
        />
      </QueryClientProvider>,
    );
    expect(await screen.findByTestId('public-issue-drawer-not-found')).toBeDefined();
    expect(document.getElementById('public-issue-drawer-title')?.textContent).toContain('KAN-404');

    // Non-404 detail fetch failure still keeps valid aria-labelledby fallback heading
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.endsWith('/issues/KAN-500')) {
        return Promise.resolve(new Response('{}', { status: 500 }));
      }
      return Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 }));
    });
    rerender(
      <QueryClientProvider client={qc2}>
        <PublicIssueDrawer
          token="shr_test"
          issueKey="KAN-500"
          policy={FULL_POLICY}
          onClose={onClose}
          onShareRevoked={onShareRevoked}
        />
      </QueryClientProvider>,
    );
    await waitFor(() => {
      expect(document.getElementById('public-issue-drawer-title')?.textContent).toContain('KAN-500');
    });
  });

  it('calls onShareRevoked when initialIssue exists and detail fetch returns 404', async () => {
    vi.spyOn(window, 'fetch').mockResolvedValue(new Response('{}', { status: 404 }));
    const onShareRevoked = vi.fn();

    renderWithQuery(
      <PublicIssueDrawer
        token="shr_revoked"
        issueKey="KAN-883"
        initialIssue={RICH_ISSUE}
        policy={{ ...FULL_POLICY, show_comments: false, show_history: false }}
        onClose={vi.fn()}
        onShareRevoked={onShareRevoked}
      />,
    );

    await waitFor(() => {
      expect(onShareRevoked).toHaveBeenCalledTimes(1);
    });
  });

  it('SafeMarkdownPreview retains safe-md-preview class when custom className is supplied', () => {
    const { container } = renderWithQuery(
      <SafeMarkdownPreview markdown="[link](https://example.com)" className="custom-md-host" />,
    );
    const root = container.firstElementChild;
    expect(root?.className).toContain('safe-md-preview');
    expect(root?.className).toContain('custom-md-host');
  });

  it('verifies SafeMarkdownPreview.css and PublicIssueDrawer.css enforce viewport locks, overflow wrapping, and tablet/mobile breakpoints', () => {
    const safeMdCss = fs.readFileSync(
      path.resolve(__dirname, '../../activity/SafeMarkdownPreview.css'),
      'utf-8',
    );
    const drawerCss = fs.readFileSync(
      path.resolve(__dirname, '../PublicIssueDrawer.css'),
      'utf-8',
    );

    expect(safeMdCss).toContain('.safe-md__code-block');
    expect(safeMdCss).toContain('max-width: 100%');
    expect(safeMdCss).toContain('overflow-x: auto');
    expect(safeMdCss).toContain('width: max-content');
    expect(safeMdCss).toContain('min-width: 100%');
    expect(safeMdCss).toContain('[data-theme="dark"] .safe-md__link');
    expect(safeMdCss).toContain('--kb-color-primary-light');

    expect(drawerCss).toContain('width: min(920px, 100%)');
    expect(drawerCss).toContain('height: 100dvh');
    expect(drawerCss).toContain('max-height: 100dvh');
    expect(drawerCss).toContain('flex: 1 1 0%');
    expect(drawerCss).toContain('scrollbar-gutter: stable');
    expect(drawerCss).toContain('@media (max-width: 899px)');
    expect(drawerCss).toContain('grid-template-columns: minmax(0, 1fr)');
    expect(drawerCss).toContain('env(safe-area-inset-bottom');
    expect(drawerCss).toContain('overflow-wrap: anywhere');
  });
});
