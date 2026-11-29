/**
 * Playwright E2E & Visual Proof Suite for Press-and-Release Backdrop & Outside Dismissal (KAN-559).
 * Verifies real Chromium mouse drag-and-release across CreateProjectModal & CommandPalette:
 * - Press inside input + drag out + release on scrim retains modal and highlighted text.
 * - Clean press + release on scrim immediately after a rejected drag dismisses cleanly.
 * Captures annotated desktop (light & dark), tablet (768x1024), and mobile (390x844) screenshots.
 */

import { copyFileSync, mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { test, expect } from '../support/test';
import { annotatedScreenshot } from '../support/annotate';
import { mockApi, loadFixture, type MockHandlers } from '../support/mockApi';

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
        csrf_token: 'csrf-token-kan559',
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
  const repoRoot = resolve(import.meta.dirname, '../../../..');
  const destPath = resolve(repoRoot, 'docs/qa/KAN-559/screenshots', filename);
  mkdirSync(dirname(destPath), { recursive: true });
  copyFileSync(srcPath, destPath);
}

test.describe('KAN-559 Press-and-Release Backdrop Dismissal', () => {
  test.beforeEach(async ({ page }) => {
    await mockApi(page, getBaseHandlers());
  });

  test('01: sloppy highlight drag onto scrim retains CreateProjectModal (light + dark) and clean outside click dismisses', async ({
    page,
  }, testInfo) => {
    await page.goto('/projects/KAN/issues');
    await page.waitForLoadState('networkidle');

    // Open CreateProjectModal
    await page.evaluate(() => {
      window.dispatchEvent(new CustomEvent('kb:open-create-project'));
    });

    const modal = page.locator('[data-testid="create-project-modal"]');
    const scrim = page.locator('[data-testid="create-project-scrim"]');
    const nameInput = page.locator('#create-project-name');
    await expect(modal).toBeVisible();

    const draftText = 'Sloppy Highlight Security Project';
    await nameInput.fill(draftText);

    // Compute coordinates inside input and outside on scrim
    const inputBox = await nameInput.boundingBox();
    const scrimBox = await scrim.boundingBox();
    expect(inputBox).not.toBeNull();
    expect(scrimBox).not.toBeNull();
    if (!inputBox || !scrimBox) return;

    // Real Chromium press inside input -> drag across text -> release on scrim
    const startX = inputBox.x + Math.min(inputBox.width - 12, 220);
    const startY = inputBox.y + inputBox.height / 2;
    const endX = scrimBox.x + 8;
    const endY = scrimBox.y + 8;

    await page.mouse.move(startX, startY);
    await page.mouse.down();
    await page.mouse.move(inputBox.x + 8, startY, { steps: 6 });
    await page.mouse.move(endX, endY, { steps: 6 });
    await page.mouse.up();

    // Modal must stay open with draft text preserved and highlighted
    await expect(modal).toBeVisible();
    await expect(nameInput).toHaveValue(draftText);
    const sel = await nameInput.evaluate((el) => {
      const inp = el as HTMLInputElement;
      return { start: inp.selectionStart ?? 0, end: inp.selectionEnd ?? 0 };
    });
    expect(sel.end).toBeGreaterThan(sel.start);

    const lightRetained = await annotatedScreenshot(page, testInfo, {
      name: '01-sloppy-drag-retained-light',
      annotations: [
        {
          selector: '[data-testid="create-project-modal"]',
          label: 'CreateProjectModal retained',
          note: 'Open after drag-release onto scrim',
        },
        {
          selector: '#create-project-name',
          label: 'Highlighted draft preserved',
          note: 'Text selection intact across drag',
        },
      ],
    });

    if (testInfo.project.name === 'desktop') {
      saveExactQaScreenshot(lightRetained, 'desktop-sloppy-drag-retained-light-1440x900.png');
    } else if (testInfo.project.name === 'tablet-portrait') {
      saveExactQaScreenshot(lightRetained, 'tablet-768x1024.png');
    } else if (testInfo.project.name === 'mobile') {
      saveExactQaScreenshot(lightRetained, 'mobile-390x844.png');
    }

    // Dark theme proof on desktop
    if (testInfo.project.name === 'desktop') {
      await page.evaluate(() => {
        document.documentElement.setAttribute('data-theme', 'dark');
      });
      await expect(modal).toBeVisible();
      const darkRetained = await annotatedScreenshot(page, testInfo, {
        name: '02-sloppy-drag-retained-dark',
        annotations: [
          {
            selector: '[data-testid="create-project-modal"]',
            label: 'Dark theme retained',
            note: 'Modal stays open after sloppy drag',
          },
          {
            selector: '#create-project-name',
            label: 'Draft text preserved',
            note: 'Value and selection intact',
          },
        ],
      });
      saveExactQaScreenshot(darkRetained, 'desktop-sloppy-drag-retained-dark-1440x900.png');

      await page.evaluate(() => {
        document.documentElement.removeAttribute('data-theme');
      });
    }

    // Clean outside press+release on scrim immediately after rejected drag must dismiss
    await page.mouse.click(endX, endY);
    await expect(modal).toHaveCount(0);

    if (testInfo.project.name === 'desktop') {
      const dismissed = await annotatedScreenshot(page, testInfo, {
        name: '03-clean-outside-dismissed-light',
        annotations: [
          {
            selector: '.kb-topbar',
            label: 'Modal cleanly dismissed',
            note: 'Outside press+release closed modal',
          },
        ],
      });
      saveExactQaScreenshot(dismissed, 'desktop-clean-outside-dismissed-light-1440x900.png');
    }
  });

  test('02: CommandPalette retains on sloppy drag from search input to scrim and closes on clean scrim click', async ({
    page,
  }) => {
    await page.goto('/projects/KAN/issues');
    await page.waitForLoadState('networkidle');

    // Open CommandPalette via topbar search trigger
    await page.locator('.kb-search-trigger').click();
    const palette = page.locator('[data-testid="command-palette-modal"]');
    const scrim = page.locator('.kb-palette-scrim');
    const searchInput = palette.locator('input');
    await expect(palette).toBeVisible();

    await searchInput.fill('KAN-1');
    const inputBox = await searchInput.boundingBox();
    const scrimBox = await scrim.boundingBox();
    expect(inputBox).not.toBeNull();
    expect(scrimBox).not.toBeNull();
    if (!inputBox || !scrimBox) return;

    await page.mouse.move(inputBox.x + 80, inputBox.y + inputBox.height / 2);
    await page.mouse.down();
    await page.mouse.move(scrimBox.x + 8, scrimBox.y + 8, { steps: 6 });
    await page.mouse.up();

    await expect(palette).toBeVisible();
    await expect(searchInput).toHaveValue('KAN-1');

    // Clean outside press+release closes palette
    await page.mouse.click(scrimBox.x + 8, scrimBox.y + 8);
    await expect(palette).toHaveCount(0);
  });
});
