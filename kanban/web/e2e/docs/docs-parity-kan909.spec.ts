/**
 * Playwright visual proof for KAN-909 verifying that the offline Docs Center
 * renders the synchronized 24-tool MCP reference (9 `/mcp/agent` tools,
 * 3-parameter `search_tickets` Query DSL, `workpad` in `update_ticket`, Mermaid
 * SVG rendered cleanly) and the `Configuration-Value-Reference` chapter across
 * desktop (1440x900), tablet-portrait (768x1024), and mobile (390x844) in light
 * and dark themes.
 *
 * Run:
 *   QA_TICKET_ID=KAN-909 pnpm --dir kanban/web e2e e2e/docs/docs-parity-kan909.spec.ts \
 *     --project=desktop --project=tablet-portrait --project=mobile
 */

import type { Page } from '@playwright/test';
import { test, expect } from '../support/test';
import { annotatedScreenshot } from '../support/annotate';
import { mockApi, loadFixture } from '../support/mockApi';

const SURFACE_1_SELECTOR = 'h2:has-text("Surface 1: /mcp/agent (9 Coding and QA Tools)")';
const CONFIG_ROW_SELECTOR = 'tr:has(td:has-text("KANBAN_DB_PASSWORD_FILE"))';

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

async function scrollWithHeaderClearance(page: Page, selector: string): Promise<void> {
  await page.locator(selector).first().evaluate((el) => {
    const header = document.querySelector('header, .kb-topbar, .kb-docs-topbar');
    const headerBottom = header ? header.getBoundingClientRect().bottom : 64;
    const clearance = Math.max(headerBottom, 64) + 28;
    const rect = el.getBoundingClientRect();
    const targetTop = Math.max(0, window.scrollY + rect.top - clearance);
    window.scrollTo({ top: targetTop, behavior: 'instant' });
    const scroller = el.closest('.kb-docs-content, .kb-docs-main, main');
    if (scroller && scroller.scrollHeight > scroller.clientHeight + 2) {
      const sRect = scroller.getBoundingClientRect();
      scroller.scrollTop = Math.max(0, scroller.scrollTop + (rect.top - sRect.top) - clearance);
    }
  });
}

async function waitForMermaidReady(page: Page): Promise<void> {
  await expect(page.getByText('Rendering Mermaid diagram...')).toHaveCount(0, { timeout: 10000 });
  const surfaceHeading = page.locator(SURFACE_1_SELECTOR).first();
  await expect(surfaceHeading).toBeVisible();
  const mermaidBlocks = page.locator('.kb-mermaid-container, .mermaid');
  if ((await mermaidBlocks.count()) > 0) {
    const firstMermaid = mermaidBlocks.first();
    await firstMermaid.scrollIntoViewIfNeeded();
    await page
      .locator('.kb-mermaid-container svg, .mermaid svg, img[alt="Mermaid diagram"]')
      .first()
      .waitFor({ state: 'visible', timeout: 10000 });
  }
}

