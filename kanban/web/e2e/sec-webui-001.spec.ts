// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { copyFileSync, mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { test, expect } from './support/test';
import { loadFixture, mockApi, type MockHandlers } from './support/mockApi';
import { annotatedScreenshot } from './support/annotate';

const SCREENSHOT_DIR = resolve(
  import.meta.dirname,
  '../../../docs/qa/KAN-663/screenshots',
);

mkdirSync(SCREENSHOT_DIR, { recursive: true });

const ISSUE_ID = '66300000-0000-7000-8000-000000000663';
const ATT_PDF_ID = '66300000-0000-7000-8000-000000000001';

function createMocks(airGapMode: boolean): MockHandlers {
  const meAdam = loadFixture('me-adam');
  const projectKan = loadFixture('project-kan');
  const baseStatus = loadFixture<Record<string, unknown>>('system-status-prod');

  const commentBody = [
    `Authorized PDF: [verified-spec.pdf](attachment://att_${ATT_PDF_ID})`,
    '',
    'Spoofed external PDF: [spoofed-invoice.pdf](https://evil.example/api/v1/media-proxy?/attachments/1234.pdf)',
    '',
    'Blocked Air-Gap image: ![tracker](https://evil.example/tracker.png)',
    '',
    'Blocked traversal: [traversal.pdf](attachment://../../api/v1/admin/keys)',
  ].join('\n');

  const issue = {
    id: ISSUE_ID,
    object_id: ISSUE_ID,
    key: 'KAN-663',
    project_key: 'KAN',
    project_name: 'Platform Core',
    summary: 'SEC-WEBUI-001 Media Resolver & Air-Gap Hardening',
    description_markdown: [
      `Attached spec: [spec-desc.pdf](attachment://att_${ATT_PDF_ID})`,
      '',
      '![airgap-desc](https://evil.example/pixel.png)',
    ].join('\n'),
    priority: {
      id: 'prio-high',
      slug: 'high',
      label: 'High',
      emoji: '⚡',
      sort_order: 2,
      sla_target: null,
    },
    state: {
      id: 'st-in-progress',
      name: 'In Progress',
      group: 'started',
    },
    archived_at: null,
    capabilities: ['VIEW', 'COMMENT', 'EDIT'],
    issue_permissions: ['issue:comment', 'field:modify_description'],
    editable_fields: ['description_markdown'],
    assignees: [],
    labels: [],
    dependencies: [],
    attachments: [],
    created_at: '2026-12-07T10:00:00Z',
    updated_at: '2026-12-07T12:00:00Z',
    etag: '"etag-kan-663"',
  };

  const commentItem = {
    id: 'cmt-663-1',
    issue_id: ISSUE_ID,
    parent_comment_id: null,
    author_id: '01930000-0000-7000-8000-000000000001',
    author: {
      id: '01930000-0000-7000-8000-000000000001',
      handle: 'adam',
      display_name: 'Adam Outler',
      is_agent: false,
    },
    body_markdown: commentBody,
    body_sha256: '0000000000000000000000000000000000000000000000000000000000000000',
    permalink: '/projects/KAN/issues/KAN-663#comment-cmt-663-1',
    created_at: '2026-12-07T12:05:00Z',
    updated_at: '2026-12-07T12:05:00Z',
    edited_at: null,
    deleted: false,
    etag: '"cmt-etag-663"',
    mentions: [],
    reactions: [],
    replies: [],
  };

  return {
    'GET /api/v1/me': { json: meAdam },
    'GET /api/v1/auth/me': { json: meAdam },
    'GET /api/v1/users/me': { json: meAdam },
    'GET /api/v1/auth/session': {
      json: { authenticated: true, aal_level: 2, csrf_token: 'test-csrf-token', user: meAdam },
    },
    'GET /api/v1/setup/status': {
      json: { initialized: true, is_initialized: true, requires_setup: false },
    },
    'GET /api/v1/system/status': {
      json: { ...baseStatus, air_gap_mode: airGapMode },
    },
    'GET /api/v1/workspaces': {
      json: {
        items: [{ id: 'ws-default', slug: 'kanban', name: '👍kanban Workspace', is_current: true }],
        active_workspace_id: 'ws-default',
      },
    },
    'GET /api/v1/notifications': { json: { items: [], unread_count: 0 } },
    'GET /api/v1/projects': { json: [projectKan] },
    'GET /api/v1/projects/KAN': { json: projectKan },
    'GET /api/v1/projects/KAN/states': {
      json: [{ id: 'st-in-progress', name: 'In Progress', group: 'started', sort_order: 2 }],
    },
    'GET /api/v1/projects/KAN/priorities': {
      json: {
        items: [{ id: 'prio-high', slug: 'high', label: 'High', emoji: '⚡', sort_order: 2 }],
      },
    },
    'GET /api/v1/projects/KAN/cycles': { json: [] },
    'GET /api/v1/projects/KAN/modules': { json: [] },
    'GET /api/v1/projects/KAN/labels': { json: [] },
    'GET /api/v1/projects/KAN/views': { json: [] },
    'GET /api/v1/projects/KAN/members': { json: [] },
    'GET /api/v1/projects/KAN/custom-fields': { json: [] },
    'GET /api/v1/issues/:id/subscription': { json: { subscribed: false, muted: false } },
    'GET /api/v1/objects/:id/canonical-url': {
      json: { canonical_url: '/projects/KAN/issues/KAN-663' },
    },
    'GET /api/v1/objects/:id/access': { json: loadFixture('access-kan-142') },
    'GET /api/v1/projects/KAN/assignee-suggestions': { json: { items: [] } },
    'GET /api/v1/projects/KAN/issues': {
      json: { items: [issue], total: 1 },
    },
    'GET /api/v1/issues/KAN-663': { json: issue },
    'GET /api/v1/issues/KAN-663/activity': {
      json: {
        tab: 'all',
        counts: { all: 1, comments: 1, history: 0, gates: 0 },
        items: [],
        next_cursor: null,
      },
    },
    'GET /api/v1/issues/KAN-663/comments': {
      json: { items: [commentItem], next_cursor: null },
    },
    [`GET /api/v1/attachments/${ATT_PDF_ID}/meta`]: {
      json: {
        byte_size: 42000,
        page_count: 3,
        blob_sha256: 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
      },
    },
  };
}

