import './__tests__/DocsCenter.test';

import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { DocsCenterPage } from './DocsCenterPage';
import { MediaViewport } from '../../editor/media/MediaViewport';

describe('KAN-951: Direct Spec-Path Verification (DocsCenter.test.tsx)', () => {
  it('deduplicates identical Overview track/subtrack breadcrumb while keeping distinct subtracks', () => {
    const { container, unmount } = render(
      <MemoryRouter initialEntries={['/docs/home']}>
        <DocsCenterPage />
      </MemoryRouter>,
    );

    const metaBar = screen.getByTestId('docs-meta-bar');
    expect(metaBar.querySelector('.kb-docs-meta-track')?.textContent).toBe('Overview');
    expect(metaBar.querySelector('.kb-docs-meta-subtrack')).toBeNull();
    expect(container.querySelectorAll('[style]').length).toBe(0);
    unmount();

    const { unmount: unmountDistinct } = render(
      <MemoryRouter initialEntries={['/docs/getting-started']}>
        <Routes>
          <Route path="/docs/:slug" element={<DocsCenterPage />} />
        </Routes>
      </MemoryRouter>,
    );
    const distinctMetaBar = screen.getByTestId('docs-meta-bar');
    expect(distinctMetaBar.querySelector('.kb-docs-meta-track')?.textContent).toBe(
      'Getting Started & Switching',
    );
    expect(distinctMetaBar.querySelector('.kb-docs-meta-subtrack')?.textContent).toBe(
      'Quickstart',
    );
    unmountDistinct();
  });

  it('wraps brand name in .kb-brand-nowrap in search results and stacks sidebar nav badges', () => {
    render(
      <MemoryRouter initialEntries={['/docs/home']}>
        <DocsCenterPage />
      </MemoryRouter>,
    );

    const searchInput = screen.getByTestId('docs-search-input');
    fireEvent.change(searchInput, { target: { value: 'kanban' } });
    const searchResults = screen.getByTestId('docs-search-results');
    expect(searchResults.querySelectorAll('.kb-brand-nowrap').length).toBeGreaterThan(0);

    const pageCssPath = path.resolve(__dirname, 'DocsCenterPage.css');
    const pageCss = fs.readFileSync(pageCssPath, 'utf-8');
    const navLinkRule = /\.kb-docs-nav-link\s*\{([^}]*)\}/.exec(pageCss)?.[1] ?? '';
    expect(navLinkRule).toContain('flex-direction: column;');
    expect(navLinkRule).toContain('align-items: flex-start;');
    const navTextRule = /\.kb-docs-nav-link-text\s*\{([^}]*)\}/.exec(pageCss)?.[1] ?? '';
    expect(navTextRule).toContain('width: 100%;');

    const viewerCssPath = path.resolve(__dirname, 'DocMarkdownViewer.css');
    const viewerCss = fs.readFileSync(viewerCssPath, 'utf-8');
    const nowrapRule = /\.kb-brand-nowrap\s*\{([^}]*)\}/.exec(viewerCss)?.[1] ?? '';
    expect(nowrapRule).toContain('white-space: nowrap;');
  });

  it('renders MediaViewport alt text in sr-only figcaption, docks controls statically, and avoids inline styles', () => {
    const longAlt = 'Architecture flowchart describing five built-in project views';
    const { container } = render(
      <MediaViewport
        src="blob:http://localhost/kan951-sample"
        alt={longAlt}
        testId="kan951-direct-vp"
      />,
    );

    const vp = screen.getByTestId('kan951-direct-vp');
    expect(vp.tagName.toLowerCase()).toBe('figure');
    expect(vp.getAttribute('aria-label')).toBe(longAlt);
    expect(vp.hasAttribute('style')).toBe(false);

    const badge = screen.getByTestId('kan951-direct-vp-alt-badge');
    expect(badge.tagName.toLowerCase()).toBe('figcaption');
    expect(badge.className).toContain('sr-only');
    expect(badge.className).toContain('media-alt-badge');
    expect(badge.textContent).toBe(`Alt: ${longAlt}`);
    expect(badge.hasAttribute('style')).toBe(false);

    const controls = screen.getByTestId('kan951-direct-vp-controls');
    expect(controls.hasAttribute('style')).toBe(false);
    expect(container.querySelectorAll('svg').length).toBe(0);

    const mediaCssPath = path.resolve(__dirname, '../../editor/media/MediaViewport.css');
    const mediaCss = fs.readFileSync(mediaCssPath, 'utf-8');
    expect(mediaCss).not.toContain('@media');
    const controlsRule = /\.media-viewport__controls\s*\{([^}]*)\}/.exec(mediaCss)?.[1] ?? '';
    expect(controlsRule).toContain('position: static;');
    expect(controlsRule).toContain('flex-shrink: 0;');
    expect(controlsRule).toContain('border-top: 1px solid var(--border-subtle);');
    expect(controlsRule).not.toContain('position: absolute;');
  });
});
