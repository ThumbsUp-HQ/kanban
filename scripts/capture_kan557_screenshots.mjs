// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.
/**
 * Zero-Mock Playwright screenshot capture script for KAN-557.
 * Captures 5-viewport + pass/fail light/dark states of AgentValidationModal
 * against the live Kanban backend with real PostgreSQL and real HTTP streaming.
 */

import fs from 'node:fs';
import path from 'node:path';

let chromium;
try {
  const localPlaywright = path.resolve('kanban/web/node_modules/@playwright/test/index.mjs');
  ({ chromium } = await import(localPlaywright));
} catch {
  try {
    ({ chromium } = await import('playwright'));
  } catch {
    ({ chromium } = await import('@playwright/test'));
  }
}

const PORT = process.env.KAN557_PORT || '18557';
const BASE_URL = `http://127.0.0.1:${PORT}`;
const COOKIE_VAL = process.env.KAN557_COOKIE || '';
const CSRF_TOKEN = process.env.KAN557_CSRF || '';
const PASS_AGENT_ID = process.env.KAN557_PASS_AGENT_ID || '';
const FAIL_AGENT_ID = process.env.KAN557_FAIL_AGENT_ID || '';

const OUT_DIR = path.resolve('docs/qa/KAN-557/screenshots');
fs.mkdirSync(OUT_DIR, { recursive: true });

async function createContext(browser, width, height, theme) {
  const context = await browser.newContext({
    viewport: { width, height },
    colorScheme: theme,
    bypassCSP: true,
  });

  if (COOKIE_VAL) {
    await context.addCookies([
      {
        name: 'kb_session',
        value: COOKIE_VAL,
        url: `http://127.0.0.1:${PORT}/`,
        httpOnly: true,
        sameSite: 'Lax',
      },
      {
        name: 'kb_csrf',
        value: CSRF_TOKEN,
        url: `http://127.0.0.1:${PORT}/`,
        httpOnly: false,
        sameSite: 'Lax',
      },
    ]);
  }
  return context;
}

async function prepareTheme(page, theme) {
  await page.evaluate((t) => {
    document.documentElement.dataset.theme = t;
    localStorage.setItem('theme', t);
  }, theme);
  await page.waitForTimeout(200);
}

async function captureValidationModal(page, agentId, filename, expectedText) {
  const btn = page.locator(`[data-testid="validate-agent-btn-${agentId}"]`);
  await btn.waitFor({ state: 'visible', timeout: 15000 });
  await btn.click();

  const badge = page.locator('[data-testid="validation-verdict-badge"]');
  await badge.waitFor({ state: 'visible', timeout: 15000 });
  const badgeText = await badge.textContent();
  if (!badgeText || !badgeText.includes(expectedText)) {
    throw new Error(`Expected badge to contain "${expectedText}", got "${badgeText}"`);
  }
  await page.waitForTimeout(250);
  await page.screenshot({ path: path.join(OUT_DIR, filename), fullPage: false });
  console.log(`[Captured] ${filename} (${badgeText.trim()})`);

  const closeBtn = page.locator('[data-testid="dismiss-validation-btn"]');
  await closeBtn.click();
  await page.locator('[data-testid="agent-validation-modal"]').waitFor({ state: 'hidden', timeout: 5000 });
}

const CAPTURES = [
  {
    filename: 'desktop-pass-light-1440x900.png',
    width: 1440,
    height: 900,
    theme: 'light',
    agentId: PASS_AGENT_ID,
    expected: 'PASS (Tool Call Verified)',
  },
  {
    filename: 'desktop-pass-dark-1440x900.png',
    width: 1440,
    height: 900,
    theme: 'dark',
    agentId: PASS_AGENT_ID,
    expected: 'PASS (Tool Call Verified)',
  },
  {
    filename: 'desktop-fail-tool-not-called-light-1440x900.png',
    width: 1440,
    height: 900,
    theme: 'light',
    agentId: FAIL_AGENT_ID,
    expected: 'FAIL (Exit 2)',
  },
  {
    filename: 'tablet-landscape-1024x768.png',
    width: 1024,
    height: 768,
    theme: 'light',
    agentId: PASS_AGENT_ID,
    expected: 'PASS (Tool Call Verified)',
  },
  {
    filename: 'tablet-portrait-768x1024.png',
    width: 768,
    height: 1024,
    theme: 'light',
    agentId: PASS_AGENT_ID,
    expected: 'PASS (Tool Call Verified)',
  },
  {
    filename: 'mobile-390x844.png',
    width: 390,
    height: 844,
    theme: 'light',
    agentId: PASS_AGENT_ID,
    expected: 'PASS (Tool Call Verified)',
  },
];

async function main() {
  console.log(`[Playwright] Launching browser against ${BASE_URL}...`);
  const browser = await chromium.launch({ headless: true });
  try {
    for (const cap of CAPTURES) {
      const context = await createContext(browser, cap.width, cap.height, cap.theme);
      const page = await context.newPage();
      await page.goto(`${BASE_URL}/workspaces/settings/agents`, { waitUntil: 'networkidle' });
      await prepareTheme(page, cap.theme);
      await captureValidationModal(page, cap.agentId, cap.filename, cap.expected);
      await context.close();
    }
  } finally {
    await browser.close();
  }
}

await main();
