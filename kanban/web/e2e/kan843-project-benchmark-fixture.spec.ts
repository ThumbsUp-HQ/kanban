/**
 * Playwright E2E & Visual Proof Suite for KAN-843:
 * ProjectSettingsPage General tab is_benchmark_fixture toggle across
 * 1440x900 (light/dark), 1024x768, and 390x844 viewports.
 */

import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { test, expect } from '@playwright/test';
import { mockApi, loadFixture, type MockHandlers } from './support/mockApi';

const REPO_ROOT = resolve(import.meta.dirname, '../../..');
const SCREENSHOTS_DIR = resolve(REPO_ROOT, 'docs/qa/KAN-843/screenshots');

function buildHandlers(): MockHandlers {
  const projectKan = loadFixture<Record<string, unknown>>('project-kan');
  const issuesKan = loadFixture('issues-kan');
  const meAdam = loadFixture<Record<string, unknown>>('me-adam');

  const currentMe = {
    ...meAdam,
    is_server_admin: true,
    is_workspace_admin: true,
    is_project_admin: true,
    workspace_role: 'WORKSPACE_ADMIN',
  };

  let projectState: Record<string, unknown> = {
    ...projectKan,
    id: 'proj-kan-1',
    identifier: 'KAN',
    name: 'Kanban Core',
    description_markdown: 'Agent-first project board.',
    modules_enabled: true,
    skip_loaded_sequence_numbers: false,
    is_benchmark_fixture: false,
    is_project_admin: true,
    capabilities: ['ADMIN', 'EDIT', 'VIEW'],
  };

  return {
    'GET /api/v1/system/status': { json: loadFixture('system-status-standalone') },
    'GET /api/v1/setup/status': {
      json: { initialized: true, is_initialized: true, requires_setup: false },
    },
    'GET /api/v1/users/me': { json: currentMe },
    'GET /api/v1/users/me/preferences': { json: {} },
    'GET /api/v1/auth/me': { json: currentMe },
    'GET /api/v1/me': { json: currentMe },
    'GET /api/v1/auth/session': {
      json: {
        authenticated: true,
        aal_level: 2,
        user: currentMe,
        csrf_token: 'csrf-token-kan-843',
      },
    },
    'GET /api/v1/notifications': { json: { items: [], unread_count: 0 } },
    'GET /api/v1/workspaces': {
      json: [
        {
          id: 'ws-general',
          name: 'General',
          slug: 'general',
          is_current: true,
          role: 'WORKSPACE_ADMIN',
          icon_type: 'letters',
          icon_emoji: null,
          icon_url: null,
        },
      ],
    },
    'GET /api/v1/admin/principals': { json: [] },
    'GET /api/v1/projects': () => ({ json: { items: [projectState] } }),
    'GET /api/v1/projects/:key': () => ({ json: projectState }),
    'PATCH /api/v1/projects/:key': (req) => {
      const body = (req.body ?? {}) as Record<string, unknown>;
      projectState = {
        ...projectState,
        ...body,
      };
      return { json: projectState };
    },
    'GET /api/v1/projects/:key/issues': { json: issuesKan },
    'GET /api/v1/projects/:key/states': {
      json: [
        {
          id: 'state-backlog',
          name: 'Backlog',
          group: 'backlog',
          color_hex: '#64748b',
          sort_order: 1,
          is_default: true,
        },
      ],
    },
    'GET /api/v1/projects/:key/views': { json: [] },
    'GET /api/v1/projects/:key/cycles': { json: { items: [] } },
    'GET /api/v1/projects/:key/modules': { json: [] },
    'GET /api/v1/projects/:key/priorities': { json: [] },
    'GET /api/v1/projects/:key/labels': { json: [] },
    'GET /api/v1/projects/:key/custom-fields': { json: [] },
    'GET /api/v1/projects/:key/members': { json: [] },
    'GET /api/v1/projects/:key/public-shares': { json: { items: [], active_count: 0 } },
    'GET /api/v1/projects/:key/trash': { json: { items: [] } },
    'GET /api/v1/projects/:key/trash-items': { json: { items: [] } },
    'GET /api/v1/projects/:key/workflows': { json: [] },
    'GET /api/v1/workspaces/:ref/ai-providers': { json: [] },
    'GET /api/v1/workspaces/:ref/agent-definitions': { json: [] },
    'GET /api/v1/objects/:id/access': { json: loadFixture('access-project-kan') },
    'GET /api/v1/issues': { json: issuesKan },
    'GET /api/v1/search': { json: { items: [] } },
  };
}

test.describe('KAN-843: Project Benchmark Fixture Settings UI & Multi-Viewport Proofs', () => {
  test('renders accessible fixture toggle and captures light/dark/tablet/mobile screenshots', async ({
    page,
  }, testInfo) => {
    if (testInfo.project.name !== 'desktop') {
      test.skip();
    }
    test.setTimeout(90000);
    mkdirSync(SCREENSHOTS_DIR, { recursive: true });

    const recorder = await mockApi(page, buildHandlers());

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/projects/KAN/settings?tab=general');
    await page.waitForLoadState('networkidle');

    const checkbox = page.getByTestId('project-benchmark-fixture-checkbox');
    await expect(checkbox).toBeVisible();
    await expect(checkbox).toHaveAttribute('id', 'project-benchmark-fixture');
    await expect(checkbox).toHaveAttribute('aria-describedby', 'project-benchmark-fixture-desc');
    await expect(checkbox).not.toBeChecked();

    await checkbox.click();
    await expect(checkbox).toBeChecked();

    await page.getByTestId('save-general-btn').click();
    await expect(page.getByText('Project settings saved successfully.')).toBeVisible();

    const patchCall = recorder.calls.find(
      (c) => c.method === 'PATCH' && c.path === '/api/v1/projects/KAN',
    );
    expect(patchCall).toBeDefined();
    expect((patchCall?.body as Record<string, unknown> | undefined)?.is_benchmark_fixture).toBe(
      true,
    );

    const fixtureCard = page.locator('.kb-general-fixture-card');
    await fixtureCard.scrollIntoViewIfNeeded();
    await checkbox.focus();

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'project-settings-fixture-1440x900-light.png'),
      fullPage: true,
    });

    await page.evaluate(() => {
      document.documentElement.setAttribute('data-theme', 'dark');
    });
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'project-settings-fixture-1440x900-dark.png'),
      fullPage: true,
    });
    await page.evaluate(() => {
      document.documentElement.removeAttribute('data-theme');
    });

    await page.setViewportSize({ width: 1024, height: 768 });
    await fixtureCard.scrollIntoViewIfNeeded();
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'project-settings-fixture-1024x768.png'),
      fullPage: true,
    });

    await page.setViewportSize({ width: 390, height: 844 });
    await fixtureCard.scrollIntoViewIfNeeded();
    const labelBox = await page.locator('label[for="project-benchmark-fixture"]').boundingBox();
    expect(labelBox).not.toBeNull();
    expect(labelBox?.height ?? 0).toBeGreaterThanOrEqual(44);
    expect(labelBox?.width ?? 0).toBeGreaterThanOrEqual(44);
    const hasOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    );
    expect(hasOverflow).toBe(false);

    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'project-settings-fixture-390x844.png'),
      fullPage: true,
    });
  });
});
