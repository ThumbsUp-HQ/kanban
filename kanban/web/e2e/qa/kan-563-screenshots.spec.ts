// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Visual verification proofs for KAN-563:
 * Ollama num_ctx field in AiProviderEditorDrawer and 4-Step Gate Wiring in Docs Center.
 * Plain ASCII hyphens only.
 */

import { resolve } from 'node:path';
import { mkdirSync } from 'node:fs';
import type { Page } from '@playwright/test';
import { test, expect } from '../support/test';
import { mockApi, loadFixture, type MockHandlers } from '../support/mockApi';

process.env.QA_TICKET_ID = 'KAN-563';
const SCREENSHOT_DIR = resolve(
  import.meta.dirname,
  '../../../../docs/qa/KAN-563/screenshots',
);
mkdirSync(SCREENSHOT_DIR, { recursive: true });

async function applyTheme(page: Page, theme: 'light' | 'dark'): Promise<void> {
  await page.evaluate((t: string) => {
    localStorage.setItem('kb:theme', t);
    document.documentElement.dataset.theme = t;
    document.documentElement.setAttribute('data-theme', t);
  }, theme);
  await page.waitForTimeout(150);
}

const mockProviders = [
  {
    id: 'prov-ollama-01',
    provider_kind: 'ollama',
    display_name: 'Local Ollama Runtime',
    base_url: 'http://127.0.0.1:11434',
    model_allowlist: ['qwen2.5-coder:7b', 'llama3.2:latest'],
    priority: 10,
    residency_tier: 'local_only',
    is_enabled: true,
    api_key_set: false,
    settings: { timeout_ms: 60000, num_ctx: 65536 },
    project_id: null,
  },
];

const mockBudgets = [
  {
    provider_config_id: 'prov-ollama-01',
    token_cap: 10000000000,
    tokens_used: 150000,
    tokens_reserved: 0,
    period_kind: 'monthly',
    period_start: '2026-11-01',
  },
];

function getMocks(): MockHandlers {
  const me = loadFixture<Record<string, unknown>>('me-adam');
  const projectKan = loadFixture<Record<string, unknown>>('project-kan');
  const adminUser = {
    ...me,
    id: '01918a22-0000-7000-8000-000000000001',
    is_server_admin: true,
    is_workspace_admin: true,
    aal_level: 2,
    auth_aal: 'aal2',
  };

  return {
    'GET /api/v1/setup/status': { json: { initialized: true, is_initialized: true, requires_setup: false } },
    'GET /api/v1/session/csrf': { json: { csrf_token: 'test-csrf-token-kan-563' } },
    'GET /api/v1/notifications': { json: { items: [], unread_count: 0 } },
    'GET /api/v1/notifications/unread-count': { json: { count: 0, unread_count: 0 } },
    'GET /api/v1/me': { json: adminUser },
    'GET /api/v1/auth/me': { json: adminUser },
    'GET /api/v1/users/me': { json: adminUser },
    'GET /api/v1/auth/session': {
      json: {
        authenticated: true,
        principal_id: adminUser.id,
        workspace_id: 'ws-kanban',
        aal_level: 2,
        csrf_token: 'test-csrf-token-kan-563',
        user: adminUser,
      },
    },
    'POST /api/v1/auth/aal2/touch': { json: { ok: true } },
    'GET /api/v1/system/status': { json: loadFixture('system-status-prod') },
    'GET /api/v1/workspaces': {
      json: [{ id: 'ws-kanban', name: 'kanban', slug: 'kanban', is_current: true }],
    },
    'GET /api/v1/workspaces/current': {
      json: { id: 'ws-kanban', name: 'kanban', slug: 'kanban' },
    },
    'GET /api/v1/workspaces/kanban': {
      json: { id: 'ws-kanban', name: 'kanban', slug: 'kanban' },
    },
    'GET /api/v1/workspaces/:workspace/settings': {
      json: { air_gap_mode: false, token_cap_monthly: 10000000 },
    },
    'GET /api/v1/workspaces/:workspace/ai-providers/settings': {
      json: { air_gap_mode: false },
    },
    'GET /api/v1/workspaces/:workspace/ai-providers': { json: mockProviders },
    'GET /api/v1/workspaces/:workspace/ai-providers/budgets': { json: mockBudgets },
    'GET /api/v1/admin/ai/providers': { json: mockProviders },
    'GET /api/v1/admin/ai/budgets': { json: mockBudgets },
    'GET /api/v1/projects': { json: [projectKan] },
    'GET /api/v1/projects/KAN': { json: projectKan },
  };
}

