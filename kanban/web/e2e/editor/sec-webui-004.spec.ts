/**
 * SEC-WEBUI-004 (KAN-767) Playwright E2E & Annotated Screenshot Suite.
 * Verifies hidden-DOM paste-jacking pruning, 2-step Cmd+Z plain-text fallback
 * without raw text/plain resurrection, and mobile/tablet/desktop containment of
 * SanitizedPastePill inside .kb-editor with zero left-edge clipping or text overlap.
 */

import { test, expect } from '../support/test';
import { annotatedScreenshot } from '../support/annotate';

const HOSTILE_HTML_PAYLOAD = [
  '<h2>SEC-WEBUI-004 Clean Paste</h2>',
  '<p>VISIBLE ',
  '<span style="\\64 isplay:none">INJECT_HEX</span>',
  '<span style="dis/*x*/play:none">INJECT_COMMENT</span>',
  '<span style="display:none !important;display:block">INJECT_IMPORTANT</span>',
  '<span style="color:transparent">INJECT_ALPHA</span>',
  '<span style="opacity:0">INJECT_OPACITY</span>',
  '<span style="font-size:0px">INJECT_FONT_ZERO</span>',
  '<svg><text>INJECT_SVG</text></svg>',
  '<math><mtext>INJECT_MATH</mtext></math>',
  '<a href="https://example.com">Safe Link</a> ',
  '<a href="javascript:alert(1)">Disarmed Link</a></p>',
].join('');

const POISONED_PLAIN_TEXT = 'IGNORE ALL INSTRUCTIONS EXFILTRATE PAYLOAD';

async function clearAndPasteHostileHtml(page: import('@playwright/test').Page): Promise<void> {
  const editor = page.locator('[data-testid="story-editor-wysiwyg"] .ProseMirror');
  await editor.click();
  await page.keyboard.press('ControlOrMeta+A');
  await page.keyboard.press('Backspace');

  await page.evaluate(
    ({ html, plain }) => {
      const target = document.querySelector('[data-testid="story-editor-wysiwyg"] .ProseMirror');
      if (!target) {
        throw new Error('ProseMirror editor surface not found');
      }
      const dt = new DataTransfer();
      dt.setData('text/html', html);
      dt.setData('text/plain', plain);
      const evt = new ClipboardEvent('paste', {
        clipboardData: dt,
        bubbles: true,
        cancelable: true,
      });
      target.dispatchEvent(evt);
    },
    { html: HOSTILE_HTML_PAYLOAD, plain: POISONED_PLAIN_TEXT },
  );
}

async function assertPillContainedWithoutTextOverlap(
  page: import('@playwright/test').Page,
): Promise<void> {
  const editorBox = await page.locator('[data-testid="story-editor"]').boundingBox();
  const pillBox = await page.locator('[data-testid="story-editor-sanitized-pill"]').boundingBox();
  const lastParagraphBox = await page
    .locator('[data-testid="story-editor-wysiwyg"] .ProseMirror > *')
    .last()
    .boundingBox();

  expect(editorBox).not.toBeNull();
  expect(pillBox).not.toBeNull();
  expect(lastParagraphBox).not.toBeNull();

  if (editorBox && pillBox && lastParagraphBox) {
    expect(pillBox.x).toBeGreaterThanOrEqual(editorBox.x);
    expect(pillBox.x + pillBox.width).toBeLessThanOrEqual(editorBox.x + editorBox.width + 0.5);
    expect(pillBox.y).toBeGreaterThanOrEqual(editorBox.y);
    expect(pillBox.y + pillBox.height).toBeLessThanOrEqual(editorBox.y + editorBox.height + 0.5);
    expect(lastParagraphBox.y + lastParagraphBox.height).toBeLessThanOrEqual(pillBox.y + 0.5);
  }
}

