import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import React from 'react';
import fs from 'node:fs';
import path from 'node:path';
import {
  SafeMarkdownPreview,
  registerCommentBodyRenderer,
  getCommentBodyRenderer,
  renderInlineContent,
  renderInlineNodes,
  renderBlockNodes,
  isSafeUrl,
  stripTagsToText,
  type MdastNode,
  type RenderContext,
} from './SafeMarkdownPreview';

describe('SafeMarkdownPreview', () => {
  beforeEach(() => {
    registerCommentBodyRenderer(null);
  });

  describe('Test Case 5: Negative / security & rendering', () => {
    it('neutralizes HTML tags (<script>, <img>) by rendering them as escaped text without DOM nodes', () => {
      const malicious = '<script>alert(1)</script><img src="x" onerror="alert(1)" />';
      const { container } = render(<SafeMarkdownPreview markdown={malicious} />);

      expect(container.querySelector('script')).toBeNull();
      expect(container.querySelector('img')).toBeNull();
      expect(container.textContent).toContain('<script>alert(1)</script>');
    });

    it('strips javascript: and vbscript: URIs to plain text without creating clickable links', () => {
      const maliciousLinks = '[click me](javascript:alert(1)) and [vbs](vbscript:evil())';
      const { container } = render(<SafeMarkdownPreview markdown={maliciousLinks} />);

      const links = container.querySelectorAll('a');
      expect(links.length).toBe(0);
      expect(container.textContent).toContain('click me and vbs');
    });

    it('renders safe https: and mailto: links with noopener noreferrer', () => {
      const markdown = 'Visit [Google](https://google.com) or email [Support](mailto:support@example.com)';
      render(<SafeMarkdownPreview markdown={markdown} />);

      const link = screen.getByRole('link', { name: 'Google' });
      expect(link.getAttribute('href')).toBe('https://google.com');
      expect(link.getAttribute('rel')).toBe('noopener noreferrer');

      const mailLink = screen.getByRole('link', { name: 'Support' });
      expect(mailLink.getAttribute('href')).toBe('mailto:support@example.com');
    });

    it('renders fenced code blocks and inline code safely', () => {
      const markdown = 'Here is inline `const x = 42;` and a block:\n\n```typescript\nfunction hello() {\n  return "world";\n}\n```';
      const { container } = render(<SafeMarkdownPreview markdown={markdown} />);

      const inlineCode = screen.getByText('const x = 42;');
      expect(inlineCode.tagName.toLowerCase()).toBe('code');

      const pre = container.querySelector('pre');
      expect(pre).not.toBeNull();
      expect(pre?.textContent).toContain('function hello()');
    });

    it('renders unordered lists with bullet markers', () => {
      const markdown = '- First item\n- Second item\n* Third item';
      const { container } = render(<SafeMarkdownPreview markdown={markdown} />);

      const listItems = container.querySelectorAll('li');
      expect(listItems.length).toBe(3);
      expect(screen.getByText('First item')).toBeDefined();
      expect(screen.getByText('Second item')).toBeDefined();
      expect(screen.getByText('Third item')).toBeDefined();
    });

    it('renders ordered numbered lists with numbers', () => {
      const markdown = '1. First ordered item\n2. Second ordered item';
      const { container } = render(<SafeMarkdownPreview markdown={markdown} />);

      const listItems = container.querySelectorAll('ol li');
      expect(listItems.length).toBe(2);
      expect(screen.getByText('First ordered item')).toBeDefined();
      expect(screen.getByText('Second ordered item')).toBeDefined();
    });

    it('exposes getCommentBodyRenderer', () => {
      expect(getCommentBodyRenderer()).toBeNull();
    });

    it('handles empty paragraphs and multiline whitespace gracefully', () => {
      const { container } = render(<SafeMarkdownPreview markdown={"\n\n   \n\nParagraph 1\n\n\n\nParagraph 2\n\n"} />);
      const paragraphs = container.querySelectorAll('p');
      expect(paragraphs.length).toBe(2);
    });

    it('renders bold and italic formatting', () => {
      const markdown = 'This is **bold** and *italic* text.';
      render(<SafeMarkdownPreview markdown={markdown} />);

      const boldEl = screen.getByText('bold');
      expect(boldEl.tagName.toLowerCase()).toBe('strong');

      const italicEl = screen.getByText('italic');
      expect(italicEl.tagName.toLowerCase()).toBe('em');
    });

    it('renders PDF attachment links as PdfAttachmentCard', () => {
      const uuid = '0196ed42-1111-7000-8000-000000000107';
      const markdown = `See attached doc: [specification.pdf](attachment://att_${uuid})`;
      render(<SafeMarkdownPreview markdown={markdown} />);

      expect(screen.getByTestId('p-0-pdf-0')).toBeDefined();
      expect(screen.getByText('specification.pdf')).toBeDefined();
      const link = screen.getByRole('link', { name: 'Download specification.pdf' });
      expect(link.getAttribute('href')).toBe(`/api/v1/attachments/${uuid}?download=1`);
      expect(link.getAttribute('download')).toBe('specification.pdf');
    });

    it('supports pluggable custom renderer via registerCommentBodyRenderer', () => {
      registerCommentBodyRenderer((md) => {
        if (md.startsWith('CUSTOM:')) {
          return <div data-testid="custom-rendered">{md.slice(7)}</div>;
        }
        return null;
      });

      try {
        const { unmount } = render(<SafeMarkdownPreview markdown="CUSTOM:Hello Custom" />);
        expect(screen.getByTestId('custom-rendered').textContent).toBe('Hello Custom');
        unmount();

        // Default markdown still falls back
        render(<SafeMarkdownPreview markdown="Regular text" />);
        expect(screen.getByText('Regular text')).toBeDefined();
      } finally {
        registerCommentBodyRenderer(null);
      }

      // After unregister, custom prefix renders as standard markdown
      render(<SafeMarkdownPreview markdown="CUSTOM:Hello Custom 2" />);
      expect(screen.queryByTestId('custom-rendered')).toBeNull();
      expect(screen.getByText(/CUSTOM:Hello Custom 2/)).toBeDefined();
    });

    it('renders Markdown images via MediaViewport and disarms unsafe image urls', () => {
      const markdown = 'Here is a photo: ![Sample Photo](https://example.com/photo.png) and unsafe: ![Evil](javascript:alert(1)) and no alt: ![](https://example.com/empty.png) and unsafe no alt: ![](javascript:void(0))';
      const { container } = render(<SafeMarkdownPreview markdown={markdown} />);

      // MediaViewport should be rendered for safe URL
      const mediaViewport = container.querySelector('.media-viewport');
      expect(mediaViewport).not.toBeNull();

      // Unsafe image scheme is converted to alt text
      expect(container.textContent).toContain('Evil');

      // Whitespace only lines before code block
      const wsBeforeBlock = '   \n   \n```\ncode\n```\n   ';
      const { container: wsContainer } = render(<SafeMarkdownPreview markdown={wsBeforeBlock} />);
      expect(wsContainer.querySelector('pre')).not.toBeNull();
    });

    it('renders fenced svg code blocks via MediaViewport and handles unclosed code blocks', () => {
      const svgMarkdown = '```svg\n<svg viewBox="0 0 10 10"><circle cx="5" cy="5" r="5"/></svg>\n```';
      const { container: svgContainer } = render(<SafeMarkdownPreview markdown={svgMarkdown} />);
      expect(svgContainer.querySelector('.media-viewport')).not.toBeNull();

      // Code block without language tag
      const noLangMarkdown = '```\nplain code block\n```';
      const { container: noLangContainer } = render(<SafeMarkdownPreview markdown={noLangMarkdown} />);
      const codeEl = noLangContainer.querySelector('code');
      expect(codeEl).not.toBeNull();
      expect(codeEl?.className).toBe('');

      // Unclosed code block with and without language
      const unclosedMarkdown = '```python\nprint("hello")';
      const { container: unclosedContainer } = render(<SafeMarkdownPreview markdown={unclosedMarkdown} />);
      expect(unclosedContainer.querySelector('pre')).not.toBeNull();
      expect(unclosedContainer.textContent).toContain('print("hello")');

      const unclosedNoLang = '```\nprint("unclosed no lang")';
      const { container: unclosedNoLangContainer } = render(<SafeMarkdownPreview markdown={unclosedNoLang} />);
      expect(unclosedNoLangContainer.querySelector('pre')).not.toBeNull();
    });

    it('renders fenced mermaid code blocks via MermaidBlockView with CRLF and case normalization', () => {
      const mermaidMarkdown = '```MERMAID\r\ngraph TD;\r\n  A-->B;\r\n```';
      render(<SafeMarkdownPreview markdown={mermaidMarkdown} />);
      const mermaidEl = screen.getByTestId('mermaid-block');
      expect(mermaidEl).toBeDefined();
      expect(mermaidEl.getAttribute('data-lang')).toBe('mermaid');
      expect(screen.queryByTestId('mermaid-block-toggle-btn')).toBeNull();
    });

    it('renders fenced svg blocks via createSafeSvgBlobUrl and handles invalid svg safely', () => {
      const md = [
        '```svg',
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>',
        '```',
      ].join('\n');
      render(<SafeMarkdownPreview markdown={md} />);
      const img = screen.getByTestId('safe-md-svg-0-img');
      expect(img.getAttribute('src')).toMatch(/^blob:/);
      expect(img.getAttribute('src')).not.toContain('data:image/svg+xml');

      const badMd = ['```svg', '<svg><unclosed', '```'].join('\n');
      const { unmount } = render(<SafeMarkdownPreview markdown={badMd} />);
      expect(screen.getByTestId('safe-md-svg-0-error')).toBeDefined();
      unmount();
    });

    it('renders h1 through h6 headings and unmounts valid svg blob safely', () => {
      const headingsMd = ['# H1', '## H2', '### H3', '#### H4', '##### H5', '###### H6', '```svg', '<svg xmlns="http://www.w3.org/2000/svg"><circle r="5"/></svg>', '```'].join('\n');
      const { unmount } = render(<SafeMarkdownPreview markdown={headingsMd} />);
      for (const h of ['H1', 'H2', 'H3', 'H4', 'H5', '######']) {
        if (h !== '######') expect(screen.getByText(h)).toBeDefined();
      }
      expect(screen.getByText('H6')).toBeDefined();
      unmount();
    });

    it('switches between ul, ol, headings, plain paragraphs, and pdf/http/unsafe links cleanly', () => {
      const md = [
        '- ul item',
        'plain line right after ul',
        '- another ul',
        '1. ol directly after ul',
        '- ul directly after ol',
        '# Heading after list',
        'Para line',
        '# Heading after para',
        '[spec.pdf](attachment://att_1) [site](https://example.com) [xss](javascript:alert(1)) ![bad](javascript:alert(2))',
      ].join('\n');
      const { container } = render(<SafeMarkdownPreview markdown={md} />);
      expect(container.querySelectorAll('ul')).toHaveLength(2);
      expect(container.querySelectorAll('ol')).toHaveLength(1);
      expect(container.querySelectorAll('h1')).toHaveLength(2);
      expect(container.querySelector('a[href="https://example.com"]')).not.toBeNull();
      expect(container.textContent).toContain('plain line right after ul');
      expect(container.textContent).toContain('xss');
      expect(container.textContent).toContain('bad');

      try {
        registerCommentBodyRenderer(() => <span data-testid="custom-r">Custom</span>);
        render(<SafeMarkdownPreview markdown="hello" />);
        expect(screen.getByTestId('custom-r')).toBeDefined();

        registerCommentBodyRenderer(() => null);
        const { container: fb } = render(<SafeMarkdownPreview markdown="fallback text" />);
        expect(fb.textContent).toContain('fallback text');
      } finally {
        registerCommentBodyRenderer(null);
      }
    });

    it('KAN-580: renders ?gateTranscript= anchor links while stripping arbitrary ?evil=1 and javascript: URLs', () => {
      const md = [
        '[View gate transcript ->](?gateTranscript=exec-580-1)',
        '[Evil Query](?evil=1)',
        '[Evil JS](javascript:alert(1))',
      ].join('\n');
      const { container } = render(<SafeMarkdownPreview markdown={md} />);
      const gateLink = container.querySelector('a[href="?gateTranscript=exec-580-1"]');
      expect(gateLink).not.toBeNull();
      expect(gateLink?.textContent).toBe('View gate transcript ->');
      expect(container.querySelector('a[href="?evil=1"]')).toBeNull();
      expect(container.querySelector('a[href^="javascript:"]')).toBeNull();
    });

    it('renders GFM tables with data-align, zero inline style, escaped pipes, and responsive wrapper', () => {
      const md = [
        '| Field | Center | Amount |',
        '| :--- | :---: | ---: |',
        '| **Host** | `a \\| b` | $42 |',
        '| Latency | < 5ms | ~~$99~~ |',
      ].join('\n');
      const { container } = render(<SafeMarkdownPreview markdown={md} />);

      const wrap = container.querySelector('.safe-md__table-wrap');
      expect(wrap).not.toBeNull();
      const ths = container.querySelectorAll('th');
      expect(ths).toHaveLength(3);
      expect(ths[0]?.getAttribute('data-align')).toBe('left');
      expect(ths[1]?.getAttribute('data-align')).toBe('center');
      expect(ths[2]?.getAttribute('data-align')).toBe('right');
      // Zero inline style attributes for CSP style-src 'self'
      expect(container.querySelectorAll('[style]').length).toBe(0);
      expect(container.textContent).toContain('a | b');
      expect(container.textContent).toContain('< 5ms');
      expect(container.querySelector('del')?.textContent).toBe('$99');
    });

    it('renders blockquotes, task lists, nested lists, hr, tilde fences, and _italic_', () => {
      const md = [
        '> Quoted _emphasis_ and __strong__',
        '',
        '---',
        '',
        '- [x] Done task',
        '- [ ] Open task',
        '  - Nested item',
        '',
        '~~~bash',
        'echo "tilde"',
        '~~~',
      ].join('\n');
      const { container } = render(<SafeMarkdownPreview markdown={md} />);

      expect(container.querySelector('blockquote.safe-md__blockquote')).not.toBeNull();
      expect(container.querySelector('hr.safe-md__hr')).not.toBeNull();
      const checkboxes = container.querySelectorAll('input[type="checkbox"]');
      expect(checkboxes).toHaveLength(2);
      expect((checkboxes[0] as HTMLInputElement).checked).toBe(true);
      expect((checkboxes[0] as HTMLInputElement).disabled).toBe(true);
      expect((checkboxes[1] as HTMLInputElement).checked).toBe(false);
      expect(container.querySelector('ul ul')).not.toBeNull();
      expect(container.querySelector('pre code.language-bash')?.textContent).toContain('echo "tilde"');
    });

    it('handles GFM autolinks and in-app ?gateTranscript= links without full page reload', () => {
      const pushSpy = vi.spyOn(window.history, 'pushState');
      const md = 'Autolink <https://example.com/a> and [View transcript](?gateTranscript=exec_99)';
      render(<SafeMarkdownPreview markdown={md} />);

      const autoLink = screen.getByRole('link', { name: 'https://example.com/a' });
      expect(autoLink.getAttribute('target')).toBe('_blank');

      const transcriptLink = screen.getByRole('link', { name: 'View transcript' });
      expect(transcriptLink.getAttribute('target')).toBeNull();
      transcriptLink.click();
      expect(pushSpy).toHaveBeenCalledWith({}, '', expect.stringContaining('?gateTranscript=exec_99'));
      pushSpy.mockRestore();
    });

    it('renders <details><summary> disclosure blocks safely without executing HTML', () => {
      const md = [
        '<details open>',
        '<summary>Diagnostics</summary>',
        '',
        '- Item 1',
        '',
        '</details>',
        '',
        '<details><summary>Compact</summary>Body text</details>',
      ].join('\n');
      const { container } = render(<SafeMarkdownPreview markdown={md} />);
      const details = container.querySelectorAll('details.safe-md__details');
      expect(details).toHaveLength(2);
      expect(container.querySelector('summary.safe-md__summary')?.textContent).toBe('Diagnostics');
      expect(container.textContent).toContain('Item 1');
      expect(container.textContent).toContain('Body text');
    });

    it('covers renderInlineContent, isSafeUrl relative/blocked schemes, breaks, comments, and ordered list start', () => {
      expect(isSafeUrl('//evil.example/x')).toBe(false);
      expect(isSafeUrl('/\\evil')).toBe(false);
      expect(isSafeUrl('#section-1')).toBe(true);
      expect(isSafeUrl('/docs/intro')).toBe(true);
      expect(isSafeUrl('?gateTranscript=1')).toBe(true);

      const inline = renderInlineContent('Hello **world** `code`  \nnext line <!-- hidden --> <br/>', 'inl');
      expect(inline.length).toBeGreaterThan(0);
      expect(renderInlineContent('# Heading inline', 'h-inl').length).toBeGreaterThan(0);
      expect(renderInlineContent('', 'empty')).toEqual([]);

      const md = [
        '3. Third item',
        '4. Fourth item',
        '',
        '> ## Quoted Heading',
        '> Quoted paragraph',
        '',
        '<!-- block comment -->',
        '',
        '<br/>',
        '',
        '<hr/>',
        '',
        '<details>',
        '',
        '<summary>Separate Summary</summary>',
        '',
        '<details>',
        '<summary>Nested</summary>',
        '',
        'Nested body',
        '',
        '</details>',
        '',
        '</details>',
        '',
        '<details>No summary body</details>',
        '',
        '[Anchor](#sec) and [Path](/docs/p) and [file.pdf](/api/v1/attachments/file.pdf) and [unclosed](javascript:alert(1))',
      ].join('\n');
      const { container } = render(<SafeMarkdownPreview markdown={md} />);
      const ol = container.querySelector('ol');
      expect(ol?.getAttribute('start')).toBe('3');
      expect(container.querySelector('hr.safe-md__hr')).not.toBeNull();
      expect(container.querySelector('blockquote h2')?.textContent).toBe('Quoted Heading');
      expect(container.querySelector('a[href="#sec"]')?.getAttribute('target')).toBeNull();
      expect(container.querySelector('a[href="/docs/p"]')?.getAttribute('target')).toBeNull();
      expect(container.textContent).toContain('Separate Summary');
      expect(container.textContent).toContain('Nested body');
      expect(container.textContent).toContain('No summary body');
      expect(container.textContent).not.toContain('block comment');
    });

    it('supports disableMedia and suppressRawHtml at MDAST level', () => {
      const md = [
        'Safe text <script>evil()</script> after and [spec.pdf](attachment://att_1) and ![pic](https://example.com/a.png)',
        '',
        '<div>raw block html</div>',
        '',
        '```mermaid',
        'graph TD; A-->B;',
        '```',
        '',
        '```svg',
        '<svg><circle r="4"/></svg>',
        '```',
      ].join('\n');
      const { container } = render(
        <SafeMarkdownPreview markdown={md} disableMedia={true} suppressRawHtml={true} />,
      );
      expect(container.textContent).toContain('Safe text');
      expect(container.textContent).toContain('after');
      expect(container.textContent).not.toContain('evil()');
      expect(container.textContent).not.toContain('raw block html');
      expect(container.querySelector('.media-viewport')).toBeNull();
      expect(container.querySelector('[data-testid="mermaid-block"]')).toBeNull();
      // PDF link renders as plain safe anchor when disableMedia is true
      expect(container.querySelector('a[href="attachment://att_1"]')).not.toBeNull();
    });

    it('KAN-579 branch coverage: renders a mixed GFM corpus without unsafe DOM', () => {
      const md = [
        '# Heading **bold** *em* ~~del~~ `code`',
        '',
        '<!-- hidden comment -->',
        'line one<br>line two <br/> inline <b>html</b> tail',
        '',
        '![alt text](https://example.com/a.png "title") and ![](blob:abc)',
        '',
        '[ref link][r1] and [titled](https://example.com "Tip") and [empty]() and [mail](mailto:a@b.co)',
        '',
        '[r1]: https://example.com/ref',
        '',
        '- [x] done',
        '- [ ] todo',
        '  - nested',
        '',
        '3. three',
        '4. four',
        '',
        '> quote **inner**',
        '> > deeper',
        '',
        '---',
        '',
        '| A | B |',
        '| - | - |',
        '| `x` | [l](/api/x) |',
        '',
        '```ts',
        'const a = 1;',
        '```',
        '',
        '    indented code',
        '',
        'Footnote[^1] and https://auto.link/path.',
        '',
        '[^1]: the note',
        '',
        '<div>block html</div>',
        '',
        '<script>',
        'alert(1)',
        '</script>',
        '',
        '[bad](data:text/html;base64,AA) [rel](#frag) [abs](/docs/x)',
      ].join('\n');
      const { container } = render(<SafeMarkdownPreview markdown={md} />);
      expect(container.querySelector('script')).toBeNull();
      expect(container.querySelector('a[href^="data:"]')).toBeNull();
      expect(container.textContent).toContain('line two');
      const { container: c2 } = render(
        <SafeMarkdownPreview markdown={md} disableMedia suppressRawHtml />,
      );
      expect(c2.querySelector('script')).toBeNull();
      expect(c2.querySelector('div')).not.toBeNull();
    });

    it('KAN-579 branch coverage: details blocks, PDF cards, nested lists and gate-link clicks', () => {
      const md = [
        '<details open><summary>Open <b>sum</b></summary>inner one</details>',
        '',
        '<details><summary></summary>no summary text</details>',
        '',
        '<details>',
        '<summary>Multi</summary>',
        '',
        'body para',
        '',
        '<details>',
        '<summary>Nested</summary>',
        '',
        'deep',
        '',
        '</details>',
        '',
        '</details>',
        '',
        '<details>',
        '',
        '<summary>Later summary</summary>',
        '',
        'x',
        '',
        '</details>',
        '',
        '<details>',
        '',
        'unterminated body',
        '',
        '[manual.pdf](attachment://att_9) [](attachment://att_10.pdf) [doc](/x/attachments/y/file.pdf)',
        '',
        '1. one',
        '   - sub a',
        '   - sub b',
        '2. two',
        '',
        '- loose',
        '',
        '- items',
        '',
        '[go](?gateTranscript=exec-1)',
        '',
        '```mermaid',
        'graph TD; A-->B',
        '```',
      ].join('\n');
      const { container } = render(<SafeMarkdownPreview markdown={md} />);
      expect(container.querySelectorAll('details').length).toBeGreaterThanOrEqual(3);
      const link = container.querySelector('a[href="?gateTranscript=exec-1"]');
      expect(link).not.toBeNull();
      const pop = vi.fn();
      window.addEventListener('popstate', pop);
      link?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
      expect(pop).toHaveBeenCalled();
      window.removeEventListener('popstate', pop);
      const { container: c2 } = render(
        <SafeMarkdownPreview markdown={md} disableMedia suppressRawHtml />,
      );
      expect(c2.querySelector('script')).toBeNull();
    });

    it('KAN-579 branch coverage: nested link children, path gateTranscript click, disabled image paragraph, and sparse MDAST nodes', () => {
      const md = [
        '[![img-alt](https://example.com/a.png)](https://example.com) and [**bold**](https://example.com) and [](javascript:alert(1))',
        '',
        '[/issues/KAN-1?gateTranscript=exec-2](/issues/KAN-1?gateTranscript=exec-2)',
        '',
        '<details>',
        '',
        '<div>not a summary</div>',
        '',
        '</details>',
      ].join('\n');
      const { container } = render(<SafeMarkdownPreview markdown={md} />);
      const pathGateLink = container.querySelector('a[href="/issues/KAN-1?gateTranscript=exec-2"]');
      expect(pathGateLink).not.toBeNull();
      const pop = vi.fn();
      window.addEventListener('popstate', pop);
      pathGateLink?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
      expect(pop).toHaveBeenCalled();
      window.removeEventListener('popstate', pop);

      // Image-only paragraph with disableMedia produces empty inline content (skip empty <p>)
      const { container: imgDisabled } = render(
        <SafeMarkdownPreview markdown="![pic](https://example.com/a.png)" disableMedia />,
      );
      expect(imgDisabled.querySelector('p')).toBeNull();

      // Defensive sparse/partial MDAST node shapes (optional value/children/align/depth omitted)
      expect(renderInlineNodes(undefined, 'empty')).toEqual([]);
      const inlineSparse = renderInlineNodes(
        [
          { type: 'html' },
          { type: 'text' },
          { type: 'inlineCode' },
          { type: 'image' },
          { type: 'link' },
          { type: 'unknownInline', value: 'raw-val' },
          { type: 'unknownEmpty' },
        ],
        'sp',
        { suppressRawHtml: false },
      );
      expect(inlineSparse.length).toBeGreaterThan(0);

      const inlineSuppressed = renderInlineNodes(
        [{ type: 'html' }],
        'sup',
        { suppressRawHtml: true },
      );
      expect(inlineSuppressed).toEqual([]);

      const ctx: RenderContext = {
        blockIdx: 0,
        svgIdx: 0,
        disableMedia: false,
        suppressRawHtml: false,
      };
      const sparseBlocks: MdastNode[] = [
        undefined as unknown as MdastNode,
        { type: 'heading' },
        { type: 'blockquote' },
        { type: 'list', children: [{}] as MdastNode[] },
        { type: 'list' },
        { type: 'table' },
        {
          type: 'table',
          children: [{ type: 'tableRow' }, { type: 'tableRow' }],
        },
        { type: 'code' },
        { type: 'html' },
        {
          type: 'html',
          value: '<details>',
        },
        { type: 'html' },
        { type: 'html', value: '</details>' },
        { type: 'html', value: '<details>' },
        undefined as unknown as MdastNode,
        { type: 'html', value: '</details>' },
        { type: 'unknownBlock' },
      ];
      const renderedSparse = renderBlockNodes(sparseBlocks, ctx);
      expect(renderedSparse.length).toBeGreaterThan(0);
    });

    it('prevents double-unescaping of &amp;lt; and strips nested tags in stripTagsToText', () => {
      expect(stripTagsToText('&amp;lt;script&amp;gt;')).toBe('&lt;script&gt;');
      expect(
        stripTagsToText('<scr<script>ipt>Hello &amp; &lt;b&gt; &quot;ok&quot; &#39;x&#39;'),
      ).toBe('Hello & <b> "ok" \'x\'');
      expect(stripTagsToText('Empty <> angles')).toBe('Empty  angles');
    });

    it('KAN-955: inline code wraps on word boundaries with compact horizontal padding', () => {
      const cssPath = path.resolve(__dirname, './SafeMarkdownPreview.css');
      const css = fs.readFileSync(cssPath, 'utf-8');
      const ruleMatch = /\.safe-md__inline-code\s*\{([^}]*)\}/.exec(css);
      expect(ruleMatch).not.toBeNull();
      const rule = ruleMatch?.[1] ?? '';
      expect(rule).toContain('overflow-wrap: break-word;');
      expect(rule).toContain('word-break: normal;');
      expect(rule).not.toContain('overflow-wrap: anywhere;');
      expect(rule).toContain('padding: 0.08em 0.28em;');
    });

    it('KAN-955: renders 80-char unbroken hash inside inline code with overflow containment intact', () => {
      const hash80 = 'a1b2c3d4'.repeat(10);
      expect(hash80).toHaveLength(80);
      const longUrl = `https://example.com/${'segment012'.repeat(6)}`;
      const md = `Digest \`${hash80}\` and URL \`${longUrl}\` plus (\`KAN-914\`, \`CfdAreaChart.tsx\`, \`FORCE RLS\`).`;
      const { container } = render(<SafeMarkdownPreview markdown={md} />);

      const outer = container.querySelector('.safe-md-preview');
      expect(outer).not.toBeNull();
      const paragraph = outer?.querySelector('p.safe-md__p');
      expect(paragraph).not.toBeNull();

      const inlineCodes = Array.from(paragraph?.querySelectorAll('code.safe-md__inline-code') ?? []);
      expect(inlineCodes.map((el) => el.textContent)).toEqual([
        hash80,
        longUrl,
        'KAN-914',
        'CfdAreaChart.tsx',
        'FORCE RLS',
      ]);
      expect(paragraph?.textContent).toContain('(KAN-914, CfdAreaChart.tsx, FORCE RLS)');

      // Verify stylesheet preserves container overflow containment alongside break-word inline code
      const cssPath = path.resolve(__dirname, './SafeMarkdownPreview.css');
      const css = fs.readFileSync(cssPath, 'utf-8');
      const containerMatch = /\.safe-md-preview,\s*\.safe-md__details-inner\s*\{([^}]*)\}/.exec(css);
      expect(containerMatch).not.toBeNull();
      const containerRule = containerMatch?.[1] ?? '';
      expect(containerRule).toContain('min-width: 0;');
      expect(containerRule).toContain('max-width: 100%;');
      expect(containerRule).toContain('overflow-wrap: anywhere;');

      const pMatch = /\.safe-md__p\s*\{([^}]*)\}/.exec(css);
      expect(pMatch).not.toBeNull();
      const pRule = pMatch?.[1] ?? '';
      expect(pRule).toContain('min-width: 0;');
      expect(pRule).toContain('max-width: 100%;');
      expect(pRule).toContain('overflow-wrap: anywhere;');
    });
  });
});
