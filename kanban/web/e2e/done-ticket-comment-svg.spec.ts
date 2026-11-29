// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { copyFileSync, mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import type { Page } from '@playwright/test';
import { test, expect } from './support/test';
import { loadFixture, mockApi, type MockHandlers } from './support/mockApi';
import { annotatedScreenshot } from './support/annotate';

const SCREENSHOT_DIR = resolve(
  import.meta.dirname,
  '../../../docs/qa/KAN-561/screenshots',
);

mkdirSync(SCREENSHOT_DIR, { recursive: true });

const SAFE_TEST_SVG = [
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 90" width="180" height="90">',
  '  <rect x="2" y="2" width="176" height="86" rx="10" fill="#eff6ff" stroke="#2563eb" stroke-width="2"/>',
  '  <circle cx="42" cy="45" r="18" fill="#16a34a"/>',
  '  <rect x="74" y="29" width="88" height="12" rx="4" fill="#1e40af"/>',
  '  <rect x="74" y="49" width="64" height="10" rx="4" fill="#60a5fa"/>',
  '</svg>',
].join('\n');

const DONE_ISSUE_OBJ_ID = '56100000-0000-7000-8000-000000000561';
const ATT_SVG_ID = '56100000-0000-7000-8000-000000000999';

function createMocks(): { handlers: MockHandlers } {
  const comments: Record<string, unknown>[] = [];
  const uploadedAttachments: Record<string, unknown>[] = [];

  const doneIssue = {
    id: DONE_ISSUE_OBJ_ID,
    object_id: DONE_ISSUE_OBJ_ID,
    key: 'KAN-561',
    project_key: 'KAN',
    project_name: 'Platform Core',
    summary: 'Allow comments and .svg uploads on Done tickets',
    description_markdown:
      'Done ticket comment + sanitized `.svg` inline verification.\n\n![Architecture Preview](attachment://att_56100000-0000-7000-8000-000000000999)',
    priority: {
      id: 'prio-high',
      slug: 'high',
      label: 'High',
      emoji: '⚡',
      sort_order: 2,
      sla_target: null,
    },
    state: {
      id: 'st-done',
      name: 'Done',
      group: 'completed',
    },
    archived_at: null,
    capabilities: ['VIEW', 'COMMENT'],
    issue_permissions: ['issue:comment'],
    editable_fields: [],
    assignees: [
      {
        id: 'asg-1',
        principal_id: '01930000-0000-7000-8000-000000000001',
        display_name: 'Adam Outler',
        handle: 'adam',
        type: 'USER',
        principal: {
          id: '01930000-0000-7000-8000-000000000001',
          handle: 'adam',
          display_name: 'Adam Outler',
          type: 'USER',
        },
      },
    ],
    labels: [],
    dependencies: [],
    attachments: uploadedAttachments,
    created_at: '2026-11-28T10:00:00Z',
    updated_at: '2026-11-29T00:00:00Z',
    etag: '"etag-kan-561"',
  };

  const openIssue = {
    id: '56100000-0000-7000-8000-000000000100',
    object_id: '56100000-0000-7000-8000-000000000100',
    key: 'KAN-560',
    project_key: 'KAN',
    summary: 'Verify CSP sandbox headers for SVG attachments',
    state: { id: 'st-in-progress', name: 'In Progress', group: 'started' },
    priority: { id: 'prio-medium', slug: 'medium', label: 'Medium', emoji: '🔹', sort_order: 3 },
    assignees: [],
    labels: [],
    dependencies: [],
    capabilities: ['VIEW', 'COMMENT', 'EDIT'],
  };

  const meAdam = loadFixture('me-adam');
  const projectKan = loadFixture('project-kan');

  const handlers: MockHandlers = {
    'GET /api/v1/me': { json: meAdam },
    'GET /api/v1/auth/me': { json: meAdam },
    'GET /api/v1/users/me': { json: meAdam },
    'GET /api/v1/auth/session': {
      json: { authenticated: true, aal_level: 2, csrf_token: 'test-csrf-token', user: meAdam },
    },
    'GET /api/v1/setup/status': {
      json: { initialized: true, is_initialized: true, requires_setup: false },
    },
    'GET /api/v1/system/status': { json: loadFixture('system-status-prod') },
    'GET /api/v1/workspaces': {
      json: {
        items: [{ id: 'ws-default', slug: 'kanban', name: '👍kanban Workspace', is_current: true }],
        active_workspace_id: 'ws-default',
      },
    },
    'GET /api/v1/notifications': { json: { items: [], unread_count: 0 } },
    'GET /api/v1/projects': { json: [projectKan] },
    'GET /api/v1/projects/KAN': { json: projectKan },
    'GET /api/v1/projects/KAN/states': {
      json: [
        { id: 'st-todo', name: 'To Do', group: 'unstarted', sort_order: 1 },
        { id: 'st-in-progress', name: 'In Progress', group: 'started', sort_order: 2 },
        { id: 'st-done', name: 'Done', group: 'completed', sort_order: 3 },
      ],
    },
    'GET /api/v1/projects/KAN/priorities': {
      json: {
        items: [
          { id: 'prio-urgent', slug: 'urgent', label: 'Urgent', emoji: '🔥', sort_order: 1 },
          { id: 'prio-high', slug: 'high', label: 'High', emoji: '⚡', sort_order: 2 },
          { id: 'prio-medium', slug: 'medium', label: 'Medium', emoji: '🔹', sort_order: 3 },
        ],
      },
    },
    'GET /api/v1/projects/KAN/cycles': { json: [] },
    'GET /api/v1/projects/KAN/modules': { json: [] },
    'GET /api/v1/projects/KAN/labels': { json: [] },
    'GET /api/v1/projects/KAN/views': { json: [] },
    'GET /api/v1/projects/KAN/members': { json: [] },
    'GET /api/v1/projects/KAN/custom-fields': { json: [] },
    'GET /api/v1/issues/:id/subscription': { json: { subscribed: false, muted: false } },
    'GET /api/v1/objects/:id/canonical-url': {
      json: { canonical_url: '/projects/KAN/issues/KAN-561' },
    },
    'GET /api/v1/projects/KAN/assignee-suggestions': {
      json: {
        items: [
          {
            id: '01930000-0000-7000-8000-000000000001',
            handle: 'adam',
            display_name: 'Adam Outler',
            is_agent: false,
          },
        ],
      },
    },
    'GET /api/v1/projects/KAN/issues': {
      json: {
        items: [openIssue, doneIssue],
        total: 2,
      },
    },
    'GET /api/v1/issues/KAN-561': { json: doneIssue },
    'GET /api/v1/objects/:id/access': { json: loadFixture('access-kan-142') },
    'GET /api/v1/issues/KAN-561/activity': () => ({
      json: {
        tab: 'all',
        counts: { all: comments.length, comments: comments.length, history: 0, gates: 0 },
        items: [],
        next_cursor: null,
      },
    }),
    'GET /api/v1/issues/KAN-561/comments': () => ({
      json: {
        items: comments,
        next_cursor: null,
      },
    }),
    'POST /api/v1/projects/KAN/attachments': () => {
      const att = {
        id: ATT_SVG_ID,
        original_filename: 'architecture.svg',
        content_type: 'image/svg+xml',
        byte_size: Buffer.byteLength(SAFE_TEST_SVG, 'utf-8'),
        pixel_width: 180,
        pixel_height: 90,
        markdown_uri: `attachment://att_${ATT_SVG_ID}`,
        signed_url: `/api/v1/attachments/${ATT_SVG_ID}/content`,
        expires_in: 300,
      };
      if (uploadedAttachments.length === 0) {
        uploadedAttachments.push(att);
      }
      return { status: 201, json: att };
    },
    'GET /api/v1/attachments/:id': {
      status: 200,
      contentType: 'image/svg+xml',
      headers: {
        'Content-Security-Policy': "default-src 'none'; sandbox",
        'X-Content-Type-Options': 'nosniff',
        'Cross-Origin-Resource-Policy': 'same-origin',
        Vary: 'Sec-Fetch-Dest',
      },
      body: SAFE_TEST_SVG,
    },
    'GET /api/v1/attachments/:id/content': {
      status: 200,
      contentType: 'image/svg+xml',
      headers: {
        'Content-Security-Policy': "default-src 'none'; sandbox",
        'X-Content-Type-Options': 'nosniff',
        'Cross-Origin-Resource-Policy': 'same-origin',
        Vary: 'Sec-Fetch-Dest',
      },
      body: SAFE_TEST_SVG,
    },
    'POST /api/v1/issues/KAN-561/comments': (req) => {
      const payload = (req.body ?? {}) as { body_markdown?: string };
      const created = {
        id: `cmt-${String(comments.length + 1)}`,
        issue_id: DONE_ISSUE_OBJ_ID,
        parent_comment_id: null,
        author_id: '01930000-0000-7000-8000-000000000001',
        author: {
          id: '01930000-0000-7000-8000-000000000001',
          handle: 'adam',
          display_name: 'Adam Outler',
          is_agent: false,
        },
        body_markdown: payload.body_markdown ?? '',
        body_sha256: '0000000000000000000000000000000000000000000000000000000000000000',
        permalink: `/projects/KAN/issues?peek=KAN-561#comment-cmt-${String(comments.length + 1)}`,
        created_at: '2026-11-29T01:40:00Z',
        updated_at: '2026-11-29T01:40:00Z',
        edited_at: null,
        deleted: false,
        etag: '"cmt-etag-1"',
        mentions: [],
        reactions: [],
        replies: [],
      };
      comments.push(created);
      return { status: 201, json: created };
    },
  };

  return { handlers };
}

