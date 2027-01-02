import { expect, test, type Page } from '@playwright/test';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const SCREENSHOT_DIR = path.resolve(__dirname, '../../../docs/qa/KAN-932/screenshots');

const NOW = '2026-12-29T18:30:00Z';

const ME_USER = {
  id: 'u-adam',
  handle: 'adamoutler@gmail.com',
  display_name: 'Adam Outler',
  email: 'adamoutler@gmail.com',
  is_admin: true,
  is_server_admin: true,
  avatar_url: null,
};

const STATES = [
  { id: 's-backlog', name: 'Backlog', group: 'backlog', color: '#94a3b8', emoji: '🗂️', sort_order: 1 },
  { id: 's-todo', name: 'To Do', group: 'unstarted', color: '#64748b', emoji: '📋', sort_order: 2 },
  { id: 's-inprog', name: 'In Progress', group: 'started', color: '#3b82f6', emoji: '⚙️', sort_order: 3 },
  { id: 's-done', name: 'Done', group: 'completed', color: '#10b981', emoji: '✅', sort_order: 4 },
];

const PRIORITIES = [
  { slug: 'none', label: 'None', emoji: '➖', sort_order: 0 },
  { slug: 'low', label: 'Low', emoji: '🟢', sort_order: 1 },
  { slug: 'medium', label: 'Medium', emoji: '🟡', sort_order: 2 },
  { slug: 'high', label: 'High', emoji: '🟠', sort_order: 3 },
  { slug: 'urgent', label: 'Urgent', emoji: '🔴', sort_order: 4 },
];

const CYCLES = [
  { id: 'cyc-1', name: 'Phase 0 - Foundation', status: 'active', completed_count: 5, issue_count: 12 },
  { id: 'cyc-2', name: 'Phase 1 - Hardening', status: 'upcoming', completed_count: 0, issue_count: 8 },
];

const MODULES = [
  { id: 'mod-1', name: 'Drawer & Rail', emoji: '🧩', color: '#6366f1' },
];

const LABELS = [
  { id: 'lbl-1', name: 'security', color_hex: '#3b82f6' },
];

const CUSTOM_FIELD_DEFS = [
  {
    id: 'cf-target-env',
    project_id: 'proj-kan',
    name: 'Target Environment',
    slug: 'target_environment',
    output_format: 'select',
    output_format_metadata: {
      options: [
        { value: 'production', label: 'Production', color_token: 'danger' },
        { value: 'staging', label: 'Staging', color_token: 'warning' },
      ],
    },
    egress_allowlist: [],
    field_kind: 'editable',
    is_enabled: true,
    sort_order: 1,
    default_value: 'staging',
  },
];

const CUSTOM_FIELD_VALUES = [
  {
    field_id: 'cf-target-env',
    slug: 'target_environment',
    name: 'Target Environment',
    output_format: 'select',
    value: 'staging',
    status: 'ok',
  },
];

