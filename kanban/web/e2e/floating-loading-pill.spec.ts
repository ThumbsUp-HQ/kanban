/**
 * Playwright E2E & Visual Verification for KAN-571:
 * Move "Loading additional issues..." from Top Flow Banner to Floating Bottom Status Pill
 * (Eliminate Layout Shift).
 * Plain ASCII hyphens only.
 */

import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import type { Page } from '@playwright/test';
import { test, expect } from './support/test';
import { mockApi, loadFixture, type MockHandlers } from './support/mockApi';

const REPO_ROOT = resolve(import.meta.dirname, '../../..');
const QA_DIR = resolve(REPO_ROOT, 'docs/qa/KAN-571');
const SCREENSHOTS_DIR = resolve(QA_DIR, 'screenshots');

interface DeferredGate {
  promise: Promise<void>;
  resolve: () => void;
}

function createGate(): DeferredGate {
  let resolveFn!: () => void;
  const promise = new Promise<void>((res) => {
    resolveFn = res;
  });
  return { promise, resolve: resolveFn };
}

function getKan571Handlers(): MockHandlers {
  const projectKan = loadFixture<Record<string, unknown>>('project-kan');
  const meAdam = loadFixture<Record<string, unknown>>('me-adam');
  const meAdmin = {
    ...meAdam,
    id: 'user-adam',
    handle: '@adam',
    display_name: 'Adam Outler',
    email: 'adam@example.com',
    is_server_admin: true,
    is_workspace_admin: true,
    workspace_role: 'WORKSPACE_ADMIN',
  };

  const projectCatalog = [
    {
      id: '01a1e706-8153-72a8-a253-2f44444546bc',
      identifier: 'KAN',
      name: 'Kanban Platform',
      description_markdown: 'Core agent-first Kanban board, tickets, and workflows.',
      icon_type: 'letters',
      icon_emoji: null,
      icon_url: null,
      workspace_id: 'ws-default',
      workspace_name: 'General',
      workspace_slug: 'default',
      workspace_icon_type: 'emoji',
      workspace_icon_emoji: '👍',
      workspace_icon_url: null,
      modules_enabled: true,
      is_project_admin: true,
      capabilities: ['ADMIN', 'EDIT', 'VIEW'],
    },
  ];

  return {
    'GET /api/v1/system/status': { json: loadFixture('system-status-prod') },
    'GET /api/v1/setup/status': {
      json: { initialized: true, is_initialized: true, requires_setup: false },
    },
    'GET /api/v1/users/me': { json: meAdmin },
    'GET /api/v1/auth/me': { json: meAdmin },
    'GET /api/v1/me': { json: meAdmin },
    'GET /api/v1/auth/session': {
      json: {
        authenticated: true,
        aal_level: 2,
        user: meAdmin,
        csrf_token: 'csrf-token-kan-571',
      },
    },
    'GET /api/v1/session/csrf': { json: { csrf_token: 'csrf-token-kan-571' } },
    'GET /api/v1/notifications': { json: { items: [], unread_count: 0 } },
    'GET /api/v1/workspaces': {
      json: [
        {
          id: 'ws-default',
          name: 'General',
          slug: 'default',
          is_current: true,
          role: 'WORKSPACE_ADMIN',
          icon_type: 'emoji',
          icon_emoji: '👍',
          icon_url: null,
        },
      ],
    },
    'GET /api/v1/projects': {
      json: {
        items: projectCatalog,
      },
    },
    'GET /api/v1/projects/:key': (req) => {
      const key = req.params.key ?? 'KAN';
      const found = projectCatalog.find((p) => p.identifier === key) ?? projectCatalog[0];
      return {
        json: {
          ...projectKan,
          ...found,
          key: found?.identifier ?? key,
        },
      };
    },
    'GET /api/v1/projects/:key/states': {
      json: {
        items: [
          { id: 'state-backlog', name: 'Backlog', group: 'backlog' },
          { id: 'state-todo', name: 'Todo', group: 'unstarted' },
          { id: 'state-in-progress', name: 'In Progress', group: 'started', wip_soft: 4 },
          { id: 'state-done', name: 'Done', group: 'completed' },
        ],
      },
    },
    'GET /api/v1/projects/:key/docs': { json: { items: [] } },
    'GET /api/v1/projects/:key/docs/tree': { json: [] },
    'GET /api/v1/docs/:doc_ref/tree': { json: [] },
    'GET /api/v1/projects/:key/pages': { json: { items: [] } },
    'GET /api/v1/projects/:key/views': { json: { items: [] } },
    'GET /api/v1/projects/:key/cycles': { json: { items: [] } },
    'GET /api/v1/projects/:key/modules': { json: { items: [] } },
    'GET /api/v1/projects/:key/labels': { json: { items: [] } },
    'GET /api/v1/projects/:key/priorities': { json: [] },
    'GET /api/v1/projects/:key/members': { json: { items: [] } },
    'GET /api/v1/projects/:key/assignee-suggestions': { json: { items: [] } },
    'GET /api/v1/projects/:key/custom-fields': { json: [] },
    'GET /api/v1/objects/:id/access': { json: loadFixture('access-project-kan') },
    'GET /api/v1/objects/:id/canonical-url': { json: loadFixture('canonical-kan-142') },
    'GET /api/v1/issues/:id': (req) => ({
      json: {
        ...loadFixture<Record<string, unknown>>('issue-kan-142-detail'),
        key: req.params.id ?? 'KAN-103',
      },
    }),
    'GET /api/v1/issues/:id/subscription': { json: loadFixture('subscription-kan-142') },
    'GET /api/v1/issues/:id/activity': { json: loadFixture('activity-kan-142') },
    'GET /api/v1/issues/:id/comments': { json: loadFixture('comments-kan-142') },
    'GET /api/v1/issues/:id/links': { json: loadFixture('links-kan-142') },
    'GET /api/v1/issues/:id/custom-fields': { json: [] },
    'GET /api/v1/issues/:id/attachments': { json: { items: [] } },
    'GET /api/v1/issues/:id/workpad': { json: { content_markdown: '', history: [] } },
  };
}

