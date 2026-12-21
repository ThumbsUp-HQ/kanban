// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Zero-Mock Playwright Visual & UX Verification for KAN-853.
 * Executes against a live FastAPI + PostgreSQL backend (process.env.KAN853_LIVE_URL).
 * Captures 1440x900 (Light/Dark), 1024x768 (Light), and 390x844 (Light) across:
 *   1. Bare /setup rescue card (<AgentQuickSetupCard variant="setup-recovery" />)
 *   2. /login quiet Tier-2 /llms.txt footer
 *   3. /docs Home onboarding hero ("Setup: Just copy it to your agent")
 *   4. /settings/profile?onboarding=password#change-password spotlight + Replace Authenticator App
 *   5. /settings/mcp?scope=project&project=GEN&onboarding=token callout + 0-keys badge + overprivileged warning
 *
 * Plain ASCII hyphens only. Zero mockApi / page.route usage.
 */

import { resolve } from 'node:path';
import { mkdirSync } from 'node:fs';
import { test, expect, type Page, type BrowserContext } from '@playwright/test';

const LIVE_URL = process.env.KAN853_LIVE_URL;
const SESSION_COOKIE = process.env.KAN853_COOKIE ?? '';
const CSRF_TOKEN = process.env.KAN853_CSRF ?? '';
const SCREENSHOT_DIR = resolve(import.meta.dirname, '../../../docs/qa/KAN-853/screenshots');

interface ViewportSpec {
  name: string;
  width: number;
  height: number;
  theme: 'light' | 'dark';
}

const VIEWPORTS: readonly ViewportSpec[] = [
  { name: 'desktop-light-1440x900', width: 1440, height: 900, theme: 'light' },
  { name: 'desktop-dark-1440x900', width: 1440, height: 900, theme: 'dark' },
  { name: 'tablet-light-1024x768', width: 1024, height: 768, theme: 'light' },
  { name: 'mobile-light-390x844', width: 390, height: 844, theme: 'light' },
];

async function applyTheme(page: Page, theme: 'light' | 'dark'): Promise<void> {
  await page.evaluate((t: string) => {
    localStorage.setItem('kb:theme', t);
    localStorage.setItem('kb.theme', t);
    document.documentElement.dataset.theme = t;
    document.documentElement.setAttribute('data-theme', t);
  }, theme);
  await page.waitForTimeout(150);
}

async function assertCleanViewport(page: Page, label: string): Promise<void> {
  const overflow = await page.evaluate(() => {
    const doc = document.documentElement;
    return {
      scrollWidth: doc.scrollWidth,
      clientWidth: doc.clientWidth,
    };
  });
  expect(
    overflow.scrollWidth,
    `${label}: horizontal overflow ${String(overflow.scrollWidth)} > ${String(overflow.clientWidth)}`,
  ).toBeLessThanOrEqual(overflow.clientWidth);
}

async function attachAuthCookies(context: BrowserContext, origin: string): Promise<void> {
  const parsed = new URL(origin);
  await context.addCookies([
    {
      name: 'kb_session',
      value: SESSION_COOKIE,
      domain: parsed.hostname,
      path: '/',
      httpOnly: true,
      sameSite: 'Lax',
    },
    {
      name: 'kb_csrf',
      value: CSRF_TOKEN,
      domain: parsed.hostname,
      path: '/',
      sameSite: 'Lax',
    },
  ]);
}

