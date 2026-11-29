/**
 * Playwright E2E & Visual Verification for KAN-569:
 * Pinned 52px Workspace & Project Headings, Pinned New Work Item Action Bar,
 * Isolated Scrollable Navigation Region, Icon Collapse/Switchers, and Responsive Touch Targets.
 */

import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { test, expect } from './support/test';
import { mockApi, loadFixture, type MockHandlers } from './support/mockApi';

const REPO_ROOT = resolve(import.meta.dirname, '../../..');
const QA_DIR = resolve(REPO_ROOT, 'docs/qa/KAN-569');
const SCREENSHOTS_DIR = resolve(QA_DIR, 'screenshots');

function getKan569Handlers(): MockHandlers {
  const projectKan = loadFixture<Record<string, unknown>>('project-kan');
  const issuesKan = loadFixture('issues-kan');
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
  ].map((p, idx) => ({
    id: `01a1ec27-bd50-79c5-8e0e-8384849f00${String(idx + 10)}`,
    identifier: p.identifier,
    name: p.name,
    description_markdown: `${p.name} project workspace.`,
    icon_type: p.icon_type,
    icon_emoji: 'icon_emoji' in p ? p.icon_emoji : null,
    icon_url: null,
    workspace_id: 'ws-default',
    workspace_name: 'General',
    workspace_slug: 'default',
    workspace_icon_type: 'emoji' as const,
    workspace_icon_emoji: '👍',
    workspace_icon_url: null,
    modules_enabled: true,
    is_project_admin: true,
    capabilities: ['ADMIN', 'EDIT', 'VIEW'],
  }));

  const projectCatalog = [
    {
      id: '01a1e706-8153-72a8-a253-2f44444546bc',
      identifier: 'KAN',
      name: 'Kanban Platform',
      description_markdown: 'Core agent-first Kanban board, tickets, and workflows.',
      icon_type: 'letters' as const,
      icon_emoji: null,
      icon_url: null,
      workspace_id: 'ws-default',
      workspace_name: 'General',
      workspace_slug: 'default',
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
      workspace_id: 'ws-default',
      workspace_name: 'General',
      workspace_slug: 'default',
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
      workspace_id: 'ws-default',
      workspace_name: 'General',
      workspace_slug: 'default',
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
        csrf_token: 'csrf-token-kan-569',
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
    'GET /api/v1/objects/:id/access': { json: loadFixture('access-project-kan') },
    'GET /api/v1/issues': { json: issuesKan },
  };
}

