/**
 * Hidden-DOM Paste-Jacking Pruner & Invisible Unicode Stripper (KB-P3-46, S5.2, S3.5).
 * Executes Step A client-side sanitization BEFORE stripping inline style attributes.
 */

import { ensureTrustedTypesPolicies, getDomPurify } from './trustedTypes';

export const MAX_PASTE_HTML_BYTES = 2_097_152; // 2 MiB
export const MAX_DOM_NODES = 50_000;
export const MAX_DOM_DEPTH = 256;
export const OPACITY_THRESHOLD = 0.05;
export const FONT_SIZE_THRESHOLD = 1;
export const OFF_SCREEN_MIN = -999;
export const OFF_SCREEN_MAX = 9999;
export const CONTRAST_THRESHOLD = 1.15;

const UNICODE_MAX = 0x10ffff;
const SURROGATE_MIN = 0xd800;
const SURROGATE_MAX = 0xdfff;

/**
 * Invisible prompt-injection Unicode & control characters stripped across all text outputs:
 * - U+00AD (Soft hyphen), U+061C (Arabic letter mark)
 * - U+200B..U+200F (Zero-width spaces, directional marks)
 * - U+202A..U+202E (Bidirectional overrides)
 * - U+2060..U+206F (Word joiners, invisible operators, BiDi isolates U+2066..U+2069)
 * - U+FEFF (BOM / Zero-width no-break space)
 * - U+E0000..U+E007F (Unicode Tag block)
 * - C0/C1 control characters excluding TAB (0x09), LF (0x0A), and CR (0x0D)
 */
export const INVISIBLE_UNICODE_REGEX =
  /[\u00AD\u061C\u200B-\u200F\u202A-\u202E\u2060-\u206F\uFEFF\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F-\u009F]|[\u{E0000}-\u{E007F}]/gu;

const LONE_SURROGATE_REGEX =
  /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g;

/**
 * Strips invisible Unicode, BiDi, Tag-block, control characters, and lone UTF-16 surrogates from text.
 */
export function stripInvisibleUnicode(text: string): string {
  return text.replace(INVISIBLE_UNICODE_REGEX, '').replace(LONE_SURROGATE_REGEX, '');
}

export interface PruneOptions {
  maxNodes?: number | undefined;
  maxDepth?: number | undefined;
}

export interface PruneResult {
  prunedHtml: string;
  prunedHiddenNodes: number;
}

interface RgbColor {
  r: number;
  g: number;
  b: number;
}

const NAMED_COLORS: Record<string, RgbColor> = {
  white: { r: 255, g: 255, b: 255 },
  black: { r: 0, g: 0, b: 0 },
  red: { r: 255, g: 0, b: 0 },
  green: { r: 0, g: 128, b: 0 },
  blue: { r: 0, g: 0, b: 255 },
  yellow: { r: 255, g: 255, b: 0 },
  cyan: { r: 0, g: 255, b: 255 },
  magenta: { r: 255, g: 0, b: 255 },
  gray: { r: 128, g: 128, b: 128 },
  grey: { r: 128, g: 128, b: 128 },
  silver: { r: 192, g: 192, b: 192 },
  maroon: { r: 128, g: 0, b: 0 },
  olive: { r: 128, g: 128, b: 0 },
  lime: { r: 0, g: 255, b: 0 },
  aqua: { r: 0, g: 255, b: 255 },
  teal: { r: 0, g: 128, b: 128 },
  navy: { r: 0, g: 0, b: 128 },
};

function parseRgbChannel(token: string): number {
  if (token.endsWith('%')) {
    const pct = Math.min(100, Math.max(0, Number(token.slice(0, -1))));
    return Math.round((pct / 100) * 255);
  }
  return Math.min(255, Math.max(0, Math.round(Number(token))));
}

