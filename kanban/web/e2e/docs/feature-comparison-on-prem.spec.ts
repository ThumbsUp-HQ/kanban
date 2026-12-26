/**
 * Playwright visual proof that the offline Docs Center renders the promoted
 * `On-Prem Multi-Container` feature-comparison row as supported across desktop
 * (light and dark), tablet, and mobile viewports.
 *
 * Run: QA_TICKET_ID=KAN-868 pnpm e2e e2e/docs/feature-comparison-on-prem.spec.ts \
 *        --project=desktop --project=tablet-portrait --project=mobile
 */

import type { Page } from '@playwright/test';
import { test, expect } from '../support/test';
import { annotatedScreenshot } from '../support/annotate';
import { mockApi, loadFixture } from '../support/mockApi';

const ROW_SELECTOR = 'tr:has(td:text-is("On-Prem Multi-Container"))';

async function openFeatureComparison(page: Page, theme: 'light' | 'dark'): Promise<void> {
  await mockApi(page, {
    'GET /api/v1/me': loadFixture('me-adam'),
    'GET /api/v1/system/status': loadFixture('system-status-prod'),
  });
  await page.goto('/docs/feature-comparison');
  await page.evaluate((t) => {
    document.documentElement.setAttribute('data-theme', t);
    try {
      localStorage.setItem('kb:theme', t);
    } catch {
      // localStorage may be unavailable in restricted contexts
    }
  }, theme);
  const row = page.locator(ROW_SELECTOR).first();
  await row.scrollIntoViewIfNeeded();
  await expect(row).toBeVisible();
  const cells = row.locator('td');
  await expect(cells.nth(1)).toHaveText('✅');
}

async function computeRowBadgeOffset(
  page: Page,
  projectName: string,
): Promise<{ dx: number; dy: number }> {
  const rowBox = await page.locator(ROW_SELECTOR).first().boundingBox();
  const statusBox = await page.locator(`${ROW_SELECTOR} td:nth-child(2)`).first().boundingBox();
  if (projectName === 'desktop' && rowBox && rowBox.x >= 32) {
    return { dx: -28, dy: Math.max(0, Math.round((rowBox.height - 22) / 2)) };
  }
  if (rowBox && statusBox) {
    // Place badge in the trailing gap before the 👍kanban status cell so it never occludes
    // "On-Prem Multi-Container" text or overflows the mobile/tablet viewport.
    return {
      dx: Math.round(statusBox.x - rowBox.x - 14),
      dy: -11,
    };
  }
  return { dx: -28, dy: 0 };
}

test.describe('Docs Center: On-Prem Multi-Container feature comparison row', () => {
  test('light theme shows the supported status for the 👍kanban column', async ({ page }, testInfo) => {
    await openFeatureComparison(page, 'light');
    const badgeOffset = await computeRowBadgeOffset(page, testInfo.project.name);
    await annotatedScreenshot(page, testInfo, {
      name: '01-feature-comparison-on-prem-light',
      annotations: [
        {
          selector: ROW_SELECTOR,
          label: 'On-Prem Multi-Container | ✅',
          note: 'Promoted from unsupported to supported',
          badgeOffset,
        },
      ],
    });
  });

  test('dark theme shows the supported status for the 👍kanban column', async ({ page }, testInfo) => {
    await openFeatureComparison(page, 'dark');
    const badgeOffset = await computeRowBadgeOffset(page, testInfo.project.name);
    await annotatedScreenshot(page, testInfo, {
      name: '02-feature-comparison-on-prem-dark',
      annotations: [
        {
          selector: ROW_SELECTOR,
          label: 'On-Prem Multi-Container | ✅',
          note: 'Dark theme',
          badgeOffset,
        },
      ],
    });
  });
});
