// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Multi-viewport Light & Dark annotated Playwright verification screenshots for KAN-921:
 * Proves strict oldest-first (ASC) interleaved All timeline, zero duplicate COMMENT_CREATED rows,
 * History tab chronological progression, "Load newer activity" pagination control,
 * >= 44px mobile tabs, and zero horizontal overflow across Desktop (1440x900),
 * Tablet (1024x768), and Mobile (390x844).
 */

import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import type { Page } from '@playwright/test';
import { test, expect } from '../support/test';
import { annotatedScreenshot } from '../support/annotate';
import { loadFixture, mockApi } from '../support/mockApi';

const SCREENSHOT_DIR = resolve(
  import.meta.dirname,
  '../../../../docs/qa/KAN-921/screenshots',
);
mkdirSync(SCREENSHOT_DIR, { recursive: true });

const ISSUE_ID = '92100000-0000-7000-8000-000000000001';
const COMMENT_ID = 'c9210000-0000-7000-8000-000000000001';

const mockIssueKan921 = {
  id: ISSUE_ID,
  key: 'KAN-921',
  object_id: ISSUE_ID,
  project_key: 'KAN',
  project_name: 'Platform Core',
  summary: 'Enforce causal complete_work order and ASC interleaved timeline',
  description_markdown: 'Verify strict oldest-first chronological Activity feed ordering.',
  priority: {
    slug: 'high',
    label: 'High',
    emoji: '⚡',
    sort_order: 2,
    sla_target: null,
  },
  state: {
    id: 'state-done',
    name: 'Done',
    group: 'completed',
  },
  issue_permissions: ['issue:view', 'issue:comment'],
  etag: '"etag-kan-921"',
};

const mockActivityFixture = {
  tab: 'all',
  counts: {
    all: 7,
    comments: 1,
    history: 4,
    gates: 2,
  },
  items: [
    {
      id: 'act-921-1',
      chain_seq: 1,
      category: 'HISTORY',
      event_type: 'ISSUE_CREATED',
      actor: {
        id: '01930000-0000-7000-8000-000000000001',
        type: 'USER',
        handle: 'adam',
        display_name: 'Adam Outler',
      },
      created_at: '2026-12-28T07:06:00Z',
      payload: {},
    },
    {
      id: 'act-921-2',
      chain_seq: 2,
      category: 'HISTORY',
      event_type: 'STATE_CHANGED',
      actor: {
        id: '01930000-0000-7000-8000-000000000001',
        type: 'USER',
        handle: 'adam',
        display_name: 'Adam Outler',
      },
      created_at: '2026-12-28T09:15:00Z',
      payload: {
        from_state: 'Todo',
        to_state: 'In Progress',
      },
    },
    {
      id: 'act-921-3',
      chain_seq: 3,
      category: 'COMMENT',
      event_type: 'COMMENT_CREATED',
      actor: {
        id: '01930000-0000-7000-8000-000000000001',
        type: 'USER',
        handle: 'adam',
        display_name: 'Adam Outler',
      },
      created_at: '2026-12-28T14:40:00Z',
      payload: {
        comment_id: COMMENT_ID,
      },
    },
    {
      id: 'act-921-4',
      chain_seq: 4,
      category: 'AGENT_GATE',
      event_type: 'GATE_PENDING',
      actor: {
        id: '01930000-0000-7000-8000-000000000001',
        type: 'USER',
        handle: 'adam',
        display_name: 'Adam Outler',
      },
      created_at: '2026-12-28T15:37:00Z',
      payload: {
        hook_name: 'reality-checker',
        harness: 'in_app_sdk (gemini/gemini-4-hydrogen-medium)',
        harness_kind: 'in_app_sdk',
        repo_mount_ro: true,
      },
    },
    {
      id: 'act-921-5',
      chain_seq: 5,
      category: 'AGENT_GATE',
      event_type: 'GATE_APPROVED',
      actor: {
        id: '01930000-0000-7000-8000-000000000002',
        type: 'AGENT',
        slug: 'reality-checker',
        display_name: 'Reality Checker',
      },
      created_at: '2026-12-28T15:43:00.100Z',
      payload: {
        hook_name: 'reality-checker',
        execution_latency_ms: 812,
        verdict_sha256: 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
        execution_id: 'exec-921-rc',
        has_transcript: true,
      },
    },
    {
      id: 'act-921-6',
      chain_seq: 6,
      category: 'HISTORY',
      event_type: 'STATE_CHANGED',
      actor: {
        id: '01930000-0000-7000-8000-000000000001',
        type: 'USER',
        handle: 'adam',
        display_name: 'Adam Outler',
      },
      created_at: '2026-12-28T15:43:00.200Z',
      payload: {
        from_state: 'In Progress',
        to_state: 'Done',
      },
    },
    {
      id: 'act-921-7',
      chain_seq: 7,
      category: 'HISTORY',
      event_type: 'WORK_COMPLETED',
      actor: {
        id: '01930000-0000-7000-8000-000000000001',
        type: 'USER',
        handle: 'adam',
        display_name: 'Adam Outler',
      },
      created_at: '2026-12-28T15:43:00.300Z',
      payload: {
        qa_dir: 'docs/qa/KAN-921/',
      },
    },
  ],
  next_cursor: 'cursor-newer-921',
};

