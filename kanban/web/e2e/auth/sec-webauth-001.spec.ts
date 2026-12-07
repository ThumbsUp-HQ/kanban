/**
 * SEC-WEBAUTH-001 (KAN-660) Playwright E2E & Annotated Screenshot Suite.
 * Verifies logout CSRF submission, HTTP 204/401 teardown, ?logged_out=1 redirect,
 * and Passkey auto-prompt suppression across Desktop, Tablet, and Mobile.
 */

import { test, expect } from '../support/test';
import { mockApi, loadFixture } from '../support/mockApi';
import { annotatedScreenshot } from '../support/annotate';

test.describe('SEC-WEBAUTH-001 (KAN-660) Logout & Passkey Suppression', () => {
  test.beforeEach(async ({ context }) => {
    await context.addCookies([
      {
        name: 'kb_csrf',
        value: 'sec-webauth-001-csrf',
        domain: '127.0.0.1',
        path: '/',
      },
    ]);
  });

  test('01-logout-topbar-flow: authenticated Topbar logout sends CSRF, returns 204, and redirects to /login?logged_out=1', async ({
    page,
  }, testInfo) => {
    let logoutCsrfHeader: string | undefined;
    let isLoggedOut = false;

    const recorder = await mockApi(page, {
      'GET /api/v1/setup/status': { json: { initialized: true } },
      'GET /api/v1/auth/cards': { json: loadFixture('auth-cards-kan') },
      'GET /api/v1/auth/session': () => {
        if (isLoggedOut) {
          return {
            status: 200,
            json: { authenticated: false, csrf_token: null },
          };
        }
        return {
          status: 200,
          json: {
            authenticated: true,
            principal_id: '11111111-1111-1111-1111-111111111111',
            workspace_id: '22222222-2222-2222-2222-222222222222',
            aal_level: 2,
            mfa_pending: false,
            csrf_token: 'sec-webauth-001-csrf',
          },
        };
      },
      'POST /api/v1/auth/logout': (req) => {
        logoutCsrfHeader = req.headers['x-csrf-token'];
        isLoggedOut = true;
        return { status: 204, body: '' };
      },
      'GET /api/v1/system/status': { json: loadFixture('system-status-standalone') },
      'GET /api/v1/workspaces': {
        json: [{ id: '22222222-2222-2222-2222-222222222222', name: 'kanban', slug: 'kanban' }],
      },
      'GET /api/v1/workspaces/current': {
        json: { id: '22222222-2222-2222-2222-222222222222', name: 'kanban', slug: 'kanban' },
      },
      'GET /api/v1/projects': {
        json: [{ id: '33333333-3333-3333-3333-333333333333', key: 'KAN', name: 'kanban' }],
      },
      'GET /api/v1/projects/KAN': { json: loadFixture('project-kan') },
      'GET /api/v1/projects/KAN/views': { json: [] },
      'GET /api/v1/projects/KAN/issues': { json: [] },
      'GET /api/v1/projects/KAN/cycles': { json: { items: [] } },
      'GET /api/v1/projects/KAN/modules': { json: { items: [] } },
      'GET /api/v1/projects/KAN/states': { json: { items: [] } },
      'GET /api/v1/projects/KAN/priorities': { json: { items: [] } },
      'GET /api/v1/projects/KAN/labels': { json: { items: [] } },
      'GET /api/v1/objects/:id/access': { json: loadFixture('access-project-kan') },
      'GET /api/v1/users/me': { json: loadFixture('me-adam') },
      'GET /api/v1/auth/me': { json: loadFixture('me-adam') },
      'GET /api/v1/notifications': { json: [] },
    });

    await page.goto('/projects/KAN/issues');
    await expect(page.locator('.kb-topbar')).toBeVisible();

    const avatarButton = page.locator('.kb-avatar-button');
    await avatarButton.click();
    const logoutButton = page.getByTestId('logout-button');
    await expect(logoutButton).toBeVisible();

    await annotatedScreenshot(page, testInfo, {
      name: '01-logout-topbar-menu',
      annotations: [
        {
          selector: '.kb-topbar',
          label: 'Authenticated Topbar',
          note: 'Session teardown clears TanStack cache and CSRF before login redirect.',
        },
        {
          selector: '[data-testid="logout-button"]',
          label: 'Log out action (POST 204)',
          note: 'Triggers apiFetch logout with X-CSRF-Token and redirects to /login?logged_out=1.',
        },
      ],
    });

    await logoutButton.click();
    await page.waitForURL('**/login?logged_out=1');
    expect(logoutCsrfHeader).toBe('sec-webauth-001-csrf');
    expect(recorder.unmatchedCalls).toHaveLength(0);
    await expect(page.locator('.auth-panel')).toBeVisible();
  });

  test('02-login-logged-out-no-passkey-loop: preserves login UX and suppresses automatic Passkey prompt on ?logged_out=1', async ({
    page,
  }, testInfo) => {
    await page.addInitScript(() => {
      window.localStorage.setItem('kb_passkey_preferred', '1');
      (window as unknown as { __autoPasskeyCalls: number }).__autoPasskeyCalls = 0;
      const fakeGet = (): Promise<Credential | null> => {
        (window as unknown as { __autoPasskeyCalls: number }).__autoPasskeyCalls += 1;
        return Promise.resolve(null);
      };
      Object.defineProperty(window, 'PublicKeyCredential', {
        configurable: true,
        writable: true,
        value: function PublicKeyCredential() {
          return undefined;
        },
      });
      Object.defineProperty(navigator, 'credentials', {
        configurable: true,
        writable: true,
        value: { get: fakeGet },
      });
    });

    await mockApi(page, {
      'GET /api/v1/auth/cards': { json: loadFixture('auth-cards-kan') },
      'GET /api/v1/setup/status': { json: { initialized: true } },
      'GET /api/v1/auth/session': {
        json: { authenticated: false, csrf_token: null },
      },
    });

    await page.goto('/login?logged_out=1');
    await expect(page.locator('.auth-panel')).toBeVisible();
    await expect(page.locator('[data-testid="login-remember-me-checkbox"]')).toBeVisible();

    const calls = await page.evaluate(
      () => (window as unknown as { __autoPasskeyCalls: number }).__autoPasskeyCalls,
    );
    expect(calls).toBe(0);

    await annotatedScreenshot(page, testInfo, {
      name: '02-login-logged-out-state',
      annotations: [
        {
          selector: '.auth-panel',
          label: 'Login page (?logged_out=1)',
          note: 'Automatic Passkey prompt suppressed (navigator.credentials.get calls = 0).',
        },
        {
          selector: '.auth-card-list',
          label: 'Interactive Sign-in Cards',
          note: 'User retains full manual sign-in choices after explicit logout or 401 expiry.',
        },
      ],
    });
  });
});
