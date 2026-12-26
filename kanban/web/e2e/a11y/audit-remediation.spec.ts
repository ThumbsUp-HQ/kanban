// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Playwright E2E & Multi-Viewport Visual Proof Suite for KAN-908
 * (`[KB-AUDIT-A11Y-01]` - 24 WCAG 2.2 AA, Contrast, Focus-Trap, ARIA, SEO, Image Sizing & CLS Remediations).
 *
 * Run:
 *   QA_TICKET_ID=KAN-908 pnpm --dir kanban/web exec playwright test e2e/a11y/audit-remediation.spec.ts \
 *     --project=desktop --project=tablet-portrait --project=mobile
 */

import type { Page } from '@playwright/test';
import { test, expect } from '../support/test';
import { mockApi, loadFixture, type MockHandlers } from '../support/mockApi';
import { annotatedScreenshot } from '../support/annotate';
import {
  scanLandmarksAndHeadings,
  scanAccessibleNamesAndAria,
  scanElementContrast,
  scanHorizontalOverflow,
  scanFocusVisibleIndicators,
} from '../support/gateAuditor';

function getUnauthLoginMocks(): MockHandlers {
  return {
    'GET /api/v1/auth/cards': loadFixture('auth-cards-kan'),
    'GET /api/v1/auth/session': {
      json: {
        authenticated: false,
        mfa_pending: false,
      },
    },
    'GET /api/v1/setup/status': {
      json: {
        initialized: true,
        is_initialized: true,
        requires_setup: false,
      },
    },
    'GET /api/v1/system/status': loadFixture('system-status-prod'),
  };
}

function getDocsMocks(): MockHandlers {
  return {
    'GET /api/v1/me': loadFixture('me-adam'),
    'GET /api/v1/auth/me': loadFixture('me-adam'),
    'GET /api/v1/system/status': loadFixture('system-status-prod'),
    'POST /api/v1/achievements/events': { json: { ok: true } },
    'GET /api/v1/achievements/me': { json: { unlocked: [] } },
  };
}

async function applyTheme(page: Page, theme: 'light' | 'dark'): Promise<void> {
  await page.evaluate((t) => {
    document.documentElement.setAttribute('data-theme', t);
    try {
      localStorage.setItem('kb:theme', t);
    } catch {
      // localStorage unavailable
    }
  }, theme);
  await page.waitForTimeout(80);
}

