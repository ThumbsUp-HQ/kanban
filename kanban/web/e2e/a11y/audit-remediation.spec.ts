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

async function installClsObserver(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const win = window as unknown as {
      __kbClsScore?: number;
      __kbClsEntries?: { value: number; hadRecentInput: boolean; startTime: number }[];
    };
    win.__kbClsScore = 0;
    win.__kbClsEntries = [];
    try {
      const po = new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          const shift = entry as PerformanceEntry & { value?: number; hadRecentInput?: boolean };
          if (!shift.hadRecentInput && typeof shift.value === 'number') {
            win.__kbClsScore = (win.__kbClsScore ?? 0) + shift.value;
            win.__kbClsEntries?.push({
              value: shift.value,
              hadRecentInput: Boolean(shift.hadRecentInput),
              startTime: shift.startTime,
            });
          }
        }
      });
      po.observe({ type: 'layout-shift', buffered: true });
    } catch {
      // layout-shift observer unsupported
    }
  });
}

async function readClsMetrics(page: Page): Promise<{ cls: number; entries: number }> {
  return page.evaluate(async () => {
    await new Promise<void>((resolve) => {
      requestAnimationFrame(() => {
        requestAnimationFrame(() => {
          resolve();
        });
      });
    });
    const win = window as unknown as {
      __kbClsScore?: number;
      __kbClsEntries?: unknown[];
    };
    return {
      cls: Number((win.__kbClsScore ?? 0).toFixed(6)),
      entries: win.__kbClsEntries?.length ?? 0,
    };
  });
}

