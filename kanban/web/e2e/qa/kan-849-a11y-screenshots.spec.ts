// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Multi-viewport accessibility and layout verification screenshots for KAN-849:
 * 1. Board view .board-card-key WCAG 2.5.8 24x24px target size & keyboard focus visibility.
 * 2. CustomFieldDefinitionEditor option keyboard focus-visible ring & mobile horizontal-overflow containment.
 */

import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import type { Page } from '@playwright/test';
import { test, expect } from '../support/test';
import { annotatedScreenshot } from '../support/annotate';
import { loadFixture, mockApi } from '../support/mockApi';

const SCREENSHOT_DIR = resolve(
  import.meta.dirname,
  '../../../../docs/qa/KAN-849/screenshots',
);
mkdirSync(SCREENSHOT_DIR, { recursive: true });

const mockCustomFieldDefinitions = [
  {
    id: 'f-cvss',
    slug: 'cvss-score',
    name: 'CVSS Score',
    tier: 'wasm',
    output_format: 'severity_pill',
    output_format_metadata: {},
    target_scope: 'PROJECT',
    credential_mode: 'INVOKING_USER',
    egress_allowlist: [],
    manifest_sha256: 'a1b2c3d4e5f60718293a4b5c6d7e8f90123456789abcdef0123456789abcdef0',
    is_enabled: true,
    approval_status: 'APPROVED',
  },
  {
    id: 'f-env',
    slug: 'target-env',
    name: 'Target Environment',
    tier: 'nsjail',
    output_format: 'text',
    output_format_metadata: { prefix: 'Env: ' },
    target_scope: 'WORKSPACE',
    credential_mode: 'PROJECT_ADMIN_SP',
    egress_allowlist: ['/api/v1/projects/KAN'],
    manifest_sha256: 'b2c3d4e5f60718293a4b5c6d7e8f90123456789abcdef0123456789abcdef01',
    is_enabled: true,
    approval_status: 'PENDING',
  },
];

async function setupKanBoardAndCustomFieldsMocks(page: Page): Promise<void> {
  await page.unroute('**/api/v1/**');
  const projectKan = loadFixture<{ priorities?: unknown[]; labels?: unknown[]; states?: unknown[] } & Record<string, unknown>>(
    'project-kan',
  );
  const meAdam = loadFixture('me-adam');
  const wipIssues = loadFixture<Record<string, unknown>>('board-kan-wip');
  await mockApi(page, {
    'GET /api/v1/me': { json: meAdam },
    'GET /api/v1/auth/me': { json: meAdam },
    'GET /api/v1/users/me': { json: meAdam },
    'GET /api/v1/auth/session': {
      json: {
        authenticated: true,
        aal_level: 2,
        csrf_token: 'test-csrf-token',
        user: meAdam,
      },
    },
    'GET /api/v1/setup/status': {
      json: { initialized: true, is_initialized: true, requires_setup: false },
    },
    'GET /api/v1/system/status': { json: loadFixture('system-status-standalone') },
    'GET /api/v1/workspaces': {
      json: {
        items: [{ id: 'ws-default', slug: 'kanban', name: 'kanban Workspace' }],
        active_workspace_id: 'ws-default',
      },
    },
    'GET /api/v1/projects': { json: [projectKan] },
    'GET /api/v1/notifications': { json: { items: [], unread_count: 0 } },
    'GET /api/v1/admin/principals': { json: [] },
    'GET /api/v1/projects/KAN': {
      json: {
        ...projectKan,
        capabilities: ['VIEW', 'COMMENT', 'EDIT', 'ADMIN', 'PROJECT_ADMIN'],
      },
    },
    'GET /api/v1/projects/KAN/issues': { json: wipIssues },
    'GET /api/v1/projects/KAN/states': { json: { items: projectKan.states ?? [] } },
    'GET /api/v1/projects/KAN/views': { json: { items: [] } },
    'GET /api/v1/projects/KAN/public-shares': { json: [] },
    'GET /api/v1/projects/KAN/members': { json: [] },
    'GET /api/v1/projects/KAN/trash': { json: [] },
    'GET /api/v1/projects/KAN/trash-items': { json: [] },
    'GET /api/v1/projects/KAN/priorities': { json: projectKan.priorities ?? [] },
    'GET /api/v1/projects/KAN/labels': { json: projectKan.labels ?? [] },
    'GET /api/v1/projects/KAN/cycles': { json: [] },
    'GET /api/v1/projects/KAN/modules': { json: [] },
    'GET /api/v1/objects/:id/access': { json: loadFixture('access-project-kan') },
    'GET /api/v1/projects/KAN/custom-fields': { json: mockCustomFieldDefinitions },
    'GET /api/v1/custom-fields/f-env/approvals': { json: [] },
    'GET /api/v1/custom-fields/f-cvss/approvals': { json: [] },
    'GET /api/v1/media-proxy': {
      status: 200,
      contentType: 'image/png',
      body: Buffer.from(
        'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=',
        'base64',
      ),
    },
  });
}

