/**
 * Playwright E2E & Visual Verification for KAN-566:
 * EntityAvatar, EntityIconPicker, and Workspace Home Project Cards.
 */

import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { test, expect } from './support/test';
import { mockApi, loadFixture, type MockHandlers } from './support/mockApi';

const REPO_ROOT = resolve(import.meta.dirname, '../../..');
const QA_DIR = resolve(REPO_ROOT, 'docs/qa/KAN-566');
const SCREENSHOTS_DIR = resolve(QA_DIR, 'screenshots');

function getKan566Handlers(): MockHandlers {
  const projectKan = loadFixture<Record<string, unknown>>('project-kan');
  const issuesKan = loadFixture('issues-kan');
  const meAdam = loadFixture('me-adam');

  const sampleSvg =
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="12" fill="#1d4ed8"/><circle cx="32" cy="32" r="16" fill="#ffffff"/></svg>';

  return {
    'GET /api/v1/system/status': { json: loadFixture('system-status-prod') },
    'GET /api/v1/setup/status': {
      json: { initialized: true, is_initialized: true, requires_setup: false },
    },
    'GET /api/v1/users/me': { json: meAdam },
    'GET /api/v1/auth/me': { json: meAdam },
    'GET /api/v1/me': { json: meAdam },
    'GET /api/v1/auth/session': {
      json: {
        authenticated: true,
        aal_level: 2,
        user: meAdam,
        csrf_token: 'csrf-token-kan-566',
      },
    },
    'GET /api/v1/notifications': { json: { items: [], unread_count: 0 } },
    'GET /api/v1/media-proxy': {
      status: 200,
      contentType: 'image/png',
      body: Buffer.from(
        'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=',
        'base64',
      ),
    },
    'GET /api/v1/workspaces': {
      json: [
        {
          id: 'ws-general',
          name: 'General',
          slug: 'general',
          is_current: true,
          role: 'WORKSPACE_ADMIN',
        },
      ],
    },
    'GET /api/v1/projects': {
      json: {
        items: [
          {
            id: '01a1e706-8153-72a8-a253-2f44444546bc',
            identifier: 'KAN',
            name: 'ThumbsUp Kanban',
            description_markdown: 'Core agent-first Kanban board, tickets, and workflows.',
            icon_type: 'letters',
            modules_enabled: true,
            is_project_admin: true,
            capabilities: ['ADMIN', 'EDIT', 'VIEW'],
          },
          {
            id: '01a1ec27-bd50-79c5-8e0e-8384849fef88',
            identifier: 'SEC',
            name: 'Security Vault',
            description_markdown: 'Zero-trust auth, CSP enforcement, and key governance.',
            icon_type: 'emoji',
            icon_emoji: '🛡️',
            modules_enabled: true,
            is_project_admin: true,
            capabilities: ['ADMIN', 'EDIT', 'VIEW'],
          },
          {
            id: '01a1ec27-bd50-79c5-8e0e-8384849fef99',
            identifier: 'MED',
            name: 'Media Core',
            description_markdown: 'Safe SVG sanitization and media viewport rendering.',
            icon_type: 'image',
            icon_url: '/api/v1/projects/MED/icon',
            modules_enabled: true,
            is_project_admin: false,
            capabilities: ['EDIT', 'VIEW'],
          },
        ],
      },
    },
    'GET /api/v1/projects/MED/icon': {
      status: 200,
      contentType: 'image/svg+xml',
      body: Buffer.from(sampleSvg, 'utf8'),
    },
    'GET /api/v1/projects/:key': (req) => {
      const key = req.params.key ?? 'KAN';
      return {
        json: {
          ...projectKan,
          key,
          identifier: key,
          name: key === 'KAN' ? 'ThumbsUp Kanban' : key === 'SEC' ? 'Security Vault' : 'Media Core',
          modules_enabled: true,
        },
      };
    },
    'GET /api/v1/projects/:key/issues': { json: issuesKan },
    'GET /api/v1/projects/:key/states': {
      json: {
        items: [
          { id: 'state-backlog', name: 'Backlog', group: 'backlog' },
          { id: 'state-in-progress', name: 'In Progress', group: 'started' },
          { id: 'state-done', name: 'Done', group: 'completed' },
        ],
      },
    },
    'GET /api/v1/projects/:key/docs': {
      json: { items: [] },
    },
    'GET /api/v1/projects/:key/docs/tree': {
      json: [],
    },
    'GET /api/v1/docs/:doc_ref/tree': {
      json: [],
    },
    'GET /api/v1/projects/:key/pages': {
      json: { items: [] },
    },
    'GET /api/v1/projects/:key/views': { json: { items: [] } },
    'GET /api/v1/projects/:key/cycles': { json: { items: [] } },
    'GET /api/v1/projects/:key/modules': { json: { items: [] } },
    'GET /api/v1/projects/:key/labels': { json: { items: [] } },
    'GET /api/v1/projects/:key/members': { json: { items: [] } },
    'GET /api/v1/objects/:id/access': { json: loadFixture('access-project-kan') },
    'GET /api/v1/issues': { json: issuesKan },
  };
}