async function setupMocks(page: Page): Promise<void> {
  await page.addInitScript(() => {
    class MockWebSocket extends EventTarget {
      readyState = 1;
      onopen: ((ev: Event) => void) | null = null;
      onclose: ((ev: CloseEvent) => void) | null = null;
      onerror: ((ev: Event) => void) | null = null;
      onmessage: ((ev: MessageEvent) => void) | null = null;
      constructor() {
        super();
        setTimeout(() => {
          if (this.onopen) this.onopen(new Event('open'));
          this.dispatchEvent(new Event('open'));
        }, 10);
      }
      send(): void {
        // noop
      }
      close(): void {
        this.readyState = 3;
      }
    }
    // @ts-expect-error MockWebSocket for offline tests
    window.WebSocket = MockWebSocket;
  });
  await mockApi(page, getMocks());
  await page.route('**/ai-providers/budgets*', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(mockBudgets),
    });
  });
}

async function openOllamaDrawerWithNumCtx(page: Page): Promise<void> {
  await page.goto('/admin/ai');
  await expect(page.getByTestId('ai-studio-page')).toBeVisible();
  await page.getByTestId('edit-provider-btn-prov-ollama-01').click();
  await expect(page.getByTestId('ai-provider-editor-drawer')).toBeVisible();
  await page.getByTestId('advanced-settings-details-toggle').click();
  const numCtxInput = page.getByTestId('provider-num-ctx-input');
  await expect(numCtxInput).toBeVisible();
  await expect(numCtxInput).toHaveValue('65536');
  await numCtxInput.scrollIntoViewIfNeeded();
}

test.describe('KAN-563: Ollama num_ctx Drawer & Docs Center 4-Step Gate Visual Proof', () => {
  test('capture drawer light/dark, docs-center 4-step gate, tablet, and mobile screenshots', async ({
    page,
  }) => {
    test.setTimeout(120000);
    await setupMocks(page);

    // 1. Desktop Light 1440x900: Ollama drawer with num_ctx
    await page.setViewportSize({ width: 1440, height: 900 });
    await openOllamaDrawerWithNumCtx(page);
    await applyTheme(page, 'light');
    await page.screenshot({
      path: resolve(SCREENSHOT_DIR, 'drawer-ollama-num-ctx-light-1440x900.png'),
      fullPage: false,
    });

    // 2. Desktop Dark 1440x900: Ollama drawer with num_ctx
    await applyTheme(page, 'dark');
    await page.screenshot({
      path: resolve(SCREENSHOT_DIR, 'drawer-ollama-num-ctx-dark-1440x900.png'),
      fullPage: false,
    });

    // 3. Mobile 390x844: Ollama drawer responsive layout
    await page.setViewportSize({ width: 390, height: 844 });
    await applyTheme(page, 'light');
    await page.getByTestId('advanced-settings-details').evaluate((el) => {
      el.scrollIntoView({ block: 'start', behavior: 'instant' });
    });
    await page.waitForTimeout(150);
    await page.screenshot({
      path: resolve(SCREENSHOT_DIR, 'mobile-390x844.png'),
      fullPage: false,
    });

    // 4. Docs Center 1440x900 Light: 4-Step Gate Wiring Sequence
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/docs/scripted-workflows-and-transition-helpers');
    await applyTheme(page, 'light');
    await expect(page.getByTestId('docs-center-page')).toBeVisible();
    const heading = page.getByRole('heading', { name: /4-Step .* Gate Wiring Sequence/i });
    await expect(heading).toBeVisible();
    await heading.evaluate((el) => {
      el.scrollIntoView({ block: 'start', behavior: 'instant' });
    });
    await page.waitForTimeout(200);
    await page.screenshot({
      path: resolve(SCREENSHOT_DIR, 'docs-center-4step-gate-light-1440x900.png'),
      fullPage: false,
    });

    // 5. Tablet 768x1024: Docs Center 4-Step Gate Wiring responsive layout
    await page.setViewportSize({ width: 768, height: 1024 });
    await applyTheme(page, 'light');
    await heading.evaluate((el) => {
      el.scrollIntoView({ block: 'start', behavior: 'instant' });
    });
    await page.waitForTimeout(200);
    await page.screenshot({
      path: resolve(SCREENSHOT_DIR, 'tablet-768x1024.png'),
      fullPage: false,
    });
  });
});