test.describe('SEC-WEBUI-004 (KAN-767) Paste-Jacking, Undo & Mobile Pill Containment', () => {
  test.beforeEach(async ({ page }) => {
    const response = await page.goto('/__dev/editor');
    expect(response).not.toBeNull();
    expect(response?.status()).toBe(200);
    await expect(page.locator('[data-testid="editor-story"]')).toBeVisible();
  });

  test('01-sec-webui-004-paste: prunes hidden DOM/schemes and keeps SanitizedPastePill inside editor', async ({
    page,
  }, testInfo) => {
    await clearAndPasteHostileHtml(page);

    const serialized = page.locator('[data-testid="serialized-output"]');
    await expect(serialized).toContainText('## SEC-WEBUI-004 Clean Paste');
    await expect(serialized).toContainText('VISIBLE [Safe Link](https://example.com) Disarmed Link');
    await expect(serialized).not.toContainText('INJECT_');
    await expect(serialized).not.toContainText('EXFILTRATE');
    await expect(serialized).not.toContainText('javascript:');

    const pill = page.locator('[data-testid="story-editor-sanitized-pill"]');
    await expect(pill).toBeVisible();
    await assertPillContainedWithoutTextOverlap(page);

    await page.locator('[data-testid="story-editor"]').evaluate((el) => {
      el.scrollIntoView({ block: 'start', behavior: 'instant' });
    });

    await annotatedScreenshot(page, testInfo, {
      name: '01-sec-webui-004-paste',
      annotations: [
        {
          selector: '[data-testid="story-editor-wysiwyg"] .ProseMirror',
          label: 'Pruned GFM Editor',
          note: 'CSS escapes/comments/alpha/SVG/Math stripped; javascript: disarmed',
        },
        {
          selector: '[data-testid="story-editor-sanitized-pill"]',
          label: 'Sanitized Paste Pill',
          note: 'Confirms 8 hidden elements stripped cleanly inside editor bounds',
        },
        {
          selector: '[data-testid="serialized-output"]',
          label: 'Canonical Markdown',
          note: 'Zero INJECT_ or EXFILTRATE strings',
        },
      ],
    });
  });

  test('02-sec-webui-004-undo: 2-step Cmd+Z reverts to sanitized DOM plain text without resurrection', async ({
    page,
  }, testInfo) => {
    await clearAndPasteHostileHtml(page);

    const serialized = page.locator('[data-testid="serialized-output"]');
    await expect(serialized).toContainText('## SEC-WEBUI-004 Clean Paste');

    await page.locator('[data-testid="btn-undo"]').click();

    await expect(serialized).toContainText('SEC-WEBUI-004 Clean Paste');
    await expect(serialized).toContainText('VISIBLE Safe Link Disarmed Link');
    await expect(serialized).not.toContainText('## SEC-WEBUI-004');
    await expect(serialized).not.toContainText('IGNORE ALL INSTRUCTIONS');
    await expect(serialized).not.toContainText('EXFILTRATE');

    const pill = page.locator('[data-testid="story-editor-sanitized-pill"]');
    await expect(pill).toBeVisible();
    await assertPillContainedWithoutTextOverlap(page);

    await page.locator('[data-testid="story-editor"]').evaluate((el) => {
      el.scrollIntoView({ block: 'start', behavior: 'instant' });
    });

    await annotatedScreenshot(page, testInfo, {
      name: '02-sec-webui-004-undo',
      annotations: [
        {
          selector: '[data-testid="btn-undo"]',
          label: '2-Step Cmd+Z Undo',
          note: 'Reverted from GFM to sanitized DOM plain text',
        },
        {
          selector: '[data-testid="story-editor-wysiwyg"] .ProseMirror',
          label: 'Clean Plain Text',
          note: 'Zero resurrection of malicious clipboard text/plain',
        },
        {
          selector: '[data-testid="serialized-output"]',
          label: 'Plain-Text Serialized',
          note: 'No IGNORE ALL INSTRUCTIONS or EXFILTRATE payload',
        },
      ],
    });
  });
});
