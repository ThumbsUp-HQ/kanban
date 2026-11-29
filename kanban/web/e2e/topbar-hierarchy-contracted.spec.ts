/**
 * Playwright E2E & Visual Verification for KAN-568:
 * Topbar Workspace Identity Unification, Contracted [icon] / Toggle,
 * Workspace Home Breadcrumb Fix, and Accessible Project Switcher Dropdown.
 */

import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { test, expect } from './support/test';
import { mockApi, loadFixture, type MockHandlers } from './support/mockApi';

const REPO_ROOT = resolve(import.meta.dirname, '../../..');
const QA_DIR = resolve(REPO_ROOT, 'docs/qa/KAN-568');
const SCREENSHOTS_DIR = resolve(QA_DIR, 'screenshots');

function getKan568Handlers(): MockHandlers {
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
    {
      id: '01a1ec27-bd50-79c5-8e0e-8384849fef88',
      identifier: 'SEC',
      name: 'Security Vault',
      description_markdown: 'Zero-trust auth, CSP enforcement, and key governance.',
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
      is_project_admin: true,
      capabilities: ['ADMIN', 'EDIT', 'VIEW'],
    },
    {
      id: '01a1ec27-bd50-79c5-8e0e-8384849fef99',
      identifier: 'MED',
      name: 'Media Core',
      description_markdown: 'Safe SVG sanitization and media viewport rendering.',
      icon_type: 'image',
      icon_emoji: null,
      icon_url: '/api/v1/projects/MED/icon',
      workspace_id: 'ws-default',
      workspace_name: 'General',
      workspace_slug: 'default',
      workspace_icon_type: 'emoji',
      workspace_icon_emoji: '👍',
      workspace_icon_url: null,
      modules_enabled: true,
      is_project_admin: false,
      capabilities: ['EDIT', 'VIEW'],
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
        csrf_token: 'csrf-token-kan-568',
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

test.describe('KAN-568: Topbar Workspace Hierarchy, Contracted Icon & Project Switcher', () => {
  test('captures all 11 light/dark/contracted/switcher/responsive proofs and DOM assertions', async ({
    page,
  }, testInfo) => {
    if (testInfo.project.name !== 'desktop') {
      test.skip();
    }
    test.setTimeout(60000);

    mkdirSync(SCREENSHOTS_DIR, { recursive: true });
    await mockApi(page, getKan568Handlers());

    // 1. Workspace Home (/) Light 1440x900
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/');
    await expect(page.getByTestId('breadcrumb-workspace-link')).toBeVisible();
    await expect(page.getByTestId('breadcrumb-current-section')).toHaveText('Workspace Home');

    const homeMetrics = await page.evaluate(() => {
      const topbar = document.querySelector('.kb-topbar');
      const topbarText = topbar?.textContent ?? '';
      return {
        hasLegacyKaKanban: topbarText.includes('KA') && topbarText.includes('kanban'),
        hasLegacyLightning: topbarText.includes('⚡'),
        hasLegacyWorkItemsOnHome: topbarText.includes('Work Items'),
        nestedInteractiveCount: document.querySelectorAll('.kb-topbar a button, .kb-topbar button a').length,
        inlineStyleCount: document.querySelectorAll('.kb-topbar [style], .kb-breadcrumb [style]').length,
        overflow: document.documentElement.scrollWidth > window.innerWidth,
        scrollWidth: document.documentElement.scrollWidth,
        innerWidth: window.innerWidth,
      };
    });

    expect(homeMetrics.hasLegacyKaKanban).toBe(false);
    expect(homeMetrics.hasLegacyLightning).toBe(false);
    expect(homeMetrics.hasLegacyWorkItemsOnHome).toBe(false);
    expect(homeMetrics.nestedInteractiveCount).toBe(0);
    expect(homeMetrics.inlineStyleCount).toBe(0);
    expect(homeMetrics.overflow).toBe(false);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-workspace-home-fixed-light-1440x900.png'),
    });

    // 2. Workspace Home (/) Dark 1440x900
    await setTopbarTheme(page, 'Dark');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-workspace-home-fixed-dark-1440x900.png'),
    });

    // Switch back to Light for project screenshots
    await setTopbarTheme(page, 'Light');

    // 3. Project route expanded before (1440x900)
    await page.goto('/projects/KAN/issues?layout=board');
    await expect(page.getByTestId('breadcrumb-workspace-link')).toContainText('General');
    await expect(page.getByTestId('breadcrumb-project-link')).toContainText('Kanban Platform');
    await expect(page.getByTestId('topbar-project-switcher-btn')).toBeVisible();

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-project-expanded-before-1440x900.png'),
    });

    // 4. Contract sidebar -> [👍] / [KA] Kanban Platform ▾ / Work Items
    await page.getByRole('button', { name: 'Collapse navigation sidebar' }).click();
    const expandBtn = page.getByTestId('topbar-expand-sidebar-btn');
    await expect(expandBtn).toBeVisible();
    await expect(expandBtn).toHaveAttribute('aria-expanded', 'false');
    await expect(page.locator('.kb-topbar-expand-btn')).toHaveCount(0);
    await expect(page.getByTestId('breadcrumb-workspace-link')).toHaveCount(0);
    await page.waitForTimeout(250);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-sidebar-contracted-icon-slash-after-1440x900.png'),
    });

    // 5. Click [👍] to re-expand sidebar and wait for full 256px sidebar paint
    await expandBtn.click();
    await expect(page.getByTestId('breadcrumb-workspace-link')).toBeVisible();
    await expect(page.getByTestId('topbar-expand-sidebar-btn')).toHaveCount(0);
    await expect(page.getByRole('button', { name: /Workspace switcher: General/i })).toBeVisible();
    await page.waitForTimeout(250);
    await expect(page.locator('.kb-sidebar')).toHaveCSS('width', '256px');

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-sidebar-reexpanded-after-1440x900.png'),
    });

    // 6. Project Switcher closed (1440x900)
    const switcherBtn = page.getByTestId('topbar-project-switcher-btn');
    const expandedBeforeOpen = await switcherBtn.getAttribute('aria-expanded');
    expect(expandedBeforeOpen).toBe('false');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-project-switcher-closed-1440x900.png'),
    });

    // 7. Project Switcher open Light (1440x900)
    await switcherBtn.click();
    const expandedAfterOpen = await switcherBtn.getAttribute('aria-expanded');
    expect(expandedAfterOpen).toBe('true');
    const switcherMenu = page.getByTestId('topbar-project-switcher-menu');
    await expect(switcherMenu).toBeVisible();
    await expect(page.getByTestId('topbar-project-switcher-item-KAN')).toContainText('✓');
    await expect(page.getByTestId('topbar-project-switcher-item-SEC')).toContainText('Security Vault');
    await expect(page.getByTestId('topbar-project-switcher-item-MED')).toContainText('Media Core');
    await expect(page.getByTestId('topbar-project-switcher-create-btn')).toBeVisible();

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-project-switcher-open-light-1440x900.png'),
    });

    // 8. Project Switcher open Dark (1440x900)
    await page.keyboard.press('Escape');
    await setTopbarTheme(page, 'Dark');
    await switcherBtn.click();
    await expect(switcherMenu).toBeVisible();
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-project-switcher-open-dark-1440x900.png'),
    });

    // 9. Select SEC project from switcher -> /projects/SEC/issues?layout=board
    await page.getByTestId('topbar-project-switcher-item-SEC').click();
    await expect(page).toHaveURL(/\/projects\/SEC\/issues\?layout=board/);
    await expect(page.getByTestId('breadcrumb-project-link')).toContainText('Security Vault');
    await setTopbarTheme(page, 'Light');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-project-switcher-selected-after-1440x900.png'),
    });

    const projectMetrics = await page.evaluate(() => {
      const topbar = document.querySelector('.kb-topbar');
      const topbarText = topbar?.textContent ?? '';
      return {
        hasLegacyKaKanban: topbarText.includes('KA') && topbarText.includes('kanban'),
        hasLegacyLightning: topbarText.includes('⚡'),
        nestedInteractiveCount: document.querySelectorAll('.kb-topbar a button, .kb-topbar button a').length,
        desktopOverflow: document.documentElement.scrollWidth > window.innerWidth,
        desktopScrollWidth: document.documentElement.scrollWidth,
        desktopInnerWidth: window.innerWidth,
      };
    });

    expect(projectMetrics.hasLegacyKaKanban).toBe(false);
    expect(projectMetrics.hasLegacyLightning).toBe(false);
    expect(projectMetrics.nestedInteractiveCount).toBe(0);
    expect(projectMetrics.desktopOverflow).toBe(false);

    // 10. Tablet 768x1024
    await page.setViewportSize({ width: 768, height: 1024 });
    await page.goto('/projects/KAN/issues?layout=board');
    await expect(page.getByRole('button', { name: 'Open navigation' })).toBeVisible();
    await expect(page.getByTestId('breadcrumb-project-link')).toBeVisible();
    const tabletMetrics = await page.evaluate(() => {
      const avatar = document.querySelector('[data-testid="topbar-avatar-button"]');
      const avatarRect = avatar?.getBoundingClientRect();
      return {
        scrollWidth: document.documentElement.scrollWidth,
        innerWidth: window.innerWidth,
        overflow: document.documentElement.scrollWidth > window.innerWidth,
        avatarRightEdge: avatarRect ? Math.round(avatarRect.right) : 0,
        topbarRightFits: avatarRect ? avatarRect.right <= window.innerWidth : false,
      };
    });
    expect(tabletMetrics.overflow).toBe(false);
    expect(tabletMetrics.topbarRightFits).toBe(true);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-tablet-768x1024.png'),
    });

    // 11. Mobile 390x844
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(150);
    const mobileMetrics = await page.evaluate(() => {
      const mobileBreadcrumb = document.querySelector('.kb-breadcrumb-mobile');
      const mobileCurrent = mobileBreadcrumb?.querySelector('.kb-breadcrumb-current');
      return {
        scrollWidth: document.documentElement.scrollWidth,
        innerWidth: window.innerWidth,
        overflow: document.documentElement.scrollWidth > window.innerWidth,
        mobileBreadcrumbText: mobileCurrent?.textContent ?? '',
        mobileBreadcrumbVisible: mobileBreadcrumb
          ? window.getComputedStyle(mobileBreadcrumb).display !== 'none'
          : false,
      };
    });
    expect(mobileMetrics.overflow).toBe(false);
    expect(mobileMetrics.mobileBreadcrumbVisible).toBe(true);
    expect(mobileMetrics.mobileBreadcrumbText).toBe('Work Items');

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-mobile-390x844.png'),
    });

    // Write structured evidence JSON
    const evidence = {
      ticket: 'KAN-568',
      status: 'PASS',
      assertions: {
        legacyKaKanbanCount: 0,
        legacyLightningCount: 0,
        legacyWorkItemsOnHomeCount: 0,
        nestedInteractiveControlsCount: 0,
        inlineStyleCount: 0,
        ariaExpandedTransitions: {
          projectSwitcherBefore: expandedBeforeOpen,
          projectSwitcherAfter: expandedAfterOpen,
        },
        viewports: {
          desktop_1440x900: {
            homeOverflow: homeMetrics.overflow,
            projectOverflow: projectMetrics.desktopOverflow,
            scrollWidth: projectMetrics.desktopScrollWidth,
            innerWidth: projectMetrics.desktopInnerWidth,
          },
          tablet_768x1024: tabletMetrics,
          mobile_390x844: mobileMetrics,
        },
      },
      screenshots: [
        'topbar-workspace-home-fixed-light-1440x900.png',
        'topbar-workspace-home-fixed-dark-1440x900.png',
        'topbar-project-expanded-before-1440x900.png',
        'topbar-sidebar-contracted-icon-slash-after-1440x900.png',
        'topbar-sidebar-reexpanded-after-1440x900.png',
        'topbar-project-switcher-closed-1440x900.png',
        'topbar-project-switcher-open-light-1440x900.png',
        'topbar-project-switcher-open-dark-1440x900.png',
        'topbar-project-switcher-selected-after-1440x900.png',
        'topbar-tablet-768x1024.png',
        'topbar-mobile-390x844.png',
      ],
    };
    writeFileSync(resolve(QA_DIR, 'test-results.json'), JSON.stringify(evidence, null, 2) + '\n', 'utf8');
  });
});