async function applyTheme(page: Page, theme: 'light' | 'dark'): Promise<void> {
  await page.evaluate((t) => {
    document.documentElement.setAttribute('data-theme', t);
  }, theme);
  await page.waitForTimeout(100);
}

test.describe('KAN-561 Done Ticket Comment + SVG Upload E2E', () => {
  test('01-split-pane-done-svg-light-dark: preserves ?peek on Done ticket, uploads SVG, submits comment', async ({
    page,
  }, testInfo) => {
    test.skip(testInfo.project.name !== 'desktop', 'Desktop 1440x900 viewport check');

    const { handlers } = createMocks();
    await page.unroute('**/api/v1/**');
    const recorder = await mockApi(page, handlers);

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/projects/KAN/issues?layout=list&peek=KAN-561');

    // ?peek=KAN-561 persists across Done filter hiding and renders the Done filter hint banner
    await expect(page).toHaveURL(/peek=KAN-561/);
    const peekBanner = page.getByTestId('hidden-peek-filter-banner');
    await expect(peekBanner).toBeVisible();
    await expect(peekBanner).toContainText('Showing Done item hidden by list filter');

    // Split pane shows Done issue KAN-561 and active CommentComposer (without EDIT capability)
    const composer = page.getByTestId('comment-composer');
    await expect(composer).toBeVisible();

    // Upload .svg file via comment composer file input
    const fileInput = page.getByTestId('comment-file-input');
    await fileInput.setInputFiles({
      name: 'architecture.svg',
      mimeType: 'image/svg+xml',
      buffer: Buffer.from(SAFE_TEST_SVG, 'utf-8'),
    });

    const textarea = page.getByTestId('comment-textarea');
    await expect(textarea).toHaveValue(/!\[architecture\.svg\]\(attachment:\/\/att_/);

    // Confirm attachment upload sent issue_id
    const uploadCall = recorder.calls.find(
      (c) => c.method === 'POST' && c.path === '/api/v1/projects/KAN/attachments',
    );
    expect(uploadCall).toBeDefined();
    const uploadBodyText =
      typeof uploadCall?.body === 'string'
        ? uploadCall.body
        : JSON.stringify(uploadCall?.body ?? '');
    expect(uploadBodyText).toContain(DONE_ISSUE_OBJ_ID);

    // Submit comment on Done ticket
    await composer.getByRole('button', { name: 'Comment' }).click();
    const renderedMedia = page.locator('.activity-section .media-viewport img');
    await expect(renderedMedia.first()).toBeVisible();

    // Scroll the split detail pane to Activity + SVG preview while keeping left rail peek banner at top
    await page.evaluate(() => {
      const splitScrollHost =
        document.querySelector('.surface--split')?.closest('.issues-split-detail') ??
        document.querySelector('.surface--split');
      const activity = document.querySelector('.surface--split .activity-section');
      if (splitScrollHost instanceof HTMLElement && activity instanceof HTMLElement) {
        const hostRect = splitScrollHost.getBoundingClientRect();
        const actRect = activity.getBoundingClientRect();
        splitScrollHost.scrollTop += actRect.top - hostRect.top - 16;
      } else if (activity instanceof HTMLElement) {
        activity.scrollIntoView({ block: 'start' });
      }
      document.documentElement.scrollTop = 0;
      const mainEl = document.getElementById('main');
      if (mainEl) mainEl.scrollTop = 0;
    });
    await peekBanner.scrollIntoViewIfNeeded();

    // Light 1440x900 screenshot
    await applyTheme(page, 'light');
    const lightPath = await annotatedScreenshot(page, testInfo, {
      name: '01-split-done-svg-light',
      annotations: [
        {
          selector: '[data-testid="hidden-peek-filter-banner"]',
          label: 'Done peek banner preserves ?peek=KAN-561',
          note: 'Non-blocking Done filter hint pill with Show all states action',
        },
        {
          selector: '.activity-section .media-viewport img',
          label: 'Inline .svg preview in submitted comment',
          note: 'Rendered via MediaViewport with CSP sandbox shield',
        },
        {
          selector: '[data-testid="comment-composer"]',
          label: 'Active CommentComposer on Done ticket',
          note: 'Available with COMMENT capability even without EDIT',
        },
      ],
    });
    copyFileSync(lightPath, resolve(SCREENSHOT_DIR, 'desktop-split-done-svg-light-1440x900.png'));

    // Dark 1440x900 screenshot
    await applyTheme(page, 'dark');
    const darkPath = await annotatedScreenshot(page, testInfo, {
      name: '02-split-done-svg-dark',
      annotations: [
        {
          selector: '[data-testid="hidden-peek-filter-banner"]',
          label: 'Dark theme Done peek banner',
        },
        {
          selector: '.activity-section .media-viewport img',
          label: 'Inline .svg preview in dark mode',
        },
      ],
    });
    copyFileSync(darkPath, resolve(SCREENSHOT_DIR, 'desktop-split-done-svg-dark-1440x900.png'));
  });

  test('02-drawer-and-responsive-done-svg: renders Done comment + SVG across Drawer, Tablet, Mobile', async ({
    page,
  }, testInfo) => {
    const { handlers } = createMocks();
    await page.unroute('**/api/v1/**');
    await mockApi(page, handlers);

    if (testInfo.project.name === 'tablet-portrait') {
      await page.setViewportSize({ width: 768, height: 1024 });
    } else if (testInfo.project.name === 'mobile') {
      await page.setViewportSize({ width: 390, height: 844 });
    } else {
      await page.setViewportSize({ width: 1440, height: 900 });
    }
    await page.goto('/projects/KAN/issues?layout=board&peek=KAN-561');
    const composer = page.getByTestId('comment-composer');
    await expect(composer).toBeVisible();

    await page.getByTestId('comment-file-input').setInputFiles({
      name: 'architecture.svg',
      mimeType: 'image/svg+xml',
      buffer: Buffer.from(SAFE_TEST_SVG, 'utf-8'),
    });
    await expect(page.getByTestId('comment-textarea')).toHaveValue(/attachment:\/\/att_/);
    await composer.getByRole('button', { name: 'Comment' }).click();
    await expect(page.locator('.activity-section .media-viewport img').first()).toBeVisible();

    if (testInfo.project.name === 'desktop') {
      await applyTheme(page, 'light');
      const drawerPath = await annotatedScreenshot(page, testInfo, {
        name: '03-drawer-done-svg-light',
        annotations: [
          {
            selector: '.surface--drawer',
            label: 'Done ticket open in Board Drawer',
          },
          {
            selector: '.activity-section .media-viewport img',
            label: 'Uploaded .svg rendered inline inside Drawer comment',
          },
        ],
      });
      copyFileSync(drawerPath, resolve(SCREENSHOT_DIR, 'desktop-drawer-done-svg-light-1440x900.png'));
    } else if (testInfo.project.name === 'tablet-portrait') {
      await page.setViewportSize({ width: 768, height: 1024 });
      await applyTheme(page, 'light');
      const tabPath = await annotatedScreenshot(page, testInfo, {
        name: '04-tablet-done-svg',
        annotations: [
          {
            selector: '[data-testid="comment-composer"]',
            label: 'Tablet 768x1024 CommentComposer on Done ticket',
          },
          {
            selector: '.activity-section .media-viewport img',
            label: 'Responsive inline SVG preview',
          },
        ],
      });
      copyFileSync(tabPath, resolve(SCREENSHOT_DIR, 'tablet-768x1024.png'));
    } else if (testInfo.project.name === 'mobile') {
      await page.setViewportSize({ width: 390, height: 844 });
      await applyTheme(page, 'light');
      const mobPath = await annotatedScreenshot(page, testInfo, {
        name: '05-mobile-done-svg',
        annotations: [
          {
            selector: '[data-testid="comment-composer"]',
            label: 'Mobile 390x844 CommentComposer on Done ticket',
          },
          {
            selector: '.activity-section .media-viewport img',
            label: 'Mobile inline SVG preview',
          },
        ],
      });
      copyFileSync(mobPath, resolve(SCREENSHOT_DIR, 'mobile-390x844.png'));
    }
  });
});