async function setTopbarTheme(
  page: import('@playwright/test').Page,
  themeName: 'Light' | 'Dark',
): Promise<void> {
  await page.getByTestId('topbar-avatar-button').click();
  await page.getByRole('menuitemradio', { name: new RegExp(themeName, 'i') }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', themeName.toLowerCase());
}

interface SidebarGeometrySnapshot {
  workspaceBar: { top: number; height: number };
  projectBar: { top: number; height: number };
  topbar: { top: number; height: number };
  scrollTop: number;
  scrollHeight: number;
  clientHeight: number;
  nestedInteractiveCount: number;
  lightningCount: number;
  inlineStyleCount: number;
}

async function measureSidebarGeometry(
  page: import('@playwright/test').Page,
): Promise<SidebarGeometrySnapshot> {
  return page.evaluate(() => {
    const wsBar = document.querySelector('[data-testid="sidebar-workspace-bar"]');
    const projBar = document.querySelector('[data-testid="sidebar-project-bar"]');
    const topbar = document.querySelector('.kb-topbar');
    const scrollEl = document.querySelector('[data-testid="sidebar-scroll-region"]');
    const sidebar = document.querySelector('aside.kb-sidebar');

    const wsRect = wsBar?.getBoundingClientRect();
    const projRect = projBar?.getBoundingClientRect();
    const topRect = topbar?.getBoundingClientRect();
    const sidebarText = sidebar?.textContent ?? '';
    const lightningMatches = sidebarText.match(/⚡/g);

    return {
      workspaceBar: {
        top: wsRect ? Math.round(wsRect.top) : -1,
        height: wsRect ? Math.round(wsRect.height) : -1,
      },
      projectBar: {
        top: projRect ? Math.round(projRect.top) : -1,
        height: projRect ? Math.round(projRect.height) : -1,
      },
      topbar: {
        top: topRect ? Math.round(topRect.top) : -1,
        height: topRect ? Math.round(topRect.height) : -1,
      },
      scrollTop: scrollEl ? Math.round(scrollEl.scrollTop) : -1,
      scrollHeight: scrollEl ? Math.round(scrollEl.scrollHeight) : -1,
      clientHeight: scrollEl ? Math.round(scrollEl.clientHeight) : -1,
      nestedInteractiveCount: document.querySelectorAll('.kb-sidebar a button, .kb-sidebar button a').length,
      lightningCount: lightningMatches ? lightningMatches.length : 0,
      inlineStyleCount: document.querySelectorAll('.kb-sidebar [style]').length,
    };
  });
}

test.describe('KAN-569: Pinned 52px Workspace & Project Headings + Scroll Isolation', () => {
  test('captures all 12 visual proofs and asserts pinned geometry, switchers, collapse, and mobile touch targets', async ({
    page,
  }, testInfo) => {
    if (testInfo.project.name !== 'desktop') {
      test.skip();
    }
    test.setTimeout(60000);

    mkdirSync(SCREENSHOTS_DIR, { recursive: true });
    await mockApi(page, getKan569Handlers());

    // 1. Desktop 1440x900 Light scrollTop = 0
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/projects/KAN/issues?layout=board');
    await expect(page.getByTestId('sidebar-workspace-bar')).toBeVisible();
    await expect(page.getByTestId('sidebar-project-bar')).toBeVisible();
    await expect(page.getByTestId('sidebar-project-link')).toContainText('Kanban Platform');
    await expect(page.getByTestId('sidebar-new-item-btn')).toHaveCount(0);
    await expect(page.getByTestId('topbar-new-issue-btn')).toBeVisible();

    const scrollTop0Metrics = await measureSidebarGeometry(page);
    expect(scrollTop0Metrics.workspaceBar.height).toBe(52);
    expect(scrollTop0Metrics.projectBar.height).toBe(52);
    expect(scrollTop0Metrics.topbar.height).toBe(52);
    expect(scrollTop0Metrics.workspaceBar.top).toBe(0);
    expect(scrollTop0Metrics.projectBar.top).toBe(52);
    expect(scrollTop0Metrics.nestedInteractiveCount).toBe(0);
    expect(scrollTop0Metrics.lightningCount).toBe(0);
    expect(scrollTop0Metrics.inlineStyleCount).toBe(0);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'sidebar-scroll-top-0-light-1440x900.png'),
    });

    // 2. Desktop 1440x900 Dark scrollTop = 0
    await setTopbarTheme(page, 'Dark');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'sidebar-scroll-top-0-dark-1440x900.png'),
    });

    // 3. Desktop 1440x900 Dark scrollTop = 500
    await page.evaluate(() => {
      const scrollEl = document.querySelector('[data-testid="sidebar-scroll-region"]');
      if (scrollEl) {
        scrollEl.scrollTop = 500;
      }
    });
    const scrollTop500DarkMetrics = await measureSidebarGeometry(page);
    expect(scrollTop500DarkMetrics.scrollTop).toBe(500);
    expect(scrollTop500DarkMetrics.workspaceBar.top).toBe(0);
    expect(scrollTop500DarkMetrics.projectBar.top).toBe(52);
    expect(scrollTop500DarkMetrics.workspaceBar.height).toBe(52);
    expect(scrollTop500DarkMetrics.projectBar.height).toBe(52);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'sidebar-scroll-top-500-dark-1440x900.png'),
    });

    // 4. Desktop 1440x900 Light scrollTop = 500
    await setTopbarTheme(page, 'Light');
    await page.evaluate(() => {
      const scrollEl = document.querySelector('[data-testid="sidebar-scroll-region"]');
      if (scrollEl) {
        scrollEl.scrollTop = 500;
      }
    });
    const scrollTop500LightMetrics = await measureSidebarGeometry(page);
    const driftPx = Math.max(
      Math.abs(scrollTop500LightMetrics.workspaceBar.top - scrollTop0Metrics.workspaceBar.top),
      Math.abs(scrollTop500LightMetrics.projectBar.top - scrollTop0Metrics.projectBar.top),
    );
    expect(scrollTop500LightMetrics.scrollTop).toBe(500);
    expect(driftPx).toBe(0);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'sidebar-scroll-top-500-light-1440x900.png'),
    });

    // Reset scroll for clean switcher/collapse shots
    await page.evaluate(() => {
      const scrollEl = document.querySelector('[data-testid="sidebar-scroll-region"]');
      if (scrollEl) {
        scrollEl.scrollTop = 0;
      }
    });

    // 5. Workspace Switcher Open (1440x900)
    await page.getByTestId('sidebar-workspace-switcher-btn').click();
    await expect(page.getByTestId('sidebar-workspace-dropdown')).toBeVisible();
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'sidebar-workspace-switcher-open-1440x900.png'),
    });
    await page.keyboard.press('Escape');
    await expect(page.getByTestId('sidebar-workspace-dropdown')).toHaveCount(0);

    // 6. Project Switcher Open (1440x900)
    await page.getByTestId('sidebar-project-switcher-btn').click();
    await expect(page.getByTestId('sidebar-project-dropdown')).toBeVisible();
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'sidebar-project-switcher-open-1440x900.png'),
    });
    await page.keyboard.press('Escape');
    await expect(page.getByTestId('sidebar-project-dropdown')).toHaveCount(0);

    // 7. Avatar Collapse Before & After (1440x900)
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'sidebar-avatar-collapse-before-1440x900.png'),
    });
    await page.getByTestId('sidebar-collapse-btn').click();
    await expect(page.getByTestId('topbar-expand-sidebar-btn')).toBeVisible();
    await page.waitForTimeout(250);
    await expect(page.locator('.kb-sidebar')).toHaveCSS('width', '0px');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'sidebar-avatar-collapse-after-1440x900.png'),
    });

    // Re-expand via Topbar icon
    await page.getByTestId('topbar-expand-sidebar-btn').click();
    await page.waitForTimeout(250);
    await expect(page.locator('.kb-sidebar')).toHaveCSS('width', '256px');

    // 8. Workspace Home (/) no active project selected (1440x900)
    await page.getByTestId('sidebar-workspace-home-link').click();
    await expect(page).toHaveURL(/\/$/);
    await expect(page.getByRole('button', { name: 'Select a project' })).toHaveCount(0);
    await expect(page.getByTestId('sidebar-project-bar')).toHaveCount(0);
    const homeSidebarMetrics = await measureSidebarGeometry(page);
    expect(homeSidebarMetrics.workspaceBar.height).toBe(52);
    expect(homeSidebarMetrics.workspaceBar.top).toBe(0);
    expect(homeSidebarMetrics.projectBar.height).toBe(-1);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'sidebar-workspace-home-no-project-1440x900.png'),
    });

    // 9. Mobile 390x844 drawer closed & open + >=44px touch target audit
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/projects/KAN/issues?layout=board');
    await expect(page.getByRole('button', { name: 'Open navigation' })).toBeVisible();
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'mobile-drawer-closed-390x844.png'),
    });

    await page.getByRole('button', { name: 'Open navigation' }).click();
    await expect(page.locator('.kb-sidebar.kb-sidebar-overlay')).toBeVisible();
    const mobileMetrics = await page.evaluate(() => {
      const interactiveEls = Array.from(
        document.querySelectorAll<HTMLElement>('.kb-sidebar button, .kb-sidebar a'),
      ).filter((el) => el.offsetParent !== null);
      let minPx = Infinity;
      const offending: { label: string; w: number; h: number }[] = [];
      for (const el of interactiveEls) {
        const rect = el.getBoundingClientRect();
        const minDim = Math.min(rect.width, rect.height);
        if (minDim < minPx) {
          minPx = minDim;
        }
        if (rect.width < 43.5 || rect.height < 43.5) {
          offending.push({
            label: (el.getAttribute('aria-label') ?? el.textContent).trim(),
            w: Math.round(rect.width),
            h: Math.round(rect.height),
          });
        }
      }
      const wsRect = document.querySelector('[data-testid="sidebar-workspace-bar"]')?.getBoundingClientRect();
      const projRect = document.querySelector('[data-testid="sidebar-project-bar"]')?.getBoundingClientRect();
      return {
        mobileTouchTargetMinPx: Number.isFinite(minPx) ? Math.round(minPx) : 0,
        offending,
        workspaceBarTop: wsRect ? Math.round(wsRect.top) : -1,
        workspaceBarHeight: wsRect ? Math.round(wsRect.height) : -1,
        projectBarTop: projRect ? Math.round(projRect.top) : -1,
        projectBarHeight: projRect ? Math.round(projRect.height) : -1,
      };
    });
    expect(mobileMetrics.offending).toEqual([]);
    expect(mobileMetrics.mobileTouchTargetMinPx).toBeGreaterThanOrEqual(44);
    expect(mobileMetrics.workspaceBarTop).toBe(0);
    expect(mobileMetrics.workspaceBarHeight).toBe(52);
    expect(mobileMetrics.projectBarTop).toBe(52);
    expect(mobileMetrics.projectBarHeight).toBe(52);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'mobile-drawer-open-390x844.png'),
    });

    // 10. Tablet 768x1024 drawer open
    await page.setViewportSize({ width: 768, height: 1024 });
    await page.goto('/projects/KAN/issues?layout=board');
    await page.getByRole('button', { name: 'Open navigation' }).click();
    await expect(page.locator('.kb-sidebar.kb-sidebar-overlay')).toBeVisible();
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'tablet-drawer-open-768x1024.png'),
    });

    // Write structured evidence JSON
    const evidence = {
      ticket: 'KAN-569',
      status: 'PASS',
      assertions: {
        scrollTop0: scrollTop0Metrics,
        scrollTop500Light: scrollTop500LightMetrics,
        scrollTop500Dark: scrollTop500DarkMetrics,
        workspaceBar: scrollTop0Metrics.workspaceBar,
        projectBar: scrollTop0Metrics.projectBar,
        topbar: scrollTop0Metrics.topbar,
        driftPx,
        nestedInteractiveCount: scrollTop0Metrics.nestedInteractiveCount,
        lightningCount: scrollTop0Metrics.lightningCount,
        inlineStyleCount: scrollTop0Metrics.inlineStyleCount,
        mobileTouchTargetMinPx: mobileMetrics.mobileTouchTargetMinPx,
        mobileDrawerHeaders: {
          workspaceBarTop: mobileMetrics.workspaceBarTop,
          workspaceBarHeight: mobileMetrics.workspaceBarHeight,
          projectBarTop: mobileMetrics.projectBarTop,
          projectBarHeight: mobileMetrics.projectBarHeight,
        },
        workspaceHomeNoProjectHeaders: {
          workspaceBar: homeSidebarMetrics.workspaceBar,
          projectBar: homeSidebarMetrics.projectBar,
        },
      },
      screenshots: [
        'sidebar-scroll-top-0-light-1440x900.png',
        'sidebar-scroll-top-0-dark-1440x900.png',
        'sidebar-scroll-top-500-light-1440x900.png',
        'sidebar-scroll-top-500-dark-1440x900.png',
        'sidebar-workspace-home-no-project-1440x900.png',
        'sidebar-workspace-switcher-open-1440x900.png',
        'sidebar-project-switcher-open-1440x900.png',
        'sidebar-avatar-collapse-before-1440x900.png',
        'sidebar-avatar-collapse-after-1440x900.png',
        'mobile-drawer-closed-390x844.png',
        'mobile-drawer-open-390x844.png',
        'tablet-drawer-open-768x1024.png',
      ],
    };
    writeFileSync(resolve(QA_DIR, 'test-results.json'), JSON.stringify(evidence, null, 2) + '\n', 'utf8');
  });
});