const ISSUE_DETAIL = {
  id: 'iss-1',
  object_id: 'obj-1',
  key: 'KAN-1',
  project_key: 'KAN',
  project_id: 'proj-kan',
  workspace_slug: 'default',
  summary: 'Fix drawer mobile right clipping and desktop Properties Rail overflow',
  description:
    'Validates wrapped assignee chips, email-as-handle compact `display_name` rendering, wrapped **Target Environment** custom field label, unclipped **In Progress** state & **Phase 0 - Foundation** cycle selectors, and comment Edit/Delete action wrapping across desktop, tablet, and mobile viewports.',
  description_markdown:
    'Validates wrapped assignee chips, email-as-handle compact `display_name` rendering, wrapped **Target Environment** custom field label, unclipped **In Progress** state & **Phase 0 - Foundation** cycle selectors, and comment Edit/Delete action wrapping across desktop, tablet, and mobile viewports.',
  etag: '"etag-kan-1"',
  capabilities: ['VIEW', 'COMMENT', 'EDIT', 'TRANSITION', 'ADMIN'],
  editable_fields: [
    'state',
    'priority',
    'assignees',
    'dates',
    'cycle_id',
    'modules',
    'parent_id',
    'label_ids',
    'custom_fields',
  ],
  state: STATES[2],
  state_id: STATES[2]?.id ?? 's-inprog',
  priority: PRIORITIES[0],
  priority_slug: 'none',
  assignees: [
    {
      id: 'asg-1',
      kind: 'principal',
      principal: { id: 'u-alex', handle: 'alex_rivera', display_name: 'Alex Rivera', type: 'USER' },
    },
    {
      id: 'asg-2',
      kind: 'principal',
      principal: { id: 'u-adam', handle: 'adamoutler@gmail.com', display_name: 'Adam Outler', type: 'USER' },
    },
    {
      id: 'asg-3',
      kind: 'agent',
      agent: { id: 'ag-qa', handle: 'qa-sentinel', display_name: 'QA Sentinel Bot' },
      principal: { id: 'ag-qa', handle: 'qa-sentinel', display_name: 'QA Sentinel Bot', type: 'AGENT' },
    },
    {
      id: 'asg-4',
      kind: 'principal',
      principal: { id: 'u-vendor', handle: 'vendor-contact@example.com', display_name: '', type: 'USER' },
    },
  ],
  cycle_id: 'cyc-1',
  cycle: CYCLES[0],
  module_ids: ['mod-1'],
  modules: [MODULES[0]],
  label_ids: ['lbl-1'],
  labels: [LABELS[0]],
  parent: null,
  custom_fields: {
    target_environment: 'staging',
  },
  provenance: {
    created_by: { id: 'u-alex', handle: 'alex_rivera', display_name: 'Alex Rivera' },
    overridden: false,
  },
  links: [],
  created_at: NOW,
  updated_at: NOW,
};

function apiResponseFor(pathname: string): unknown {
  if (pathname === '/api/v1/setup/status') return { initialized: true, needs_setup: false };
  if (pathname === '/api/v1/auth/session') {
    return { authenticated: true, user: ME_USER, principal: ME_USER, csrf_token: 'mock-csrf' };
  }
  if (pathname === '/api/v1/auth/me') return ME_USER;
  if (pathname === '/api/v1/system/status') return { status: 'ok', version: '0.1.0', auth_mode: 'local' };
  if (pathname === '/api/v1/workspaces') {
    return [{ id: 'ws-1', slug: 'default', name: 'Default Workspace', role: 'OWNER', capabilities: ['VIEW', 'EDIT', 'ADMIN'] }];
  }
  if (pathname === '/api/v1/workspaces/default') {
    return { id: 'ws-1', slug: 'default', name: 'Default Workspace', role: 'OWNER', capabilities: ['VIEW', 'EDIT', 'ADMIN'] };
  }
  if (
    pathname === '/api/v1/workspaces/default/projects' ||
    pathname === '/api/v1/projects' ||
    pathname === '/api/v1/projects/autocomplete'
  ) {
    return [{
      id: 'proj-kan',
      key: 'KAN',
      name: 'Platform Core',
      workspace_slug: 'default',
      modules_enabled: true,
      cycles_enabled: true,
      capabilities: ['VIEW', 'COMMENT', 'EDIT', 'TRANSITION', 'ADMIN'],
    }];
  }
  if (pathname === '/api/v1/projects/KAN') {
    return {
      id: 'proj-kan',
      key: 'KAN',
      name: 'Platform Core',
      workspace_slug: 'default',
      modules_enabled: true,
      cycles_enabled: true,
      states: STATES,
      priorities: PRIORITIES,
      labels: LABELS,
      cycles: CYCLES,
      modules: MODULES,
      capabilities: ['VIEW', 'COMMENT', 'EDIT', 'TRANSITION', 'ADMIN'],
    };
  }
  if (pathname === '/api/v1/projects/KAN/states') return STATES;
  if (pathname === '/api/v1/projects/KAN/priorities') return PRIORITIES;
  if (pathname === '/api/v1/projects/KAN/cycles') return CYCLES;
  if (pathname === '/api/v1/projects/KAN/modules') return MODULES;
  if (pathname === '/api/v1/projects/KAN/labels') return LABELS;
  if (pathname === '/api/v1/projects/KAN/custom-fields') return CUSTOM_FIELD_DEFS;
  if (pathname === '/api/v1/projects/KAN/issues') return { items: [ISSUE_DETAIL], total: 1 };
  if (pathname === '/api/v1/issues/KAN-1') return ISSUE_DETAIL;
  if (pathname === '/api/v1/issues/KAN-1/custom-fields') return CUSTOM_FIELD_VALUES;
  if (pathname === '/api/v1/issues/KAN-1/subscription') return { subscribed: false };
  if (pathname === '/api/v1/objects/obj-1/canonical-url') return { url: '/projects/KAN/issues/KAN-1' };
  if (pathname === '/api/v1/issues/KAN-1/activity') {
    return {
      items: [{
        id: 'cmt-1',
        kind: 'comment',
        type: 'comment',
        event_type: 'COMMENT_CREATED',
        action: 'comment_created',
        actor: { id: 'u-alex', handle: 'alex_rivera', display_name: 'Alex Rivera', type: 'USER' },
        author: { id: 'u-alex', handle: 'alex_rivera', display_name: 'Alex Rivera', type: 'USER' },
        body: 'Verified wrapping of assignee chips, **Target Environment** label, and Edit/Delete actions.',
        body_markdown: 'Verified wrapping of assignee chips, **Target Environment** label, and Edit/Delete actions.',
        created_at: NOW,
        updated_at: NOW,
        can_edit: true,
        can_delete: true,
        reactions: [],
        replies: [],
      }],
      counts: { all: 1, comments: 1, history: 0, gates: 0 },
      next_cursor: null,
    };
  }
  if (pathname === '/api/v1/issues/KAN-1/comments') {
    return {
      items: [{
        id: 'cmt-1',
        author: { id: 'u-alex', handle: 'alex_rivera', display_name: 'Alex Rivera', type: 'USER' },
        body: 'Verified wrapping of assignee chips, **Target Environment** label, and Edit/Delete actions.',
        body_markdown: 'Verified wrapping of assignee chips, **Target Environment** label, and Edit/Delete actions.',
        created_at: NOW,
        updated_at: NOW,
        can_edit: true,
        can_delete: true,
        reactions: [],
        replies: [],
      }],
      next_cursor: null,
    };
  }
  if (pathname.includes('/members') || pathname.includes('/principals')) return [ME_USER];
  if (pathname.includes('/features')) return { cycles: true, modules: true };
  return [];
}

