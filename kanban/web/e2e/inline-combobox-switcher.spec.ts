/**
 * Playwright E2E & Visual Proof for KAN-575:
 * In-Place WAI-ARIA 1.2 Combobox Workspace & Project Switchers with
 * 0px Layout Shift, Viewport-Fit Truncation, <mark> Substring Filtering, & Hotkeys.
 */

import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { test, expect } from './support/test';
import { mockApi, loadFixture, type MockHandlers } from './support/mockApi';

const REPO_ROOT = resolve(import.meta.dirname, '../../..');
const QA_DIR = resolve(REPO_ROOT, 'docs/qa/KAN-575');
const SCREENSHOTS_DIR = resolve(QA_DIR, 'screenshots');

interface ProjectSeed {
  id: string;
  workspace_id: string;
  identifier: string;
  name: string;
  icon_type: 'letters' | 'emoji' | 'image';
  icon_emoji: string | null;
  icon_url: string | null;
  modules_enabled: boolean;
  is_project_admin: boolean;
  capabilities: string[];
}

function buildProjectCatalog(): ProjectSeed[] {
  const base: ProjectSeed[] = [
    {
      id: '01a1e706-8153-72a8-a253-2f44444546bc',
      workspace_id: 'ws-default',
      identifier: 'KAN',
      name: 'Kanban Platform',
      icon_type: 'letters',
      icon_emoji: null,
      icon_url: null,
      modules_enabled: true,
      is_project_admin: true,
      capabilities: ['ADMIN', 'EDIT', 'VIEW'],
    },
    {
      id: '01a1ec27-bd50-79c5-8e0e-8384849f1001',
      workspace_id: 'ws-default',
      identifier: 'S101DL',
      name: 'Site 101 Delivery',
      icon_type: 'letters',
      icon_emoji: null,
      icon_url: null,
      modules_enabled: true,
      is_project_admin: true,
      capabilities: ['ADMIN', 'EDIT', 'VIEW'],
    },
    {
      id: '01a1ec27-bd50-79c5-8e0e-8384849f1002',
      workspace_id: 'ws-default',
      identifier: 'S102DL',
      name: 'Site 102 Delivery',
      icon_type: 'letters',
      icon_emoji: null,
      icon_url: null,
      modules_enabled: true,
      is_project_admin: true,
      capabilities: ['ADMIN', 'EDIT', 'VIEW'],
    },
    {
      id: '01a1ec27-bd50-79c5-8e0e-8384849f1003',
      workspace_id: 'ws-default',
      identifier: 'S103DL',
      name: 'Site 103 Delivery',
      icon_type: 'letters',
      icon_emoji: null,
      icon_url: null,
      modules_enabled: true,
      is_project_admin: true,
      capabilities: ['ADMIN', 'EDIT', 'VIEW'],
    },
    {
      id: '01a1ec27-bd50-79c5-8e0e-8384849f1004',
      workspace_id: 'ws-default',
      identifier: 'S111DL',
      name: 'Site 111 Delivery',
      icon_type: 'letters',
      icon_emoji: null,
      icon_url: null,
      modules_enabled: true,
      is_project_admin: true,
      capabilities: ['ADMIN', 'EDIT', 'VIEW'],
    },
    {
      id: '01a1ec27-bd50-79c5-8e0e-8384849f1005',
      workspace_id: 'ws-default',
      identifier: 'A543BL',
      name: 'Alpha 543 Build',
      icon_type: 'letters',
      icon_emoji: null,
      icon_url: null,
      modules_enabled: true,
      is_project_admin: true,
      capabilities: ['ADMIN', 'EDIT', 'VIEW'],
    },
  ];

  for (let i = 1; i <= 32; i++) {
    const num = String(i).padStart(2, '0');
    base.push({
      id: `01a1ec27-bd50-79c5-8e0e-8384849f20${num}`,
      workspace_id: 'ws-default',
      identifier: `PRJ${num}`,
      name: `Archive Module ${num}`,
      icon_type: 'letters',
      icon_emoji: null,
      icon_url: null,
      modules_enabled: true,
      is_project_admin: false,
      capabilities: ['EDIT', 'VIEW'],
    });
  }

  return base;
}

