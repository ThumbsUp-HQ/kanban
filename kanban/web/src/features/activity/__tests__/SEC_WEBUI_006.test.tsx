// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Security & regression tests for KAN-784 / SEC-WEBUI-006:
 * - Ban blob: on anchor links (<a href>) while preserving internal sanitized blob: <img> previews
 * - Restrict ?gateTranscript= in-SPA pushState navigation strictly to same-origin relative paths
 * - Enforce suppressRawHtml BEFORE <details>/<br>/<hr> block HTML handling
 * - Prevent unclosed inline <script>/<style> tags from swallowing trailing plain-text nodes
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import React from 'react';
import {
  SafeMarkdownPreview,
  isSafeUrl,
  isSafeImageUrl,
  isGateTranscriptUrl,
  renderInlineNodes,
} from '../SafeMarkdownPreview';

const VALID_GATE_UUID = '0196ed42-1111-7000-8000-000000000784';

describe('KAN-784 / SEC-WEBUI-006: SafeMarkdownPreview Hardening', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('1. Authorized Happy-Path Non-Regression: renders GFM, collapsible <details>, valid gateTranscript pushState, SVG/Mermaid blob imgs, and external links', () => {
    const pushSpy = vi.spyOn(window.history, 'pushState').mockImplementation(() => undefined);
    const popSpy = vi.fn();
    window.addEventListener('popstate', popSpy);

    try {
      const md = [
        '# Security Audit Summary',
        '',
        'Standard **GFM** with [External Docs](https://docs.example.org/guide) and [In-App Query](?gateTranscript=' +
          VALID_GATE_UUID +
          ') and [Issue Gate](/projects/KAN/issues/KAN-1?gateTranscript=' +
          VALID_GATE_UUID +
          ').',
        '',
        '> [!NOTE]',
        '> GFM alert callout stays functional.',
        '',
        '<details open>',
        '<summary>Single-line & Multi-block Disclosure</summary>',
        '',
        'Collapsible body **content**.',
        '',
        '</details>',
        '',
        '<details><summary>Inline Disclosure</summary>Inline body</details>',
        '',
        '```svg',
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20"><circle cx="10" cy="10" r="8"/></svg>',
        '```',
        '',
        '```mermaid',
        'graph TD;',
        '  A-->B;',
        '```',
      ].join('\n');

      const { container } = render(<SafeMarkdownPreview markdown={md} />);

      // External https:// link has target="_blank" rel="noopener noreferrer"
      const extLink = screen.getByRole('link', { name: 'External Docs' });
      expect(extLink.getAttribute('href')).toBe('https://docs.example.org/guide');
      expect(extLink.getAttribute('target')).toBe('_blank');
      expect(extLink.getAttribute('rel')).toBe('noopener noreferrer');

      // Valid relative ?gateTranscript= and /projects/...?gateTranscript= links trigger pushState
      const queryGateLink = screen.getByRole('link', { name: 'In-App Query' });
      expect(queryGateLink.getAttribute('target')).toBeNull();
      expect(queryGateLink.className).toContain('safe-md__link--in-app');
      fireEvent.click(queryGateLink);
      expect(pushSpy).toHaveBeenCalledWith(
        {},
        '',
        expect.stringContaining(`?gateTranscript=${VALID_GATE_UUID}`),
      );

      const pathGateLink = screen.getByRole('link', { name: 'Issue Gate' });
      expect(pathGateLink.getAttribute('target')).toBeNull();
      fireEvent.click(pathGateLink);
      expect(pushSpy).toHaveBeenCalledWith(
        {},
        '',
        `/projects/KAN/issues/KAN-1?gateTranscript=${VALID_GATE_UUID}`,
      );
      expect(popSpy).toHaveBeenCalledTimes(2);

      // Collapsible <details> remain functional when suppressRawHtml is false (default)
      const detailsEls = container.querySelectorAll('details.safe-md__details');
      expect(detailsEls).toHaveLength(2);
      expect(container.textContent).toContain('Collapsible body content.');
      expect(container.textContent).toContain('Inline body');

      // Internal sanitized SVG blob <img> and Mermaid preview remain functional
      const svgImg = screen.getByTestId('safe-md-svg-0-img');
      expect(svgImg.getAttribute('src')).toMatch(/^blob:/);
      expect(screen.getByTestId('mermaid-block')).toBeDefined();
    } finally {
      window.removeEventListener('popstate', popSpy);
    }
  });

  it('2a. Exploit Closure: bans blob: on anchor links while preserving safe image URLs', () => {
    expect(isSafeUrl('blob:https://kanban.local/1234')).toBe(false);
    expect(isSafeUrl('BLOB:https://kanban.local/1234')).toBe(false);
    expect(isSafeUrl('  blob:null/abcd  ')).toBe(false);
    expect(isSafeImageUrl('blob:https://kanban.local/1234')).toBe(true);
    expect(isSafeImageUrl('//evil.example/a.png')).toBe(false);
    expect(isSafeImageUrl('/\\evil.example/a.png')).toBe(false);

    const md = [
      '[malicious](blob:https://kanban.local/1234)',
      '',
      '[upper-blob](BLOB:https://kanban.local/5678)',
      '',
      '[safe](https://kanban.local/ok)',
    ].join('\n');

    const { container } = render(<SafeMarkdownPreview markdown={md} />);
    expect(container.querySelector('a[href^="blob:"]')).toBeNull();
    expect(container.querySelector('a[href^="BLOB:"]')).toBeNull();
    expect(screen.queryByRole('link', { name: 'malicious' })).toBeNull();
    expect(screen.queryByRole('link', { name: 'upper-blob' })).toBeNull();
    expect(container.textContent).toContain('malicious');
    expect(container.textContent).toContain('upper-blob');
    expect(screen.getByRole('link', { name: 'safe' })).toBeDefined();
  });

  it('2b. Exploit Closure: rejects external and protocol-relative ?gateTranscript= links from pushState', () => {
    const pushSpy = vi.spyOn(window.history, 'pushState').mockImplementation(() => undefined);

    expect(isGateTranscriptUrl('https://evil.example/?gateTranscript=1')).toBe(false);
    expect(isGateTranscriptUrl('http://evil.example/?gateTranscript=1')).toBe(false);
    expect(isGateTranscriptUrl('//evil.example/?gateTranscript=1')).toBe(false);
    expect(isGateTranscriptUrl('/\\evil.example/?gateTranscript=1')).toBe(false);
    expect(isGateTranscriptUrl('/projects/KAN/issues/KAN-1#?gateTranscript=1')).toBe(false);
    expect(isGateTranscriptUrl('/projects/KAN/issues/KAN-1?other=1')).toBe(false);
    expect(isGateTranscriptUrl('?gateTranscript=1')).toBe(true);
    expect(isGateTranscriptUrl('/projects/KAN/issues/KAN-1?gateTranscript=1')).toBe(true);

    const md = [
      '[evil-https](https://evil.example/?gateTranscript=1)',
      '',
      '[evil-http](http://evil.example/?gateTranscript=1)',
      '',
      '[evil-proto](//evil.example/?gateTranscript=1)',
      '',
      '[evil-backslash](/\\evil.example/?gateTranscript=1)',
    ].join('\n');

    const { container } = render(<SafeMarkdownPreview markdown={md} />);

    // External https/http links render as normal external links with noopener noreferrer, never in-app pushState
    const evilHttps = screen.getByRole('link', { name: 'evil-https' });
    expect(evilHttps.getAttribute('target')).toBe('_blank');
    expect(evilHttps.getAttribute('rel')).toBe('noopener noreferrer');
    expect(evilHttps.className).not.toContain('safe-md__link--in-app');

    const evilHttp = screen.getByRole('link', { name: 'evil-http' });
    expect(evilHttp.getAttribute('target')).toBe('_blank');
    expect(evilHttp.getAttribute('rel')).toBe('noopener noreferrer');

    expect(() => {
      fireEvent.click(evilHttps);
      fireEvent.click(evilHttp);
    }).not.toThrow();
    expect(pushSpy).not.toHaveBeenCalled();

    // Protocol-relative and backslash-prefixed links are completely disarmed (no <a>)
    expect(screen.queryByRole('link', { name: 'evil-proto' })).toBeNull();
    expect(screen.queryByRole('link', { name: 'evil-backslash' })).toBeNull();
    expect(container.querySelectorAll('a')).toHaveLength(2);
  });

  it('2c. Exploit Closure: suppresses single-block and multi-block <details>, <br>, and <hr> HTML when suppressRawHtml={true}', () => {
    const md = [
      '<details open><summary>Spoof Single</summary>Hidden single body</details>',
      '',
      '<details open>',
      '<summary>Spoof Multi</summary>',
      '',
      'Multi body paragraph',
      '',
      '</details>',
      '',
      '<br/>',
      '',
      '<hr/>',
      '',
      'Safe markdown paragraph.',
    ].join('\n');

    const { container } = render(<SafeMarkdownPreview markdown={md} suppressRawHtml={true} />);
    expect(container.querySelector('details')).toBeNull();
    expect(container.querySelector('summary')).toBeNull();
    expect(container.querySelector('br')).toBeNull();
    expect(container.querySelector('hr')).toBeNull();
    expect(container.textContent).not.toContain('Spoof Single');
    expect(container.textContent).not.toContain('Spoof Multi');
    expect(container.textContent).toContain('Safe markdown paragraph.');
  });

  it('2d. Exploit Closure: unclosed inline <script>/<style> tags suppress tag tokens without swallowing trailing plain text', () => {
    // Unclosed <script> and <style> preserve trailing text
    const unclosedScript = render(
      <SafeMarkdownPreview markdown="Hello <script> world" suppressRawHtml={true} />,
    );
    expect(unclosedScript.container.querySelector('script')).toBeNull();
    expect(unclosedScript.container.textContent).toBe('Hello  world');
    unclosedScript.unmount();

    const unclosedStyle = render(
      <SafeMarkdownPreview markdown="Hello <style> world" suppressRawHtml={true} />,
    );
    expect(unclosedStyle.container.querySelector('style')).toBeNull();
    expect(unclosedStyle.container.textContent).toBe('Hello  world');
    unclosedStyle.unmount();

    // Matched <script>...</script> and <style>...</style> suppress inner payload and preserve trailing text
    const matchedScript = render(
      <SafeMarkdownPreview
        markdown="Hello <script>alert(1)</script> world"
        suppressRawHtml={true}
      />,
    );
    expect(matchedScript.container.querySelector('script')).toBeNull();
    expect(matchedScript.container.textContent).not.toContain('alert(1)');
    expect(matchedScript.container.textContent).toBe('Hello  world');
    matchedScript.unmount();

    const matchedStyle = render(
      <SafeMarkdownPreview
        markdown="Hello <style>body{display:none}</style> world"
        suppressRawHtml={true}
      />,
    );
    expect(matchedStyle.container.querySelector('style')).toBeNull();
    expect(matchedStyle.container.textContent).not.toContain('display:none');
    expect(matchedStyle.container.textContent).toBe('Hello  world');
    matchedStyle.unmount();

    // Mixed unclosed <script> + matched <style> + trailing text + stray closing tag
    const mixed = render(
      <SafeMarkdownPreview
        markdown="Start <script> mid <style>body{}</style> end </script> tail"
        suppressRawHtml={true}
      />,
    );
    expect(mixed.container.textContent).not.toContain('body{}');
    // Note: <script> ... </script> matched pair suppresses between them while preserving Start and tail
    expect(mixed.container.textContent).toContain('Start');
    expect(mixed.container.textContent).toContain('tail');
    mixed.unmount();

    // Unclosed <script> preceding matched <style> when no </script> exists anywhere
    const unclosedThenMatched = render(
      <SafeMarkdownPreview
        markdown="Start <script> keep-mid <style>secret{}</style> keep-tail"
        suppressRawHtml={true}
      />,
    );
    expect(unclosedThenMatched.container.textContent).toContain('Start');
    expect(unclosedThenMatched.container.textContent).toContain('keep-mid');
    expect(unclosedThenMatched.container.textContent).not.toContain('secret{}');
    expect(unclosedThenMatched.container.textContent).toContain('keep-tail');
    unclosedThenMatched.unmount();

    // Self-closing <script src="x.js" /> does not swallow trailing text
    const selfClosing = render(
      <SafeMarkdownPreview
        markdown='Lead <script src="x.js" /> trail'
        suppressRawHtml={true}
      />,
    );
    expect(selfClosing.container.textContent).toBe('Lead  trail');
    selfClosing.unmount();
  });

  it('3. Environment & Mode Compatibility Parity: handles suppressRawHtml toggle, disableMedia, airGapMode, and zero inline JSX style', () => {
    const md = [
      '![remote](https://cdn.example.org/pic.png)',
      '',
      '<details><summary>Mode Note</summary>Visible when raw HTML allowed</details>',
      '',
      '[Check gate](?gateTranscript=' + VALID_GATE_UUID + ')',
      '',
      '[Bad blob](blob:https://kanban.local/9999)',
    ].join('\n');

    const fullMode = render(
      <SafeMarkdownPreview markdown={md} suppressRawHtml={false} airGapMode={true} />,
    );
    expect(fullMode.container.querySelectorAll('details')).toHaveLength(1);
    expect(fullMode.container.querySelector('a[href^="blob:"]')).toBeNull();
    expect(fullMode.container.querySelector('[style]:not(.media-viewport__img)')).toBeNull();
    fullMode.unmount();

    const strictMode = render(
      <SafeMarkdownPreview
        markdown={md}
        suppressRawHtml={true}
        disableMedia={true}
        airGapMode={true}
      />,
    );
    expect(strictMode.container.querySelectorAll('details')).toHaveLength(0);
    expect(strictMode.container.querySelector('img')).toBeNull();
    expect(strictMode.container.querySelector('a[href^="blob:"]')).toBeNull();
    expect(strictMode.container.querySelector('[style]')).toBeNull();
    strictMode.unmount();

    // Mode parity with resolveAttachmentUrl (both valid and invalid attachment:// links) and GFM callout
    const resolvedLinks = render(
      <SafeMarkdownPreview
        markdown={[
          `[valid-att](attachment://att_${VALID_GATE_UUID})`,
          '',
          '[invalid-att](attachment://not-a-uuid)',
          '',
          '> [!WARNING]',
          '> Mode warning body',
        ].join('\n')}
        resolveAttachmentUrl={(id) => `/api/v1/attachments/${id}?token=abc`}
      />,
    );
    expect(screen.getByRole('link', { name: 'valid-att' }).getAttribute('href')).toBe(
      `/api/v1/attachments/${VALID_GATE_UUID}?token=abc`,
    );
    expect(screen.queryByRole('link', { name: 'invalid-att' })).toBeNull();
    expect(resolvedLinks.container.querySelector('[data-callout-variant="warning"]')).not.toBeNull();
    resolvedLinks.unmount();

    // Direct renderInlineNodes check with stray closing tag, mismatched </style> after <script>, comments, and empty html node
    const inlineOut = renderInlineNodes(
      [
        { type: 'text', value: 'A ' },
        { type: 'html', value: '</script>' },
        { type: 'text', value: 'B ' },
        { type: 'html', value: '<script type="module">' },
        { type: 'html', value: '</style>' },
        { type: 'html', value: '<!-- comment -->' },
        { type: 'html' },
        { type: 'text', value: 'C' },
      ],
      'parity',
      { suppressRawHtml: true },
    );
    expect(inlineOut).toEqual(['A ', 'B ', 'C']);
  });

  it('4. Resource, Concurrency & Boundary Limits: handles deeply nested blocks, 100-row tables, and large inline HTML streams', () => {
    // Deeply nested blockquotes (12 levels) + nested details when suppressRawHtml=false vs true
    const deepQuote = `${'> '.repeat(12)}Deep leaf text`;
    const tableRows = [
      '| ColA | ColB |',
      '| :--- | ---: |',
      ...Array.from({ length: 100 }, (_, idx) => `| row-${String(idx)} | ${String(idx)} |`),
    ].join('\n');
    const inlineSpam = Array.from({ length: 40 }, (_, i) => `item${String(i)} <script> `).join('') + 'FINAL_TAIL';

    const { container: c1 } = render(
      <SafeMarkdownPreview markdown={`${deepQuote}\n\n${tableRows}\n\n${inlineSpam}`} suppressRawHtml={true} />,
    );
    expect(c1.querySelectorAll('blockquote')).toHaveLength(12);
    expect(c1.querySelectorAll('tbody tr')).toHaveLength(100);
    expect(c1.textContent).toContain('Deep leaf text');
    expect(c1.textContent).toContain('FINAL_TAIL');
    expect(c1.querySelector('script')).toBeNull();
  });
});
