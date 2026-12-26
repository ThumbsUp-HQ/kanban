/**
 * Playwright visual proof for KAN-886 verifying that the offline Docs Center
 * renders Section 6 ("When 👍kanban Is Not the Right Fit") with all 7 Non-Goal
 * rows, symmetric `❌` on `👍kanban` and `OpenAI Symphony` (`⚠️` on `Vibe Kanban`)
 * for `Telemetry & Usage Data Collection`, Routing Row #7, the FAQ Competitor
 * Telemetry bullet, and horizontal mobile scrolling for columns 4-6 and 7-9
 * across desktop (light and dark), tablet-portrait (768x1024), and mobile
 * (390x844).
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

async function scrollWithHeaderClearance(
  page: Page,
  selector: string,
  extraOffset = 28,
): Promise<void> {
  await page.locator(selector).first().evaluate(
    (el, offset) => {
      const header = document.querySelector('header, .kb-topbar, .kb-docs-topbar');
      const headerBottom = header ? header.getBoundingClientRect().bottom : 64;
      const clearance = Math.max(headerBottom, 64) + offset;
      const rect = el.getBoundingClientRect();
      const targetTop = Math.max(0, window.scrollY + rect.top - clearance);
      window.scrollTo({ top: targetTop, behavior: 'instant' });
      const scroller = el.closest('.kb-docs-content, .kb-docs-main, main');
      if (scroller && scroller.scrollHeight > scroller.clientHeight + 2) {
        const sRect = scroller.getBoundingClientRect();
        scroller.scrollTop = Math.max(0, scroller.scrollTop + (rect.top - sRect.top) - clearance);
      }
    },
    extraOffset,
  );
}

async function centerElementBelowHeader(page: Page, selector: string): Promise<void> {
  await page.locator(selector).first().evaluate((el) => {
    const header = document.querySelector('header, .kb-topbar, .kb-docs-topbar');
    const headerBottom = header ? header.getBoundingClientRect().bottom : 64;
    const minTop = Math.max(headerBottom, 64) + 32;
    const rect = el.getBoundingClientRect();
    const desiredTop = Math.max(minTop, Math.round((window.innerHeight - rect.height) / 2));
    const delta = rect.top - desiredTop;
    window.scrollTo({ top: Math.max(0, window.scrollY + delta), behavior: 'instant' });
    const scroller = el.closest('.kb-docs-content, .kb-docs-main, main');
    if (scroller && scroller.scrollHeight > scroller.clientHeight + 2) {
      scroller.scrollTop = Math.max(0, scroller.scrollTop + delta);
    }
  });
}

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
  await expect(row).toBeVisible();

  const cells = row.locator('td');
  await expect(cells).toHaveCount(9);
  await expect(cells.nth(1)).toHaveText('❌'); // 👍kanban
  await expect(cells.nth(5)).toHaveText('⚠️'); // Vibe Kanban
  await expect(cells.nth(6)).toHaveText('❌'); // OpenAI Symphony (symmetric)
}

test.describe('Docs Center: Section 6 Telemetry & Usage Data Collection non-goal parity', () => {
  test('light theme renders Section 6 row 7, mobile cols 4-6 & 7-9, routing row 7, and FAQ', async ({
    page,
  }, testInfo) => {
    await openFeatureComparison(page, 'light');

    const sec6Table = page.locator('.kb-doc-table-container').filter({
      has: page.locator(TELEMETRY_ROW_SELECTOR),
    }).first();
    await expect(sec6Table.locator('tbody tr')).toHaveCount(7);
    await centerElementBelowHeader(page, TELEMETRY_ROW_SELECTOR);

    await annotatedScreenshot(page, testInfo, {
      name: '01-sec6-telemetry-non-goals-light',
      annotations: [
        {
          selector: TELEMETRY_ROW_SELECTOR,
          label: 'Row 7: Telemetry & Usage Data Collection',
          note: 'Symmetric ❌ for 👍kanban and OpenAI Symphony',
          badgeOffset: { dx: 6, dy: -26 },
        },
      ],
    });

    if (testInfo.project.name === 'mobile') {
      await sec6Table.evaluate((el) => {
        const col4 = el.querySelector('th:nth-child(4), td:nth-child(4)');
        if (col4) {
          el.scrollLeft = Math.max(0, (col4 as HTMLElement).offsetLeft - 8);
        } else {
          el.scrollLeft = Math.round(el.scrollWidth * 0.35);
        }
      });
      await annotatedScreenshot(page, testInfo, {
        name: '02-sec6-telemetry-cols-4-6-light',
        annotations: [
          {
            selector: `${TELEMETRY_ROW_SELECTOR} td:nth-child(6)`,
            label: 'Cols 4-6: Plane, GitHub, Vibe Kanban',
            note: 'Vibe Kanban ⚠️ (optional PostHog/Sentry)',
            badgeOffset: { dx: 0, dy: -26 },
          },
        ],
      });

      await sec6Table.evaluate((el) => {
        el.scrollLeft = el.scrollWidth;
      });
      await annotatedScreenshot(page, testInfo, {
        name: '02-sec6-telemetry-cols-7-9-light',
        annotations: [
          {
            selector: `${TELEMETRY_ROW_SELECTOR} td:nth-child(7)`,
            label: 'Cols 7-9: Symphony, Businessmap, Codebeamer',
            note: 'OpenAI Symphony ❌ (symmetric with 👍kanban)',
            badgeOffset: { dx: 0, dy: -26 },
          },
        ],
      });
    }

    const routingRow = page.locator(ROUTING_ROW_SELECTOR).first();
    await expect(routingRow).toBeVisible();
    await centerElementBelowHeader(page, ROUTING_ROW_SELECTOR);
    await annotatedScreenshot(page, testInfo, {
      name: '03-sec6-routing-row-7-light',
      annotations: [
        {
          selector: ROUTING_ROW_SELECTOR,
          label: 'Routing Row #7 (Companion)',
          note: 'OpenTelemetry, Prometheus/Grafana, Umami, Plausible',
          badgeOffset: { dx: 6, dy: -26 },
        },
      ],
    });

    if (testInfo.project.name === 'mobile') {
      const routingTable = page.locator('.kb-doc-table-container').filter({
        has: page.locator(ROUTING_ROW_SELECTOR),
      }).first();
      await routingTable.evaluate((el) => {
        el.scrollLeft = el.scrollWidth;
      });
      await annotatedScreenshot(page, testInfo, {
        name: '03-sec6-routing-row-7-cols-3-4-light',
        annotations: [
          {
            selector: `${ROUTING_ROW_SELECTOR} td:nth-child(4)`,
            label: 'Routing Cols 3-4: Pairing Guidance',
            note: 'connect-src wss://<authority> & KB_AIR_GAP_MODE',
            badgeOffset: { dx: 0, dy: -26 },
          },
        ],
      });
    }

    const faqBullet = page.locator(FAQ_BULLET_SELECTOR).first();
    await expect(faqBullet).toBeVisible();
    await scrollWithHeaderClearance(page, FAQ_BULLET_SELECTOR, 24);
    await annotatedScreenshot(page, testInfo, {
      name: '04-faq-telemetry-nuances-light',
      annotations: [
        {
          selector: FAQ_BULLET_SELECTOR,
          label: 'FAQ Competitor Telemetry Bullet',
          note: 'Verified 2026-12-26 symmetric rubric (Symphony ❌)',
          badgeOffset: { dx: 6, dy: -26 },
        },
      ],
    });
  });

  test('dark theme centers Section 6 row 7 cleanly below sticky header', async ({
    page,
  }, testInfo) => {
    await openFeatureComparison(page, 'dark');
    const row = page.locator(TELEMETRY_ROW_SELECTOR).first();
    await expect(row).toBeVisible();
    await centerElementBelowHeader(page, TELEMETRY_ROW_SELECTOR);

    await annotatedScreenshot(page, testInfo, {
      name: '05-sec6-telemetry-non-goals-dark',
      annotations: [
        {
          selector: TELEMETRY_ROW_SELECTOR,
          label: 'Row 7: Telemetry & Usage Data Collection (Dark)',
          note: 'Symmetric ❌ for 👍kanban and OpenAI Symphony',
          badgeOffset: { dx: 6, dy: -26 },
        },
      ],
    });
  });
});