test.describe('Docs Center: KAN-909 24-tool MCP & Configuration Reference sync', () => {
  test('renders 24-tool MCP reference with Mermaid SVG in light and dark themes', async ({
    page,
  }, testInfo) => {
    await stubSession(page, 'light');
    await page.goto('/docs/mcp-tools-and-commands');
    await page.evaluate(() => {
      document.documentElement.setAttribute('data-theme', 'light');
    });

    await waitForMermaidReady(page);
    const surfaceHeading = page.locator(SURFACE_1_SELECTOR).first();
    await expect(surfaceHeading).toBeVisible();
    await expect(page.locator('h3:has-text("update_workpad")')).toHaveCount(0);
    await scrollWithHeaderClearance(page, SURFACE_1_SELECTOR);

    await annotatedScreenshot(page, testInfo, {
      name: '01-mcp-tools-24-surface1-light',
      annotations: [
        {
          selector: SURFACE_1_SELECTOR,
          label: '/mcp/agent (9 Tools, 24 Total)',
          note: '3-param search_tickets Query DSL; update_workpad retired',
          badgeOffset: { dx: 4, dy: -24 },
        },
      ],
    });

    await page.evaluate(() => {
      document.documentElement.setAttribute('data-theme', 'dark');
    });
    await scrollWithHeaderClearance(page, SURFACE_1_SELECTOR);
    await annotatedScreenshot(page, testInfo, {
      name: '02-mcp-tools-24-surface1-dark',
      annotations: [
        {
          selector: SURFACE_1_SELECTOR,
          label: '/mcp/agent (9 Tools, 24 Total, Dark)',
          note: 'Surface 1 /mcp/agent (9 tools); zero update_workpad heading',
          badgeOffset: { dx: 4, dy: -24 },
        },
      ],
    });
  });

  test('renders Configuration-Value-Reference with *_FILE DSNs in light and dark themes', async ({
    page,
  }, testInfo) => {
    await stubSession(page, 'light');
    await page.goto('/docs/configuration-value-reference');
    await page.evaluate(() => {
      document.documentElement.setAttribute('data-theme', 'light');
    });

    const row = page.locator(CONFIG_ROW_SELECTOR).first();
    await expect(row).toBeVisible();
    await scrollWithHeaderClearance(page, CONFIG_ROW_SELECTOR);

    if (testInfo.project.name === 'desktop') {
      const cfgContainer = page.locator('.kb-doc-table-container').filter({
        has: page.locator(CONFIG_ROW_SELECTOR),
      }).first();
      const fitsDesktop = await cfgContainer.evaluate(
        (el) => el.scrollWidth <= el.clientWidth + 1,
      );
      expect(fitsDesktop).toBe(true);
    }

    await annotatedScreenshot(page, testInfo, {
      name: '03-config-reference-secret-files-light',
      annotations: [
        {
          selector: CONFIG_ROW_SELECTOR,
          label: 'KANBAN_DB_PASSWORD_FILE (*_FILE DSN)',
          note: 'Synchronized Configuration-Value-Reference chapter',
          badgeOffset: { dx: 4, dy: -26 },
        },
      ],
    });

    await page.evaluate(() => {
      document.documentElement.setAttribute('data-theme', 'dark');
    });
    await scrollWithHeaderClearance(page, CONFIG_ROW_SELECTOR);

    await annotatedScreenshot(page, testInfo, {
      name: '04-config-reference-secret-files-dark',
      annotations: [
        {
          selector: CONFIG_ROW_SELECTOR,
          label: 'KANBAN_DB_PASSWORD_FILE (Dark)',
          note: '*_FILE secret DSNs & internal_hmac env docs',
          badgeOffset: { dx: 4, dy: -24 },
        },
      ],
    });

    if (testInfo.project.name === 'mobile') {
      const tableWrap = page.locator('.kb-doc-table-container').filter({
        has: page.locator(CONFIG_ROW_SELECTOR),
      }).first();
      await tableWrap.evaluate((el) => {
        const col3 = el.querySelector('th:nth-child(3), td:nth-child(3)');
        if (col3) {
          el.scrollLeft = Math.max(0, (col3 as HTMLElement).offsetLeft - 8);
        } else {
          el.scrollLeft = Math.round(el.scrollWidth * 0.5);
        }
      });
      await annotatedScreenshot(page, testInfo, {
        name: '05-config-reference-col-3-default-dark',
        annotations: [
          {
            selector: `${CONFIG_ROW_SELECTOR} td:nth-child(3)`,
            label: 'Col 3: Default (*_FILE paths)',
            note: 'Horizontally scrolled mobile view',
            badgeOffset: { dx: 4, dy: -26 },
          },
        ],
      });

      await tableWrap.evaluate((el) => {
        const col4 = el.querySelector('th:nth-child(4), td:nth-child(4)');
        if (col4) {
          el.scrollLeft = Math.max(0, (col4 as HTMLElement).offsetLeft - 8);
        } else {
          el.scrollLeft = el.scrollWidth;
        }
      });
      await annotatedScreenshot(page, testInfo, {
        name: '06-config-reference-col-4-desc-dark',
        annotations: [
          {
            selector: `${CONFIG_ROW_SELECTOR} td:nth-child(4)`,
            label: 'Col 4: Description',
            note: 'Horizontally scrolled mobile view',
            badgeOffset: { dx: 4, dy: -26 },
          },
        ],
      });
    }
  });
});
