/**
 * Playwright E2E & Visual Verification for KAN-570:
 * Rearrange Topbar (Breadcrumb + Layout Tabs | Distinct OS-Hotkey System Search + Bell + Me-Menu),
 * Move 🛡️ Shield to Workspace Tree & 📖 Documentation Center to Me-Menu.
 */

import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import type { Page } from '@playwright/test';
import { test, expect } from './support/test';
import { mockApi, loadFixture, type MockHandlers } from './support/mockApi';

const REPO_ROOT = resolve(import.meta.dirname, '../../..');
const QA_DIR = resolve(REPO_ROOT, 'docs/qa/KAN-570');
const SCREENSHOTS_DIR = resolve(QA_DIR, 'screenshots');

const PROJECT_KAN_UUID = '01a1e706-8153-72a8-a253-2f44444546bc';

function getKan570Handlers(): MockHandlers {
  const projectKan = loadFixture<Record<string, unknown>>('project-kan');
  const issuesKan = loadFixture('issues-kan');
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
        csrf_token: 'csrf-token-kan-570',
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
    'GET /api/v1/issues': { json: issuesKan },
  };
}

async function applyNavigatorPlatform(
  page: Page,
  config: { uaDataPlatform: string; platform: string; userAgent: string },
): Promise<void> {
  await page.addInitScript((cfg) => {
    Object.defineProperty(navigator, 'userAgentData', {
      value: { platform: cfg.uaDataPlatform },
      configurable: true,
    });
    Object.defineProperty(navigator, 'platform', {
      value: cfg.platform,
      configurable: true,
    });
    Object.defineProperty(navigator, 'userAgent', {
      value: cfg.userAgent,
      configurable: true,
    });
  }, config);
}