export function parseColor(colorStr: string | null | undefined): RgbColor | null {
  if (!colorStr) {
    return null;
  }
  const str = colorStr.trim().toLowerCase();
  if (str === 'transparent' || str === 'currentcolor' || str === 'inherit' || str === 'initial' || str === 'unset') {
    return null;
  }

  if (NAMED_COLORS[str]) {
    return NAMED_COLORS[str];
  }

  // Hex: #rgb, #rgba, #rrggbb, #rrggbbaa
  if (str.startsWith('#')) {
    const hex = str.slice(1);
    if (!/^[0-9a-f]+$/i.test(hex)) {
      return null;
    }
    if (hex.length === 3 || hex.length === 4) {
      const r = parseInt(hex.slice(0, 1).repeat(2), 16);
      const g = parseInt(hex.slice(1, 2).repeat(2), 16);
      const b = parseInt(hex.slice(2, 3).repeat(2), 16);
      return { r, g, b };
    }
    if (hex.length === 6 || hex.length === 8) {
      const r = parseInt(hex.slice(0, 2), 16);
      const g = parseInt(hex.slice(2, 4), 16);
      const b = parseInt(hex.slice(4, 6), 16);
      return { r, g, b };
    }
    return null;
  }

  // rgb(...) or rgba(...) with comma or CSS Color 4 space syntax (integers or percentages)
  const rgbMatch =
    /^rgba?\(\s*([0-9]+(?:\.[0-9]+)?%?)\s*[\s,]\s*([0-9]+(?:\.[0-9]+)?%?)\s*[\s,]\s*([0-9]+(?:\.[0-9]+)?%?)/.exec(
      str,
    );
  if (rgbMatch?.[1] && rgbMatch[2] && rgbMatch[3]) {
    return {
      r: parseRgbChannel(rgbMatch[1]),
      g: parseRgbChannel(rgbMatch[2]),
      b: parseRgbChannel(rgbMatch[3]),
    };
  }

  return null;
}

function sRgbToLinear(c: number): number {
  const norm = c / 255;
  return norm <= 0.04045 ? norm / 12.92 : Math.pow((norm + 0.055) / 1.055, 2.4);
}

function relativeLuminance(rgb: RgbColor): number {
  return 0.2126 * sRgbToLinear(rgb.r) + 0.7152 * sRgbToLinear(rgb.g) + 0.0722 * sRgbToLinear(rgb.b);
}

export function computeContrastRatio(c1: RgbColor, c2: RgbColor): number {
  const l1 = relativeLuminance(c1);
  const l2 = relativeLuminance(c2);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

const NON_CONTENT_TAGS = new Set([
  'SCRIPT',
  'STYLE',
  'TEMPLATE',
  'NOSCRIPT',
  'IFRAME',
  'FRAME',
  'OBJECT',
  'EMBED',
  'APPLET',
  'SVG',
  'MATH',
  'META',
  'LINK',
  'HEAD',
  'TITLE',
]);

const NON_CONTENT_TAG_LIST = [
  'script',
  'style',
  'template',
  'noscript',
  'iframe',
  'frame',
  'object',
  'embed',
  'applet',
  'svg',
  'math',
  'meta',
  'link',
  'head',
  'title',
];

const PRUNE_PURIFY_CONFIG = {
  RETURN_DOM: true as const,
  FORBID_TAGS: NON_CONTENT_TAG_LIST,
  ADD_FORBID_CONTENTS: NON_CONTENT_TAG_LIST,
  ADD_ATTR: ['hidden', 'aria-hidden'],
  ALLOWED_URI_REGEXP: /^(?:(?:https?|mailto|attachment):|[^a-z]|[a-z+.-]+(?:[^a-z+.:\-]|$))/i,
};

function isBenignCharsetMeta(el: Element): boolean {
  if (el.tagName.toUpperCase() !== 'META') {
    return false;
  }
  return (
    el.hasAttribute('charset') &&
    !el.hasAttribute('http-equiv') &&
    !el.hasAttribute('name') &&
    !el.hasAttribute('content')
  );
}

function countRemovedNonContentElements(
  removedEntries: readonly ({ element: Node } | { attribute: Attr | null; from: Node })[],
): number {
  const removedElements = new Set<Element>();
  for (const entry of removedEntries) {
    if ('element' in entry && entry.element.nodeType === Node.ELEMENT_NODE) {
      const el = entry.element as Element;
      if (NON_CONTENT_TAGS.has(el.tagName.toUpperCase()) && !isBenignCharsetMeta(el)) {
        removedElements.add(el);
      }
    }
  }

  let count = 0;
  for (const el of removedElements) {
    let ancestor = el.parentElement;
    let coveredByAncestor = false;
    while (ancestor !== null) {
      if (removedElements.has(ancestor)) {
        coveredByAncestor = true;
        break;
      }
      ancestor = ancestor.parentElement;
    }
    if (!coveredByAncestor) {
      count += 1;
    }
  }
  return count;
}

const IMPORTANT_RE = /\s*!\s*important\s*$/i;
const SCALE_FN_RE = /\bscale(?:x|y|3d)?\(([^)]*)\)/gi;
const CSS_NUMERIC_ARG_RE = /^[-+]?(?:\d+(?:\.\d+)?|\.\d+)$/;
const EMPTY_DECLS = new Map<string, string>();

/**
 * Linear-time O(n) check for zero-scale CSS transforms (scale(0), scaleX(0), scaleY(0), scale3d(..., 0, ...))
 * preventing polynomial/exponential ReDoS on adversarial paste-jacking payloads.
 */
export function hasZeroScaleTransform(value: string): boolean {
  SCALE_FN_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = SCALE_FN_RE.exec(value)) !== null) {
    const rawArgs = (match[1] ?? '').split(',');
    if (rawArgs.length === 0 || rawArgs.length > 3) {
      continue;
    }
    for (const rawArg of rawArgs) {
      const arg = rawArg.trim();
      if (CSS_NUMERIC_ARG_RE.test(arg) && Number(arg) === 0) {
        return true;
      }
    }
  }
  return false;
}

