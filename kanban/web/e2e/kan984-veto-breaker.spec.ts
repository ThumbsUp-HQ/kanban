/**
 * Playwright E2E Verification & Visual Proofs for KAN-984 Veto Breaker UI.
 */
import fs from 'node:fs';
import path from 'node:path';
import type { Page } from '@playwright/test';
import { test, expect } from './support/test';
import { loadFixture, mockApi } from './support/mockApi';

const SCREENSHOT_DIR = path.resolve(
  import.meta.dirname,
  '../../../docs/qa/KAN-984/screenshots',
);

interface MockIssue {
  id: string;
  key: string;
  summary: string;
  state_id: string;
  board_rank: string;
  capabilities?: string[];
  rework_tripped_at?: string | null;
  rework_rejection_streak?: number | null;
  rework_max_attempts?: number | null;
  rework_remaining_attempts?: number | null;
  latest_gate_verdict?: Record<string, unknown> | null;
  gate_status?: string;
}

async function setupKan984Mocks(page: Page, opts: { isAgent?: boolean } = {}) {
  const projectData = loadFixture<Record<string, unknown>>('project-kan');
  const meBase = loadFixture<Record<string, unknown>>('me-adam');
  const me = opts.isAgent
    ? { ...meBase, id: 'agent-984', handle: 'reality-checker', principal_type: 'AGENT', type: 'AGENT', is_agent: true }
    : { ...meBase, principal_type: 'USER', type: 'USER', is_agent: false };
  const systemStatus = loadFixture<Record<string, unknown>>('system-status-prod');
  const accessProject = loadFixture<Record<string, unknown>>('access-project-kan');
  const accessKan142 = loadFixture<Record<string, unknown>>('access-kan-142');
  const activityKan142 = loadFixture<Record<string, unknown>>('activity-kan-142');
  const commentsKan142 = loadFixture<Record<string, unknown>>('comments-kan-142');
  const states = (projectData as { states?: { id: string; name: string; group: string }[] }).states ?? [];
  const startedStateId = states.find((s) => s.group === 'started')?.id ?? states[0]?.id ?? 'state-in-progress';
  const todoStateId = states.find((s) => s.group === 'unstarted')?.id ?? states[0]?.id ?? 'state-todo';

  const issues: MockIssue[] = [
    {
      id: 'iss-984',
      key: 'KAN-984',
      summary: 'Tripped veto lock breaker ticket',
      state_id: startedStateId,
      board_rank: '0000000000000001',
      capabilities: opts.isAgent
        ? ['VIEW', 'EDIT', 'TRANSITION']
        : ['VIEW', 'EDIT', 'TRANSITION', 'COMMENT', 'ADMIN'],
      rework_tripped_at: '2026-12-31T12:00:00Z',
      rework_rejection_streak: 3,
      rework_max_attempts: 3,
      rework_remaining_attempts: 0,
      gate_status: 'rejected',
      latest_gate_verdict: {
        decision: 'reject',
        hook_name: 'agency-reality-checker-done-gate',
        agent_slug: 'reality-checker',
        reason_preview: 'Missing primary source proof for edge case.',
        completed_at: '2026-12-31T12:00:00Z',
      },
    },
    {
      id: 'iss-985',
      key: 'KAN-985',
      summary: 'Warning countdown approaching lock',
      state_id: todoStateId,
      board_rank: '0000000000000002',
      capabilities: opts.isAgent
        ? ['VIEW', 'EDIT', 'TRANSITION']
        : ['VIEW', 'EDIT', 'TRANSITION', 'COMMENT', 'ADMIN'],
      rework_tripped_at: null,
      rework_rejection_streak: 2,
      rework_max_attempts: 3,
      rework_remaining_attempts: 1,
      gate_status: 'rejected',
      latest_gate_verdict: {
        decision: 'reject',
        hook_name: 'agency-reality-checker-done-gate',
        agent_slug: 'reality-checker',
        reason_preview: 'Needs one more verification artifact.',
        completed_at: '2026-12-31T11:30:00Z',
      },
    },
  ];

  await page.addInitScript(() => {
    document.cookie = '__Host-kb_csrf=csrf-test-token-123; path=/; SameSite=Lax';
    // Stub WebSocket to OPEN so no offline/reconnecting banners appear
    class OpenMockWS {
      static readonly CONNECTING = 0;
      static readonly OPEN = 1;
      static readonly CLOSING = 2;
      static readonly CLOSED = 3;
      readyState = 1;
      onopen: ((ev: Event) => void) | null = null;
      onmessage: ((ev: MessageEvent) => void) | null = null;
      onclose: ((ev: CloseEvent) => void) | null = null;
      onerror: ((ev: Event) => void) | null = null;
      constructor() {
        setTimeout(() => {
          this.onopen?.(new Event('open'));
        }, 0);
      }
      send() { /* noop */ }
      close() { this.readyState = 3; }
      addEventListener(type: string, cb: EventListener) {
        if (type === 'open') {
          setTimeout(() => {
            cb(new Event('open'));
          }, 0);
        }
      }
      removeEventListener() { /* noop */ }
    }
    (window as unknown as { WebSocket: typeof OpenMockWS }).WebSocket = OpenMockWS;
  });

  await page.unroute('**/api/v1/**');
  await mockApi(page, {
    'GET /api/v1/me': { json: me },
    'GET /api/v1/auth/me': { json: me },
    'GET /api/v1/users/me': { json: me },
    'GET /api/v1/auth/session': {
      json: { authenticated: true, aal_level: 2, csrf_token: 'csrf-test-token-123', user: me },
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
        default_max_rework_attempts: 3,
        is_project_admin: !opts.isAgent,
        capabilities: opts.isAgent
          ? ['VIEW', 'EDIT', 'TRANSITION']
          : ['PROJECT_ADMIN', 'ISSUE_MOVE', 'EDIT', 'TRANSITION', 'ADMIN'],
      },
    },
    'GET /api/v1/projects/KAN/states': { json: { items: states } },
    'GET /api/v1/projects/KAN/priorities': { json: { items: (projectData as { priorities?: unknown[] }).priorities ?? [] } },
    'GET /api/v1/projects/KAN/labels': { json: { items: (projectData as { labels?: unknown[] }).labels ?? [] } },
    'GET /api/v1/projects/KAN/cycles': { json: { items: [] } },
    'GET /api/v1/projects/KAN/modules': { json: { items: [] } },
    'GET /api/v1/projects/KAN/saved-views': { json: { items: [] } },
    'GET /api/v1/projects/KAN/views': { json: [] },
    'GET /api/v1/projects/KAN/custom-fields': { json: [] },
    'GET /api/v1/projects/KAN/docs/tree': { json: { items: [] } },
    'GET /api/v1/projects/KAN/issues': { json: { items: issues, next_cursor: null } },
    'GET /api/v1/issues/:key': (req) => {
      const found = issues.find((i) => i.key === req.params.key) ?? issues[0];
      const st = states.find((s) => s.id === found?.state_id) ?? { id: startedStateId, name: 'In Progress', group: 'started' };
      return {
        status: 200,
        json: {
          ...found,
          project_key: 'KAN',
          description_markdown: 'Verification ticket body for KAN-984.',
          state: st,
          assignees: [],
          labels: [],
          links: [],
          attachments: [],
          comments: [],
          activity: [],
        },
      };
    },
    'GET /api/v1/issues/:key/comments': { json: commentsKan142 },
    'GET /api/v1/issues/:key/activity': { json: activityKan142 },
    'GET /api/v1/issues/:key/links': { json: { outbound: [], inbound: [] } },
    'GET /api/v1/issues/:key/subscription': { json: { subscribed: false } },
    'GET /api/v1/issues/:key/state': { json: { id: startedStateId, name: 'In Progress', group: 'started' } },
    'GET /api/v1/issues/:key/delete-preview': { json: { can_delete: true, cascade_counts: {} } },
    'GET /api/v1/issues/:key/custom-fields': { json: [] },
    'GET /api/v1/issues/:key/access': { json: accessKan142 },
    'POST /api/v1/issues/:key/reset-rework-breaker': { json: { status: 'reset' } },
    'GET /api/v1/projects/KAN/access': { json: accessProject },
    'GET /api/v1/projects/KAN/assignee-suggestions': { json: { items: [] } },
    'GET /api/v1/objects/:id/canonical-url': (req) => ({
      status: 200,
      json: { url: `/projects/KAN/issues/${req.params.id ?? 'KAN-984'}` },
    }),
    'GET /api/v1/objects/:id/access': (req) => ({
      status: 200,
      json: req.params.id === 'KAN' ? accessProject : accessKan142,
    }),
    'GET /api/v1/projects/KAN/workflow-hooks': { json: { items: [], hooks: [] } },
    'GET /api/v1/projects/KAN/workflow-transitions': { json: { items: [] } },
    'GET /api/v1/agent-definitions': { json: { items: [] } },
    'GET /api/v1/projects/KAN/agents': { json: { items: [] } },
    'GET /api/v1/me/preferences': { json: {} },
    'GET /api/v1/issues/:key/read-state': { json: { read: true } },
    'POST /api/v1/issues/:key/read-state': { json: { status: 'ok' } },
    'GET /api/v1/projects/KAN/stickies': { json: { items: [] } },
    'GET /api/v1/projects/KAN/attachments': { json: { items: [] } },
    'GET /api/v1/issues/:key/attachments': { json: { items: [] } },
    'GET /api/v1/issues/:key/worklog': { json: { items: [] } },
    'GET /api/v1/projects/KAN/public-shares': { json: { items: [] } },
    'GET /api/v1/projects/KAN/members': { json: { items: [] } },
    'GET /api/v1/admin/principals': { json: { items: [] } },
    'GET /api/v1/projects/KAN/trash-items': { json: { items: [] } },
    'GET /api/v1/projects/KAN/trash': { json: { items: [] } },
    'GET /api/v1/projects/KAN/repo-bindings': { json: { items: [] } },
    'GET /api/v1/workspaces/current/agent-definitions': { json: { items: [] } },
    'GET /api/v1/projects/KAN/approved-wasm-modules': { json: { items: [] } },
    'GET /api/v1/projects/KAN/default-workflow-hooks': { json: { items: [] } },
  });
}

