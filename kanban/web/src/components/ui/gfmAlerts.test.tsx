import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { SafeMarkdownPreview } from '../../features/activity/SafeMarkdownPreview';
import { DocMarkdownViewer, resolveSafeDocLinkHref } from '../../features/docs-center/DocMarkdownViewer';
import { parseGfmAlertMarker } from './gfmAlerts';

const ALERT_CASES = [
  { keyword: 'NOTE', variant: 'info', title: 'Note' },
  { keyword: 'TIP', variant: 'tip', title: 'Tip' },
  { keyword: 'IMPORTANT', variant: 'important', title: 'Important' },
  { keyword: 'WARNING', variant: 'warning', title: 'Warning' },
  { keyword: 'CAUTION', variant: 'danger', title: 'Caution' },
] as const;

describe('GFM Alerts in SafeMarkdownPreview & DocMarkdownViewer', () => {
  it.each(ALERT_CASES)(
    'renders > [!$keyword] as Callout variant="$variant" in both SafeMarkdownPreview and DocMarkdownViewer',
    ({ keyword, variant, title }) => {
      const md = `> [!${keyword}]\n> First paragraph for ${keyword}.\n>\n> Second paragraph for ${keyword}.`;

      const safeRes = render(<SafeMarkdownPreview markdown={md} />);
      const safeCallout = safeRes.container.querySelector(`[data-callout-variant="${variant}"]`);
      expect(safeCallout).not.toBeNull();
      expect(safeCallout?.getAttribute('role')).toBe('note');
      expect(safeRes.container.textContent).toContain(title);
      expect(safeRes.container.textContent).toContain(`First paragraph for ${keyword}.`);
      expect(safeRes.container.textContent).toContain(`Second paragraph for ${keyword}.`);
      expect(safeRes.container.querySelectorAll('[role="alert"]')).toHaveLength(0);
      expect(safeRes.container.querySelectorAll('[style]')).toHaveLength(0);
      safeRes.unmount();

      const docRes = render(<DocMarkdownViewer content={md} />);
      const docCallout = docRes.container.querySelector(`[data-callout-variant="${variant}"]`);
      expect(docCallout).not.toBeNull();
      expect(docCallout?.getAttribute('role')).toBe('note');
      expect(docRes.container.textContent).toContain(title);
      expect(docRes.container.textContent).toContain(`First paragraph for ${keyword}.`);
      expect(docRes.container.textContent).toContain(`Second paragraph for ${keyword}.`);
      expect(docRes.container.querySelectorAll('[role="alert"]')).toHaveLength(0);
      expect(docRes.container.querySelectorAll('[style]')).toHaveLength(0);
      docRes.unmount();
    },
  );

  it('rejects XSS, dangerous URIs, and [!NOTE](javascript:alert(1)) link spoofing', () => {
    const hostileMd = [
      '> [!NOTE](javascript:alert(1))',
      '> <script>alert(1)</script><img src=x onerror="alert(1)"><svg onload="alert(1)">',
      '> [bad1](javascript:alert(1)) [bad2](vbscript:msgbox(1)) [bad3](data:text/html,<script>)',
      '> [bad4](//evil.com/phish) [bad5](/\\evil.com/phish)',
    ].join('\n');

    const safeRes = render(<SafeMarkdownPreview markdown={hostileMd} suppressRawHtml />);
    expect(safeRes.container.querySelector('[data-callout-variant]')).toBeNull();
    expect(safeRes.container.querySelector('script')).toBeNull();
    expect(safeRes.container.querySelector('img[onerror]')).toBeNull();
    expect(safeRes.container.querySelector('svg[onload]')).toBeNull();
    const safeLinks = Array.from(safeRes.container.querySelectorAll('a'));
    for (const a of safeLinks) {
      const href = a.getAttribute('href') ?? '';
      expect(href).not.toMatch(/^(?:javascript|vbscript|data):/i);
    }
    safeRes.unmount();

    const docRes = render(<DocMarkdownViewer content={hostileMd} />);
    expect(docRes.container.querySelector('[data-callout-variant]')).toBeNull();
    expect(docRes.container.querySelector('script')).toBeNull();
    expect(docRes.container.querySelector('img[onerror]')).toBeNull();
    expect(docRes.container.querySelector('svg[onload]')).toBeNull();
    expect(resolveSafeDocLinkHref('//evil.com')).toBeNull();
    expect(resolveSafeDocLinkHref('/\\evil.com')).toBeNull();
    expect(resolveSafeDocLinkHref('javascript:alert(1)')).toBeNull();
    docRes.unmount();
  });

  it('never leaks GFM alerts from 3-backtick, nested 4-backtick, or ~~~ tilde code fences', () => {
    const fencedMd = [
      '```markdown',
      '> [!NOTE]',
      '> Inside 3-backtick fence',
      '```',
      '',
      '````markdown',
      '```',
      '> [!WARNING]',
      '> Inside nested 4-backtick fence',
      '```',
      '````',
      '',
      '~~~markdown',
      '> [!CAUTION]',
      '> Inside tilde fence',
      '~~~',
    ].join('\n');

    const safeRes = render(<SafeMarkdownPreview markdown={fencedMd} />);
    expect(safeRes.container.querySelector('[data-callout-variant]')).toBeNull();
    safeRes.unmount();

    const docRes = render(<DocMarkdownViewer content={fencedMd} />);
    expect(docRes.container.querySelector('[data-callout-variant]')).toBeNull();
    expect(docRes.container.textContent).toContain('Inside nested 4-backtick fence');
    docRes.unmount();
  });

  it('strips HTML comments and invisible Unicode around GFM alert markers', () => {
    const md = [
      '<!-- hidden comment -->',
      '> \u200B\u202E[!TIP]',
      '> Clean tip body <!-- inline comment -->',
    ].join('\n');

    const safeRes = render(<SafeMarkdownPreview markdown={md} />);
    expect(safeRes.container.querySelector('[data-callout-variant="tip"]')).not.toBeNull();
    expect(safeRes.container.textContent).not.toContain('hidden comment');
    expect(safeRes.container.textContent).not.toContain('inline comment');
    safeRes.unmount();

    const docRes = render(<DocMarkdownViewer content={md} />);
    expect(docRes.container.querySelector('[data-callout-variant="tip"]')).not.toBeNull();
    expect(docRes.container.textContent).not.toContain('hidden comment');
    expect(docRes.container.textContent).not.toContain('inline comment');
    expect(screen.queryByText(/hidden comment/)).toBeNull();
    docRes.unmount();
  });

  it('parses inline, newline, and bare GFM markers cleanly via parseGfmAlertMarker', () => {
    expect(parseGfmAlertMarker('[!NOTE] Inline text')).toEqual({
      spec: { variant: 'info', title: 'Note' },
      rest: 'Inline text',
    });
    expect(parseGfmAlertMarker('[!WARNING]\r\nNext line')).toEqual({
      spec: { variant: 'warning', title: 'Warning' },
      rest: 'Next line',
    });
    expect(parseGfmAlertMarker('[!CAUTION]')).toEqual({
      spec: { variant: 'danger', title: 'Caution' },
      rest: '',
    });
    expect(parseGfmAlertMarker('[!NOTE](javascript:alert(1))')).toBeNull();
    expect(parseGfmAlertMarker('Plain blockquote')).toBeNull();
  });
});