async function setTopbarTheme(page: Page, themeName: 'Light' | 'Dark'): Promise<void> {
  await page.getByTestId('topbar-avatar-button').click();
  await page.getByRole('menuitemradio', { name: new RegExp(themeName, 'i') }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', themeName.toLowerCase());
}

async function measureTopbarMetrics(page: Page) {
  return page.evaluate(() => {
    const breadcrumb = document.querySelector('.kb-breadcrumb')?.getBoundingClientRect();
    const layoutSwitcher = document.querySelector('.kb-layout-switcher')?.getBoundingClientRect();
    const systemSearch = document.querySelector('[data-testid="topbar-system-search-trigger"]')?.getBoundingClientRect();
    const bell = document.querySelector('[data-testid="notifications-bell"]')?.getBoundingClientRect();
    const meMenu = document.querySelector('[data-testid="topbar-avatar-button"]')?.getBoundingClientRect();
    const topbarShieldCount = document.querySelectorAll('.kb-topbar [aria-label^="Access:"]').length;
    const topbarDocsLinkCount = document.querySelectorAll('[data-testid="topbar-docs-link"]').length;
    const inlineStyleCount = document.querySelectorAll('.kb-topbar [style]').length;

    const coords = {
      breadcrumbLeft: breadcrumb ? Math.round(breadcrumb.left) : -1,
      layoutSwitcherLeft: layoutSwitcher ? Math.round(layoutSwitcher.left) : -1,
      systemSearchLeft: systemSearch ? Math.round(systemSearch.left) : -1,
      bellLeft: bell ? Math.round(bell.left) : -1,
      meMenuLeft: meMenu ? Math.round(meMenu.left) : -1,
    };

    const monotonicOrder =
      coords.breadcrumbLeft >= 0 &&
      coords.breadcrumbLeft < coords.layoutSwitcherLeft &&
      coords.layoutSwitcherLeft < coords.systemSearchLeft &&
      coords.systemSearchLeft < coords.bellLeft &&
      coords.bellLeft < coords.meMenuLeft;

    return {
      coords,
      monotonicOrder,
      topbarShieldCount,
      topbarDocsLinkCount,
      inlineStyleCount,
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
      overflow: document.documentElement.scrollWidth > window.innerWidth,
      searchTriggerBox: systemSearch
        ? {
            width: Math.round(systemSearch.width),
            height: Math.round(systemSearch.height),
          }
        : null,
    };
  });
}

test.describe('KAN-570: Topbar Rearrange, OS-Hotkey System Search, Shield in Sidebar, Docs in Me-Menu', () => {
  test('captures all 12 verification screenshots and records DOM/coordinate parity', async ({
    page,
    browser,
  }, testInfo) => {
    if (testInfo.project.name !== 'desktop') {
      test.skip();
    }
    test.setTimeout(90000);

    mkdirSync(SCREENSHOTS_DIR, { recursive: true });

    // Linux context (default primary page)
    await applyNavigatorPlatform(page, {
      uaDataPlatform: 'Linux',
      platform: 'Linux x86_64',
      userAgent: 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36',
    });
    await mockApi(page, getKan570Handlers());

    // 1. Linux Light 1440x900
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/projects/KAN/issues?layout=board');
    await expect(page.getByTestId('topbar-system-search-trigger')).toBeVisible();
    await expect(page.getByTestId('topbar-system-search-trigger')).toHaveAttribute(
      'aria-label',
      'System Search (Ctrl+K)',
    );
    await expect(page.locator('.kb-search-kbd')).toHaveText('Ctrl+K');
    await expect(page.getByTestId('topbar-docs-link')).toHaveCount(0);

    const linuxDesktopMetrics = await measureTopbarMetrics(page);
    expect(linuxDesktopMetrics.monotonicOrder).toBe(true);
    expect(linuxDesktopMetrics.topbarShieldCount).toBe(0);
    expect(linuxDesktopMetrics.topbarDocsLinkCount).toBe(0);
    expect(linuxDesktopMetrics.inlineStyleCount).toBe(0);
    expect(linuxDesktopMetrics.overflow).toBe(false);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-order-linux-ctrlk-light-1440x900.png'),
    });

    // 2. Linux Dark 1440x900
    await setTopbarTheme(page, 'Dark');
    await page.waitForTimeout(100);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-order-linux-ctrlk-dark-1440x900.png'),
    });

    // Switch back to Light
    await setTopbarTheme(page, 'Light');

    // 3. macOS Light 1440x900 (separate clean context)
    const macContext = await browser.newContext({
      viewport: { width: 1440, height: 900 },
      reducedMotion: 'reduce',
      colorScheme: 'light',
      locale: 'en-US',
    });
    const macPage = await macContext.newPage();
    await applyNavigatorPlatform(macPage, {
      uaDataPlatform: 'macOS',
      platform: 'MacIntel',
      userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36',
    });
    await mockApi(macPage, getKan570Handlers());
    await macPage.goto(`http://127.0.0.1:${process.env.E2E_PORT ?? '4173'}/projects/KAN/issues?layout=board`);
    await expect(macPage.getByTestId('topbar-system-search-trigger')).toHaveAttribute(
      'aria-label',
      'System Search (Cmd+K)',
    );
    await expect(macPage.locator('.kb-search-kbd')).toHaveText('Cmd+K');
    const macDesktopMetrics = await measureTopbarMetrics(macPage);
    expect(macDesktopMetrics.monotonicOrder).toBe(true);

    await macPage.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-order-macos-cmdk-light-1440x900.png'),
    });

    // Check Shortcuts Cheat Sheet on macOS shows Cmd+K
    await macPage.keyboard.press('Shift+?');
    const macShortcutsModal = macPage.getByTestId('shortcuts-cheat-sheet-modal');
    await expect(macShortcutsModal).toBeVisible();
    await expect(macShortcutsModal).toContainText('Cmd+K');
    await macContext.close();

    // 4. Shortcuts Modal on Linux (Ctrl+K) 1440x900
    await page.keyboard.press('Shift+?');
    const linuxShortcutsModal = page.getByTestId('shortcuts-cheat-sheet-modal');
    await expect(linuxShortcutsModal).toBeVisible();
    await expect(linuxShortcutsModal).toContainText('Ctrl+K');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'shortcuts-modal-linux-vs-macos-1440x900.png'),
    });
    await page.keyboard.press('Escape');
    await expect(linuxShortcutsModal).toHaveCount(0);

    // 5. System Search Ctrl+K Before 1440x900
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'system-search-ctrlk-before-1440x900.png'),
    });

    // 6. System Search Command Palette Open via Ctrl+K 1440x900
    await page.keyboard.press('Control+k');
    const paletteDialog = page.locator('.kb-palette-dialog');
    await expect(paletteDialog).toBeVisible();
    await expect(page.locator('.kb-palette-input')).toBeFocused();
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'system-search-command-palette-open-after-1440x900.png'),
    });
    await page.keyboard.press('Escape');
    await expect(paletteDialog).toHaveCount(0);

    // 7. Sidebar 🛡️ Access Before 1440x900
    const sidebarAccessBtn = page.getByTestId('sidebar-workspace-access');
    await expect(sidebarAccessBtn).toBeVisible();
    await expect(sidebarAccessBtn).toContainText('Access');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'sidebar-shield-access-before-1440x900.png'),
    });

    // 8. Sidebar 🛡️ Access Popover Open After 1440x900
    await sidebarAccessBtn.click();
    const accessDialog = page.locator('div.access-inspector[role="dialog"]');
    await expect(accessDialog).toBeVisible();
    await expect(accessDialog).toContainText('EFFECTIVE ACCESS FOR PROJECT');
    await expect(accessDialog).toContainText('KAN');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'sidebar-shield-access-popover-open-after-1440x900.png'),
    });
    await page.keyboard.press('Escape');
    await expect(accessDialog).toHaveCount(0);

    // 9. Me-Menu Closed 1440x900
    const avatarBtn = page.getByTestId('topbar-avatar-button');
    await expect(avatarBtn).toHaveAttribute('aria-expanded', 'false');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'memenu-closed-1440x900.png'),
    });

    // 10. Me-Menu Open with Documentation Center 1440x900
    await avatarBtn.click();
    await expect(avatarBtn).toHaveAttribute('aria-expanded', 'true');
    const meMenuDocs = page.getByTestId('topbar-avatar-docs-link');
    await expect(meMenuDocs).toBeVisible();
    await expect(meMenuDocs).toContainText('Documentation Center');
    await expect(meMenuDocs).toHaveAttribute('href', '/docs');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'memenu-open-docs-center-after-1440x900.png'),
    });
    await page.keyboard.press('Escape');
    await expect(meMenuDocs).toHaveCount(0);

    // Small-desktop 1024x768 overflow & order check
    await page.setViewportSize({ width: 1024, height: 768 });
    await page.waitForTimeout(100);
    const desktop1024Metrics = await measureTopbarMetrics(page);
    expect(desktop1024Metrics.overflow).toBe(false);
    expect(desktop1024Metrics.monotonicOrder).toBe(true);

    // 11. Tablet 768x1024
    await page.setViewportSize({ width: 768, height: 1024 });
    await page.waitForTimeout(100);
    const tabletMetrics = await measureTopbarMetrics(page);
    expect(tabletMetrics.overflow).toBe(false);
    expect(tabletMetrics.monotonicOrder).toBe(true);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-tablet-768x1024.png'),
    });

    // 12. Mobile 390x844 (collapsed search pill >= 44x44px hit target)
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(100);
    const mobileMetrics = await measureTopbarMetrics(page);
    expect(mobileMetrics.overflow).toBe(false);
    expect(mobileMetrics.monotonicOrder).toBe(true);
    expect(mobileMetrics.searchTriggerBox).not.toBeNull();
    expect(mobileMetrics.searchTriggerBox?.width ?? 0).toBeGreaterThanOrEqual(44);
    expect(mobileMetrics.searchTriggerBox?.height ?? 0).toBeGreaterThanOrEqual(44);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-mobile-compact-search-390x844.png'),
    });

    const evidence = {
      ticket: 'KAN-570',
      status: 'PASS',
      assertions: {
        topbarShieldCount: 0,
        topbarDocsLinkCount: 0,
        inlineStyleCount: 0,
        linuxModKeyLabel: 'Ctrl+K',
        macosModKeyLabel: 'Cmd+K',
        meMenuDocsLabel: 'Documentation Center',
        sidebarAccessTestId: 'sidebar-workspace-access',
        viewports: {
          desktop_1440x900: linuxDesktopMetrics,
          macos_1440x900: macDesktopMetrics,
          compact_1024x768: desktop1024Metrics,
          tablet_768x1024: tabletMetrics,
          mobile_390x844: mobileMetrics,
        },
      },
      screenshots: [
        'topbar-order-linux-ctrlk-light-1440x900.png',
        'topbar-order-linux-ctrlk-dark-1440x900.png',
        'topbar-order-macos-cmdk-light-1440x900.png',
        'shortcuts-modal-linux-vs-macos-1440x900.png',
        'system-search-ctrlk-before-1440x900.png',
        'system-search-command-palette-open-after-1440x900.png',
        'sidebar-shield-access-before-1440x900.png',
        'sidebar-shield-access-popover-open-after-1440x900.png',
        'memenu-closed-1440x900.png',
        'memenu-open-docs-center-after-1440x900.png',
        'topbar-tablet-768x1024.png',
        'topbar-mobile-compact-search-390x844.png',
      ],
    };

    writeFileSync(
      resolve(QA_DIR, 'test-results.json'),
      JSON.stringify(evidence, null, 2) + '\n',
      'utf8',
    );
  });
});
