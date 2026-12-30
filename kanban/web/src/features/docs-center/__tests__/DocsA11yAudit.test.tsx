// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from '../../../theme/ThemeProvider';
import { DocsCenterPage } from '../DocsCenterPage';
import {
  DocMarkdownViewer,
  renderInlineMarkdown,
  resolveDocImageDimensions,
  resolveSafeDocLinkHref,
} from '../DocMarkdownViewer';
import * as wikiManifestMod from '../wikiManifest';
import { HelpDrawer } from '../HelpDrawer';
import { MermaidBlockView } from '../../../editor/mermaid/MermaidBlockView';
import { MermaidWorkerClient } from '../../../editor/mermaid/mermaidClient';
import {
  DocsMobileDiagramTrigger,
  DocsMobileDiagramViewer,
} from '../../docs/DocsMobileDiagramViewer';
import { MediaLightbox } from '../../../editor/media/MediaLightbox';
import { ShortcutsCheatSheetModal } from '../../../app/ShortcutsCheatSheetModal';
import { AppErrorModal } from '../../../components/error/AppErrorModal';
import { WebSudoModalHost } from '../../../components/help/WebSudoModalHost';
import { CommandPalette } from '../../../app/CommandPalette';

vi.mock('../../../api/client', () => ({
  apiFetch: vi.fn().mockResolvedValue({ items: [] }),
  setCsrfToken: vi.fn(),
  registerAal2StepUpHandler: vi.fn(),
  apiClient: {
    get: vi.fn(),
    post: vi.fn().mockResolvedValue({}),
    patch: vi.fn(),
  },
}));

const WEB_ROOT = path.resolve(import.meta.dirname, '../../../..');

