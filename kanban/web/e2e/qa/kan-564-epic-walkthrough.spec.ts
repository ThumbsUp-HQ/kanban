// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Connected Epic Roll-Up E2E & Visual Verification for KAN-564:
 * Integrates KAN-565..KAN-570 across setup, Workspace Home cards,
 * board navigation, pinned 52px sidebar headers, contracted [icon] /
 * topbar mode, rearranged topbar with Ctrl+K System Search, sidebar
 * Access Shield, Me-Menu Documentation Center, and responsive layouts.
 */

import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import type { Page } from '@playwright/test';
import { test, expect } from '../support/test';
import { mockApi, loadFixture, type MockHandlers } from '../support/mockApi';

const REPO_ROOT = resolve(import.meta.dirname, '../../../..');
const QA_DIR = resolve(REPO_ROOT, 'docs/qa/KAN-564');
const SCREENSHOTS_DIR = resolve(QA_DIR, 'screenshots');

const PROJECT_KAN_UUID = '01a1e706-8153-72a8-a253-2f44444546bc';
const VALID_SETUP_TOKEN = `kb_setup_${'A'.repeat(43)}`;

function getSetupHandlers(): MockHandlers {
  return {
    'GET /api/v1/system/status': { json: loadFixture('system-status-prod') },
    'GET /api/v1/setup/status': {
      json: {
        initialized: false,
        is_initialized: false,
        requires_setup: true,
        needs_setup: true,
      },
    },
    'GET /api/v1/auth/session': {
      json: {
        authenticated: false,
        aal_level: 0,
        csrf_token: 'csrf-token-kan-564-setup',
      },
    },
    'GET /api/v1/notifications': { json: { items: [], unread_count: 0 } },
  };
}