const CANONICAL_ADAM_ASSIGNEE = {
  id: 'asg-adam',
  kind: 'principal',
  principal: {
    id: 'user-adam',
    handle: 'adam',
    display_name: 'Adam Outler',
    type: 'USER',
  },
};

const PHASE_1_ISSUES = [
  {
    id: 'iss-571-101',
    key: 'KAN-101',
    summary: 'Eliminate top-of-flow layout shift during staged loading',
    state: { id: 'state-backlog', name: 'Backlog', group: 'backlog' },
    state_id: 'state-backlog',
    board_rank: '0000000000000001',
    priority: { id: 'p-urg', label: 'Urgent', slug: 'urgent' },
    assignees: [CANONICAL_ADAM_ASSIGNEE],
  },
  {
    id: 'iss-571-102',
    key: 'KAN-102',
    summary: 'Add floating status pill clearance above bulk action bar',
    state: { id: 'state-todo', name: 'Todo', group: 'unstarted' },
    state_id: 'state-todo',
    board_rank: '0000000000000002',
    priority: { id: 'p-high', label: 'High', slug: 'high' },
    assignees: [CANONICAL_ADAM_ASSIGNEE],
  },
  {
    id: 'iss-571-103',
    key: 'KAN-103',
    summary: 'Harden CSP style-src compliance with token-only CSS',
    state: { id: 'state-in-progress', name: 'In Progress', group: 'started' },
    state_id: 'state-in-progress',
    board_rank: '0000000000000003',
    priority: { id: 'p-urg', label: 'Urgent', slug: 'urgent' },
    assignees: [CANONICAL_ADAM_ASSIGNEE],
  },
  {
    id: 'iss-571-104',
    key: 'KAN-104',
    summary: 'Verify pointer-events pass-through over board cards',
    state: { id: 'state-in-progress', name: 'In Progress', group: 'started' },
    state_id: 'state-in-progress',
    board_rank: '0000000000000004',
    priority: { id: 'p-high', label: 'High', slug: 'high' },
    assignees: [CANONICAL_ADAM_ASSIGNEE],
  },
  {
    id: 'iss-571-105',
    key: 'KAN-105',
    summary: 'Support prefers-reduced-motion across status pill and spinner',
    state: { id: 'state-done', name: 'Done', group: 'completed' },
    state_id: 'state-done',
    board_rank: '0000000000000005',
    priority: { id: 'p-med', label: 'Medium', slug: 'medium' },
    assignees: [CANONICAL_ADAM_ASSIGNEE],
  },
];

