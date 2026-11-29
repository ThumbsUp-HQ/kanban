/**
 * Playwright E2E & Visual Proof Suite for Unified Form Tab Order & Help Hints (KAN-560).
 * Verifies real Chromium Tab / Shift+Tab progression in CreateProjectModal:
 *   #create-project-name -> #create-project-identifier -> #create-project-description ->
 *   #create-project-modules -> #create-project-skip-loaded-seq -> Create Project ->
 *   Cancel -> Close create project modal -> #create-project-name
 * Also verifies F1 / Alt+/ FieldHelpHint toggle and layered Escape focus restoration.
 */

import { copyFileSync, mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { test, expect } from './support/test';
import { annotatedScreenshot } from './support/annotate';
import { mockApi, loadFixture, type MockHandlers } from './support/mockApi';

function getBaseHandlers(): MockHandlers {
  const projectKan = loadFixture('project-kan');
  const meAdam = loadFixture('me-adam');
  return {
    'GET /api/v1/system/status': { json: loadFixture('system-status-standalone') },
    'GET /api/v1/setup/status': { json: { initialized: true, is_initialized: true, requires_setup: false } },
    'GET /api/v1/users/me': { json: meAdam },
    'GET /api/v1/auth/me': { json: meAdam },
    'GET /api/v1/me': { json: meAdam },
    'GET /api/v1/auth/session': {
      json: {
        authenticated: true,
        aal_level: 2,
        user: meAdam,
        csrf_token: 'csrf-token-kan560',
      },
    },
    'GET /api/v1/workspaces': {
      json: {
        items: [{ id: 'ws-default', slug: 'kanban', name: '👍kanban Workspace', is_current: true }],
        active_workspace_id: 'ws-default',
      },
    },
    'GET /api/v1/notifications': { json: { items: [], unread_count: 0 } },
    'GET /api/v1/admin/workspace-settings': {
      json: { default_skip_loaded_sequence_numbers: false },
    },
    'GET /api/v1/projects': { json: [projectKan] },
    'GET /api/v1/projects/:key': { json: projectKan },
    'GET /api/v1/projects/:key/issues': { json: loadFixture('issues-kan') },
    'GET /api/v1/projects/:key/states': {
      json: {
        items: [
          { id: 'state-backlog', name: 'Backlog', group: 'backlog', sort_order: 10 },
          { id: 'state-todo', name: 'Todo', group: 'unstarted', sort_order: 20 },
          { id: 'state-in-progress', name: 'In Progress', group: 'started', sort_order: 30 },
          { id: 'state-done', name: 'Done', group: 'completed', sort_order: 40 },
        ],
      },
    },
    'GET /api/v1/projects/:key/views': { json: [] },
    'GET /api/v1/projects/:key/cycles': { json: { items: [] } },
    'GET /api/v1/projects/:key/modules': { json: { items: [] } },
    'GET /api/v1/projects/:key/priorities': { json: { items: [] } },
    'GET /api/v1/projects/:key/labels': { json: { items: [] } },
    'GET /api/v1/projects/:key/custom-fields': { json: [] },
    'GET /api/v1/projects/:key/members': { json: { items: [] } },
    'GET /api/v1/projects/:key/assignee-suggestions': { json: [] },
    'GET /api/v1/objects/:id/access': { json: loadFixture('access-project-kan') },
    'GET /api/v1/issues': { json: loadFixture('issues-kan') },
    'GET /api/v1/search': { json: { items: [] } },
  };
}

function saveExactQaScreenshot(srcPath: string, filename: string): void {
  const repoRoot = resolve(import.meta.dirname, '../../..');
  const destPath = resolve(repoRoot, 'docs/qa/KAN-560/screenshots', filename);
  mkdirSync(dirname(destPath), { recursive: true });
  copyFileSync(srcPath, destPath);
}

test.describe('KAN-560 Unified Modal Tab Order & On-Demand FieldHelpHint', () => {
  test.beforeEach(async ({ page }) => {
    await mockApi(page, getBaseHandlers());
  });

  test('01: CreateProjectModal cycles Tab Input 1 -> ... -> Submit -> Cancel -> Header Close -> Input 1', async ({
    page,
  }, testInfo) => {
    await page.goto('/projects/KAN/issues');
    await page.waitForLoadState('networkidle');

    await page.evaluate(() => {
      window.dispatchEvent(new CustomEvent('kb:open-create-project'));
    });

    const modal = page.locator('[data-testid="create-project-modal"]');
    await expect(modal).toBeVisible();

    // Initial autofocus lands on #create-project-name (skipping header close X)
    const activeId0 = await page.evaluate(() => document.activeElement?.id ?? '');
    expect(activeId0).toBe('create-project-name');

    // Tab 1 -> #create-project-identifier (skips any (?) trigger)
    await page.keyboard.press('Tab');
    expect(await page.evaluate(() => document.activeElement?.id ?? '')).toBe(
      'create-project-identifier',
    );

    // Tab 2 -> #create-project-description
    await page.keyboard.press('Tab');
    expect(await page.evaluate(() => document.activeElement?.id ?? '')).toBe(
      'create-project-description',
    );

    // Tab 3 -> #create-project-modules
    await page.keyboard.press('Tab');
    expect(await page.evaluate(() => document.activeElement?.id ?? '')).toBe(
      'create-project-modules',
    );

    // Tab 4 -> #create-project-skip-loaded-seq (skips inline FieldHelpHint ?)
    await page.keyboard.press('Tab');
    expect(await page.evaluate(() => document.activeElement?.id ?? '')).toBe(
      'create-project-skip-loaded-seq',
    );

    // Tab 5 -> Primary Submit (Create Project)
    await page.keyboard.press('Tab');
    const submitActive = await page.evaluate(() => ({
      testId: document.activeElement?.getAttribute('data-testid') ?? '',
      text: document.activeElement?.textContent.trim() ?? '',
    }));
    expect(submitActive.testId).toBe('create-project-submit');
    expect(submitActive.text).toBe('Create Project');

    const lightTabShot = await annotatedScreenshot(page, testInfo, {
      name: '01-tab-progression-light',
      annotations: [
        {
          selector: '[data-testid="create-project-submit"]',
          label: 'Primary Submit focused before Cancel',
          note: 'Tab skips (?) triggers and lands on Create Project first',
        },
        {
          selector: 'button[aria-label="Close create project modal"]',
          label: 'Header X reachable after Cancel',
          note: 'Tab wraps Cancel -> Close X -> #create-project-name',
        },
      ],
    });

    if (testInfo.project.name === 'desktop') {
      saveExactQaScreenshot(lightTabShot, 'desktop-tab-progression-light-1440x900.png');
    } else if (testInfo.project.name === 'tablet-portrait') {
      saveExactQaScreenshot(lightTabShot, 'tablet-768x1024.png');
    } else if (testInfo.project.name === 'mobile') {
      saveExactQaScreenshot(lightTabShot, 'mobile-390x844.png');
    }

    if (testInfo.project.name === 'desktop') {
      await page.evaluate(() => {
        document.documentElement.setAttribute('data-theme', 'dark');
      });
      const darkTabShot = await annotatedScreenshot(page, testInfo, {
        name: '02-tab-progression-dark',
        annotations: [
          {
            selector: '[data-testid="create-project-submit"]',
            label: 'Dark theme Primary Submit focus',
            note: 'Footer order: Primary Submit -> Cancel',
          },
          {
            selector: '#create-project-name',
            label: 'Initial primary input target',
            note: 'Zero Tab trap across form controls',
          },
        ],
      });
      saveExactQaScreenshot(darkTabShot, 'desktop-tab-progression-dark-1440x900.png');
      await page.evaluate(() => {
        document.documentElement.removeAttribute('data-theme');
      });
    }

    // Tab 6 -> Cancel
    await page.keyboard.press('Tab');
    expect(await page.evaluate(() => document.activeElement?.textContent.trim() ?? '')).toBe(
      'Cancel',
    );

    // Tab 7 -> Header close button (Close create project modal)
    await page.keyboard.press('Tab');
    expect(
      await page.evaluate(() => document.activeElement?.getAttribute('aria-label') ?? ''),
    ).toBe('Close create project modal');

    // Tab 8 -> Active roving EntityIconPicker tab (entity-icon-picker-tab-letters)
    await page.keyboard.press('Tab');
    expect(
      await page.evaluate(() => document.activeElement?.getAttribute('data-testid') ?? ''),
    ).toBe('entity-icon-picker-tab-letters');

    // Tab 9 -> Wraps cleanly back to #create-project-name
    await page.keyboard.press('Tab');
    expect(await page.evaluate(() => document.activeElement?.id ?? '')).toBe('create-project-name');

    // Shift+Tab from Input 1 wraps back through EntityIconPicker tab to Header Close button
    await page.keyboard.press('Shift+Tab');
    expect(
      await page.evaluate(() => document.activeElement?.getAttribute('data-testid') ?? ''),
    ).toBe('entity-icon-picker-tab-letters');
    await page.keyboard.press('Shift+Tab');
    expect(
      await page.evaluate(() => document.activeElement?.getAttribute('aria-label') ?? ''),
    ).toBe('Close create project modal');
  });

  test('02: F1 / Alt+/ toggles FieldHelpHint and layered Escape restores focus to associated input', async ({
    page,
  }, testInfo) => {
    await page.goto('/projects/KAN/issues');
    await page.waitForLoadState('networkidle');

    await page.evaluate(() => {
      window.dispatchEvent(new CustomEvent('kb:open-create-project'));
    });

    const modal = page.locator('[data-testid="create-project-modal"]');
    const idInput = page.locator('#create-project-identifier');
    const keyHelpPopover = page.locator('[data-testid="create-project-key-help-popover"]');
    await expect(modal).toBeVisible();

    await page.keyboard.press('Tab');
    expect(await page.evaluate(() => document.activeElement?.id ?? '')).toBe(
      'create-project-identifier',
    );

    const describedBy = await idInput.getAttribute('aria-describedby');
    expect(describedBy ?? '').toContain('kb-field-help-sr-');

    // F1 opens the linked Project Key FieldHelpHint popover on demand
    await page.keyboard.press('F1');
    await expect(keyHelpPopover).toBeVisible();
    await expect(keyHelpPopover).toHaveAttribute('role', 'region');

    if (testInfo.project.name === 'desktop') {
      const f1Shot = await annotatedScreenshot(page, testInfo, {
        name: '03-f1-help-open-light',
        annotations: [
          {
            selector: '#create-project-identifier',
            label: 'F1 pressed on Project Key input',
            note: 'Triggering F1 / Alt+/ opens field hint on demand',
          },
          {
            selector: '[data-testid="create-project-key-help-popover"]',
            label: 'Non-modal region FieldHelpHint',
            note: 'Escape closes hint first and keeps focus in input',
          },
        ],
      });
      saveExactQaScreenshot(f1Shot, 'desktop-f1-help-open-light-1440x900.png');
    }

    // Layered Escape closes popover while keeping modal open and focus on #create-project-identifier
    await page.keyboard.press('Escape');
    await expect(keyHelpPopover).toHaveCount(0);
    await expect(modal).toBeVisible();
    expect(await page.evaluate(() => document.activeElement?.id ?? '')).toBe(
      'create-project-identifier',
    );

    // Alt+/ toggles popover open as well
    await page.keyboard.press('Alt+Slash');
    await expect(keyHelpPopover).toBeVisible();

    // Escape closes popover first, then second Escape closes modal
    await page.keyboard.press('Escape');
    await expect(keyHelpPopover).toHaveCount(0);
    await expect(modal).toBeVisible();

    await page.keyboard.press('Escape');
    await expect(modal).toHaveCount(0);
  });
});