test.describe('KAN-853 Zero-Mock Agent Onboarding UX Verification', () => {
  test.skip(!LIVE_URL, 'Set KAN853_LIVE_URL to run zero-mock live-server E2E');

  test('captures all 5 surfaces across viewports and themes with zero mocks', async ({ browser }) => {
    test.setTimeout(120000);
    if (!LIVE_URL) {
      throw new Error('Set KAN853_LIVE_URL to run zero-mock live-server E2E');
    }
    mkdirSync(SCREENSHOT_DIR, { recursive: true });
    const baseUrl = LIVE_URL;
    const pageErrors: string[] = [];

    for (const vp of VIEWPORTS) {
      // 1. Unauthenticated surfaces: /setup (bare rescue card) and /login (Tier-2 /llms.txt footer)
      const anonContext = await browser.newContext({
        viewport: { width: vp.width, height: vp.height },
      });
      const anonPage = await anonContext.newPage();
      anonPage.on('pageerror', (err) => pageErrors.push(`${vp.name}: ${err.message}`));

      await anonPage.goto(`${baseUrl}/setup`, { waitUntil: 'domcontentloaded' });
      await applyTheme(anonPage, vp.theme);
      await expect(anonPage.getByTestId('agent-quick-setup-card')).toBeVisible();
      await expect(
        anonPage.getByText('This setup link is invalid or has already been used.'),
      ).toBeVisible();
      await assertCleanViewport(anonPage, `${vp.name}-setup-agent`);
      await anonPage.screenshot({
        path: resolve(SCREENSHOT_DIR, `01-setup-bare-rescue-${vp.name}.png`),
        fullPage: true,
      });

      if (vp.name === 'desktop-light-1440x900') {
        await anonPage.getByTestId('agent-setup-tab-manual').click();
        await expect(anonPage.getByTestId('setup-manual-token-cmd')).toBeVisible();
        await anonPage.screenshot({
          path: resolve(SCREENSHOT_DIR, `01b-setup-bare-manual-tab-${vp.name}.png`),
          fullPage: true,
        });
      }

      await anonPage.goto(`${baseUrl}/login`, { waitUntil: 'domcontentloaded' });
      await applyTheme(anonPage, vp.theme);
      await expect(anonPage.getByTestId('login-agent-footer')).toBeVisible();
      await expect(anonPage.getByTestId('login-copy-llms-btn')).toBeVisible();
      await assertCleanViewport(anonPage, `${vp.name}-login`);
      await anonPage.screenshot({
        path: resolve(SCREENSHOT_DIR, `02-login-llms-footer-${vp.name}.png`),
        fullPage: true,
      });
      await anonContext.close();

      // 2. Authenticated surfaces: /docs Home, /settings/profile onboarding, /settings/mcp onboarding
      const authContext = await browser.newContext({
        viewport: { width: vp.width, height: vp.height },
      });
      await attachAuthCookies(authContext, baseUrl);
      const authPage = await authContext.newPage();
      authPage.on('pageerror', (err) => pageErrors.push(`${vp.name}-auth: ${err.message}`));

      await authPage.goto(`${baseUrl}/docs/home`, { waitUntil: 'domcontentloaded' });
      await applyTheme(authPage, vp.theme);
      const heroHeading = authPage.getByRole('heading', {
        name: 'Setup: Just copy it to your agent',
      });
      await expect(heroHeading).toBeVisible();
      await heroHeading.scrollIntoViewIfNeeded();
      await assertCleanViewport(authPage, `${vp.name}-docs-home`);
      await authPage.screenshot({
        path: resolve(SCREENSHOT_DIR, `03-docs-home-hero-${vp.name}.png`),
        fullPage: false,
      });

      await authPage.goto(
        `${baseUrl}/settings/profile?onboarding=password#change-password`,
        { waitUntil: 'domcontentloaded' },
      );
      await applyTheme(authPage, vp.theme);
      await expect(authPage.getByTestId('onboarding-password-callout')).toBeVisible();
      await expect(authPage.getByTestId('replace-totp-btn')).toBeVisible();
      await assertCleanViewport(authPage, `${vp.name}-profile-onboarding`);
      await authPage.screenshot({
        path: resolve(SCREENSHOT_DIR, `04-profile-password-custody-${vp.name}.png`),
        fullPage: true,
      });

      const replaceTotpBtn = authPage.getByTestId('replace-totp-btn');
      await replaceTotpBtn.scrollIntoViewIfNeeded();
      await authPage.screenshot({
        path: resolve(SCREENSHOT_DIR, `04b-profile-replace-totp-${vp.name}.png`),
        fullPage: false,
      });

      await authPage.goto(
        `${baseUrl}/settings/mcp?scope=project&project=GEN&onboarding=token`,
        { waitUntil: 'domcontentloaded' },
      );
      await applyTheme(authPage, vp.theme);
      await expect(authPage.getByTestId('onboarding-mcp-token-callout')).toBeVisible();
      await expect(authPage.getByTestId('onboarding-zero-keys-badge')).toBeVisible();
      await assertCleanViewport(authPage, `${vp.name}-mcp-onboarding`);
      await authPage.screenshot({
        path: resolve(SCREENSHOT_DIR, `05-mcp-token-custody-${vp.name}.png`),
        fullPage: true,
      });

      if (vp.name === 'desktop-light-1440x900' || vp.name === 'desktop-dark-1440x900') {
        await authPage.getByTestId('onboarding-quick-mint-btn').click();
        await expect(authPage.getByTestId('mint-modal-card')).toBeVisible();
        await authPage.getByTestId('advanced-capability-restrictions-toggle').click();
        await authPage.getByTestId('cap-bit-64').click();
        const overprivWarning = authPage.getByTestId('mint-overprivileged-agent-warning');
        await expect(overprivWarning).toBeVisible();
        await authPage.evaluate(() => {
          const modal = document.querySelector('[data-testid="mint-modal-card"]');
          if (modal) modal.scrollTop = modal.scrollHeight;
        });
        await expect(overprivWarning).toBeInViewport();
        await authPage.screenshot({
          path: resolve(SCREENSHOT_DIR, `06-mcp-mint-overprivileged-warning-${vp.name}.png`),
          fullPage: false,
        });
      }

      await authContext.close();
    }

    expect(pageErrors).toEqual([]);
  });
});
