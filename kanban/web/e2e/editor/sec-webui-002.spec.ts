/**
 * SEC-WEBUI-002 (KAN-694) Playwright E2E & Annotated Screenshot Suite.
 * Verifies preserved safe SVG blob rendering (with local gradient url(#id))
 * and fail-closed SVG_USE_CYCLE rejection of duplicate-ID / direct <use>-to-<use> chains
 * across Desktop (1440x900), Tablet (1024x768), and Mobile (390x844).
 */

import { test, expect } from '../support/test';
import { mockApi, loadFixture } from '../support/mockApi';
import { annotatedScreenshot } from '../support/annotate';

test.describe('SEC-WEBUI-002 (KAN-694) Safe SVG DAG Hardening', () => {
  test('01-safe-svg-story-viewport: preserves gradient url(#id) & sandboxed blob SVG rendering', async ({
    page,
  }, testInfo) => {
    const response = await page.goto('/__dev/media');
    expect(response?.status()).toBe(200);
    await expect(page.locator('[data-testid="media-story"]')).toBeVisible();

    const img = page.locator('[data-testid="story-svg-viewport-img"]');
    await expect(img).toBeVisible();
    await expect(img).toHaveAttribute('src', /^blob:/);
    await expect(page.locator('[data-testid="story-svg-viewport"] svg')).toHaveCount(0);

    await annotatedScreenshot(page, testInfo, {
      name: '01-safe-svg-story-viewport',
      annotations: [
        {
          selector: '[data-testid="story-svg-viewport-img"]',
          label: 'Preserved Local Gradient SVG',
          note: 'Valid url(#g1) fill renders cleanly via sandboxed blob: URL (zero inline <svg>).',
        },
        {
          selector: '[data-testid="story-svg-viewport-controls"]',
          label: 'Media Viewport Controls',
          note: 'Contrast backdrop and zoom controls preserved identically.',
        },
      ],
    });
  });

  test('02-fenced-svg-hostile-rejected: renders valid SVG and rejects direct <use>-to-<use> cycle fail-closed', async ({
    page,
    context,
  }, testInfo) => {
    await context.addCookies([
      {
        name: 'kb_csrf',
        value: 'sec-webui-002-csrf',
        domain: '127.0.0.1',
        path: '/',
      },
    ]);

    const markdownBody = [
      '# Vector Diagram Security Verification',
      '',
      '```svg',
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 60">',
      '  <defs><linearGradient id="g1"><stop offset="0%" stop-color="#2563eb"/></linearGradient></defs>',
      '  <rect x="4" y="4" width="172" height="52" rx="8" fill="url(#g1)"/>',
      '</svg>',
      '```',
      '',
      '```svg',
      '<svg xmlns="http://www.w3.org/2000/svg">',
      '  <use id="u1" href="#u2" />',
      '  <use id="u2" href="#u1" />',
      '</svg>',
      '```',
    ].join('\n');

    await mockApi(page, {
      'GET /api/v1/setup/status': { json: { initialized: true } },
      'GET /api/v1/auth/session': {
        json: {
          authenticated: true,
          principal_id: '11111111-1111-1111-1111-111111111111',
          workspace_id: '22222222-2222-2222-2222-222222222222',
          aal_level: 2,
          mfa_pending: false,
          csrf_token: 'sec-webui-002-csrf',
        },
      },
      'GET /api/v1/auth/me': loadFixture('me-adam'),
      'GET /api/v1/me': loadFixture('me-adam'),
      'GET /api/v1/users/me': loadFixture('me-adam'),
      'GET /api/v1/notifications': { json: [] },
      'GET /api/v1/system/status': loadFixture('system-status-prod'),
      'GET /api/v1/workspaces': {
        json: [{ id: '22222222-2222-2222-2222-222222222222', name: 'kanban', slug: 'kanban' }],
      },
      'GET /api/v1/workspaces/current': {
        json: { id: '22222222-2222-2222-2222-222222222222', name: 'kanban', slug: 'kanban' },
      },
      'GET /api/v1/projects': {
        json: [{ id: '33333333-3333-3333-3333-333333333333', key: 'KAN', name: 'kanban' }],
      },
      'GET /api/v1/objects/:objectId/access': loadFixture('access-project-kan'),
      'GET /api/v1/projects/:projectKey': loadFixture('project-kan'),
      'GET /api/v1/projects/:projectKey/docs/tree': loadFixture('docs-tree-kan'),
      'GET /api/v1/pages/:pageId/versions': loadFixture('page-versions-auth-studio'),
      'GET /api/v1/pages/:pageId': () => {
        const fixture = loadFixture<Record<string, unknown>>('page-auth-studio');
        return {
          status: 200,
          json: {
            ...fixture,
            title: 'SVG Security Demo',
            body_markdown: markdownBody,
            capabilities: ['VIEW'],
          },
        };
      },
    });

    await page.goto('/projects/KAN/docs/page-auth-studio');
    await expect(page.locator('.docs-workspace-view')).toBeVisible();

    const safeImg = page.locator('img[src^="blob:"]').first();
    await expect(safeImg).toBeVisible();

    const rejectedBanner = page.locator('.media-airgap-placeholder', { hasText: 'SVG_USE_CYCLE' }).first();
    await expect(rejectedBanner).toBeVisible();

    await annotatedScreenshot(page, testInfo, {
      name: '02-fenced-svg-cycle-rejected',
      annotations: [
        {
          selector: 'img[src^="blob:"]',
          label: 'Safe Acyclic SVG Rendered',
          note: 'Valid local url(#g1) SVG emits sandboxed blob: image.',
        },
        {
          selector: '.media-airgap-placeholder',
          label: 'Direct <use> Cycle Blocked',
          note: 'Fail-closed SVG_USE_CYCLE banner prevents browser tab freeze/DoS.',
        },
      ],
    });
  });
});