const mockCommentsFixture = {
  items: [
    {
      id: COMMENT_ID,
      issue_id: ISSUE_ID,
      parent_comment_id: null,
      author_id: '01930000-0000-7000-8000-000000000001',
      author: {
        id: '01930000-0000-7000-8000-000000000001',
        handle: 'adam',
        display_name: 'Adam Outler',
      },
      body_markdown: 'Verification Proof submitted: all unit and causal order checks passed.',
      created_at: '2026-12-28T14:40:00.400Z',
      edited_at: null,
      deleted: false,
      etag: '"etag-c921"',
      reactions: [{ emoji: '🚀', count: 2, reacted_by_me: true }],
      replies: [],
    },
  ],
  next_cursor: null,
};

async function setupKan921Mocks(page: Page): Promise<void> {
  await page.unroute('**/api/v1/**');
  const meAdam = loadFixture<Record<string, unknown>>('me-adam');
  const rawProject = loadFixture<Record<string, unknown>>('project-kan');
  const projectKan = {
    ...rawProject,
    identifier: 'KAN',
    capabilities: ['VIEW', 'COMMENT', 'EDIT', 'ADMIN'],
    is_project_admin: true,
  };
  await mockApi(page, {
    'GET /api/v1/me': { json: meAdam },
    'GET /api/v1/auth/me': { json: meAdam },
    'GET /api/v1/users/me': { json: meAdam },
    'GET /api/v1/auth/session': {
      json: {
        authenticated: true,
        aal_level: 2,
        csrf_token: 'test-csrf-token-921',
        user: meAdam,
      },
    },
    'GET /api/v1/session/csrf': { json: { csrf_token: 'test-csrf-token-921' } },
    'GET /api/v1/setup/status': {
      json: { initialized: true, is_initialized: true, requires_setup: false },
    },
    'GET /api/v1/system/status': { json: loadFixture('system-status-prod') },
    'GET /api/v1/workspaces': {
      json: [
        {
          id: '01918a22-0000-7000-8000-000000000001',
          name: 'Primary Workspace',
          slug: 'kanban',
          is_current: true,
        },
      ],
    },
    'GET /api/v1/projects': { json: [projectKan] },
    'GET /api/v1/projects/KAN': { json: projectKan },
    'GET /api/v1/projects/KAN/cycles': { json: [] },
    'GET /api/v1/projects/KAN/modules': { json: [] },
    'GET /api/v1/projects/KAN/public-shares': { json: [] },
    'GET /api/v1/projects/KAN/views': { json: { items: [] } },
    'GET /api/v1/projects/KAN/members': { json: [] },
    'GET /api/v1/projects/KAN/states': {
      json: [
        { id: 'state-backlog', name: 'Backlog', group: 'backlog', sort_order: 1 },
        { id: 'state-todo', name: 'Todo', group: 'unstarted', sort_order: 2 },
        { id: 'state-in-progress', name: 'In Progress', group: 'started', sort_order: 3 },
        { id: 'state-done', name: 'Done', group: 'completed', sort_order: 4 },
      ],
    },
    'GET /api/v1/projects/KAN/issues': { json: [mockIssueKan921] },
    'GET /api/v1/projects/KAN/priorities': {
      json: [{ slug: 'high', label: 'High', emoji: '⚡', sort_order: 2 }],
    },
    'GET /api/v1/projects/KAN/labels': { json: [] },
    'GET /api/v1/projects/KAN/assignee-suggestions': { json: { items: [] } },
    'GET /api/v1/projects/KAN/custom-fields': { json: [] },
    'GET /api/v1/notifications': { json: { items: [], unread_count: 0 } },
    'GET /api/v1/issues/KAN-921': { json: mockIssueKan921 },
    'GET /api/v1/issues/:id/subscription': { json: { items: [], subscribed: false } },
    'GET /api/v1/objects/:id/canonical-url': {
      json: { url: 'http://127.0.0.1:4191/projects/KAN/issues/KAN-921' },
    },
    'GET /api/v1/objects/:id/access': { json: loadFixture('access-project-kan') },
    'GET /api/v1/issues/KAN-921/activity': { json: mockActivityFixture },
    'GET /api/v1/issues/KAN-921/comments': { json: mockCommentsFixture },
  });
}