function createKan575Handlers(): MockHandlers {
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

  let activeWorkspaceId = 'ws-default';
  const workspaces = [
    {
      id: 'ws-default',
      name: 'Default Workspace',
      slug: 'default',
      role: 'WORKSPACE_ADMIN',
      icon_type: 'letters',
      icon_emoji: null,
      icon_url: null,
    },
    {
      id: 'ws-general',
      name: 'General',
      slug: 'general',
      role: 'WORKSPACE_ADMIN',
      icon_type: 'emoji',
      icon_emoji: '👍',
      icon_url: null,
    },
  ];

  const projects = buildProjectCatalog();

  const getWorkspacesPayload = () =>
    workspaces.map((ws) => ({
      ...ws,
      is_current: ws.id === activeWorkspaceId,
    }));

  const getActiveWorkspace = () =>
    workspaces.find((w) => w.id === activeWorkspaceId) ?? workspaces[0];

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
        csrf_token: 'csrf-token-kan-575',
      },
    },
    'GET /api/v1/notifications': { json: { items: [], unread_count: 0 } },
    'GET /api/v1/workspaces': () => ({ json: getWorkspacesPayload() }),
    'GET /api/v1/workspaces/current': () => {
      const ws = getActiveWorkspace();
      return {
        json: {
          ...ws,
          is_current: true,
        },
      };
    },
    'GET /api/v1/workspaces/:wsId': (req) => {
      const ws =
        workspaces.find((w) => w.id === req.params.wsId) ?? getActiveWorkspace();
      return {
        json: {
          ...ws,
          is_current: ws?.id === activeWorkspaceId,
        },
      };
    },
    'POST /api/v1/workspaces/:wsId/switch': (req) => {
      if (req.params.wsId) {
        activeWorkspaceId = req.params.wsId;
      }
      return {
        json: { csrf_token: 'csrf-token-kan-575-switched' },
      };
    },
    'GET /api/v1/projects/autocomplete': {
      json: {
        items: projects,
        has_more: false,
        total_count: projects.length,
      },
    },
    'GET /api/v1/projects': {
      json: {
        items: projects,
      },
    },
    'GET /api/v1/projects/:key': (req) => {
      const key = req.params.key ?? 'KAN';
      const found = projects.find((p) => p.identifier === key) ?? projects[0];
      const ws = getActiveWorkspace();
      return {
        json: {
          ...projectKan,
          ...found,
          key: found?.identifier ?? key,
          workspace_id: ws?.id ?? 'ws-default',
          workspace_name: ws?.name ?? 'Default Workspace',
          workspace_slug: ws?.slug ?? 'default',
          workspace_icon_type: ws?.icon_type ?? 'letters',
          workspace_icon_emoji: ws?.icon_emoji ?? null,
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

test.describe('KAN-575: Inline WAI-ARIA 1.2 Combobox Entity Switchers', () => {
  test('verifies zero-jump font parity, viewport-fit truncation, <mark> filter, hotkeys & captures 10 proofs', async ({
    page,
  }, testInfo) => {
    if (testInfo.project.name !== 'desktop') {
      test.skip();
    }
    test.setTimeout(90000);

    mkdirSync(SCREENSHOTS_DIR, { recursive: true });
    await mockApi(page, createKan575Handlers());

    // 1. Desktop 1440x900 Light: Closed Workspace Switcher Baseline
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/projects/KAN/issues?layout=board');
    await expect(page.getByTestId('sidebar-workspace-home-link')).toContainText('Default Workspace');
    await expect(page.getByTestId('breadcrumb-project-link')).toContainText('Kanban Platform');

    const closedMetrics = await page.evaluate(() => {
      const wsBar = document.querySelector('[data-testid="sidebar-workspace-bar"]');
      const wsName = document.querySelector('.kb-sidebar-workspace-name');
      const wsLink = document.querySelector('[data-testid="sidebar-workspace-home-link"]');
      const projBar = document.querySelector('.kb-breadcrumb-project-split');
      const projSpan = document.querySelector('[data-testid="breadcrumb-project-link"] > span:last-child');
      const wsStyle = wsName ? getComputedStyle(wsName) : null;
      const wsLinkStyle = wsLink ? getComputedStyle(wsLink) : null;
      const projStyle = projSpan ? getComputedStyle(projSpan) : null;
      return {
        wsBarHeight: wsBar?.getBoundingClientRect().height ?? 0,
        wsFontSize: wsLinkStyle?.fontSize ?? '',
        wsFontWeight: wsLinkStyle?.fontWeight ?? '',
        wsFontFamily: wsStyle?.fontFamily ?? '',
        projSplitHeight: projBar?.getBoundingClientRect().height ?? 0,
        projFontSize: projStyle?.fontSize ?? '',
        projFontWeight: projStyle?.fontWeight ?? '',
      };
    });

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'workspace-switcher-closed-before-light-1440x900.png'),
    });

    // 2. Open Workspace Switcher via button -> 0px shift, exact font parity, full text selected, unfiltered list
    await page.getByTestId('sidebar-workspace-switcher-btn').click();
    const wsInput = page.getByTestId('sidebar-workspace-combobox-input');
    await expect(wsInput).toBeVisible();
    await expect(wsInput).toBeFocused();
    await expect(page.getByTestId('sidebar-workspace-dropdown')).toBeVisible();
    await expect(page.getByTestId('sidebar-workspace-dropdown-item-default')).toBeVisible();
    await expect(page.getByTestId('sidebar-workspace-dropdown-item-general')).toBeVisible();

    const openWsMetrics = await page.evaluate(() => {
      const wsBar = document.querySelector('[data-testid="sidebar-workspace-bar"]');
      const input = document.querySelector<HTMLInputElement>('[data-testid="sidebar-workspace-combobox-input"]');
      const style = input ? getComputedStyle(input) : null;
      return {
        wsBarHeight: wsBar?.getBoundingClientRect().height ?? 0,
        fontSize: style?.fontSize ?? '',
        fontWeight: style?.fontWeight ?? '',
        fontFamily: style?.fontFamily ?? '',
        selectionStart: input?.selectionStart ?? -1,
        selectionEnd: input?.selectionEnd ?? -1,
        valueLength: input?.value.length ?? 0,
      };
    });

    expect(Math.abs(openWsMetrics.wsBarHeight - closedMetrics.wsBarHeight)).toBeLessThanOrEqual(0.5);
    expect(openWsMetrics.fontSize).toBe(closedMetrics.wsFontSize);
    expect(openWsMetrics.fontWeight).toBe(closedMetrics.wsFontWeight);
    expect(openWsMetrics.fontFamily).toBe(closedMetrics.wsFontFamily);
    expect(openWsMetrics.selectionStart).toBe(0);
    expect(openWsMetrics.selectionEnd).toBe(openWsMetrics.valueLength);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'workspace-switcher-open-selected-light-1440x900.png'),
    });

    // 3. Dark Mode Workspace Switcher
    await page.keyboard.press('Escape');
    await expect(page.getByTestId('sidebar-workspace-dropdown')).toHaveCount(0);
    await setTopbarTheme(page, 'Dark');
    await page.getByTestId('sidebar-workspace-switcher-btn').click();
    await expect(page.getByTestId('sidebar-workspace-dropdown')).toBeVisible();
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'workspace-switcher-open-selected-dark-1440x900.png'),
    });

    await page.keyboard.press('Escape');
    await setTopbarTheme(page, 'Light');

    // 4. Open Topbar Project Switcher (1440x900 Light) -> 0px shift + truncated with Show more + zero scrollbar
    await page.getByTestId('topbar-project-switcher-btn').click();
    const topbarInput = page.getByTestId('topbar-project-combobox-input');
    await expect(topbarInput).toBeVisible();
    await expect(topbarInput).toBeFocused();
    const topbarMenu = page.getByTestId('topbar-project-switcher-menu');
    await expect(topbarMenu).toBeVisible();

    const topbarOpenMetrics = await page.evaluate(() => {
      const split = document.querySelector('.kb-breadcrumb-project-split');
      const input = document.querySelector<HTMLInputElement>('[data-testid="topbar-project-combobox-input"]');
      const menu = document.querySelector('[data-testid="topbar-project-switcher-menu"]');
      const inputStyle = input ? getComputedStyle(input) : null;
      const menuStyle = menu ? getComputedStyle(menu) : null;
      return {
        projSplitHeight: split?.getBoundingClientRect().height ?? 0,
        fontSize: inputStyle?.fontSize ?? '',
        fontWeight: inputStyle?.fontWeight ?? '',
        selectionStart: input?.selectionStart ?? -1,
        selectionEnd: input?.selectionEnd ?? -1,
        valueLength: input?.value.length ?? 0,
        overflowY: menuStyle?.overflowY ?? '',
        scrollHeight: menu?.scrollHeight ?? 0,
        clientHeight: menu?.clientHeight ?? 0,
      };
    });

    expect(Math.abs(topbarOpenMetrics.projSplitHeight - closedMetrics.projSplitHeight)).toBeLessThanOrEqual(1);
    expect(topbarOpenMetrics.fontSize).toBe(closedMetrics.projFontSize);
    expect(topbarOpenMetrics.fontWeight).toBe(closedMetrics.projFontWeight);
    expect(topbarOpenMetrics.selectionStart).toBe(0);
    expect(topbarOpenMetrics.selectionEnd).toBe(topbarOpenMetrics.valueLength);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'topbar-project-switcher-open-light-1440x900.png'),
    });

    // 5. Truncation proof on 1440x900 with 38 seeded projects
    const showMoreBtn = page.getByTestId('topbar-project-switcher-show-more-option');
    await expect(showMoreBtn).toBeVisible();
    await expect(showMoreBtn).toContainText(/Show more \(\d+ more\)\.\.\./);
    expect(topbarOpenMetrics.overflowY).toBe('hidden');
    expect(topbarOpenMetrics.scrollHeight).toBeLessThanOrEqual(topbarOpenMetrics.clientHeight + 1);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'project-switcher-truncated-show-more-1440x900.png'),
    });

    // 6. Click "Show more..." -> expands to full 38 projects with overflow-y: auto
    await showMoreBtn.click();
    await expect(page.getByTestId('topbar-project-switcher-item-PRJ32')).toBeAttached();
    const expandedOverflow = await topbarMenu.evaluate((el) => getComputedStyle(el).overflowY);
    expect(expandedOverflow).toBe('auto');

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'project-switcher-expanded-show-all-1440x900.png'),
    });

    // 7. Substring filtering: "S10" -> S101DL..S103DL with <mark>, "B" -> A543BL, "L" -> all 5
    await topbarInput.fill('S10');
    await expect(page.getByTestId('topbar-project-switcher-item-S101DL')).toBeVisible();
    await expect(page.getByTestId('topbar-project-switcher-item-S102DL')).toBeVisible();
    await expect(page.getByTestId('topbar-project-switcher-item-S103DL')).toBeVisible();
    await expect(page.getByTestId('topbar-project-switcher-item-S111DL')).toHaveCount(0);
    await expect(page.getByTestId('topbar-project-switcher-item-A543BL')).toHaveCount(0);
    const s10Marks = await topbarMenu.locator('mark.kb-switcher-match').count();
    expect(s10Marks).toBeGreaterThanOrEqual(3);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'project-switcher-filter-s10-mark-1440x900.png'),
    });

    await topbarInput.fill('B');
    await expect(page.getByTestId('topbar-project-switcher-item-A543BL')).toBeVisible();
    await expect(page.getByTestId('topbar-project-switcher-item-S101DL')).toHaveCount(0);

    await topbarInput.fill('L');
    await expect(page.getByTestId('topbar-project-switcher-item-S101DL')).toBeVisible();
    await expect(page.getByTestId('topbar-project-switcher-item-S102DL')).toBeVisible();
    await expect(page.getByTestId('topbar-project-switcher-item-S103DL')).toBeVisible();
    await expect(page.getByTestId('topbar-project-switcher-item-S111DL')).toBeVisible();
    await expect(page.getByTestId('topbar-project-switcher-item-A543BL')).toBeVisible();

    await topbarInput.fill('ZZZ_NO_MATCH');
    await expect(topbarMenu.locator('.kb-switcher-empty')).toContainText('No matching projects');
    await expect(topbarMenu.locator('[role="status"]')).toHaveCount(0);

    await page.keyboard.press('Escape');
    await expect(topbarMenu).toHaveCount(0);

    // 8. Short viewport 1440x360 -> Sidebar project switcher triggers minimum 5 items fallback with overflow-y: auto
    await page.setViewportSize({ width: 1440, height: 360 });
    await page.getByTestId('sidebar-project-switcher-btn').click();
    const sidebarProjMenu = page.getByTestId('sidebar-project-dropdown');
    await expect(sidebarProjMenu).toBeVisible();
    const shortMetrics = await page.evaluate(() => {
      const menu = document.querySelector('[data-testid="sidebar-project-dropdown"]');
      const entityCount = menu?.querySelectorAll('[data-testid^="sidebar-project-dropdown-item-"]').length ?? 0;
      const showMoreCount = menu?.querySelectorAll('[data-testid="sidebar-project-dropdown-show-more-option"]').length ?? 0;
      const rect = menu?.getBoundingClientRect();
      return {
        entityCount,
        showMoreCount,
        overflowY: menu ? getComputedStyle(menu).overflowY : '',
        bottomWithinViewport: rect ? rect.bottom <= window.innerHeight + 1 : false,
      };
    });
    expect(shortMetrics.entityCount + shortMetrics.showMoreCount).toBeGreaterThanOrEqual(5);
    expect(shortMetrics.overflowY).toBe('auto');
    expect(shortMetrics.bottomWithinViewport).toBe(true);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'project-switcher-short-viewport-min5-1440x360.png'),
    });
    await page.keyboard.press('Escape');

    // 9. Hotkeys: Ctrl+W/Ctrl+P do not trigger, Shift+W expands collapsed sidebar + Escape re-collapses, Shift+W -> "G" -> Enter switches to General
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.getByTestId('sidebar-collapse-btn').click();
    await expect(page.locator('.kb-sidebar')).toHaveCSS('width', '0px');

    await page.keyboard.press('Control+w');
    await expect(page.getByTestId('sidebar-workspace-dropdown')).toHaveCount(0);
    await page.keyboard.press('Control+p');
    await expect(page.getByTestId('topbar-project-switcher-menu')).toHaveCount(0);

    // Shift+W auto-expands collapsed sidebar, Escape re-collapses
    await page.keyboard.press('Shift+W');
    await expect(page.getByTestId('sidebar-workspace-combobox-input')).toBeVisible();
    await expect(page.getByTestId('sidebar-workspace-combobox-input')).toBeFocused();
    await expect(page.getByTestId('sidebar-workspace-dropdown')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByTestId('sidebar-workspace-dropdown')).toHaveCount(0);
    await expect(page.locator('.kb-sidebar')).toHaveCSS('width', '0px');

    // Shift+W -> type "G" -> Enter -> switches workspace to General
    await page.keyboard.press('Shift+W');
    const wsHotkeyInput = page.getByTestId('sidebar-workspace-combobox-input');
    await expect(wsHotkeyInput).toBeFocused();
    await wsHotkeyInput.fill('G');
    await expect(page.getByTestId('sidebar-workspace-dropdown-item-general')).toBeVisible();
    await expect(page.getByTestId('sidebar-workspace-dropdown-item-default')).toHaveCount(0);
    await page.keyboard.press('Enter');

    await expect(page.getByTestId('sidebar-workspace-home-link')).toContainText('General');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'workspace-switched-general-after-1440x900.png'),
    });

    // 9b. Shift+P on Workspace Home / opens transient project switcher and switches to S101DL
    await page.goto('/');
    await expect(page.getByTestId('breadcrumb-current-section')).toHaveText('Workspace Home');
    await page.keyboard.press('Shift+P');
    const homeProjInput = page.getByTestId('sidebar-project-combobox-input');
    await expect(homeProjInput).toBeVisible();
    await expect(homeProjInput).toBeFocused();
    await homeProjInput.fill('S10');
    await expect(page.getByTestId('sidebar-project-dropdown-item-S101DL')).toBeVisible();
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/\/projects\/S101DL\/issues\?layout=board/);

    // 10. Mobile 390x844 coarse/narrow viewport switcher proof
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByRole('button', { name: 'Open navigation' }).click();
    await expect(page.getByTestId('sidebar-project-switcher-btn')).toBeVisible();
    await page.getByTestId('sidebar-project-switcher-btn').click();
    const mobileProjInput = page.getByTestId('sidebar-project-combobox-input');
    await expect(mobileProjInput).toBeVisible();
    await expect(page.getByTestId('sidebar-project-dropdown')).toBeVisible();

    const mobileMetrics = await page.evaluate(() => {
      const input = document.querySelector('[data-testid="sidebar-project-combobox-input"]');
      const staticSlot = document.querySelector('[data-testid="sidebar-project-combobox-slot"]');
      const opt = document.querySelector('[data-testid="sidebar-project-dropdown-item-KAN"]');
      return {
        inputFontSize: input ? getComputedStyle(input).fontSize : '',
        slotFontSize: staticSlot ? getComputedStyle(staticSlot).fontSize : '',
        optionHeight: opt?.getBoundingClientRect().height ?? 0,
        horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth,
      };
    });
    expect(mobileMetrics.inputFontSize).toBe(mobileMetrics.slotFontSize);
    expect(mobileMetrics.optionHeight).toBeGreaterThanOrEqual(44);
    expect(mobileMetrics.horizontalOverflow).toBe(false);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'switcher-mobile-390x844.png'),
    });

    writeFileSync(
      resolve(QA_DIR, 'test-results.json'),
      JSON.stringify(
        {
          ticket: 'KAN-575',
          closedMetrics,
          openWsMetrics,
          topbarOpenMetrics,
          shortMetrics,
          mobileMetrics,
          screenshots: [
            'workspace-switcher-closed-before-light-1440x900.png',
            'workspace-switcher-open-selected-light-1440x900.png',
            'workspace-switcher-open-selected-dark-1440x900.png',
            'topbar-project-switcher-open-light-1440x900.png',
            'project-switcher-truncated-show-more-1440x900.png',
            'project-switcher-expanded-show-all-1440x900.png',
            'project-switcher-short-viewport-min5-1440x360.png',
            'switcher-mobile-390x844.png',
            'project-switcher-filter-s10-mark-1440x900.png',
            'workspace-switched-general-after-1440x900.png',
          ],
        },
        null,
        2,
      ),
    );
  });
});
