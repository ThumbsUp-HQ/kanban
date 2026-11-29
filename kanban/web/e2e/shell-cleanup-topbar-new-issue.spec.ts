/**
 * Playwright E2E & Visual Verification for KAN-573:
 * - Remove Sidebar Gear & Idle "Select a project"
 * - Move Workspace Settings into WORKSPACE nav (keeping dropdown link)
 * - Remove Sidebar "+ New work item" action bar
 * - Replace "/ Work Items {LayoutSwitcher}" with "/ {LayoutSwitcher}" on project issues routes
 * - Add "+ New Issue" primary button to Topbar with capability gating & cross-route navigation
 */

import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import type { Page } from '@playwright/test';
import { test, expect } from './support/test';
import { mockApi, loadFixture, type MockHandlers } from './support/mockApi';

const REPO_ROOT = resolve(import.meta.dirname, '../../..');
const QA_DIR = resolve(REPO_ROOT, 'docs/qa/KAN-573');
const SCREENSHOTS_DIR = resolve(QA_DIR, 'screenshots');

const PROJECT_KAN_UUID = '01a1e706-8153-72a8-a253-2f44444546bc';

function getKan573Handlers(role: 'admin' | 'viewer' = 'admin'): MockHandlers {
  const projectKan = loadFixture<Record<string, unknown>>('project-kan');
  const issuesKan = loadFixture('issues-kan');
  const meAdam = loadFixture<Record<string, unknown>>('me-adam');
  const accessKan = loadFixture<Record<string, unknown>>('access-project-kan');

  const meUser =
    role === 'admin'
      ? {
          ...meAdam,
          id: 'user-adam',
          handle: '@adam',
          display_name: 'Adam Outler',
          email: 'adam@example.com',
          is_server_admin: true,
          is_workspace_admin: true,
          workspace_role: 'WORKSPACE_ADMIN',
          workspace_capabilities: ['VIEW', 'EDIT', 'ADMIN'],
        }
      : {
          ...meAdam,
          id: 'user-viewer',
          handle: '@viewer',
          display_name: 'Read Only Viewer',
          email: 'viewer@example.com',
          is_server_admin: false,
          is_workspace_admin: false,
          workspace_role: 'VIEWER',
          workspace_capabilities: ['VIEW'],
        };

  const projectCatalog = [
    {
      id: PROJECT_KAN_UUID,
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
      is_project_admin: role === 'admin',
      capabilities: role === 'admin' ? ['ADMIN', 'EDIT', 'VIEW'] : ['VIEW'],
    },
    {
      id: '01a1e706-8153-72a8-a253-2f44444546bd',
      identifier: 'SEC',
      name: 'Security Vault',
      description_markdown: 'Hardened identity and access controls.',
      icon_type: 'emoji',
      icon_emoji: '🛡️',
      icon_url: null,
      workspace_id: 'ws-default',
      workspace_name: 'General',
      workspace_slug: 'default',
      workspace_icon_type: 'emoji',
      workspace_icon_emoji: '👍',
      workspace_icon_url: null,
      modules_enabled: true,
      is_project_admin: role === 'admin',
      capabilities: role === 'admin' ? ['ADMIN', 'EDIT', 'VIEW'] : ['VIEW'],
    },
  ];

  return {
    'GET /api/v1/system/status': { json: loadFixture('system-status-prod') },
    'GET /api/v1/setup/status': {
      json: { initialized: true, is_initialized: true, requires_setup: false },
    },
    'GET /api/v1/users/me': { json: meUser },
    'GET /api/v1/auth/me': { json: meUser },
    'GET /api/v1/me': { json: meUser },
    'GET /api/v1/auth/session': {
      json: {
        authenticated: true,
        aal_level: 2,
        user: meUser,
        csrf_token: 'csrf-token-kan-573',
      },
    },
    'GET /api/v1/notifications': { json: { items: [], unread_count: 0 } },
    'GET /api/v1/workspaces': {
      json: [
        {
          id: 'ws-default',
          name: 'General',
          slug: 'default',
          is_current: true,
          role: role === 'admin' ? 'WORKSPACE_ADMIN' : 'VIEWER',
          icon_type: 'emoji',
          icon_emoji: '👍',
          icon_url: null,
        },
        {
          id: 'ws-ops',
          name: 'Operations',
          slug: 'operations',
          is_current: false,
          role: role === 'admin' ? 'WORKSPACE_ADMIN' : 'VIEWER',
          icon_type: 'letters',
          icon_emoji: null,
          icon_url: null,
        },
      ],
    },
    'GET /api/v1/projects': { json: { items: projectCatalog } },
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
    'GET /api/v1/projects/:key/issues': { json: issuesKan },
    'GET /api/v1/projects/:key/states': {
      json: {
        items: [
          { id: 'state-backlog', name: 'Backlog', group: 'backlog' },
          { id: 'state-in-progress', name: 'In Progress', group: 'started' },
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
    'GET /api/v1/projects/:key/members': { json: { items: [] } },
    [`GET /api/v1/objects/${PROJECT_KAN_UUID}/access`]: {
      json: {
        ...accessKan,
        object_type: 'PROJECT',
        canonical_key: 'KAN',
        caller_capabilities: role === 'admin' ? ['VIEW', 'EDIT', 'ADMIN', 'SHARE'] : ['VIEW'],
      },
    },
    'GET /api/v1/objects/:id/access': {
      json: {
        ...accessKan,
        object_type: 'PROJECT',
        canonical_key: 'KAN',
        caller_capabilities: role === 'admin' ? ['VIEW', 'EDIT', 'ADMIN', 'SHARE'] : ['VIEW'],
      },
    },
    'GET /api/v1/issues': { json: issuesKan },
  };
}

async function setTopbarTheme(page: Page, themeName: 'Light' | 'Dark'): Promise<void> {
  await page.getByTestId('topbar-avatar-button').click();
  await page.getByRole('menuitemradio', { name: new RegExp(themeName, 'i') }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', themeName.toLowerCase());
}

async function applyLinuxPlatform(page: Page): Promise<void> {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'userAgentData', {
      value: { platform: 'Linux' },
      configurable: true,
    });
    Object.defineProperty(navigator, 'platform', {
      value: 'Linux x86_64',
      configurable: true,
    });
    Object.defineProperty(navigator, 'userAgent', {
      value: 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36',
      configurable: true,
    });
  });
}

test.describe('KAN-573: Shell Cleanup & Topbar + New Issue Verification', () => {
  test('verifies clean sidebar, / {LayoutSwitcher}, + New Issue in Topbar, cross-route creation, gating, and responsive views', async ({
    page,
    browser,
  }, testInfo) => {
    if (testInfo.project.name !== 'desktop') {
      test.skip();
    }
    test.setTimeout(90000);

    mkdirSync(SCREENSHOTS_DIR, { recursive: true });

    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const text = msg.text();
        if (
          !text.startsWith('The source list for the Content Security Policy directive') &&
          !text.includes('WebSocket connection to') &&
          !text.includes('Error during WebSocket handshake')
        ) {
          consoleErrors.push(text);
        }
      }
    });
    page.on('pageerror', (err) => {
      pageErrors.push(err.message);
    });

    await applyLinuxPlatform(page);
    await mockApi(page, getKan573Handlers('admin'));
    await page.route('**/sse*', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'text/event-stream',
        body: 'retry: 60000\n\n',
      });
    });

    // 1. Workspace Home (/) Light 1440x900: clean sidebar without gear, Select a project, or + New work item
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/');
    await expect(page.getByTestId('sidebar-workspace-bar')).toBeVisible();
    await expect(page.getByTestId('sidebar-workspace-settings-gear')).toHaveCount(0);
    await expect(page.getByTestId('sidebar-project-bar')).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Select a project' })).toHaveCount(0);
    await expect(page.getByTestId('sidebar-action-bar')).toHaveCount(0);
    await expect(page.getByTestId('sidebar-new-item-btn')).toHaveCount(0);

    await expect(page.getByTestId('sidebar-workspace-access')).toBeVisible();
    await expect(page.getByTestId('sidebar-workspace-settings-link')).toBeVisible();
    await expect(page.getByTestId('sidebar-workspace-settings-link')).toHaveAttribute('href', '/workspaces/settings');
    await expect(page.getByTestId('breadcrumb-current-section')).toHaveText('Workspace Home');
    await expect(page.getByTestId('topbar-new-issue-btn')).toBeVisible();

    const homeMetrics = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
      overflow: document.documentElement.scrollWidth > window.innerWidth,
      inlineStyleCount: document.querySelectorAll('.kb-sidebar [style], .kb-topbar [style]').length,
    }));
    expect(homeMetrics.overflow).toBe(false);
    expect(homeMetrics.inlineStyleCount).toBe(0);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'workspace-home-clean-sidebar-light-1440x900.png'),
    });

    // 2. Workspace Home (/) Dark 1440x900
    await setTopbarTheme(page, 'Dark');
    await page.waitForTimeout(100);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'workspace-home-clean-sidebar-dark-1440x900.png'),
    });
    await setTopbarTheme(page, 'Light');

    // 3. Workspace dropdown open showing Workspace Settings
    await page.getByTestId('sidebar-workspace-switcher-btn').click();
    const wsDropdown = page.getByTestId('sidebar-workspace-dropdown');
    await expect(wsDropdown).toBeVisible();
    await expect(wsDropdown).toContainText('Workspace Settings');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'workspace-dropdown-settings-open-1440x900.png'),
    });
    await page.keyboard.press('Escape');
    await expect(wsDropdown).toHaveCount(0);

    // 4. Click + New Issue from Workspace Home (/) -> navigates to /projects/KAN/issues and opens modal
    await page.getByTestId('topbar-new-issue-btn').click();
    await page.waitForURL(/\/projects\/KAN\/issues/);
    const quickCreateFromHome = page.getByTestId('quick-create-modal');
    await expect(quickCreateFromHome).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(quickCreateFromHome).toHaveCount(0);

    // 5. Project Board (/projects/KAN/issues?layout=board) Light 1440x900
    await page.goto('/projects/KAN/issues?layout=board');
    await expect(page.getByTestId('sidebar-project-bar')).toBeVisible();
    await expect(page.getByTestId('sidebar-project-link')).toContainText('Kanban Platform');
    await expect(page.getByTestId('breadcrumb-current-section')).toHaveCount(0);
    await expect(page.locator('.kb-breadcrumb-desktop')).not.toContainText('Work Items');
    await expect(page.locator('.kb-topbar-views')).toBeVisible();
    await expect(page.getByTestId('topbar-new-issue-btn')).toBeVisible();

    const boardBoxMetrics = await page.evaluate(() => {
      const breadcrumb = document.querySelector('.kb-breadcrumb')?.getBoundingClientRect();
      const layoutSwitcher = document.querySelector('.kb-layout-switcher')?.getBoundingClientRect();
      const newIssueBtn = document.querySelector('[data-testid="topbar-new-issue-btn"]')?.getBoundingClientRect();
      const searchBtn = document.querySelector('[data-testid="topbar-system-search-trigger"]')?.getBoundingClientRect();
      const bell = document.querySelector('[data-testid="notifications-bell"]')?.getBoundingClientRect();
      const meMenu = document.querySelector('[data-testid="topbar-avatar-button"]')?.getBoundingClientRect();
      const wsBar = document.querySelector('[data-testid="sidebar-workspace-bar"]')?.getBoundingClientRect();
      const projBar = document.querySelector('[data-testid="sidebar-project-bar"]')?.getBoundingClientRect();
      const separators = Array.from(document.querySelectorAll('.kb-breadcrumb-desktop .kb-breadcrumb-separator'));
      const lastSeparator = separators[separators.length - 1];
      const trailingSlashText = lastSeparator ? lastSeparator.textContent.trim() : '';

      const coords = {
        breadcrumbX: breadcrumb ? Math.round(breadcrumb.x) : -1,
        layoutSwitcherX: layoutSwitcher ? Math.round(layoutSwitcher.x) : -1,
        newIssueX: newIssueBtn ? Math.round(newIssueBtn.x) : -1,
        systemSearchX: searchBtn ? Math.round(searchBtn.x) : -1,
        bellX: bell ? Math.round(bell.x) : -1,
        meMenuX: meMenu ? Math.round(meMenu.x) : -1,
      };
      const monotonicOrder =
        coords.breadcrumbX >= 0 &&
        coords.breadcrumbX < coords.layoutSwitcherX &&
        coords.layoutSwitcherX < coords.newIssueX &&
        coords.newIssueX < coords.systemSearchX &&
        coords.systemSearchX < coords.bellX &&
        coords.bellX < coords.meMenuX;

      return {
        coords,
        monotonicOrder,
        trailingSlashText,
        wsBarHeight: wsBar ? Math.round(wsBar.height) : -1,
        projBarHeight: projBar ? Math.round(projBar.height) : -1,
        scrollWidth: document.documentElement.scrollWidth,
        innerWidth: window.innerWidth,
        overflow: document.documentElement.scrollWidth > window.innerWidth,
      };
    });

    expect(boardBoxMetrics.monotonicOrder).toBe(true);
    expect(boardBoxMetrics.trailingSlashText).toBe('/');
    expect(boardBoxMetrics.wsBarHeight).toBe(52);
    expect(boardBoxMetrics.projBarHeight).toBe(52);
    expect(boardBoxMetrics.overflow).toBe(false);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'project-board-slash-buttons-new-issue-expanded-1440x900.png'),
    });

    // 6. Contract sidebar on project board -> [👍] / [KA] Kanban Platform ▾ / {LayoutSwitcher} [+ New Issue]
    await page.getByTestId('sidebar-collapse-btn').click();
    await expect(page.getByTestId('topbar-expand-sidebar-btn')).toBeVisible();
    await page.waitForTimeout(250);
    await expect(page.locator('.kb-sidebar')).toHaveCSS('width', '0px');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'project-board-slash-buttons-new-issue-collapsed-1440x900.png'),
    });

    // Re-expand sidebar
    await page.getByTestId('topbar-expand-sidebar-btn').click();
    await page.waitForTimeout(250);
    await expect(page.locator('.kb-sidebar')).toHaveCSS('width', '256px');

    // 7. Project Board Dark 1440x900
    await setTopbarTheme(page, 'Dark');
    await page.waitForTimeout(100);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'project-board-slash-buttons-dark-1440x900.png'),
    });
    await setTopbarTheme(page, 'Light');

    // 8. Click + New Issue in Topbar on Board -> opens QuickCreateIssueModal in place
    await page.getByTestId('topbar-new-issue-btn').click();
    const quickCreateOnBoard = page.getByTestId('quick-create-modal');
    await expect(quickCreateOnBoard).toBeVisible();
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-new-issue-modal-open-1440x900.png'),
    });
    await page.keyboard.press('Escape');
    await expect(quickCreateOnBoard).toHaveCount(0);

    // 9. Tablet 768x1024
    await page.setViewportSize({ width: 768, height: 1024 });
    await page.waitForTimeout(150);
    const tabletMetrics = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
      overflow: document.documentElement.scrollWidth > window.innerWidth,
    }));
    expect(tabletMetrics.overflow).toBe(false);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'shell-tablet-768x1024.png'),
    });

    // 10. Mobile 390x844 -> compact circular 44x44 + button, mobile breadcrumb omits "Work Items", zero overflow
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(150);
    const mobileMetrics = await page.evaluate(() => {
      const btn = document.querySelector('[data-testid="topbar-new-issue-btn"]')?.getBoundingClientRect();
      const label = document.querySelector('.kb-topbar-new-issue-label');
      const mobileCurrent = document.querySelector('.kb-breadcrumb-mobile .kb-breadcrumb-current');
      return {
        scrollWidth: document.documentElement.scrollWidth,
        innerWidth: window.innerWidth,
        overflow: document.documentElement.scrollWidth > window.innerWidth,
        newIssueWidth: btn ? Math.round(btn.width) : 0,
        newIssueHeight: btn ? Math.round(btn.height) : 0,
        labelHidden: label ? window.getComputedStyle(label).display === 'none' : false,
        mobileCurrentCount: mobileCurrent ? 1 : 0,
      };
    });
    expect(mobileMetrics.overflow).toBe(false);
    expect(mobileMetrics.newIssueWidth).toBeGreaterThanOrEqual(44);
    expect(mobileMetrics.newIssueHeight).toBeGreaterThanOrEqual(44);
    expect(mobileMetrics.labelHidden).toBe(true);
    expect(mobileMetrics.mobileCurrentCount).toBe(0);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'shell-mobile-390x844.png'),
    });

    // Also verify Workspace Home (/) at 390x844 has 0px horizontal overflow
    await page.goto('/');
    await page.waitForTimeout(100);
    const mobileHomeOverflow = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
      overflow: document.documentElement.scrollWidth > window.innerWidth,
    }));
    expect(mobileHomeOverflow.overflow).toBe(false);

    // 11. Viewer capability gating check in separate clean context
    const viewerContext = await browser.newContext({
      viewport: { width: 1440, height: 900 },
      reducedMotion: 'reduce',
      colorScheme: 'light',
      locale: 'en-US',
    });
    const viewerPage = await viewerContext.newPage();
    await mockApi(viewerPage, getKan573Handlers('viewer'));
    await viewerPage.route('**/sse*', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'text/event-stream',
        body: 'retry: 60000\n\n',
      });
    });
    const baseUrl = `http://127.0.0.1:${process.env.E2E_PORT ?? '4173'}`;
    await viewerPage.goto(`${baseUrl}/projects/KAN/issues?layout=board`);
    await expect(viewerPage.getByTestId('sidebar-workspace-bar')).toBeVisible();
    await expect(viewerPage.getByTestId('topbar-new-issue-btn')).toHaveCount(0);
    await expect(viewerPage.getByTestId('sidebar-workspace-settings-link')).toHaveCount(0);
    await viewerContext.close();

    expect(consoleErrors).toEqual([]);
    expect(pageErrors).toEqual([]);

    const evidence = {
      ticket: 'KAN-573',
      status: 'PASS',
      consoleErrors: consoleErrors.length,
      pageErrors: pageErrors.length,
      assertions: {
        homeMetrics,
        boardBoxMetrics,
        tabletMetrics,
        mobileMetrics,
        mobileHomeOverflow,
        viewerControlsHidden: true,
      },
      screenshots: [
        'workspace-home-clean-sidebar-light-1440x900.png',
        'workspace-home-clean-sidebar-dark-1440x900.png',
        'workspace-dropdown-settings-open-1440x900.png',
        'project-board-slash-buttons-new-issue-expanded-1440x900.png',
        'project-board-slash-buttons-new-issue-collapsed-1440x900.png',
        'project-board-slash-buttons-dark-1440x900.png',
        'topbar-new-issue-modal-open-1440x900.png',
        'shell-tablet-768x1024.png',
        'shell-mobile-390x844.png',
      ],
    };

    writeFileSync(
      resolve(QA_DIR, 'test-results.json'),
      JSON.stringify(evidence, null, 2) + '\n',
      'utf8',
    );
  });
});
