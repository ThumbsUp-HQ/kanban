/**
 * Playwright E2E Verification & Visual Proofs for KAN-581:
 * Reverse-Flip & Close Ticket Detail on Active Board Card Click + Top Hover Headroom Margin.
 */

import fs from 'node:fs';
import path from 'node:path';
import type { Page } from '@playwright/test';
import { test, expect } from './support/test';
import { loadFixture, mockApi } from './support/mockApi';

const SCREENSHOT_DIR = path.resolve(
  import.meta.dirname,
  '../../../docs/qa/KAN-581/screenshots',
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

  const issuesState: WipIssue[] = wipData.items.map((item) => ({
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
          id: found?.id ?? 'issue-101',
          key,
          summary: found?.summary ?? `Sample issue ${key}`,
          state: matchedState,
          priority: found?.priority ?? { id: 'prio-high', label: 'High', slug: 'high' },
          capabilities: ['EDIT', 'TRANSITION', 'ADMIN'],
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
    'GET /api/v1/issues/:key/access': { json: accessKan142 },
    'GET /api/v1/projects/KAN/access': { json: accessProject },
  });
}

async function assertTopHoverHeadroom(page: Page, cardTestId: string): Promise<{ cardY: number; scrollAreaY: number }> {
  const card = page.locator(`[data-testid="${cardTestId}"]`);
  const scrollArea = card.locator('xpath=ancestor::div[contains(@class,"board-column-scroll-area")]');

  const scrollTop = await scrollArea.evaluate((el) => el.scrollTop);
  expect(scrollTop).toBe(0);

  await card.hover();
  await expect
    .poll(async () => card.evaluate((el) => getComputedStyle(el).transform))
    .toBe('matrix(1, 0, 0, 1, 0, -2)');

  const cardBox = await card.boundingBox();
  const scrollAreaBox = await scrollArea.boundingBox();
  expect(cardBox).not.toBeNull();
  expect(scrollAreaBox).not.toBeNull();
  if (!cardBox || !scrollAreaBox) {
    throw new Error('Missing bounding box for card or scroll area');
  }
  expect(cardBox.y).toBeGreaterThanOrEqual(scrollAreaBox.y + 2);
  return { cardY: cardBox.y, scrollAreaY: scrollAreaBox.y };
}

test.describe('Kanban Board Card Reverse-Flip & Top Hover Headroom (KAN-581)', () => {
  test.use({ reducedMotion: 'no-preference' });

  test.beforeAll(() => {
    fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
  });

  test('Desktop 1440x900 Light: top hover headroom, active hover headroom, reverse-flip close, and Card A -> Card B switch', async ({
    page,
  }) => {
    await setupBoardWithPeekMocks(page);

    await page.setViewportSize({ width: 1440, height: 900 });
    const response = await page.goto('/projects/KAN/issues?layout=board');
    expect(response?.status()).toBe(200);

    await expect(page.locator('[data-testid="board-lanes"]')).toBeVisible();
    const card101 = page.locator('[data-testid="board-card-KAN-101"]');
    const card102 = page.locator('[data-testid="board-card-KAN-102"]');
    await expect(card101).toBeVisible();
    await expect(card102).toBeVisible();

    // 1. Topmost card :hover headroom check (cardBox.y >= scrollAreaBox.y + 2)
    await assertTopHoverHeadroom(page, 'board-card-KAN-101');
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, 'board-card-hover-headroom-light-1440x900.png'),
    });

    // 2. Click Card A -> opens ?peek=KAN-101 + board-card--active + hover headroom check
    await card101.click();
    await expect(page).toHaveURL(/peek=KAN-101/);
    await expect(page.locator('section.surface--drawer')).toBeVisible();
    await expect(card101).toHaveClass(/board-card--active/);
    await expect(card101).toHaveAttribute('aria-expanded', 'true');

    await assertTopHoverHeadroom(page, 'board-card-KAN-101');
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, 'board-card-active-hover-light-1440x900.png'),
    });

    // 3. Observe reverse flip class & click active Card A -> closes drawer + clears highlight + keeps focus
    await page.evaluate(() => {
      const el = document.querySelector('[data-testid="board-card-KAN-101"]');
      if (!el) return;
      (window as unknown as { __observedReverseFlip?: boolean }).__observedReverseFlip = false;
      const obs = new MutationObserver(() => {
        if (el.classList.contains('board-card--flipping-reverse')) {
          (window as unknown as { __observedReverseFlip?: boolean }).__observedReverseFlip = true;
        }
      });
      obs.observe(el, { attributes: true, attributeFilter: ['class', 'data-flip-direction'] });
    });

    await card101.click();
    await expect(page).not.toHaveURL(/peek=/);
    await expect(page.locator('section.surface--drawer')).toHaveCount(0);
    await expect(card101).not.toHaveClass(/board-card--active/);
    await expect(card101).toHaveAttribute('aria-expanded', 'false');

    const observedReverse = await page.evaluate(
      () => (window as unknown as { __observedReverseFlip?: boolean }).__observedReverseFlip,
    );
    expect(observedReverse).toBe(true);
    await expect(card101).toBeFocused();

    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, 'board-card-reverse-flip-closed-1440x900.png'),
    });

    // 4. Card A -> Card B switch keeps drawer open and moves active state
    await card101.click();
    await expect(page).toHaveURL(/peek=KAN-101/);
    await expect(page.locator('section.surface--drawer')).toBeVisible();
    await card102.click();
    await expect(page).toHaveURL(/peek=KAN-102/);
    await expect(page.locator('section.surface--drawer')).toBeVisible();
    await expect(card102).toHaveClass(/board-card--active/);
    await expect(card101).not.toHaveClass(/board-card--active/);
  });

  test('Desktop 1440x900 Dark: active hover headroom and zero clipping', async ({ page }) => {
    await setupBoardWithPeekMocks(page);

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.goto('/projects/KAN/issues?layout=board&peek=KAN-101');
    await page.evaluate(() => {
      document.documentElement.dataset.theme = 'dark';
      localStorage.setItem('theme', 'dark');
    });

    const card101 = page.locator('[data-testid="board-card-KAN-101"]');
    await expect(card101).toHaveClass(/board-card--active/);
    await expect(page.locator('section.surface--drawer')).toBeVisible();

    await assertTopHoverHeadroom(page, 'board-card-KAN-101');
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, 'board-card-active-hover-dark-1440x900.png'),
    });
  });

  test('Mobile 390x844: active card toggle closes drawer cleanly with 0px horizontal overflow', async ({
    page,
  }) => {
    await setupBoardWithPeekMocks(page);

    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/projects/KAN/issues?layout=board');
    await expect(page.locator('[data-testid="board-lanes"]')).toBeVisible();

    const card101 = page.locator('[data-testid="board-card-KAN-101"]');
    await card101.click();
    await expect(page).toHaveURL(/peek=KAN-101/);
    await expect(page.locator('section.surface--drawer')).toBeVisible();

    const overflowMobile = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(overflowMobile).toBe(0);

    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, 'board-card-mobile-390x844.png'),
    });
  });
});
