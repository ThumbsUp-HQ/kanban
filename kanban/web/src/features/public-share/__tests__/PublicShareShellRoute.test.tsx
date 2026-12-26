// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import fs from 'node:fs';
import path from 'node:path';
import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { appRoutes } from '../../../app/routes';
import { ThemeProvider } from '../../../theme/ThemeProvider';
import { RealtimeProvider } from '../../../realtime/context';
import { isPublicPath } from '../../auth/useSessionGuard';
import {
  enqueueTelemetryEvent,
  getTelemetryQueueLengthForTesting,
  resetTelemetryClientForTesting,
} from '../../achievements/telemetryClient';
import {
  buildPublicShareAttachmentUrl,
  fetchPublicShareIssues,
  getPublicViewLabel,
  isViewAvailableInProjectFeatures,
  resolvePublicViewKeyFromSegment,
  type PublicShareManifestResponse,
  type PublicShareIssueSummary,
} from '../publicShareApi';

const SAMPLE_ISSUE: PublicShareIssueSummary = {
  key: 'KAN-42',
  sequence_id: 42,
  summary: 'Ship public read-only board viewer',
  description_markdown:
    'Architecture diagram: ![arch](attachment://att_00000000-0000-0000-0000-000000000099)\n\nSee [spec](attachment://att_00000000-0000-0000-0000-000000000099).',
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
  labels: [{ id: 'lbl-1', name: 'public', color_hex: '#2563eb', exclusive_group: null }],
  assignees: [{ display_name: 'Alice Eng', kind: 'member' }],
  cycle_id: 'cyc-1',
  cycle_name: 'Sprint 12',
  module_ids: ['mod-1'],
  module_names: ['Public Viewer'],
  parent_issue_key: 'KAN-1',
  start_date: '2026-12-01',
  due_date: '2026-12-15',
  board_rank: 'a0',
  custom_fields: [{ slug: 'release', name: 'Release', output_format: 'text', value: 'v2.4' }],
  created_at: '2026-12-01T10:00:00Z',
  updated_at: '2026-12-06T12:00:00Z',
};

function makeManifest(
  overrides: Partial<PublicShareManifestResponse> = {},
): PublicShareManifestResponse {
  return {
    project: {
      identifier: 'KAN',
      name: 'Kanban Platform',
      description_markdown: 'Public roadmap',
      icon_type: 'emoji',
      icon_emoji: '🚀',
      icon_url: null,
      workflow_states: [
        {
          id: 'st-todo',
          name: 'Todo',
          state_group: 'unstarted',
          emoji: '📋',
          color_hex: '#3b82f6',
          sort_order: 10,
          is_default: true,
        },
        {
          id: 'st-started',
          name: 'In Progress',
          state_group: 'started',
          emoji: '🚧',
          color_hex: '#f59e0b',
          sort_order: 20,
          is_default: false,
        },
      ],
      priorities: [SAMPLE_ISSUE.priority],
      labels: SAMPLE_ISSUE.labels,
    },
    share_name: 'Public Roadmap',
    default_view: 'board',
    shared_views: ['list', 'board'],
    metadata_policy: {
      show_descriptions: true,
      show_fields: true,
      show_assignees: false,
      show_comments: false,
      show_reactions: false,
      show_history: false,
      show_attachments: false,
    },
    ...overrides,
  };
}

function renderShareRouter(initialEntry: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(appRoutes, { initialEntries: [initialEntry] });
  const utils = render(
    <ThemeProvider>
      <QueryClientProvider client={queryClient}>
        <RealtimeProvider autoConnect={true}>
          <RouterProvider router={router} />
        </RealtimeProvider>
      </QueryClientProvider>
    </ThemeProvider>,
  );
  return { ...utils, router };
}

