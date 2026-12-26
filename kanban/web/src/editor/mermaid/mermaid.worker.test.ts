/**
 * Unit Tests for Dedicated Mermaid Web Worker (KB-P3-47, S5.3).
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { DEFAULT_LIGHT_THEME_TOKENS, DEFAULT_DARK_THEME_TOKENS } from './mermaidTheme';
import type {
  inlineThemeColors as InlineThemeColorsFn,
  isDarkSurface as IsDarkSurfaceFn,
  stripStyleBlocks as StripStyleBlocksFn,
} from './mermaid.worker';

describe('mermaid.worker', () => {
  let postedMessages: unknown[] = [];
  let workerHandler: ((e: MessageEvent) => void) | null = null;
  let inlineThemeColors: typeof InlineThemeColorsFn;
  let isDarkSurface: typeof IsDarkSurfaceFn;
  let stripStyleBlocks: typeof StripStyleBlocksFn;

  beforeEach(async () => {
    postedMessages = [];
    if (!workerHandler) {
      vi.stubGlobal('self', {
        location: { origin: 'https://kanban.local' },
        postMessage: vi.fn((msg: unknown) => {
          postedMessages.push(msg);
        }),
        onmessage: null,
      });

      const mod = await import('./mermaid.worker');
      inlineThemeColors = mod.inlineThemeColors;
      isDarkSurface = mod.isDarkSurface;
      stripStyleBlocks = mod.stripStyleBlocks;
      workerHandler = (self as unknown as { onmessage: (e: MessageEvent) => void }).onmessage;
    } else {
      (self as unknown as { location?: { origin: string } }).location = {
        origin: 'https://kanban.local',
      };
      (self as unknown as { postMessage: (msg: unknown) => void }).postMessage = vi.fn((msg: unknown) => {
        postedMessages.push(msg);
      });
    }
  });

  it('handles valid diagram request and posts SVG success response', () => {
    expect(workerHandler).toBeTypeOf('function');

    workerHandler?.({
      data: {
        requestId: 'req_1',
        source: 'flowchart TD\n  A --> B',
        theme: DEFAULT_LIGHT_THEME_TOKENS,
      },
    } as MessageEvent);

    expect(postedMessages).toHaveLength(1);
    const response = postedMessages[0] as {
      requestId: string;
      ok: boolean;
      svg?: string;
    };
    expect(response.requestId).toBe('req_1');
    expect(response.ok).toBe(true);
    expect(response.svg).toContain('<svg');
    expect(response.svg).not.toContain('<style');
    expect(response.svg).not.toMatch(/(?:^|\s)style=/);
    expect(response.svg).toContain('font-family="Inter, system-ui, sans-serif"');
  });

  it('handles firewall rejection in worker and posts failure response', () => {
    workerHandler?.({
      data: {
        requestId: 'req_2',
        source: 'gantt\n  title Unsupported',
        theme: DEFAULT_LIGHT_THEME_TOKENS,
      },
    } as MessageEvent);

    expect(postedMessages).toHaveLength(1);
    const response = postedMessages[0] as {
      requestId: string;
      ok: boolean;
      code?: string;
    };
    expect(response.requestId).toBe('req_2');
    expect(response.ok).toBe(false);
    expect(response.code).toBe('UNSUPPORTED_DIAGRAM_TYPE');
  });

  it('handles beautiful-mermaid syntax/render errors gracefully', () => {
    workerHandler?.({
      data: {
        requestId: 'req_3',
        source: 'flowchart INVALID_DIRECTION\n  A --> B',
        theme: DEFAULT_LIGHT_THEME_TOKENS,
      },
    } as MessageEvent);

    expect(postedMessages).toHaveLength(1);
    const response = postedMessages[0] as {
      requestId: string;
      ok: boolean;
      code?: string;
    };
    expect(response.requestId).toBe('req_3');
    expect(response.ok).toBe(false);
    expect(response.code).toBe('RENDER_ERROR');
  });

  it('renders with dark theme tokens and applies dark surface colors', () => {
    workerHandler?.({
      data: {
        requestId: 'req_4',
        source: 'flowchart TD\n  DarkA --> DarkB',
        theme: DEFAULT_DARK_THEME_TOKENS,
      },
    } as MessageEvent);

    expect(postedMessages).toHaveLength(1);
    const response = postedMessages[0] as {
      requestId: string;
      ok: boolean;
      svg?: string;
    };
    expect(response.requestId).toBe('req_4');
    expect(response.ok).toBe(true);
    expect(response.svg).toContain('fill="#16181d"');
    expect(isDarkSurface('#171a21')).toBe(true);
    expect(isDarkSurface('#111')).toBe(true);
    expect(isDarkSurface('#ffffff')).toBe(false);
    expect(isDarkSurface('rgb(0,0,0)')).toBe(false);
  });

  it('covers inlineThemeColors presentation conversion branches and edge cases', () => {
    // 1. Single-quoted style with presentation props + non-presentation prop + malformed declarations
    const svgWithMixedStyle = `<svg xmlns="http://www.w3.org/2000/svg" font-family="CustomFont">
      <g style='font-size: 14px; display: none; ; invalidColon; :emptyProp; fill: #123456'>
        <rect width="10" height="10" fill="#000" style="fill: #fff; opacity: 0.8" />
        <text style="cursor: pointer;">No presentation</text>
      </g>
    </svg>`;

    const inlined = inlineThemeColors(svgWithMixedStyle, DEFAULT_LIGHT_THEME_TOKENS);
    expect(inlined).not.toContain('<style');
    expect(inlined).not.toMatch(/(?:^|\s)style=/);
    expect(inlined).toContain('font-size="14px"');
    expect(inlined).toContain('opacity="0.8"');
    // fill="#000" was already on rect, so attrRegex prevents duplicate attribute
    expect(inlined).toContain('fill="#000"');
    expect(inlined).toContain('data-mermaid-bg="true"');
  });

  it('strips nested, spaced, self-closing, and unclosed <style> blocks via stripStyleBlocks', () => {
    expect(stripStyleBlocks('<svg><style>.a{fill:red}</style><rect/></svg>')).toBe(
      '<svg><rect/></svg>',
    );
    expect(stripStyleBlocks('<svg><STYLE type="text/css">x</STYLE \t><rect/></svg>')).toBe(
      '<svg><rect/></svg>',
    );
    expect(stripStyleBlocks('<svg><style /><rect/></svg>')).toBe('<svg><rect/></svg>');
    expect(stripStyleBlocks('<svg><sty<style>x</style>le>body{}</style><rect/></svg>')).toBe(
      '<svg><rect/></svg>',
    );
    expect(stripStyleBlocks('<svg><style>unclosed')).toBe('<svg>');
    expect(stripStyleBlocks('<svg><style unclosed-open')).toBe('<svg>');
    expect(stripStyleBlocks('<svg><stylesheet>keep</stylesheet></svg>')).toBe(
      '<svg><stylesheet>keep</stylesheet></svg>',
    );
    expect(stripStyleBlocks('<svg><style>a</style-not-end></style><rect/></svg>')).toBe(
      '<svg><rect/></svg>',
    );

    // 20-layer nested <style> fails closed past the 16-pass cap
    const nested20 =
      '<svg>' + '<sty'.repeat(20) + '<style>x</style>' + 'le>body{}</style>'.repeat(20) + '<rect/></svg>';
    const stripped20 = stripStyleBlocks(nested20);
    expect(stripped20.toLowerCase()).not.toContain('<style');
    expect(stripped20).not.toContain('body{}');
  });

  it('escapes double quotes inside single-quoted style values when promoting presentation attributes', () => {
    const svgWithQuotedFont = `<svg xmlns="http://www.w3.org/2000/svg">
      <text style='font-family: "Inter", sans-serif; fill: #111'>Label</text>
    </svg>`;
    const inlined = inlineThemeColors(svgWithQuotedFont, DEFAULT_LIGHT_THEME_TOKENS);
    expect(inlined).toContain('font-family="&quot;Inter&quot;, sans-serif"');
    expect(inlined).not.toContain('font-family=""Inter"');
    expect(inlined).not.toMatch(/(?:^|\s)style=/);
  });

  it('drops cross-origin postMessage events while allowing empty DedicatedWorker and same-origin events', () => {
    workerHandler?.({
      origin: 'https://evil.example',
      data: {
        requestId: 'req_xorigin',
        source: 'flowchart TD\n  A --> B',
        theme: DEFAULT_LIGHT_THEME_TOKENS,
      },
    } as MessageEvent);
    expect(postedMessages).toHaveLength(0);

    workerHandler?.({
      origin: '',
      data: {
        requestId: 'req_dedicated',
        source: 'flowchart TD\n  A --> B',
        theme: DEFAULT_LIGHT_THEME_TOKENS,
      },
    } as MessageEvent);
    expect(postedMessages).toHaveLength(1);

    workerHandler?.({
      origin: 'https://kanban.local',
      data: {
        requestId: 'req_same_origin',
        source: 'flowchart TD\n  A --> B',
        theme: DEFAULT_LIGHT_THEME_TOKENS,
      },
    } as MessageEvent);
    expect(postedMessages).toHaveLength(2);
  });
});