describe('KAN-908 WCAG 2.2 AA, CLS, Focus Trap, Combobox/Tablist ARIA & SEO Remediation (Docs & Shell)', () => {
  const realCreateObjectURL = URL.createObjectURL.bind(URL);
  const realRevokeObjectURL = URL.revokeObjectURL.bind(URL);

  beforeEach(() => {
    vi.clearAllMocks();
    window.scrollTo = vi.fn();
    Element.prototype.scrollIntoView = vi.fn();
    URL.createObjectURL = vi.fn(() => 'blob:http://localhost/kan908-test.svg');
    URL.revokeObjectURL = vi.fn();
  });

  afterEach(() => {
    URL.createObjectURL = realCreateObjectURL;
    URL.revokeObjectURL = realRevokeObjectURL;
  });

  it('renders single content <h1> and removes contradicting aria-label on a.kb-docs-logo', () => {
    const { container } = render(
      <MemoryRouter initialEntries={['/docs/getting-started']}>
        <Routes>
          <Route path="/docs/:slug" element={<DocsCenterPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const h1s = container.querySelectorAll('h1');
    expect(h1s.length).toBe(1);
    expect(h1s[0]?.classList.contains('kb-doc-h1')).toBe(true);

    const logoLink = container.querySelector<HTMLAnchorElement>('a.kb-docs-logo');
    expect(logoLink).not.toBeNull();
    expect(logoLink?.getAttribute('aria-label')).toBeNull();
    expect(logoLink?.querySelector('[data-testid="docs-brand-mark"] svg[aria-hidden="true"]')).not.toBeNull();
    expect(logoLink?.textContent).toContain('kanban');
    expect(logoLink?.textContent).toContain('Docs');
  });

  it('implements WAI-ARIA 1.2 combobox and keyboard navigation on DocsCenterPage search', async () => {
    render(
      <MemoryRouter initialEntries={['/docs/home']}>
        <Routes>
          <Route path="/docs/:slug" element={<DocsCenterPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const input = screen.getByTestId<HTMLInputElement>('docs-search-input');
    expect(input.getAttribute('role')).toBe('combobox');
    expect(input.getAttribute('aria-autocomplete')).toBe('list');
    expect(input.getAttribute('aria-expanded')).toBe('false');
    expect(input.getAttribute('aria-controls')).toBeNull();

    // ArrowDown with empty results is a safe no-op
    fireEvent.keyDown(input, { key: 'ArrowDown' });

    fireEvent.change(input, { target: { value: 'Docker' } });

    await waitFor(() => {
      expect(input.getAttribute('aria-expanded')).toBe('true');
    });
    expect(input.getAttribute('aria-controls')).toBe('docs-search-listbox');
    expect(input.getAttribute('aria-activedescendant')).toBe('docs-search-opt-0');

    const options = screen.getAllByRole('option');
    expect(options.length).toBeGreaterThan(1);
    expect(options[0]?.getAttribute('aria-selected')).toBe('true');
    options.forEach((opt) => {
      expect(opt.getAttribute('tabindex')).toBe('-1');
    });

    // ArrowDown advances active option
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(input.getAttribute('aria-activedescendant')).toBe('docs-search-opt-1');
    expect(options[1]?.getAttribute('aria-selected')).toBe('true');

    // ArrowUp moves back to first option and wraps to last option
    fireEvent.keyDown(input, { key: 'ArrowUp' });
    expect(input.getAttribute('aria-activedescendant')).toBe('docs-search-opt-0');
    fireEvent.keyDown(input, { key: 'ArrowUp' });
    expect(input.getAttribute('aria-activedescendant')).toBe(
      `docs-search-opt-${String(options.length - 1)}`,
    );

    // Mouse hover syncs active option
    if (options[0]) {
      fireEvent.mouseEnter(options[0]);
      expect(input.getAttribute('aria-activedescendant')).toBe('docs-search-opt-0');
    }

    // Escape closes listbox while retaining query; second Escape when closed is a safe no-op
    fireEvent.keyDown(input, { key: 'Escape' });
    expect(input.getAttribute('aria-expanded')).toBe('false');
    expect(screen.queryByTestId('docs-search-results')).toBeNull();
    fireEvent.keyDown(input, { key: 'Escape' });
    fireEvent.keyDown(input, { key: 'Enter' });

    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(input.getAttribute('aria-expanded')).toBe('true');
    expect(input.getAttribute('aria-activedescendant')).toBe('docs-search-opt-0');

    fireEvent.keyDown(input, { key: 'Escape' });
    fireEvent.keyDown(input, { key: 'ArrowUp' });
    expect(input.getAttribute('aria-expanded')).toBe('true');

    // Enter navigates to active option and clears search
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => {
      expect(screen.queryByTestId('docs-search-results')).toBeNull();
    });
    expect(input.value).toBe('');

    // Zero-result query sets activeSearchIndex to -1
    fireEvent.change(input, { target: { value: 'zzzz-no-match-99999' } });
    expect(input.getAttribute('aria-expanded')).toBe('false');
    expect(input.getAttribute('aria-activedescendant')).toBeNull();

    // Section-matched query exercises Enter navigation with matchedSection hash
    fireEvent.change(input, { target: { value: '10-Second Prerequisite Check' } });
    await waitFor(() => {
      expect(input.getAttribute('aria-expanded')).toBe('true');
    });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => {
      expect(screen.queryByTestId('docs-search-results')).toBeNull();
    });
  });

  it('completes tablist/tabpanel ARIA and roving keyboard navigation on DocsCenterPage filter tabs and mobile drawer focus trap', () => {
    render(
      <MemoryRouter initialEntries={['/docs/home']}>
        <Routes>
          <Route path="/docs/:slug" element={<DocsCenterPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const allTab = screen.getByTestId('docs-filter-all');
    const guideTab = screen.getByTestId('docs-filter-guide');
    expect(allTab.getAttribute('aria-controls')).toBe('sidebar-docs-tabpanel');
    expect(allTab.getAttribute('tabindex')).toBe('0');
    expect(guideTab.getAttribute('tabindex')).toBe('-1');

    const sidebarPanel = document.getElementById('sidebar-docs-tabpanel');
    expect(sidebarPanel?.getAttribute('role')).toBe('tabpanel');
    expect(sidebarPanel?.getAttribute('aria-labelledby')).toBe('sidebar-docs-tab-all');

    allTab.focus();
    fireEvent.keyDown(screen.getByTestId('docs-category-filter-bar'), { key: 'ArrowRight' });
    expect(guideTab.getAttribute('aria-selected')).toBe('true');
    expect(sidebarPanel?.getAttribute('aria-labelledby')).toBe('sidebar-docs-tab-guide');

    // Open mobile drawer and verify autoFocus + Escape dismissal via useFocusTrap
    const chaptersBtn = screen.getByTestId('docs-mobile-chapters-btn');
    chaptersBtn.focus();
    fireEvent.click(chaptersBtn);

    const mobileDrawer = screen.getByTestId('docs-mobile-chapters-drawer');
    expect(mobileDrawer.contains(document.activeElement)).toBe(true);
    expect(document.getElementById('drawer-docs-tabpanel')?.getAttribute('role')).toBe('tabpanel');

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByTestId('docs-mobile-chapters-drawer')).toBeNull();
    expect(document.activeElement).toBe(chaptersBtn);
  });

  it('emits width, height, decoding="async", eager first image, lazy subsequent images, and reads optional IMAGE_DIMENSIONS', () => {
    const knownDims = wikiManifestMod.IMAGE_DIMENSIONS['04-standalone-status-panel.png'];
    expect(knownDims).toBeDefined();
    expect(resolveDocImageDimensions('/docs-images/04-standalone-status-panel.png')).toEqual(
      knownDims,
    );
    expect(resolveDocImageDimensions('/docs-images/unknown-shot.png')).toEqual({
      width: 1440,
      height: 900,
    });

    const md = [
      '# Sample Guide',
      '',
      '![First Hero](images/04-standalone-status-panel.png)',
      '',
      'Paragraph with ![Inline Second](images/unknown-shot.png) screenshot.',
      '',
      '<details><summary>More</summary>',
      '',
      '![Collapsed Image](images/03-admin-auth-studio.png)',
      '',
      '</details>',
    ].join('\n');

    const { container } = render(<DocMarkdownViewer content={md} eagerFirstImage />);
    const imgs = container.querySelectorAll<HTMLImageElement>('img.kb-doc-image');
    expect(imgs.length).toBe(3);

    expect(imgs[0]?.getAttribute('width')).toBe(String(knownDims?.width));
    expect(imgs[0]?.getAttribute('height')).toBe(String(knownDims?.height));
    expect(imgs[0]?.getAttribute('decoding')).toBe('async');
    expect(imgs[0]?.getAttribute('loading')).toBe('eager');

    expect(imgs[1]?.getAttribute('width')).toBe('1440');
    expect(imgs[1]?.getAttribute('height')).toBe('900');
    expect(imgs[1]?.getAttribute('decoding')).toBe('async');
    expect(imgs[1]?.getAttribute('loading')).toBe('lazy');

    expect(imgs[2]?.getAttribute('loading')).toBe('lazy');
  });

  it('adds scope="col", focusable region wrapper, single status legend tab stop, and zero per-cell tab-stop bloat on docs tables', () => {
    const tableMd = [
      '| Capability | 👍kanban | Fit | Extra |',
      '| :--- | :---: | :--- | :--- |',
      '| Multi-Card SSO | ✅ | 🔗 Companion | Includes notes |',
    ].join('\n');

    const { container } = render(<DocMarkdownViewer content={tableMd} />);

    const region = container.querySelector<HTMLDivElement>('.kb-doc-table-container');
    expect(region?.getAttribute('role')).toBe('region');
    expect(region?.getAttribute('tabindex')).toBe('0');
    expect(region?.getAttribute('aria-label')).toContain('Table: Capability');

    const ths = container.querySelectorAll('th.kb-doc-th');
    expect(ths.length).toBe(4);
    ths.forEach((th) => {
      expect(th.getAttribute('scope')).toBe('col');
    });

    // Status tokens must NOT inflate tab order with tabindex="0"
    const tokens = container.querySelectorAll<HTMLElement>('.kb-doc-status-token');
    expect(tokens.length).toBe(2);
    tokens.forEach((tok) => {
      expect(tok.getAttribute('tabindex')).toBeNull();
      expect(tok.getAttribute('data-tooltip')).toBeNull();
      expect(tok.getAttribute('title')).toBeTruthy();
    });
    expect(tokens[0]?.getAttribute('role')).toBe('img');
    expect(tokens[0]?.getAttribute('aria-label')).toContain('Included:');

    // Single accessible collapsible legend above comparison table
    const legend = container.querySelector<HTMLDetailsElement>('.kb-doc-status-legend');
    expect(legend).not.toBeNull();
    const summary = legend?.querySelector('summary');
    expect(summary?.textContent).toContain('Status symbol legend');
    expect(legend?.querySelectorAll('dt').length).toBe(2);

    // Wide table mobile scroll cue exists outside table
    const scrollCue = container.querySelector('.kb-doc-table-scroll-cue');
    expect(scrollCue?.getAttribute('aria-hidden')).toBe('true');
  });

  it('recursively renders inline code inside bold, italic, and links and keeps 👍kanban non-breaking', () => {
    const md = [
      '# Welcome to 👍kanban',
      '',
      '- **Port `8080` free on loopback** (`127.0.0.1:8080`)',
      '- *Check `auth.css` hover*',
      '- See [`kanban/security/headers.py`](https://example.com/headers)',
    ].join('\n');

    const { container } = render(<DocMarkdownViewer content={md} />);

    // Zero raw backticks anywhere in rendered text
    expect(container.textContent).not.toContain('`');
    expect(container.querySelector('strong code')?.textContent).toBe('8080');
    expect(container.querySelector('em code')?.textContent).toBe('auth.css');
    expect(container.querySelector('a code')?.textContent).toBe('kanban/security/headers.py');

    // Brand token wrapped in nowrap span with intact textContent
    const brandSpan = container.querySelector('.kb-brand-nowrap');
    expect(brandSpan?.textContent).toBe('👍kanban');
  });

  it('wraps H2/H3 heading text separately from anchor link for flex layout preventing orphaned #', () => {
    const { container } = render(<DocMarkdownViewer content={'## Very Long Mobile Heading Title'} />);
    const h2 = container.querySelector('h2.kb-doc-h2');
    expect(h2?.querySelector('.kb-doc-heading-text')?.textContent).toBe('Very Long Mobile Heading Title');
    expect(h2?.querySelector('a.kb-doc-anchor-link')?.textContent).toBe('#');
  });

  it('removes contradicting aria-label and nested role="button" on Mermaid mobile triggers and labels Mermaid textarea', async () => {
    const mockClient = {
      render: vi.fn().mockResolvedValue({
        ok: true,
        svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50"><rect width="100" height="50"/></svg>',
      }),
    } as unknown as MermaidWorkerClient;

    const { container } = render(
      <MermaidBlockView source={'flowchart TD\n  A --> B'} client={mockClient} readOnly={false} />,
    );

    await waitFor(() => {
      expect(screen.getByTestId('mermaid-block-tap-hint')).toBeDefined();
    });

    const tapHint = screen.getByTestId('mermaid-block-tap-hint');
    expect(tapHint.getAttribute('aria-label')).toBeNull();
    expect(tapHint.textContent).toContain('Tap to pan & zoom');

    fireEvent.click(screen.getByTestId('mermaid-block-toggle-btn'));
    const textarea = screen.getByTestId('mermaid-block-textarea');
    expect(textarea.getAttribute('aria-label')).toBe('Mermaid diagram source');

    // DocsMobileDiagramTrigger must not nest <button> inside [role="button"]
    const { container: triggerContainer } = render(
      <DocsMobileDiagramTrigger onExpand={vi.fn()} label="Architecture flow">
        <div>Diagram Child</div>
      </DocsMobileDiagramTrigger>,
    );
    expect(triggerContainer.querySelector('[role="button"] button')).toBeNull();
    const innerBtn = screen.getByTestId('docs-mobile-diagram-trigger-hint');
    expect(innerBtn.getAttribute('aria-label')).toBeNull();
    expect(innerBtn.textContent).toContain('Tap to pan & zoom');
    expect( container.querySelector('[role="button"] button')).toBeNull();
  });

  it('honors prefers-reduced-motion: reduce in HelpDrawer anchor scrolling', async () => {
    const scrollSpy = vi.fn();
    Element.prototype.scrollIntoView = scrollSpy;
    const prevDescriptor = Object.getOwnPropertyDescriptor(window, 'matchMedia');
    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: query.includes('prefers-reduced-motion: reduce'),
        media: query,
        onchange: null,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    });

    try {
      const { container } = render(
        <MemoryRouter>
          <HelpDrawer arg={{ href: '/docs/getting-started#10-second-prerequisite-check' }} onClose={vi.fn()} />
        </MemoryRouter>,
      );

      await act(async () => {
        await new Promise((r) => setTimeout(r, 80));
      });

      const tocLink = container.querySelector<HTMLAnchorElement>('.kb-help-drawer-toc-link');
      if (tocLink) {
        fireEvent.click(tocLink);
      }

      expect(scrollSpy).toHaveBeenCalled();
      for (const call of scrollSpy.mock.calls) {
        expect(call[0]).toEqual(expect.objectContaining({ behavior: 'auto' }));
      }
    } finally {
      if (prevDescriptor) {
        Object.defineProperty(window, 'matchMedia', prevDescriptor);
      } else {
        Reflect.deleteProperty(window, 'matchMedia');
      }
    }
  });

  it('enforces useFocusTrap Tab cycling across MediaLightbox, DocsMobileDiagramViewer, ShortcutsCheatSheetModal, AppErrorModal, WebSudoModalHost, and CommandPalette', async () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    // 1. CommandPalette allows Tab from input to Close button and wraps back
    const onClosePalette = vi.fn();
    const { unmount: unmountPalette } = render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <ThemeProvider>
            <CommandPalette isOpen={true} onClose={onClosePalette} />
          </ThemeProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const paletteInput = screen.getByTestId('command-palette-input');
    const paletteClose = screen.getByTestId('command-palette-close-btn');
    paletteClose.focus();
    fireEvent.keyDown(window, { key: 'Tab', shiftKey: false });
    expect(document.activeElement).toBe(paletteInput);
    fireEvent.keyDown(window, { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(paletteClose);
    unmountPalette();

    // 2. DocsMobileDiagramViewer traps Tab between first and last button
    const { unmount: unmountDiagram } = render(
      <DocsMobileDiagramViewer
        isOpen={true}
        onClose={vi.fn()}
        blobUrl="blob:http://localhost/kan908-test.svg"
        testId="trap-diagram"
      />,
    );
    const zoomOutBtn = screen.getByTestId('trap-diagram-zoom-out');
    const closeDiagramBtn = screen.getByTestId('trap-diagram-close-btn');
    expect(document.activeElement).toBe(closeDiagramBtn);
    fireEvent.keyDown(window, { key: 'Tab', shiftKey: false });
    expect(document.activeElement).toBe(zoomOutBtn);
    unmountDiagram();

    // 3. MediaLightbox traps Tab and closes on Escape
    const onCloseLightbox = vi.fn();
    const { unmount: unmountLightbox } = render(
      <MediaLightbox
        isOpen={true}
        onClose={onCloseLightbox}
        src="blob:http://localhost/kan908-test.svg"
        backdrop="theme"
        onBackdropChange={vi.fn()}
      />,
    );
    const lightboxClose = screen.getByRole('button', { name: /Close lightbox/i });
    expect(document.activeElement).toBe(lightboxClose);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onCloseLightbox).toHaveBeenCalledTimes(1);
    unmountLightbox();

    // 4. ShortcutsCheatSheetModal traps Tab between close button and Got it button
    const { unmount: unmountShortcuts } = render(
      <ShortcutsCheatSheetModal isOpen={true} onClose={vi.fn()} />,
    );
    const shortcutsClose = screen.getByTestId('shortcuts-modal-close-btn');
    const gotItBtn = screen.getByRole('button', { name: 'Got it' });
    gotItBtn.focus();
    fireEvent.keyDown(window, { key: 'Tab', shiftKey: false });
    expect(document.activeElement).toBe(shortcutsClose);
    unmountShortcuts();

    // 5. AppErrorModal traps focus and dismisses on Escape
    const onDismissError = vi.fn();
    const { unmount: unmountError } = render(
      <MemoryRouter>
        <AppErrorModal error={new Error('Focus trap error')} onDismiss={onDismissError} />
      </MemoryRouter>,
    );
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onDismissError).toHaveBeenCalledTimes(1);
    unmountError();

    // 6. WebSudoModalHost traps focus without yielding to itself
    const { unmount: unmountWebSudo } = render(
      <QueryClientProvider client={queryClient}>
        <WebSudoModalHost />
      </QueryClientProvider>,
    );
    act(() => {
      window.dispatchEvent(
        new CustomEvent('kb:open-aal2-stepup', {
          detail: { challengeId: 'kan908-aal2', methods: ['totp'] },
        }),
      );
    });
    await waitFor(() => {
      expect(screen.getByTestId('websudo-stepup-modal')).toBeDefined();
    });
    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() => {
      expect(screen.queryByTestId('websudo-stepup-modal')).toBeNull();
    });
    unmountWebSudo();
  });

  it('verifies index.html SEO/preload/favicon/noscript tags and CSS CLS/forced-colors/target-size contracts', () => {
    const indexHtml = fs.readFileSync(path.join(WEB_ROOT, 'index.html'), 'utf8');
    expect(indexHtml).toContain('<meta\n      name="description"');
    expect(indexHtml).toContain('name="theme-color"');
    expect(indexHtml).toContain('href="/fonts/InterVariable.woff2"');
    expect(indexHtml).toContain('rel="preload"');
    expect(indexHtml).toContain('href="/favicon.svg" type="image/svg+xml"');
    expect(indexHtml).toContain('<noscript>');
    expect(indexHtml).toContain('<title>👍kanban</title>');
    expect(fs.existsSync(path.join(WEB_ROOT, 'public/favicon.svg'))).toBe(true);

    const fontsCss = fs.readFileSync(path.join(WEB_ROOT, 'src/styles/fonts.css'), 'utf8');
    expect(fontsCss).toContain("font-family: 'Inter Fallback'");
    expect(fontsCss).toContain('ascent-override:');
    expect(fontsCss).toContain('size-adjust:');

    const baseCss = fs.readFileSync(path.join(WEB_ROOT, 'src/styles/base.css'), 'utf8');
    expect(baseCss).toContain('.kb-skip-link');
    expect(baseCss).toContain('overflow-x: clip;');

    const appShellCss = fs.readFileSync(path.join(WEB_ROOT, 'src/app/AppShell.css'), 'utf8');
    expect(appShellCss).toContain('height: 100dvh;');

    const topbarCss = fs.readFileSync(path.join(WEB_ROOT, 'src/app/Topbar.css'), 'utf8');
    expect(topbarCss).toContain('@media (forced-colors: active)');
    expect(topbarCss).toContain('outline: 2px solid Highlight;');

    const docsCenterCss = fs.readFileSync(
      path.join(WEB_ROOT, 'src/features/docs-center/DocsCenterPage.css'),
      'utf8',
    );
    expect(docsCenterCss).toContain('scrollbar-gutter: stable;');
    expect(docsCenterCss).toContain('.kb-docs-search-input:focus-visible');
    expect(docsCenterCss).not.toMatch(/\.kb-docs-search-input\s*\{[^}]*outline:\s*none/);
    expect(docsCenterCss).toMatch(
      /\.kb-docs-toc-rail\s*\{[^}]*height:\s*calc\(100dvh - var\(--topbar-h,\s*52px\)\);/,
    );
    expect(docsCenterCss).toMatch(
      /\.kb-docs-toc-rail\s*\{[^}]*max-height:\s*calc\(100dvh - var\(--topbar-h,\s*52px\)\);/,
    );

    const docMdCss = fs.readFileSync(
      path.join(WEB_ROOT, 'src/features/docs-center/DocMarkdownViewer.css'),
      'utf8',
    );
    expect(docMdCss).toMatch(/\.kb-doc-inline-code\s*\{[^}]*white-space:\s*nowrap;/);
    expect(docMdCss).toMatch(/\.kb-doc-anchor-link\s*\{[^}]*min-width:\s*24px;/);
    expect(docMdCss).not.toMatch(/\.kb-doc-anchor-link\s*\{[^}]*opacity:\s*0\.6/);
    expect(docMdCss).toContain('scroll-margin-top: var(--docs-header-h, 12.5rem);');
    expect(docMdCss).toContain('.kb-doc-status-legend__summary::before');
    expect(docMdCss).toContain('.kb-doc-status-legend[open] > .kb-doc-status-legend__summary::before');
    expect(docMdCss).toMatch(/\.kb-doc-link:hover\s*\{[^}]*color:\s*var\(--accent-text\);/);
    expect(docMdCss).not.toMatch(/\.kb-doc-link:hover\s*\{[^}]*var\(--focus-ring\)/);
  });

  it('covers ResizeObserver header measurement, resize fallback, table ResizeObserver, depth cap, and combobox re-focus', () => {
    // 1. renderInlineMarkdown recursion depth cap
    const leafNodes = renderInlineMarkdown('**👍kanban** `code`', 'depth-cap', undefined, undefined, undefined, 5);
    expect(leafNodes.length).toBeGreaterThan(0);

    // 2. DocsTableWrap + DocsCenterPage ResizeObserver branch & non-zero header height
    const observeSpy = vi.fn();
    const disconnectSpy = vi.fn();
    const prevRO = globalThis.ResizeObserver;
    const capturedCallbacks: ResizeObserverCallback[] = [];
    class MockRO {
      constructor(cb: ResizeObserverCallback) {
        capturedCallbacks.push(cb);
      }
      observe = observeSpy;
      unobserve = vi.fn();
      disconnect = disconnectSpy;
    }
    globalThis.ResizeObserver = MockRO;
    const rectSpy = vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
      x: 0,
      y: 0,
      width: 1024,
      height: 72,
      top: 0,
      left: 0,
      right: 1024,
      bottom: 72,
      toJSON: () => ({}),
    });

    try {
      const { unmount } = render(
        <MemoryRouter initialEntries={['/docs/feature-comparison']}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );

      expect(observeSpy).toHaveBeenCalled();
      const pageEl = screen.getByTestId('docs-center-page');
      expect(pageEl.style.getPropertyValue('--docs-header-h')).toBe('88px');
      act(() => {
        for (const cb of capturedCallbacks) {
          cb([], {} as ResizeObserver);
        }
      });

      // Combobox re-focus after Escape resets activeSearchIndex to -1
      const input = screen.getByTestId<HTMLInputElement>('docs-search-input');
      fireEvent.change(input, { target: { value: 'Docker' } });
      fireEvent.keyDown(input, { key: 'Escape' });
      expect(input.getAttribute('aria-expanded')).toBe('false');
      fireEvent.focus(input);
      expect(input.getAttribute('aria-expanded')).toBe('true');
      expect(input.getAttribute('aria-activedescendant')).toBe('docs-search-opt-0');

      unmount();
      expect(disconnectSpy).toHaveBeenCalled();
    } finally {
      rectSpy.mockRestore();
      globalThis.ResizeObserver = prevRO;
    }

    // 3. Fallback to window resize listener when ResizeObserver is unavailable
    const prevRO2 = globalThis.ResizeObserver;
    const addSpy = vi.spyOn(window, 'addEventListener');
    const removeSpy = vi.spyOn(window, 'removeEventListener');
    (globalThis as unknown as { ResizeObserver?: typeof ResizeObserver | undefined }).ResizeObserver =
      undefined;
    try {
      const { unmount } = render(
        <MemoryRouter initialEntries={['/docs/getting-started']}>
          <Routes>
            <Route path="/docs/:slug" element={<DocsCenterPage />} />
          </Routes>
        </MemoryRouter>,
      );
      expect(addSpy).toHaveBeenCalledWith('resize', expect.any(Function));
      unmount();
      expect(removeSpy).toHaveBeenCalledWith('resize', expect.any(Function));
    } finally {
      addSpy.mockRestore();
      removeSpy.mockRestore();
      globalThis.ResizeObserver = prevRO2;
    }

    // 4. Empty header summary table aria-label fallback & inline/standalone image empty alt / unsafe link fallback
    const emptyHeaderTable = [
      '|  |  |',
      '| :--- | :--- |',
      '| `a|b` | cell |',
    ].join('\n');
    const { container: edgeContainer } = render(
      <DocMarkdownViewer
        content={`${emptyHeaderTable}\n\n![](images/01-login.png)\n\nInline ![](images/01-login.png) and ![Blocked](https://evil.example/a.png)`}
      />,
    );
    expect(edgeContainer.querySelector('.kb-doc-table-container')?.getAttribute('aria-label')).toBe(
      'Documentation table',
    );
    const imgs = edgeContainer.querySelectorAll('img.kb-doc-image');
    expect(imgs[0]?.getAttribute('alt')).toBe('Documentation media');
    expect(imgs[1]?.getAttribute('alt')).toBe('Documentation image');
    expect(edgeContainer.textContent).toContain('Blocked');
    expect(resolveSafeDocLinkHref('getting-started.md#overview')).toBe('/docs/getting-started#overview');
    expect(resolveDocImageDimensions('/docs-images/')).toEqual({ width: 1440, height: 900 });
    expect(renderInlineMarkdown('![](images/01-login.png)', 'no-counter').length).toBe(1);
    expect(renderInlineMarkdown('![Bad](https://evil.example/x.png)', 'bad-img').length).toBe(1);
    expect(resolveSafeDocLinkHref('')).toBeNull();
    // Unclosed code run inside table cell covers splitTableCells edge branch
    const { container: codeRunTable } = render(
      <DocMarkdownViewer content={'| A | B |\n| :--- | :--- |\n| ``a|b | `c` |'} />,
    );
    expect(codeRunTable.querySelector('table')).not.toBeNull();
  });
});
