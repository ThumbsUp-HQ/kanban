/**
 * SEC-WEBUI-005 (KAN-768) Playwright E2E & Multi-Viewport Annotated Screenshot Suite.
 * Verifies rich Markdown paste + sanitized SVG + Mermaid worker rendering under strict
 * Trusted Types CSP (trusted-types kanban-sanitizer kanban-worker dompurify; no 'allow-duplicates')
 * and untouched native window.Worker across Desktop (1440x900), Tablet (1024x768), and Mobile (390x844).
 */

import { test, expect } from '../support/test';
import { mockApi, loadFixture } from '../support/mockApi';
import { annotatedScreenshot } from '../support/annotate';

test.describe('SEC-WEBUI-005 (KAN-768) Trusted Types & Worker Isolation', () => {
  test('01-sec-webui-005-paste-mermaid: Mermaid worker + rich HTML paste share consolidated policies without Worker monkey-patch', async ({
    page,
  }, testInfo) => {
    const response = await page.goto('/__dev/editor');
    expect(response?.status()).toBe(200);
    await expect(page.locator('[data-testid="editor-story"]')).toBeVisible();

    const workerIsNative = await page.evaluate(() =>
      Function.prototype.toString.call(window.Worker).includes('[native code]'),
    );
    expect(workerIsNative).toBe(true);

    // 1. Load Mermaid diagrams first (exercises 'kanban-worker' + 'kanban-sanitizer')
    await page.locator('[data-testid="btn-load-mermaid"]').click();
    const mermaidImg = page.locator('.mermaid-block img[src^="blob:"]').first();
    await expect(mermaidImg).toBeVisible({ timeout: 10000 });
    await expect(page.locator('.mermaid-block svg')).toHaveCount(0);

    // Verify window.Worker remains untouched native constructor after spawning worker
    const stillNative = await page.evaluate(() =>
      Function.prototype.toString.call(window.Worker).includes('[native code]'),
    );
    expect(stillNative).toBe(true);

    // 2. Paste rich HTML in the same document context (exercises 'kanban-sanitizer' without collision)
    const editor = page.locator('[data-testid="story-editor-wysiwyg"] .ProseMirror');
    await editor.click();
    await page.keyboard.press('ControlOrMeta+End');
    await page.keyboard.press('Enter');
    await page.locator('[data-testid="btn-paste-rich-html"]').click();

    const pastedTable = page.locator('[data-testid="story-editor-wysiwyg"] table').first();
    await expect(pastedTable).toBeVisible({ timeout: 5000 });
    const pill = page.locator('[data-testid="story-editor-sanitized-pill"]');
    await expect(pill).toBeVisible();

    const secondMermaidImg = page.locator('.mermaid-block img[src^="blob:"]').last();
    await pill.scrollIntoViewIfNeeded();
    await expect(secondMermaidImg).toBeVisible();
    await annotatedScreenshot(page, testInfo, {
      name: '01-sec-webui-005-paste-mermaid',
      annotations: [
        {
          selector: '.mermaid-block:last-of-type img[src^="blob:"]',
          label: 'Mermaid via kanban-worker',
          note: 'TrustedScriptURL passed directly to native Worker (no monkey-patch)',
        },
        {
          selector: '[data-testid="story-editor-sanitized-pill"]',
          label: 'Sanitized Paste Pill',
          note: 'DOMPurify-backed kanban-sanitizer shared without policy collision',
        },
      ],
    });
  });

  test('02-sec-webui-005-svg-mermaid-docs: SafeMarkdownPreview renders fenced SVG + Mermaid under updated CSP', async ({
    page,
    context,
  }, testInfo) => {
    await context.addCookies([
      {
        name: 'kb_csrf',
        value: 'sec-webui-005-csrf',
        domain: '127.0.0.1',
        path: '/',
      },
    ]);

    const markdownBody = [
      '```svg',
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 56">',
      '  <defs><linearGradient id="g5"><stop offset="0%" stop-color="#0f766e"/><stop offset="100%" stop-color="#2563eb"/></linearGradient></defs>',
      '  <rect x="4" y="4" width="232" height="48" rx="8" fill="url(#g5)"/>',
      '  <text x="120" y="33" text-anchor="middle" fill="#ffffff" font-size="13" font-family="Inter, sans-serif">Sanitized SVG Blob</text>',
      '</svg>',
      '```',
      '',
      '```mermaid',
      'flowchart LR',
      '  CSP["Strict CSP"] --> Sanitizer["kanban-sanitizer"]',
      '  CSP --> Worker["kanban-worker"]',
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
          csrf_token: 'sec-webui-005-csrf',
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
            title: 'Trusted Types & Worker Isolation',
            body_markdown: markdownBody,
            capabilities: ['VIEW'],
          },
        };
      },
    });

    await page.goto('/projects/KAN/docs/page-auth-studio');
    await expect(page.locator('.docs-workspace-view')).toBeVisible();

    const blobImgs = page.locator('.docs-workspace-view img[src^="blob:"]');
    await expect(blobImgs).toHaveCount(2, { timeout: 10000 });
    await expect(blobImgs.nth(0)).toBeVisible();
    await expect(blobImgs.nth(1)).toBeVisible();
    await expect(page.locator('.docs-workspace-view .mermaid-block svg')).toHaveCount(0);
    await blobImgs.nth(0).scrollIntoViewIfNeeded();

    await annotatedScreenshot(page, testInfo, {
      name: '02-sec-webui-005-svg-mermaid-docs',
      annotations: [
        {
          selector: '.docs-workspace-view img[src^="blob:"]',
          label: 'Sanitized Fenced SVG',
          note: 'DOMPurify + Trusted Types kanban-sanitizer blob preview',
        },
        {
          selector: '.mermaid-block img[src^="blob:"]',
          label: 'Isolated Mermaid Diagram',
          note: 'Static worker URL validated by kanban-worker policy',
        },
      ],
    });
  });
});