async function setupMockPage(page: Page, theme: 'light' | 'dark'): Promise<{
  pageErrors: string[];
  consoleErrors: string[];
  cspNotices: string[];
}> {
  const pageErrors: string[] = [];
  const consoleErrors: string[] = [];
  const cspNotices: string[] = [];

  page.on('pageerror', (err) => pageErrors.push(err.message));
  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      const text = msg.text();
      // Pre-existing CSP notice from kanban/web/e2e/support/csp.ts:6 (PRODUCTION_CSP, served by kanban/web/vite.config.ts:19)
      if (text.includes("Content Security Policy directive 'img-src' contains an invalid source: 'data:image/")) {
        cspNotices.push(text);
        return;
      }
      consoleErrors.push(text);
    }
  });

  await page.addInitScript((t) => {
    localStorage.setItem('kb-theme', t);
    localStorage.setItem('kanban-theme', t);
    document.addEventListener('DOMContentLoaded', () => {
      document.documentElement.setAttribute('data-theme', t);
      if (t === 'dark') document.documentElement.classList.add('dark');
      else document.documentElement.classList.remove('dark');
    });

    class MockWebSocket extends EventTarget {
      url: string;
      readyState: number;
      onopen: ((ev: Event) => void) | null = null;
      onmessage: ((ev: MessageEvent) => void) | null = null;
      onclose: ((ev: CloseEvent) => void) | null = null;
      onerror: ((ev: Event) => void) | null = null;
      static CONNECTING = 0;
      static OPEN = 1;
      static CLOSING = 2;
      static CLOSED = 3;

      constructor(url: string) {
        super();
        this.url = url;
        this.readyState = 1;
        setTimeout(() => {
          const ev = new Event('open');
          this.dispatchEvent(ev);
          if (typeof this.onopen === 'function') this.onopen(ev);
        }, 10);
      }
      send(): void {
        // no-op for offline layout test
      }
      close(): void {
        this.readyState = 3;
      }
    }

    (window as unknown as { WebSocket: unknown }).WebSocket = MockWebSocket;
  }, theme);

  await page.route('**/api/**', async (route) => {
    const pathname = new URL(route.request().url()).pathname;
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(apiResponseFor(pathname)),
    });
  });

  await page.route('**/events**', async (route) => {
    await route.fulfill({ status: 200, contentType: 'text/event-stream', body: '' });
  });

  return { pageErrors, consoleErrors, cspNotices };
}

