/**
 * Playwright visual proof for KAN-886 verifying that the offline Docs Center
 * renders Section 6 ("When 👍kanban Is Not the Right Fit") with `<thead>`
 * headers in frame, all 7 Non-Goal rows, symmetric `❌` on `👍kanban` and
 * `OpenAI Symphony` (`⚠️` on `Vibe Kanban`, `✅` on `Codebeamer`), mobile
 * horizontal scrolling covering Columns 4-6, 7-8, and 9 (`Codebeamer`),
 * Routing Row #7 (including dedicated mobile Col 3 & Col 4 views), and the
 * full FAQ Competitor Telemetry bullet (top + scrolled bottom on mobile) in
 * both light and dark themes across desktop (1440x900), tablet-portrait
 * (768x1024), and mobile (390x844).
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
  extraOffset = 36,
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

async function scrollBottomOfElementIntoView(page: Page, selector: string): Promise<void> {
  await page.locator(selector).first().evaluate((el) => {
    const legendReserve = 96;
    const rect = el.getBoundingClientRect();
    const desiredBottom = window.innerHeight - legendReserve;
    const delta = rect.bottom - desiredBottom;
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
  await expect(cells.nth(8)).toHaveText('✅'); // Codebeamer (Codebeamer AI daily telemetry)
}

test.describe('Docs Center: Section 6 Telemetry & Usage Data Collection non-goal parity', () => {
  test('light theme renders Section 6 thead + row 7, mobile cols 4-9, routing row 7, and FAQ', async ({
    page,
  }, testInfo) => {
    await openFeatureComparison(page, 'light');

    const sec6Table = page.locator('.kb-doc-table-container').filter({
      has: page.locator(TELEMETRY_ROW_SELECTOR),
    }).first();
    await expect(sec6Table.locator('tbody tr')).toHaveCount(7);
    await scrollWithHeaderClearance(page, 'table:has(td:text-is("Telemetry & Usage Data Collection")) thead', 20);

    await annotatedScreenshot(page, testInfo, {
      name: '01-sec6-telemetry-non-goals-light',
      annotations: [
        {
          selector: TELEMETRY_ROW_SELECTOR,
          label: 'Row 7: Telemetry & Usage Data Collection',
          note: 'thead visible; symmetric ❌ for 👍kanban and OpenAI Symphony',
          badgeOffset: { dx: 0, dy: -24 },
        },
      ],
    });

    if (testInfo.project.name === 'mobile') {
      await sec6Table.evaluate((el) => {
        const rowEl = el.querySelector('tbody tr:last-child') ?? el.querySelector('tr:last-child');
        const sticky = rowEl?.querySelector('td:first-child')?.getBoundingClientRect();
        const col4 = rowEl?.querySelector('td:nth-child(4)')?.getBoundingClientRect();
        if (sticky && col4) {
          el.scrollTo({ left: Math.max(0, el.scrollLeft + (col4.left - sticky.right - 4)), behavior: 'instant' });
        } else {
          el.scrollTo({ left: Math.round(el.scrollWidth * 0.35), behavior: 'instant' });
        }
      });
      await annotatedScreenshot(page, testInfo, {
        name: '02-sec6-telemetry-cols-4-6-light',
        annotations: [
          {
            selector: `${TELEMETRY_ROW_SELECTOR} td:nth-child(6)`,
            label: 'Cols 4-6: Plane, GitHub, Vibe Kanban',
            note: 'thead visible; Vibe Kanban ⚠️ (PostHog/Sentry disabled in commit)',
            badgeOffset: { dx: 0, dy: -24 },
          },
        ],
      });

      await sec6Table.evaluate((el) => {
        const rowEl = el.querySelector('tbody tr:last-child') ?? el.querySelector('tr:last-child');
        const sticky = rowEl?.querySelector('td:first-child')?.getBoundingClientRect();
        const col7 = rowEl?.querySelector('td:nth-child(7)')?.getBoundingClientRect();
        if (sticky && col7) {
          el.scrollTo({ left: Math.max(0, el.scrollLeft + (col7.left - sticky.right - 4)), behavior: 'instant' });
        }
      });
      await annotatedScreenshot(page, testInfo, {
        name: '02-sec6-telemetry-cols-7-8-light',
        annotations: [
          {
            selector: `${TELEMETRY_ROW_SELECTOR} td:nth-child(7)`,
            label: 'Cols 7-8: OpenAI Symphony ❌ & Businessmap ✅',
            note: 'OpenAI Symphony matches 👍kanban ❌',
            badgeOffset: { dx: 0, dy: -24 },
          },
        ],
      });

      await sec6Table.evaluate((el) => {
        el.scrollTo({ left: el.scrollWidth, behavior: 'instant' });
      });
      await annotatedScreenshot(page, testInfo, {
        name: '02-sec6-telemetry-col-9-light',
        annotations: [
          {
            selector: `${TELEMETRY_ROW_SELECTOR} td:nth-child(9)`,
            label: 'Col 9: Codebeamer ✅',
            note: 'Scrolled right; Codebeamer AI daily telemetry to PTC SaaS',
            badgeOffset: { dx: -24, dy: -24 },
          },
        ],
      });
    }

    const routingRow = page.locator(ROUTING_ROW_SELECTOR).first();
    await expect(routingRow).toBeVisible();
    await scrollWithHeaderClearance(page, ROUTING_ROW_SELECTOR, 44);
    await annotatedScreenshot(page, testInfo, {
      name: '03-sec6-routing-row-7-light',
      annotations: [
        {
          selector: ROUTING_ROW_SELECTOR,
          label: 'Routing Row #7 (Companion)',
          note: 'OpenTelemetry, Prometheus/Grafana, Umami, Plausible',
          badgeOffset: { dx: 0, dy: -26 },
        },
      ],
    });

    if (testInfo.project.name === 'mobile') {
      const routingTable = page.locator('.kb-doc-table-container').filter({
        has: page.locator(ROUTING_ROW_SELECTOR),
      }).first();
      await routingTable.evaluate((el) => {
        const targetRow = el.querySelector('tbody tr:last-child');
        const col3 = targetRow?.querySelector('td:nth-child(3)')?.getBoundingClientRect();
        const box = el.getBoundingClientRect();
        if (col3) {
          el.scrollTo({ left: Math.max(0, el.scrollLeft + (col3.left - box.left - 8)), behavior: 'instant' });
        }
      });
      await annotatedScreenshot(page, testInfo, {
        name: '03-sec6-routing-row-7-col-3-light',
        annotations: [
          {
            selector: `${ROUTING_ROW_SELECTOR} td:nth-child(3)`,
            label: 'Routing Col 3: Recommended Tools',
            note: 'FOSS & Commercial companion tools',
            badgeOffset: { dx: 0, dy: -26 },
          },
        ],
      });

      await routingTable.evaluate((el) => {
        const targetRow = el.querySelector('tbody tr:last-child');
        const col4 = targetRow?.querySelector('td:nth-child(4)')?.getBoundingClientRect();
        const box = el.getBoundingClientRect();
        if (col4) {
          el.scrollTo({ left: Math.max(0, el.scrollLeft + (col4.left - box.left - 8)), behavior: 'instant' });
        }
      });
      const col4Check = await routingTable.evaluate((el) => {
        const col4El = el.querySelector('tbody tr:last-child td:nth-child(4)');
        const text = col4El?.textContent ?? '';
        return {
          hasConnectSrc: text.includes("connect-src 'self' wss://<authority>"),
          hasPublicOrigin: text.includes('KB_PUBLIC_ORIGIN'),
          hasAirGap: text.includes('KB_AIR_GAP_MODE=true'),
        };
      });
      expect(col4Check.hasConnectSrc).toBe(true);
      expect(col4Check.hasPublicOrigin).toBe(true);
      expect(col4Check.hasAirGap).toBe(true);
      await annotatedScreenshot(page, testInfo, {
        name: '03-sec6-routing-row-7-col-4-light',
        annotations: [
          {
            selector: `${ROUTING_ROW_SELECTOR} td:nth-child(4)`,
            label: 'Routing Col 4: Pairing Guidance',
            note: "connect-src 'self' wss://<authority>, KB_PUBLIC_ORIGIN, KB_AIR_GAP_MODE=true",
            badgeOffset: { dx: 0, dy: -26 },
          },
        ],
      });
    }

    const faqBullet = page.locator(FAQ_BULLET_SELECTOR).first();
    await expect(faqBullet).toBeVisible();
    await scrollWithHeaderClearance(page, FAQ_BULLET_SELECTOR, 44);
    await annotatedScreenshot(page, testInfo, {
      name: '04-faq-telemetry-nuances-light',
      annotations: [
        {
          selector: FAQ_BULLET_SELECTOR,
          label: 'FAQ Competitor Telemetry Bullet',
          note:
            testInfo.project.name === 'mobile'
              ? 'Top half: Jira, Plane, GitHub'
              : 'Verified 2026-12-26 symmetric rubric',
          badgeOffset: { dx: 0, dy: -28 },
        },
      ],
    });

    if (testInfo.project.name === 'mobile') {
      await scrollBottomOfElementIntoView(page, FAQ_BULLET_SELECTOR);
      await annotatedScreenshot(page, testInfo, {
        name: '04-faq-telemetry-nuances-bottom-light',
        annotations: [
          {
            selector: FAQ_BULLET_SELECTOR,
            label: 'FAQ Competitor Telemetry Bullet (Bottom)',
            note: 'Businessmap, Codebeamer, Vibe Kanban, OpenAI Symphony, 👍kanban',
            badgeOffset: { dx: 0, dy: -28 },
          },
        ],
      });
    }
  });

  test('dark theme renders Section 6 thead + row 7, routing row 7, and FAQ', async ({
    page,
  }, testInfo) => {
    await openFeatureComparison(page, 'dark');
    await scrollWithHeaderClearance(page, 'table:has(td:text-is("Telemetry & Usage Data Collection")) thead', 20);
    await annotatedScreenshot(page, testInfo, {
      name: '05-sec6-telemetry-non-goals-dark',
      annotations: [
        {
          selector: TELEMETRY_ROW_SELECTOR,
          label: 'Row 7: Telemetry & Usage Data Collection (Dark)',
          note: 'thead visible; symmetric ❌ for 👍kanban and OpenAI Symphony',
          badgeOffset: { dx: 0, dy: -24 },
        },
      ],
    });

    await scrollWithHeaderClearance(page, ROUTING_ROW_SELECTOR, 44);
    await annotatedScreenshot(page, testInfo, {
      name: '06-sec6-routing-row-7-dark',
      annotations: [
        {
          selector: ROUTING_ROW_SELECTOR,
          label: 'Routing Row #7 (Dark)',
          note: 'OpenTelemetry, Prometheus/Grafana, Umami, Plausible',
          badgeOffset: { dx: 0, dy: -26 },
        },
      ],
    });

    await scrollWithHeaderClearance(page, FAQ_BULLET_SELECTOR, 44);
    await annotatedScreenshot(page, testInfo, {
      name: '07-faq-telemetry-nuances-dark',
      annotations: [
        {
          selector: FAQ_BULLET_SELECTOR,
          label: 'FAQ Competitor Telemetry Bullet (Dark)',
          note: 'Verified 2026-12-26 symmetric rubric',
          badgeOffset: { dx: 0, dy: -28 },
        },
      ],
    });
  });
});