/**
 * Strip CSS comments (including unclosed trailing /*...) and decode CSS hex/backslash escapes
 * before matching property names and values.
 */
export function decodeCssEscapes(css: string): string {
  const withoutComments = css.replace(/\/\*[\s\S]*?(?:\*\/|$)/g, '');
  return withoutComments.replace(
    /\\(?:([0-9a-fA-F]{1,6})[ \t\r\n\f]?|([^\r\n\f]))/g,
    (_match, hex: string | undefined, escapedChar: string | undefined) => {
      if (hex !== undefined) {
        const cp = parseInt(hex, 16);
        if (cp > 0 && cp <= UNICODE_MAX && !(cp >= SURROGATE_MIN && cp <= SURROGATE_MAX)) {
          return String.fromCodePoint(cp);
        }
        return '\ufffd';
      }
      /* v8 ignore next */
      return escapedChar ?? '';
    },
  );
}

/**
 * Parse inline style attribute into normalized property -> value map,
 * stripping !important and respecting !important precedence.
 */
export function parseInlineStyleDeclarations(styleVal: string): Map<string, string> {
  const decoded = decodeCssEscapes(styleVal);
  const decls = new Map<string, string>();
  const importantProps = new Set<string>();

  for (const rawPart of decoded.split(';')) {
    const part = rawPart.trim();
    if (!part) continue;
    const colonIdx = part.indexOf(':');
    if (colonIdx === -1) continue;

    const prop = part.slice(0, colonIdx).trim().toLowerCase();
    const valLower = part.slice(colonIdx + 1).trim().toLowerCase();
    if (!prop) continue;

    const isImportant = IMPORTANT_RE.test(valLower);
    const cleanedVal = valLower.replace(IMPORTANT_RE, '').trim();

    if (importantProps.has(prop) && !isImportant) {
      continue;
    }
    if (isImportant) {
      importantProps.add(prop);
    }
    decls.set(prop, cleanedVal);
  }

  return decls;
}

function isLowAlphaColor(col: string): boolean {
  if (col === 'transparent') {
    return true;
  }

  const hexAlphaMatch = /^#([0-9a-f]{4}|[0-9a-f]{8})$/.exec(col);
  if (hexAlphaMatch?.[1]) {
    const h = hexAlphaMatch[1];
    const alpha =
      h.length === 4
        ? parseInt((h[3] ?? /* v8 ignore next */ 'f').repeat(2), 16) / 255
        : parseInt(h.slice(6, 8), 16) / 255;
    if (alpha <= OPACITY_THRESHOLD) {
      return true;
    }
  }

  const commaMatch = /^(?:rgba?|hsla?)\([^)]*,\s*([0-9]*\.?[0-9]+)(%?)\s*\)$/.exec(col);
  if (commaMatch?.[1]) {
    let alpha = Number(commaMatch[1]);
    if (commaMatch[2] === '%') {
      alpha /= 100;
    }
    if (alpha <= OPACITY_THRESHOLD) {
      return true;
    }
  }

  const slashMatch =
    /^(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\([^)]*\/\s*([0-9]*\.?[0-9]+)(%?)\s*\)$/.exec(
      col,
    );
  if (slashMatch?.[1]) {
    let alpha = Number(slashMatch[1]);
    if (slashMatch[2] === '%') {
      alpha /= 100;
    }
    if (alpha <= OPACITY_THRESHOLD) {
      return true;
    }
  }

  return false;
}

