// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useState, type JSX } from 'react';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, act, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router';

// Mock MermaidBlockView to avoid background web-worker invocation in unit tests
vi.mock('../../../editor/mermaid/MermaidBlockView', () => ({
  MermaidBlockView: ({ source, readOnly }: { source: string; readOnly?: boolean }) => (
    <div data-testid="mock-mermaid-block-view" data-readonly={String(readOnly)}>
      {source}
    </div>
  ),
}));

vi.mock('../../../utils/clipboard', () => ({
  copyToClipboard: vi.fn().mockResolvedValue(true),
}));

import * as docsCenterIndex from '../index';
import * as helpIndex from '../../help/index';
import { copyToClipboard } from '../../../utils/clipboard';
import {
  searchDocs,
  slugifyAnchor,
  parseDocHref,
  resolveChapterSlug,
  resolveSectionElement,
  getChapter,
  getAllChapters,
  getChapterCategories,
  getConfigReference,
  WIKI_CATEGORIES,
  WIKI_CHAPTERS,
  CHAPTER_BY_SLUG,
  SLUG_ALIASES,
} from '../docsService';
import {
  DocMarkdownViewer,
  renderInlineMarkdown,
  resolveSafeDocImageUrl,
  resolveSafeDocLinkHref,
} from '../DocMarkdownViewer';
import { HelpDrawer } from '../HelpDrawer';
import { DocsCenterPage } from '../DocsCenterPage';
import { StudioDocLink } from '../../../components/help/StudioDocLink';
import { FieldHelpHint } from '../../../components/help/FieldHelpHint';
import {
  registerShellPanel,
  ShellPanelsProvider,
} from '../../../app/shellPanels';

