/**
 * Playwright E2E Verification & Visual Proofs for Kanban Card Motion & Active Highlight (KAN-572).
 *
 * Verifies:
 * 1. Default board state has zero active cards when ?peek= is absent.
 * 2. Desktop fine-pointer hover produces a subtle -2px lift transform on .board-card.
 * 3. Clicking a card immediately updates ?peek=<KEY>, opens the peek drawer, and applies
 *    persistent .board-card--active + data-active="true" + aria-current="true" highlight.
 * 4. Switching cards moves the highlight; reloading preserves it; closing the peek drawer clears it.
 * 5. Cross-column Pragmatic DnD drag-and-drop still succeeds with 0 console/page errors and 0px horizontal overflow.
 */

import fs from 'node:fs';
import path from 'node:path';
import type { Page } from '@playwright/test';
import { test, expect } from './support/test';
import { loadFixture, mockApi } from './support/mockApi';

const SCREENSHOT_DIR = path.resolve(
  import.meta.dirname,
  '../../../docs/qa/KAN-572/screenshots',
);

interface WipIssue {
  id: string;
  key: string;
  summary: string;
  state_id: string;
  board_rank: string;
  priority?: { id: string; label: string; slug: string };
}

async function setupBoardWithPeekMocks(page: Page) {
  const projectData = loadFixture<Record<string, unknown>>('project-kan');
  const wipData = loadFixture<{ items: WipIssue[] }>('board-kan-wip');
  const meAdam = loadFixture<Record<string, unknown>>('me-adam');
  const systemStatus = loadFixture<Record<string, unknown>>('system-status-prod');
  const accessProject = loadFixture<Record<string, unknown>>('access-project-kan');
  const accessKan142 = loadFixture<Record<string, unknown>>('access-kan-142');
  const activityKan142 = loadFixture<Record<string, unknown>>('activity-kan-142');
  const commentsKan142 = loadFixture<Record<string, unknown>>('comments-kan-142');
  const detailKan142 = loadFixture<Record<string, unknown>>('issue-kan-142-detail');

  const states = (projectData as { states?: { id: string; name: string; group: string }[] }).states ?? [];
  const priorities = (projectData as { priorities?: unknown[] }).priorities ?? [];
  const labels = (projectData as { labels?: unknown[] }).labels ?? [];

  let issuesState: WipIssue[] = wipData.items.map((item) => ({
    ...item,
    assignees: [
      {
        id: 'asg-adam',
        kind: 'principal',
        principal: {
          id: 'u-adam',
          handle: 'adam',
          display_name: 'Adam Outler',
          type: 'USER',
        },
      },
    ],
  }));

  await page.addInitScript(() => {
    document.cookie = '__Host-kb_csrf=csrf-test-token-123; path=/; SameSite=Lax';
  });

  await page.unroute('**/api/v1/**');
  return mockApi(page, {
    'GET /api/v1/me': { json: meAdam },
    'GET /api/v1/auth/me': { json: meAdam },
    'GET /api/v1/users/me': { json: meAdam },
    'GET /api/v1/auth/session': {
      json: { authenticated: true, aal_level: 2, csrf_token: 'csrf-test-token-123', user: meAdam },
    },
    'GET /api/v1/system/status': { json: systemStatus },
    'GET /api/v1/setup/status': { json: { initialized: true, is_initialized: true, requires_setup: false } },
    'GET /api/v1/session/csrf': { json: { csrf_token: 'csrf-test-token-123' } },
    'GET /api/v1/workspaces': {
      json: {
        items: [{ id: 'ws-default', slug: 'kanban', name: '👍kanban Workspace' }],
        active_workspace_id: 'ws-default',
      },
    },
    'GET /api/v1/workspaces/:wsId': {
      json: { id: 'ws-default', slug: 'kanban', name: '👍kanban Workspace', is_current: true },
    },
    'GET /api/v1/notifications': { json: { items: [], unread_count: 0 } },
    'GET /api/v1/projects': { json: { items: [projectData] } },
    'GET /api/v1/projects/KAN': {
      json: {
        ...projectData,
        capabilities: ['PROJECT_ADMIN', 'ISSUE_MOVE', 'EDIT', 'TRANSITION', 'ADMIN'],
      },
    },
    'GET /api/v1/projects/KAN/states': { json: { items: states } },
    'GET /api/v1/projects/KAN/priorities': { json: { items: priorities } },
    'GET /api/v1/projects/KAN/labels': { json: { items: labels } },
    'GET /api/v1/projects/KAN/cycles': { json: { items: [] } },
    'GET /api/v1/projects/KAN/modules': { json: { items: [] } },
    'GET /api/v1/projects/KAN/saved-views': { json: { items: [] } },
    'GET /api/v1/projects/KAN/views': { json: [] },
    'GET /api/v1/projects/KAN/custom-fields': { json: [] },
    'GET /api/v1/issues/:key/custom-fields': { json: [] },
    'GET /api/v1/projects/KAN/docs/tree': { json: { items: [] } },
    'GET /api/v1/projects/KAN/assignee-suggestions': {
      json: {
        items: [{ id: 'u-adam', handle: 'adam', display_name: 'Adam Outler', is_agent: false }],
      },
    },
    'GET /api/v1/projects/KAN/issues': () => ({
      status: 200,
      json: { items: issuesState },
    }),
    'GET /api/v1/issues/:key': (req) => {
      const key = req.params.key ?? 'KAN-101';
      const found = issuesState.find((i) => i.key === key) ?? issuesState[0];
      const matchedState = states.find((s) => s.id === found?.state_id) ?? {
        id: 'state-backlog',
        name: 'Backlog',
        group: 'backlog',
      };
      return {
        status: 200,
        json: {
          ...detailKan142,
          id: found?.id ?? 'iss-wip-1',
          object_id: found?.id ?? 'iss-wip-1',
          key,
          project_key: 'KAN',
          project_name: 'Platform Core',
          summary: found?.summary ?? `Issue ${key}`,
          description_markdown: `Detailed specification for **${key}** in Kanban Board.`,
          state: matchedState,
          state_id: matchedState.id,
          priority: found?.priority ?? { id: 'p-med', label: 'Medium', slug: 'medium' },
          etag: `"etag-${key}"`,
        },
      };
    },
    'GET /api/v1/issues/:key/comments': { json: commentsKan142 },
    'GET /api/v1/issues/:key/activity': { json: activityKan142 },
    'GET /api/v1/issues/:key/links': { json: { outbound: [], inbound: [] } },
    'GET /api/v1/issues/:key/subscription': { json: { subscribed: false } },
    'GET /api/v1/issues/:key/state': { json: { id: 'state-backlog', name: 'Backlog', group: 'backlog' } },
    'GET /api/v1/issues/:key/delete-preview': { json: { can_delete: true, cascade_counts: {} } },
    'GET /api/v1/objects/:id/canonical-url': (req) => ({
      status: 200,
      json: { url: `/projects/KAN/issues/${req.params.id ?? 'KAN-101'}` },
    }),
    'GET /api/v1/objects/:id/access': (req) => {
      if (req.params.id === 'KAN') {
        return { status: 200, json: accessProject };
      }
      return { status: 200, json: accessKan142 };
    },
    'PATCH /api/v1/issues/:key/move': (req) => {
      const key = req.params.key ?? 'KAN-101';
      const body = (req.body ?? {}) as { state_id?: string; board_rank?: string };
      issuesState = issuesState.map((item) =>
        item.key === key
          ? {
              ...item,
              state_id: body.state_id ?? item.state_id,
              board_rank: body.board_rank ?? item.board_rank,
            }
          : item,
      );
      return {
        status: 200,
        json: {
          issue_key: key,
          state_id: body.state_id ?? 'state-todo',
          board_rank: body.board_rank ?? '0000000000000500',
          rebalance_scheduled: false,
        },
      };
    },
    'POST /api/v1/issues/:key/move': (req) => {
      const key = req.params.key ?? 'KAN-101';
      const body = (req.body ?? {}) as { state_id?: string; board_rank?: string };
      issuesState = issuesState.map((item) =>
        item.key === key
          ? {
              ...item,
              state_id: body.state_id ?? item.state_id,
              board_rank: body.board_rank ?? item.board_rank,
            }
          : item,
      );
      return {
        status: 200,
        json: {
          issue_key: key,
          state_id: body.state_id ?? 'state-todo',
          board_rank: body.board_rank ?? '0000000000000500',
          rebalance_scheduled: false,
        },
      };
    },
  });
}