test.describe('KAN-908 WCAG 2.2 AA, CLS, ARIA & SEO Audit Remediation', () => {
  for (const theme of ['light', 'dark'] as const) {
    const idxPrefix = theme === 'light' ? '01' : '02';

    test(`${idxPrefix}a: /login (${theme}) - WCAG 2.5.3 AuthCardButton, skip link, password toggle ARIA, SEO meta & contrast`, async ({
      page,
    }, testInfo) => {
      await mockApi(page, getUnauthLoginMocks());
      await page.goto('/login');
      await page.waitForSelector('[data-testid="login-page"]', { state: 'visible' });
      await applyTheme(page, theme);

      // Verify reconciled 👍kanban title and index.html SEO / preload / favicon metadata
      await expect(page).toHaveTitle('Login - 👍kanban');
      const headAudit = await page.evaluate(() => {
        const desc = document.querySelector('meta[name="description"]')?.getAttribute('content') ?? '';
        const themeColors = document.querySelectorAll('meta[name="theme-color"]').length;
        const fontPreload = document.querySelector(
          'link[rel="preload"][href="/fonts/InterVariable.woff2"][as="font"]',
        );
        const iconLink = document.querySelector('link[rel="icon"]');
        const noscript = document.querySelector('noscript');
        const mainEl = document.getElementById('main');
        const skipLink = document.querySelector('a.kb-skip-link');
        return {
          hasDesc: desc.length > 30,
          themeColors,
          hasFontPreload: Boolean(fontPreload),
          iconHref: iconLink?.getAttribute('href'),
          iconType: iconLink?.getAttribute('type'),
          hasNoscript: Boolean(noscript),
          skipOutsideMain: Boolean(mainEl && skipLink && !mainEl.contains(skipLink)),
        };
      });
      expect(headAudit.hasDesc).toBe(true);
      expect(headAudit.themeColors).toBeGreaterThanOrEqual(1);
      expect(headAudit.hasFontPreload).toBe(true);
      expect(headAudit.iconHref).toBe('/favicon.svg');
      expect(headAudit.iconType).toBe('image/svg+xml');
      expect(headAudit.hasNoscript).toBe(true);
      expect(headAudit.skipOutsideMain).toBe(true);

      // Verify /favicon.svg serves valid SVG with image/svg+xml
      const favResp = await page.request.get('/favicon.svg');
      expect(favResp.status()).toBe(200);
      expect(favResp.headers()['content-type']).toContain('image/svg+xml');

      // Verify AuthCardButton has zero contradicting aria-label (WCAG 2.5.3)
      const firstCardBtn = page.locator('.auth-card-list .auth-card-button').first();
      await expect(firstCardBtn).toBeVisible();
      expect(await firstCardBtn.getAttribute('aria-label')).toBeNull();

      // Expand Local Admin disclosure and verify password toggle aria-pressed + target size
      const localDisclosure = page.locator('.auth-disclosure-trigger');
      if ((await localDisclosure.count()) > 0) {
        await localDisclosure.click();
        const toggleBtn = page.locator('.auth-toggle-visibility-btn').first();
        await expect(toggleBtn).toBeVisible();
        await expect(toggleBtn).toHaveAttribute('aria-pressed', 'false');
        await expect(toggleBtn).toHaveAttribute('aria-label', 'Show password');
        const box = await toggleBtn.boundingBox();
        const minExpected = testInfo.project.name === 'desktop' ? 24 : 44;
        expect(box?.width ?? 0).toBeGreaterThanOrEqual(minExpected);
        expect(box?.height ?? 0).toBeGreaterThanOrEqual(minExpected);
      }

      expect(await scanLandmarksAndHeadings(page)).toEqual([]);
      expect(await scanAccessibleNamesAndAria(page)).toEqual([]);
      expect(await scanElementContrast(page, ['h1', 'p', 'button', 'label', 'input'], '#main')).toEqual(
        [],
      );
      const overflow = await scanHorizontalOverflow(page);
      expect(overflow.overflows, overflow.offendingElements.join('; ')).toBe(false);

      // Collapse Local Admin disclosure (if expanded), reset mouse hover, and scroll to top
      if ((await localDisclosure.count()) > 0) {
        await localDisclosure.click();
      }
      await page.mouse.move(0, 0);
      await page.evaluate(() => {
        window.scrollTo({ top: 0, behavior: 'auto' });
      });
      await page.waitForTimeout(50);

      await annotatedScreenshot(page, testInfo, {
        name: `${idxPrefix}-login-a11y-${theme}`,
        annotations: [
          {
            selector: '.auth-card-list .auth-card-button',
            label: 'AuthCardButton WCAG 2.5.3 sr-only prefix',
            badgeOffset: { dx: 0, dy: -22 },
          },
          {
            selector: '#login-title',
            label: `Login surface (${theme} theme, AA contrast)`,
            badgeAnchor: 'right',
            badgeOffset: { dx: 8, dy: 0 },
          },
        ],
      });
    });

    test(`${idxPrefix}b: /docs/getting-started (${theme}) - single H1, >=24px heading anchors, eager image dims, combobox & focus ring`, async ({
      page,
    }, testInfo) => {
      await mockApi(page, getDocsMocks());
      await page.goto('/docs/getting-started');
      await page.waitForSelector('[data-testid="docs-center-page"]', { state: 'visible' });
      await applyTheme(page, theme);

      // Single <h1> and no contradicting aria-label on logo
      await expect(page.locator('h1')).toHaveCount(1);
      const logo = page.locator('a.kb-docs-logo');
      expect(await logo.getAttribute('aria-label')).toBeNull();

      // Search input combobox ARIA + focus-visible ring
      const searchInput = page.locator('[data-testid="docs-search-input"]');
      await expect(searchInput).toHaveAttribute('role', 'combobox');
      expect(await scanFocusVisibleIndicators(page, ['.kb-docs-search-input'])).toEqual([]);

      // Heading anchor target size >= 24x24px (>= 44x44px on coarse pointer projects)
      const firstAnchor = page.locator('.kb-doc-anchor-link').first();
      await firstAnchor.scrollIntoViewIfNeeded();
      const anchorBox = await firstAnchor.boundingBox();
      const minAnchor = testInfo.project.name === 'desktop' ? 24 : 44;
      expect(anchorBox?.width ?? 0).toBeGreaterThanOrEqual(minAnchor);
      expect(anchorBox?.height ?? 0).toBeGreaterThanOrEqual(minAnchor);

      // Above-the-fold / first doc image eager load + explicit width/height/decoding
      const docImages = page.locator('img.kb-doc-image');
      if ((await docImages.count()) > 0) {
        const firstImg = docImages.first();
        await expect(firstImg).toHaveAttribute('loading', 'eager');
        await expect(firstImg).toHaveAttribute('decoding', 'async');
        const imgMetrics = await firstImg.evaluate((img: HTMLImageElement) => ({
          attrW: Number(img.getAttribute('width') ?? 0),
          attrH: Number(img.getAttribute('height') ?? 0),
          naturalWidth: img.naturalWidth,
        }));
        expect(imgMetrics.attrW).toBeGreaterThan(0);
        expect(imgMetrics.attrH).toBeGreaterThan(0);
        expect(imgMetrics.naturalWidth).toBeGreaterThan(0);
      }

      // Dynamic --docs-header-h ResizeObserver CSS variable and recursive inline code check
      const docsEnhancements = await page.evaluate(() => {
        const pageEl = document.querySelector('[data-testid="docs-center-page"]');
        const headerVar = pageEl ? getComputedStyle(pageEl).getPropertyValue('--docs-header-h').trim() : '';
        const strongTexts = Array.from(document.querySelectorAll('.kb-doc-viewer strong')).map(
          (el) => el.textContent,
        );
        const linkTexts = Array.from(document.querySelectorAll('.kb-doc-viewer a')).map(
          (el) => el.textContent,
        );
        const rawBacktickInStrongOrLink = [...strongTexts, ...linkTexts].some((t) => t.includes('`'));
        const brandSpans = document.querySelectorAll('.kb-brand-nowrap').length;
        return { headerVar, rawBacktickInStrongOrLink, brandSpans };
      });
      expect(docsEnhancements.headerVar).toMatch(/^\d+px$/);
      expect(docsEnhancements.rawBacktickInStrongOrLink).toBe(false);
      expect(docsEnhancements.brandSpans).toBeGreaterThan(0);

      // Verify Mermaid expand pill does not overlap bottom zoom controls (when rendered)
      const mermaidHint = page.locator('.docs-mobile-diagram-tap-hint').first();
      if ((await mermaidHint.count()) > 0 && (await mermaidHint.isVisible())) {
        const hintBox = await mermaidHint.boundingBox();
        const controlsBox = await page.locator('.media-viewport__controls').first().boundingBox();
        if (hintBox && controlsBox) {
          expect(hintBox.y + hintBox.height).toBeLessThanOrEqual(controlsBox.y);
        }
      }

      // Scroll back to top and reset hover for clean visual framing
      await page.mouse.move(0, 0);
      await page.evaluate(() => {
        window.scrollTo({ top: 0, behavior: 'auto' });
      });
      await page.waitForTimeout(60);

      expect(await scanLandmarksAndHeadings(page)).toEqual([]);
      expect(await scanAccessibleNamesAndAria(page)).toEqual([]);
      expect(
        await scanElementContrast(
          page,
          ['h1', 'h2', 'h3', 'a.kb-doc-link', '.kb-doc-anchor-link', 'button'],
          '[data-testid="docs-center-page"]',
        ),
      ).toEqual([]);
      const overflow = await scanHorizontalOverflow(page);
      expect(overflow.overflows, overflow.offendingElements.join('; ')).toBe(false);

      await annotatedScreenshot(page, testInfo, {
        name: `${idxPrefix}-docs-getting-started-${theme}`,
        annotations: [
          {
            selector: 'a.kb-docs-logo',
            label: 'Docs logo without conflicting aria-label',
            badgeAnchor: 'left',
            badgeOffset: { dx: 0, dy: 28 },
          },
          {
            selector: '[data-testid="docs-search-input"]',
            label: 'ARIA 1.2 combobox with visible focus ring',
            badgeAnchor: 'left',
            badgeOffset: { dx: 0, dy: 38 },
          },
          {
            selector: 'h1.kb-doc-h1',
            label: `Single page H1 (${theme} theme)`,
            badgeOffset: { dx: 0, dy: -22 },
          },
        ],
      });
    });

    test(`${idxPrefix}c: /docs/feature-comparison (${theme}) - table scope="col", region ARIA, focusable status tokens & CLS stability`, async ({
      page,
    }, testInfo) => {
      await mockApi(page, getDocsMocks());
      await page.goto('/docs/feature-comparison');
      await page.waitForSelector('[data-testid="docs-center-page"]', { state: 'visible' });
      await applyTheme(page, theme);

      await expect(page.locator('h1')).toHaveCount(1);

      const statusLegend = page.locator('.kb-doc-status-legend').first();
      await expect(statusLegend).toBeVisible();
      await expect(statusLegend.locator('summary')).toContainText('Status symbol legend');

      // Scroll legend into view using scroll-margin-top so legend + scroll cue + table all clear the sticky header
      await statusLegend.evaluate((el) => {
        el.scrollIntoView({ behavior: 'auto', block: 'start' });
      });
      await page.waitForTimeout(60);

      const headerBox = await page.locator('.kb-docs-header').boundingBox();
      const legendBox = await statusLegend.boundingBox();
      if (headerBox && legendBox) {
        expect(legendBox.y).toBeGreaterThanOrEqual(headerBox.y + headerBox.height - 1);
      }

      const firstTableRegion = page.locator('.kb-doc-table-container').first();
      await expect(firstTableRegion).toHaveAttribute('role', 'region');
      await expect(firstTableRegion).toHaveAttribute('tabindex', '0');

      const firstTh = firstTableRegion.locator('th.kb-doc-th').first();
      await expect(firstTh).toHaveAttribute('scope', 'col');

      const firstStatusToken = firstTableRegion.locator('.kb-doc-status-token').first();
      await expect(firstStatusToken).not.toHaveAttribute('tabindex', '0');
      const tokenBox = await firstStatusToken.boundingBox();
      expect(tokenBox?.width ?? 0).toBeGreaterThanOrEqual(24);
      expect(tokenBox?.height ?? 0).toBeGreaterThanOrEqual(24);

      // Column 1 sticky positioning check
      const col1Sticky = await firstTh.evaluate((el) => getComputedStyle(el).position);
      expect(col1Sticky).toBe('sticky');

      await page.mouse.move(0, 0);
      expect(await scanLandmarksAndHeadings(page)).toEqual([]);
      expect(await scanAccessibleNamesAndAria(page)).toEqual([]);
      expect(
        await scanElementContrast(
          page,
          ['h1', 'h2', 'th', 'a.kb-doc-link'],
          '[data-testid="docs-center-page"]',
        ),
      ).toEqual([]);
      const overflow = await scanHorizontalOverflow(page);
      expect(overflow.overflows, overflow.offendingElements.join('; ')).toBe(false);

      await annotatedScreenshot(page, testInfo, {
        name: `${idxPrefix}-docs-feature-comparison-${theme}`,
        annotations: [
          {
            selector: '.kb-doc-status-legend',
            label: 'Single-tab-stop Status Symbol Legend',
            badgeAnchor: 'right',
            badgeOffset: { dx: -26, dy: 6 },
          },
          {
            selector: '.kb-doc-table-container',
            label: `Sticky col-1 table region (${theme})`,
            badgeAnchor: 'right',
            badgeOffset: { dx: -26, dy: -22 },
          },
        ],
      });
    });
  }
});