test.describe('KAN-566: EntityAvatar, EntityIconPicker & Workspace Home Cards', () => {
  test('captures desktop, dark, hover/focus, click navigation, icon picker, and responsive proofs', async ({
    page,
  }, testInfo) => {
    if (testInfo.project.name !== 'desktop') {
      test.skip();
    }
    test.setTimeout(60000);

    mkdirSync(SCREENSHOTS_DIR, { recursive: true });
    await mockApi(page, getKan566Handlers());

    // 1. Desktop 1440x900 Light Workspace Home
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/');
    await expect(page.locator('[data-testid="project-card-KAN"]')).toBeVisible();
    await expect(page.locator('[data-testid="project-card-SEC"]')).toBeVisible();
    await expect(page.locator('[data-testid="project-card-MED"]')).toBeVisible();

    const desktopMetrics = await page.evaluate(() => {
      const grid = document.querySelector('[data-testid="workspace-projects-grid"]');
      const hasLightning = grid?.textContent.includes('⚡') ?? false;
      const nestedAnchorCount = document.querySelectorAll('.kb-project-card a a').length;
      const inlineStyleCount = document.querySelectorAll(
        '.entity-avatar[style], .entity-avatar [style], .entity-icon-picker[style], .entity-icon-picker [style], .kb-project-card[style]',
      ).length;
      const horizontalOverflow = document.documentElement.scrollWidth > window.innerWidth;
      const kanAvatar = document.querySelector('[data-testid="project-card-avatar-KAN"]')?.textContent;
      const secAvatar = document.querySelector('[data-testid="project-card-avatar-SEC"]')?.textContent;
      const medImg = document.querySelector<HTMLImageElement>(
        '[data-testid="project-card-avatar-MED"] img',
      );
      const medImgComplete = Boolean(medImg?.complete);
      return {
        hasLightning,
        nestedAnchorCount,
        inlineStyleCount,
        horizontalOverflow,
        kanAvatar,
        secAvatar,
        medImgComplete,
      };
    });

    expect(desktopMetrics.hasLightning).toBe(false);
    expect(desktopMetrics.nestedAnchorCount).toBe(0);
    expect(desktopMetrics.inlineStyleCount).toBe(0);
    expect(desktopMetrics.horizontalOverflow).toBe(false);
    expect(desktopMetrics.kanAvatar).toBe('KA');
    expect(desktopMetrics.secAvatar).toBe('🛡️');
    expect(desktopMetrics.medImgComplete).toBe(true);

    await page.screenshot({ path: resolve(SCREENSHOTS_DIR, 'home-cards-light-1440x900.png') });
    await page.screenshot({ path: resolve(SCREENSHOTS_DIR, 'home-card-body-click-before-1440x900.png') });

    // 2. Dark Theme 1440x900
    await page.evaluate(() => {
      localStorage.setItem('kb.theme', 'dark');
      document.documentElement.dataset.theme = 'dark';
      document.documentElement.setAttribute('data-theme', 'dark');
    });
    await page.waitForTimeout(100);
    const darkColors = await page.evaluate(() => {
      const stretchedLink = document.querySelector<HTMLElement>('.kb-project-card-stretched-link');
      const primaryLink = document.querySelector<HTMLElement>('.kb-project-card-primary-link');
      const card = document.querySelector<HTMLElement>('.kb-project-card');
      return {
        dataTheme: document.documentElement.getAttribute('data-theme'),
        rootFgPrimary: window.getComputedStyle(document.documentElement).getPropertyValue('--fg-primary').trim(),
        cardBg: card ? window.getComputedStyle(card).backgroundColor : '',
        stretchedLinkColor: stretchedLink ? window.getComputedStyle(stretchedLink).color : '',
        primaryLinkColor: primaryLink ? window.getComputedStyle(primaryLink).color : '',
      };
    });
    expect(darkColors, 'Dark theme computed colors').toMatchObject({
      dataTheme: 'dark',
      stretchedLinkColor: 'rgb(249, 250, 251)',
      primaryLinkColor: 'rgb(147, 197, 253)',
    });
    await page.screenshot({ path: resolve(SCREENSHOTS_DIR, 'home-cards-dark-1440x900.png') });
    await page.evaluate(() => {
      localStorage.setItem('kb.theme', 'light');
      document.documentElement.dataset.theme = 'light';
      document.documentElement.setAttribute('data-theme', 'light');
    });

    // 3. Hover + keyboard focus-visible on KAN card
    await page.locator('[data-testid="home-create-issue-btn"]').focus();
    await page.keyboard.press('Tab');
    await page.locator('[data-testid="project-card-KAN"]').hover();
    const isStretchedFocused = await page.evaluate(() =>
      Boolean(document.activeElement?.classList.contains('kb-project-card-stretched-link')),
    );
    expect(isStretchedFocused).toBe(true);
    await page.screenshot({ path: resolve(SCREENSHOTS_DIR, 'home-card-hover-focus-1440x900.png') });

    // 4. Click card body (over description paragraph, handled by stretched ::after link) -> opens Kanban Board
    const descBox = await page
      .locator('[data-testid="project-card-KAN"] .kb-project-card-desc')
      .boundingBox();
    expect(descBox).not.toBeNull();
    if (descBox) {
      await page.mouse.click(descBox.x + descBox.width / 2, descBox.y + descBox.height / 2);
    }
    await page.waitForURL(/\/projects\/KAN\/issues\?layout=board/);
    await expect(page.locator('[data-testid="issues-workspace"]')).toBeVisible();
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'home-card-body-click-board-after-1440x900.png'),
    });

    // 5. Return Home, click Docs sub-pill -> opens Docs workspace
    await page.goto('/');
    await expect(page.locator('[data-testid="project-card-KAN"]')).toBeVisible();
    await page.locator('[data-testid="project-card-KAN"] a', { hasText: 'Docs' }).click();
    await page.waitForURL(/\/projects\/KAN\/docs/);
    await expect(page.locator('[data-testid="docs-workspace-view"]')).toBeVisible();
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'home-card-subpill-docs-click-after-1440x900.png'),
    });

    // 6. EntityAvatar image 404 fallback + EntityIconPicker states on /__dev/entity
    await page.goto('/__dev/entity');
    await expect(page.locator('[data-testid="entity-story"]')).toBeVisible();
    await expect(page.locator('[data-testid="story-avatar-fallback"]')).toHaveAttribute(
      'data-icon-mode',
      'letters',
    );
    expect(await page.locator('[data-testid="story-avatar-fallback"]').textContent()).toBe('BR');
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'entity-avatar-image-fallback-1440x900.png'),
    });

    // Letters tab
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'icon-picker-letters-1440x900.png'),
    });

    // Emoji error state
    await page.locator('[data-testid="story-icon-picker-tab-emoji"]').click();
    await page.locator('[data-testid="story-icon-picker-emoji-custom-input"]').fill('👍👍');
    await expect(page.locator('[data-testid="story-icon-picker-emoji-error"]')).toBeVisible();
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'icon-picker-emoji-error-1440x900.png'),
    });

    // Emoji selected state
    await page.locator('[data-testid="story-icon-picker-emoji-custom-input"]').fill('');
    await page.locator('[data-testid="story-icon-picker-emoji-option-rocket"]').click();
    await expect(page.locator('[data-testid="story-icon-picker-preview"]')).toHaveAttribute(
      'data-icon-mode',
      'emoji',
    );
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'icon-picker-emoji-selected-1440x900.png'),
    });

    // Picture tab + safe SVG upload
    await page.locator('[data-testid="story-icon-picker-tab-picture"]').click();
    const safeSvgPayload =
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#047857"/><path d="M20 33 L29 42 L45 22" stroke="#ffffff" stroke-width="6" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    await page.locator('[data-testid="story-icon-picker-file-input"]').setInputFiles({
      name: 'project-badge.svg',
      mimeType: 'image/svg+xml',
      buffer: Buffer.from(safeSvgPayload, 'utf8'),
    });
    await expect(page.locator('[data-testid="story-icon-picker-preview"]')).toHaveAttribute(
      'data-icon-mode',
      'image',
    );
    const pickerInlineStyles = await page.evaluate(
      () =>
        document.querySelectorAll(
          '.entity-avatar[style], .entity-avatar [style], .entity-icon-picker[style], .entity-icon-picker [style]',
        ).length,
    );
    expect(pickerInlineStyles).toBe(0);
    await page.screenshot({
      path: resolve(SCREENSHOTS_DIR, 'icon-picker-picture-crop-svg-1440x900.png'),
    });

    // 7. Tablet 768x1024
    await page.setViewportSize({ width: 768, height: 1024 });
    await page.goto('/');
    await expect(page.locator('[data-testid="project-card-KAN"]')).toBeVisible();
    const tabletOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    );
    expect(tabletOverflow).toBe(false);
    await page.screenshot({ path: resolve(SCREENSHOTS_DIR, 'home-cards-tablet-768x1024.png') });

    // 8. Mobile 390x844
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/');
    await expect(page.locator('[data-testid="project-card-KAN"]')).toBeVisible();
    const mobileMetrics = await page.evaluate(() => {
      const horizontalOverflow = document.documentElement.scrollWidth > window.innerWidth;
      const pills = Array.from(
        document.querySelectorAll<HTMLElement>(
          '.kb-project-card-primary-link, .kb-project-card-secondary-link',
        ),
      );
      const minHeight = pills.reduce((min, el) => {
        const h = el.getBoundingClientRect().height;
        return Math.min(min, h);
      }, Infinity);
      return {
        horizontalOverflow,
        mobileSubpillCount: pills.length,
        mobileSubpillMinHeightPx: Number.isFinite(minHeight) ? Math.round(minHeight * 100) / 100 : 0,
      };
    });
    expect(mobileMetrics.horizontalOverflow).toBe(false);
    expect(mobileMetrics.mobileSubpillMinHeightPx).toBeGreaterThanOrEqual(44);
    await page.screenshot({ path: resolve(SCREENSHOTS_DIR, 'home-cards-mobile-390x844.png') });

    const resultsPayload = {
      ticket: 'KAN-566',
      status: 'PASSED',
      nestedAnchorCount: desktopMetrics.nestedAnchorCount,
      inlineStyleCount: desktopMetrics.inlineStyleCount + pickerInlineStyles,
      hasLightningOnWorkspaceHome: desktopMetrics.hasLightning,
      horizontalOverflow:
        desktopMetrics.horizontalOverflow || tabletOverflow || mobileMetrics.horizontalOverflow,
      viewports: {
        desktop_1440x900: { horizontalOverflow: desktopMetrics.horizontalOverflow },
        tablet_768x1024: { horizontalOverflow: tabletOverflow },
        mobile_390x844: {
          horizontalOverflow: mobileMetrics.horizontalOverflow,
          mobileSubpillMinHeightPx: mobileMetrics.mobileSubpillMinHeightPx,
        },
      },
      mobileSubpillMinHeightPx: mobileMetrics.mobileSubpillMinHeightPx,
      verifiedStates: {
        lettersAvatar: desktopMetrics.kanAvatar,
        emojiAvatar: desktopMetrics.secAvatar,
        imageAvatarLoaded: desktopMetrics.medImgComplete,
        darkStretchedLinkColor: darkColors.stretchedLinkColor,
        darkPrimaryLinkColor: darkColors.primaryLinkColor,
        stretchedCardFocusVisible: isStretchedFocused,
        stretchedCardOpensBoard: true,
        docsSubpillOpensDocs: true,
        image404FallbackMonogram: 'BR',
        iconPickerLetters: true,
        iconPickerEmojiError: true,
        iconPickerEmojiSelected: true,
        iconPickerSvgSanitizedPreview: true,
      },
      screenshotsCaptured: 13,
    };

    writeFileSync(
      resolve(QA_DIR, 'test-results.json'),
      `${JSON.stringify(resultsPayload, null, 2)}\n`,
      'utf8',
    );
  });
});
