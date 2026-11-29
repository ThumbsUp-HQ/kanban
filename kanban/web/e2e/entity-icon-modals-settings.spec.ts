/**
 * Playwright E2E & Visual Proof Suite for KAN-567:
 * EntityIconPicker integration in CreateWorkspaceModal, CreateProjectModal,
 * WorkspaceSettingsPage, and ProjectSettingsPage.
 */

import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { test, expect } from '@playwright/test';
import { mockApi, loadFixture, type MockHandlers } from './support/mockApi';

const REPO_ROOT = resolve(import.meta.dirname, '../../..');
const QA_DIR = resolve(REPO_ROOT, 'docs/qa/KAN-567');
const SCREENSHOTS_DIR = resolve(QA_DIR, 'screenshots');

const SAMPLE_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#1d4ed8"/><circle cx="32" cy="32" r="16" fill="#ffffff"/></svg>';

function buildBaseHandlers(opts?: {
  nonAdminWorkspaceViewer?: boolean;
}): MockHandlers {
  const projectKan = loadFixture<Record<string, unknown>>('project-kan');
  const issuesKan = loadFixture('issues-kan');
  const meAdam = loadFixture<Record<string, unknown>>('me-adam');

  const isNonAdmin = Boolean(opts?.nonAdminWorkspaceViewer);
  const currentMe = isNonAdmin
    ? {
        ...meAdam,
        is_server_admin: false,
        is_workspace_admin: false,
        is_project_admin: false,
        workspace_role: 'WORKSPACE_MEMBER',
      }
    : {
        ...meAdam,
        is_server_admin: true,
        is_workspace_admin: true,
        is_project_admin: true,
        workspace_role: 'WORKSPACE_ADMIN',
      };

  let workspaceState = {
    workspace_id: 'ws-general',
    id: 'ws-general',
    name: 'General',
    slug: 'general',
    display_name: 'General',
    default_project_visibility: 'workspace',
    session_idle_timeout_min: 120,
    session_absolute_timeout_min: 1440,
    trash_retention_days: 30,
    mcp_key_max_ttl_days: 90,
    air_gap_mode: false,
    default_skip_loaded_sequence_numbers: false,
    issue_export_enabled: true,
    issue_import_enabled: true,
    issue_export_allowed_roles: ['workspace_admin', 'project_admin', 'member'],
    icon_type: isNonAdmin ? 'emoji' : 'letters',
    icon_emoji: isNonAdmin ? '🛡️' : null as string | null,
    icon_url: null as string | null,
  };

  let projectKanState: Record<string, unknown> = {
    ...projectKan,
    id: 'proj-kan-1',
    identifier: 'KAN',
    name: 'Kanban Core',
    description_markdown: 'Agent-first project board.',
    modules_enabled: true,
    is_project_admin: true,
    capabilities: ['ADMIN', 'EDIT', 'VIEW'],
    icon_type: 'image',
    icon_emoji: null,
    icon_url: '/api/v1/projects/KAN/icon?v=initial',
  };

  let failFirstProjectIconPut = true;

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
        csrf_token: 'csrf-token-kan-567',
      },
    },
    'GET /api/v1/notifications': { json: { items: [], unread_count: 0 } },
    'GET /api/v1/workspaces': () => ({
      json: [
        {
          id: workspaceState.id,
          name: workspaceState.name,
          slug: workspaceState.slug,
          is_current: true,
          role: isNonAdmin ? 'WORKSPACE_MEMBER' : 'WORKSPACE_ADMIN',
          icon_type: workspaceState.icon_type,
          icon_emoji: workspaceState.icon_emoji,
          icon_url: workspaceState.icon_url,
        },
      ],
    }),
    'GET /api/v1/admin/workspace-settings': () => {
      if (isNonAdmin) {
        return { status: 403, json: { code: 'INSUFFICIENT_CAPABILITY', detail: 'Forbidden' } };
      }
      return { json: workspaceState };
    },
    'PATCH /api/v1/admin/workspace-settings': (req) => {
      const body = (req.body ?? {}) as Record<string, unknown>;
      workspaceState = {
        ...workspaceState,
        icon_type: (body.icon_type as string | undefined) ?? workspaceState.icon_type,
        icon_emoji: (body.icon_emoji as string | null | undefined) ?? null,
        icon_url: null,
      };
      return { json: workspaceState };
    },
    'GET /api/v1/admin/principals': { json: [] },
    'PUT /api/v1/workspaces/:ref/icon': () => {
      workspaceState = {
        ...workspaceState,
        icon_type: 'image',
        icon_emoji: null,
        icon_url: '/api/v1/workspaces/ws-general/icon?v=svg1',
      };
      return { json: workspaceState };
    },
    'DELETE /api/v1/workspaces/:ref/icon': () => {
      workspaceState = {
        ...workspaceState,
        icon_type: 'letters',
        icon_emoji: null,
        icon_url: null,
      };
      return { json: workspaceState };
    },
    'GET /api/v1/workspaces/:ref/icon': {
      status: 200,
      contentType: 'image/svg+xml',
      body: Buffer.from(SAMPLE_SVG, 'utf8'),
    },
    'GET /api/v1/projects': () => ({
      json: { items: [projectKanState] },
    }),
    'POST /api/v1/projects': (req) => {
      const body = (req.body ?? {}) as {
        identifier?: string;
        name?: string;
        description_markdown?: string;
        icon_type?: string;
        icon_emoji?: string | null;
      };
      return {
        status: 201,
        json: {
          id: 'proj-pic-1',
          identifier: body.identifier ?? 'PIC',
          name: body.name ?? 'Picture Project',
          description_markdown: body.description_markdown ?? '',
          modules_enabled: true,
          is_project_admin: true,
          capabilities: ['ADMIN', 'EDIT', 'VIEW'],
          icon_type: body.icon_type ?? 'letters',
          icon_emoji: body.icon_emoji ?? null,
          icon_url: null,
        },
      };
    },
    'GET /api/v1/projects/:key': (req) => {
      const key = req.params.key ?? 'KAN';
      if (key === 'KAN') {
        return { json: projectKanState };
      }
      return {
        json: {
          id: 'proj-pic-1',
          identifier: key,
          name: 'Picture Project',
          icon_type: 'image',
          icon_url: `/api/v1/projects/${key}/icon?v=ok`,
          is_project_admin: true,
          capabilities: ['ADMIN', 'EDIT', 'VIEW'],
        },
      };
    },
    'PATCH /api/v1/projects/:key': (req) => {
      const body = (req.body ?? {}) as { icon_type?: string; icon_emoji?: string | null };
      projectKanState = {
        ...projectKanState,
        icon_type: body.icon_type ?? projectKanState.icon_type,
        icon_emoji: body.icon_emoji ?? null,
        icon_url: null,
      };
      return { json: projectKanState };
    },
    'PUT /api/v1/projects/:key/icon': (req) => {
      const key = req.params.key ?? 'PIC';
      if (key === 'PIC' && failFirstProjectIconPut) {
        failFirstProjectIconPut = false;
        return {
          status: 413,
          contentType: 'application/problem+json',
          json: {
            code: 'PAYLOAD_TOO_LARGE',
            title: 'Payload Too Large',
            detail: 'Icon image exceeds maximum 2 MiB limit.',
          },
        };
      }
      return {
        json: {
          id: 'proj-pic-1',
          identifier: key,
          name: 'Picture Project',
          icon_type: 'image',
          icon_emoji: null,
          icon_url: `/api/v1/projects/${key}/icon?v=ok`,
          is_project_admin: true,
          capabilities: ['ADMIN', 'EDIT', 'VIEW'],
        },
      };
    },
    'DELETE /api/v1/projects/:key/icon': () => {
      projectKanState = {
        ...projectKanState,
        icon_type: 'letters',
        icon_emoji: null,
        icon_url: null,
      };
      return { json: projectKanState };
    },
    'GET /api/v1/projects/:key/icon': {
      status: 200,
      contentType: 'image/svg+xml',
      body: Buffer.from(SAMPLE_SVG, 'utf8'),
    },
    'GET /api/v1/projects/:key/issues': { json: issuesKan },
    'GET /api/v1/projects/:key/states': {
      json: [
        { id: 'state-backlog', name: 'Backlog', group: 'backlog', color_hex: '#64748b', sort_order: 1, is_default: true },
      ],
    },
    'GET /api/v1/projects/:key/views': { json: [] },
    'GET /api/v1/projects/:key/cycles': { json: { items: [] } },
    'GET /api/v1/projects/:key/modules': { json: [] },
    'GET /api/v1/projects/:key/priorities': { json: [] },
    'GET /api/v1/projects/:key/labels': { json: [] },
    'GET /api/v1/projects/:key/custom-fields': { json: [] },
    'GET /api/v1/projects/:key/members': { json: [] },
    'GET /api/v1/projects/:key/docs': { json: { items: [] } },
    'GET /api/v1/projects/:key/docs/tree': { json: [] },
    'GET /api/v1/projects/:key/pages': { json: { items: [] } },
    'GET /api/v1/projects/:key/workflows': { json: [] },
    'GET /api/v1/projects/:key/trash': { json: { items: [] } },
    'GET /api/v1/projects/:key/trash-items': { json: { items: [] } },
    'GET /api/v1/projects/:key/assignee-suggestions': { json: [] },
    'GET /api/v1/admin/trash': { json: { items: [] } },
    'GET /api/v1/workspaces/:ref/ai-providers': { json: [] },
    'GET /api/v1/workspaces/:ref/agent-definitions': { json: [] },
    'GET /api/v1/objects/:id/access': { json: loadFixture('access-project-kan') },
    'GET /api/v1/issues': { json: issuesKan },
    'GET /api/v1/search': { json: { items: [] } },
  };
}