async function openDrawerAndAssertLayout(
  page: Page,
  theme: 'light' | 'dark',
  scrollToTargetEnv: boolean,
): Promise<{
  docScrollWidth: number;
  innerWidth: number;
  railOverflowCount: number;
  overflowingControls: { tag: string; text: string; right: number; innerWidth: number }[];
  targetEnvVisible: boolean;
  targetEnvText: string;
  targetEnvRight: number;
  inProgressText: string;
  inProgressRight: number;
  inProgressClipped: boolean;
  vendorRight: number;
  reconnectingChip: string | null;
}> {
  await page.goto('/projects/KAN/board?peek=KAN-1', { waitUntil: 'networkidle' });
  await page.evaluate((t) => {
    document.documentElement.setAttribute('data-theme', t);
    if (t === 'dark') document.documentElement.classList.add('dark');
    else document.documentElement.classList.remove('dark');
  }, theme);

  await page.waitForSelector('.surface__rail', { state: 'visible', timeout: 10000 });
  await page.waitForSelector('[data-testid="assignee-principal-vendor-contact@example.com"]', {
    state: 'visible',
    timeout: 10000,
  });
  await page.locator('[data-testid="custom-field-row-target_environment"] .custom-fields-rail-label-text').waitFor({ state: 'visible', timeout: 10000 });
  await page.waitForTimeout(250);

  if (scrollToTargetEnv) {
    await page.evaluate(() => {
      const target = document.querySelector('[data-prop="cycle"]') ?? document.querySelector('.surface__rail');
      if (target) target.scrollIntoView({ behavior: 'instant', block: 'center' });
    });
    await page.waitForTimeout(150);
  }

  return page.evaluate(() => {
    const innerWidth = window.innerWidth;
    const docScrollWidth = document.documentElement.scrollWidth;
    const rail = document.querySelector('.surface__rail');
    const controls = rail
      ? Array.from(rail.querySelectorAll('button, select, input, a, [role="button"], .assignee-pill'))
      : [];

    const overflowingControls: { tag: string; text: string; right: number; innerWidth: number }[] = [];
    for (const el of controls) {
      const rect = el.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) continue;
      if (rect.right > innerWidth + 0.5) {
        overflowingControls.push({
          tag: el.tagName.toLowerCase(),
          text: el.textContent.trim().slice(0, 40),
          right: Math.round(rect.right * 10) / 10,
          innerWidth,
        });
      }
    }

    const envEl = Array.from(document.querySelectorAll('.surface__rail *')).find(
      (el) => el.children.length === 0 && el.textContent.trim() === 'Target Environment',
    );
    const envRect = envEl ? envEl.getBoundingClientRect() : null;

    const stateSelect = document.querySelector<HTMLSelectElement>('#prop-state-select, [data-testid="header-state-select"]');
    const stateRect = stateSelect ? stateSelect.getBoundingClientRect() : null;
    const stateOptionText = stateSelect?.selectedOptions[0]?.textContent.trim() ?? '';

    const vendorEl = document.querySelector('[data-testid="assignee-principal-vendor-contact@example.com"]');
    const vendorRect = vendorEl ? vendorEl.getBoundingClientRect() : null;
    const chip = document.querySelector('.realtime-status-chip');

    return {
      docScrollWidth,
      innerWidth,
      railOverflowCount: overflowingControls.length,
      overflowingControls,
      targetEnvVisible: Boolean(envEl && envRect && envRect.width > 0 && envRect.right <= innerWidth + 0.5),
      targetEnvText: envEl ? envEl.textContent.trim() : '',
      targetEnvRight: envRect ? Math.round(envRect.right * 10) / 10 : -1,
      inProgressText: stateOptionText,
      inProgressRight: stateRect ? Math.round(stateRect.right * 10) / 10 : -1,
      inProgressClipped: Boolean(stateRect && stateRect.right > innerWidth + 0.5),
      vendorRight: vendorRect ? Math.round(vendorRect.right * 10) / 10 : -1,
      reconnectingChip: chip ? chip.textContent : null,
    };
  });
}

