/**
 * Dedicated Mermaid Web Worker (KB-P3-47, S5.3).
 * Offloads beautiful-mermaid pure TypeScript SVG rendering from the main thread.
 * Defense-in-depth firewall validation ensures oversized or hostile inputs are
 * rejected before layout execution.
 */

import './elkWorkerShim';
import { renderMermaidSVG } from 'beautiful-mermaid';
import { sanitizeAndValidateMermaid } from './mermaidFirewall';
import type { MermaidThemeTokens } from './mermaidTheme';

export interface MermaidWorkerRequest {
  readonly requestId: string;
  readonly source: string;
  readonly theme: MermaidThemeTokens;
}

export interface MermaidWorkerSuccessResponse {
  readonly requestId: string;
  readonly ok: true;
  readonly svg: string;
}

export interface MermaidWorkerFailureResponse {
  readonly requestId: string;
  readonly ok: false;
  readonly code: string;
  readonly message: string;
}

export type MermaidWorkerResponse =
  | MermaidWorkerSuccessResponse
  | MermaidWorkerFailureResponse;

export function isDarkSurface(bgSurface: string): boolean {
  const hex = bgSurface.trim().toLowerCase();
  const match = /^#([0-9a-f]{3}|[0-9a-f]{6})$/.exec(hex);
  const raw = match?.[1];
  if (!raw) {
    return false;
  }
  const full =
    raw.length === 3
      ? `${raw.charAt(0)}${raw.charAt(0)}${raw.charAt(1)}${raw.charAt(1)}${raw.charAt(2)}${raw.charAt(2)}`
      : raw;
  const r = Number.parseInt(full.slice(0, 2), 16);
  const g = Number.parseInt(full.slice(2, 4), 16);
  const b = Number.parseInt(full.slice(4, 6), 16);
  return 0.299 * r + 0.587 * g + 0.114 * b < 128;
}

function isAsciiWhitespace(ch: string | undefined): boolean {
  return ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r' || ch === '\f';
}

/**
 * Strips all `<style>...</style>` blocks (including `</style >`, self-closing `<style/>`,
 * nested reconstruction payloads, and fail-closed unclosed blocks) in linear fixpoint passes.
 */
export function stripStyleBlocks(svg: string): string {
  let current = svg;
  for (let pass = 0; pass < 16; pass += 1) {
    const lower = current.toLowerCase();
    let out = '';
    let pos = 0;

    while (pos < current.length) {
      const openIdx = lower.indexOf('<style', pos);
      if (openIdx === -1) {
        out += current.slice(pos);
        break;
      }

      const afterTagIdx = openIdx + 6;
      const boundary = current[afterTagIdx];
      if (
        boundary !== undefined &&
        !isAsciiWhitespace(boundary) &&
        boundary !== '>' &&
        boundary !== '/'
      ) {
        out += current.slice(pos, afterTagIdx);
        pos = afterTagIdx;
        continue;
      }

      out += current.slice(pos, openIdx);
      const openEnd = current.indexOf('>', afterTagIdx);
      if (openEnd === -1) {
        pos = current.length;
        break;
      }

      let back = openEnd - 1;
      while (back >= afterTagIdx && isAsciiWhitespace(current[back])) {
        back -= 1;
      }
      if (current[back] === '/') {
        pos = openEnd + 1;
        continue;
      }

      let searchFrom = openEnd + 1;
      let closeEnd = -1;
      while (searchFrom < current.length) {
        const closeIdx = lower.indexOf('</style', searchFrom);
        if (closeIdx === -1) {
          break;
        }
        let scan = closeIdx + 7;
        while (scan < current.length && isAsciiWhitespace(current[scan])) {
          scan += 1;
        }
        if (current[scan] === '>') {
          closeEnd = scan + 1;
          break;
        }
        searchFrom = closeIdx + 7;
      }

      if (closeEnd === -1) {
        pos = current.length;
        break;
      }
      pos = closeEnd;
    }

    if (out === current) {
      return out;
    }
    current = out;
  }

  // Fail closed if nested <style> reconstruction did not converge within 16 passes
  const remainingStyleIdx = current.toLowerCase().indexOf('<style');
  if (remainingStyleIdx !== -1) {
    return current.slice(0, remainingStyleIdx);
  }
  return current;
}