describe('DocsCenter & Help System (KAN-16)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.scrollTo = vi.fn();
    window.HTMLElement.prototype.scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = vi.fn();
  });

  describe('docs-center & help module re-exports', () => {
    it('exports all public symbols from docs-center and help index files', () => {
      expect(docsCenterIndex.DocsCenterPage).toBeDefined();
      expect(docsCenterIndex.HelpDrawer).toBeDefined();
      expect(docsCenterIndex.DocMarkdownViewer).toBeDefined();
      expect(docsCenterIndex.searchDocs).toBeDefined();
      expect(docsCenterIndex.slugifyAnchor).toBeDefined();

      expect(helpIndex.HelpDrawer).toBeDefined();
      expect(helpIndex.DocMarkdownViewer).toBeDefined();
      expect(helpIndex.searchDocs).toBeDefined();
      expect(helpIndex.getChapter).toBeDefined();
    });
  });

  describe('docsService (Offline Search & Resolver Engine)', () => {
    it('slugifies headers and anchor strings into clean ASCII identifiers', () => {
      expect(slugifyAnchor('1. Introduction to WebAuthn / Passkeys')).toBe(
        'introduction-to-webauthn-passkeys',
      );
      expect(slugifyAnchor('Why Offline-First (Priority #0)?')).toBe(
        'why-offline-first-priority-0',
      );
      expect(slugifyAnchor('   Multiple    Spaces & Special! Characters@#$   ')).toBe(
        'multiple-spaces-special-characters',
      );
      expect(slugifyAnchor('')).toBe('section');
    });

    it('parses diverse doc hrefs into chapter slugs and anchors', () => {
      expect(parseDocHref('')).toEqual({ slug: 'home' });
      expect(parseDocHref('#custom-fields')).toEqual({
        slug: 'custom-fields-and-calculated-metrics',
        anchor: 'custom-fields',
      });
      expect(parseDocHref('/docs/role-and-permission-matrix')).toEqual({
        slug: 'roles-permissions-and-guest-access',
        anchor: undefined,
      });
      expect(parseDocHref('/docs/role-and-permission-matrix#workspace-admin')).toEqual({
        slug: 'roles-permissions-and-guest-access',
        anchor: 'workspace-admin',
      });
      expect(parseDocHref('/help/guide-custom-fields#sandbox-limits')).toEqual({
        slug: 'custom-fields-and-calculated-metrics',
        anchor: 'sandbox-limits',
      });
      expect(parseDocHref('/docs')).toEqual({
        slug: 'home',
        anchor: undefined,
      });
      expect(parseDocHref('/help')).toEqual({
        slug: 'home',
        anchor: undefined,
      });
      expect(parseDocHref('/docs#quick-start')).toEqual({
        slug: 'home',
        anchor: 'quick-start',
      });
      expect(parseDocHref('/help#quick-start')).toEqual({
        slug: 'home',
        anchor: 'quick-start',
      });
      expect(parseDocHref('/help/roles')).toEqual({
        slug: 'roles-permissions-and-guest-access',
        anchor: undefined,
      });
      expect(parseDocHref('/docs/unknown-nonexistent-chapter')).toEqual({
        slug: 'unknown-nonexistent-chapter',
        anchor: undefined,
      });
    });

    it('resolves valid, alias, and fallback chapter slugs', () => {
      expect(resolveChapterSlug('home')).toBe('home');
      expect(resolveChapterSlug('roles')).toBe('roles-permissions-and-guest-access');
      expect(resolveChapterSlug('custom-fields')).toBe('custom-fields-and-calculated-metrics');
      expect(resolveChapterSlug('auth')).toBe('sso-ldap-passkeys-and-2fa');
      expect(resolveChapterSlug('mcp')).toBe('mcp-tools-and-commands');
      expect(resolveChapterSlug('mcp-server')).toBe('connecting-coding-agents-via-mcp');
      expect(resolveChapterSlug('api')).toBe('rest-api-and-openapi-guide');
      expect(resolveChapterSlug('workflows')).toBe(
        'automating-workflows-and-qa-gates',
      );
      expect(resolveChapterSlug('ai')).toBe('using-ai-agents-and-runners');
      expect(resolveChapterSlug('standalone')).toBe('self-hosting-docker-and-backups');
      expect(resolveChapterSlug('migration-and-cutover-runbook')).toBe(
        'importing-from-jira-linear-github-and-plane',
      );
      expect(resolveChapterSlug('multi-source-migration-and-key-alias-redirects')).toBe(
        'importing-from-jira-linear-github-and-plane',
      );
      expect(resolveChapterSlug('migration')).toBe('importing-from-jira-linear-github-and-plane');
      expect(resolveChapterSlug('migrations')).toBe('importing-from-jira-linear-github-and-plane');
      expect(resolveChapterSlug('importers')).toBe('importing-from-jira-linear-github-and-plane');
      expect(resolveChapterSlug('import')).toBe('importing-from-jira-linear-github-and-plane');
      expect(resolveChapterSlug('cutover')).toBe('importing-from-jira-linear-github-and-plane');
      expect(resolveChapterSlug('quickstart')).toBe('getting-started');
      expect(resolveChapterSlug('non-existent-slug')).toBe('non-existent-slug');
    });

    it('resolves multi-hop transitive SLUG_ALIASES up to 8 hops and guards against cycles', () => {
      const addedKeys = [
        'alias-stage-1',
        'alias-stage-2',
        'hop-0',
        'hop-1',
        'hop-2',
        'hop-3',
        'hop-4',
        'hop-5',
        'hop-6',
        'hop-7',
        'hop-8',
        'cycle-a',
        'cycle-b',
      ];
      SLUG_ALIASES['alias-stage-1'] = 'alias-stage-2';
      SLUG_ALIASES['alias-stage-2'] = 'home';
      SLUG_ALIASES['hop-0'] = 'hop-1';
      SLUG_ALIASES['hop-1'] = 'hop-2';
      SLUG_ALIASES['hop-2'] = 'hop-3';
      SLUG_ALIASES['hop-3'] = 'hop-4';
      SLUG_ALIASES['hop-4'] = 'hop-5';
      SLUG_ALIASES['hop-5'] = 'hop-6';
      SLUG_ALIASES['hop-6'] = 'hop-7';
      SLUG_ALIASES['hop-7'] = 'hop-8';
      SLUG_ALIASES['hop-8'] = 'home';
      SLUG_ALIASES['cycle-a'] = 'cycle-b';
      SLUG_ALIASES['cycle-b'] = 'cycle-a';

      try {
        expect(resolveChapterSlug('alias-stage-1')).toBe('home');
        expect(getChapter('alias-stage-1')?.slug).toBe('home');
        expect(parseDocHref('/docs/alias-stage-1#setup')).toEqual({
          slug: 'home',
          anchor: 'setup',
        });

        // 8 hops resolves to home; 9 hops stops at hop-8
        expect(resolveChapterSlug('hop-1')).toBe('home');
        expect(resolveChapterSlug('hop-0')).toBe('hop-8');

        // Cycles terminate cleanly and prototype keys are ignored
        expect(resolveChapterSlug('cycle-a')).toBe('cycle-b');
        expect(resolveChapterSlug('constructor')).toBe('constructor');
      } finally {
        for (const key of addedKeys) {
          Reflect.deleteProperty(SLUG_ALIASES, key);
        }
      }
    });

    it('fetches chapter metadata, all chapters, and categories', () => {
      const chapter = getChapter('home');
      expect(chapter).toBeDefined();
      expect(chapter?.title).toBeDefined();
      expect(chapter?.category).toBeDefined();
      expect(chapter?.content.length).toBeGreaterThan(0);

      const invalid = getChapter('definitely-not-a-chapter-slug');
      expect(invalid).toBeUndefined();

      const all = getAllChapters();
      expect(all.length).toBe(WIKI_CHAPTERS.length);

      const categories = getChapterCategories();
      expect(categories.length).toBeGreaterThan(0);
      expect(categories[0]?.name).toBeDefined();
      expect(categories[0]?.chapters.length).toBeGreaterThan(0);

      const configRef = getConfigReference();
      expect(configRef).toBeDefined();
      expect(configRef.environment_variables).toBeDefined();
    });

    it('executes client-side instant search with score sorting and snippet generation', () => {
      expect(searchDocs('')).toEqual([]);
      expect(searchDocs('   ')).toEqual([]);

      const results = searchDocs('Passkey', 5);
      expect(results.length).toBeGreaterThan(0);
      expect(results.length).toBeLessThanOrEqual(5);

      const first = results[0];
      expect(first?.slug).toBeDefined();
      expect(first?.title).toBeDefined();
      expect(first?.category).toBeDefined();
      expect(first?.snippet).toBeDefined();

      // Search match at the start of chapter content
      const startMatch = searchDocs('Modern', 1);
      expect(startMatch.length).toBe(1);

      // Max results limit break
      const limitedResults = searchDocs('the', 2);
      expect(limitedResults.length).toBe(2);

      // Verify snippet cleans markdown symbols
      expect(first?.snippet).not.toContain('```');
      expect(first?.snippet).not.toContain('###');
    });
  });

  describe('DocMarkdownViewer Component', () => {
    it('renders headings with generated anchor IDs and handles anchor navigation', () => {
      const onNavigate = vi.fn();
      const markdown = `
# Main Header
## Sub Header Two
### Deep Header Three
`;
      render(
        <DocMarkdownViewer
          content={markdown}
          testId="test-markdown"
          onNavigateSection={onNavigate}
        />,
      );

      const h1 = screen.getByRole('heading', { level: 1 });
      expect(h1.textContent).toContain('Main Header');
      expect(h1.id).toBe('main-header');

      const h2 = screen.getByRole('heading', { level: 2 });
      expect(h2.textContent).toContain('Sub Header Two');
      expect(h2.id).toBe('sub-header-two');

      const h3 = screen.getByRole('heading', { level: 3 });
      expect(h3.textContent).toContain('Deep Header Three');
      expect(h3.id).toBe('deep-header-three');

      // Click anchor links on headings with onNavigateSection
      const h2Anchor = h2.querySelector('.kb-doc-anchor-link');
      if (h2Anchor) {
        fireEvent.click(h2Anchor);
        expect(onNavigate).toHaveBeenCalledWith('sub-header-two');
      }

      const h3Anchor = h3.querySelector('.kb-doc-anchor-link');
      if (h3Anchor) {
        fireEvent.click(h3Anchor);
        expect(onNavigate).toHaveBeenCalledWith('deep-header-three');
      }
    });

    it('handles heading anchor clicks when onNavigateSection is not provided', () => {
      const { container } = render(
        <DocMarkdownViewer content="## Standalone Header\n### Sub Heading" />,
      );
      const links = container.querySelectorAll('.kb-doc-anchor-link');
      links.forEach((l) => {
        fireEvent.click(l);
      });
    });

    it('handles malformed table with single header line without failing', () => {
      const markdown = `
| Incomplete table header only |
\n   \n   \n
Paragraph afterwards.
`;
      render(<DocMarkdownViewer content={markdown} />);
      expect(screen.getByText(/Paragraph afterwards/)).toBeDefined();
    });

    it('renders mermaid code blocks via MermaidBlockView in readOnly mode', () => {
      const markdown = `
Here is an architecture diagram:

\`\`\`mermaid
graph TD
  Client --> API
  API --> Database
\`\`\`
`;
      render(<DocMarkdownViewer content={markdown} />);

      const mermaidBlock = screen.getByTestId('mock-mermaid-block-view');
      expect(mermaidBlock).toBeDefined();
      expect(mermaidBlock.getAttribute('data-readonly')).toBe('true');
      expect(mermaidBlock.textContent).toContain('Client --> API');
    });

    it('renders regular code blocks with syntax styling and language label', () => {
      const markdown = `
\`\`\`python
def calculate_story_points(issues):
    return sum(i.points for i in issues)
\`\`\`

\`\`\`
raw code without language
\`\`\`
`;
      render(<DocMarkdownViewer content={markdown} />);

      const codeBlock = screen.getByText(/calculate_story_points/);
      expect(codeBlock).toBeDefined();
      expect(codeBlock.className).toContain('language-python');

      const rawBlock = screen.getByText(/raw code without language/);
      expect(rawBlock).toBeDefined();
    });

    it('renders markdown tables with headers and rows', () => {
      const markdown = `
| Setting | Type | Default |
| :--- | :--- | :--- |
| \`SESSION_IDLE_TIMEOUT\` | integer | 3600 |
| \`AIR_GAP_MODE\` | boolean | false |
`;
      render(<DocMarkdownViewer content={markdown} />);

      expect(screen.getByRole('table')).toBeDefined();
      expect(screen.getByText('Setting')).toBeDefined();
      expect(screen.getByText('SESSION_IDLE_TIMEOUT')).toBeDefined();
      expect(screen.getByText('3600')).toBeDefined();
      expect(screen.getByText('AIR_GAP_MODE')).toBeDefined();
    });

    it('renders blockquotes, unordered lists, ordered lists, and inline text formatting', () => {
      const onNavigate = vi.fn();
      const markdown = `
> This is a crucial security note.

- Unordered item 1
- Unordered item 2

1. Ordered step 1
2. Ordered step 2

Here is **bold text**, *italic text*, \`inline code\`, and a [TOC Anchor](#my-anchor).
`;
      render(
        <DocMarkdownViewer content={markdown} onNavigateSection={onNavigate} />,
      );

      expect(screen.getByText(/This is a crucial security note/)).toBeDefined();
      expect(screen.getByText('Unordered item 1')).toBeDefined();
      expect(screen.getByText('Ordered step 1')).toBeDefined();
      expect(screen.getByText('bold text')).toBeDefined();
      expect(screen.getByText('italic text')).toBeDefined();
      expect(screen.getByText('inline code')).toBeDefined();

      const anchorLink = screen.getByText('TOC Anchor');
      expect(anchorLink).toBeDefined();
      fireEvent.click(anchorLink);
      expect(onNavigate).toHaveBeenCalledWith('my-anchor');
    });

    it('handles helper renderInlineMarkdown with safe and external links', () => {
      const onNav = vi.fn();
      const nodes = renderInlineMarkdown(
        'Check [Internal Link](/docs/home), [External Link](https://example.com), and [Unsafe](javascript:alert(1))',
        'prefix',
        onNav,
      );
      render(<div>{nodes}</div>);

      const extLink = screen.getByText<HTMLAnchorElement>('External Link');
      expect(extLink.href).toBe('https://example.com/');
      expect(extLink.target).toBe('_blank');

      const intLink = screen.getByText<HTMLAnchorElement>('Internal Link');
      expect(intLink.getAttribute('href')).toBe('/docs/home');

      expect(screen.getByText(/Unsafe/)).toBeDefined();
    });
  });

  describe('HelpDrawer Component', () => {
    it('renders drawer with category badge, chapter title, TOC sections, and footer with fallback arg', () => {
      const onClose = vi.fn();
      render(
        <MemoryRouter>
          <HelpDrawer
            arg={null}
            onClose={onClose}
          />
        </MemoryRouter>,
      );

      const drawer = screen.getByTestId('help-drawer');
      expect(drawer).toBeDefined();
      expect(drawer.getAttribute('aria-modal')).toBe('true');

      // Close button
      const closeBtn = screen.getByTestId('help-drawer-close-btn');
      fireEvent.click(closeBtn);
      expect(onClose).toHaveBeenCalled();

      // Category badge
      const badge = screen.getByTestId('help-drawer-category-badge');
      expect(badge).toBeDefined();
      expect(badge.textContent).toBe('[Guide]');
    });

    it('scrolls to anchor when section link is clicked and covers anchor timer and target element fallback', async () => {
      const onClose = vi.fn();

      const { container } = render(
        <MemoryRouter>
          <HelpDrawer
            arg={{ href: '/docs/home#core-system-architecture' }}
            onClose={onClose}
          />
        </MemoryRouter>,
      );

      const secLinks = container.querySelectorAll('.kb-help-drawer-toc-link');
      const firstSecLink = secLinks[0];
      if (firstSecLink) {
        act(() => {
          fireEvent.click(firstSecLink);
        });
      }

      await act(async () => {
        await new Promise((r) => setTimeout(r, 80));
      });

      // Close via backdrop click
      const backdrop = screen.getByTestId('help-drawer-backdrop');
      act(() => {
        fireEvent.click(backdrop);
      });
      expect(onClose).toHaveBeenCalled();
    });

    it('handles keyboard Escape and other keys on window and on drawer container', () => {
      const onClose = vi.fn();
      render(
        <MemoryRouter>
          <HelpDrawer arg={{ slug: 'guide-custom-fields' }} onClose={onClose} />
        </MemoryRouter>,
      );

      const drawer = screen.getByTestId('help-drawer');
      // Non-escape keys should not close
      act(() => {
        fireEvent.keyDown(drawer, { key: 'Tab' });
        fireEvent.keyDown(window, { key: 'Tab' });
      });
      expect(onClose).not.toHaveBeenCalled();

      // Escape keys close
      act(() => {
        fireEvent.keyDown(drawer, { key: 'Escape' });
      });
      expect(onClose).toHaveBeenCalledTimes(1);

      act(() => {
        fireEvent.keyDown(window, { key: 'Escape' });
      });
      expect(onClose).toHaveBeenCalledTimes(2);
    });

    it('handles Open in /docs -> button click with and without active anchor', () => {
      const onClose1 = vi.fn();
      const { unmount } = render(
        <MemoryRouter initialEntries={['/']}>
          <Routes>
            <Route
              path="/"
              element={
                <HelpDrawer
                  arg={{ href: '/docs/role-and-permission-matrix#system-roles' }}
                  onClose={onClose1}
                />
              }
            />
            <Route
              path="/docs/:slug"
              element={<div data-testid="destination-docs-route">Docs Route</div>}
            />
          </Routes>
        </MemoryRouter>,
      );

      const openDocsBtn1 = screen.getByTestId('help-drawer-open-docs');
      act(() => {
        fireEvent.click(openDocsBtn1);
      });
      expect(onClose1).toHaveBeenCalled();
      expect(screen.getByTestId('destination-docs-route')).toBeDefined();
      unmount();

      // Without active anchor
      const onClose2 = vi.fn();
      render(
        <MemoryRouter initialEntries={['/']}>
          <Routes>
            <Route
              path="/"
              element={
                <HelpDrawer
                  arg={{ slug: 'home' }}
                  onClose={onClose2}
                />
              }
            />
            <Route
              path="/docs/:slug"
              element={<div data-testid="destination-docs-route-no-anchor">Docs Route No Anchor</div>}
            />
          </Routes>
        </MemoryRouter>,
      );

      const openDocsBtn2 = screen.getByTestId('help-drawer-open-docs');
      act(() => {
        fireEvent.click(openDocsBtn2);
      });
      expect(onClose2).toHaveBeenCalled();
      expect(screen.getByTestId('destination-docs-route-no-anchor')).toBeDefined();
    });
  });

  describe('DocsCenterPage Component', () => {
    it('renders root /docs route with default home chapter', () => {
      render(
        <MemoryRouter initialEntries={['/docs']}>
          <Routes>
            <Route path="/docs" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );

      expect(screen.getByTestId('docs-center-page')).toBeDefined();
      expect(screen.getByTestId('docs-llms-txt-link').getAttribute('href')).toBe('/llms.txt');
    });

    it('de-clutters header layout: keeps brand logo and offline center badge on the left, and moves secondary agent tools to the right (KAN-475)', () => {
      render(
        <MemoryRouter initialEntries={['/docs']}>
          <Routes>
            <Route path="/docs" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );

      const header = screen.getByTestId('docs-center-page').querySelector('.kb-docs-header');
      expect(header).toBeDefined();

      const headerLeft = header?.querySelector('.kb-docs-header-left');
      expect(headerLeft).toBeDefined();
      const brandMark = screen.getByTestId('docs-brand-mark');
      expect(brandMark.querySelector('svg[aria-hidden="true"]')).not.toBeNull();
      expect(brandMark.textContent).toBe('kanban');
      expect(headerLeft?.textContent).toContain('kanban');
      expect(headerLeft?.textContent).toContain('Docs');
      expect(headerLeft?.textContent).toContain('Offline Center');
      expect(headerLeft?.innerHTML).not.toContain('&#128077;');
      expect(headerLeft?.textContent).not.toContain('👍');
      // Secondary tools must be removed from the left group
      expect(headerLeft?.querySelector('[data-testid="docs-llms-txt-link"]')).toBeNull();
      expect(headerLeft?.querySelector('[data-testid="docs-copy-agent-prompt-btn"]')).toBeNull();

      // Dedicated right-side tools container
      const headerTools = screen.getByTestId('docs-header-tools');
      expect(headerTools).toBeDefined();
      expect(headerTools.classList.contains('kb-docs-header-tools')).toBe(true);
      expect(headerTools.querySelector('[data-testid="docs-llms-txt-link"]')).toBeDefined();
      expect(headerTools.querySelector('[data-testid="docs-copy-agent-prompt-btn"]')).toBeDefined();
    });

    it('copies agent onboarding prompt when clicking copy prompt button', async () => {
      render(
        <MemoryRouter initialEntries={['/docs']}>
          <Routes>
            <Route path="/docs" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );

      const copyBtn = screen.getByTestId('docs-copy-agent-prompt-btn');
      expect(copyBtn).toBeDefined();
      expect(copyBtn.textContent).toContain('Copy Agent Prompt');

      fireEvent.click(copyBtn);

      await waitFor(() => {
        expect(copyBtn.textContent).toContain('Copied!');
      });
      expect(copyToClipboard).toHaveBeenCalled();
      const calls = vi.mocked(copyToClipboard).mock.calls;
      const firstCall = calls[0];
      const calledPrompt = firstCall ? firstCall[0] : '';
      expect(calledPrompt).toContain('strictly to the local project folder');
    });

    it('renders full-page layout with categories sidebar, chapter content, and TOC rail', () => {
      render(
        <MemoryRouter initialEntries={['/docs/home']}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );

      expect(screen.getByTestId('docs-center-page')).toBeDefined();
      expect(screen.getByTestId('docs-llms-txt-link').getAttribute('href')).toBe('/llms.txt');
      expect(screen.getByTestId('docs-search-input')).toBeDefined();
      expect(screen.getByTestId('docs-categories-sidebar')).toBeDefined();
      expect(screen.getByTestId('docs-main-content')).toBeDefined();
    });

    it('performs instant search, handles onFocus, empty queries, and navigates on result click', async () => {
      render(
        <MemoryRouter initialEntries={['/docs/home']}>
          <Routes>
            <Route path="/docs" element={<DocsCenterPage />} />
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );

      const searchInput = screen.getByTestId<HTMLInputElement>('docs-search-input');

      // Focus while empty does not open dropdown
      act(() => {
        fireEvent.focus(searchInput);
      });
      expect(screen.queryByTestId('docs-search-results')).toBeNull();

      // Query with results
      act(() => {
        fireEvent.change(searchInput, { target: { value: 'Docker' } });
      });

      await waitFor(() => {
        expect(screen.getByTestId('docs-search-results')).toBeDefined();
      });

      // Focus while non-empty opens dropdown
      act(() => {
        fireEvent.focus(searchInput);
      });
      expect(screen.getByTestId('docs-search-results')).toBeDefined();

      // Clear query closes results
      act(() => {
        fireEvent.change(searchInput, { target: { value: '' } });
      });

      await waitFor(() => {
        expect(screen.queryByTestId('docs-search-results')).toBeNull();
      });

      // Query again and click result
      act(() => {
        fireEvent.change(searchInput, { target: { value: 'Docker' } });
      });

      await waitFor(() => {
        expect(screen.getByTestId('docs-search-results')).toBeDefined();
      });

      const results = screen.getAllByRole('option');
      expect(results.length).toBeGreaterThan(0);
      const firstResult = results[0];
      if (firstResult) {
        act(() => {
          fireEvent.click(firstResult);
        });
      }

      await waitFor(() => {
        expect(screen.queryByTestId('docs-search-results')).toBeNull();
      });
    });

    it('navigates next and previous chapters, TOC rail sections, and markdown anchor links', async () => {
      render(
        <MemoryRouter initialEntries={['/docs/role-and-permission-matrix#system-roles']}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );

      await act(async () => {
        await new Promise((r) => setTimeout(r, 80));
      });

      // TOC rail section click
      const tocRail = screen.queryByTestId('docs-toc-rail');
      if (tocRail) {
        const secLinks = tocRail.querySelectorAll('.kb-docs-toc-link');
        const firstTocLink = secLinks[0];
        if (firstTocLink) {
          act(() => {
            fireEvent.click(firstTocLink);
          });
        }
      }

      // Main article onNavigateSection via heading anchor click
      const viewer = screen.getByTestId('docs-markdown-viewer');
      const headingAnchorLinks = viewer.querySelectorAll('.kb-doc-anchor-link');
      const firstHeadingLink = headingAnchorLinks[0];
      if (firstHeadingLink) {
        act(() => {
          fireEvent.click(firstHeadingLink);
        });
      }

      const innerLinks = viewer.querySelectorAll('.kb-doc-link');
      innerLinks.forEach((l) => {
        if (l.getAttribute('href')?.startsWith('#')) {
          act(() => {
            fireEvent.click(l);
          });
        }
      });

      // Next chapter pagination button
      const nextBtn = screen.queryByTestId('docs-next-chapter');
      if (nextBtn) {
        act(() => {
          fireEvent.click(nextBtn);
        });
      }

      // Prev chapter pagination button
      const prevBtn = screen.queryByTestId('docs-prev-chapter');
      if (prevBtn) {
        act(() => {
          fireEvent.click(prevBtn);
        });
      }
    });

    it('strips bracketed category prefixes from prev and next chapter pagination controls', () => {
      const targetChapter = WIKI_CHAPTERS[1];
      const prevChapter = WIKI_CHAPTERS[0];
      const nextChapter = WIKI_CHAPTERS[2];
      if (!targetChapter || !prevChapter || !nextChapter) {
        throw new Error('Expected at least 3 chapters in WIKI_CHAPTERS');
      }
      const origPrevTitle = prevChapter.title;
      const origNextTitle = nextChapter.title;
      prevChapter.title = '[Informational] Clean Previous Title';
      nextChapter.title = '[Guide] Clean Next Title';

      try {
        render(
          <MemoryRouter initialEntries={[`/docs/${targetChapter.slug}`]}>
            <Routes>
              <Route path="/docs/:slug" element={<DocsCenterPage />} />
            </Routes>
          </MemoryRouter>,
        );

        const prevBtn = screen.getByTestId('docs-prev-chapter');
        const nextBtn = screen.getByTestId('docs-next-chapter');
        expect(prevBtn.querySelector('.kb-docs-pager-title')?.textContent).toBe(
          'Clean Previous Title',
        );
        expect(prevBtn.textContent).not.toContain('[Informational]');
        expect(nextBtn.querySelector('.kb-docs-pager-title')?.textContent).toBe(
          'Clean Next Title',
        );
        expect(nextBtn.textContent).not.toContain('[Guide]');
      } finally {
        prevChapter.title = origPrevTitle;
        nextChapter.title = origNextTitle;
      }
    });

    it('ignores nonexistent hash anchors without throwing when scrolling in DocsCenterPage', async () => {
      render(
        <MemoryRouter initialEntries={['/docs/home#nonexistent-missing-anchor-id']}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );

      await act(async () => {
        await new Promise((r) => setTimeout(r, 70));
      });
      expect(screen.getByTestId('docs-main-content')).toBeDefined();
    });

    it('renders first chapter without prev button', () => {
      const firstChapter = WIKI_CHAPTERS[0];
      const firstSlug = firstChapter ? firstChapter.slug : 'home';
      render(
        <MemoryRouter initialEntries={[`/docs/${firstSlug}`]}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );
      expect(screen.queryByTestId('docs-prev-chapter')).toBeNull();
      expect(screen.getByTestId('docs-next-chapter')).toBeDefined();
    });

    it('renders last chapter without next button', () => {
      const lastChapter = WIKI_CHAPTERS[WIKI_CHAPTERS.length - 1];
      const lastSlug = lastChapter ? lastChapter.slug : 'home';
      render(
        <MemoryRouter initialEntries={[`/docs/${lastSlug}`]}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );
      expect(screen.queryByTestId('docs-next-chapter')).toBeNull();
      expect(screen.getByTestId('docs-prev-chapter')).toBeDefined();
    });

    it('handles click outside to dismiss search results', async () => {
      render(
        <MemoryRouter initialEntries={['/docs/home']}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );

      const searchInput = screen.getByTestId('docs-search-input');
      act(() => {
        fireEvent.change(searchInput, { target: { value: 'Docker' } });
      });

      await waitFor(() => {
        expect(screen.getByTestId('docs-search-results')).toBeDefined();
      });

      // Click outside
      act(() => {
        fireEvent.mouseDown(document.body);
        fireEvent.mouseUp(document.body);
      });

      await waitFor(() => {
        expect(screen.queryByTestId('docs-search-results')).toBeNull();
      });
    });

    it('renders category filter tabs and filters sidebar categories and chapters', () => {
      render(
        <MemoryRouter initialEntries={['/docs/home']}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );

      const filterBar = screen.getByTestId('docs-category-filter-bar');
      expect(filterBar).toBeDefined();

      const filterAll = screen.getByTestId('docs-filter-all');
      const filterGuide = screen.getByTestId('docs-filter-guide');
      const filterInfo = screen.getByTestId('docs-filter-informational');
      const filterArch = screen.getByTestId('docs-filter-architectural');

      expect(filterAll).toBeDefined();
      expect(filterGuide).toBeDefined();
      expect(filterInfo).toBeDefined();
      expect(filterArch).toBeDefined();

      expect(filterAll.getAttribute('aria-selected')).toBe('true');
      expect(filterGuide.getAttribute('aria-selected')).toBe('false');

      // Filter by "Guides"
      act(() => {
        fireEvent.click(filterGuide);
      });
      expect(filterGuide.getAttribute('aria-selected')).toBe('true');
      expect(filterAll.getAttribute('aria-selected')).toBe('false');

      // Sidebar should display Guide chapters
      const sidebar = screen.getByTestId('docs-categories-sidebar');
      expect(sidebar.textContent).toContain('Getting Started & Switching');
      // When filtered to guides, should NOT contain Security, API & Architecture
      expect(sidebar.textContent).not.toContain('Security, API & Architecture');

      // Filter by "Architectural"
      act(() => {
        fireEvent.click(filterArch);
      });
      expect(filterArch.getAttribute('aria-selected')).toBe('true');
      expect(sidebar.textContent).toContain('Security, API & Architecture');
      expect(sidebar.textContent).toContain('Multi-Container Architecture and 5-Network Isolation');
      expect(sidebar.textContent).not.toContain('Getting Started & Switching');

      // Filter by "Informational"
      act(() => {
        fireEvent.click(filterInfo);
      });
      expect(filterInfo.getAttribute('aria-selected')).toBe('true');
      expect(sidebar.textContent).toContain('Boards, Sprints & Docs');
      expect(sidebar.textContent).toContain('REST API, Webhooks, and OpenAPI Guide');
      expect(sidebar.textContent).not.toContain(
        'Multi-Container Architecture and 5-Network Isolation',
      );

      // Return to "All"
      act(() => {
        fireEvent.click(filterAll);
      });
      expect(filterAll.getAttribute('aria-selected')).toBe('true');
      expect(sidebar.textContent).toContain('Getting Started & Switching');
      expect(sidebar.textContent).toContain('Boards, Sprints & Docs');
      expect(sidebar.textContent).toContain('Security, API & Architecture');
    });

    it('displays category badge pills in chapter meta bar, sidebar, and search results', async () => {
      render(
        <MemoryRouter initialEntries={['/docs/guide-custom-fields']}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );

      // Meta bar category badge
      const metaBadge = screen.getByTestId('docs-category-badge');
      expect(metaBadge).toBeDefined();
      expect(metaBadge.textContent).toBe('[Guide]');
      expect(metaBadge.className).toContain('kb-badge-guide');

      // Sidebar category badge pills
      const sidebar = screen.getByTestId('docs-categories-sidebar');
      const badges = sidebar.querySelectorAll('.kb-docs-badge-pill');
      expect(badges.length).toBeGreaterThan(0);

      // Instant search category badge pills
      const searchInput = screen.getByTestId('docs-search-input');
      act(() => {
        fireEvent.change(searchInput, { target: { value: 'Docker' } });
      });

      await waitFor(() => {
        expect(screen.getByTestId('docs-search-results')).toBeDefined();
      });

      const searchBadges = screen.getAllByText(/\[Guide\]|\[Informational\]|\[Architectural\]/);
      expect(searchBadges.length).toBeGreaterThan(0);
    });
  });

  describe('StudioDocLink Component', () => {
    it('renders with 📖 icon, custom label, and data-testid', () => {
      render(
        <StudioDocLink
          href="/docs/home#system-topology"
          title="Getting Started Guide"
          label="Read Guides ->"
          testId="custom-studio-doc-link"
        />,
      );

      const link = screen.getByTestId('custom-studio-doc-link');
      expect(link).toBeDefined();
      expect(link.textContent).toContain('Read Guides ->');
      expect(link.getAttribute('href')).toBe('/docs/home#system-topology');
    });

    it('navigates normally when clicked outside ShellPanelsProvider', () => {
      render(
        <StudioDocLink
          href="/docs/home#system-topology"
          testId="unwrapped-studio-doc-link"
        />,
      );

      const link = screen.getByTestId('unwrapped-studio-doc-link');
      act(() => {
        fireEvent.click(link);
      });
      expect(link.getAttribute('href')).toBe('/docs/home#system-topology');
    });

    it('intercepts click inside ShellPanelsProvider and opens help panel without navigating away', () => {
      function TestStudioShell(): JSX.Element {
        return (
          <ShellPanelsProvider>
            <div data-testid="studio-page">
              <StudioDocLink
                href="/docs/role-and-permission-matrix#system-roles"
                testId="studio-header-doc-link"
              />
            </div>
          </ShellPanelsProvider>
        );
      }

      registerShellPanel('help', HelpDrawer);

      render(
        <MemoryRouter>
          <TestStudioShell />
        </MemoryRouter>,
      );

      const docLink = screen.getByTestId('studio-header-doc-link');
      act(() => {
        fireEvent.click(docLink);
      });

      const drawer = screen.getByTestId('help-drawer');
      expect(drawer).toBeDefined();
      expect(screen.getByTestId('studio-page')).toBeDefined();
    });
  });

  describe('Form Preservation & FieldHelpHint -> HelpDrawer Integration', () => {
    function UnsavedFormFixture(): JSX.Element {
      const [workspaceName, setWorkspaceName] = useState('My Secret Workspace');
      const [idleTimeout, setIdleTimeout] = useState('1800');

      return (
        <ShellPanelsProvider>
          <div data-testid="settings-form-container">
            <h2>Workspace Settings</h2>
            <form onSubmit={(e) => { e.preventDefault(); }}>
              <div className="kb-form-group">
                <label htmlFor="ws-name">Workspace Name</label>
                <input
                  id="ws-name"
                  data-testid="ws-name-input"
                  value={workspaceName}
                  onChange={(e) => { setWorkspaceName(e.target.value); }}
                />
              </div>

              <div className="kb-form-group">
                <label htmlFor="ws-timeout">
                  Session Idle Timeout
                  <FieldHelpHint
                    title="Session Idle Timeout"
                    fieldKey="session_idle_timeout"
                    docHref="/docs/home#system-topology"
                    summary="Timeout in seconds before an idle session is revoked."
                    validValues={['900', '1800', '3600', '86400']}
                    defaultValue="3600"
                    testId="timeout-field-hint"
                  />
                </label>
                <input
                  id="ws-timeout"
                  data-testid="ws-timeout-input"
                  value={idleTimeout}
                  onChange={(e) => { setIdleTimeout(e.target.value); }}
                />
              </div>
            </form>
          </div>
        </ShellPanelsProvider>
      );
    }

    it('preserves unsaved form inputs when (?) More info -> opens HelpDrawer beside the form', () => {
      registerShellPanel('help', HelpDrawer);

      render(
        <MemoryRouter>
          <UnsavedFormFixture />
        </MemoryRouter>,
      );

      const nameInput = screen.getByTestId<HTMLInputElement>('ws-name-input');
      const timeoutInput = screen.getByTestId<HTMLInputElement>('ws-timeout-input');

      // 1. User types in-progress unsaved draft changes
      act(() => {
        fireEvent.change(nameInput, { target: { value: 'Unsaved Critical Draft Work 1234' } });
        fireEvent.change(timeoutInput, { target: { value: '7200' } });
      });

      expect(nameInput.value).toBe('Unsaved Critical Draft Work 1234');
      expect(timeoutInput.value).toBe('7200');

      // 2. User opens the (?) hint popover
      const hintBtn = screen.getByTestId('timeout-field-hint');
      act(() => {
        fireEvent.click(hintBtn);
      });

      const popover = screen.getByTestId('timeout-field-hint-popover');
      expect(popover).toBeDefined();

      // 3. User clicks "More info ->" link inside the hint popover
      const moreInfoLink = screen.getByTestId('timeout-field-hint-doc-link');
      act(() => {
        fireEvent.click(moreInfoLink);
      });

      // 4. Popover closed, HelpDrawer mounted beside the form
      expect(screen.queryByTestId('timeout-field-hint-popover')).toBeNull();
      const helpDrawer = screen.getByTestId('help-drawer');
      expect(helpDrawer).toBeDefined();

      // 5. CRUCIAL: Verify that the parent form inputs were NOT reset or unmounted!
      expect(nameInput.value).toBe('Unsaved Critical Draft Work 1234');
      expect(timeoutInput.value).toBe('7200');

      // 6. User closes HelpDrawer
      const closeBtn = screen.getByTestId('help-drawer-close-btn');
      act(() => {
        fireEvent.click(closeBtn);
      });

      expect(screen.queryByTestId('help-drawer')).toBeNull();

      // 7. Form inputs still 100% intact
      expect(nameInput.value).toBe('Unsaved Critical Draft Work 1234');
      expect(timeoutInput.value).toBe('7200');
    });

    it('restores document.activeElement to the (?) trigger button when closing HelpDrawer via Escape (KAN-16)', () => {
      registerShellPanel('help', HelpDrawer);

      render(
        <MemoryRouter>
          <UnsavedFormFixture />
        </MemoryRouter>,
      );

      const hintBtn = screen.getByTestId('timeout-field-hint');
      act(() => {
        fireEvent.click(hintBtn);
      });

      const moreInfoLink = screen.getByTestId('timeout-field-hint-doc-link');
      act(() => {
        fireEvent.click(moreInfoLink);
      });

      expect(screen.getByTestId('help-drawer')).toBeDefined();

      // Press Escape to close HelpDrawer
      act(() => {
        fireEvent.keyDown(window, { key: 'Escape' });
      });

      expect(screen.queryByTestId('help-drawer')).toBeNull();
      expect(document.activeElement).toBe(hintBtn);
    });
  });

  describe('Release Candidate Polish & Accessibility (KAN-16 RC1)', () => {
    it('places Home at Chapter 1 of 32 with informational category and Overview track', () => {
      expect(WIKI_CHAPTERS[0]?.slug).toBe('home');
      expect(WIKI_CHAPTERS[0]?.order).toBe(1);
      expect(WIKI_CHAPTERS[0]?.category).toBe('informational');
      expect(WIKI_CHAPTERS[0]?.track).toBe('Overview');
      expect(WIKI_CHAPTERS.length).toBe(32);
    });

    it('KAN-904: enforces 5-stage sidebar order, prunes internal audit docs, and preserves legacy Stage 5 aliases', () => {
      expect(WIKI_CATEGORIES.map((c) => c.name)).toEqual([
        'Overview',
        'Getting Started & Switching',
        'Boards, Sprints & Docs',
        'AI & Coding Agents',
        'Self-Hosting, SSO & Administration',
        'Security, API & Architecture',
      ]);

      const expectedSlugs = [
        'home',
        'getting-started',
        'importing-from-jira-linear-github-and-plane',
        'feature-comparison',
        'boards-views-and-swimlanes',
        'tickets-subtasks-and-activity',
        'cycles-sprints-and-modules',
        'sticky-notes-and-project-docs',
        'markdown-editor-diagrams-and-ai-autocomplete',
        'custom-fields-and-calculated-metrics',
        'delivery-analytics-and-forecasting',
        'keyboard-shortcuts-and-command-palette',
        'connecting-coding-agents-via-mcp',
        'using-ai-agents-and-runners',
        'automating-workflows-and-qa-gates',
        'mcp-tools-and-commands',
        'self-hosting-docker-and-backups',
        'sso-ldap-passkeys-and-2fa',
        'roles-permissions-and-guest-access',
        'workspace-project-and-admin-settings',
        'system-health-and-troubleshooting',
        'configuration-value-reference',
        'rest-api-and-openapi-guide',
        'database-row-level-security-and-access-model',
        'security-architecture-and-threat-model',
        'workload-oidc-and-service-authentication',
        'how-agent-leases-and-secret-scanning-work',
        'multi-container-and-5-network-architecture',
        'object-graph-and-link-auditing-architecture',
        'real-time-updates-and-websockets',
        'markdown-sanitization-and-media-security',
        'sandboxed-custom-scripts-and-json-limits',
      ];
      expect(WIKI_CHAPTERS.map((c) => c.slug)).toEqual(expectedSlugs);

      const prunedAndSuperseded = [
        'architecture-delta-and-missing-features',
        'user-tasks-and-qa-matrix',
        'clean-db-testing-and-governance-gates',
        'rest-api-architecture-and-openapi-guide',
        'zero-trust-security-and-access-visibility',
        'security-and-stride-threat-matrix',
        'zero-trust-service-auth-and-workload-oidc',
        'system-topology-and-multi-container-architecture',
        'universal-object-graph-and-link-auditor',
        'real-time-web-and-websocket-architecture',
        'canonical-markdown-and-safe-media-pipeline',
        'admin-custom-scripted-fields-and-sandbox',
        'custom-scripts-and-json-security-architecture',
      ];
      for (const oldSlug of prunedAndSuperseded) {
        expect(CHAPTER_BY_SLUG[oldSlug]).toBeUndefined();
        const resolved = resolveChapterSlug(oldSlug);
        expect(CHAPTER_BY_SLUG[resolved]).toBeDefined();
      }
      expect(resolveChapterSlug('oidc')).toBe('sso-ldap-passkeys-and-2fa');
      expect(resolveChapterSlug('workload-oidc')).toBe('workload-oidc-and-service-authentication');
    });

    it('exercises resolveSafeDocImageUrl branches directly', () => {
      expect(resolveSafeDocImageUrl('images/test.png')).toBe('/docs-images/test.png');
      expect(resolveSafeDocImageUrl('./images/test.png')).toBe('/docs-images/test.png');
      expect(resolveSafeDocImageUrl('/docs-images/test.png')).toBe('/docs-images/test.png');
      expect(resolveSafeDocImageUrl('docs-images/test.png')).toBe('/docs-images/test.png');
      expect(resolveSafeDocImageUrl('https://evil.com/x.png')).toBeNull();
      expect(resolveSafeDocImageUrl('http://evil.com/x.png')).toBeNull();
      expect(resolveSafeDocImageUrl('//evil.com/x.png')).toBeNull();
      expect(resolveSafeDocImageUrl('data:image/png;base64,...')).toBeNull();
      expect(resolveSafeDocImageUrl('javascript:alert(1)')).toBeNull();
      expect(resolveSafeDocImageUrl('other/unknown/path.png')).toBeNull();
      expect(resolveSafeDocImageUrl('images/../secret.png')).toBeNull();
      expect(resolveSafeDocImageUrl('images\\windows\\secret.png')).toBeNull();
    });

    it('safely renders markdown images mapping images/... to /docs-images/..., rejecting external URLs', () => {
      const markdown = `
![Block Architecture](images/14-custom-fields-studio.png)

![](images/53-custom-fields-test-execute.png)

![Unsafe Standalone](https://evil.com/leak2.png)

Paragraph with inline ![Inline Icon](./images/01-first-boot-setup.png) media, ![](images/02-multi-card-login.png) empty alt, and ![Unsafe Remote](https://evil.com/leak.png) attempt.
`;
      render(<DocMarkdownViewer content={markdown} />);

      // Block-level figure and img
      const blockImgs = screen.getAllByTestId('doc-image');
      expect(blockImgs[0]?.getAttribute('src')).toBe('/docs-images/14-custom-fields-studio.png');
      expect(blockImgs[0]?.getAttribute('alt')).toBe('Block Architecture');
      expect(blockImgs[0]?.getAttribute('loading')).toBe('lazy');
      expect(screen.getByText('Block Architecture')).toBeDefined();

      // Empty alt fallback
      expect(blockImgs[1]?.getAttribute('src')).toBe('/docs-images/53-custom-fields-test-execute.png');
      expect(blockImgs[1]?.getAttribute('alt')).toBe('Documentation media');

      // Inline images
      const inlineImgs = screen.getAllByTestId('doc-inline-image');
      expect(inlineImgs[0]?.getAttribute('src')).toBe('/docs-images/01-first-boot-setup.png');
      expect(inlineImgs[0]?.getAttribute('alt')).toBe('Inline Icon');
      expect(inlineImgs[1]?.getAttribute('src')).toBe('/docs-images/02-multi-card-login.png');
      expect(inlineImgs[1]?.getAttribute('alt')).toBe('Documentation image');

      // Unsafe remote image must NOT be rendered as an img tag
      const allImgs = screen.getAllByRole('img');
      allImgs.forEach((img) => {
        expect(img.getAttribute('src')).not.toContain('evil.com');
      });
      expect(screen.getByText(/Unsafe Remote/)).toBeDefined();
    });

    it('opens mobile chapters drawer, selects a chapter to auto-close, and dismisses on Escape or backdrop click', () => {
      render(
        <MemoryRouter initialEntries={['/docs/home']}>
          <DocsCenterPage />
        </MemoryRouter>,
      );

      // 1. Mobile chapters toggle button is present
      const toggleBtn = screen.getByTestId('docs-mobile-chapters-btn');
      expect(toggleBtn).toBeDefined();
      expect(toggleBtn.getAttribute('aria-expanded')).toBe('false');
      expect(screen.queryByTestId('docs-mobile-chapters-drawer')).toBeNull();

      // 1b. Test non-Escape key and Escape while drawer is closed
      act(() => {
        fireEvent.keyDown(window, { key: 'Enter' });
        fireEvent.keyDown(window, { key: 'Escape' });
      });
      expect(screen.queryByTestId('docs-mobile-chapters-drawer')).toBeNull();

      // 2. Open drawer
      act(() => {
        fireEvent.click(toggleBtn);
      });
      expect(toggleBtn.getAttribute('aria-expanded')).toBe('true');
      const drawer = screen.getByTestId('docs-mobile-chapters-drawer');
      expect(drawer).toBeDefined();

      // 3. Close via close button
      const closeBtn = screen.getByTestId('docs-mobile-drawer-close');
      act(() => {
        fireEvent.click(closeBtn);
      });
      expect(screen.queryByTestId('docs-mobile-chapters-drawer')).toBeNull();

      // 4. Re-open and dismiss via Escape key
      act(() => {
        fireEvent.click(toggleBtn);
      });
      expect(screen.getByTestId('docs-mobile-chapters-drawer')).toBeDefined();
      act(() => {
        fireEvent.keyDown(window, { key: 'Escape' });
      });
      expect(screen.queryByTestId('docs-mobile-chapters-drawer')).toBeNull();

      // 5. Re-open and auto-close on chapter link click
      act(() => {
        fireEvent.click(toggleBtn);
      });
      const chapterLinks = screen.getByTestId('docs-mobile-chapters-drawer').querySelectorAll('a');
      expect(chapterLinks.length).toBeGreaterThan(0);
      const firstChapterLink = chapterLinks[0];
      expect(firstChapterLink).toBeDefined();
      if (firstChapterLink) {
        act(() => {
          fireEvent.click(firstChapterLink);
        });
      }
      expect(screen.queryByTestId('docs-mobile-chapters-drawer')).toBeNull();

      // 6. Dismiss via backdrop click
      act(() => {
        fireEvent.click(toggleBtn);
      });
      const backdrop = screen.getByTestId('docs-mobile-drawer-backdrop');
      act(() => {
        fireEvent.click(backdrop);
      });
      expect(screen.queryByTestId('docs-mobile-chapters-drawer')).toBeNull();
    });

    it('manages WAI-ARIA modal dialog focus, traps Tab/Shift+Tab, restores trigger focus on close, and resyncs on arg change', async () => {
      const triggerBtn = document.createElement('button');
      triggerBtn.textContent = 'Open Help Trigger';
      document.body.appendChild(triggerBtn);
      triggerBtn.focus();
      expect(document.activeElement).toBe(triggerBtn);

      const onClose = vi.fn();
      const { rerender, unmount } = render(
        <MemoryRouter>
          <HelpDrawer
            arg={{ slug: 'guide-custom-fields', anchor: 'custom-fields' }}
            onClose={onClose}
          />
        </MemoryRouter>,
      );

      const drawer = screen.getByTestId('help-drawer');
      expect(drawer).toBeDefined();

      // Verify close button receives initial focus
      const closeBtn = screen.getByTestId('help-drawer-close-btn');
      await waitFor(() => {
        expect(document.activeElement).toBe(closeBtn);
      });

      // Verify focus trap on Tab and Shift+Tab
      const focusables = drawer.querySelectorAll<HTMLElement>(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      );
      expect(focusables.length).toBeGreaterThan(1);
      const firstFocusable = focusables[0];
      const lastFocusable = focusables[focusables.length - 1];
      expect(firstFocusable).toBeDefined();
      expect(lastFocusable).toBeDefined();

      // Shift+Tab from first element wraps to last element
      firstFocusable?.focus();
      act(() => {
        fireEvent.keyDown(window, { key: 'Tab', shiftKey: true });
      });
      expect(document.activeElement).toBe(lastFocusable);

      // Tab from last element wraps to first element
      lastFocusable?.focus();
      act(() => {
        fireEvent.keyDown(window, { key: 'Tab', shiftKey: false });
      });
      expect(document.activeElement).toBe(firstFocusable);

      // Tab on middle element does not wrap
      const middleFocusable = focusables[1];
      if (middleFocusable) {
        middleFocusable.focus();
        act(() => {
          fireEvent.keyDown(window, { key: 'Tab', shiftKey: false });
          fireEvent.keyDown(window, { key: 'Tab', shiftKey: true });
        });
      }

      // Escape on drawer container triggers onClose
      act(() => {
        fireEvent.keyDown(drawer, { key: 'Escape' });
      });
      expect(onClose).toHaveBeenCalled();

      // Verify arg prop resync while mounted
      rerender(
        <MemoryRouter>
          <HelpDrawer
            arg={{ slug: 'multi-card-authentication-studio', anchor: 'ldap-settings' }}
            onClose={onClose}
          />
        </MemoryRouter>,
      );

      await waitFor(() => {
        expect(
          screen.getByRole('heading', {
            level: 2,
            name: 'Single Sign-On (SSO), Active Directory / LDAP, Passkeys, and 2FA',
          }),
        ).toBeDefined();
      });

      // Unmount / close restores focus to invoking trigger
      unmount();
      expect(document.activeElement).toBe(triggerBtn);
      document.body.removeChild(triggerBtn);
    });

    it('strips raw markdown backticks from TOC section labels in HelpDrawer and DocsCenterPage', () => {
      const originalHome = CHAPTER_BY_SLUG.home;
      if (!originalHome) throw new Error('Home chapter not found');

      CHAPTER_BY_SLUG.home = {
        ...originalHome,
        sections: [
          { id: 'sec-code', title: 'Using `kubectl` and `docker` CLI', level: 2 },
          { id: 'sec-env', title: 'The `DATABASE_URL` setting', level: 3 },
        ],
      };

      try {
        const { unmount } = render(
          <MemoryRouter initialEntries={['/docs/home']}>
            <DocsCenterPage />
          </MemoryRouter>,
        );

        const tocRail = screen.getByTestId('docs-toc-rail');
        expect(tocRail.textContent).toContain('Using kubectl and docker CLI');
        expect(tocRail.textContent).not.toContain('`');
        expect(tocRail.textContent).toContain('The DATABASE_URL setting');
        unmount();

        // In HelpDrawer
        render(
          <MemoryRouter>
            <HelpDrawer arg={{ slug: 'home' }} onClose={() => { /* noop */ }} />
          </MemoryRouter>,
        );

        const drawerBody = screen.getByTestId('help-drawer-body');
        expect(drawerBody.textContent).toContain('Using kubectl and docker CLI');
        expect(drawerBody.textContent).not.toContain('`kubectl`');
      } finally {
        CHAPTER_BY_SLUG.home = originalHome;
      }
    });

    it('renders category badge pill for Home in left sidebar and unclipped filter bar (KAN-33)', () => {
      render(
        <MemoryRouter initialEntries={['/docs/home']}>
          <DocsCenterPage />
        </MemoryRouter>,
      );

      // Filter bar has class docs-category-filter-bar and all 4 buttons
      const filterBar = screen.getByTestId('docs-category-filter-bar');
      expect(filterBar.classList.contains('docs-category-filter-bar')).toBe(true);
      expect(screen.getByTestId('docs-filter-all')).toBeDefined();
      expect(screen.getByTestId('docs-filter-guide')).toBeDefined();
      expect(screen.getByTestId('docs-filter-informational')).toBeDefined();
      expect(screen.getByTestId('docs-filter-architectural')).toBeDefined();

      // Sidebar link for Home includes [Informational] badge pill
      const sidebar = screen.getByTestId('docs-categories-sidebar');
      const homeLink = sidebar.querySelector('a[href="/docs/home"]');
      expect(homeLink).not.toBeNull();
      expect(homeLink?.textContent).toContain('[Informational]');

      // Sidebar link text stays clean and prefix-free (KAN-16 / KAN-904)
      const guideLink = sidebar.querySelector('a[href="/docs/custom-fields-and-calculated-metrics"]');
      expect(guideLink).not.toBeNull();
      const guideText = guideLink?.querySelector('.kb-docs-nav-link-text');
      expect(guideText?.textContent).toBe('Custom Fields, Formulas, and Computed Badges');
      expect(guideText?.textContent).not.toContain('[Guide]');
      expect(guideLink?.textContent).toContain('[Guide]');
    });

    it('strips empty anchor tags and formats inline code spans in headings (KAN-33)', () => {
      const markdown = `
<a id="test-anchor"></a>
<a name="old-anchor"></a>
## Heading with \`inline_code\` and <a id="inner-anchor"></a> anchor (\`#ignored-anchor\`)

Content paragraph with <a id="p-anchor"></a> text and \`code\`.
`;
      const { container } = render(<DocMarkdownViewer content={markdown} />);

      // Ensure no literal <a id> or <a name> string is printed
      expect(container.textContent).not.toContain('<a id=');
      expect(container.textContent).not.toContain('<a name=');
      expect(container.textContent).not.toContain('(#ignored-anchor)');

      // Heading 2 should contain <code> element for inline_code
      const h2 = container.querySelector('h2');
      expect(h2).not.toBeNull();
      const codeEl = h2?.querySelector('code');
      expect(codeEl).not.toBeNull();
      expect(codeEl?.textContent).toBe('inline_code');
      expect(h2?.textContent).not.toContain('`inline_code`');
    });

    it('pressing Escape on HelpDrawer after opening via FieldHelpHint restores focus without re-opening popover (KAN-16)', () => {
      registerShellPanel('help', HelpDrawer);

      function TestHarness() {
        return (
          <MemoryRouter>
            <ShellPanelsProvider>
              <div>
                <FieldHelpHint
                  title="Wasm Execution"
                  summary="Runs in Wasmtime sandbox."
                  docHref="/docs/guide-custom-fields#choosing-between-execution-tiers"
                  testId="wasm-field-hint"
                />
              </div>
            </ShellPanelsProvider>
          </MemoryRouter>
        );
      }

      render(<TestHarness />);
      const triggerBtn = screen.getByTestId('wasm-field-hint');
      expect(triggerBtn.getAttribute('aria-expanded')).toBe('false');

      // Click trigger to open popover
      act(() => {
        fireEvent.click(triggerBtn);
      });
      expect(triggerBtn.getAttribute('aria-expanded')).toBe('true');

      // Click "More info ->" doc link to open HelpDrawer
      const moreInfoLink = screen.getByTestId('wasm-field-hint-doc-link');
      act(() => {
        fireEvent.click(moreInfoLink);
      });

      // Help drawer should be open and trigger popover should be closed
      expect(screen.getByTestId('help-drawer')).toBeDefined();
      expect(triggerBtn.getAttribute('aria-expanded')).toBe('false');

      // Press Escape inside HelpDrawer
      act(() => {
        fireEvent.keyDown(window, { key: 'Escape' });
      });

      // HelpDrawer unmounts and restores focus to trigger
      expect(screen.queryByTestId('help-drawer')).toBeNull();
      expect(document.activeElement).toBe(triggerBtn);
      // Popover MUST remain closed!
      expect(triggerBtn.getAttribute('aria-expanded')).toBe('false');
    });

    it('renders architectural chapter badge and handles Tab key wrap in HelpDrawer', () => {
      const onClose = vi.fn();
      const { unmount } = render(
        <MemoryRouter>
          <HelpDrawer
            arg={{ href: '/docs/admin-custom-scripted-fields-and-sandbox' }}
            onClose={onClose}
          />
        </MemoryRouter>,
      );
      const badge = screen.getByTestId('help-drawer-category-badge');
      expect(badge.textContent).toBe('[Architectural]');

      const drawer = screen.getByTestId('help-drawer');
      const focusable = drawer.querySelectorAll<HTMLElement>(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      );
      const firstEl = focusable[0];
      const lastEl = focusable[focusable.length - 1];

      // Tab key forward on last element wraps to first element
      lastEl?.focus();
      fireEvent.keyDown(window, { key: 'Tab' });

      // Tab key forward on first element does not wrap
      firstEl?.focus();
      fireEvent.keyDown(window, { key: 'Tab' });

      // Shift+Tab backward on first element wraps to last element
      firstEl?.focus();
      fireEvent.keyDown(window, { key: 'Tab', shiftKey: true });

      // Shift+Tab backward on last element does not wrap
      lastEl?.focus();
      fireEvent.keyDown(window, { key: 'Tab', shiftKey: true });

      // Non-tab non-escape key on window
      fireEvent.keyDown(window, { key: 'ArrowDown' });

      // Fallback chapter branch when slug is not found
      unmount();
      render(
        <MemoryRouter>
          <HelpDrawer
            arg={{ href: '/docs/nonexistent-doc-slug-999' }}
            onClose={onClose}
          />
        </MemoryRouter>,
      );
      expect(screen.getByTestId('help-drawer')).toBeDefined();

      // Unmount when previousActiveElement has no focus method
      const origActiveEl = document.activeElement;
      const fakeEl = document.createElement('div');
      Object.defineProperty(document, 'activeElement', { value: fakeEl, configurable: true });
      const { unmount: unmountNoFocus } = render(
        <MemoryRouter>
          <HelpDrawer arg={{ href: '/docs/home' }} onClose={onClose} />
        </MemoryRouter>,
      );
      unmountNoFocus();
      Object.defineProperty(document, 'activeElement', { value: origActiveEl, configurable: true });
    });

    it('covers category filter buttons: all, guide, architectural, informational in DocsCenterPage', () => {
      const { rerender } = render(
        <MemoryRouter initialEntries={['/docs/home']}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );
      const filterAll = screen.getByTestId('docs-filter-all');
      const filterGuide = screen.getByTestId('docs-filter-guide');
      const filterArch = screen.getByTestId('docs-filter-architectural');
      const filterInfo = screen.getByTestId('docs-filter-informational');

      fireEvent.click(filterGuide);
      expect(filterGuide.classList.contains('active')).toBe(true);

      fireEvent.click(filterArch);
      expect(filterArch.classList.contains('active')).toBe(true);

      fireEvent.click(filterInfo);
      expect(filterInfo.classList.contains('active')).toBe(true);

      fireEvent.click(filterAll);
      expect(filterAll.classList.contains('active')).toBe(true);

      // Re-render with new route to trigger slug !== prevSlug
      rerender(
        <MemoryRouter initialEntries={['/docs/guide-custom-fields']}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );
    });

    it('renders the 50-feature comparison matrix, non-goal compatibility tables, and clean day-2 operations in DocsCenterPage', () => {
      const comparisonChapter = getChapter('feature-comparison');
      expect(comparisonChapter).toBeDefined();
      expect(comparisonChapter?.content).toContain('OpenAI Symphony');
      expect(comparisonChapter?.content).toContain('Active Directory / LDAP');
      expect(comparisonChapter?.content).toContain('OIDC');
      expect(comparisonChapter?.content).toContain('/llms.txt & Skills Discovery');
      expect(comparisonChapter?.content).toContain('Issue Tracker');
      expect(comparisonChapter?.content).toContain('Kanban Board');
      expect(comparisonChapter?.content).toContain('Synaptic Hybrid Vector Search');
      expect(comparisonChapter?.content).not.toContain('Multi-Card OIDC & LDAPS');
      expect(comparisonChapter?.content).not.toContain('Core Kanban & Issues');
      expect(comparisonChapter?.content).toContain('Workspace/Issue/Field RBAC');
      expect(comparisonChapter?.content).not.toContain('🎯✅');
      expect(comparisonChapter?.content).not.toContain('Planned in Core');

      render(
        <MemoryRouter initialEntries={['/docs/feature-comparison']}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );

      const symphonyHeaders = screen.getAllByRole('columnheader', {
        name: 'OpenAI Symphony',
      });
      expect(symphonyHeaders).toHaveLength(6);
      expect(screen.getAllByRole('table')).toHaveLength(7);
      expect(screen.queryAllByRole('cell', { name: '🎯✅' })).toHaveLength(0);
      expect(screen.getAllByRole('cell', { name: '🔗 Companion' })).toHaveLength(5);
      expect(screen.getAllByRole('cell', { name: '🧭 Dedicated' })).toHaveLength(2);
      const nonGoalsHeading = screen.getByRole('heading', {
        level: 2,
        name: /When 👍kanban Is Not the Right Fit/i,
      });
      expect(nonGoalsHeading.id).toBe(
        'when-kanban-is-not-the-right-fit-intentional-non-goals',
      );
      expect(
        comparisonChapter?.sections.some(
          (s) => s.id === 'when-kanban-is-not-the-right-fit-intentional-non-goals',
        ),
      ).toBe(true);

      const tocSection1Link = screen.getAllByRole('link', {
        name: /Security, Identity, Audit/i,
      })[0];
      expect(tocSection1Link?.getAttribute('href')).toBe('#security-identity-audit-deployment');
      if (tocSection1Link) {
        fireEvent.click(tocSection1Link);
      }
      // eslint-disable-next-line @typescript-eslint/unbound-method
      expect(window.HTMLElement.prototype.scrollIntoView).toHaveBeenCalled();
    });

    it('renders <details> blocks, nested-bracket bare wiki links, and Home cross-chapter navigation in DocsCenterPage', () => {
      expect(resolveSafeDocLinkHref('Getting-Started')).toBe('/docs/getting-started');
      expect(resolveSafeDocLinkHref('Getting-Started.md')).toBe('/docs/getting-started');
      expect(resolveSafeDocLinkHref('Feature-Comparison#security-identity-audit-deployment')).toBe(
        '/docs/feature-comparison#security-identity-audit-deployment',
      );
      expect(resolveSafeDocLinkHref('Nonexistent-Unknown-Wiki-Page')).toBeNull();
      expect(resolveSafeDocLinkHref('javascript:alert(1)')).toBeNull();
      expect(resolveSafeDocLinkHref('//evil.example.com/phish')).toBeNull();
      expect(resolveSafeDocLinkHref('bad\\path')).toBeNull();
      expect(resolveSafeDocLinkHref('/\\evil')).toBeNull();

      const { unmount } = render(
        <DocMarkdownViewer
          content={
            '<details><summary>Inline Appendix</summary>\n\n- [[Guide] Getting Started](Getting-Started.md)\n</details>\n\n<details>\n<summary></summary>\n</details>'
          }
          onNavigateDoc={vi.fn()}
        />,
      );
      const standaloneLink = screen.getByRole('link', { name: '[Guide] Getting Started' });
      expect(standaloneLink.getAttribute('href')).toBe('/docs/getting-started');
      unmount();

      render(
        <MemoryRouter initialEntries={['/docs/home']}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );

      const viewer = screen.getByTestId('docs-markdown-viewer');
      const gettingStartedLink = within(viewer).getAllByRole('link', {
        name: /Getting Started/i,
      })[0];
      expect(gettingStartedLink).toBeDefined();
      expect(gettingStartedLink?.getAttribute('href')).toBe('/docs/getting-started');

      if (gettingStartedLink) {
        fireEvent.click(gettingStartedLink);
      }
      expect(
        screen.getByRole('heading', {
          level: 1,
          name: /Getting Started with 👍kanban/i,
        }),
      ).toBeDefined();

      // Also verify HelpDrawer navigates cross-chapter links in-drawer without page reload
      render(
        <MemoryRouter>
          <HelpDrawer arg={{ slug: 'home' }} onClose={vi.fn()} />
        </MemoryRouter>,
      );
      const drawerMarkdown = screen.getByTestId('help-drawer-markdown');
      const drawerGettingStartedLink = within(drawerMarkdown).getAllByRole('link', {
        name: /Getting Started/i,
      })[0];
      if (drawerGettingStartedLink) {
        fireEvent.click(drawerGettingStartedLink);
      }
      expect(
        screen.getByRole('dialog', {
          name: /Getting Started with 👍kanban/i,
        }),
      ).toBeDefined();
    });

    it('covers DocsCenterPage skip to main link, category filter tabs, and copy agent prompt', () => {
      const { unmount } = render(
        <MemoryRouter initialEntries={['/docs/home']}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );

      // 1. Skip to content link
      const skipLink = screen.getByRole('link', { name: /Skip to content/i });
      expect(skipLink).toBeDefined();
      fireEvent.click(skipLink);

      // 2. Category filter tabs
      const filterGuide = screen.getByTestId('docs-filter-guide');
      const filterInfo = screen.getByTestId('docs-filter-informational');
      const filterArch = screen.getByTestId('docs-filter-architectural');
      const filterAll = screen.getByTestId('docs-filter-all');

      fireEvent.click(filterGuide);
      expect(filterGuide.getAttribute('aria-selected')).toBe('true');

      fireEvent.click(filterInfo);
      expect(filterInfo.getAttribute('aria-selected')).toBe('true');

      fireEvent.click(filterArch);
      expect(filterArch.getAttribute('aria-selected')).toBe('true');

      fireEvent.click(filterAll);
      expect(filterAll.getAttribute('aria-selected')).toBe('true');

      // 3. Copy agent prompt button
      const copyPromptBtn = screen.getByTestId('docs-copy-agent-prompt-btn');
      act(() => {
        fireEvent.click(copyPromptBtn);
      });
      expect(copyToClipboard).toHaveBeenCalled();

      // Test copy failure branch
      vi.mocked(copyToClipboard).mockResolvedValueOnce(false);
      act(() => {
        fireEvent.click(copyPromptBtn);
      });

      // Test skip to main when main element exists
      const mainEl = document.createElement('main');
      mainEl.id = 'main';
      document.body.appendChild(mainEl);
      fireEvent.click(skipLink);
      document.body.removeChild(mainEl);

      unmount();
    });

    it('covers DocsCenterPage mobile chapters drawer, last chapter, search click outside and selection', () => {
      const lastSlug = WIKI_CHAPTERS[WIKI_CHAPTERS.length - 1]?.slug ?? 'home';
      const { unmount } = render(
        <MemoryRouter initialEntries={[`/docs/${lastSlug}`]}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );

      // Verify last chapter has no next chapter button
      expect(screen.queryByTestId('docs-next-chapter')).toBeNull();
      expect(screen.getByTestId('docs-prev-chapter')).toBeDefined();

      // Mobile chapters drawer toggle
      const mobileBtn = screen.getByTestId('docs-mobile-chapters-btn');
      fireEvent.click(mobileBtn);
      expect(screen.getByTestId('docs-mobile-chapters-drawer')).toBeDefined();

      // Click close button inside mobile drawer to close it
      const closeBtn = screen.getByTestId('docs-mobile-drawer-close');
      fireEvent.click(closeBtn);
      expect(screen.queryByTestId('docs-mobile-chapters-drawer')).toBeNull();

      // Search input interaction & click outside
      const searchInput = screen.getByTestId('docs-search-input');
      fireEvent.change(searchInput, { target: { value: 'Migration' } });
      const dropdown = screen.getByTestId('docs-search-results');
      expect(dropdown).toBeDefined();

      // Click outside search container
      fireEvent.mouseDown(document.body);
      fireEvent.mouseUp(document.body);
      expect(screen.queryByTestId('docs-search-results')).toBeNull();

      unmount();
    });

    it('covers resolveSectionElement canonical fallback and parseDocHref edge cases', () => {
      const container = document.createElement('div');
      const heading = document.createElement('h2');
      heading.id = 'heading-test';
      container.appendChild(heading);

      const resolved = docsCenterIndex.slugifyAnchor('1. Heading Test');
      expect(resolved).toBe('heading-test');

      const noMatch = resolveSectionElement(container, 'clean');
      expect(noMatch).toBeNull();

      const nullHref = parseDocHref('');
      expect(nullHref.slug).toBe('home');

      const hashHref = parseDocHref('#some-anchor');
      expect(hashHref.slug).toBe('custom-fields-and-calculated-metrics');
      expect(hashHref.anchor).toBe('some-anchor');
    });

    it('asserts resolveSectionElement resolves every Slice-1 docHref anchor in rendered chapter DOM', () => {
      const slice1Links = [
        '/docs/multi-card-authentication-studio',
        '/docs/multi-card-authentication-studio#first-boot-setup-wizard',
        '/docs/multi-card-authentication-studio#multi-card-login-experience',
        '/docs/multi-card-authentication-studio#admin-authentication-studio',
        '/docs/multi-card-authentication-studio#lockout-prevention',
        '/docs/multi-card-authentication-studio#aal2-step-up',
        '/docs/multi-card-authentication-studio#mfa-enrollment',
        '/docs/multi-card-authentication-studio#active-directory-and-ldaps-integration',
        '/docs/multi-card-authentication-studio#openid-connect-and-google-oauth-sso',
        '/docs/multi-card-authentication-studio#webauthn-passkeys-and-totp-enrollment',
        '/docs/multi-card-authentication-studio#password-security',
        '/docs/role-and-permission-matrix',
        '/docs/role-and-permission-matrix#system-roles',
        '/docs/role-and-permission-matrix#workspace-level-roles',
        '/docs/role-and-permission-matrix#granular-rbac-policy-builder',
        '/docs/role-and-permission-matrix#30-permission-granular-engine',
        '/docs/role-and-permission-matrix#capability-bitmask-and-deny-precedence',
        '/docs/role-and-permission-matrix#master-capability-matrix',
        '/docs/role-and-permission-matrix#detailed-condition-notes',
        '/docs/role-and-permission-matrix#architectural-security-invariants',
        '/docs/studio-configuration-reference#authentication-studio',
        '/docs/studio-configuration-reference#active-directory-and-ldaps-configuration-table',
        '/docs/studio-configuration-reference#openid-connect-oidc-and-google-oauth-configuration-table',
        '/docs/studio-configuration-reference#personal-security-and-multi-factor-authentication-configuration-table',
        '/docs/studio-configuration-reference#granular-rbac-policy-builder-configuration-table',
      ];

      for (const href of slice1Links) {
        const { slug, anchor } = parseDocHref(href);
        const chapter = getChapter(slug);
        expect(chapter).toBeDefined();
        if (anchor && chapter) {
          const container = document.createElement('div');
          render(
            <DocMarkdownViewer content={chapter.content} />,
            { container },
          );
          const targetEl = resolveSectionElement(container, anchor);
          expect(targetEl).not.toBeNull();
        }
      }
    });

    it('asserts resolveSectionElement resolves all Slice-2 AI and Runner docHref anchors', () => {
      const chapter = getChapter('multi-provider-ai-engine-and-runners');
      expect(chapter).toBeDefined();
      if (!chapter) {
        throw new Error('Chapter multi-provider-ai-engine-and-runners not found');
      }

      const { container } = render(
        <DocMarkdownViewer content={chapter.content} />
      );

      const slice2DocHrefs = [
        '/docs/multi-provider-ai-engine-and-runners#supported-runtimes',
        '/docs/multi-provider-ai-engine-and-runners#execution-harnesses',
        '/docs/multi-provider-ai-engine-and-runners#remote-runners',
        '/docs/multi-provider-ai-engine-and-runners#repository-access',
        '/docs/multi-provider-ai-engine-and-runners#budget-caps',
        '/docs/multi-provider-ai-engine-and-runners#multi-provider-benchmark-cutoff-timeout-guide',
        '/docs/multi-provider-ai-engine-and-runners#sampling-parameters',
      ];

      for (const href of slice2DocHrefs) {
        const { anchor } = parseDocHref(href);
        expect(anchor).toBeDefined();
        if (!anchor) {
          throw new Error(`Anchor missing for ${href}`);
        }
        const element = resolveSectionElement(container, anchor);
        expect(element, `Anchor #${anchor} from ${href} must resolve in DocMarkdownViewer`).not.toBeNull();
      }
    });

    it('asserts resolveSectionElement resolves Studio-Configuration-Reference Slice-2 section anchors', () => {
      const chapter = getChapter('studio-configuration-reference');
      expect(chapter).toBeDefined();
      if (!chapter) {
        throw new Error('Chapter studio-configuration-reference not found');
      }

      const { container } = render(
        <DocMarkdownViewer content={chapter.content} />
      );

      const studioSectionHrefs = [
        '/docs/studio-configuration-reference#8-ai-providers-studio',
        '/docs/studio-configuration-reference#9-agent-definitions-studio',
        '/docs/studio-configuration-reference#10-remote-runners-studio',
      ];

      for (const href of studioSectionHrefs) {
        const { anchor } = parseDocHref(href);
        expect(anchor).toBeDefined();
        if (!anchor) {
          throw new Error(`Anchor missing for ${href}`);
        }
        const element = resolveSectionElement(container, anchor);
        expect(element, `Anchor #${anchor} from ${href} must resolve in DocMarkdownViewer`).not.toBeNull();
      }
    });

    it('renders three-surface-mcp-server-architecture and resolves all Slice-3 docHref anchors', () => {
      const chapter = getChapter('three-surface-mcp-server-architecture');
      expect(chapter).toBeDefined();

      const { container } = render(
        <DocMarkdownViewer content={chapter?.content ?? ''} />,
      );

      const slice3Hrefs = [
        '/docs/three-surface-mcp-server-architecture#scope-tiers',
        '/docs/three-surface-mcp-server-architecture#scope-tiers',
        '/docs/three-surface-mcp-server-architecture#scope-tiers',
        '/docs/three-surface-mcp-server-architecture#scope-tiers',
        '/docs/three-surface-mcp-server-architecture#scope-tiers',
        '/docs/three-surface-mcp-server-architecture#oauth-21--pkce',
        '/docs/three-surface-mcp-server-architecture#oauth-21-pkce',
        '/docs/three-surface-mcp-server-architecture#the-three-isolated-mcp-surfaces',
      ];

      for (const href of slice3Hrefs) {
        const parsed = parseDocHref(href);
        expect(parsed.slug).toBe('connecting-coding-agents-via-mcp');
        expect(parsed.anchor).toBeDefined();
        const el = resolveSectionElement(container, parsed.anchor ?? '');
        expect(el).not.toBeNull();
        expect(el?.tagName).toMatch(/^H[1-6]$/);
      }
    });

    it('resolves all Slice-5 docHref anchors against rendered chapter DOM', () => {
      const slice5DocHrefs = [
        // Custom Fields Editor & Approvals
        '/docs/custom-fields#display-name',
        '/docs/custom-fields#slug',
        '/docs/custom-fields#flavors',
        '/docs/custom-fields#sandbox-tier',
        '/docs/custom-fields#credential-mode',
        '/docs/custom-fields#target-scope',
        '/docs/custom-fields#output-formats',
        '/docs/custom-fields#format-metadata',
        '/docs/custom-fields#script-source',
        '/docs/custom-fields#egress-allowlist',
        '/docs/custom-fields#aal2-stepup',
        '/docs/custom-fields#approvals',
        // Workflow Studio & Transition Hooks
        '/docs/scripted-workflows-and-transition-helpers#helper-architecture',
        '/docs/scripted-workflows-and-transition-helpers#failure-policies',
        // Project Settings
        '/docs/ticket-screen-and-work-item-features#modules',
        '/docs/ticket-screen-and-work-item-features#auto-archive',
        '/docs/ticket-screen-and-work-item-features#labels',
        // Personal Settings
        '/docs/zero-trust-security-and-access-visibility#authentication',
        // Workspace Settings
        '/docs/role-and-permission-matrix#workspace-level-roles',
        // UX Simplification Studio & Security Section Anchor Aliases
        '/docs/studio-configuration-reference#workspaces',
        '/docs/studio-configuration-reference#projects',
        '/docs/studio-configuration-reference#user-avatars-profile-media',
        '/docs/studio-configuration-reference#avatars',
        '/docs/studio-configuration-reference#user-avatars',
        '/docs/studio-configuration-reference#profile-media',
        '/docs/studio-configuration-reference#avatar-crop',
        '/docs/studio-configuration-reference#avatar-lightbox',
        '/docs/studio-configuration-reference#workflow-states',
        '/docs/multi-card-authentication-studio#passkeys',
        '/docs/multi-card-authentication-studio#envelope-encryption-master-kek',
        '/docs/production-promotion-and-backup-runbook#restore-procedure',
        '/docs/scripted-workflows-and-transition-helpers#dry-run-simulation',
        '/docs/universal-object-graph-and-link-auditor#state-deletion',
        '/docs/admin-custom-scripted-fields-and-sandbox#admin-escalation-and-sandbox-approvals',
      ];

      for (const href of slice5DocHrefs) {
        const { slug, anchor } = parseDocHref(href);
        expect(slug).toBeDefined();
        expect(anchor).toBeDefined();
        const chapter = WIKI_CHAPTERS.find((c) => c.slug === slug);
        expect(chapter).toBeDefined();
        if (!chapter || !anchor) {
          throw new Error(`Failed to find chapter or anchor for ${href}`);
        }

        const { container, unmount } = render(
          <DocMarkdownViewer
            content={chapter.content}
          />,
        );
        const targetElement = resolveSectionElement(container, anchor);
        expect(targetElement).not.toBeNull();
        unmount();
      }
    });

    it('resolves /docs/universal-object-graph-and-link-auditor#state-deletion to state-deletion-and-dependency-remapping heading (KAN-506)', () => {
      const parsed = parseDocHref('/docs/universal-object-graph-and-link-auditor#state-deletion');
      expect(parsed.slug).toBe('object-graph-and-link-auditing-architecture');
      expect(parsed.anchor).toBe('state-deletion');

      const chapter = WIKI_CHAPTERS.find((c) => c.slug === parsed.slug);
      expect(chapter).toBeDefined();
      if (!chapter || !parsed.anchor) throw new Error('Chapter or anchor not found');

      const { container, unmount } = render(
        <DocMarkdownViewer content={chapter.content} />
      );

      const targetElement = resolveSectionElement(container, parsed.anchor);
      expect(targetElement).not.toBeNull();
      expect(targetElement?.id).toBe('state-deletion-and-dependency-remapping');
      expect(targetElement?.textContent).toContain('State Deletion and Dependency Remapping');
      unmount();
    });

    it('asserts resolveSectionElement and parseDocHref resolve all Wave B4b docHref targets to real rendered heading IDs (KAN-494)', () => {
      const waveB4bTargets = [
        {
          href: '/docs/enterprise-whitespace-and-kanban-board#saved-views',
          expectedSlug: 'boards-views-and-swimlanes',
          expectedTargetId: 'saved-views-and-custom-presets',
          expectedHeadingText: 'Saved Views and Custom Presets',
        },
        {
          href: '/docs/enterprise-whitespace-and-kanban-board#table-view-and-column-customization',
          expectedSlug: 'boards-views-and-swimlanes',
          expectedTargetId: 'table-view-and-column-customization',
          expectedHeadingText: 'Table View',
        },
        {
          href: '/docs/ticket-screen-and-work-item-features#csv-and-zip-import-and-export',
          expectedSlug: 'tickets-subtasks-and-activity',
          expectedTargetId: 'csv-and-password-protected-zip-aes-256-import-and-export',
          expectedHeadingText: 'CSV and Password-Protected ZIP (AES-256) Import and Export',
        },
        {
          href: '/docs/ticket-screen-and-work-item-features#search-and-filtering',
          expectedSlug: 'tickets-subtasks-and-activity',
          expectedTargetId: 'overview',
          expectedHeadingText: 'Overview',
        },
        {
          href: '/docs/ticket-screen-and-work-item-features#quick-create-work-item-modal-c',
          expectedSlug: 'tickets-subtasks-and-activity',
          expectedTargetId: 'quick-create-work-item-modal-c',
          expectedHeadingText: 'Quick-Create Work Item Modal',
        },
        {
          href: '/docs/ticket-screen-and-work-item-features#the-960px-ticket-peek-drawer-peek',
          expectedSlug: 'tickets-subtasks-and-activity',
          expectedTargetId: 'the-960px-ticket-peek-drawer-peek',
          expectedHeadingText: 'The 960px Ticket Peek Drawer',
        },
        {
          href: '/docs/ticket-screen-and-work-item-features#duplication-and-copying',
          expectedSlug: 'tickets-subtasks-and-activity',
          expectedTargetId: 'postgresql-issue-copy-and-deep-subtree-duplication-procedure',
          expectedHeadingText: 'PostgreSQL Issue Copy and Deep Subtree Duplication Procedure',
        },
        {
          href: '/docs/ticket-screen-and-work-item-features#activity-stream-and-audit-ledger',
          expectedSlug: 'tickets-subtasks-and-activity',
          expectedTargetId: '4-tab-activity-feed-and-audit-history',
          expectedHeadingText: '4-Tab Activity Feed and Audit History',
        },
        {
          href: '/docs/zero-trust-security-and-access-visibility#effective-resource-access-era-evaluation',
          expectedSlug: 'database-row-level-security-and-access-model',
          expectedTargetId: 'effective-resource-access-era-evaluation',
          expectedHeadingText: 'Effective Resource Access (ERA) Evaluation',
        },
        {
          href: '/docs/zero-trust-security-and-access-visibility#universal-access-control-model',
          expectedSlug: 'database-row-level-security-and-access-model',
          expectedTargetId: 'universal-access-control-model',
          expectedHeadingText: 'Universal Access Control Model',
        },
      ];

      for (const target of waveB4bTargets) {
        const { slug, anchor } = parseDocHref(target.href);
        expect(slug).toBe(target.expectedSlug);
        expect(anchor).toBeDefined();
        if (!anchor) throw new Error(`Missing anchor for ${target.href}`);

        const chapter = WIKI_CHAPTERS.find((c) => c.slug === slug);
        expect(chapter, `Chapter for ${target.href} must exist in WIKI_CHAPTERS`).toBeDefined();
        if (!chapter) throw new Error(`Chapter not found for ${target.href}`);

        const { container, unmount } = render(
          <DocMarkdownViewer content={chapter.content} />
        );

        const el = resolveSectionElement(container, anchor);
        expect(el, `Target element for ${target.href} (#${anchor}) must resolve`).not.toBeNull();
        expect(el?.id).toBe(target.expectedTargetId);
        expect(el?.tagName).toMatch(/^H[1-6]$/);
        expect(el?.textContent).toContain(target.expectedHeadingText);

        unmount();
      }
    });
    it('renders escaped pipes, inline-code pipes, table alignment, h5/h6, and nested lists in DocMarkdownViewer', () => {
      const md = [
        '#### Heading Four',
        '##### Heading Five',
        '###### Heading Six',
        '',
        '~~~txt',
        'tilde code block',
        '~~~',
        '',
        '```bad`info',
        'not a code fence',
        '',
        '![](/docs-images/01-login.png)',
        '',
        '| Left | Center | Right |',
        '| :--- | :---: | ---: |',
        '| `a | b` | Escaped \\| Pipe | ``x | y`` |',
        '',
        '- Parent item',
        '  - Nested bullet',
        '  1. Nested ordered',
      ].join('\n');
      const { container } = render(<DocMarkdownViewer content={md} />);
      expect(container.querySelector('h5')?.textContent).toBe('Heading Five');
      expect(container.querySelector('h6')?.textContent).toBe('Heading Six');
      const ths = container.querySelectorAll('th');
      expect(ths[0]?.getAttribute('data-align')).toBe('left');
      expect(ths[1]?.getAttribute('data-align')).toBe('center');
      expect(ths[2]?.getAttribute('data-align')).toBe('right');
      expect(container.querySelectorAll('td')).toHaveLength(3);
      expect(container.textContent).toContain('a | b');
      expect(container.textContent).toContain('Escaped | Pipe');
      expect(container.querySelector('ul ul')).not.toBeNull();
    });

    it('preserves semantic horizontal-scroll tables at <=640px and updated Feature Comparison titles', async () => {
      const fs = await import('node:fs');
      const path = await import('node:path');
      const cssPath = path.resolve(
        process.cwd(),
        'src/features/docs-center/DocMarkdownViewer.css',
      );
      const css = fs.readFileSync(cssPath, 'utf-8');
      const mobileBlock = css.slice(css.indexOf('@media (max-width: 640px)'));
      expect(mobileBlock).toContain('overflow-x: auto;');
      expect(mobileBlock).not.toContain('overflow-x: hidden;');
      expect(mobileBlock).not.toContain('display: block;');

      const fc = getChapter('feature-comparison');
      expect(fc?.content).toMatch(/\*\*Edition & Verification Date:\*\*\s*\d{4}-\d{2}-\d{2}\b/);
      expect(fc?.content).toContain('**Edition & Verification Date:** 2026-12-26');
      expect(fc?.content).toContain('⚠️');
      expect(fc?.content).toContain('Partial / Limited Scope');
      expect(fc?.content).toContain('Paywall-Capped');
      expect(fc?.content).toContain('Provenance & Blast-Radius Gate');
      expect(fc?.content).toContain('Idempotent Import & Full Export');
      expect(fc?.content).not.toContain('Prompt-Injection Taint Gate');
      expect(fc?.content).not.toContain('Lossless Import & Full Export');
    });

    it('KAN-867: wraps exact bare status and fit cells with semantic role="img" tooltips while leaving prose cells untouched', () => {
      const md = [
        '| Feature | 👍kanban | Jira | Plane | GitHub | Vibe Kanban | OpenAI Symphony | Businessmap | Codebeamer | Fit | Notes |',
        '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |',
        '| Core Item | ✅ | ⚠️ | 🔐 | 🆓🔌 | 💰 | 💸 | ❌ | ✅ | 🔗 Companion | Includes 🛡️ Pill |',
        '| Dedicated Item | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ | 🧭 Dedicated | 🔗 Companion bridge and ✅ Core |',
      ].join('\n');

      const { container } = render(<DocMarkdownViewer content={md} />);
      const cells = Array.from(container.querySelectorAll('td'));
      expect(cells).toHaveLength(22);

      // Bare legend tokens and Section 6 fit tokens receive semantic span wrappers
      const tokens = Array.from(container.querySelectorAll('.kb-doc-status-token'));
      expect(tokens).toHaveLength(18);

      const expectedEmojiLabels: [string, RegExp][] = [
        ['✅', /^Included:/],
        ['⚠️', /^Partial \/ Limited Scope:/],
        ['🔐', /^Paywall-Capped:/],
        ['🆓🔌', /^Free Extension:/],
        ['💰', /^Paid Tier:/],
        ['💸', /^Extra Cost:/],
        ['❌', /^None:/],
      ];
      for (const [symbol, pattern] of expectedEmojiLabels) {
        const match = tokens.find((el) => el.textContent === symbol);
        expect(match, `Expected status token span for ${symbol}`).toBeDefined();
        expect(match?.getAttribute('role')).toBe('img');
        expect(match?.getAttribute('aria-label')).toMatch(pattern);
        expect(match?.getAttribute('title')).toMatch(pattern);
      }

      // Section 6 fit tokens put role="img" ONLY on the leading emoji child span and do not center text cells
      const fitTokens = Array.from(container.querySelectorAll('.kb-doc-status-token--fit'));
      expect(fitTokens).toHaveLength(2);
      expect(fitTokens[0]?.getAttribute('role')).toBeNull();
      expect(fitTokens[0]?.getAttribute('title')).toMatch(/^Companion:/);
      expect(fitTokens[0]?.querySelector('[role="img"]')?.textContent).toBe('🔗');
      expect(fitTokens[0]?.querySelector('[role="img"]')?.getAttribute('aria-label')).toBe('🔗');
      expect(fitTokens[1]?.getAttribute('role')).toBeNull();
      expect(fitTokens[1]?.getAttribute('title')).toMatch(/^Dedicated:/);
      expect(fitTokens[1]?.querySelector('[role="img"]')?.textContent).toBe('🧭');
      expect(fitTokens[1]?.querySelector('[role="img"]')?.getAttribute('aria-label')).toBe('🧭');

      // Bare emoji cells carry .kb-doc-td--status, fit cells and prose cells do not
      expect(cells[1]?.classList.contains('kb-doc-td--status')).toBe(true);
      expect(cells[9]?.classList.contains('kb-doc-td--status')).toBe(false);
      expect(cells[20]?.classList.contains('kb-doc-td--status')).toBe(false);

      // Normal prose cells (including mixed inline emojis and prototype keys) must NOT be wrapped as status tokens
      const proseCell1 = cells[10];
      const proseCell2 = cells[21];
      expect(proseCell1?.classList.contains('kb-doc-td--status')).toBe(false);
      expect(proseCell1?.querySelector('.kb-doc-status-token')).toBeNull();
      expect(proseCell1?.textContent).toBe('Includes 🛡️ Pill');
      expect(proseCell2?.classList.contains('kb-doc-td--status')).toBe(false);
      expect(proseCell2?.querySelector('.kb-doc-status-token')).toBeNull();
      expect(proseCell2?.textContent).toBe('🔗 Companion bridge and ✅ Core');
    });

    it('KAN-867: covers details summary/empty-body, onNavigateDoc, and blockquote/hr edges in DocMarkdownViewer', () => {
      const onNavDoc = vi.fn();
      const md = [
        '<details><summary></summary>',
        '</details>',
        '',
        '<details>',
        '<summary>Expanded Section</summary>',
        'Inner detail line.',
        '</details>',
        '',
        '> [!NOTE]',
        '> Alert body without inline lead.',
        '',
        '> ',
        '> Second line after blank quote line.',
        '> ',
        '',
        '1. First ordered',
        '  - Nested bullet under ordered',
        '2. Second ordered',
        '',
        '___',
        '',
        'Inline ![](images/01-login.png), ![](./images/01-login.png), and ![](docs-images/01-login.png).',
        '',
        'See [Comparison](Feature-Comparison#legend) and ![unsafe](https://evil.example/a.png).',
      ].join('\n');

      const { container } = render(
        <DocMarkdownViewer content={md} onNavigateDoc={onNavDoc} />,
      );
      expect(container.querySelectorAll('details')).toHaveLength(2);
      expect(container.querySelector('hr')).not.toBeNull();
      expect(container.querySelectorAll('img')).toHaveLength(3);
      const link = screen.getByRole('link', { name: 'Comparison' });
      fireEvent.click(link);
      expect(onNavDoc).toHaveBeenCalledWith('/docs/feature-comparison#legend');
    });

    it('KAN-607: unwraps inline backticks, deduplicates repeated headings, and highlights active anchor in DocMarkdownViewer, HelpDrawer, and DocsCenterPage', () => {
      // 1. Unified slugger unwraps inline code rather than deleting words
      expect(slugifyAnchor('1. `text`')).toBe('text');
      expect(slugifyAnchor('4. `severity_pill`')).toBe('severity-pill');
      expect(slugifyAnchor('Envelope Encryption (`MASTER_KEK`)')).toBe(
        'envelope-encryption-master-kek',
      );
      expect(slugifyAnchor('RFC 8628 `/activate` Device Flow and Bulk Purge')).toBe(
        'rfc-8628-activate-device-flow-and-bulk-purge',
      );

      // 2. Deterministic duplicate heading deduplication + highlight class/data-anchor-active
      const md = [
        '# Chapter',
        '## Repeated Heading',
        '### Repeated Heading',
        '### 1. `text`',
      ].join('\n');
      const { container, unmount } = render(
        <DocMarkdownViewer content={md} activeAnchor="repeated-heading-2" />,
      );
      const firstDup = container.querySelector('#repeated-heading');
      const secondDup = container.querySelector('#repeated-heading-2');
      const codeHeading = container.querySelector('#text');
      expect(firstDup).not.toBeNull();
      expect(secondDup).not.toBeNull();
      expect(codeHeading).not.toBeNull();
      expect(firstDup?.getAttribute('data-anchor-active')).toBeNull();
      expect(secondDup?.getAttribute('data-anchor-active')).toBe('true');
      expect(secondDup?.classList.contains('kb-doc-heading--highlighted')).toBe(true);
      unmount();

      // 3. HelpDrawer highlights exact backtick heading when opened to #anchor
      const { container: drawerContainer, unmount: unmountDrawer } = render(
        <MemoryRouter>
          <HelpDrawer
            arg={{ href: '/docs/multi-card-authentication-studio#envelope-encryption-master-kek' }}
            onClose={vi.fn()}
          />
        </MemoryRouter>,
      );
      const highlightedInDrawer = drawerContainer.querySelector('#envelope-encryption-master-kek');
      expect(highlightedInDrawer).not.toBeNull();
      expect(highlightedInDrawer?.getAttribute('data-anchor-active')).toBe('true');
      expect(highlightedInDrawer?.classList.contains('kb-doc-heading--highlighted')).toBe(true);
      unmountDrawer();

      // 4. DocsCenterPage highlights target heading when navigated to /docs/<slug>#<anchor>
      const { container: pageContainer, unmount: unmountPage } = render(
        <MemoryRouter initialEntries={['/docs/guide-custom-fields#severity-pill']}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );
      const highlightedInPage = pageContainer.querySelector('#severity-pill');
      expect(highlightedInPage).not.toBeNull();
      expect(highlightedInPage?.getAttribute('data-anchor-active')).toBe('true');
      expect(highlightedInPage?.classList.contains('kb-doc-heading--highlighted')).toBe(true);
      unmountPage();
    });

    it('KAN-607: renders multi-paragraph GFM alerts with inline lead text and scrolls HelpDrawer to target heading', () => {
      vi.useFakeTimers();
      try {
        const alertMd = [
          '> [!NOTE] Inline alert lead text',
          '>',
          '> Second paragraph inside note callout.',
          '',
          '## Target Heading',
          'Body text.',
        ].join('\n');
        const { container: mdContainer, unmount: unmountMd } = render(
          <DocMarkdownViewer content={alertMd} activeAnchor="target-heading" />,
        );
        expect(mdContainer.textContent).toContain('Inline alert lead text');
        expect(mdContainer.textContent).toContain('Second paragraph inside note callout.');
        expect(mdContainer.querySelector('#target-heading')?.getAttribute('data-anchor-active')).toBe('true');
        unmountMd();

        const scrollSpy = vi
          .spyOn(HTMLElement.prototype, 'scrollIntoView')
          .mockImplementation(() => undefined);
        try {
          const { container: drawerContainer, unmount: unmountDrawer } = render(
            <MemoryRouter>
              <HelpDrawer
                arg={{ href: '/docs/multi-card-authentication-studio#envelope-encryption-master-kek' }}
                onClose={vi.fn()}
              />
            </MemoryRouter>,
          );
          act(() => {
            vi.advanceTimersByTime(60);
          });
          expect(scrollSpy).toHaveBeenCalled();

          // Click an internal anchor link inside HelpDrawer to exercise scrollToAnchor
          const anchorLink = drawerContainer.querySelector('a.kb-doc-heading-anchor');
          if (anchorLink) {
            fireEvent.click(anchorLink);
          }
          unmountDrawer();
        } finally {
          scrollSpy.mockRestore();
        }
      } finally {
        vi.useRealTimers();
      }
    });

    it('KAN-951: deduplicates identical track/subtrack breadcrumbs, stacks sidebar badges, and wraps brand name in search', () => {
      const { container } = render(
        <MemoryRouter initialEntries={['/docs/home']}>
          <DocsCenterPage />
        </MemoryRouter>,
      );

      // Home chapter has track="Overview" and subtrack="Overview"; render single breadcrumb
      const metaBar = screen.getByTestId('docs-meta-bar');
      expect(metaBar.querySelector('.kb-docs-meta-track')?.textContent).toBe('Overview');
      expect(metaBar.querySelector('.kb-docs-meta-subtrack')).toBeNull();
      expect(container.querySelectorAll('[style]').length).toBe(0);

      // Distinct track/subtrack chapters keep their subtrack breadcrumb
      const { unmount: unmountDistinct } = render(
        <MemoryRouter initialEntries={['/docs/getting-started']}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );
      const distinctMetaBars = screen.getAllByTestId('docs-meta-bar');
      const distinctMetaBar = distinctMetaBars[distinctMetaBars.length - 1];
      expect(distinctMetaBar?.querySelector('.kb-docs-meta-track')?.textContent).toBe(
        'Getting Started & Switching',
      );
      expect(distinctMetaBar?.querySelector('.kb-docs-meta-subtrack')?.textContent).toBe(
        'Quickstart',
      );
      unmountDistinct();

      // Search results wrap brand name in .kb-brand-nowrap (title + snippet + matchedSection)
      const searchInput = screen.getByTestId('docs-search-input');
      fireEvent.change(searchInput, { target: { value: 'kanban' } });
      const searchResults = screen.getByTestId('docs-search-results');
      expect(searchResults.querySelectorAll('.kb-brand-nowrap').length).toBeGreaterThan(0);

      // Sidebar nav links stack full-width chapter title above secondary badge line
      const cssPath = path.resolve(__dirname, '../DocsCenterPage.css');
      const cssContent = fs.readFileSync(cssPath, 'utf-8');
      const navLinkMatch = /\.kb-docs-nav-link\s*\{([^}]*)\}/.exec(cssContent);
      expect(navLinkMatch).not.toBeNull();
      const navLinkRule = navLinkMatch?.[1] ?? '';
      expect(navLinkRule).toContain('flex-direction: column;');
      expect(navLinkRule).toContain('align-items: flex-start;');

      const navTextMatch = /\.kb-docs-nav-link-text\s*\{([^}]*)\}/.exec(cssContent);
      expect(navTextMatch).not.toBeNull();
      const navTextRule = navTextMatch?.[1] ?? '';
      expect(navTextRule).toContain('width: 100%;');
    });

    it('KAN-955: inline code in DocMarkdownViewer.css and DocsCenterPage.css uses break-word wrapping and compact padding', () => {
      const viewerCssPath = path.resolve(__dirname, '../DocMarkdownViewer.css');
      const viewerCss = fs.readFileSync(viewerCssPath, 'utf-8');
      const inlineMatch = /\.kb-doc-inline-code\s*\{([^}]*)\}/.exec(viewerCss);
      expect(inlineMatch).not.toBeNull();
      const inlineRule = inlineMatch?.[1] ?? '';
      expect(inlineRule).toContain('padding: 0.08em 0.28em;');
      expect(inlineRule).toContain('overflow-wrap: break-word;');
      expect(inlineRule).toContain('word-break: normal;');

      const proseTableInlineMatch =
        /\.kb-doc-table-wrap--prose\s+\.kb-doc-inline-code\s*\{([^}]*)\}/.exec(viewerCss);
      expect(proseTableInlineMatch).not.toBeNull();
      const proseTableInlineRule = proseTableInlineMatch?.[1] ?? '';
      expect(proseTableInlineRule).toContain('overflow-wrap: break-word;');
      expect(proseTableInlineRule).toContain('word-break: normal;');
      expect(proseTableInlineRule).not.toContain('overflow-wrap: anywhere;');

      const mobileInlineMatch =
        /\.kb-callout\s+\.kb-doc-inline-code\s*\{([^}]*)\}/.exec(viewerCss);
      expect(mobileInlineMatch).not.toBeNull();
      const mobileInlineRule = mobileInlineMatch?.[1] ?? '';
      expect(mobileInlineRule).toContain('overflow-wrap: break-word;');
      expect(mobileInlineRule).toContain('word-break: normal;');
      expect(mobileInlineRule).not.toContain('overflow-wrap: anywhere;');

      const pageCssPath = path.resolve(__dirname, '../DocsCenterPage.css');
      const pageCss = fs.readFileSync(pageCssPath, 'utf-8');
      const pageInlineMatch = /\.kb-docs-main\s+:not\(pre\)\s*>\s*code\s*\{([^}]*)\}/.exec(pageCss);
      expect(pageInlineMatch).not.toBeNull();
      const pageInlineRule = pageInlineMatch?.[1] ?? '';
      expect(pageInlineRule).toContain('padding: 0.08em 0.28em;');
      expect(pageInlineRule).toContain('overflow-wrap: break-word;');
      expect(pageInlineRule).toContain('word-break: normal;');
    });

    it('KAN-955: renders KAN-914, CfdAreaChart.tsx, and FORCE RLS intact inside inline code in paragraphs and parentheses', () => {
      const hash80 = 'f0e1d2c3'.repeat(10);
      expect(hash80).toHaveLength(80);
      const md = [
        '## Inline Code Wrapping Check',
        '',
        'See ticket `KAN-914` and component `CfdAreaChart.tsx` guarded by `FORCE RLS`.',
        '',
        'Parenthesized references (`KAN-914`, `CfdAreaChart.tsx`) stay intact inside prose.',
        '',
        `Long unbroken digest: \`${hash80}\`.`,
      ].join('\n');

      const { container } = render(
        <MemoryRouter>
          <DocMarkdownViewer content={md} />
        </MemoryRouter>,
      );

      const paragraphs = Array.from(container.querySelectorAll('p.kb-doc-p'));
      expect(paragraphs.length).toBeGreaterThanOrEqual(3);

      const firstCodes = Array.from(paragraphs[0]?.querySelectorAll('code.kb-doc-inline-code') ?? []);
      expect(firstCodes.map((el) => el.textContent)).toEqual([
        'KAN-914',
        'CfdAreaChart.tsx',
        'FORCE RLS',
      ]);

      const parenCodes = Array.from(paragraphs[1]?.querySelectorAll('code.kb-doc-inline-code') ?? []);
      expect(parenCodes.map((el) => el.textContent)).toEqual([
        'KAN-914',
        'CfdAreaChart.tsx',
      ]);
      expect(paragraphs[1]?.textContent).toContain('(KAN-914, CfdAreaChart.tsx)');

      const hashCode = paragraphs[2]?.querySelector('code.kb-doc-inline-code');
      expect(hashCode).not.toBeNull();
      expect(hashCode?.textContent).toBe(hash80);
      expect(hashCode?.textContent).toHaveLength(80);
    });

    it('KAN-942: renders /docs with 👍kanban appearing exactly once in document.title', async () => {
      document.title = 'Initial Title';
      const { unmount } = render(
        <MemoryRouter initialEntries={['/docs']}>
          <Routes>
            <Route path="/docs" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );

      await waitFor(() => {
        expect(document.title).toBe('Documentation - 👍kanban');
      });
      const brandMatches = document.title.match(/👍kanban/g) ?? [];
      expect(brandMatches).toHaveLength(1);
      unmount();
    });
  });
});
