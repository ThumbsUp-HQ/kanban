/**
 * Playwright visual proof for KAN-886 verifying that the offline Docs Center
 * renders Section 6 ("When 👍kanban Is Not the Right Fit") with all 7 Non-Goal
 * rows, symmetric `❌` on `👍kanban` and `OpenAI Symphony` (`⚠️` on `Vibe Kanban`)
 * for `Telemetry & Usage Data Collection`, Routing Row #7, the FAQ Competitor
 * Telemetry bullet, and horizontal mobile scrolling for columns 4-9 across
 * desktop (light and dark), tablet-portrait (768x1024), and mobile (390x844).
 *
 * Run:
 *   QA_TICKET_ID=KAN-886 pnpm --dir kanban/web e2e e2e/docs/feature-comparison-telemetry.spec.ts \
 *     --project=desktop --project=tablet-portrait --project=mobile
 */

import type { Page } from '@playwright/test';
import { test, expect } from '../support/test';
import { annotatedScreenshot } from '../support/annotate';
import { mockApi, loadFixture } from '../support/mockApi';

const TELEMETRY_ROW_SELECTOR = 'tr:has(td:text-is("Telemetry & Usage Data Collection"))';
const ROUTING_ROW_SELECTOR = 'tr:has(td:has-text("7. Telemetry & Usage Data Collection"))';
const FAQ_BULLET_SELECTOR = 'li:has(strong:has-text("Competitor Telemetry & Analytics Nuances"))';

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

  const row = page.locator(TELEMETRY_ROW_SELECTOR).first();
  await row.scrollIntoViewIfNeeded();
  await expect(row).toBeVisible();

  const cells = row.locator('td');
  await expect(cells).toHaveCount(9);
  await expect(cells.nth(1)).toHaveText('❌'); // 👍kanban
  await expect(cells.nth(5)).toHaveText('⚠️'); // Vibe Kanban
  await expect(cells.nth(6)).toHaveText('❌'); // OpenAI Symphony (symmetric)
}

test.describe('Docs Center: Section 6 Telemetry & Usage Data Collection non-goal parity', () => {
  test('light theme renders Section 6 row 7, routing row 7, and FAQ telemetry bullet', async ({
    page,
  }, testInfo) => {
    await openFeatureComparison(page, 'light');

    const sec6Table = page.locator('.kb-doc-table-container').filter({
      has: page.locator(TELEMETRY_ROW_SELECTOR),
    });
    await sec6Table.first().scrollIntoViewIfNeeded();
    await expect(sec6Table.first().locator('tbody tr')).toHaveCount(7);

    await annotatedScreenshot(page, testInfo, {
      name: '01-sec6-telemetry-non-goals-light',
      annotations: [
        {
          selector: TELEMETRY_ROW_SELECTOR,
          label: 'Row 7: Telemetry & Usage Data Collection',
          note: 'Symmetric ❌ for 👍kanban and OpenAI Symphony',
          badgeOffset: { dx: 4, dy: -12 },
        },
      ],
    });

    if (testInfo.project.name === 'mobile') {
      await sec6Table.first().evaluate((el) => {
        el.scrollLeft = el.scrollWidth;
      });
      await annotatedScreenshot(page, testInfo, {
        name: '02-sec6-telemetry-cols-4-9-light',
        annotations: [
          {
            selector: `${TELEMETRY_ROW_SELECTOR} td:nth-child(7)`,
            label: 'Cols 4-9 Horizontal Scroll',
            note: 'OpenAI Symphony ❌ & Vibe Kanban ⚠️ visible',
            badgeOffset: { dx: -16, dy: -12 },
          },
        ],
      });
    }

    const routingRow = page.locator(ROUTING_ROW_SELECTOR).first();
    await routingRow.scrollIntoViewIfNeeded();
    await expect(routingRow).toBeVisible();
    await annotatedScreenshot(page, testInfo, {
      name: '03-sec6-routing-row-7-light',
      annotations: [
        {
          selector: ROUTING_ROW_SELECTOR,
          label: 'Routing Row #7 (Companion)',
          note: 'OpenTelemetry, Prometheus/Grafana, Umami, Plausible',
          badgeOffset: { dx: 4, dy: -12 },
        },
      ],
    });

    const faqBullet = page.locator(FAQ_BULLET_SELECTOR).first();
    await faqBullet.scrollIntoViewIfNeeded();
    await expect(faqBullet).toBeVisible();
    await annotatedScreenshot(page, testInfo, {
      name: '04-faq-telemetry-nuances-light',
      annotations: [
        {
          selector: FAQ_BULLET_SELECTOR,
          label: 'FAQ Competitor Telemetry Bullet',
          note: 'Verified 2026-12-26 symmetric rubric',
          badgeOffset: { dx: 4, dy: -12 },
        },
      ],
    });
  });

  test('dark theme renders Section 6 row 7 and routing row 7 cleanly', async ({
    page,
  }, testInfo) => {
    await openFeatureComparison(page, 'dark');
    const routingRow = page.locator(ROUTING_ROW_SELECTOR).first();
    await routingRow.scrollIntoViewIfNeeded();
    await expect(routingRow).toBeVisible();

    const row = page.locator(TELEMETRY_ROW_SELECTOR).first();
    await row.scrollIntoViewIfNeeded();
    await annotatedScreenshot(page, testInfo, {
      name: '05-sec6-telemetry-non-goals-dark',
      annotations: [
        {
          selector: TELEMETRY_ROW_SELECTOR,
          label: 'Row 7: Telemetry & Usage Data Collection (Dark)',
          note: 'Symmetric ❌ for 👍kanban and OpenAI Symphony',
          badgeOffset: { dx: 4, dy: -12 },
        },
      ],
    });
  });
});
