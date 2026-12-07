// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import type { Page } from '@playwright/test';
import { test, expect } from '../support/test';
import { mockApi, loadFixture, type MockHandlers } from '../support/mockApi';

const REPO_ROOT = resolve(import.meta.dirname, '../../../..');
const SCREENSHOTS_DIR = resolve(REPO_ROOT, 'docs/qa/KAN-633/screenshots');

interface ProjectItem {
  id: string;
  identifier: string;
  name: string;
  description_markdown: string;
  icon_type: 'letters' | 'emoji';
  icon_emoji?: string;
  modules_enabled: boolean;
  is_project_admin: boolean;
  capabilities: string[];
}

function createInitialProjects(): ProjectItem[] {
  return [
    {
      id: '01a1e706-8153-72a8-a253-2f4444454601',
      identifier: 'GATELAB',
      name: 'Gate Lab',
      description_markdown: 'Release verification gates, security policy probes, and telemetry.',
      icon_type: 'letters',
      modules_enabled: true,
      is_project_admin: true,
      capabilities: ['ADMIN', 'EDIT', 'VIEW'],
    },
    {
      id: '01a1e706-8153-72a8-a253-2f4444454602',
      identifier: 'KAN',
      name: 'Kanban Platform',
      description_markdown: 'Core workspace boards, sprint cycles, and agent workflows.',
      icon_type: 'emoji',
      icon_emoji: '🧩',
      modules_enabled: true,
      is_project_admin: true,
      capabilities: ['ADMIN', 'EDIT', 'VIEW'],
    },
    {
      id: '01a1e706-8153-72a8-a253-2f4444454603',
      identifier: 'OPS',
      name: 'Operations',
      description_markdown: 'Infrastructure reliability, container health, and deployment audits.',
      icon_type: 'letters',
      modules_enabled: true,
      is_project_admin: false,
      capabilities: ['EDIT', 'VIEW'],
    },
  ];
}

function buildHandlers(state: { projects: ProjectItem[]; putHistory: string[][] }): MockHandlers {
  const me = {
    id: 'u-qa-mobile',
    handle: 'qa-engineer',
    display_name: 'QA Engineer',
    role: 'WORKSPACE_ADMIN',
    is_workspace_admin: true,
    is_server_admin: false,
  };
  const projectKan = loadFixture<Record<string, unknown>>('project-kan');
  const issuesKan = loadFixture('issues-kan');

  return {
    'GET /api/v1/system/status': { json: loadFixture('system-status-prod') },
    'GET /api/v1/setup/status': {
      json: { initialized: true, is_initialized: true, requires_setup: false },
    },
    'GET /api/v1/users/me': { json: me },
    'GET /api/v1/auth/me': { json: me },
    'GET /api/v1/me': { json: me },
    'GET /api/v1/auth/session': {
      json: {
        authenticated: true,
        aal_level: 2,
        user: me,
        csrf_token: 'csrf-token-kan-633',
      },
    },
    'GET /api/v1/notifications': { json: { items: [], unread_count: 0 } },
    'GET /api/v1/workspaces': {
      json: [
        {
          id: 'ws-general',
          name: 'General',
          slug: 'general',
          is_current: true,
          role: 'WORKSPACE_ADMIN',
        },
      ],
    },
    'GET /api/v1/projects': () => ({
      json: { items: state.projects },
    }),
    'GET /api/v1/projects/autocomplete': () => ({
      json: { items: state.projects, has_more: false, total_count: state.projects.length },
    }),
    'GET /api/v1/projects/:key': (req) => {
      const key = req.params.key ?? 'KAN';
      return {
        json: {
          ...projectKan,
          key,
          identifier: key,
          name: 'Kanban Platform',
          modules_enabled: true,
        },
      };
    },
    'GET /api/v1/projects/:key/issues': { json: { items: issuesKan, total: Array.isArray(issuesKan) ? issuesKan.length : 0 } },
    'GET /api/v1/projects/:key/states': {
      json: {
        items: [
          { id: 'state-backlog', name: 'Backlog', group: 'backlog' },
          { id: 'state-in-progress', name: 'In Progress', group: 'started' },
          { id: 'state-done', name: 'Done', group: 'completed' },
        ],
      },
    },
    'GET /api/v1/projects/:key/cycles': { json: { items: [] } },
    'GET /api/v1/projects/:key/modules': { json: { items: [] } },
    'GET /api/v1/projects/:key/labels': { json: { items: [] } },
    'GET /api/v1/projects/:key/members': { json: { items: [] } },
    'GET /api/v1/projects/:key/views': { json: { items: [] } },
    'GET /api/v1/projects/:key/docs': { json: { items: [] } },
    'GET /api/v1/projects/:key/docs/tree': { json: [] },
    'GET /api/v1/projects/:key/pages': { json: { items: [] } },
    'GET /api/v1/projects/:key/custom-fields': { json: { items: [] } },
    'GET /api/v1/projects/:key/workflows': { json: { items: [] } },
    'GET /api/v1/projects/:key/public-shares': { json: { items: [] } },
    'GET /api/v1/objects/:id/access': { json: loadFixture('access-project-kan') },
    'GET /api/v1/workspaces/:workspace/access-manifest': { json: { items: [] } },
    'GET /api/v1/issues': { json: { items: issuesKan, total: Array.isArray(issuesKan) ? issuesKan.length : 0 } },
    'PUT /api/v1/users/me/project-order': (req) => {
      const body = req.body as { project_keys?: string[] } | undefined;
      const keys = Array.isArray(body?.project_keys) ? body.project_keys : [];
      state.putHistory.push(keys);
      const byKey = new Map(state.projects.map((p) => [p.identifier, p]));
      const next: ProjectItem[] = [];
      for (const k of keys) {
        const found = byKey.get(k);
        if (found) {
          next.push(found);
          byKey.delete(k);
        }
      }
      for (const rem of byKey.values()) {
        next.push(rem);
      }
      state.projects = next;
      return { json: { project_keys: keys } };
    },
  };
}