test.describe('KAN-932 Properties Rail responsive layout', () => {
  test('renders unclipped rail controls across Desktop, Tablet, and Mobile viewports', async ({ page }) => {
    test.setTimeout(60000);
    const scenarios: {
      name: string;
      width: number;
      height: number;
      theme: 'light' | 'dark';
      scrollToTargetEnv: boolean;
      filename: string;
      requireInProgressUnclipped?: boolean;
    }[] = [
      {
        name: 'Desktop Light 1440x900',
        width: 1440,
        height: 900,
        theme: 'light',
        scrollToTargetEnv: false,
        filename: '01-drawer-kan1-desktop-1440x900-light.png',
        requireInProgressUnclipped: true,
      },
      {
        name: 'Desktop Dark 1440x900',
        width: 1440,
        height: 900,
        theme: 'dark',
        scrollToTargetEnv: false,
        filename: '02-drawer-kan1-desktop-1440x900-dark.png',
        requireInProgressUnclipped: true,
      },
      {
        name: 'Tablet Light 1024x768',
        width: 1024,
        height: 768,
        theme: 'light',
        scrollToTargetEnv: true,
        filename: '03-drawer-kan1-tablet-1024x768-light.png',
        requireInProgressUnclipped: true,
      },
      {
        name: 'Mobile Light 390x844',
        width: 390,
        height: 844,
        theme: 'light',
        scrollToTargetEnv: true,
        filename: '04-drawer-kan1-mobile-390x844-light.png',
      },
      {
        name: 'Mobile Dark 390x844',
        width: 390,
        height: 844,
        theme: 'dark',
        scrollToTargetEnv: true,
        filename: '05-drawer-kan1-mobile-390x844-dark.png',
      },
    ];

    const allPageErrors: string[] = [];
    const allConsoleErrors: string[] = [];
    const allCspNotices: string[] = [];

    for (const scenario of scenarios) {
      const { pageErrors, consoleErrors, cspNotices } = await setupMockPage(page, scenario.theme);
      await page.setViewportSize({ width: scenario.width, height: scenario.height });

      const metrics = await openDrawerAndAssertLayout(page, scenario.theme, scenario.scrollToTargetEnv);

      await page.screenshot({
        path: path.join(SCREENSHOT_DIR, scenario.filename),
        fullPage: false,
      });

      console.log(scenario.filename, JSON.stringify(metrics));

      expect(metrics.docScrollWidth, `${scenario.name} horizontal overflow`).toBeLessThanOrEqual(metrics.innerWidth);
      expect(metrics.railOverflowCount, `${scenario.name} overflowing rail controls: ${JSON.stringify(metrics.overflowingControls)}`).toBe(0);
      expect(metrics.targetEnvVisible, `${scenario.name} Target Environment visible`).toBe(true);
      expect(metrics.targetEnvText, `${scenario.name} full Target Environment label`).toBe('Target Environment');
      expect(metrics.vendorRight, `${scenario.name} vendor email pill right bound`).toBeLessThanOrEqual(metrics.innerWidth);
      expect(metrics.reconnectingChip, `${scenario.name} offline reconnecting chip`).toBeNull();

      if (scenario.requireInProgressUnclipped) {
        expect(metrics.inProgressText, `${scenario.name} In Progress option text`).toContain('In Progress');
        expect(metrics.inProgressClipped, `${scenario.name} In Progress unclipped`).toBe(false);
      }

      allPageErrors.push(...pageErrors);
      allConsoleErrors.push(...consoleErrors);
      allCspNotices.push(...cspNotices);

      await page.unroute('**/api/**');
      await page.unroute('**/events**');
      page.removeAllListeners('pageerror');
      page.removeAllListeners('console');
    }

    console.log(
      `page_errors=${String(allPageErrors.length)} console_errors=${String(allConsoleErrors.length)} csp_notices=${String(allCspNotices.length)}`,
    );
    expect(allPageErrors, `page errors: ${allPageErrors.join('; ')}`).toHaveLength(0);
    expect(allConsoleErrors, `console errors: ${allConsoleErrors.join('; ')}`).toHaveLength(0);
  });
});
