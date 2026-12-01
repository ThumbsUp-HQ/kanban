// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.
/** Zero-mock Playwright capture for KAN-576: Workspace Switcher for WORKSPACE_ADMIN vs SERVER_ADMIN. */
import fs from 'node:fs';
import path from 'node:path';

let chromium;
try {
  ({ chromium } = await import(path.resolve('kanban/web/node_modules/@playwright/test/index.mjs')));
} catch {
  ({ chromium } = await import('@playwright/test'));
}

const PORT = process.env.KAN576_PORT || '18576';
const BASE = `http://127.0.0.1:${PORT}`;
const OUT = path.resolve('docs/qa/KAN-576/screenshots');
fs.mkdirSync(OUT, { recursive: true });

const ROLES = [
  { id: 'workspace-admin', cookie: process.env.KAN576_WA_COOKIE, csrf: process.env.KAN576_WA_CSRF, expectCreate: false },
  { id: 'server-admin', cookie: process.env.KAN576_SA_COOKIE, csrf: process.env.KAN576_SA_CSRF, expectCreate: true },
];
const VIEWS = [
  { name: '1440x900-light', width: 1440, height: 900, theme: 'light', mobile: false },
  { name: '1440x900-dark', width: 1440, height: 900, theme: 'dark', mobile: false },
  { name: '390x844-mobile', width: 390, height: 844, theme: 'light', mobile: true },
];

const browser = await chromium.launch({ headless: true });
try {
  for (const role of ROLES) {
    for (const v of VIEWS) {
      const ctx = await browser.newContext({
        viewport: { width: v.width, height: v.height },
        colorScheme: v.theme,
      });
      await ctx.addCookies([
        { name: 'kb_session', value: role.cookie, url: `${BASE}/`, httpOnly: true, sameSite: 'Lax' },
        { name: 'kb_csrf', value: role.csrf, url: `${BASE}/`, sameSite: 'Lax' },
      ]);
      const page = await ctx.newPage();
      await page.goto(`${BASE}/`, { waitUntil: 'networkidle' });
      await page.evaluate((t) => {
        document.documentElement.dataset.theme = t;
        localStorage.setItem('theme', t);
      }, v.theme);
      if (v.mobile) {
        await page.getByRole('button', { name: 'Open navigation' }).click();
      }
      await page.getByTestId('sidebar-workspace-switcher-btn').click();
      await page.getByTestId('sidebar-workspace-dropdown').waitFor({ state: 'visible', timeout: 15000 });
      const createCount = await page.getByTestId('sidebar-workspace-create-option').count();
      const settingsCount = await page.getByTestId('sidebar-workspace-settings-option').count();
      const engineeringRows = await page.getByTestId('sidebar-workspace-dropdown').getByText('Engineering', { exact: true }).count();
      console.log(`[${role.id} ${v.name}] create=${createCount} settings=${settingsCount} engineeringRows=${engineeringRows}`);
      if ((createCount > 0) !== role.expectCreate) {
        throw new Error(`${role.id}: create option visibility mismatch (${createCount})`);
      }
      if (settingsCount === 0) {
        throw new Error(`${role.id}: Workspace Settings missing`);
      }
      if (engineeringRows !== 1) {
        throw new Error(`${role.id}: duplicate workspace rows (${engineeringRows})`);
      }
      await page.screenshot({ path: path.join(OUT, `${role.id}-${v.name}.png`) });
      await ctx.close();
    }
  }
} finally {
  await browser.close();
}