const PHASE_2_ISSUES = [
  {
    id: 'iss-571-201',
    key: 'KAN-201',
    summary: 'Phase 2 hydrated backlog ticket',
    state: { id: 'state-backlog', name: 'Backlog', group: 'backlog' },
    state_id: 'state-backlog',
    board_rank: '0000000000000010',
    priority: { id: 'p-med', label: 'Medium', slug: 'medium' },
    assignees: [CANONICAL_ADAM_ASSIGNEE],
  },
  {
    id: 'iss-571-202',
    key: 'KAN-202',
    summary: 'Phase 2 hydrated active ticket',
    state: { id: 'state-in-progress', name: 'In Progress', group: 'started' },
    state_id: 'state-in-progress',
    board_rank: '0000000000000011',
    priority: { id: 'p-high', label: 'High', slug: 'high' },
    assignees: [CANONICAL_ADAM_ASSIGNEE],
  },
];

async function installControllableIssuesRoute(
  page: Page,
  gate: DeferredGate,
): Promise<void> {
  await page.route(/\/api\/v1\/projects\/KAN\/issues(\?.*)?$/, async (route) => {
    const url = new URL(route.request().url());
    const cursor = url.searchParams.get('cursor');
    if (!cursor) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          items: PHASE_1_ISSUES,
          next_cursor: 'cursor-p2',
          total: PHASE_1_ISSUES.length + PHASE_2_ISSUES.length,
        }),
      });
      return;
    }

    await gate.promise;
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        items: PHASE_2_ISSUES,
        next_cursor: null,
        total: PHASE_1_ISSUES.length + PHASE_2_ISSUES.length,
      }),
    });
  });
}

