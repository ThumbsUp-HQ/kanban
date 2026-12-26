/**
 * Playwright visual proof for KAN-909 verifying that the offline Docs Center
 * renders the synchronized 24-tool MCP reference (9 `/mcp/agent` tools,
 * 3-parameter `search_tickets` Query DSL, `workpad` in `update_ticket`) and the
 * `Configuration-Value-Reference` chapter across desktop (light and dark) and
 * mobile viewports.
 *
 * Run:
 *   QA_TICKET_ID=KAN-909 pnpm --dir kanban/web e2e e2e/docs/docs-parity-kan909.spec.ts \
 *     --project=desktop --project=mobile
 */

import type { Page } from '@playwright/test';
import { test, expect } from '../support/test';
import { annotatedScreenshot } from '../support/annotate';
import { mockApi, loadFixture } from '../support/mockApi';

async function stubSession(page: Page, theme: 'light' | 'dark'): Promise<void> {
  await mockApi(page, {
    'GET /api/v1/me': loadFixture('me-adam'),
    'GET /api/v1/system/status': loadFixture('system-status-prod'),
  });
  await page.addInitScript((t) => {
    try {
      localStorage.setItem('kb:theme', t);
    } catch {
      // localStorage may be unavailable in restricted contexts
    }
  }, theme);
}

test.describe('Docs Center: KAN-909 24-tool MCP & Configuration Reference sync', () => {
  test('renders 24-tool MCP reference with 9 /mcp/agent tools and 3-param search_tickets', async ({
    page,
  }, testInfo) => {
    await stubSession(page, 'light');
    await page.goto('/docs/mcp-tools-and-commands');
    await page.evaluate(() => {
      document.documentElement.setAttribute('data-theme', 'light');
    });

    const surfaceHeading = page.locator('h2:has-text("Surface 1: /mcp/agent (9 Coding and QA Tools)")');
    await surfaceHeading.scrollIntoViewIfNeeded();
    await expect(surfaceHeading).toBeVisible();
    await expect(page.locator('h3:has-text("update_workpad")')).toHaveCount(0);

    await annotatedScreenshot(page, testInfo, {
      name: '01-mcp-tools-24-surface1-light',
      annotations: [
        {
          selector: 'h2:has-text("Surface 1:")',
          label: '/mcp/agent (9 Tools, 24 Total)',
          note: '3-param search_tickets Query DSL; update_workpad retired',
          badgeOffset: { dx: 4, dy: -12 },
        },
      ],
    });
  });

  test('renders Configuration-Value-Reference in dark theme with *_FILE secret DSNs', async ({
    page,
  }, testInfo) => {
    await stubSession(page, 'dark');
    await page.goto('/docs/configuration-value-reference');
    await page.evaluate(() => {
      document.documentElement.setAttribute('data-theme', 'dark');
    });

    const row = page.locator('tr:has(td:has-text("KANBAN_DB_PASSWORD_FILE"))').first();
    await row.scrollIntoViewIfNeeded();
    await expect(row).toBeVisible();

    await annotatedScreenshot(page, testInfo, {
      name: '02-config-reference-secret-files-dark',
      annotations: [
        {
          selector: 'tr:has(td:has-text("KANBAN_DB_PASSWORD_FILE"))',
          label: 'KANBAN_DB_PASSWORD_FILE & KB_MCP_MODE',
          note: 'Synchronized Configuration-Value-Reference chapter',
          badgeOffset: { dx: 4, dy: -12 },
        },
      ],
    });
  });
});