test.describe('KAN-567: Modals & Settings EntityIconPicker E2E + Visual Proofs', () => {
  test('captures all 11 visual proofs and verifies network + event contracts', async ({
    page,
  }, testInfo) => {
    if (testInfo.project.name !== 'desktop') {
      test.skip();
    }
    test.setTimeout(90000);
    mkdirSync(SCREENSHOTS_DIR, { recursive: true });

    const unexpectedConsoleErrors: string[] = [];
    const pageErrors: string[] = [];
    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const txt = msg.text();
        if (
          txt.startsWith('The source list for the Content Security Policy directive') ||
          txt.includes('Failed to load resource: the server responded with a status of 413') ||
          txt.includes('Failed to load resource: the server responded with a status of 404') ||
          txt.includes('Failed to load resource: the server responded with a status of 403') ||
          txt.includes('WebSocket connection to') ||
          txt.includes('Error during WebSocket handshake')
        ) {
          return;
        }
        unexpectedConsoleErrors.push(txt);
      }
    });
    page.on('pageerror', (err) => {
      pageErrors.push(err.message);
    });

    const recorder = await mockApi(page, buildBaseHandlers());

    // Persist live custom events across page navigations using sessionStorage
    await page.addInitScript(() => {
      const record = (name: string): void => {
        try {
          const existing = JSON.parse(sessionStorage.getItem('__kan567Events') ?? '[]') as string[];
          existing.push(name);
          sessionStorage.setItem('__kan567Events', JSON.stringify(existing));
        } catch {
          // Ignore
        }
      };
      window.addEventListener('kb:workspace-updated', () => {
        record('kb:workspace-updated');
      });
      window.addEventListener('kb:project-updated', () => {
        record('kb:project-updated');
      });
      window.addEventListener('kb:project-created', () => {
        record('kb:project-created');
      });
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/projects/KAN/issues');
    await page.waitForLoadState('networkidle');

    // 1. Open CreateWorkspaceModal via Sidebar Workspace Switcher -> Empty Letters
    await page.locator('button.kb-workspace-switcher').click();
    await page.locator('button.kb-workspace-dropdown-create-btn').click();
    const wsDialog = page.locator('[aria-labelledby="kb-create-workspace-title"]');
    await expect(wsDialog).toBeVisible();
    await expect(page.locator('[data-testid="entity-icon-picker-preview"]')).toHaveAttribute(
      'data-icon-mode',
      'letters',
    );
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'create-workspace-empty-letters-1440x900.png'),
    });

    // 2. Type "General" -> live GE monogram
    await page.locator('#kb-workspace-name').fill('General');
    await expect(page.locator('[data-testid="entity-icon-picker-preview"]')).toHaveText('GE');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'create-workspace-typed-monogram-after-1440x900.png'),
    });

    // 3. Switch to Emoji + Dark mode
    await page.locator('[data-testid="entity-icon-picker-tab-emoji"]').click();
    await page.locator('[data-testid="entity-icon-picker-emoji-option-rocket"]').click();
    await expect(page.locator('[data-testid="entity-icon-picker-preview"]')).toHaveAttribute(
      'data-icon-mode',
      'emoji',
    );
    await page.evaluate(() => {
      document.documentElement.setAttribute('data-theme', 'dark');
    });
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'create-workspace-emoji-and-dark-1440x900.png'),
    });
    await page.evaluate(() => {
      document.documentElement.removeAttribute('data-theme');
    });
    await page.locator('button[aria-label="Close dialog"]').click();

    // 4 & 5. CreateProjectModal: stage Picture, trigger 413 partial failure, retry without duplicate POST
    await page.evaluate(() => {
      window.dispatchEvent(new CustomEvent('kb:open-create-project'));
    });
    await expect(page.locator('[data-testid="create-project-modal"]')).toBeVisible();
    await page.locator('#create-project-name').fill('Picture Project');
    await page.locator('#create-project-identifier').fill('PIC');
    await page.locator('[data-testid="entity-icon-picker-tab-picture"]').click();

    await page.locator('[data-testid="entity-icon-picker-file-input"]').setInputFiles({
      name: 'pic-badge.svg',
      mimeType: 'image/svg+xml',
      buffer: Buffer.from(SAMPLE_SVG, 'utf8'),
    });
    await expect(page.locator('[data-testid="entity-icon-picker-preview"]')).toHaveAttribute(
      'data-icon-mode',
      'image',
    );
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'create-project-picture-staged-1440x900.png'),
    });

    // Submit -> POST with icon_type: 'letters' (201), PUT fails 413 -> partial failure banner
    await page.locator('[data-testid="create-project-submit"]').click();
    await expect(page.locator('[data-testid="create-project-icon-error"]')).toBeVisible();
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'create-modal-upload-partial-failure-alert-1440x900.png'),
    });

    // Retry Icon Upload -> ONLY PUT /api/v1/projects/PIC/icon runs, zero duplicate POST!
    await page.locator('[data-testid="create-project-retry-icon-btn"]').click();
    await page.waitForURL(/\/projects\/PIC\/issues/);

    const projectPosts = recorder.calls.filter(
      (c) => c.method === 'POST' && c.path === '/api/v1/projects',
    );
    const projectPuts = recorder.calls.filter(
      (c) => c.method === 'PUT' && c.path === '/api/v1/projects/PIC/icon',
    );
    expect(projectPosts.length).toBe(1);
    expect((projectPosts[0]?.body as Record<string, unknown> | undefined)?.icon_type).toBe('letters');
    expect(projectPuts.length).toBe(2);
    expect(projectPuts[0]?.headers['x-csrf-token']).toBe('csrf-token-kan-567');
    expect(projectPuts[1]?.headers['x-csrf-token']).toBe('csrf-token-kan-567');

    // 6 & 7. WorkspaceSettingsPage: before (letters) -> upload picture -> updated live after
    await page.goto('/workspaces/settings');
    await expect(page.locator('[data-testid="workspace-icon-picker"]')).toBeVisible();
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'workspace-settings-icon-before-1440x900.png'),
    });

    await page.locator('[data-testid="workspace-icon-picker-tab-picture"]').click();
    await page.locator('[data-testid="workspace-icon-picker-file-input"]').setInputFiles({
      name: 'ws-badge.svg',
      mimeType: 'image/svg+xml',
      buffer: Buffer.from(SAMPLE_SVG, 'utf8'),
    });
    await expect(page.getByText('Workspace icon uploaded successfully.')).toBeVisible();
    await expect(page.locator('[data-testid="workspace-icon-picker-preview"]')).toHaveAttribute(
      'data-icon-mode',
      'image',
    );
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'workspace-settings-icon-updated-live-after-1440x900.png'),
    });

    // 10 & 11. Tablet (768x1024) & Mobile (390x844) views on WorkspaceSettingsPage
    await page.setViewportSize({ width: 768, height: 1024 });
    const tabletOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    );
    expect(tabletOverflow).toBe(false);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'modals-settings-tablet-768x1024.png'),
    });

    await page.setViewportSize({ width: 390, height: 844 });
    const mobileOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    );
    expect(mobileOverflow).toBe(false);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'modals-settings-mobile-390x844.png'),
    });

    // 9. ProjectSettingsPage: reset existing 'image' back to 'letters' via DELETE .../icon
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/projects/KAN/settings');
    await expect(page.locator('[data-testid="project-icon-picker"]')).toBeVisible();
    await expect(page.locator('[data-testid="project-icon-picker-preview"]')).toHaveAttribute(
      'data-icon-mode',
      'image',
    );
    await page.locator('[data-testid="project-icon-picker-reset-letters-btn"]').click();
    await expect(page.getByText('Project icon reset to letters.')).toBeVisible();
    await expect(page.locator('[data-testid="project-icon-picker-preview"]')).toHaveAttribute(
      'data-icon-mode',
      'letters',
    );
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'project-settings-icon-reset-to-letters-1440x900.png'),
    });

    const eventsCaptured = await page.evaluate(() => {
      try {
        return JSON.parse(sessionStorage.getItem('__kan567Events') ?? '[]') as string[];
      } catch {
        return [];
      }
    });
    expect(eventsCaptured).toContain('kb:workspace-updated');
    expect(eventsCaptured).toContain('kb:project-updated');
    expect(eventsCaptured).toContain('kb:project-created');

    // Verify zero inline style attributes inside our modified components
    const inlineStyleCount = await page.evaluate(() =>
      document.querySelectorAll(
        '.entity-icon-picker[style], .entity-icon-picker [style], .entity-avatar[style], .entity-avatar [style]',
      ).length,
    );
    expect(inlineStyleCount).toBe(0);

    // 8. Non-admin read-only view on WorkspaceSettingsPage
    await page.unroute('**/api/v1/**');
    const nonAdminRecorder = await mockApi(page, buildBaseHandlers({ nonAdminWorkspaceViewer: true }));
    await page.goto('/workspaces/settings');
    await expect(page.locator('[data-testid="access-denied-message"]')).toBeVisible();
    await expect(page.locator('[data-testid="workspace-nonadmin-readonly-card"]')).toBeVisible();
    await expect(page.locator('[data-testid="workspace-icon-picker"]')).toHaveCount(0);
    await expect(page.locator('[data-testid="save-workspace-btn"]')).toHaveCount(0);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'workspace-settings-nonadmin-readonly-1440x900.png'),
    });

    expect(recorder.unmatchedCalls).toEqual([]);
    expect(nonAdminRecorder.unmatchedCalls).toEqual([]);
    expect(unexpectedConsoleErrors).toEqual([]);
    expect(pageErrors).toEqual([]);

    const wsPut = recorder.calls.filter(
      (c) => c.method === 'PUT' && c.path.includes('/api/v1/workspaces/') && c.path.endsWith('/icon'),
    );
    const projDelete = recorder.calls.filter(
      (c) => c.method === 'DELETE' && c.path === '/api/v1/projects/KAN/icon',
    );
    expect(wsPut.length).toBe(1);
    expect(projDelete.length).toBe(1);

    writeFileSync(
      resolve(QA_DIR, 'test-results.json'),
      JSON.stringify(
        {
          ticket: 'KAN-567',
          status: 'PASS',
          verified: {
            post_project_icon_type: (projectPosts[0]?.body as Record<string, unknown> | undefined)?.icon_type,
            post_project_count_across_retry: projectPosts.length,
            put_project_icon_count: projectPuts.length,
            put_project_csrf_header: projectPuts[1]?.headers['x-csrf-token'],
            put_workspace_icon_count: wsPut.length,
            delete_project_icon_count: projDelete.length,
            events_dispatched: eventsCaptured,
            tablet_horizontal_overflow: tabletOverflow,
            mobile_horizontal_overflow: mobileOverflow,
            inline_style_count: inlineStyleCount,
          },
          screenshots: [
            'create-workspace-empty-letters-1440x900.png',
            'create-workspace-typed-monogram-after-1440x900.png',
            'create-workspace-emoji-and-dark-1440x900.png',
            'create-project-picture-staged-1440x900.png',
            'create-modal-upload-partial-failure-alert-1440x900.png',
            'workspace-settings-icon-before-1440x900.png',
            'workspace-settings-icon-updated-live-after-1440x900.png',
            'workspace-settings-nonadmin-readonly-1440x900.png',
            'project-settings-icon-reset-to-letters-1440x900.png',
            'modals-settings-tablet-768x1024.png',
            'modals-settings-mobile-390x844.png',
          ],
        },
        null,
        2,
      ) + '\n',
    );
  });
});