async function applyTheme(page: Page, theme: 'light' | 'dark'): Promise<void> {
  await page.evaluate((t) => {
    localStorage.setItem('kb.theme', t);
    localStorage.setItem('kb:theme', t);
    document.documentElement.dataset.theme = t;
    document.documentElement.setAttribute('data-theme', t);
  }, theme);
  await page.waitForTimeout(100);
}

async function getCardOrder(page: Page): Promise<string[]> {
  return page.evaluate(() =>
    Array.from(document.querySelectorAll<HTMLElement>('[data-testid="workspace-projects-grid"] article')).map(
      (el) => el.getAttribute('data-project-key') ?? '',
    ),
  );
}

test.describe('KAN-633: Top-right reorder controls and mobile touch drag', () => {
  test('desktop 1440x900 light and dark preserves left alignment and hides mobile arrows', async ({
    page,
  }, testInfo) => {
    if (testInfo.project.name !== 'desktop') {
      test.skip();
    }
    mkdirSync(SCREENSHOTS_DIR, { recursive: true });
    const state = { projects: createInitialProjects(), putHistory: [] as string[][] };
    await mockApi(page, buildHandlers(state));

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/');
    await expect(page.locator('[data-testid="project-card-KAN"]')).toBeVisible();

    const desktopAudit = await page.evaluate(() => {
      const card = document.querySelector<HTMLElement>('[data-testid="project-card-KAN"]');
      const identity = card?.querySelector<HTMLElement>('.kb-project-card-identity');
      const avatar = card?.querySelector<HTMLElement>('[data-testid="project-card-avatar-KAN"]');
      const desc = card?.querySelector<HTMLElement>('.kb-project-card-desc');
      const links = card?.querySelector<HTMLElement>('.kb-project-card-links');
      const controls = card?.querySelector<HTMLElement>('.kb-project-card-reorder-controls');
      const handle = card?.querySelector<HTMLElement>('[data-testid="project-card-drag-handle-KAN"]');
      const upBtn = card?.querySelector<HTMLElement>('[data-testid="project-card-move-up-KAN"]');
      const downBtn = card?.querySelector<HTMLElement>('[data-testid="project-card-move-down-KAN"]');
      const inlineStyles = document.querySelectorAll(
        '.kb-project-card[style], .kb-project-card-reorder-controls[style], .kb-project-card-drag-handle[style]',
      ).length;

      const cardRect = card?.getBoundingClientRect();
      const avatarRect = avatar?.getBoundingClientRect();
      const descRect = desc?.getBoundingClientRect();
      const linksRect = links?.getBoundingClientRect();
      const controlsRect = controls?.getBoundingClientRect();

      return {
        handleInsideIdentity: Boolean(identity?.querySelector('.kb-project-card-drag-handle')),
        handleInsideControls: Boolean(controls?.querySelector('.kb-project-card-drag-handle')),
        upHidden: upBtn ? window.getComputedStyle(upBtn).display === 'none' : false,
        downHidden: downBtn ? window.getComputedStyle(downBtn).display === 'none' : false,
        handleTouchAction: handle ? window.getComputedStyle(handle).touchAction : '',
        leftAxisAligned:
          avatarRect && descRect && linksRect
            ? Math.abs(avatarRect.left - descRect.left) <= 1.5 &&
              Math.abs(avatarRect.left - linksRect.left) <= 1.5
            : false,
        controlsTopRight:
          cardRect && controlsRect
            ? controlsRect.right >= cardRect.left + cardRect.width * 0.7 &&
              controlsRect.top <= cardRect.top + 48
            : false,
        inlineStyles,
        horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth,
      };
    });

    expect(desktopAudit).toEqual({
      handleInsideIdentity: false,
      handleInsideControls: true,
      upHidden: true,
      downHidden: true,
      handleTouchAction: 'none',
      leftAxisAligned: true,
      controlsTopRight: true,
      inlineStyles: 0,
      horizontalOverflow: false,
    });

    await applyTheme(page, 'light');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'home-reorder-desktop-light-1440x900.png'),
    });

    await applyTheme(page, 'dark');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'home-reorder-desktop-dark-1440x900.png'),
    });

    // Clicking card description still navigates via stretched link (unlike clicking drag handle)
    await page.locator('[data-testid="project-card-drag-handle-KAN"]').click();
    await expect(page).toHaveURL(/\/$/);
    const descBox = await page
      .locator('[data-testid="project-card-KAN"] .kb-project-card-desc')
      .boundingBox();
    expect(descBox).not.toBeNull();
    if (descBox) {
      await page.mouse.click(descBox.x + descBox.width / 2, descBox.y + descBox.height / 2);
    }
    await expect(page).toHaveURL(/\/projects\/KAN\/(?:board|issues\?layout=board)/);
  });

  test('tablet 768x1024 renders 44px compact reorder controls cleanly', async ({
    page,
  }, testInfo) => {
    if (testInfo.project.name !== 'tablet-portrait') {
      test.skip();
    }
    mkdirSync(SCREENSHOTS_DIR, { recursive: true });
    const state = { projects: createInitialProjects(), putHistory: [] as string[][] };
    await mockApi(page, buildHandlers(state));

    await page.setViewportSize({ width: 768, height: 1024 });
    await page.goto('/');
    await expect(page.locator('[data-testid="project-card-KAN"]')).toBeVisible();

    const tabletMetrics = await page.evaluate(() => {
      const upBtn = document.querySelector<HTMLElement>('[data-testid="project-card-move-up-KAN"]');
      const downBtn = document.querySelector<HTMLElement>('[data-testid="project-card-move-down-KAN"]');
      const handle = document.querySelector<HTMLElement>('[data-testid="project-card-drag-handle-KAN"]');
      const upRect = upBtn?.getBoundingClientRect();
      const downRect = downBtn?.getBoundingClientRect();
      const handleRect = handle?.getBoundingClientRect();
      return {
        upVisible: upBtn ? window.getComputedStyle(upBtn).display !== 'none' : false,
        upSizeOk: Boolean(upRect && upRect.width >= 43.9 && upRect.height >= 43.9),
        downSizeOk: Boolean(downRect && downRect.width >= 43.9 && downRect.height >= 43.9),
        handleSizeOk: Boolean(handleRect && handleRect.width >= 43.9 && handleRect.height >= 43.9),
        horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth,
      };
    });

    expect(tabletMetrics).toEqual({
      upVisible: true,
      upSizeOk: true,
      downSizeOk: true,
      handleSizeOk: true,
      horizontalOverflow: false,
    });

    await applyTheme(page, 'light');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'home-reorder-tablet-768x1024.png'),
    });
  });

  test('mobile 390x844 hasTouch supports compact 44px controls, touch-drag reorder, reload persistence, and dark mode', async ({
    page,
  }, testInfo) => {
    if (testInfo.project.name !== 'mobile') {
      test.skip();
    }
    mkdirSync(SCREENSHOTS_DIR, { recursive: true });
    const state = { projects: createInitialProjects(), putHistory: [] as string[][] };
    await mockApi(page, buildHandlers(state));

    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/');
    await expect(page.locator('[data-testid="project-card-KAN"]')).toBeVisible();

    expect(await getCardOrder(page)).toEqual(['GATELAB', 'KAN', 'OPS']);

    // Validate 44px hit targets, touch-action isolation, left alignment, and no overflow
    const mobileAudit = await page.evaluate(() => {
      const card = document.querySelector<HTMLElement>('[data-testid="project-card-KAN"]');
      const avatar = card?.querySelector<HTMLElement>('[data-testid="project-card-avatar-KAN"]');
      const desc = card?.querySelector<HTMLElement>('.kb-project-card-desc');
      const handle = card?.querySelector<HTMLElement>('[data-testid="project-card-drag-handle-KAN"]');
      const upBtn = card?.querySelector<HTMLElement>('[data-testid="project-card-move-up-KAN"]');
      const downBtn = card?.querySelector<HTMLElement>('[data-testid="project-card-move-down-KAN"]');
      const upRect = upBtn?.getBoundingClientRect();
      const downRect = downBtn?.getBoundingClientRect();
      const handleRect = handle?.getBoundingClientRect();
      const avatarRect = avatar?.getBoundingClientRect();
      const descRect = desc?.getBoundingClientRect();

      return {
        upSizeOk: Boolean(upRect && upRect.width >= 43.9 && upRect.height >= 43.9),
        downSizeOk: Boolean(downRect && downRect.width >= 43.9 && downRect.height >= 43.9),
        handleSizeOk: Boolean(handleRect && handleRect.width >= 43.9 && handleRect.height >= 43.9),
        handleTouchAction: handle ? window.getComputedStyle(handle).touchAction : '',
        cardTouchActionNotNone: card ? window.getComputedStyle(card).touchAction !== 'none' : false,
        leftAxisAligned:
          avatarRect && descRect ? Math.abs(avatarRect.left - descRect.left) <= 1.5 : false,
        gatelabUpDisabled:
          document.querySelector<HTMLButtonElement>('[data-testid="project-card-move-up-GATELAB"]')
            ?.disabled === true,
        opsDownDisabled:
          document.querySelector<HTMLButtonElement>('[data-testid="project-card-move-down-OPS"]')
            ?.disabled === true,
        horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth,
      };
    });

    expect(mobileAudit).toEqual({
      upSizeOk: true,
      downSizeOk: true,
      handleSizeOk: true,
      handleTouchAction: 'none',
      cardTouchActionNotNone: true,
      leftAxisAligned: true,
      gatelabUpDisabled: true,
      opsDownDisabled: true,
      horizontalOverflow: false,
    });

    // Tapping disabled boundary button and pill padding never triggers stretched link navigation
    const gatelabUpBox = await page
      .locator('[data-testid="project-card-move-up-GATELAB"]')
      .boundingBox();
    expect(gatelabUpBox).not.toBeNull();
    if (gatelabUpBox) {
      await page.touchscreen.tap(
        gatelabUpBox.x + gatelabUpBox.width / 2,
        gatelabUpBox.y + gatelabUpBox.height / 2,
      );
    }
    const controlsBox = await page
      .locator('[data-testid="project-card-reorder-controls-KAN"]')
      .boundingBox();
    expect(controlsBox).not.toBeNull();
    if (controlsBox) {
      await page.touchscreen.tap(controlsBox.x + 2, controlsBox.y + controlsBox.height / 2);
    }
    await expect(page).toHaveURL(/\/$/);

    await applyTheme(page, 'light');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'home-reorder-mobile-before-light-390x844.png'),
    });

    // Real trusted Chromium touch-drag via CDP Input.dispatchTouchEvent on KAN handle -> GATELAB upper half
    const kanHandleBox = await page
      .locator('[data-testid="project-card-drag-handle-KAN"]')
      .boundingBox();
    const gatelabCardBox = await page
      .locator('[data-testid="project-card-GATELAB"]')
      .boundingBox();
    expect(kanHandleBox).not.toBeNull();
    expect(gatelabCardBox).not.toBeNull();

    if (kanHandleBox && gatelabCardBox) {
      const startX = Math.round(kanHandleBox.x + kanHandleBox.width / 2);
      const startY = Math.round(kanHandleBox.y + kanHandleBox.height / 2);
      const targetX = Math.round(gatelabCardBox.x + gatelabCardBox.width / 2);
      const targetY = Math.round(gatelabCardBox.y + gatelabCardBox.height * 0.25);

      const cdp = await page.context().newCDPSession(page);
      await cdp.send('Input.dispatchTouchEvent', {
        type: 'touchStart',
        touchPoints: [{ x: startX, y: startY, id: 1 }],
      });
      await cdp.send('Input.dispatchTouchEvent', {
        type: 'touchMove',
        touchPoints: [{ x: Math.round((startX + targetX) / 2), y: Math.round((startY + targetY) / 2), id: 1 }],
      });
      await cdp.send('Input.dispatchTouchEvent', {
        type: 'touchMove',
        touchPoints: [{ x: targetX, y: targetY, id: 1 }],
      });

      await expect(page.locator('[data-testid="project-card-KAN"]')).toHaveClass(
        /kb-project-card--dragging/,
      );
      await expect(page.locator('[data-testid="project-card-GATELAB"]')).toHaveClass(
        /kb-project-card--drop-before/,
      );

      await page.screenshot({
        path: resolve(SCREENSHOTS_DIR, 'home-reorder-mobile-active-drag-390x844.png'),
      });

      await cdp.send('Input.dispatchTouchEvent', {
        type: 'touchEnd',
        touchPoints: [],
      });
    }

    await expect
      .poll(async () => getCardOrder(page))
      .toEqual(['KAN', 'GATELAB', 'OPS']);
    expect(state.putHistory).toEqual([['KAN', 'GATELAB', 'OPS']]);

    // Reload page and confirm persisted order survives
    await page.reload();
    await expect(page.locator('[data-testid="project-card-KAN"]')).toBeVisible();
    expect(await getCardOrder(page)).toEqual(['KAN', 'GATELAB', 'OPS']);
    await applyTheme(page, 'light');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'home-reorder-mobile-after-reload-light-390x844.png'),
    });

    // Dark mode mobile check + compact Down button tap on KAN
    await applyTheme(page, 'dark');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'home-reorder-mobile-dark-390x844.png'),
    });

    const kanDownBox = await page
      .locator('[data-testid="project-card-move-down-KAN"]')
      .boundingBox();
    expect(kanDownBox).not.toBeNull();
    if (kanDownBox) {
      await page.touchscreen.tap(
        kanDownBox.x + kanDownBox.width / 2,
        kanDownBox.y + kanDownBox.height / 2,
      );
    }
    await expect
      .poll(async () => getCardOrder(page))
      .toEqual(['GATELAB', 'KAN', 'OPS']);

    // Check narrow 360px viewport overflow
    await page.setViewportSize({ width: 360, height: 800 });
    const overflow360 = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    );
    expect(overflow360).toBe(false);
  });
});