function getKan564Handlers(): MockHandlers {
  const projectKan = loadFixture<Record<string, unknown>>('project-kan');
  const issuesKan = loadFixture<unknown[]>('issues-kan');
  const meAdam = loadFixture<Record<string, unknown>>('me-adam');
  const accessKan = loadFixture<Record<string, unknown>>('access-project-kan');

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

  const sampleSvg =
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="12" fill="#1d4ed8"/><circle cx="32" cy="32" r="16" fill="#ffffff"/></svg>';

  const extraProjects = [
    { identifier: 'OPS', name: 'Operations Hub', icon_type: 'letters' as const },
    { identifier: 'DOC', name: 'Docs Engine', icon_type: 'emoji' as const, icon_emoji: '📚' },
    { identifier: 'INF', name: 'Infrastructure', icon_type: 'letters' as const },
    { identifier: 'API', name: 'Gateway API', icon_type: 'letters' as const },
    { identifier: 'MOB', name: 'Mobile Client', icon_type: 'emoji' as const, icon_emoji: '📱' },
    { identifier: 'WEB', name: 'Web Workspace', icon_type: 'letters' as const },
    { identifier: 'QA', name: 'Quality Gate', icon_type: 'emoji' as const, icon_emoji: '✅' },
    { identifier: 'AI', name: 'Agent Runtime', icon_type: 'emoji' as const, icon_emoji: '🤖' },
    { identifier: 'OBS', name: 'Observability', icon_type: 'letters' as const },
    { identifier: 'BIL', name: 'Audit Ledger', icon_type: 'letters' as const },
    { identifier: 'REL', name: 'Release Train', icon_type: 'letters' as const },
    { identifier: 'SYN', name: 'Sync Service', icon_type: 'letters' as const },
    { identifier: 'DAT', name: 'Data Spine', icon_type: 'letters' as const },
    { identifier: 'NET', name: 'Zero Trust Net', icon_type: 'letters' as const },
  ].map((p, idx) => ({
    id: `01a1ec27-bd50-79c5-8e0e-8384849f00${String(idx + 10)}`,
    identifier: p.identifier,
    name: p.name,
    description_markdown: `${p.name} project workspace.`,
    icon_type: p.icon_type,
    icon_emoji: 'icon_emoji' in p ? p.icon_emoji : null,
    icon_url: null,
    workspace_id: 'ws-general',
    workspace_name: 'General',
    workspace_slug: 'general',
    workspace_icon_type: 'emoji' as const,
    workspace_icon_emoji: '👍',
    workspace_icon_url: null,
    modules_enabled: true,
    is_project_admin: true,
    capabilities: ['ADMIN', 'EDIT', 'VIEW'],
  }));

  const projectCatalog = [
    {
      id: PROJECT_KAN_UUID,
      identifier: 'KAN',
      name: 'Kanban Platform',
      description_markdown: 'Core agent-first Kanban board, tickets, and workflows.',
      icon_type: 'letters' as const,
      icon_emoji: null,
      icon_url: null,
      workspace_id: 'ws-general',
      workspace_name: 'General',
      workspace_slug: 'general',
      workspace_icon_type: 'emoji' as const,
      workspace_icon_emoji: '👍',
      workspace_icon_url: null,
      modules_enabled: true,
      is_project_admin: true,
      capabilities: ['ADMIN', 'EDIT', 'VIEW'],
    },
    {
      id: '01a1ec27-bd50-79c5-8e0e-8384849fef88',
      identifier: 'SEC',
      name: 'Security Vault',
      description_markdown: 'Zero-trust auth, CSP enforcement, and key governance.',
      icon_type: 'emoji' as const,
      icon_emoji: '🛡️',
      icon_url: null,
      workspace_id: 'ws-general',
      workspace_name: 'General',
      workspace_slug: 'general',
      workspace_icon_type: 'emoji' as const,
      workspace_icon_emoji: '👍',
      workspace_icon_url: null,
      modules_enabled: true,
      is_project_admin: true,
      capabilities: ['ADMIN', 'EDIT', 'VIEW'],
    },
    {
      id: '01a1ec27-bd50-79c5-8e0e-8384849fef99',
      identifier: 'MED',
      name: 'Media Core',
      description_markdown: 'Safe SVG sanitization and media viewport rendering.',
      icon_type: 'image' as const,
      icon_emoji: null,
      icon_url: '/api/v1/projects/MED/icon',
      workspace_id: 'ws-general',
      workspace_name: 'General',
      workspace_slug: 'general',
      workspace_icon_type: 'emoji' as const,
      workspace_icon_emoji: '👍',
      workspace_icon_url: null,
      modules_enabled: true,
      is_project_admin: false,
      capabilities: ['EDIT', 'VIEW'],
    },
    ...extraProjects,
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
        csrf_token: 'csrf-token-kan-564',
      },
    },
    'GET /api/v1/notifications': { json: { items: [], unread_count: 0 } },
    'GET /api/v1/media-proxy': {
      status: 200,
      contentType: 'image/png',
      body: Buffer.from(
        'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=',
        'base64',
      ),
    },
    'GET /api/v1/workspaces': {
      json: [
        {
          id: 'ws-general',
          name: 'General',
          slug: 'general',
          is_current: true,
          role: 'WORKSPACE_ADMIN',
          icon_type: 'emoji',
          icon_emoji: '👍',
          icon_url: null,
        },
        {
          id: 'ws-design',
          name: 'Design Systems',
          slug: 'design',
          is_current: false,
          role: 'WORKSPACE_ADMIN',
          icon_type: 'emoji',
          icon_emoji: '🎨',
          icon_url: null,
        },
      ],
    },
    'GET /api/v1/projects': {
      json: {
        items: projectCatalog,
      },
    },
    'GET /api/v1/projects/MED/icon': {
      status: 200,
      contentType: 'image/svg+xml',
      body: Buffer.from(sampleSvg, 'utf8'),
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
    'GET /api/v1/projects/:key/issues': { json: { items: issuesKan, total: issuesKan.length } },
    'GET /api/v1/projects/:key/states': {
      json: {
        items: [
          { id: 'state-backlog', name: 'Backlog', group: 'backlog' },
          { id: 'state-todo', name: 'Todo', group: 'unstarted' },
          { id: 'state-in-progress', name: 'In Progress', group: 'started' },
          { id: 'state-in-review', name: 'In Review', group: 'started' },
          { id: 'state-done', name: 'Done', group: 'completed' },
          { id: 'state-canceled', name: 'Canceled', group: 'cancelled' },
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
        caller_capabilities: ['VIEW', 'EDIT', 'ADMIN', 'SHARE'],
      },
    },
    'GET /api/v1/objects/:id/access': {
      json: {
        ...accessKan,
        object_type: 'PROJECT',
        canonical_key: 'KAN',
        caller_capabilities: ['VIEW', 'EDIT', 'ADMIN', 'SHARE'],
      },
    },
    'GET /api/v1/workspaces/:workspace/access-manifest': {
      json: {
        ...accessKan,
        object_type: 'WORKSPACE',
        canonical_key: 'general',
        caller_capabilities: ['VIEW', 'EDIT', 'ADMIN', 'SHARE'],
      },
    },
    'GET /api/v1/issues': { json: { items: issuesKan, total: issuesKan.length } },
  };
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

async function setTopbarTheme(page: Page, themeName: 'Light' | 'Dark'): Promise<void> {
  await page.getByTestId('topbar-avatar-button').click();
  await page.getByRole('menuitemradio', { name: new RegExp(themeName, 'i') }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', themeName.toLowerCase());
}

async function measureSidebarGeometry(page: Page) {
  return page.evaluate(() => {
    const wsBar = document.querySelector('[data-testid="sidebar-workspace-bar"]');
    const projBar = document.querySelector('[data-testid="sidebar-project-bar"]');
    const actionBar = document.querySelector('[data-testid="sidebar-action-bar"]');
    const scrollEl = document.querySelector('[data-testid="sidebar-scroll-region"]');

    const wsRect = wsBar?.getBoundingClientRect();
    const projRect = projBar?.getBoundingClientRect();
    const actionRect = actionBar?.getBoundingClientRect();

    return {
      workspaceBar: {
        top: wsRect ? Math.round(wsRect.top) : -1,
        height: wsRect ? Math.round(wsRect.height) : -1,
      },
      projectBar: {
        top: projRect ? Math.round(projRect.top) : -1,
        height: projRect ? Math.round(projRect.height) : -1,
      },
      actionBar: {
        top: actionRect ? Math.round(actionRect.top) : -1,
        height: actionRect ? Math.round(actionRect.height) : -1,
      },
      scrollTop: scrollEl ? Math.round(scrollEl.scrollTop) : -1,
      scrollHeight: scrollEl ? Math.round(scrollEl.scrollHeight) : -1,
      clientHeight: scrollEl ? Math.round(scrollEl.clientHeight) : -1,
    };
  });
}

test.describe('KAN-564: Epic Roll-Up Integrated Walkthrough', () => {
  test('verifies integrated KAN-565..KAN-570 stack and captures all 13 screenshots', async ({
    page,
    browser,
  }, testInfo) => {
    test.skip(testInfo.project.name !== 'desktop', 'Desktop roll-up walkthrough');
    test.setTimeout(90000);

    mkdirSync(SCREENSHOTS_DIR, { recursive: true });

    const trackedConsoleErrors: string[] = [];
    const trackedPageErrors: string[] = [];
    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const text = msg.text();
        if (
          !text.startsWith('The source list for the Content Security Policy directive') &&
          !text.includes('WebSocket connection to') &&
          !text.includes('Error during WebSocket handshake')
        ) {
          trackedConsoleErrors.push(text);
        }
      }
    });
    page.on('pageerror', (err) => {
      trackedPageErrors.push(err.message);
    });

    // 1. SetupClaimPage (/setup) with needs_setup: true -> General / general prefill
    const setupContext = await browser.newContext({
      viewport: { width: 1440, height: 900 },
      reducedMotion: 'reduce',
      colorScheme: 'light',
      locale: 'en-US',
    });
    const setupPage = await setupContext.newPage();
    setupPage.on('console', (msg) => {
      if (msg.type() === 'error') {
        const text = msg.text();
        if (!text.startsWith('The source list for the Content Security Policy directive')) {
          trackedConsoleErrors.push(text);
        }
      }
    });
    setupPage.on('pageerror', (err) => {
      trackedPageErrors.push(err.message);
    });
    await mockApi(setupPage, getSetupHandlers());
    await setupPage.route('**/sse*', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'text/event-stream',
        body: 'retry: 60000\n\n',
      });
    });
    const baseUrl = `http://127.0.0.1:${process.env.E2E_PORT ?? '4173'}`;
    await setupPage.goto(`${baseUrl}/setup?token=${VALID_SETUP_TOKEN}`);
    await expect(setupPage.getByTestId('setup-claim-page')).toBeVisible();
    const wsNameInput = setupPage.getByTestId('setup-workspace-name');
    const wsSlugInput = setupPage.getByTestId('setup-workspace-slug');
    await expect(wsNameInput).toHaveValue('General');
    await expect(wsSlugInput).toHaveValue('general');
    await wsNameInput.scrollIntoViewIfNeeded();
    await setupPage.waitForTimeout(100);
    await setupPage.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'e2e-01-setup-general-workspace-light-1440x900.png'),
    });
    await setupContext.close();

    // Setup authenticated Linux context for Steps 2..13
    await applyLinuxPlatform(page);
    await mockApi(page, getKan564Handlers());
    await page.route('**/sse*', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'text/event-stream',
        body: 'retry: 60000\n\n',
      });
    });

    // 2. Workspace Home (/) Light 1440x900
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/');
    await expect(page.getByTestId('breadcrumb-workspace-link')).toContainText('General');
    await expect(page.getByTestId('breadcrumb-current-section')).toHaveText('Workspace Home');
    await expect(page.getByTestId('sidebar-workspace-bar')).toContainText('General');
    await expect(page.getByTestId('project-card-KAN')).toBeVisible();
    await expect(page.getByTestId('project-card-SEC')).toBeVisible();
    await expect(page.getByTestId('project-card-MED')).toBeVisible();

    const homeLightChecks = await page.evaluate(() => {
      const topbarText = document.querySelector('.kb-topbar')?.textContent ?? '';
      const homeGridText = document.querySelector('[data-testid="workspace-projects-grid"]')?.textContent ?? '';
      const kanText = document.querySelector('[data-testid="project-card-avatar-KAN"]')?.textContent;
      const secText = document.querySelector('[data-testid="project-card-avatar-SEC"]')?.textContent;
      const medImg = document.querySelector<HTMLImageElement>('[data-testid="project-card-avatar-MED"] img');
      const wsBarRect = document.querySelector('[data-testid="sidebar-workspace-bar"]')?.getBoundingClientRect();
      return {
        hasWorkItemsInHomeTopbar: topbarText.includes('Work Items'),
        hasLightningInCards: homeGridText.includes('⚡'),
        kanText,
        secText,
        medImgComplete: Boolean(medImg?.complete && medImg.naturalWidth > 0),
        wsBarHeight: wsBarRect ? Math.round(wsBarRect.height) : -1,
        overflowDesktopPx: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
      };
    });

    expect(homeLightChecks.hasWorkItemsInHomeTopbar).toBe(false);
    expect(homeLightChecks.hasLightningInCards).toBe(false);
    expect(homeLightChecks.kanText).toBe('KA');
    expect(homeLightChecks.secText).toBe('🛡️');
    expect(homeLightChecks.medImgComplete).toBe(true);
    expect(homeLightChecks.wsBarHeight).toBe(52);
    expect(homeLightChecks.overflowDesktopPx).toBe(0);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'e2e-02-home-board-cards-light-1440x900.png'),
    });

    // 3. Workspace Home (/) Dark 1440x900
    await setTopbarTheme(page, 'Dark');
    await page.waitForTimeout(100);
    const homeDarkColors = await page.evaluate(() => {
      const stretchedLink = document.querySelector<HTMLElement>('.kb-project-card-stretched-link');
      const primaryLink = document.querySelector<HTMLElement>('.kb-project-card-primary-link');
      return {
        dataTheme: document.documentElement.getAttribute('data-theme'),
        stretchedLinkColor: stretchedLink ? window.getComputedStyle(stretchedLink).color : '',
        primaryLinkColor: primaryLink ? window.getComputedStyle(primaryLink).color : '',
      };
    });
    expect(homeDarkColors.dataTheme).toBe('dark');
    expect(homeDarkColors.stretchedLinkColor).toBe('rgb(249, 250, 251)');
    expect(homeDarkColors.primaryLinkColor).toBe('rgb(147, 197, 253)');

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'e2e-02-home-board-cards-dark-1440x900.png'),
    });

    // Restore Light theme and click card body -> Kanban Board
    await setTopbarTheme(page, 'Light');
    const descBox = await page
      .locator('[data-testid="project-card-KAN"] .kb-project-card-desc')
      .boundingBox();
    expect(descBox).not.toBeNull();
    if (descBox) {
      await page.mouse.click(descBox.x + descBox.width / 2, descBox.y + descBox.height / 2);
    }

    // 4. Card click navigated to /projects/KAN/issues?layout=board with Board columns
    await page.waitForURL(/\/projects\/KAN\/issues\?layout=board/);
    await expect(page.getByTestId('issues-workspace')).toBeVisible();
    await expect(page.getByTestId('board-column-state-todo')).toBeVisible();
    await expect(page.getByTestId('board-column-state-in-progress')).toBeVisible();
    await expect(page.getByTestId('board-column-state-done')).toBeVisible();
    await expect(page.getByTestId('breadcrumb-workspace-link')).toContainText('General');
    await expect(page.getByTestId('breadcrumb-project-link')).toContainText('Kanban Platform');
    await expect(page.getByTestId('sidebar-workspace-bar')).toContainText('General');
    await expect(page.getByTestId('sidebar-project-bar')).toContainText('Kanban Platform');

    const homeCardBoardNavigationUrl = page.url();

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'e2e-03-card-click-board-after-1440x900.png'),
    });

    // 5. Expanded Sidebar scrollTop = 0 geometry
    const scroll0 = await measureSidebarGeometry(page);
    expect(scroll0.workspaceBar.height).toBe(52);
    expect(scroll0.workspaceBar.top).toBe(0);
    expect(scroll0.projectBar.height).toBe(52);
    expect(scroll0.projectBar.top).toBe(52);
    expect(scroll0.actionBar.height).toBe(-1);
    await expect(page.getByTestId('topbar-new-issue-btn')).toBeVisible();
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'e2e-04-sidebar-expanded-scroll0-1440x900.png'),
    });

    // 6. Expanded Sidebar scrollTop = 500 -> zero drift on pinned headers
    await page.evaluate(() => {
      const scrollEl = document.querySelector('[data-testid="sidebar-scroll-region"]');
      if (scrollEl) {
        scrollEl.scrollTop = 500;
      }
    });
    const scroll500 = await measureSidebarGeometry(page);
    const workspaceBarDriftPx = Math.abs(scroll500.workspaceBar.top - scroll0.workspaceBar.top);
    const projectBarDriftPx = Math.abs(scroll500.projectBar.top - scroll0.projectBar.top);
    expect(scroll500.scrollTop).toBeGreaterThan(0);
    expect(scroll500.workspaceBar.top).toBe(0);
    expect(scroll500.projectBar.top).toBe(52);
    expect(workspaceBarDriftPx).toBe(0);
    expect(projectBarDriftPx).toBe(0);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'e2e-04-sidebar-expanded-scroll500-1440x900.png'),
    });

    // Reset sidebar scroll
    await page.evaluate(() => {
      const scrollEl = document.querySelector('[data-testid="sidebar-scroll-region"]');
      if (scrollEl) {
        scrollEl.scrollTop = 0;
      }
    });

    // 7. Contract Sidebar via Workspace avatar collapse button -> [👍] / + Project Switcher
    await page.getByTestId('sidebar-collapse-btn').click();
    const expandBtn = page.getByTestId('topbar-expand-sidebar-btn');
    await expect(expandBtn).toBeVisible();
    await expect(page.getByTestId('topbar-project-switcher-btn')).toBeVisible();
    await page.waitForTimeout(250);
    await expect(page.locator('.kb-sidebar')).toHaveCSS('width', '0px');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'e2e-05-sidebar-contracted-icon-slash-1440x900.png'),
    });

    // 8. Re-expand Sidebar -> Rearranged Topbar with Ctrl+K (Light 1440x900)
    await expandBtn.click();
    await page.waitForTimeout(250);
    await expect(page.locator('.kb-sidebar')).toHaveCSS('width', '256px');

    const breadcrumbBox = await page.locator('.kb-breadcrumb').boundingBox();
    const layoutSwitcherBox = await page.locator('.kb-layout-switcher').boundingBox();
    const systemSearchBox = await page.getByTestId('topbar-system-search-trigger').boundingBox();
    const bellBox = await page.getByTestId('notifications-bell').boundingBox();
    const meMenuBox = await page.getByTestId('topbar-avatar-button').boundingBox();

    expect(breadcrumbBox).not.toBeNull();
    expect(layoutSwitcherBox).not.toBeNull();
    expect(systemSearchBox).not.toBeNull();
    expect(bellBox).not.toBeNull();
    expect(meMenuBox).not.toBeNull();

    const topbarBoundingBoxOrderVerified = Boolean(
      breadcrumbBox &&
        layoutSwitcherBox &&
        systemSearchBox &&
        bellBox &&
        meMenuBox &&
        breadcrumbBox.x < layoutSwitcherBox.x &&
        layoutSwitcherBox.x < systemSearchBox.x &&
        systemSearchBox.x < bellBox.x &&
        bellBox.x < meMenuBox.x,
    );
    expect(topbarBoundingBoxOrderVerified).toBe(true);
    await expect(page.locator('.kb-search-kbd')).toHaveText('Ctrl+K');

    const topbarCleanCheck = await page.evaluate(() => ({
      topbarShieldCount: document.querySelectorAll('.kb-topbar [aria-label^="Access:"]').length,
      topbarDocsCount: document.querySelectorAll('[data-testid="topbar-docs-link"]').length,
      pageHeaderShieldCount: document.querySelectorAll('.kb-page-header [aria-label^="Access:"]').length,
      pageHeaderDocsCount: document.querySelectorAll('.kb-page-header [data-testid="topbar-docs-link"]').length,
    }));
    expect(topbarCleanCheck.topbarShieldCount).toBe(0);
    expect(topbarCleanCheck.topbarDocsCount).toBe(0);
    expect(topbarCleanCheck.pageHeaderShieldCount).toBe(0);
    expect(topbarCleanCheck.pageHeaderDocsCount).toBe(0);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'e2e-06-topbar-rearranged-ctrlk-light-1440x900.png'),
    });

    // 9. Rearranged Topbar + Ctrl+K System Search Dark 1440x900
    await setTopbarTheme(page, 'Dark');
    await page.waitForTimeout(100);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'e2e-06-topbar-rearranged-ctrlk-dark-1440x900.png'),
    });
    await setTopbarTheme(page, 'Light');

    // 10. Sidebar Shield Access -> Access Inspector popover open (1440x900)
    await page.getByTestId('sidebar-workspace-access').click();
    const accessDialog = page.locator('div.access-inspector[role="dialog"]');
    await expect(accessDialog).toBeVisible();
    await expect(accessDialog).toContainText('EFFECTIVE ACCESS FOR PROJECT');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'e2e-07-sidebar-shield-access-open-1440x900.png'),
    });
    await page.keyboard.press('Escape');
    await expect(accessDialog).toHaveCount(0);

    // 11. Me-Menu open showing Documentation Center (1440x900)
    await page.getByTestId('topbar-avatar-button').click();
    const meDocsLink = page.getByTestId('topbar-avatar-docs-link');
    await expect(meDocsLink).toBeVisible();
    await expect(meDocsLink).toContainText('Documentation Center');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'e2e-08-memenu-docs-center-open-1440x900.png'),
    });
    await page.keyboard.press('Escape');
    await expect(meDocsLink).toHaveCount(0);

    // 12. Tablet 768x1024 responsive Topbar + Board surface
    await page.setViewportSize({ width: 768, height: 1024 });
    await page.waitForTimeout(150);
    const overflowTabletPx = await page.evaluate(() =>
      Math.max(0, document.documentElement.scrollWidth - 768),
    );
    expect(overflowTabletPx).toBe(0);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'e2e-09-tablet-768x1024.png'),
    });

    // 13. Mobile 390x844 responsive Topbar + System Search + Board surface
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(150);
    const overflowMobilePx = await page.evaluate(() =>
      Math.max(0, document.documentElement.scrollWidth - 390),
    );
    expect(overflowMobilePx).toBe(0);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'e2e-10-mobile-390x844.png'),
    });

    expect(trackedConsoleErrors).toEqual([]);
    expect(trackedPageErrors).toEqual([]);

    const evidence = {
      epic: 'KAN-564',
      status: 'PASS',
      consoleErrors: trackedConsoleErrors.length,
      pageErrors: trackedPageErrors.length,
      overflowDesktopPx: homeLightChecks.overflowDesktopPx,
      overflowTabletPx,
      overflowMobilePx,
      workspaceBarHeightPx: scroll0.workspaceBar.height,
      projectBarHeightPx: scroll0.projectBar.height,
      workspaceBarDriftPx,
      projectBarDriftPx,
      topbarBoundingBoxOrderVerified,
      homeCardBoardNavigationUrl,
      metrics: {
        scroll0,
        scroll500,
        topbarBoxes: {
          breadcrumbX: breadcrumbBox ? Math.round(breadcrumbBox.x) : -1,
          layoutSwitcherX: layoutSwitcherBox ? Math.round(layoutSwitcherBox.x) : -1,
          systemSearchX: systemSearchBox ? Math.round(systemSearchBox.x) : -1,
          bellX: bellBox ? Math.round(bellBox.x) : -1,
          meMenuX: meMenuBox ? Math.round(meMenuBox.x) : -1,
        },
        topbarCleanCheck,
      },
      screenshots: [
        'e2e-01-setup-general-workspace-light-1440x900.png',
        'e2e-02-home-board-cards-light-1440x900.png',
        'e2e-02-home-board-cards-dark-1440x900.png',
        'e2e-03-card-click-board-after-1440x900.png',
        'e2e-04-sidebar-expanded-scroll0-1440x900.png',
        'e2e-04-sidebar-expanded-scroll500-1440x900.png',
        'e2e-05-sidebar-contracted-icon-slash-1440x900.png',
        'e2e-06-topbar-rearranged-ctrlk-light-1440x900.png',
        'e2e-06-topbar-rearranged-ctrlk-dark-1440x900.png',
        'e2e-07-sidebar-shield-access-open-1440x900.png',
        'e2e-08-memenu-docs-center-open-1440x900.png',
        'e2e-09-tablet-768x1024.png',
        'e2e-10-mobile-390x844.png',
      ],
    };

    writeFileSync(
      resolve(QA_DIR, 'test-results.json'),
      JSON.stringify(evidence, null, 2) + '\n',
      'utf8',
    );
  });
});