function getRelativeLuminance(rgb: [number, number, number]): number {
  const mapped = rgb.map((c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * (mapped[0] ?? 0) + 0.7152 * (mapped[1] ?? 0) + 0.0722 * (mapped[2] ?? 0);
}

function parseRgb(color: string): [number, number, number] {
  const m = /rgba?\((\d+),\s*(\d+),\s*(\d+)/.exec(color);
  if (!m) return [0, 0, 0];
  return [Number(m[1]), Number(m[2]), Number(m[3])];
}

function contrastRatio(fg: string, bg: string): number {
  const l1 = getRelativeLuminance(parseRgb(fg));
  const l2 = getRelativeLuminance(parseRgb(bg));
  const hi = Math.max(l1, l2);
  const lo = Math.min(l1, l2);
  return Number(((hi + 0.05) / (lo + 0.05)).toFixed(2));
}

test.describe('KAN-908 WCAG 2.2 AA, CLS, ARIA & SEO Audit Remediation', () => {
  for (const theme of ['light', 'dark'] as const) {
    const idxPrefix = theme === 'light' ? '01' : '02';
    const expLoginIdx = theme === 'light' ? '03' : '04';
    const imgIdx = theme === 'light' ? '05' : '06';
    const legendIdx = theme === 'light' ? '07' : '08';
    const mermaidIdx = theme === 'light' ? '09' : '10';

    test(`${idxPrefix}a: /login (${theme}) - WCAG 2.5.3 AuthCardButton, skip link, password toggle ARIA, SEO meta, CLS & contrast`, async ({
      page,
    }, testInfo) => {
      await installClsObserver(page);
      await mockApi(page, getUnauthLoginMocks());
      await page.goto('/login');
      await page.waitForSelector('[data-testid="login-page"]', { state: 'visible' });
      await applyTheme(page, theme);

      const clsMetrics = await readClsMetrics(page);
      testInfo.annotations.push({
        type: 'cls',
        description: JSON.stringify({
          route: '/login',
          theme,
          viewport: testInfo.project.name,
          ...clsMetrics,
        }),
      });
      expect(clsMetrics.cls).toBeLessThanOrEqual(0.05);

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

      // Unconditionally expand Local Admin disclosure and verify password toggle aria-pressed + target size
      const localDisclosure = page.locator('.auth-disclosure-trigger');
      await expect(localDisclosure).toBeVisible();
      await localDisclosure.click();
      const toggleBtn = page.locator('.auth-toggle-visibility-btn').first();
      await expect(toggleBtn).toBeVisible();
      await expect(toggleBtn).toHaveAttribute('aria-pressed', 'false');
      await expect(toggleBtn).toHaveAttribute('aria-label', 'Show password');
      const box = await toggleBtn.boundingBox();
      const minExpected = testInfo.project.name === 'desktop' ? 24 : 44;
      expect(box?.width ?? 0).toBeGreaterThanOrEqual(minExpected);
      expect(box?.height ?? 0).toBeGreaterThanOrEqual(minExpected);

      // Capture expanded LocalAdminDisclosure screenshot showing password visibility toggle
      await localDisclosure.evaluate((el) => {
        el.scrollIntoView({ behavior: 'auto', block: 'start' });
        window.scrollBy(0, -16);
      });
      await page.mouse.move(0, 0);
      await page.waitForTimeout(50);
      await annotatedScreenshot(page, testInfo, {
        name: `${expLoginIdx}-login-local-admin-expanded-${theme}`,
        annotations: [
          {
            selector: '.auth-toggle-visibility-btn',
            label: `Password toggle (${String(minExpected)}px+ target, aria-pressed)`,
            badgeAnchor: 'left',
            badgeOffset: { dx: -10, dy: -22 },
          },
        ],
      });

      expect(await scanLandmarksAndHeadings(page)).toEqual([]);
      expect(await scanAccessibleNamesAndAria(page)).toEqual([]);
      expect(await scanElementContrast(page, ['h1', 'p', 'button', 'label', 'input', 'a'], '#main')).toEqual(
        [],
      );
      const overflow = await scanHorizontalOverflow(page);
      expect(overflow.overflows, overflow.offendingElements.join('; ')).toBe(false);

      // Collapse Local Admin disclosure, reset mouse hover, and scroll to top
      await localDisclosure.click();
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

    test(`${idxPrefix}b: /docs/getting-started (${theme}) - single H1, >=24px heading anchors, eager image dims, combobox keyboard, drawer trap & CLS`, async ({
      page,
    }, testInfo) => {
      await installClsObserver(page);
      await mockApi(page, getDocsMocks());
      await page.goto('/docs/getting-started');
      await page.waitForSelector('[data-testid="docs-center-page"]', { state: 'visible' });
      await applyTheme(page, theme);

      const clsMetrics = await readClsMetrics(page);
      testInfo.annotations.push({
        type: 'cls',
        description: JSON.stringify({
          route: '/docs/getting-started',
          theme,
          viewport: testInfo.project.name,
          ...clsMetrics,
        }),
      });
      expect(clsMetrics.cls).toBeLessThanOrEqual(0.05);

      // Single <h1> and no contradicting aria-label on logo
      await expect(page.locator('h1')).toHaveCount(1);
      const logo = page.locator('a.kb-docs-logo');
      expect(await logo.getAttribute('aria-label')).toBeNull();

      // Search input combobox ARIA + focus-visible ring + real keyboard navigation + tabIndex=-1 on options
      const searchInput = page.locator('[data-testid="docs-search-input"]');
      await expect(searchInput).toHaveAttribute('role', 'combobox');
      expect(await scanFocusVisibleIndicators(page, ['.kb-docs-search-input'])).toEqual([]);

      await searchInput.fill('Docker');
      await expect(searchInput).toHaveAttribute('aria-expanded', 'true');
      const firstOpt = page.locator('#docs-search-listbox [role="option"]').first();
      await expect(firstOpt).toBeVisible();
      await expect(firstOpt).toHaveAttribute('tabindex', '-1');
      await searchInput.press('ArrowDown');
      await expect(searchInput).toHaveAttribute('aria-activedescendant', 'docs-search-opt-1');
      await searchInput.press('ArrowUp');
      await expect(searchInput).toHaveAttribute('aria-activedescendant', 'docs-search-opt-0');
      await searchInput.press('Escape');
      await expect(searchInput).toHaveAttribute('aria-expanded', 'false');
      await searchInput.fill('');

      // Mobile/Tablet Chapters drawer focus trap + Escape focus restoration
      const chaptersBtn = page.locator('[data-testid="docs-mobile-chapters-btn"]');
      if (await chaptersBtn.isVisible()) {
        await chaptersBtn.focus();
        await chaptersBtn.click();
        const drawer = page.locator('[data-testid="docs-mobile-chapters-drawer"]');
        await expect(drawer).toBeVisible();
        const activeInsideDrawer = await page.evaluate(() => {
          const d = document.querySelector('[data-testid="docs-mobile-chapters-drawer"]');
          return Boolean(d?.contains(document.activeElement));
        });
        expect(activeInsideDrawer).toBe(true);
        await page.keyboard.press('Escape');
        await expect(drawer).toBeHidden();
        await expect(chaptersBtn).toBeFocused();
      }

      // Heading anchor target size >= 24x24px (>= 44x44px on coarse pointer projects)
      const firstAnchor = page.locator('.kb-doc-anchor-link').first();
      await firstAnchor.scrollIntoViewIfNeeded();
      const anchorBox = await firstAnchor.boundingBox();
      const minAnchor = testInfo.project.name === 'desktop' ? 24 : 44;
      expect(anchorBox?.width ?? 0).toBeGreaterThanOrEqual(minAnchor);
      expect(anchorBox?.height ?? 0).toBeGreaterThanOrEqual(minAnchor);

      // Unconditional check of first doc image eager load + explicit width/height/decoding + screenshot
      const firstImg = page.locator('img.kb-doc-image').first();
      await firstImg.scrollIntoViewIfNeeded();
      await expect(firstImg).toBeVisible();
      await expect(firstImg).toHaveAttribute('loading', 'eager');
      await expect(firstImg).toHaveAttribute('decoding', 'async');
      await firstImg.evaluate(async (img: HTMLImageElement) => {
        if (!img.complete) {
          await new Promise<void>((resolve) => {
            img.addEventListener(
              'load',
              () => {
                resolve();
              },
              { once: true },
            );
            img.addEventListener(
              'error',
              () => {
                resolve();
              },
              { once: true },
            );
          });
        }
      });
      const imgMetrics = await firstImg.evaluate((img: HTMLImageElement) => ({
        attrW: Number(img.getAttribute('width') ?? 0),
        attrH: Number(img.getAttribute('height') ?? 0),
        naturalWidth: img.naturalWidth,
      }));
      expect(imgMetrics.attrW).toBeGreaterThan(0);
      expect(imgMetrics.attrH).toBeGreaterThan(0);
      expect(imgMetrics.naturalWidth).toBeGreaterThan(0);

      await page.mouse.move(0, 0);
      await page.waitForTimeout(50);
      await annotatedScreenshot(page, testInfo, {
        name: `${imgIdx}-docs-image-rendered-${theme}`,
        annotations: [
          {
            selector: 'img.kb-doc-image',
            label: `Eager doc image (${String(imgMetrics.attrW)}x${String(imgMetrics.attrH)} attrs, async)`,
            badgeOffset: { dx: 0, dy: -22 },
          },
        ],
      });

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

    test(`${idxPrefix}c: /docs/feature-comparison (${theme}) - table scope="col", region ARIA, non-tabbable status tokens, disclosure chevron, hover contrast & CLS stability`, async ({
      page,
    }, testInfo) => {
      await installClsObserver(page);
      await mockApi(page, getDocsMocks());
      await page.goto('/docs/feature-comparison');
      await page.waitForSelector('[data-testid="docs-center-page"]', { state: 'visible' });
      await applyTheme(page, theme);

      const clsMetrics = await readClsMetrics(page);
      testInfo.annotations.push({
        type: 'cls',
        description: JSON.stringify({
          route: '/docs/feature-comparison',
          theme,
          viewport: testInfo.project.name,
          ...clsMetrics,
        }),
      });
      expect(clsMetrics.cls).toBeLessThanOrEqual(0.05);

      await expect(page.locator('h1')).toHaveCount(1);

      const statusLegend = page.locator('.kb-doc-status-legend').first();
      await expect(statusLegend).toBeVisible();
      const summaryEl = statusLegend.locator('summary');
      await expect(summaryEl).toContainText('Status symbol legend');

      // Verify explicit ::before chevron disclosure triangle exists
      const chevronMetrics = await summaryEl.evaluate((el) => {
        const before = getComputedStyle(el, '::before');
        return {
          borderLeftWidth: parseFloat(before.borderLeftWidth || '0'),
          display: before.display,
        };
      });
      expect(chevronMetrics.borderLeftWidth).toBeGreaterThan(0);
      expect(chevronMetrics.display).not.toBe('none');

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
      await expect(firstStatusToken).not.toHaveAttribute('data-tooltip');
      const tokenBox = await firstStatusToken.boundingBox();
      expect(tokenBox?.width ?? 0).toBeGreaterThanOrEqual(24);
      expect(tokenBox?.height ?? 0).toBeGreaterThanOrEqual(24);

      // Column 1 sticky positioning check
      const col1Sticky = await firstTh.evaluate((el) => getComputedStyle(el).position);
      expect(col1Sticky).toBe('sticky');

      // Check .kb-doc-link hover contrast >= 4.5:1 against both surface and --bg-hover
      const docLink = page.locator('.kb-doc-viewer a.kb-doc-link').first();
      if ((await docLink.count()) > 0) {
        await docLink.scrollIntoViewIfNeeded();
        await docLink.hover();
        await page.waitForTimeout(40);
        const linkColors = await docLink.evaluate((el) => ({
          fg: getComputedStyle(el).color,
          bgHover: getComputedStyle(document.documentElement).getPropertyValue('--bg-hover').trim(),
          pageBg: getComputedStyle(document.querySelector('.kb-docs-main') ?? document.body).backgroundColor,
        }));
        const ratioSurface = contrastRatio(linkColors.fg, linkColors.pageBg);
        expect(ratioSurface).toBeGreaterThanOrEqual(4.5);
        // Hover color must match --accent-text (dark: #60a5fa on #262b35 = 5.58:1)
        const probeHex = linkColors.bgHover.startsWith('#')
          ? `rgb(${String(parseInt(linkColors.bgHover.slice(1, 3), 16))}, ${String(parseInt(linkColors.bgHover.slice(3, 5), 16))}, ${String(parseInt(linkColors.bgHover.slice(5, 7), 16))})`
          : linkColors.pageBg;
        expect(contrastRatio(linkColors.fg, probeHex)).toBeGreaterThanOrEqual(4.5);
      }

      // Scroll back to legend for collapsed screenshot with visible chevron
      await statusLegend.evaluate((el) => {
        el.scrollIntoView({ behavior: 'auto', block: 'start' });
      });
      await page.mouse.move(0, 0);
      await page.waitForTimeout(50);

      expect(await scanLandmarksAndHeadings(page)).toEqual([]);
      expect(await scanAccessibleNamesAndAria(page)).toEqual([]);
      expect(
        await scanElementContrast(
          page,
          [
            'h1',
            'h2',
            'th',
            'td',
            'p',
            'a.kb-doc-link',
            '.kb-docs-nav-link',
            '.kb-docs-toc-link',
            '.kb-doc-status-legend__summary',
          ],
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
            label: 'Single-tab-stop Status Symbol Legend (chevron)',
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

      // Expand legend, assert <dl> visible + chevron rotated, and capture expanded legend screenshot
      await summaryEl.click();
      await expect(statusLegend.locator('dl.kb-doc-status-legend__list')).toBeVisible();
      const openTransform = await summaryEl.evaluate((el) => getComputedStyle(el, '::before').transform);
      expect(openTransform).not.toBe('none');
      await page.mouse.move(0, 0);
      await page.waitForTimeout(50);

      await annotatedScreenshot(page, testInfo, {
        name: `${legendIdx}-docs-legend-expanded-${theme}`,
        annotations: [
          {
            selector: '.kb-doc-status-legend[open]',
            label: `Expanded Status Legend (${theme})`,
            badgeAnchor: 'right',
            badgeOffset: { dx: -26, dy: 6 },
          },
        ],
      });
    });

    test(`${idxPrefix}d: /docs/markdown-editor-diagrams-and-ai-autocomplete (${theme}) - Mermaid expand pill & CLS`, async ({
      page,
    }, testInfo) => {
      await installClsObserver(page);
      await mockApi(page, getDocsMocks());
      await page.goto('/docs/markdown-editor-diagrams-and-ai-autocomplete');
      await page.waitForSelector('[data-testid="docs-center-page"]', { state: 'visible' });
      await applyTheme(page, theme);

      const mermaidHint = page.locator('[data-testid="mermaid-block-tap-hint"]').first();
      await mermaidHint.scrollIntoViewIfNeeded();
      await expect(mermaidHint).toBeVisible({ timeout: 10000 });

      const hintBox = await mermaidHint.boundingBox();
      const controlsBox = await page.locator('.media-viewport__controls').first().boundingBox();
      if (hintBox && controlsBox) {
        expect(hintBox.y + hintBox.height).toBeLessThanOrEqual(controlsBox.y);
      }

      const clsMetrics = await readClsMetrics(page);
      testInfo.annotations.push({
        type: 'cls',
        description: JSON.stringify({
          route: '/docs/markdown-editor-diagrams-and-ai-autocomplete',
          theme,
          viewport: testInfo.project.name,
          ...clsMetrics,
        }),
      });
      expect(clsMetrics.cls).toBeLessThanOrEqual(0.05);

      await page.mouse.move(0, 0);
      await page.waitForTimeout(60);

      await annotatedScreenshot(page, testInfo, {
        name: `${mermaidIdx}-docs-mermaid-diagram-${theme}`,
        annotations: [
          {
            selector: '[data-testid="mermaid-block-tap-hint"]',
            label: `Mermaid expand pill (${theme}, no overlap)`,
            badgeAnchor: 'right',
            badgeOffset: { dx: -10, dy: -22 },
          },
        ],
      });
    });
  }

  test('prefers-color-scheme: dark media query renders high-contrast dark theme without data-theme attr', async ({
    page,
  }) => {
    await page.emulateMedia({ colorScheme: 'dark' });
    await mockApi(page, getUnauthLoginMocks());
    await page.goto('/login');
    await page.waitForSelector('[data-testid="login-page"]', { state: 'visible' });
    const themeState = await page.evaluate(() => ({
      dataTheme: document.documentElement.getAttribute('data-theme'),
      bgCanvas: getComputedStyle(document.body).backgroundColor,
    }));
    expect(themeState.bgCanvas).not.toBe('rgb(255, 255, 255)');
    expect(await scanElementContrast(page, ['h1', 'p', 'button', 'label'], '#main')).toEqual([]);
  });
});