test.describe('KAN-663 / SEC-WEBUI-001 Media Security & Air-Gap E2E', () => {
  test('01-sec-webui-001-airgap-pdf-hardening: verifies valid PDF card, blocked spoof/traversal, and wired airGapMode', async ({
    page,
  }, testInfo) => {
    const project = testInfo.project.name;
    test.skip(
      project !== 'desktop' && project !== 'tablet' && project !== 'mobile',
      'Capture desktop, tablet, and mobile viewports',
    );

    const handlers = createMocks(true);
    await page.unroute('**/api/v1/**');
    await mockApi(page, handlers);

    await page.goto('/projects/KAN/issues/KAN-663');
    await expect(page.getByText('verified-spec.pdf')).toBeVisible();

    // 1. Valid attachment PDF renders trusted PdfAttachmentCard with ?download=1
    const validDownload = page.getByRole('link', { name: 'Download verified-spec.pdf' });
    await expect(validDownload).toBeVisible();
    await expect(validDownload).toHaveAttribute(
      'href',
      `/api/v1/attachments/${ATT_PDF_ID}?download=1`,
    );

    // 2. Spoofed external /media-proxy PDF link MUST NOT render PdfAttachmentCard
    await expect(page.getByRole('link', { name: 'Download spoofed-invoice.pdf' })).toHaveCount(0);
    await expect(page.getByRole('link', { name: 'spoofed-invoice.pdf' })).toBeVisible();

    // 3. Traversal attachment:// link MUST NOT render PdfAttachmentCard or download link
    await expect(page.getByRole('link', { name: 'Download traversal.pdf' })).toHaveCount(0);

    // 4. Wired airGapMode blocks external images with Air-Gap shield placeholder
    const airgapShield = page.locator('.media-airgap-placeholder').first();
    await expect(airgapShield).toBeVisible();
    await expect(airgapShield).toContainText('External image blocked in Air-Gap Local-Only Mode');
    await expect(page.locator('img[src*="evil.example"]')).toHaveCount(0);

    await airgapShield.scrollIntoViewIfNeeded();
    const outPath = await annotatedScreenshot(page, testInfo, {
      name: '01-sec-webui-001-airgap-pdf',
      annotations: [
        {
          selector: '.kb-pdf-card',
          label: '1',
          note: 'Valid internal attachment:// PDF Card (?download=1)',
        },
        {
          selector: '.media-airgap-placeholder',
          label: '2',
          note: 'Wired airGapMode blocks external image (zero fetch)',
        },
      ],
    });
    copyFileSync(outPath, resolve(SCREENSHOT_DIR, `01-sec-webui-001-${project}.png`));
  });
});
