import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { formatDocsChapterTitle } from './DocsCenterPage';

const docsCenterCssPath = resolve(__dirname, './DocsCenterPage.css');
const docsWorkspaceCssPath = resolve(__dirname, '../docs/DocsWorkspaceView.css');

describe('DocsCenterPage & DocsWorkspaceView CSS responsive contracts (KAN-940)', () => {
  it('replaces rgba(255, 255, 255, 0) fade gradients with transparent in DocsCenterPage.css and DocsWorkspaceView.css', () => {
    const docsCenterCss = readFileSync(docsCenterCssPath, 'utf8');
    const docsWorkspaceCss = readFileSync(docsWorkspaceCssPath, 'utf8');

    expect(docsCenterCss).not.toContain('rgba(255, 255, 255, 0)');
    expect(docsCenterCss).toContain('linear-gradient(to right, var(--bg-surface), transparent)');
    expect(docsCenterCss).toContain('linear-gradient(to left, var(--bg-surface), transparent)');

    expect(docsWorkspaceCss).not.toContain('rgba(255, 255, 255, 0)');
    expect(docsWorkspaceCss).toContain('linear-gradient(to right, var(--bg-surface), transparent)');
    expect(docsWorkspaceCss).toContain('linear-gradient(to left, var(--bg-surface), transparent)');
  });

  it('stacks the Choose Your Starting Path table into full-width >=44px cards below 640px', () => {
    const docsCenterCss = readFileSync(docsCenterCssPath, 'utf8');
    const blockStart = docsCenterCss.indexOf('@media (max-width: 639px)');
    expect(blockStart).toBeGreaterThan(-1);
    const mobileBlock = docsCenterCss.slice(blockStart);

    expect(mobileBlock).toContain('.kb-doc-h2#choose-your-starting-path + .kb-doc-table-wrap');
    expect(mobileBlock).toContain('display: flex');
    expect(mobileBlock).toContain('flex-direction: column');
    expect(mobileBlock).toContain('width: 100%');
    expect(mobileBlock).toContain('min-height: 44px');
  });

  it('allows .docs-title-input and .docs-breadcrumbs__label to wrap cleanly on <=767px', () => {
    const docsWorkspaceCss = readFileSync(docsWorkspaceCssPath, 'utf8');
    const blockStart = docsWorkspaceCss.indexOf('@media (max-width: 767px)');
    expect(blockStart).toBeGreaterThan(-1);
    const mobileBlock = docsWorkspaceCss.slice(blockStart);

    expect(mobileBlock).toContain('.docs-breadcrumbs__label');
    expect(mobileBlock).toContain('white-space: normal');
    expect(mobileBlock).toContain('overflow-wrap: anywhere');
    expect(mobileBlock).toContain('.docs-title-input');
    expect(mobileBlock).toContain('white-space: pre-wrap');
    expect(mobileBlock).toContain('word-break: break-word');
  });
});

describe('formatDocsChapterTitle (KAN-942)', () => {
  it('strips embedded brand from Welcome chapter so /docs renders single brand', () => {
    expect(formatDocsChapterTitle('Welcome to 👍kanban Documentation')).toBe(
      'Documentation - 👍kanban',
    );
    expect(formatDocsChapterTitle('Documentation')).toBe('Documentation - 👍kanban');
  });

  it('strips embedded brand from other chapter titles without double-branding', () => {
    expect(formatDocsChapterTitle('Getting Started with 👍kanban')).toBe(
      'Docs - Getting Started - 👍kanban',
    );
    expect(formatDocsChapterTitle('Comparing 👍kanban against the others')).toBe(
      'Docs - Comparing against the others - 👍kanban',
    );
    expect(formatDocsChapterTitle('Kanban Boards, 5 Project Views, and Swimlanes')).toBe(
      'Docs - Kanban Boards, 5 Project Views, and Swimlanes - 👍kanban',
    );
  });
});