async function setTopbarTheme(page: Page, themeName: 'Light' | 'Dark'): Promise<void> {
  await page.getByTestId('topbar-avatar-button').click();
  await page.getByRole('menuitemradio', { name: new RegExp(themeName, 'i') }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', themeName.toLowerCase());
}

test.describe('KAN-571: Floating Staged Loading Status Pill', () => {
  test('verifies zero layout shift, non-blocking pointer-events, bulk-bar clearance, reduced motion, and responsive proofs', async ({
    page,
  }, testInfo) => {
    if (testInfo.project.name !== 'desktop') {
      test.skip();
    }
    test.setTimeout(60000);

    mkdirSync(SCREENSHOTS_DIR, { recursive: true });
    const recorder = await mockApi(page, getKan571Handlers());

    // ------------------------------------------------------------------
    // 1. Desktop 1440x900: Zero layout shift, light/dark, pass-through, reduced motion
    // ------------------------------------------------------------------
    let gate = createGate();
    await installControllableIssuesRoute(page, gate);
    await page.emulateMedia({ reducedMotion: 'no-preference' });
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.goto('/projects/KAN/issues?layout=board');
    const pill = page.getByTestId('issues-staged-loading-indicator');
    const filterBar = page.locator('.filter-display-bar');
    const firstColumn = page.locator('.board-column').first();

    await expect(pill).toBeVisible();
    await expect(filterBar).toBeVisible();
    await expect(firstColumn).toBeVisible();
    await expect(page.getByTestId('board-card-KAN-101')).toBeVisible();

    const pillAttrs = await pill.evaluate((el) => {
      const s = getComputedStyle(el);
      const spinner = el.querySelector('.issues-staged-loading-spinner');
      const spinnerStyle = spinner ? getComputedStyle(spinner) : null;
      const rect = el.getBoundingClientRect();
      const centerEl = document.elementFromPoint(
        rect.left + rect.width / 2,
        rect.top + rect.height / 2,
      );
      return {
        role: el.getAttribute('role'),
        ariaLive: el.getAttribute('aria-live'),
        text: el.textContent,
        position: s.position,
        pointerEvents: s.pointerEvents,
        zIndex: s.zIndex,
        spinnerAriaHidden: spinner?.getAttribute('aria-hidden'),
        spinnerAnimationName: spinnerStyle?.animationName ?? '',
        inlineStyleCount:
          (el.getAttribute('style') ? 1 : 0) + el.querySelectorAll('[style]').length,
        elementAtCenterIsPill: centerEl !== null && (centerEl === el || el.contains(centerEl)),
        overflow: document.documentElement.scrollWidth > window.innerWidth,
        scrollWidth: document.documentElement.scrollWidth,
        innerWidth: window.innerWidth,
      };
    });

    expect(pillAttrs.role).toBe('status');
    expect(pillAttrs.ariaLive).toBe('polite');
    expect(pillAttrs.text).toContain('Loading additional issues...');
    expect(pillAttrs.position).toBe('fixed');
    expect(pillAttrs.pointerEvents).toBe('none');
    expect(pillAttrs.zIndex).toBe('45');
    expect(pillAttrs.spinnerAriaHidden).toBe('true');
    expect(pillAttrs.spinnerAnimationName).toBe('kb-staged-loading-spin');
    expect(pillAttrs.inlineStyleCount).toBe(0);
    expect(pillAttrs.elementAtCenterIsPill).toBe(false);
    expect(pillAttrs.overflow).toBe(false);

    const filterBarActive = await filterBar.boundingBox();
    const firstColActive = await firstColumn.boundingBox();
    expect(filterBarActive).not.toBeNull();
    expect(firstColActive).not.toBeNull();

    // Screenshot 1: Light 1440x900
    await page.waitForTimeout(220);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'loading-pill-active-light-1440x900.png'),
    });

    // Screenshot 2: Dark 1440x900
    await setTopbarTheme(page, 'Dark');
    await expect(pill).toBeVisible();
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'loading-pill-active-dark-1440x900.png'),
    });
    await setTopbarTheme(page, 'Light');

    // Reduced motion verification while pill is active
    await page.emulateMedia({ reducedMotion: 'reduce' });
    const reducedMotionAnimations = await pill.evaluate((el) => {
      const spinner = el.querySelector('.issues-staged-loading-spinner');
      return {
        pillAnimation: getComputedStyle(el).animationName,
        spinnerAnimation: spinner ? getComputedStyle(spinner).animationName : '',
      };
    });
    expect(reducedMotionAnimations.pillAnimation).toBe('none');
    expect(reducedMotionAnimations.spinnerAnimation).toBe('none');
    await page.emulateMedia({ reducedMotion: 'no-preference' });

    // Clicking an underlying board card works without obstruction while pill is visible
    await page.getByTestId('board-card-KAN-103').click();
    await expect(page).toHaveURL(/peek=KAN-103/);
    const closeDrawerBtn = page.getByRole('button', { name: /Close issue panel/i }).first();
    await expect(closeDrawerBtn).toBeVisible();
    await closeDrawerBtn.click();
    await expect(page).not.toHaveURL(/peek=/);

    // Resolve Phase 2 and verify clean unmount + 0px layout shift
    gate.resolve();
    await expect(pill).toBeHidden();
    expect(recorder.unmatchedCalls).toEqual([]);
    await expect(page.getByTestId('board-card-KAN-201')).toBeVisible();

    const filterBarAfter = await filterBar.boundingBox();
    const firstColAfter = await firstColumn.boundingBox();
    expect(filterBarAfter).not.toBeNull();
    expect(firstColAfter).not.toBeNull();

    const filterBarDeltaY = Math.abs((filterBarAfter?.y ?? 0) - (filterBarActive?.y ?? 0));
    const firstColDeltaY = Math.abs((firstColAfter?.y ?? 0) - (firstColActive?.y ?? 0));
    expect(filterBarDeltaY).toBe(0);
    expect(firstColDeltaY).toBe(0);

    // Screenshot 4: Dismissed after Phase 2 resolves
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'loading-pill-dismissed-after-1440x900.png'),
    });

    // ------------------------------------------------------------------
    // 2. Desktop 1440x900: Bulk Action Bar clearance (0px overlap)
    // ------------------------------------------------------------------
    gate = createGate();
    await installControllableIssuesRoute(page, gate);
    await page.goto('/projects/KAN/issues?layout=board&sub_group_by=priority');
    await expect(pill).toBeVisible();

    await page.getByLabel('Select KAN-101').check();
    const bulkBar = page.locator('.bulk-action-bar');
    await expect(bulkBar).toBeVisible();

    const desktopClearance = await page.evaluate(() => {
      const pillEl = document.querySelector('[data-testid="issues-staged-loading-indicator"]');
      const barEl = document.querySelector('.bulk-action-bar');
      if (!pillEl || !barEl) return null;
      const pRect = pillEl.getBoundingClientRect();
      const bRect = barEl.getBoundingClientRect();
      return {
        pillZ: getComputedStyle(pillEl).zIndex,
        bulkBarZ: getComputedStyle(barEl).zIndex,
        pillBottom: pRect.bottom,
        bulkBarTop: bRect.top,
        gapPx: bRect.top - pRect.bottom,
        overflow: document.documentElement.scrollWidth > window.innerWidth,
      };
    });
    expect(desktopClearance).not.toBeNull();
    expect(desktopClearance?.pillZ).toBe('45');
    expect(desktopClearance?.bulkBarZ).toBe('50');
    expect((desktopClearance?.pillBottom ?? 9999) < (desktopClearance?.bulkBarTop ?? 0)).toBe(true);
    expect(desktopClearance?.overflow).toBe(false);

    // Screenshot 3: Pill floating cleanly above Bulk Action Bar
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'loading-pill-above-bulk-bar-1440x900.png'),
    });

    // Underlying interactive checkbox remains clickable without obstruction
    await page.getByLabel('Select KAN-102').check();
    await expect(page.locator('.bulk-action-bar-count')).toHaveText('2 selected');
    gate.resolve();
    await expect(pill).toBeHidden();
    expect(recorder.unmatchedCalls).toEqual([]);

    // ------------------------------------------------------------------
    // 3. Tablet 768x1024
    // ------------------------------------------------------------------
    gate = createGate();
    await installControllableIssuesRoute(page, gate);
    await page.setViewportSize({ width: 768, height: 1024 });
    await page.goto('/projects/KAN/issues?layout=board');
    await expect(pill).toBeVisible();

    const tabletMetrics = await page.evaluate(() => {
      const pillEl = document.querySelector('[data-testid="issues-staged-loading-indicator"]');
      const rect = pillEl?.getBoundingClientRect();
      return {
        overflow: document.documentElement.scrollWidth > window.innerWidth,
        scrollWidth: document.documentElement.scrollWidth,
        innerWidth: window.innerWidth,
        withinViewport: rect
          ? rect.left >= 0 &&
            rect.right <= window.innerWidth &&
            rect.top >= 0 &&
            rect.bottom <= window.innerHeight
          : false,
      };
    });
    expect(tabletMetrics.overflow).toBe(false);
    expect(tabletMetrics.withinViewport).toBe(true);

    // Screenshot 5: Tablet 768x1024
    await page.waitForTimeout(220);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'loading-pill-tablet-768x1024.png'),
    });
    gate.resolve();
    await expect(pill).toBeHidden();
    expect(recorder.unmatchedCalls).toEqual([]);

    // ------------------------------------------------------------------
    // 4. Mobile 390x844 (plus mobile bulk bar clearance verification)
    // ------------------------------------------------------------------
    gate = createGate();
    await installControllableIssuesRoute(page, gate);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/projects/KAN/issues?layout=board&sub_group_by=priority');
    await expect(pill).toBeVisible();

    const mobileMetrics = await page.evaluate(() => {
      const pillEl = document.querySelector('[data-testid="issues-staged-loading-indicator"]');
      const rect = pillEl?.getBoundingClientRect();
      return {
        overflow: document.documentElement.scrollWidth > window.innerWidth,
        scrollWidth: document.documentElement.scrollWidth,
        innerWidth: window.innerWidth,
        withinViewport: rect
          ? rect.left >= 0 &&
            rect.right <= window.innerWidth &&
            rect.top >= 0 &&
            rect.bottom <= window.innerHeight
          : false,
      };
    });
    expect(mobileMetrics.overflow).toBe(false);
    expect(mobileMetrics.withinViewport).toBe(true);

    // Screenshot 6: Mobile 390x844
    await page.waitForTimeout(220);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'loading-pill-mobile-390x844.png'),
    });

    // Verify mobile bulk-bar clearance too
    await page.getByLabel('Select KAN-101').check();
    await expect(bulkBar).toBeVisible();
    const mobileClearance = await page.evaluate(() => {
      const pillEl = document.querySelector('[data-testid="issues-staged-loading-indicator"]');
      const barEl = document.querySelector('.bulk-action-bar');
      if (!pillEl || !barEl) return null;
      const pRect = pillEl.getBoundingClientRect();
      const bRect = barEl.getBoundingClientRect();
      return {
        pillBottom: pRect.bottom,
        bulkBarTop: bRect.top,
        gapPx: bRect.top - pRect.bottom,
        overflow: document.documentElement.scrollWidth > window.innerWidth,
      };
    });
    expect(mobileClearance).not.toBeNull();
    expect((mobileClearance?.pillBottom ?? 9999) < (mobileClearance?.bulkBarTop ?? 0)).toBe(true);
    expect(mobileClearance?.overflow).toBe(false);

    gate.resolve();
    await expect(pill).toBeHidden();
    expect(recorder.unmatchedCalls).toEqual([]);

    // Write structured evidence JSON
    const evidence = {
      ticket: 'KAN-571',
      status: 'PASS',
      assertions: {
        zeroLayoutShift: {
          filterDisplayBarDeltaY: filterBarDeltaY,
          firstBoardColumnDeltaY: firstColDeltaY,
        },
        pillComputed: {
          role: pillAttrs.role,
          ariaLive: pillAttrs.ariaLive,
          position: pillAttrs.position,
          pointerEvents: pillAttrs.pointerEvents,
          zIndex: pillAttrs.zIndex,
          spinnerAriaHidden: pillAttrs.spinnerAriaHidden,
          spinnerAnimationName: pillAttrs.spinnerAnimationName,
          inlineStyleCount: pillAttrs.inlineStyleCount,
          elementAtCenterIsPill: pillAttrs.elementAtCenterIsPill,
        },
        reducedMotion: reducedMotionAnimations,
        bulkBarClearance: {
          desktop_1440x900: desktopClearance,
          mobile_390x844: mobileClearance,
        },
        viewports: {
          desktop_1440x900: {
            overflow: pillAttrs.overflow,
            scrollWidth: pillAttrs.scrollWidth,
            innerWidth: pillAttrs.innerWidth,
          },
          tablet_768x1024: tabletMetrics,
          mobile_390x844: mobileMetrics,
        },
      },
      screenshots: [
        'loading-pill-active-light-1440x900.png',
        'loading-pill-active-dark-1440x900.png',
        'loading-pill-above-bulk-bar-1440x900.png',
        'loading-pill-dismissed-after-1440x900.png',
        'loading-pill-tablet-768x1024.png',
        'loading-pill-mobile-390x844.png',
      ],
    };
    writeFileSync(resolve(QA_DIR, 'test-results.json'), JSON.stringify(evidence, null, 2) + '\n', 'utf8');
  });
});