async function setTheme(page: Page, theme: 'light' | 'dark') {
  await page.evaluate((t) => {
    document.documentElement.setAttribute('data-theme', t);
    try {
      localStorage.setItem('kb-theme', t);
    } catch { /* ignore */ }
  }, theme);
  await page.waitForTimeout(150);
}

test.describe('KAN-984 Veto Breaker UI & Visual Proofs', () => {
  test('desktop + mobile light/dark proofs, pill isolation, touch targets, and human-only guard', async ({ page }) => {
    fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];

    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const txt = msg.text();
        consoleErrors.push(txt);
        console.log('CONSOLE_ERROR:', txt);
      }
    });
    page.on('pageerror', (err) => pageErrors.push(err.message));
    page.on('response', (res) => {
      if (res.status() === 599) {
        console.log('UNMOCKED_599:', res.request().method(), res.url());
      }
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await setupKan984Mocks(page, { isAgent: false });

    // 1. Board view with tripped pill & open popover (Desktop Light)
    await page.goto('/projects/KAN/issues?layout=board', { waitUntil: 'networkidle' });
    await setTheme(page, 'light');
    const trippedPill = page.getByTestId('gate-tripped-KAN-984');
    await expect(trippedPill).toBeVisible();
    await expect(page.locator('[data-status="tripped"]')).toBeVisible();
    await expect(page.locator('[data-status="rejected"]')).toBeVisible();

    // Pill isolation: clicking tripped pill must NOT open peek drawer
    await trippedPill.click();
    await expect(page.getByTestId('gate-tripped-popover')).toBeVisible();
    expect(page.url()).not.toContain('peek=KAN-984');
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, '01-board-tripped-pill-desktop-light.png'), fullPage: false });

    // 2. Open ClearVetoLockModal (Desktop Dark)
    await setTheme(page, 'dark');
    await page.getByTestId('clear-veto-lock-btn-KAN-984').click();
    await expect(page.getByTestId('clear-veto-lock-modal')).toBeVisible();
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, '02-clear-veto-modal-desktop-dark.png'), fullPage: false });

    // 3. Mobile (390x844) Light & Dark + touch target check (>= 44px) + zero horizontal overflow
    await page.setViewportSize({ width: 390, height: 844 });
    await setTheme(page, 'light');
    const confirmBox = await page.getByTestId('clear-veto-lock-confirm-btn').boundingBox();
    const cancelBox = await page.getByTestId('clear-veto-lock-cancel-btn').boundingBox();
    expect(confirmBox && confirmBox.height >= 44).toBe(true);
    expect(cancelBox && cancelBox.height >= 44).toBe(true);
    const mobileLightOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    );
    expect(mobileLightOverflow).toBe(true);
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, '05-clear-veto-modal-mobile-light.png'), fullPage: false });

    await setTheme(page, 'dark');
    const mobileDarkOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    );
    expect(mobileDarkOverflow).toBe(true);
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, '06-clear-veto-modal-mobile-dark.png'), fullPage: false });

    // 4. Close modal and inspect IssueSurface tripped banner (unblurred) Desktop Light & Dark
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.keyboard.press('Escape');
    await expect(page.getByTestId('clear-veto-lock-modal')).toBeHidden();

    await page.goto('/projects/KAN/issues?layout=board&peek=KAN-984', { waitUntil: 'networkidle' });
    await setTheme(page, 'light');
    await expect(page.getByTestId('rework-tripped-banner')).toBeVisible();
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, '03a-issue-surface-tripped-desktop-light.png'), fullPage: false });

    await setTheme(page, 'dark');
    await expect(page.getByTestId('rework-tripped-banner')).toBeVisible();
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, '03b-issue-surface-tripped-desktop-dark.png'), fullPage: false });

    // 5. IssueSurface warning banner (Desktop Light)
    await page.goto('/projects/KAN/issues?layout=board&peek=KAN-985', { waitUntil: 'networkidle' });
    await setTheme(page, 'light');
    await expect(page.getByTestId('rework-warning-banner')).toBeVisible();
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, '03-issue-surface-warning-desktop-light.png'), fullPage: false });

    // 6. WorkflowStudioPage bounds control (Desktop Light)
    await page.goto('/projects/KAN/settings?tab=workflows', { waitUntil: 'networkidle' });
    const wfTab = page.getByTestId('tab-workflows');
    if (await wfTab.isVisible().catch(() => false)) {
      await wfTab.click();
    }
    await setTheme(page, 'light');
    const breakerPanel = page.getByTestId('project-rework-breaker-panel');
    await expect(breakerPanel).toBeVisible();
    await breakerPanel.scrollIntoViewIfNeeded();
    await page.evaluate(() => {
      window.scrollBy(0, 120);
    });
    await page.waitForTimeout(100);
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, '04-workflow-studio-bounds-desktop-light.png'), fullPage: false });

    // Check no reconnecting banners
    const reconnectingCount = await page.getByText(/reconnecting/i).count();
    expect(reconnectingCount).toBe(0);

    // 7. Human-only guard check as AGENT principal
    await setupKan984Mocks(page, { isAgent: true });
    await page.goto('/projects/KAN/issues?layout=board&peek=KAN-984', { waitUntil: 'networkidle' });
    await expect(page.getByTestId('rework-tripped-banner')).toBeVisible();
    await expect(page.getByTestId('rework-reset-btn')).toHaveCount(0);

    // Log summary metrics for unit-test-results.txt
    console.log(
      `KAN984_PW_METRICS console_errors=${String(consoleErrors.length)} page_errors=${String(pageErrors.length)} reconnecting=${String(reconnectingCount)} confirm_btn_h=${String(confirmBox?.height ?? 0)} cancel_btn_h=${String(cancelBox?.height ?? 0)}`,
    );
    expect(pageErrors).toEqual([]);
  });
});