describe('PublicShareShellRoute & PublicIssueDrawer (KAN-605)', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    resetTelemetryClientForTesting();
    window.history.pushState({}, '', '/share/shr_valid_token');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.history.pushState({}, '', '/');
  });

  it('registers /share as a public route and suppresses telemetry beacons on /share/*', async () => {
    expect(isPublicPath('/share')).toBe(true);
    expect(isPublicPath('/share/shr_abc123/board')).toBe(true);
    expect(resolvePublicViewKeyFromSegment(null)).toBeNull();
    expect(resolvePublicViewKeyFromSegment('issues')).toBe('list');
    expect(resolvePublicViewKeyFromSegment('docs')).toBe('project_docs');
    expect(resolvePublicViewKeyFromSegment('stickies')).toBe('project_stickies');
    expect(resolvePublicViewKeyFromSegment('views')).toBe('saved_views');
    expect(resolvePublicViewKeyFromSegment('invalid')).toBeNull();
    expect(getPublicViewLabel('board')).toBe('Board');
    expect(isViewAvailableInProjectFeatures('list', null)).toBe(true);
    expect(isViewAvailableInProjectFeatures('board', undefined)).toBe(true);
    expect(isViewAvailableInProjectFeatures('board', { board: false })).toBe(false);
    expect(buildPublicShareAttachmentUrl('shr_abc', 'attachment://att_1234')).toBe(
      '/api/v1/public/shares/shr_abc/attachments/1234',
    );

    const fetchSpy = vi
      .spyOn(window, 'fetch')
      .mockResolvedValueOnce(new Response(JSON.stringify({ items: [], total: 0 }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ items: [], total: 0 }), { status: 200 }));
    await fetchPublicShareIssues('shr_abc', {
      stateId: 'st-1',
      stateIds: ['st-1', 'st-2'],
      stateGroups: 'actionable',
      q: 'roadmap',
      sort: 'priority',
      perLaneLimit: 50,
      cycleId: 'cyc-1',
      moduleId: 'mod-1',
      limit: 50,
      offset: 100,
    });
    expect(fetchSpy).toHaveBeenCalledWith(
      '/api/v1/public/shares/shr_abc/issues?state_id=st-1&state_ids=st-1%2Cst-2&state_groups=actionable&q=roadmap&sort=priority&per_lane_limit=50&cycle_id=cyc-1&module_id=mod-1&limit=50&offset=100',
      expect.objectContaining({ credentials: 'omit' }),
    );
    await fetchPublicShareIssues('shr_abc');
    expect(fetchSpy).toHaveBeenCalledWith(
      '/api/v1/public/shares/shr_abc/issues',
      expect.objectContaining({ credentials: 'omit' }),
    );

    enqueueTelemetryEvent({ event_kind: 'theme_dark' });
    expect(getTelemetryQueueLengthForTesting()).toBe(0);
  });

  it('redirects /share/:token to default_view, redirects unchecked views, renders clean read-only header, and makes zero auth/workspace calls', async () => {
    const manifest = makeManifest({
      default_view: 'board',
      shared_views: ['list', 'board'],
    });
    const requestedUrls: string[] = [];

    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      requestedUrls.push(url);
      if (url === '/api/v1/public/shares/shr_valid_token') {
        return Promise.resolve(
          new Response(JSON.stringify(manifest), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      if (url.startsWith('/api/v1/public/shares/shr_valid_token/issues')) {
        return Promise.resolve(
          new Response(JSON.stringify({ items: [SAMPLE_ISSUE], total: 1 }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    const { router } = renderShareRouter('/share/shr_valid_token');

    expect(await screen.findByTestId('public-board-view')).toBeDefined();
    expect(router.state.location.pathname).toBe('/share/shr_valid_token/board');

    // Clean 52px header assertions - zero authenticated shell chrome
    expect(screen.getByTestId('public-share-brand').textContent).toContain('👍kanban');
    expect(screen.getByTestId('public-share-project-name').textContent).toBe('Kanban Platform');
    expect(screen.getByTestId('public-share-project-key').textContent).toBe('KAN');
    expect(screen.getByTestId('public-share-readonly-badge').textContent).toContain(
      'Public Read-Only View',
    );
    expect(screen.getByTestId('public-view-switcher')).toBeDefined();
    expect(screen.getByTestId('public-share-theme-toggle')).toBeDefined();
    expect(screen.queryByTestId('topbar-new-issue-btn')).toBeNull();
    expect(screen.queryByTestId('topbar-system-search-trigger')).toBeNull();
    expect(screen.queryByTestId('topbar-avatar-button')).toBeNull();

    // Board cards strictly non-draggable
    const card = await screen.findByTestId('public-board-card-KAN-42');
    expect(card.getAttribute('draggable')).toBe('false');

    // Toggle dark theme in public header
    fireEvent.click(screen.getByTestId('public-theme-dark'));
    expect(document.documentElement.dataset.theme).toBe('dark');

    // Switch to List view via PublicViewSwitcher
    fireEvent.click(screen.getByTestId('public-view-tab-list'));
    expect(await screen.findByTestId('public-list-view')).toBeDefined();
    expect(router.state.location.pathname).toBe('/share/shr_valid_token/list');

    // Client-side search & state filter
    fireEvent.change(screen.getByTestId('public-issue-search-input'), {
      target: { value: 'nonexistent' },
    });
    expect(screen.getByText('No matching work items in this shared view.')).toBeDefined();
    fireEvent.change(screen.getByTestId('public-issue-search-input'), {
      target: { value: '' },
    });

    // Navigating to an unchecked view redirects cleanly back to default_view
    await router.navigate('/share/shr_valid_token/analytics');
    await waitFor(() => {
      expect(router.state.location.pathname).toBe('/share/shr_valid_token/board');
    });

    // Strictly ZERO authenticated API calls
    expect(requestedUrls.some((u) => u.includes('/api/v1/auth/me'))).toBe(false);
    expect(requestedUrls.some((u) => u.includes('/api/v1/auth/session'))).toBe(false);
    expect(requestedUrls.some((u) => u.includes('/api/v1/workspaces'))).toBe(false);
  });

  it('hides PublicViewSwitcher when only 1 view is enabled', async () => {
    const manifest = makeManifest({
      default_view: 'list',
      shared_views: ['list'],
    });
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url === '/api/v1/public/shares/shr_single') {
        return Promise.resolve(new Response(JSON.stringify(manifest), { status: 200 }));
      }
      return Promise.resolve(
        new Response(JSON.stringify({ items: [SAMPLE_ISSUE], total: 1 }), { status: 200 }),
      );
    });

    renderShareRouter('/share/shr_single');
    expect(await screen.findByTestId('public-list-view')).toBeDefined();
    expect(screen.queryByTestId('public-view-switcher')).toBeNull();
  });

  it('PublicIssueDrawer completely unmounts disabled sections and never fetches /comments or /history when OFF', async () => {
    const manifest = makeManifest({
      metadata_policy: {
        show_descriptions: false,
        show_fields: false,
        show_assignees: false,
        show_comments: false,
        show_reactions: false,
        show_history: false,
        show_attachments: false,
      },
    });
    const fetchedUrls: string[] = [];

    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      fetchedUrls.push(url);
      if (url === '/api/v1/public/shares/shr_minimal') {
        return Promise.resolve(new Response(JSON.stringify(manifest), { status: 200 }));
      }
      if (url === '/api/v1/public/shares/shr_minimal/issues/KAN-42') {
        return Promise.resolve(new Response(JSON.stringify(SAMPLE_ISSUE), { status: 200 }));
      }
      if (url.startsWith('/api/v1/public/shares/shr_minimal/issues')) {
        return Promise.resolve(
          new Response(JSON.stringify({ items: [SAMPLE_ISSUE], total: 1 }), { status: 200 }),
        );
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    renderShareRouter('/share/shr_minimal/board?peek=KAN-42');

    expect(await screen.findByTestId('public-issue-drawer')).toBeDefined();
    expect(
      await screen.findByRole('heading', { level: 2, name: 'Ship public read-only board viewer' }),
    ).toBeDefined();

    expect(screen.queryByTestId('public-drawer-section-description')).toBeNull();
    expect(screen.queryByTestId('public-drawer-section-fields')).toBeNull();
    expect(screen.queryByTestId('public-drawer-section-people')).toBeNull();
    expect(screen.queryByTestId('public-drawer-section-attachments')).toBeNull();
    expect(screen.queryByTestId('public-drawer-section-comments')).toBeNull();
    expect(screen.queryByTestId('public-drawer-section-history')).toBeNull();
    expect(screen.queryByText(/Gates/i)).toBeNull();

    // Never fetched comments or history endpoints
    expect(fetchedUrls.some((u) => u.includes('/comments'))).toBe(false);
    expect(fetchedUrls.some((u) => u.includes('/history'))).toBe(false);
  });

  it('PublicIssueDrawer renders Comments, Reactions, Work History, People, Fields, Descriptions, and rewritten Attachments when ON', async () => {
    const manifest = makeManifest({
      metadata_policy: {
        show_descriptions: true,
        show_fields: true,
        show_assignees: true,
        show_comments: true,
        show_reactions: true,
        show_history: true,
        show_attachments: true,
      },
    });

    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url === '/api/v1/public/shares/shr_full') {
        return Promise.resolve(new Response(JSON.stringify(manifest), { status: 200 }));
      }
      if (url === '/api/v1/public/shares/shr_full/issues/KAN-42/comments') {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'cmt-1',
                  parent_comment_id: null,
                  author_display_name: 'Alice Eng',
                  body_markdown: 'Looks great! Ready for public roadmap.',
                  reactions: [{ emoji: '👍', count: 3 }],
                  created_at: '2026-12-05T11:00:00Z',
                  edited_at: null,
                },
              ],
            }),
            { status: 200 },
          ),
        );
      }
      if (url === '/api/v1/public/shares/shr_full/issues/KAN-42/history') {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'hist-1',
                  event_type: 'ISSUE_STATE_CHANGED',
                  actor_display_name: 'Bob Lead',
                  summary_fields: { from_state: 'Todo', to_state: 'In Progress' },
                  recorded_at: '2026-12-05T12:00:00Z',
                },
              ],
            }),
            { status: 200 },
          ),
        );
      }
      if (url === '/api/v1/public/shares/shr_full/issues/KAN-42') {
        return Promise.resolve(new Response(JSON.stringify(SAMPLE_ISSUE), { status: 200 }));
      }
      if (url.startsWith('/api/v1/public/shares/shr_full/issues')) {
        return Promise.resolve(
          new Response(JSON.stringify({ items: [SAMPLE_ISSUE], total: 1 }), { status: 200 }),
        );
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    const { router } = renderShareRouter('/share/shr_full/board?peek=KAN-42');

    expect(await screen.findByTestId('public-drawer-section-description')).toBeDefined();
    expect(screen.getByTestId('public-drawer-section-people')).toBeDefined();
    expect(screen.getByTestId('public-drawer-section-fields')).toBeDefined();
    expect(screen.getByTestId('public-drawer-section-attachments')).toBeDefined();
    expect(await screen.findByTestId('public-comment-cmt-1')).toBeDefined();
    expect(screen.getByTestId('public-comment-reactions-cmt-1').textContent).toContain('👍 3');
    expect(await screen.findByTestId('public-history-hist-1')).toBeDefined();
    expect(screen.getByText(/from state: Todo/)).toBeDefined();

    // Attachment link rewritten to public share attachment endpoint
    const attLink = screen.getByTestId(
      'public-drawer-attachment-00000000-0000-0000-0000-000000000099',
    );
    expect(attLink.getAttribute('href')).toBe(
      '/api/v1/public/shares/shr_full/attachments/00000000-0000-0000-0000-000000000099',
    );

    // Escape closes drawer and clears ?peek=
    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() => {
      expect(screen.queryByTestId('public-issue-drawer')).toBeNull();
      expect(router.state.location.search).toBe('');
    });
  });

  it('renders Table, Calendar, Timeline, Cycles, Modules, Docs, Stickies, Analytics, and Saved Views read-only', async () => {
    const allViews: PublicShareManifestResponse['shared_views'] = [
      'list',
      'board',
      'table',
      'calendar',
      'timeline',
      'cycles',
      'modules',
      'project_docs',
      'project_stickies',
      'analytics',
      'saved_views',
    ];
    const manifest = makeManifest({
      default_view: 'table',
      shared_views: allViews,
      metadata_policy: {
        ...makeManifest().metadata_policy,
        show_assignees: true,
      },
    });

    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url === '/api/v1/public/shares/shr_all') {
        return Promise.resolve(new Response(JSON.stringify(manifest), { status: 200 }));
      }
      if (url.includes('/issues')) {
        return Promise.resolve(
          new Response(JSON.stringify({ items: [SAMPLE_ISSUE], total: 1 }), { status: 200 }),
        );
      }
      if (url.includes('/cycles')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'c1',
                  name: 'Sprint 12',
                  status: 'active',
                  start_date: '2026-12-01',
                  end_date: '2026-12-14',
                  issue_count: 5,
                  completed_count: 2,
                },
              ],
            }),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/modules')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'm1',
                  name: 'Public Viewer',
                  status: 'in_progress',
                  description_markdown: 'Zero-auth share shell',
                  lead_display_name: 'Alice Eng',
                  start_date: '2026-12-01',
                  target_date: '2026-12-20',
                  issue_count: 4,
                  completed_count: 3,
                },
              ],
            }),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/docs')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'd1',
                  title: 'Release Notes',
                  body_markdown: '# Release Notes\nPublic release summary.',
                  pages: [
                    {
                      id: 'p1',
                      parent_page_id: null,
                      title: 'Changelog',
                      body_markdown: '- Added public sharing',
                      sort_rank: 'a0',
                      updated_at: '2026-12-06T00:00:00Z',
                    },
                  ],
                  updated_at: '2026-12-06T00:00:00Z',
                },
              ],
            }),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/stickies')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'sk1',
                  title: 'Launch Checklist',
                  body_markdown: 'Verify WCAG AA contrast',
                  color_token: 'mint',
                  sort_rank: 'a0',
                  updated_at: '2026-12-06T00:00:00Z',
                },
              ],
            }),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/views')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'sv1',
                  name: 'Public Roadmap View',
                  summary_markdown: 'High-level milestones',
                  layout: 'list',
                  group_by: null,
                  sub_group_by: null,
                  filters: {},
                  display_props: {},
                  sort_rank: 'a0',
                },
              ],
            }),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/analytics')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              project_key: 'KAN',
              window_days: 90,
              cfd: { points: [], states: [] },
              cycle_lead_time: {
                points: [],
                cycle_time_percentiles: { p50: 2.1, p85: 4.5, p95: 7.2 },
                lead_time_percentiles: { p50: 3.0, p85: 6.1, p95: 9.0 },
                total_completed_in_window: 12,
              },
              aging_wip: {
                active_issues: [],
                column_thresholds: {},
                total_active_wip: 3,
              },
              monte_carlo: {
                average_daily_throughput: 1.4,
                trials: 10000,
                how_many: { horizon_days: 14, p50: 18, p85: 14, p95: 11 },
                when: {
                  target_items: 20,
                  p50_days: 15,
                  p85_days: 20,
                  p95_days: 25,
                  p50_date: '2026-12-21',
                  p85_date: '2026-12-26',
                  p95_date: '2026-12-31',
                },
              },
            }),
            { status: 200 },
          ),
        );
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    renderShareRouter('/share/shr_all/table');
    expect(await screen.findByTestId('public-table-view')).toBeDefined();

    fireEvent.click(screen.getByTestId('public-view-tab-calendar'));
    expect(await screen.findByTestId('public-calendar-view')).toBeDefined();

    fireEvent.click(screen.getByTestId('public-view-tab-timeline'));
    expect(await screen.findByTestId('public-timeline-view')).toBeDefined();

    fireEvent.click(screen.getByTestId('public-view-tab-cycles'));
    expect(await screen.findByTestId('public-cycles-view')).toBeDefined();
    expect(await screen.findByText('Sprint 12')).toBeDefined();

    fireEvent.click(screen.getByTestId('public-view-tab-modules'));
    expect(await screen.findByTestId('public-modules-view')).toBeDefined();
    expect(await screen.findByText('Public Viewer')).toBeDefined();

    fireEvent.click(screen.getByTestId('public-view-tab-project_docs'));
    expect(await screen.findByTestId('public-docs-view')).toBeDefined();
    expect(await screen.findByRole('heading', { level: 2, name: 'Release Notes' })).toBeDefined();
    fireEvent.click(screen.getByText('Changelog'));
    expect(screen.getByText('Added public sharing')).toBeDefined();

    fireEvent.click(screen.getByTestId('public-view-tab-project_stickies'));
    expect(await screen.findByTestId('public-stickies-view')).toBeDefined();
    expect(await screen.findByText('Launch Checklist')).toBeDefined();

    fireEvent.click(screen.getByTestId('public-view-tab-analytics'));
    expect(await screen.findByTestId('public-analytics-view')).toBeDefined();

    fireEvent.click(screen.getByTestId('public-view-tab-saved_views'));
    expect(await screen.findByTestId('public-saved-views')).toBeDefined();
    expect(await screen.findByText('Public Roadmap View')).toBeDefined();
  });

  it('renders PublicShareUnavailableView on 404 revoked/invalid token', async () => {
    vi.spyOn(window, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ code: 'NOT_FOUND' }), { status: 404 }),
    );

    renderShareRouter('/share/shr_revoked_or_invalid');

    expect(await screen.findByTestId('public-share-unavailable-view')).toBeDefined();
    expect(screen.getByTestId('public-share-unavailable-message').textContent).toContain(
      'This public share link is invalid or has been revoked',
    );
  });

  it('covers interactive peek from board/list/table/calendar/timeline, mobile switcher, empty states, analytics charts, and drawer error/404 paths', async () => {
    const todayIso = new Date().toISOString().slice(0, 10);
    const unscheduledIssue: PublicShareIssueSummary = {
      ...SAMPLE_ISSUE,
      key: 'KAN-43',
      sequence_id: 43,
      summary: 'Unscheduled backlog item',
      description_markdown: null,
      state: {
        id: 'st-unknown',
        name: 'Custom',
        state_group: 'custom_other',
        emoji: null,
        color_hex: '#64748b',
        sort_order: 30,
        is_default: false,
      },
      labels: [],
      assignees: [{ display_name: 'External Vendor', kind: 'external' }],
      cycle_id: null,
      cycle_name: null,
      module_ids: [],
      module_names: [],
      parent_issue_key: null,
      start_date: null,
      due_date: null,
      custom_fields: [
        { slug: 'empty', name: 'Empty', output_format: 'text', value: null },
        { slug: 'meta', name: 'Meta', output_format: 'json', value: { tier: 1 } },
      ],
    };
    const scheduledIssue: PublicShareIssueSummary = {
      ...SAMPLE_ISSUE,
      start_date: todayIso,
      due_date: todayIso,
    };

    const allViews: PublicShareManifestResponse['shared_views'] = [
      'list',
      'board',
      'table',
      'calendar',
      'timeline',
      'cycles',
      'modules',
      'project_docs',
      'project_stickies',
      'analytics',
      'saved_views',
    ];
    const manifest = makeManifest({
      default_view: 'board',
      shared_views: allViews,
      metadata_policy: {
        show_descriptions: true,
        show_fields: true,
        show_assignees: true,
        show_comments: true,
        show_reactions: true,
        show_history: true,
        show_attachments: true,
      },
    });
    manifest.project.workflow_states.push(unscheduledIssue.state);

    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url === '/api/v1/public/shares/shr_interactive') {
        return Promise.resolve(new Response(JSON.stringify(manifest), { status: 200 }));
      }
      if (url === '/api/v1/public/shares/shr_interactive/issues/KAN-43/comments') {
        return Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 }));
      }
      if (url === '/api/v1/public/shares/shr_interactive/issues/KAN-43/history') {
        return Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 }));
      }
      if (url === '/api/v1/public/shares/shr_interactive/issues/KAN-43') {
        return Promise.resolve(new Response(JSON.stringify(unscheduledIssue), { status: 200 }));
      }
      if (url === '/api/v1/public/shares/shr_interactive/issues/KAN-42/comments') {
        return Promise.resolve(new Response('{}', { status: 404 }));
      }
      if (url === '/api/v1/public/shares/shr_interactive/issues/KAN-42/history') {
        return Promise.resolve(new Response('{}', { status: 404 }));
      }
      if (url === '/api/v1/public/shares/shr_interactive/issues/KAN-42') {
        return Promise.resolve(new Response(JSON.stringify(scheduledIssue), { status: 200 }));
      }
      if (url === '/api/v1/public/shares/shr_interactive/issues/KAN-999') {
        return Promise.resolve(new Response('{}', { status: 404 }));
      }
      if (url.startsWith('/api/v1/public/shares/shr_interactive/issues')) {
        return Promise.resolve(
          new Response(JSON.stringify({ items: [scheduledIssue, unscheduledIssue], total: 2 }), {
            status: 200,
          }),
        );
      }
      if (url.includes('/cycles')) {
        return Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 }));
      }
      if (url.includes('/modules')) {
        return Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 }));
      }
      if (url.includes('/docs')) {
        return Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 }));
      }
      if (url.includes('/stickies')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'sk-unknown',
                  title: 'Fallback Color Sticky',
                  body_markdown: 'Body',
                  color_token: 'unknown_color',
                  sort_rank: 'a0',
                  updated_at: '2026-12-06T00:00:00Z',
                },
              ],
            }),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/views')) {
        return Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 }));
      }
      if (url.includes('/analytics')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              project_key: 'KAN',
              window_days: 90,
              cfd: { points: [], states: [] },
              cycle_lead_time: {
                points: [
                  {
                    issue_key: 'KAN-42',
                    title: 'Ship public viewer',
                    completed_at: '2026-12-05T00:00:00Z',
                    cycle_time_days: 2.0,
                    lead_time_days: 3.0,
                  },
                ],
                cycle_time_percentiles: { p50: 2.0, p85: 4.0, p95: 6.0 },
                lead_time_percentiles: { p50: 3.0, p85: 5.0, p95: 7.0 },
                total_completed_in_window: 1,
              },
              aging_wip: {
                active_issues: [
                  {
                    issue_key: 'KAN-42',
                    title: 'Ship public viewer',
                    state_name: 'In Progress',
                    state_color_hex: '#f59e0b',
                    age_in_current_state_hours: 12,
                    total_wip_hours: 24,
                    state_entered_at: '2026-12-05T00:00:00Z',
                    first_started_at: '2026-12-04T00:00:00Z',
                  },
                ],
                column_thresholds: {},
                total_active_wip: 1,
              },
              monte_carlo: {
                average_daily_throughput: 1.0,
                trials: 10000,
                how_many: { horizon_days: 14, p50: 14, p85: 10, p95: 8 },
                when: {
                  target_items: 20,
                  p50_days: 20,
                  p85_days: 24,
                  p95_days: 28,
                  p50_date: '2026-12-26',
                  p85_date: '2026-12-30',
                  p95_date: '2027-01-03',
                },
              },
            }),
            { status: 200 },
          ),
        );
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    const { router } = renderShareRouter('/share/shr_interactive/board');
    const card43 = await screen.findByTestId('public-board-card-KAN-43');
    const card43Btn = card43.querySelector('button');
    expect(card43Btn).not.toBeNull();
    if (card43Btn) fireEvent.click(card43Btn);
    expect(await screen.findByTestId('public-issue-drawer')).toBeDefined();
    expect(await screen.findByText('No description provided.')).toBeDefined();
    expect(await screen.findByText('No comments on this work item.')).toBeDefined();
    expect(await screen.findByText('No activity history recorded.')).toBeDefined();

    // Backdrop click closes drawer
    fireEvent.mouseDown(screen.getByTestId('public-issue-drawer-backdrop'));
    await waitFor(() => {
      expect(screen.queryByTestId('public-issue-drawer')).toBeNull();
    });

    // Switch via mobile select to list, filter by state popover, close popover, click list row
    fireEvent.change(screen.getByTestId('public-view-select'), { target: { value: 'list' } });
    expect(await screen.findByTestId('public-list-view')).toBeDefined();
    fireEvent.click(screen.getByTestId('public-states-filter-trigger'));
    fireEvent.click(screen.getByTestId('public-states-preset-none'));
    fireEvent.click(screen.getByTestId('public-state-checkbox-st-started'));
    fireEvent.click(screen.getByTestId('public-states-filter-trigger'));
    const listRow = await screen.findByTestId('public-list-row-KAN-42');
    fireEvent.click(listRow);
    expect(await screen.findByTestId('public-issue-drawer')).toBeDefined();
    fireEvent.click(screen.getByTestId('public-issue-drawer-close'));

    // Reset state filter and test table, calendar (Prev/Next/Today + chip click), timeline, empty views & analytics
    fireEvent.click(screen.getByTestId('public-states-filter-trigger'));
    fireEvent.click(screen.getByTestId('public-states-preset-all'));
    fireEvent.click(screen.getByTestId('public-states-filter-trigger'));
    fireEvent.click(screen.getByTestId('public-view-tab-table'));
    const tableBtn = await screen.findByTestId('public-table-row-KAN-42');
    fireEvent.click(tableBtn);
    expect(await screen.findByTestId('public-issue-drawer')).toBeDefined();
    fireEvent.click(screen.getByTestId('public-issue-drawer-close'));

    fireEvent.click(screen.getByTestId('public-view-tab-calendar'));
    expect(await screen.findByTestId('public-calendar-view')).toBeDefined();
    fireEvent.click(screen.getByText('Next'));
    fireEvent.click(screen.getByText('Prev'));
    fireEvent.click(screen.getByText('Today'));
    const scheduledChip = screen.getAllByText(/KAN-42:/)[0];
    if (scheduledChip) fireEvent.click(scheduledChip);
    fireEvent.click(await screen.findByTestId('public-issue-drawer-close'));

    fireEvent.click(screen.getByTestId('public-view-tab-timeline'));
    expect(await screen.findByTestId('public-timeline-view')).toBeDefined();
    fireEvent.click(screen.getByText('KAN-42'));
    fireEvent.click(await screen.findByTestId('public-issue-drawer-close'));

    fireEvent.click(screen.getByTestId('public-view-tab-cycles'));
    expect(await screen.findByText('No sprint cycles available in this project.')).toBeDefined();

    fireEvent.click(screen.getByTestId('public-view-tab-modules'));
    expect(await screen.findByText('No modules available in this project.')).toBeDefined();

    fireEvent.click(screen.getByTestId('public-view-tab-project_docs'));
    expect(await screen.findByText('No shared project documentation pages yet.')).toBeDefined();

    fireEvent.click(screen.getByTestId('public-view-tab-project_stickies'));
    expect(await screen.findByText('Fallback Color Sticky')).toBeDefined();

    fireEvent.click(screen.getByTestId('public-view-tab-saved_views'));
    expect(await screen.findByText('No public saved views in this project.')).toBeDefined();

    fireEvent.click(screen.getByTestId('public-view-tab-analytics'));
    expect(await screen.findByTestId('public-analytics-view')).toBeDefined();

    // Direct deep link to unknown issue -> public-issue-drawer-not-found
    await router.navigate('/share/shr_interactive/board?peek=KAN-999');
    expect(await screen.findByTestId('public-issue-drawer-not-found')).toBeDefined();
  });

  it('transitions to PublicShareUnavailableView when share is revoked mid-session on issue/secondary fetch 404', async () => {
    const manifest = makeManifest({ default_view: 'board', shared_views: ['board', 'cycles'] });
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url === '/api/v1/public/shares/shr_midrevoke') {
        return Promise.resolve(new Response(JSON.stringify(manifest), { status: 200 }));
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    renderShareRouter('/share/shr_midrevoke/board');
    expect(await screen.findByTestId('public-share-unavailable-view')).toBeDefined();
  });

  it('handles secondary endpoint 404, doc root selection, saved view selection, drawer key switching, comment attachments, and revoked drawer', async () => {
    const manifest = makeManifest({
      default_view: 'project_docs',
      shared_views: ['board', 'project_docs', 'saved_views', 'cycles'],
      metadata_policy: {
        show_descriptions: true,
        show_fields: true,
        show_assignees: true,
        show_comments: true,
        show_reactions: true,
        show_history: true,
        show_attachments: true,
      },
    });

    let revokeDetail = false;
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url === '/api/v1/public/shares/shr_edge') {
        return Promise.resolve(new Response(JSON.stringify(manifest), { status: 200 }));
      }
      if (url.includes('/docs')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'd1',
                  title: 'Architecture Doc',
                  body_markdown: 'Root body content',
                  pages: [
                    {
                      id: 'p1',
                      parent_page_id: null,
                      title: 'Sub Page',
                      body_markdown: 'Child body content',
                      sort_rank: 'a0',
                      updated_at: 'invalid-date',
                    },
                  ],
                  updated_at: '2026-12-06T00:00:00Z',
                },
              ],
            }),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/views')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'v1',
                  name: 'View One',
                  summary_markdown: null,
                  layout: 'list',
                  group_by: null,
                  sub_group_by: null,
                  filters: {},
                  display_props: {},
                  sort_rank: 'a0',
                },
                {
                  id: 'v2',
                  name: 'View Two',
                  summary_markdown: 'Second view',
                  layout: 'board',
                  group_by: null,
                  sub_group_by: null,
                  filters: {},
                  display_props: {},
                  sort_rank: 'a1',
                },
              ],
            }),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/cycles')) {
        return Promise.resolve(new Response('{}', { status: 404 }));
      }
      if (url.endsWith('/issues/KAN-42/comments')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'c-att',
                  parent_comment_id: null,
                  author_display_name: 'Alice',
                  body_markdown: 'See attachment://att_11111111-1111-1111-1111-111111111111',
                  reactions: [],
                  created_at: 'not-a-date',
                  edited_at: null,
                },
              ],
            }),
            { status: 200 },
          ),
        );
      }
      if (url.endsWith('/issues/KAN-42/history')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'h-empty',
                  event_type: 'ISSUE_CREATED',
                  actor_display_name: 'Alice',
                  summary_fields: {},
                  recorded_at: '2026-12-01T00:00:00Z',
                },
                {
                  id: 'h-obj',
                  event_type: 'ISSUE_UPDATED',
                  actor_display_name: 'Alice',
                  summary_fields: { meta: { a: 1 } },
                  recorded_at: '2026-12-01T01:00:00Z',
                },
              ],
            }),
            { status: 200 },
          ),
        );
      }
      if (url.endsWith('/issues/KAN-42')) {
        if (revokeDetail) {
          return Promise.resolve(new Response('{}', { status: 404 }));
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({
              ...SAMPLE_ISSUE,
              start_date: 'invalid-date',
              due_date: null,
            }),
            { status: 200 },
          ),
        );
      }
      if (url.endsWith('/issues/KAN-44/comments') || url.endsWith('/issues/KAN-44/history')) {
        return Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 }));
      }
      if (url.endsWith('/issues/KAN-44')) {
        return Promise.resolve(
          new Response(JSON.stringify({ ...SAMPLE_ISSUE, key: 'KAN-44', summary: 'Second Issue' }), {
            status: 200,
          }),
        );
      }
      if (url.includes('/issues')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [SAMPLE_ISSUE, { ...SAMPLE_ISSUE, key: 'KAN-44', summary: 'Second Issue' }],
              total: 2,
            }),
            { status: 200 },
          ),
        );
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    // Render without ThemeProvider to exercise SafeThemeControl fallback
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const router = createMemoryRouter(appRoutes, {
      initialEntries: ['/share/shr_edge/project_docs'],
    });
    render(
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );

    expect(await screen.findByText('Root body content')).toBeDefined();
    fireEvent.click(screen.getByText('Sub Page'));
    expect(screen.getByText('Child body content')).toBeDefined();
    fireEvent.click(screen.getByText(/Architecture Doc/));
    expect(screen.getByText('Root body content')).toBeDefined();
    fireEvent.click(screen.getByTestId('public-theme-light'));

    // Switch to saved views and select View Two
    fireEvent.click(screen.getByTestId('public-view-tab-saved_views'));
    expect(await screen.findByText('View Two')).toBeDefined();
    fireEvent.click(screen.getByText('View Two'));

    // Open KAN-42 drawer, verify comment attachment & history, then switch directly to KAN-44
    await router.navigate('/share/shr_edge/board?peek=KAN-42');
    expect(
      await screen.findByTestId('public-drawer-attachment-11111111-1111-1111-1111-111111111111'),
    ).toBeDefined();
    expect(await screen.findByTestId('public-history-h-empty')).toBeDefined();
    expect(screen.getByTestId('public-history-h-obj')).toBeDefined();

    await router.navigate('/share/shr_edge/board?peek=KAN-44');
    expect(await screen.findByRole('heading', { level: 2, name: 'Second Issue' })).toBeDefined();

    // Now revoke on detail fetch -> transitions to unavailable
    revokeDetail = true;
    await router.navigate('/share/shr_edge/board?peek=KAN-42');
    expect(await screen.findByTestId('public-share-unavailable-view')).toBeDefined();
  });

  it('covers unassigned drawer, attachments OFF with descriptions ON, and empty analytics', async () => {
    const manifest = makeManifest({
      default_view: 'board',
      shared_views: ['board', 'analytics', 'modules', 'project_docs', 'project_stickies'],
      metadata_policy: {
        show_descriptions: true,
        show_fields: true,
        show_assignees: true,
        show_comments: true,
        show_reactions: false,
        show_history: false,
        show_attachments: false,
      },
    });
    const unassignedIssue: PublicShareIssueSummary = {
      ...SAMPLE_ISSUE,
      key: 'KAN-50',
      summary: 'No assignees issue',
      assignees: [],
      priority: { ...SAMPLE_ISSUE.priority, emoji: null },
      state: { ...SAMPLE_ISSUE.state, emoji: null },
    };

    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url === '/api/v1/public/shares/shr_noatt') {
        return Promise.resolve(new Response(JSON.stringify(manifest), { status: 200 }));
      }
      if (url.endsWith('/issues/KAN-50/comments')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'c-no-rx',
                  parent_comment_id: null,
                  author_display_name: 'Alice',
                  body_markdown: 'Comment with reactions disabled',
                  reactions: [{ emoji: '👍', count: 5 }],
                  created_at: '2026-12-06T00:00:00Z',
                  edited_at: null,
                },
              ],
            }),
            { status: 200 },
          ),
        );
      }
      if (url.endsWith('/issues/KAN-50')) {
        return Promise.resolve(new Response(JSON.stringify(unassignedIssue), { status: 200 }));
      }
      if (url.includes('/issues')) {
        return Promise.resolve(
          new Response(JSON.stringify({ items: [unassignedIssue], total: 1 }), { status: 200 }),
        );
      }
      if (url.includes('/analytics')) {
        return Promise.resolve(new Response('null', { status: 200 }));
      }
      if (url.includes('/modules')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'm2',
                  name: 'No Lead Mod',
                  status: 'planned',
                  description_markdown: 'Mod desc',
                  lead_display_name: null,
                  start_date: null,
                  target_date: null,
                  issue_count: 0,
                  completed_count: 0,
                },
              ],
            }),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/docs')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'd2',
                  title: 'No Media Doc',
                  body_markdown: 'Doc text',
                  pages: [],
                  updated_at: '2026-12-06T00:00:00Z',
                },
              ],
            }),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/stickies')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'sk2',
                  title: 'No Media Sticky',
                  body_markdown: 'Sticky text',
                  color_token: 'amber',
                  sort_rank: 'a0',
                  updated_at: '2026-12-06T00:00:00Z',
                },
              ],
            }),
            { status: 200 },
          ),
        );
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    renderShareRouter('/share/shr_noatt/board?peek=KAN-50');
    expect(await screen.findByText('Unassigned')).toBeDefined();
    expect(await screen.findByText('Comment with reactions disabled')).toBeDefined();
    expect(screen.queryByTestId('public-comment-reactions-c-no-rx')).toBeNull();
    expect(screen.queryByTestId('public-drawer-section-attachments')).toBeNull();

    fireEvent.click(screen.getByTestId('public-issue-drawer-close'));
    fireEvent.click(screen.getByTestId('public-view-tab-analytics'));
    expect(await screen.findByText('No flow analytics data available yet.')).toBeDefined();

    fireEvent.click(screen.getByTestId('public-view-tab-modules'));
    expect(await screen.findByText('No Lead Mod')).toBeDefined();

    fireEvent.click(screen.getByTestId('public-view-tab-project_docs'));
    expect(await screen.findByText('Doc text')).toBeDefined();

    fireEvent.click(screen.getByTestId('public-view-tab-project_stickies'));
    expect(await screen.findByText('Sticky text')).toBeDefined();
  });

  it('KAN-883: enforces viewport/scrollbar locks in PublicShareShellRoute.css and covers unscheduled calendar click, docs attachment URL, and secondary 500', async () => {
    const cssText = fs.readFileSync(
      path.resolve(__dirname, '../PublicShareShellRoute.css'),
      'utf-8',
    );
    expect(cssText).toContain('height: 100dvh');
    expect(cssText).toContain('max-height: 100dvh');
    expect(cssText).toContain('flex: 1 1 0%');
    expect(cssText).toContain('scrollbar-gutter: stable');
    expect(cssText).toContain('max-width: 1600px');
    expect(cssText).toContain('min-width: 640px');
    expect(cssText).toContain('minmax(min(320px, 100%), 1fr)');
    expect(cssText).toContain('minmax(min(280px, 100%), 1fr)');
    expect(cssText).not.toContain('minmax(320px, 1fr)');
    expect(cssText).not.toContain('minmax(280px, 1fr)');
    expect(cssText).toContain('.kb-public-shell .kb-visually-hidden');
    expect(cssText).toContain('.kb-public-filter-input');
    expect(cssText).toContain('.kb-public-shell .kb-select');
    expect(cssText).toContain('min-height: var(--tap-min, 44px)');

    const manifest = makeManifest({
      default_view: 'calendar',
      shared_views: ['calendar', 'timeline', 'project_docs', 'cycles'],
      metadata_policy: {
        show_descriptions: true,
        show_fields: true,
        show_assignees: true,
        show_comments: false,
        show_reactions: false,
        show_history: false,
        show_attachments: true,
      },
    });
    const unscheduled: PublicShareIssueSummary = {
      ...SAMPLE_ISSUE,
      key: 'KAN-88',
      sequence_id: 88,
      summary: 'Unscheduled calendar item',
      start_date: null,
      due_date: null,
    };

    let emptyIssues = false;
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url === '/api/v1/public/shares/shr_kan883') {
        return Promise.resolve(new Response(JSON.stringify(manifest), { status: 200 }));
      }
      if (url.endsWith('/issues/KAN-88')) {
        return Promise.resolve(new Response(JSON.stringify(unscheduled), { status: 200 }));
      }
      if (url.includes('/issues')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ items: emptyIssues ? [] : [unscheduled], total: emptyIssues ? 0 : 1 }),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/docs')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'd-att',
                  title: 'Doc With Image',
                  body_markdown: '![img](attachment://att_00000000-0000-0000-0000-000000000077)',
                  pages: [],
                  updated_at: '2026-12-06T00:00:00Z',
                },
              ],
            }),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/cycles')) {
        return Promise.resolve(new Response('{}', { status: 500 }));
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    const { container } = renderShareRouter('/share/shr_kan883/calendar');
    const mainEl = await screen.findByTestId('public-share-main');
    expect(mainEl.getAttribute('tabindex')).toBe('0');
    expect(container.querySelectorAll('[style]').length).toBe(0);

    // Click unscheduled chip in calendar
    const chip = await screen.findByText('KAN-88: Unscheduled calendar item');
    fireEvent.click(chip);
    expect(await screen.findByTestId('public-issue-drawer')).toBeDefined();
    fireEvent.click(screen.getByTestId('public-issue-drawer-close'));

    // Docs attachment resolver
    fireEvent.click(screen.getByTestId('public-view-tab-project_docs'));
    expect(await screen.findByTestId('public-docs-view')).toBeDefined();
    const img = container.querySelector('img');
    expect(img?.getAttribute('src')).toContain('/api/v1/public/shares/shr_kan883/attachments/');

    // Secondary 500 error recovery & empty timeline
    emptyIssues = true;
    fireEvent.click(screen.getByTestId('public-view-tab-cycles'));
    expect(await screen.findByTestId('public-cycles-view')).toBeDefined();

    fireEvent.click(screen.getByTestId('public-view-tab-timeline'));
    expect(await screen.findByText('No work items to display on timeline.')).toBeDefined();
  });

  it('KAN-882: defaults Board/List/Table to actionable states, syncs ?states=&q=&sort= URL params, and paginates columns & lists', async () => {
    const manifest = makeManifest({
      default_view: 'board',
      shared_views: ['board', 'list', 'table'],
    });
    manifest.project.workflow_states = [
      {
        id: 'st-backlog',
        name: 'Backlog',
        state_group: 'backlog',
        emoji: null,
        color_hex: '#94a3b8',
        sort_order: 10,
        is_default: false,
      },
      {
        id: 'st-crazy',
        name: 'Crazy_Ideas',
        state_group: 'unstarted',
        emoji: '💡',
        color_hex: '#7c3aed',
        sort_order: 20,
        is_default: false,
      },
      {
        id: 'st-started',
        name: 'In Progress',
        state_group: 'started',
        emoji: '🚧',
        color_hex: '#f59e0b',
        sort_order: 30,
        is_default: false,
      },
      {
        id: 'st-done',
        name: 'Done',
        state_group: 'completed',
        emoji: '✅',
        color_hex: '#10b981',
        sort_order: 40,
        is_default: false,
      },
      {
        id: 'st-cancelled',
        name: 'Cancelled',
        state_group: 'cancelled',
        emoji: '🚫',
        color_hex: '#ef4444',
        sort_order: 50,
        is_default: false,
      },
    ];

    const stateCounts = {
      'st-backlog': 100,
      'st-crazy': 50,
      'st-started': 200,
      'st-done': 400,
      'st-cancelled': 120,
    };

    const mkIssue = (num: number, stateIdx: number): PublicShareIssueSummary => ({
      ...SAMPLE_ISSUE,
      key: `KAN-${String(num)}`,
      sequence_id: num,
      summary: `Work item ${String(num)}`,
      state: manifest.project.workflow_states[stateIdx] ?? SAMPLE_ISSUE.state,
    });

    const requestedUrls: string[] = [];
    let failLoadMore = false;

    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      requestedUrls.push(url);
      if (url === '/api/v1/public/shares/shr_882') {
        return Promise.resolve(new Response(JSON.stringify(manifest), { status: 200 }));
      }
      if (url.includes('/issues')) {
        const u = new URL(url, 'https://kanban.local');
        const stateIdParam = u.searchParams.get('state_id');
        const stateIdsParam = u.searchParams.get('state_ids');
        const stateGroupsParam = u.searchParams.get('state_groups');
        const queryParam = u.searchParams.get('q');
        const offsetParam = Number(u.searchParams.get('offset') ?? '0');

        if (failLoadMore && offsetParam > 0) {
          return Promise.resolve(new Response('{}', { status: 404 }));
        }
        if (stateIdParam === 'st-backlog' && offsetParam === 2) {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                items: [mkIssue(103, 0)],
                total: 100,
                total_project: 870,
                state_counts: stateCounts,
                filtered_state_counts: stateCounts,
                has_more: true,
                next_offset: 3,
              }),
              { status: 200 },
            ),
          );
        }
        if (offsetParam > 0 && !stateIdParam && !stateIdsParam) {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                items: [mkIssue(303, 2)],
                total: 250,
                total_project: 870,
                state_counts: stateCounts,
                filtered_state_counts: stateCounts,
                has_more: false,
                next_offset: null,
              }),
              { status: 200 },
            ),
          );
        }
        const items = [mkIssue(101, 0), mkIssue(102, 0), mkIssue(201, 1)];
        if (stateGroupsParam !== 'actionable') {
          items.push(mkIssue(401, 3), mkIssue(501, 4));
        }
        const filteredCounts = queryParam
          ? {
              'st-backlog': 15,
              'st-crazy': 5,
              'st-started': 10,
              'st-done': 40,
              'st-cancelled': 12,
            }
          : stateCounts;
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items,
              total: stateGroupsParam === 'actionable' ? 350 : 870,
              total_project: 870,
              state_counts: stateCounts,
              filtered_state_counts: filteredCounts,
              has_more: true,
              next_offset: items.length,
            }),
            { status: 200 },
          ),
        );
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    const { router } = renderShareRouter('/share/shr_882/board');

    // Default Actionable mode hides Done & Cancelled, keeps Crazy_Ideas, shows 520 closed hidden pill
    expect(await screen.findByTestId('public-board-card-KAN-101')).toBeDefined();
    expect(screen.getByTestId('public-board-col-st-backlog')).toBeDefined();
    expect(screen.getByTestId('public-board-col-st-crazy')).toBeDefined();
    expect(screen.queryByTestId('public-board-col-st-done')).toBeNull();
    expect(screen.queryByTestId('public-board-col-st-cancelled')).toBeNull();
    expect(screen.getByTestId('public-closed-hidden-pill').textContent).toContain('520 closed hidden');
    expect(screen.getByTestId('public-board-col-count-st-backlog').textContent).toBe('2 / 100');

    // Per-column Load 50 more preserves items, updates count, and announces via aria-live
    fireEvent.click(screen.getByTestId('public-board-load-more-st-backlog'));
    await waitFor(() => {
      expect(screen.getByTestId('public-board-col-count-st-backlog').textContent).toBe('3 / 100');
    });
    expect(screen.getByTestId('public-share-live-status').textContent).toContain(
      'Loaded 1 more items in Backlog. Showing 3 of 100.',
    );

    // Clicking Show all reveals Done and Cancelled lanes and syncs ?states=all
    fireEvent.click(screen.getByTestId('public-show-all-states-btn'));
    expect(await screen.findByTestId('public-board-col-st-done')).toBeDefined();
    expect(screen.getByTestId('public-board-col-st-cancelled')).toBeDefined();
    expect(router.state.location.search).toContain('states=all');

    // Open States popover, test inside click + non-Escape key (stays open), Escape close, outside click close, None/Actionable/custom checkboxes
    fireEvent.click(screen.getByTestId('public-states-filter-trigger'));
    const popover = screen.getByTestId('public-states-popover');
    expect(popover).toBeDefined();
    fireEvent.mouseDown(popover);
    fireEvent.keyDown(window, { key: 'Enter' });
    expect(screen.getByTestId('public-states-popover')).toBeDefined();
    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() => {
      expect(screen.queryByTestId('public-states-popover')).toBeNull();
    });

    fireEvent.click(screen.getByTestId('public-states-filter-trigger'));
    fireEvent.mouseDown(document.body);
    await waitFor(() => {
      expect(screen.queryByTestId('public-states-popover')).toBeNull();
    });

    fireEvent.click(screen.getByTestId('public-states-filter-trigger'));
    fireEvent.click(screen.getByTestId('public-states-preset-actionable'));
    expect(router.state.location.search).not.toContain('states=');

    // Toggle individual checkboxes to form custom subset, then back to actionable & all
    fireEvent.click(screen.getByTestId('public-state-checkbox-st-backlog'));
    expect(router.state.location.search).toContain('states=st-crazy%2Cst-started');
    fireEvent.click(screen.getByTestId('public-state-checkbox-st-backlog'));
    expect(router.state.location.search).not.toContain('states=');

    fireEvent.click(screen.getByTestId('public-state-checkbox-st-done'));
    fireEvent.click(screen.getByTestId('public-state-checkbox-st-cancelled'));
    expect(router.state.location.search).toContain('states=all');

    // Switch to None -> empty board state, zero /issues request on none
    const reqCountBeforeNone = requestedUrls.length;
    fireEvent.click(screen.getByTestId('public-states-preset-none'));
    expect(await screen.findByText(/No workflow states selected/)).toBeDefined();
    expect(requestedUrls.length).toBe(reqCountBeforeNone);

    // Uncheck single remaining vs Preset Actionable, switch to List view and test debounced search + Sort + Load 50 more
    fireEvent.click(screen.getByTestId('public-states-preset-actionable'));
    fireEvent.click(screen.getByTestId('public-view-tab-list'));
    expect(await screen.findByTestId('public-list-view')).toBeDefined();

    // Sort selector defaults to updated_desc on List view and updates ?sort= cleanly
    expect(screen.getByTestId<HTMLSelectElement>('public-sort-select').value).toBe('updated_desc');
    fireEvent.change(screen.getByTestId('public-sort-select'), { target: { value: 'priority' } });
    expect(router.state.location.search).toContain('sort=priority');
    fireEvent.change(screen.getByTestId('public-sort-select'), { target: { value: 'board_rank' } });
    expect(router.state.location.search).toContain('sort=board_rank');
    fireEvent.change(screen.getByTestId('public-sort-select'), {
      target: { value: 'updated_desc' },
    });
    expect(router.state.location.search).not.toContain('sort=');

    // Debounced 250ms search updates ?q= and uses filtered_state_counts (40+12 = 52 closed hidden), then clearing removes ?q=
    const searchInput = screen.getByTestId('public-issue-search-input');
    fireEvent.change(searchInput, {
      target: { value: 'Work item' },
    });
    await waitFor(
      () => {
        expect(router.state.location.search).toContain('q=Work+item');
      },
      { timeout: 1500 },
    );
    await waitFor(() => {
      expect(screen.getByTestId('public-closed-matches-banner').textContent).toContain(
        'Matches may exist in closed states (52 hidden)',
      );
    });
    const activeSearchInput = screen.getByTestId<HTMLInputElement>('public-issue-search-input');
    expect(activeSearchInput.value).toBe('Work item');
    fireEvent.input(activeSearchInput, { target: { value: '' } });
    fireEvent.change(activeSearchInput, { target: { value: '' } });
    expect(activeSearchInput.value).toBe('');
    await waitFor(
      () => {
        expect(router.state.location.search).not.toContain('q=');
      },
      { timeout: 1500 },
    );
    fireEvent.input(activeSearchInput, { target: { value: 'Work item' } });
    fireEvent.change(activeSearchInput, { target: { value: 'Work item' } });
    await waitFor(
      () => {
        expect(router.state.location.search).toContain('q=Work+item');
      },
      { timeout: 1500 },
    );
    expect(await screen.findByTestId('public-closed-matches-banner')).toBeDefined();

    // List pagination Load 50 more
    fireEvent.click(await screen.findByTestId('public-list-load-more'));
    await waitFor(() => {
      expect(screen.getByTestId('public-list-row-KAN-303')).toBeDefined();
    });
    expect(screen.getByTestId('public-share-live-status').textContent).toContain(
      'Loaded 1 more items.',
    );

    // Clicking Show all states on closed-matches banner switches to ?states=all
    fireEvent.click(screen.getByTestId('public-show-all-states-btn'));
    await waitFor(() => {
      expect(router.state.location.search).toContain('states=all');
    });

    // Table view renders unified filter bar + pagination footer and handles 404 on load more cleanly
    fireEvent.click(screen.getByTestId('public-view-tab-table'));
    expect(await screen.findByTestId('public-table-view')).toBeDefined();
    expect(screen.getByTestId('public-table-pagination-footer')).toBeDefined();

    failLoadMore = true;
    fireEvent.click(await screen.findByTestId('public-list-load-more'));
    expect(await screen.findByTestId('public-share-unavailable-view')).toBeDefined();

    // Zero auth or ws requests
    expect(requestedUrls.some((u) => u.includes('/api/v1/auth/') || u.includes('/ws'))).toBe(false);
  });

  it('KAN-882: preserves query params across default redirect, parses custom ?states=&sort=, unchecks last state to none, and handles column load-more 404', async () => {
    const manifest = makeManifest({
      share_name: 'Edge Share',
      shared_views: ['board', 'list'],
      default_view: 'board',
    });
    manifest.project.name = 'Edge Board';
    manifest.project.identifier = 'EDGE';
    manifest.project.workflow_states = [
      {
        id: 'st-backlog',
        name: 'Backlog',
        state_group: 'backlog',
        color_hex: '#64748b',
        emoji: null,
        sort_order: 1,
        is_default: true,
      },
      {
        id: 'st-done',
        name: 'Done',
        state_group: 'completed',
        color_hex: '#16a34a',
        emoji: null,
        sort_order: 2,
        is_default: false,
      },
      {
        id: 'st-other',
        name: 'Custom Triage',
        state_group: 'custom',
        color_hex: '#8b5cf6',
        emoji: null,
        sort_order: 3,
        is_default: false,
      },
    ];

    let boardLoadMoreStatus = 200;
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (/\/api\/v1\/public\/shares\/shr_edge(_zero)?$/.test(url)) {
        return Promise.resolve(new Response(JSON.stringify(manifest), { status: 200 }));
      }
      if (url.includes('/issues')) {
        if (boardLoadMoreStatus !== 200 && url.includes('offset=')) {
          return Promise.resolve(
            new Response(JSON.stringify({ detail: 'err' }), { status: boardLoadMoreStatus }),
          );
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  key: 'EDGE-1',
                  sequence_id: 1,
                  summary: 'Edge active card',
                  state: manifest.project.workflow_states[0],
                  priority: { id: 'p-1', label: 'Medium', color_hex: '#2563eb', emoji: null },
                  board_rank: '0|a',
                  labels: [],
                  assignees: [],
                  due_date: null,
                  updated_at: '2026-04-01T00:00:00Z',
                },
              ],
              total: boardLoadMoreStatus !== 200 ? 0 : 3,
              total_project: url.includes('shr_edge_zero') ? 0 : 5,
              state_counts: { 'st-backlog': 3, 'st-done': 2 },
              has_more: true,
              next_offset: 1,
            }),
            { status: 200 },
          ),
        );
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    // 1. Default route redirect preserves ?states=none&sort=invalid&q=hi
    const { router: r1, unmount } = renderShareRouter('/share/shr_edge?states=none&sort=invalid&q=hi');
    expect(await screen.findByText(/No workflow states selected/)).toBeDefined();
    expect(r1.state.location.pathname).toBe('/share/shr_edge/board');
    expect(r1.state.location.search).toContain('states=none');
    unmount();

    // 2. Custom ?states=st-backlog&sort=updated_desc on List view, Load 50 more (duplicate key merge), uncheck last state -> none
    const { router: r2, unmount: unmount2 } = renderShareRouter(
      '/share/shr_edge/list?states=st-backlog&sort=updated_desc&q=Edge',
    );
    expect(await screen.findByTestId('public-list-row-EDGE-1')).toBeDefined();
    expect(screen.getByTestId<HTMLSelectElement>('public-sort-select').value).toBe('updated_desc');
    fireEvent.click(screen.getByTestId('public-list-load-more'));
    await waitFor(() => {
      expect(screen.getByTestId('public-share-live-status').textContent).toContain('Loaded 1 more items.');
    });
    fireEvent.click(screen.getByTestId('public-states-filter-trigger'));
    fireEvent.click(screen.getByTestId('public-state-checkbox-st-backlog'));
    expect(r2.state.location.search).toContain('states=none');
    unmount2();

    // 3. Empty comma-separated ?states=,, falls back to Actionable mode and renders board; total_project=0 omits count in States: All
    const { unmount: unmount3 } = renderShareRouter('/share/shr_edge/board?states=%2C%2C');
    expect(await screen.findByTestId('public-board-card-EDGE-1')).toBeDefined();
    expect(screen.getByTestId('public-states-filter-trigger').textContent).toBe('States: Actionable');
    unmount3();

    const { unmount: unmount4 } = renderShareRouter('/share/shr_edge_zero/board?states=all');
    expect(await screen.findByTestId('public-board-col-st-done')).toBeDefined();
    expect(screen.getByTestId('public-states-filter-trigger').textContent).toBe('States: All');
    fireEvent.click(screen.getByTestId('public-states-filter-trigger'));
    expect(screen.getByText('Other')).toBeDefined();
    unmount4();

    // 4. Column Load 50 more: 500 stays on board, 404 switches shell to unavailable view
    renderShareRouter('/share/shr_edge/board');
    expect(await screen.findByTestId('public-board-load-more-st-backlog')).toBeDefined();
    boardLoadMoreStatus = 500;
    fireEvent.click(screen.getByTestId('public-board-load-more-st-backlog'));
    await waitFor(() => {
      expect(screen.getByTestId('public-board-load-more-st-backlog').textContent).toBe('Load 50 more');
    });
    boardLoadMoreStatus = 404;
    fireEvent.click(screen.getByTestId('public-board-load-more-st-backlog'));
    expect(await screen.findByTestId('public-share-unavailable-view')).toBeDefined();
  });

  it('KAN-887: links header brand to GitHub, renders single-line attribution footer with Host-Your-Own CTA, zero inline styles, zero dashes, and 236px board height lock', async () => {
    const manifest = makeManifest({
      default_view: 'board',
      shared_views: ['board', 'list'],
    });
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url === '/api/v1/public/shares/shr_887') {
        return Promise.resolve(new Response(JSON.stringify(manifest), { status: 200 }));
      }
      if (url.includes('/issues')) {
        return Promise.resolve(
          new Response(JSON.stringify({ items: [SAMPLE_ISSUE], total: 1 }), { status: 200 }),
        );
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    const { container } = renderShareRouter('/share/shr_887/board');
    expect(await screen.findByTestId('public-board-view')).toBeDefined();

    // Header brand link
    const brandLink = screen.getByTestId('public-share-brand');
    expect(brandLink.tagName).toBe('A');
    expect(brandLink.getAttribute('href')).toBe('https://github.com/ThumbsUp-HQ/kanban');
    expect(brandLink.getAttribute('target')).toBe('_blank');
    const brandRel = (brandLink.getAttribute('rel') ?? '').split(/\s+/);
    expect(brandRel).toContain('noopener');
    expect(brandRel).toContain('noreferrer');
    expect(brandLink.getAttribute('referrerpolicy')).toBe('no-referrer');
    expect(brandLink.textContent).toContain('👍kanban');

    // Footer attribution & CTA link
    const footer = screen.getByTestId('public-share-footer');
    expect(footer.tagName).toBe('FOOTER');
    const tagline = screen.getByTestId('public-share-footer-tagline');
    expect(tagline.textContent).toBe(
      'The Apache-2.0, Zero-Trust Kanban Built for Humans and Coding Agents',
    );
    const ctaLink = screen.getByTestId('public-share-footer-cta');
    expect(ctaLink.tagName).toBe('A');
    expect(ctaLink.getAttribute('href')).toBe(
      'https://github.com/ThumbsUp-HQ/kanban#getting-started',
    );
    expect(ctaLink.getAttribute('target')).toBe('_blank');
    const ctaRel = (ctaLink.getAttribute('rel') ?? '').split(/\s+/);
    expect(ctaRel).toContain('noopener');
    expect(ctaRel).toContain('noreferrer');
    expect(ctaLink.getAttribute('referrerpolicy')).toBe('no-referrer');
    expect(ctaLink.textContent).toContain('Host your own 👍kanban ->');
    expect(ctaLink.textContent).toContain('(opens in new tab)');

    // Zero inline [style] attributes anywhere in shell
    expect(container.querySelectorAll('[style]').length).toBe(0);

    // Zero em-dashes or en-dashes in copy, TSX, or CSS
    const tsxText = fs.readFileSync(
      path.resolve(__dirname, '../PublicShareShellRoute.tsx'),
      'utf-8',
    );
    const cssText = fs.readFileSync(
      path.resolve(__dirname, '../PublicShareShellRoute.css'),
      'utf-8',
    );
    expect(footer.textContent).not.toMatch(/[\u2013\u2014]/);
    expect(brandLink.getAttribute('title') ?? '').not.toMatch(/[\u2013\u2014]/);
    expect(tsxText).not.toMatch(/[\u2013\u2014]/);
    expect(cssText).not.toMatch(/[\u2013\u2014]/);

    // CSS contracts: board column 236px height lock, dark mode AA link contrast, mobile tap targets
    expect(cssText).toContain('max-height: calc(100dvh - 236px)');
    expect(cssText).not.toContain('calc(100dvh - 196px)');
    expect(cssText).toContain('.kb-public-footer');
    expect(cssText).toContain('[data-theme="dark"] .kb-public-footer__link');
    expect(cssText).toContain(':root:not([data-theme="light"]) .kb-public-footer__link');
  });
});