async function applyTheme(page: Page, theme: 'light' | 'dark'): Promise<void> {
  await page.evaluate((t) => {
    document.documentElement.setAttribute('data-theme', t);
    localStorage.setItem('kb:theme', t);
  }, theme);
  await page.waitForTimeout(100);
}

test.describe('KAN-921 Multi-Viewport Chronological Activity Screenshots', () => {
  test.beforeEach(async ({ context, page }) => {
    process.env.QA_TICKET_ID = 'KAN-921';
    await context.addCookies([
      {
        name: 'kb_csrf',
        value: 'test-csrf-token-921',
        domain: '127.0.0.1',
        path: '/',
      },
    ]);
    await setupKan921Mocks(page);
  });

  test('01-all-light: All tab ASC interleaved timeline in Light theme', async ({
    page,
  }, testInfo) => {
    await page.goto('/projects/KAN/issues/KAN-921');
    await expect(page.locator('.surface--full')).toBeVisible();
    await applyTheme(page, 'light');

    const activitySection = page.locator('.activity-section');
    await expect(activitySection).toBeVisible();

    const commentCard = page.locator(`#comment-${COMMENT_ID}`);
    await expect(commentCard).toBeVisible();

    const tabPanel = page.locator('#activity-tabpanel-all');
    const rowTexts = await tabPanel
      .locator('.activity-event-row, .comment-card')
      .allTextContents();

    // Zero duplicate COMMENT_CREATED row when hydrated CommentCard exists
    expect(rowTexts.some((t) => t.includes('comment created'))).toBe(false);

    // Strict oldest-first causal progression
    const idxCreated = rowTexts.findIndex((t) => t.includes('issue created'));
    const idxProgress = rowTexts.findIndex((t) => t.includes('Todo to In Progress'));
    const idxComment = rowTexts.findIndex((t) => t.includes('Verification Proof submitted'));
    const idxGatePending = rowTexts.findIndex((t) => t.includes('evaluating gate'));
    const idxGateApproved = rowTexts.findIndex((t) => t.includes('approved transition'));
    const idxDone = rowTexts.findIndex((t) => t.includes('In Progress to Done'));
    const idxWorkCompleted = rowTexts.findIndex((t) => t.includes('work completed'));

    expect(idxCreated).toBeGreaterThanOrEqual(0);
    expect(idxProgress).toBeGreaterThan(idxCreated);
    expect(idxComment).toBeGreaterThan(idxProgress);
    expect(idxGatePending).toBeGreaterThan(idxComment);
    expect(idxGateApproved).toBeGreaterThan(idxGatePending);
    expect(idxDone).toBeGreaterThan(idxGateApproved);
    expect(idxWorkCompleted).toBeGreaterThan(idxDone);

    await expect(page.getByRole('button', { name: 'Load newer activity' })).toBeVisible();

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    );
    expect(overflow).toBe(true);

    if (testInfo.project.name === 'mobile') {
      const tabHeights = await page
        .locator('.activity-tab')
        .evaluateAll((els) => els.map((el) => el.getBoundingClientRect().height));
      for (const h of tabHeights) {
        expect(h).toBeGreaterThanOrEqual(44);
      }
    }

    await activitySection.scrollIntoViewIfNeeded();

    await annotatedScreenshot(page, testInfo, {
      name: '01-all-light',
      fullPage: true,
      annotations: [
        {
          selector: '.activity-tablist',
          label: '4-tab bar (All active, >=44px mobile touch target)',
        },
        {
          selector: `#comment-${COMMENT_ID}`,
          label: 'Interleaved CommentCard (chain_seq=3, zero duplicate COMMENT_CREATED)',
        },
        {
          selector: '[data-testid="gate-pending-row"]',
          label: 'GATE_PENDING (chain_seq=4, strictly after comment)',
        },
        {
          selector: '[data-testid="gate-approved-row"]',
          label: 'GATE_APPROVED -> STATE_CHANGED -> WORK_COMPLETED (ASC)',
        },
        {
          selector: '.activity-feed__load-older',
          label: 'Load newer activity pagination button',
        },
      ],
    });
  });

  test('02-history-dark: History tab ASC progression in Dark theme', async ({
    page,
  }, testInfo) => {
    await page.goto('/projects/KAN/issues/KAN-921');
    await expect(page.locator('.surface--full')).toBeVisible();
    await applyTheme(page, 'dark');

    const historyTab = page.getByTestId('activity-tab-history');
    await historyTab.click();
    await expect(historyTab).toHaveAttribute('aria-selected', 'true');

    const tabPanel = page.locator('#activity-tabpanel-history');
    await expect(tabPanel).toBeVisible();
    const rowTexts = await tabPanel.locator('.activity-event-row').allTextContents();

    const idxCreated = rowTexts.findIndex((t) => t.includes('issue created'));
    const idxProgress = rowTexts.findIndex((t) => t.includes('Todo to In Progress'));
    const idxDone = rowTexts.findIndex((t) => t.includes('In Progress to Done'));
    const idxWorkCompleted = rowTexts.findIndex((t) => t.includes('work completed'));

    expect(idxCreated).toBe(0);
    expect(idxProgress).toBe(1);
    expect(idxDone).toBe(2);
    expect(idxWorkCompleted).toBe(3);

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    );
    expect(overflow).toBe(true);

    if (testInfo.project.name === 'mobile') {
      const tabHeights = await page
        .locator('.activity-tab')
        .evaluateAll((els) => els.map((el) => el.getBoundingClientRect().height));
      for (const h of tabHeights) {
        expect(h).toBeGreaterThanOrEqual(44);
      }
    }

    await page.locator('.activity-section').scrollIntoViewIfNeeded();

    await annotatedScreenshot(page, testInfo, {
      name: '02-history-dark',
      fullPage: true,
      annotations: [
        {
          selector: '[data-testid="activity-tab-history"]',
          label: 'History tab active (Dark theme)',
        },
        {
          selector: '#activity-tabpanel-history .activity-event-row:first-child',
          label: 'Oldest row first: issue created (07:06)',
        },
        {
          selector: '#activity-tabpanel-history .activity-event-row:nth-child(4)',
          label: 'Newest row last: work completed (15:43)',
        },
      ],
    });
  });
});