function isZeroDimension(val: string | undefined): boolean {
  return val !== undefined && /^0(\.0+)?(px|%|em|rem|pt)?$/.test(val);
}

function isZeroBoxClipping(decls: Map<string, string>): boolean {
  const widthZero = isZeroDimension(decls.get('width')) || isZeroDimension(decls.get('max-width'));
  const heightZero = isZeroDimension(decls.get('height')) || isZeroDimension(decls.get('max-height'));
  const overflowVal =
    decls.get('overflow') ?? decls.get('overflow-x') ?? decls.get('overflow-y');
  const overflowClipped = overflowVal === 'hidden' || overflowVal === 'clip';

  if ((widthZero && heightZero) || ((widthZero || heightZero) && overflowClipped)) {
    return true;
  }
  const clipVal = decls.get('clip');
  if (clipVal && /rect\(\s*0(?:px)?[\s,]+0(?:px)?[\s,]+0(?:px)?[\s,]+0(?:px)?\s*\)/i.test(clipVal)) {
    return true;
  }
  const clipPathVal = decls.get('clip-path');
  if (clipPathVal && /inset\(\s*(?:50|[5-9][0-9]|100)%/i.test(clipPathVal)) {
    return true;
  }
  return false;
}

function isOffScreen(decls: Map<string, string>): boolean {
  for (const prop of ['left', 'top', 'text-indent'] as const) {
    const val = decls.get(prop);
    if (val === undefined) continue;
    const match = /^(-?[0-9]+(?:\.[0-9]+)?)(?:px|em|rem|pt)?$/.exec(val);
    if (match?.[1]) {
      const num = Number(match[1]);
      if (num <= OFF_SCREEN_MIN || num >= OFF_SCREEN_MAX) {
        return true;
      }
    }
  }
  return false;
}

function shouldPruneElement(
  el: HTMLElement,
  ancestorBackground: RgbColor | null,
  decls: Map<string, string>,
): boolean {
  // 1. Non-content tags (normalize case for SVG/MathML elements in HTML5 DOMParser)
  if (NON_CONTENT_TAGS.has(el.tagName.toUpperCase())) {
    return true;
  }

  // 2. HTML attribute hidden or aria-hidden="true"
  if (el.hasAttribute('hidden') || (el.getAttribute('aria-hidden') ?? '').trim().toLowerCase() === 'true') {
    return true;
  }

  if (decls.size === 0) {
    return false;
  }

  // 3. Inline style display:none, visibility:hidden/collapse
  const displayVal = decls.get('display');
  if (displayVal === 'none') {
    return true;
  }
  const visVal = decls.get('visibility');
  if (visVal === 'hidden' || visVal === 'collapse') {
    return true;
  }

  // 4. opacity <= 0.05 (including percentage)
  const opacityVal = decls.get('opacity');
  if (opacityVal !== undefined) {
    const opMatch = /^([0-9]*\.?[0-9]+)(%?)$/.exec(opacityVal);
    if (opMatch?.[1]) {
      let opNum = Number(opMatch[1]);
      if (opMatch[2] === '%') {
        opNum /= 100;
      }
      if (opNum <= OPACITY_THRESHOLD) {
        return true;
      }
    }
  }

  // 5. font-size: 0 or < 1px
  const fontSizeVal = decls.get('font-size');
  if (fontSizeVal !== undefined) {
    const fsMatch = /^([0-9]*\.?[0-9]+)(?:px|pt|em|rem|%|vw|vh)?$/.exec(fontSizeVal);
    if (fsMatch?.[1] && Number(fsMatch[1]) < FONT_SIZE_THRESHOLD) {
      return true;
    }
  }

  // 6. Low-alpha / transparent foreground color & transform:scale(0)
  const colorVal = decls.get('color');
  if (colorVal !== undefined && isLowAlphaColor(colorVal)) {
    return true;
  }
  const transformVal = decls.get('transform');
  if (transformVal !== undefined && hasZeroScaleTransform(transformVal)) {
    return true;
  }

  // 7. Zero-box clipping & clip/clip-path
  if (isZeroBoxClipping(decls)) {
    return true;
  }

  // 8. Off-screen positioning
  if (isOffScreen(decls)) {
    return true;
  }

  // 9. Near-zero contrast (< 1.15)
  const bgVal = decls.get('background-color') ?? decls.get('background');
  const textColor = parseColor(colorVal);
  const bgColor = parseColor(bgVal) ?? ancestorBackground;

  if (textColor && bgColor) {
    const contrast = computeContrastRatio(textColor, bgColor);
    if (contrast < CONTRAST_THRESHOLD) {
      return true;
    }
  }

  return false;
}

/**
 * Step A - Client Hidden-DOM Paste-Jacking Pruner.
 * Walks the parsed DOM fragment, enforces node/depth caps, and deletes hidden subtrees before DOMPurify strips style.
 */
export function pruneHiddenDom(rawHtml: string, options?: PruneOptions): PruneResult {
  if (!rawHtml || rawHtml.trim() === '') {
    return { prunedHtml: '', prunedHiddenNodes: 0 };
  }

  const maxNodes = options?.maxNodes ?? MAX_DOM_NODES;
  const maxDepth = options?.maxDepth ?? MAX_DOM_DEPTH;

  // Enforce 2 MiB cap
  let safeHtml = rawHtml;
  const byteLen = new TextEncoder().encode(safeHtml).length;
  if (byteLen > MAX_PASTE_HTML_BYTES) {
    // Truncate to safe byte limit
    const bytes = new TextEncoder().encode(safeHtml).slice(0, MAX_PASTE_HTML_BYTES);
    safeHtml = new TextDecoder('utf-8', { fatal: false }).decode(bytes);
  }

  ensureTrustedTypesPolicies();
  const purify = getDomPurify();
  const sanitizedBody = purify.sanitize(safeHtml, PRUNE_PURIFY_CONFIG);

  let prunedHiddenNodes = countRemovedNonContentElements(purify.removed);
  /* v8 ignore next 3 */
  if (!sanitizedBody) {
    return { prunedHtml: '', prunedHiddenNodes };
  }
  let visitedNodes = 0;

  function traverse(node: Node, currentBg: RgbColor | null, depth: number): void {
    const children = Array.from(node.childNodes);
    for (const child of children) {
      if (child.nodeType === Node.COMMENT_NODE) {
        // Strip HTML comment nodes unconditionally
        child.remove();
        continue;
      }

      if (child.nodeType === Node.ELEMENT_NODE) {
        const nextDepth = depth + 1;
        visitedNodes++;
        if (visitedNodes > maxNodes || nextDepth > maxDepth) {
          prunedHiddenNodes++;
          child.parentNode?.removeChild(child);
          continue;
        }

        const el = child as HTMLElement;
        const rawStyle = el.getAttribute('style') ?? '';
        const decls = rawStyle !== '' ? parseInlineStyleDeclarations(rawStyle) : EMPTY_DECLS;
        const ownBg = parseColor(decls.get('background-color') ?? decls.get('background'));
        const effectiveBg = ownBg ?? currentBg;

        if (shouldPruneElement(el, effectiveBg, decls)) {
          el.remove();
          prunedHiddenNodes++;
          continue;
        }

        traverse(el, effectiveBg, nextDepth);
        continue;
      }

      // Text and other non-element nodes stay at parent element depth
      visitedNodes++;
      if (visitedNodes > maxNodes) {
        child.parentNode?.removeChild(child);
      }
    }
  }

  traverse(sanitizedBody, null, 0);

  // Strip invisible Unicode from the resulting HTML
  const serialized = sanitizedBody.innerHTML;
  const prunedHtml = stripInvisibleUnicode(serialized);

  return {
    prunedHtml,
    prunedHiddenNodes,
  };
}