export function inlineThemeColors(rawSvg: string, theme: MermaidThemeTokens): string {
  const isDark = isDarkSurface(theme.bgSurface);
  const nodeFill = isDark ? '#1f242d' : '#f8fafc';
  const nodeStroke = theme.borderStrong;
  const line = theme.borderStrong;
  const arrow = theme.accentPrimary;
  const text = theme.fgPrimary;
  const textSec = isDark ? '#9ca3af' : '#4b5563';
  const groupHdr = isDark ? '#1e222b' : '#f1f5f9';
  const innerStroke = theme.borderStrong;

  const replacements: Record<string, string> = {
    'var(--bg)': theme.bgSurface,
    'var(--fg)': theme.fgPrimary,
    'var(--surface)': nodeFill,
    'var(--border)': nodeStroke,
    'var(--line)': line,
    'var(--accent)': arrow,
    'var(--muted)': textSec,
    'var(--_arrow)': arrow,
    'var(--_line)': line,
    'var(--_text)': text,
    'var(--_text-sec)': textSec,
    'var(--_text-muted)': textSec,
    'var(--_text-faint)': textSec,
    'var(--_node-fill)': nodeFill,
    'var(--_node-stroke)': nodeStroke,
    'var(--_group-hdr)': groupHdr,
    'var(--_group-fill)': theme.bgSurface,
    'var(--_inner-stroke)': innerStroke,
    'var(--_key-badge)': innerStroke,
  };

  let inlined = rawSvg;
  for (const [v, c] of Object.entries(replacements)) {
    inlined = inlined.replaceAll(v, c);
  }

  // 1. Convert presentation properties from style="..." attributes into pure SVG XML attributes
  const presentationProps = [
    'font-family',
    'font-size',
    'font-weight',
    'fill',
    'stroke',
    'stroke-width',
    'stroke-dasharray',
    'opacity',
    'text-anchor',
    'dominant-baseline',
    'letter-spacing',
  ];

  inlined = inlined.replace(/<([a-zA-Z0-9:-]+)(\s[^>]*)>/g, (fullTag, tagName: string, attrs: string) => {
    const styleMatch = /(?:^|\s)style=(?:"([^"]*)"|'([^']*)')/.exec(attrs);
    if (!styleMatch) {
      return fullTag;
    }
    const styleContent = styleMatch[1] ?? styleMatch[2] ?? '';
    const decls = styleContent.split(';');
    const newAttrs: string[] = [];
    for (const decl of decls) {
      const colonIdx = decl.indexOf(':');
      if (colonIdx === -1) continue;
      const prop = decl.slice(0, colonIdx).trim().toLowerCase();
      const val = decl.slice(colonIdx + 1).trim();
      if (!prop || !val) continue;
      if (presentationProps.includes(prop)) {
        const attrRegex = new RegExp(`(?:^|\\s)${prop}=`, 'i');
        if (!attrRegex.test(attrs)) {
          const escapedVal = val.replace(/"/g, '&quot;');
          newAttrs.push(`${prop}="${escapedVal}"`);
        }
      }
    }
    const cleanAttrs = attrs.replace(/(?:^|\s)style=(?:"[^"]*"|'[^']*')\s*/g, ' ').replace(/\s{2,}/g, ' ');
    const added = newAttrs.length > 0 ? ' ' + newAttrs.join(' ') : '';
    return `<${tagName}${cleanAttrs}${added}>`;
  });

  // 2. Strip all <style> blocks and any remaining inline style="..." attributes
  // to eliminate Chromium CSP style-src 'self' console violation errors on main thread.
  inlined = stripStyleBlocks(inlined);
  let prevInlined: string;
  do {
    prevInlined = inlined;
    inlined = inlined
      .replace(/(?:^|\s)style=(?:"[^"]*"|'[^']*')\s*/gi, ' ')
      .replace(/\s{2,}/g, ' ');
  } while (inlined !== prevInlined);

  // 3. Ensure crisp Inter/system-ui font-family on root <svg> and on <text> elements
  if (!/(?:^|\s)font-family=/i.test(inlined)) {
    inlined = inlined.replace(/(<svg\b[^>]*)/i, `$1 font-family="Inter, system-ui, sans-serif"`);
  }
  inlined = inlined.replace(/<text\b((?:(?!font-family=)[^>])*)>/gi, '<text font-family="Inter, system-ui, sans-serif"$1>');

  return inlined.replace(
    /(<svg\b[^>]*>)/i,
    `$1\n  <rect width="100%" height="100%" fill="${theme.bgSurface}" rx="6" ry="6" data-mermaid-bg="true"/>`,
  );
}

self.onmessage = (event: MessageEvent<MermaidWorkerRequest>): void => {
  const workerSelf = self as unknown as { location?: { origin?: unknown } } | undefined;
  const expectedOrigin =
    typeof workerSelf?.location?.origin === 'string' ? workerSelf.location.origin : '';
  if (event.origin && event.origin !== expectedOrigin) {
    return;
  }
  const { requestId, source, theme } = event.data;

  // 1. Defense-in-depth firewall validation in worker thread
  const firewall = sanitizeAndValidateMermaid(source);
  if (!firewall.ok) {
    const failure: MermaidWorkerFailureResponse = {
      requestId,
      ok: false,
      code: firewall.code,
      message: firewall.message,
    };
    self.postMessage(failure);
    return;
  }

  // 2. Render SVG via beautiful-mermaid with theme tokens
  try {
    const rawSvg = renderMermaidSVG(firewall.sanitizedSource, {
      bg: theme.bgSurface,
      fg: theme.fgPrimary,
      border: theme.borderStrong,
      accent: theme.accentPrimary,
      line: theme.borderStrong,
      surface: theme.bgSurface,
      transparent: false,
    });

    const svg = inlineThemeColors(rawSvg, theme);

    const success: MermaidWorkerSuccessResponse = {
      requestId,
      ok: true,
      svg,
    };
    self.postMessage(success);
  } catch (err: unknown) {
    const failure: MermaidWorkerFailureResponse = {
      requestId,
      ok: false,
      code: 'RENDER_ERROR',
      message: `Mermaid rendering failed: ${String(err)}`,
    };
    self.postMessage(failure);
  }
};