test.describe('KAN-849 A11y & Responsive Visual Proofs', () => {
  test.beforeEach(async ({ page }) => {
    process.env.QA_TICKET_ID = 'KAN-849';
    await page.addInitScript(() => {
      document.cookie = '__Host-kb_csrf=csrf-test-token-123; path=/; SameSite=Lax';
    });
    await setupKanBoardAndCustomFieldsMocks(page);
  });

  test('01-board-card-key-target: WCAG 2.5.8 24x24px key target & keyboard focus', async ({
    page,
  }, testInfo) => {
    await page.goto('/projects/KAN/issues?layout=board');
    await expect(page.locator('[data-testid="board-lanes"]')).toBeVisible();

    const keyLink = page.locator('[data-testid="board-card-key-KAN-142"]').first();
    await expect(keyLink).toBeVisible();

    const rect = await keyLink.evaluate((el) => {
      const box = el.getBoundingClientRect();
      return { width: box.width, height: box.height };
    });
    expect(rect.width).toBeGreaterThanOrEqual(24);
    expect(rect.height).toBeGreaterThanOrEqual(24);

    // Establish keyboard modality before focusing so :focus-visible engages natively
    await page.keyboard.press('Tab');
    await keyLink.focus();
    await expect(keyLink).toBeFocused();

    await annotatedScreenshot(page, testInfo, {
      name: '01-board-card-key-target',
      annotations: [
        {
          selector: '[data-testid="board-card-key-KAN-142"]',
          label: `1: .board-card-key (${String(Math.round(rect.width))}x${String(Math.round(rect.height))}px >= 24x24)`,
          note: 'WCAG 2.5.8 target sizing & keyboard focus',
        },
        {
          selector: '[data-testid="board-card-KAN-142"]',
          label: '2: Active Kanban card container',
        },
      ],
    });
  });

  test('02-custom-fields-a11y: keyboard option selection & zero horizontal overflow', async ({
    page,
  }, testInfo) => {
    await page.goto('/projects/KAN/settings/custom-fields');
    await page.waitForLoadState('networkidle');

    const editorLayout = page.locator('[data-testid="custom-fields-editor-layout"]');
    await expect(editorLayout).toBeVisible();

    // Activate keyboard modality, focus option, and select via Enter key
    await page.keyboard.press('Tab');
    const cvssItem = page.locator('[data-testid="field-item-cvss-score"]');
    await expect(cvssItem).toBeVisible();
    await cvssItem.focus();
    await page.keyboard.press('Enter');
    await expect(cvssItem).toHaveAttribute('aria-selected', 'true');
    await expect(cvssItem).toBeFocused();

    const overflow = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));
    expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.clientWidth);

    await annotatedScreenshot(page, testInfo, {
      name: '02-custom-fields-a11y',
      annotations: [
        {
          selector: '[data-testid="field-item-cvss-score"]',
          label: '1: Keyboard-selected role="option" (Enter/Space)',
          note: ':focus-visible ring active without pointer click',
        },
        {
          selector: '[data-testid="custom-fields-editor-layout"]',
          label: `2: Responsive layout (${String(overflow.scrollWidth)}px <= ${String(overflow.clientWidth)}px)`,
        },
      ],
    });
  });
});