test.describe('Kanban Board Card Motion & Persistent Active Highlight (KAN-572)', () => {
  test.use({ reducedMotion: 'no-preference' });

  test.beforeAll(() => {
    fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
  });

  test('Desktop 1440x900: hover lift, click flip + immediate peek, active card switching, reload persistence, close clear, and DnD', async ({
    page,
  }) => {
    const recorder = await setupBoardWithPeekMocks(page);

    await page.setViewportSize({ width: 1440, height: 900 });
    const response = await page.goto('/projects/KAN/issues?layout=board');
    expect(response?.status()).toBe(200);

    await expect(page.locator('[data-testid="board-lanes"]')).toBeVisible();
    const card101 = page.locator('[data-testid="board-card-KAN-101"]');
    const card102 = page.locator('[data-testid="board-card-KAN-102"]');
    await expect(card101).toBeVisible();
    await expect(card102).toBeVisible();

    // 1. Default state: zero active cards when ?peek= is absent
    expect(await page.locator('.board-card--active').count()).toBe(0);
    expect(await page.locator('.board-card[data-active="true"]').count()).toBe(0);
    expect(await page.locator('.board-card[aria-current="true"]').count()).toBe(0);

    const overflowDesktop = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(overflowDesktop).toBe(0);

    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, 'board-card-default-light-1440x900.png'),
    });

    // 2. Hover state: hover() produces translateY(-2px) matrix transform on .board-card
    await card101.hover();
    await expect
      .poll(async () =>
        card101.evaluate((el) => getComputedStyle(el).transform),
      )
      .toBe('matrix(1, 0, 0, 1, 0, -2)');

    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, 'board-card-hover-lift-light-1440x900.png'),
    });

    // 3. Click card -> immediate URL ?layout=board&peek=KAN-101, peek drawer opens, active highlight applies
    await card101.click();
    await expect(page).toHaveURL(/layout=board/);
    await expect(page).toHaveURL(/peek=KAN-101/);
    await expect(page.locator('section.surface--drawer')).toBeVisible();
    await expect(card101).toHaveClass(/board-card--active/);
    await expect(card101).toHaveAttribute('data-active', 'true');
    await expect(card101).toHaveAttribute('aria-current', 'true');
    expect(await page.locator('.board-card--active').count()).toBe(1);

    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, 'board-card-active-peek-light-1440x900.png'),
    });

    // 4. Dark theme active card + peek drawer
    await page.evaluate(() => {
      document.documentElement.setAttribute('data-theme', 'dark');
    });
    await expect(card101).toHaveClass(/board-card--active/);
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, 'board-card-active-peek-dark-1440x900.png'),
    });

    // Restore light theme for subsequent checks
    await page.evaluate(() => {
      document.documentElement.setAttribute('data-theme', 'light');
    });

    // 5. Close peek drawer -> active card clears (count === 0)
    await page.locator('button[aria-label="Close issue panel"]').click();
    await expect(page.locator('section.surface--drawer')).toBeHidden();
    await expect
      .poll(async () => page.locator('.board-card--active').count())
      .toBe(0);
    await expect(page).not.toHaveURL(/peek=KAN-101/);

    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, 'board-card-peek-closed-cleared-1440x900.png'),
    });

    // 6. Click second card -> switches active highlight to KAN-102
    await card102.click();
    await expect(page).toHaveURL(/peek=KAN-102/);
    await expect(page.locator('section.surface--drawer')).toBeVisible();
    await expect(card102).toHaveClass(/board-card--active/);
    await expect(card101).not.toHaveClass(/board-card--active/);
    expect(await page.locator('.board-card--active').count()).toBe(1);

    // 7. Reload with ?layout=board&peek=KAN-102 preserves active highlight
    await page.reload();
    await expect(page.locator('[data-testid="board-lanes"]')).toBeVisible();
    await expect(page.locator('section.surface--drawer')).toBeVisible();
    await expect(page.locator('[data-testid="board-card-KAN-102"]')).toHaveClass(/board-card--active/);
    await expect(page.locator('[data-testid="board-card-KAN-102"]')).toHaveAttribute('data-active', 'true');
    await expect(page.locator('[data-testid="board-card-KAN-102"]')).toHaveAttribute('aria-current', 'true');
    expect(await page.locator('.board-card--active').count()).toBe(1);

    // Close drawer before drag check
    await page.locator('button[aria-label="Close issue panel"]').click();
    await expect(page.locator('section.surface--drawer')).toBeHidden();
    await expect
      .poll(async () => page.locator('.board-card--active').count())
      .toBe(0);

    // 8. Cross-column drag-and-drop still works with zero regression
    const todoCol = page.locator('[data-testid="board-column-state-todo"]');
    await expect(card101).toHaveAttribute('draggable', 'true');
    await card101.dragTo(todoCol, {
      sourcePosition: { x: 20, y: 8 },
      targetPosition: { x: 160, y: 350 },
    });

    await expect
      .poll(() =>
        recorder.calls.some(
          (c) =>
            (c.method === 'PATCH' || c.method === 'POST') &&
            c.path.includes('/api/v1/issues/KAN-101/move'),
        ),
      )
      .toBe(true);
  });

  test('Tablet 768x1024 and Mobile 390x844: active highlight and zero horizontal overflow', async ({
    page,
  }) => {
    await setupBoardWithPeekMocks(page);

    // Tablet 768x1024
    await page.setViewportSize({ width: 768, height: 1024 });
    await page.goto('/projects/KAN/issues?layout=board&peek=KAN-101');
    await expect(page.locator('[data-testid="board-lanes"]')).toBeVisible();
    await expect(page.locator('[data-testid="board-card-KAN-101"]')).toHaveClass(/board-card--active/);

    const tabletOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(tabletOverflow).toBe(0);

    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, 'board-card-tablet-768x1024.png'),
    });

    // Mobile 390x844
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/projects/KAN/issues?layout=board&peek=KAN-101');
    await expect(page.locator('[data-testid="board-lanes"]')).toBeVisible();
    await expect(page.locator('[data-testid="board-card-KAN-101"]')).toHaveClass(/board-card--active/);

    const mobileOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(mobileOverflow).toBe(0);

    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, 'board-card-mobile-390x844.png'),
    });
  });
});
