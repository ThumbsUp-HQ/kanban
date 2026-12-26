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
        const rowEl = el.querySelector('tbody tr:last-child') ?? el.querySelector('tr:last-child');
        const sticky = rowEl?.querySelector('td:first-child')?.getBoundingClientRect();
        const col4 = rowEl?.querySelector('td:nth-child(4)')?.getBoundingClientRect();
        if (sticky && col4) {
          const delta = col4.left - sticky.right - 4;
          el.scrollTo({ left: Math.max(0, el.scrollLeft + delta), behavior: 'instant' });
        } else {
          el.scrollTo({ left: Math.round(el.scrollWidth * 0.35), behavior: 'instant' });
        }
      });
      const col6Rect = await sec6Table.evaluate((el) => {
        const rowEl = el.querySelector('tbody tr:last-child') ?? el.querySelector('tr:last-child');
        const sticky = rowEl?.querySelector('td:first-child')?.getBoundingClientRect();
        const col4 = rowEl?.querySelector('td:nth-child(4)')?.getBoundingClientRect();
        const col6 = rowEl?.querySelector('td:nth-child(6)')?.getBoundingClientRect();
        return {
          scrollLeft: el.scrollLeft,
          stickyRight: sticky?.right ?? 0,
          col4Left: col4?.left ?? 0,
          col6Left: col6?.left ?? 0,
        };
      });
      expect(col6Rect.col6Left, JSON.stringify(col6Rect)).toBeGreaterThanOrEqual(col6Rect.stickyRight - 1);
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
        const rowEl = el.querySelector('tbody tr:last-child') ?? el.querySelector('tr:last-child');
        const sticky = rowEl?.querySelector('td:first-child')?.getBoundingClientRect();
        const col7 = rowEl?.querySelector('td:nth-child(7)')?.getBoundingClientRect();
        if (sticky && col7) {
          const delta = col7.left - sticky.right - 4;
          el.scrollTo({ left: Math.max(0, el.scrollLeft + delta), behavior: 'instant' });
        } else {
          el.scrollTo({ left: el.scrollWidth, behavior: 'instant' });
        }
      });
      const col7Rect = await sec6Table.evaluate((el) => {
        const rowEl = el.querySelector('tbody tr:last-child') ?? el.querySelector('tr:last-child');
        const sticky = rowEl?.querySelector('td:first-child')?.getBoundingClientRect();
        const col7 = rowEl?.querySelector('td:nth-child(7)')?.getBoundingClientRect();
        return {
          scrollLeft: el.scrollLeft,
          stickyRight: sticky?.right ?? 0,
          col7Left: col7?.left ?? 0,
        };
      });
      expect(col7Rect.col7Left, JSON.stringify(col7Rect)).toBeGreaterThanOrEqual(col7Rect.stickyRight - 1);
      await annotatedScreenshot(page, testInfo, {
        name: '02-sec6-telemetry-cols-7-9-light',
        annotations: [
          {
            selector: `${TELEMETRY_ROW_SELECTOR} td:nth-child(7)`,
            label: 'Cols 7-8: OpenAI Symphony ❌ & Businessmap ✅',
            note: 'OpenAI Symphony matches 👍kanban ❌ (Col 9 sits right of 390px)',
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
        const rows = Array.from(el.querySelectorAll('tbody tr'));
        const targetRow = rows.find((tr) =>
          /Telemetry|Observability|OpenTelemetry/i.test(tr.textContent),
        );
        const col4 = targetRow?.querySelector('td:nth-child(4)')?.getBoundingClientRect();
        const box = el.getBoundingClientRect();
        if (col4) {
          const delta = col4.left - box.left - 8;
          el.scrollTo({ left: Math.max(0, el.scrollLeft + delta), behavior: 'instant' });
        } else {
          el.scrollTo({ left: el.scrollWidth, behavior: 'instant' });
        }
      });
      const col4Check = await routingTable.evaluate((el) => {
        const rows = Array.from(el.querySelectorAll('tbody tr'));
        const targetRow = rows.find((tr) =>
          /Telemetry|Observability|OpenTelemetry/i.test(tr.textContent),
        );
        const col4El = targetRow?.querySelector('td:nth-child(4)');
        const col4 = col4El?.getBoundingClientRect();
        const box = el.getBoundingClientRect();
        const text = col4El?.textContent ?? '';
        return {
          inFrame: Boolean(col4 && col4.left >= box.left - 1 && col4.right <= box.right + 16),
          hasConnectSrc: text.includes("connect-src 'self' wss://<authority>"),
          hasPublicOrigin: text.includes('KB_PUBLIC_ORIGIN'),
          hasAirGap: text.includes('KB_AIR_GAP_MODE=true'),
          col4Left: col4?.left ?? -1,
          col4Right: col4?.right ?? -1,
          boxLeft: box.left,
          boxRight: box.right,
        };
      });
      expect(col4Check.inFrame, JSON.stringify(col4Check)).toBe(true);
      expect(col4Check.hasConnectSrc, JSON.stringify(col4Check)).toBe(true);
      expect(col4Check.hasPublicOrigin, JSON.stringify(col4Check)).toBe(true);
      expect(col4Check.hasAirGap, JSON.stringify(col4Check)).toBe(true);
      await annotatedScreenshot(page, testInfo, {
        name: '03-sec6-routing-row-7-cols-3-4-light',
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
    await scrollWithHeaderClearance(page, FAQ_BULLET_SELECTOR, 24);
    await annotatedScreenshot(page, testInfo, {
      name: '04-faq-telemetry-nuances-light',
      annotations: [
        {
          selector: FAQ_BULLET_SELECTOR,
          label: 'FAQ Competitor Telemetry Bullet',
          note:
            testInfo.project.name === 'mobile'
              ? 'Verified 2026-12-26 rubric (Jira, Plane, GitHub in frame)'
              : 'Verified 2026-12-26 symmetric rubric',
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
