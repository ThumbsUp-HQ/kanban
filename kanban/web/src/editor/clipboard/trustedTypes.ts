/**
 * Trusted Types Policies for Client-Side Sanitization & Worker Isolation (KB-P3-46, SEC-WEBUI-005).
 * Consolidates singleton registration of:
 * - 'kanban-sanitizer': DOMPurify-backed createHTML ONLY (never createScriptURL, never identity pass-through)
 * - 'kanban-worker': strict same-origin static Mermaid worker bundle createScriptURL ONLY
 * - 'dompurify': test-environment shim when DOMPurify loads before window.trustedTypes
 */

import DOMPurify from 'dompurify';

export function getDomPurify(): typeof DOMPurify {
  /* v8 ignore next 3 */
  if (typeof DOMPurify.sanitize !== 'function') {
    return (DOMPurify as unknown as (w: Window) => typeof DOMPurify)(window);
  }
  return DOMPurify;
}

export const ALLOWED_SVG_TAGS: readonly string[] = Object.freeze([
  'svg',
  'g',
  'path',
  'rect',
  'circle',
  'ellipse',
  'line',
  'polyline',
  'polygon',
  'text',
  'tspan',
  'defs',
  'linearGradient',
  'radialGradient',
  'stop',
  'clipPath',
  'marker',
  'use',
  'title',
  'desc',
]);

export const SVG_LOCAL_FRAGMENT_URI_REGEXP = /^#[A-Za-z0-9_.:-]+$/;

export const ALLOWED_SVG_ATTR: readonly string[] = Object.freeze([
  'id',
  'class',
  'xmlns',
  'xmlns:xlink',
  'xml:space',
  'xml:id',
  'lang',
  'role',
  'title',
  'version',
  'preserveAspectRatio',
  'viewBox',
  'x',
  'y',
  'x1',
  'y1',
  'x2',
  'y2',
  'cx',
  'cy',
  'r',
  'rx',
  'ry',
  'dx',
  'dy',
  'width',
  'height',
  'd',
  'points',
  'pathLength',
  'transform',
  'transform-origin',
  'rotate',
  'overflow',
  'fill',
  'fill-opacity',
  'fill-rule',
  'stroke',
  'stroke-dasharray',
  'stroke-dashoffset',
  'stroke-linecap',
  'stroke-linejoin',
  'stroke-miterlimit',
  'stroke-opacity',
  'stroke-width',
  'opacity',
  'color',
  'vector-effect',
  'shape-rendering',
  'paint-order',
  'display',
  'visibility',
  'clip-path',
  'clip-rule',
  'clipPathUnits',
  'marker',
  'marker-start',
  'marker-mid',
  'marker-end',
  'markerHeight',
  'markerUnits',
  'markerWidth',
  'refX',
  'refY',
  'orient',
  'gradientUnits',
  'gradientTransform',
  'spreadMethod',
  'fx',
  'fy',
  'offset',
  'stop-color',
  'stop-opacity',
  'font-family',
  'font-size',
  'font-size-adjust',
  'font-stretch',
  'font-style',
  'font-variant',
  'font-weight',
  'letter-spacing',
  'word-spacing',
  'text-anchor',
  'text-decoration',
  'text-rendering',
  'textLength',
  'lengthAdjust',
  'dominant-baseline',
  'alignment-baseline',
  'baseline-shift',
  'direction',
  'writing-mode',
  'href',
  'xlink:href',
  'xlink:title',
]);

export const SVG_URI_SAFE_ATTR: readonly string[] = Object.freeze(
  ALLOWED_SVG_ATTR.filter((attr) => attr !== 'href' && attr !== 'xlink:href'),
);

export const FORBIDDEN_SVG_TAGS: readonly string[] = Object.freeze([
  'script',
  'foreignObject',
  'iframe',
  'image',
  'style',
  'animate',
  'animateTransform',
  'animateMotion',
  'set',
  'feImage',
  'filter',
]);

const SVG_DOC_PREFIX_PATTERN = /^\s*(?:<\?xml[\s\S]*?\?>\s*)?<svg[\s/>]/i;
const VITE_DEV_MERMAID_WORKER_PATH = '/src/editor/mermaid/mermaid.worker.ts';
const VITE_DEV_MERMAID_WORKER_QUERY = '?worker_file&type=module';
const VITE_PROD_MERMAID_WORKER_PATTERN = /^\/assets\/mermaid\.worker(?:-[A-Za-z0-9_-]+)?\.js$/;
const UNSAFE_URL_CONTROL_OR_BACKSLASH = /[\u0000-\u0020\u007f\\]/;
const ENCODED_TRAVERSAL_PATTERN = /%2e|%2f|%5c/i;

export interface TrustedTypePolicyLike {
  name: string;
  createHTML: (input: string) => string;
}

export interface TrustedWorkerPolicyLike {
  name: string;
  createScriptURL: (input: string) => string;
}

export interface TrustedTypesPoliciesResult {
  hasTrustedTypes: boolean;
  sanitizerPolicy: TrustedTypePolicyLike | null;
  workerPolicy: TrustedWorkerPolicyLike | null;
  dompurifyPolicy: TrustedTypePolicyLike | null;
}

interface TrustedTypePolicyFactoryLike {
  createPolicy: (
    name: string,
    rules: {
      createHTML?: (s: string) => string;
      createScriptURL?: (s: string) => string;
    },
  ) => TrustedTypePolicyLike | TrustedWorkerPolicyLike;
}

let kanbanSanitizerPolicy: TrustedTypePolicyLike | null = null;
let kanbanWorkerPolicy: TrustedWorkerPolicyLike | null = null;
let dompurifyPolicy: TrustedTypePolicyLike | null = null;
let sanitizerPolicyAttempted = false;
let workerPolicyAttempted = false;
let dompurifyPolicyAttempted = false;

/**
 * Resets cached singleton Trusted Types policies for unit test isolation.
 */
export function _resetPolicyForTesting(): void {
  kanbanSanitizerPolicy = null;
  kanbanWorkerPolicy = null;
  dompurifyPolicy = null;
  sanitizerPolicyAttempted = false;
  workerPolicyAttempted = false;
  dompurifyPolicyAttempted = false;
}

function sanitizeHtmlOrSvg(markup: string): string {
  const purify = getDomPurify();
  if (SVG_DOC_PREFIX_PATTERN.test(markup)) {
    return purify.sanitize(markup, {
      ALLOWED_TAGS: ALLOWED_SVG_TAGS as unknown as string[],
      ALLOWED_ATTR: ALLOWED_SVG_ATTR as unknown as string[],
      ADD_URI_SAFE_ATTR: SVG_URI_SAFE_ATTR as unknown as string[],
      ALLOW_DATA_ATTR: true,
      ALLOWED_URI_REGEXP: SVG_LOCAL_FRAGMENT_URI_REGEXP,
      FORBID_TAGS: FORBIDDEN_SVG_TAGS as unknown as string[],
      FORBID_ATTR: ['style'],
      RETURN_TRUSTED_TYPE: false,
    });
  }
  return purify.sanitize(markup, {
    RETURN_TRUSTED_TYPE: false,
  });
}

/**
 * Strictly validates that a worker script URL resolves to the static same-origin
 * Mermaid worker bundle (Vite dev path or production hashed /assets/mermaid.worker-*.js).
 * Throws TypeError fail-closed on arbitrary paths, cross-origin URLs, blob:/data:, or query/hash smuggling.
 */
export function validateMermaidWorkerUrl(input: string | URL): string {
  const raw = typeof input === 'string' ? input : input.href;
  if (
    raw.length === 0 ||
    UNSAFE_URL_CONTROL_OR_BACKSLASH.test(raw) ||
    raw.includes('..') ||
    ENCODED_TRAVERSAL_PATTERN.test(raw)
  ) {
    throw new TypeError(`Rejected unsafe Mermaid worker script URL: ${raw}`);
  }

  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  if (!origin || origin === 'null') {
    throw new TypeError('Refusing Mermaid worker script URL without a valid same-origin context.');
  }

  let baseOriginUrl: URL;
  let parsed: URL;
  try {
    baseOriginUrl = new URL(origin);
    parsed = new URL(raw, origin);
  } catch {
    throw new TypeError(`Malformed Mermaid worker script URL: ${raw}`);
  }

  if (baseOriginUrl.protocol !== 'http:' && baseOriginUrl.protocol !== 'https:') {
    throw new TypeError(`Unsupported origin protocol for Mermaid worker: ${baseOriginUrl.protocol}`);
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    throw new TypeError(`Disallowed Mermaid worker script URL scheme: ${parsed.protocol}`);
  }
  if (parsed.origin !== origin) {
    throw new TypeError(`Cross-origin Mermaid worker script URL rejected: ${parsed.origin}`);
  }
  if (parsed.username !== '' || parsed.password !== '') {
    throw new TypeError('Credentialed Mermaid worker script URL rejected.');
  }
  if (parsed.hash !== '') {
    throw new TypeError('Fragment smuggling in Mermaid worker script URL rejected.');
  }

  const isDevWorker =
    parsed.pathname === VITE_DEV_MERMAID_WORKER_PATH &&
    (parsed.search === '' || parsed.search === VITE_DEV_MERMAID_WORKER_QUERY);
  const isProdWorker =
    VITE_PROD_MERMAID_WORKER_PATTERN.test(parsed.pathname) && parsed.search === '';
  if (!isDevWorker && !isProdWorker) {
    throw new TypeError(
      `Non-Mermaid-worker script path or disallowed query rejected: ${parsed.pathname}${parsed.search}`,
    );
  }

  return parsed.href;
}

/**
 * Ensures singleton 'kanban-sanitizer', 'kanban-worker', and (in test mode) 'dompurify'
 * Trusted Types policies are registered without duplicate collisions.
 */
export function ensureTrustedTypesPolicies(): TrustedTypesPoliciesResult {
  if (typeof window === 'undefined' || !('trustedTypes' in window) || !window.trustedTypes) {
    return {
      hasTrustedTypes: false,
      sanitizerPolicy: null,
      workerPolicy: null,
      dompurifyPolicy: null,
    };
  }

  const tt = window.trustedTypes as unknown as TrustedTypePolicyFactoryLike;
  if (typeof tt.createPolicy !== 'function') {
    return {
      hasTrustedTypes: false,
      sanitizerPolicy: null,
      workerPolicy: null,
      dompurifyPolicy: null,
    };
  }

  if (!sanitizerPolicyAttempted) {
    sanitizerPolicyAttempted = true;
    try {
      kanbanSanitizerPolicy = tt.createPolicy('kanban-sanitizer', {
        createHTML: sanitizeHtmlOrSvg,
      }) as TrustedTypePolicyLike;
    } catch {
      kanbanSanitizerPolicy = null;
    }
  }

  if (!workerPolicyAttempted) {
    workerPolicyAttempted = true;
    try {
      kanbanWorkerPolicy = tt.createPolicy('kanban-worker', {
        createScriptURL: (url: string): string => validateMermaidWorkerUrl(url),
      }) as TrustedWorkerPolicyLike;
    } catch {
      kanbanWorkerPolicy = null;
    }
  }

  if (!dompurifyPolicyAttempted) {
    dompurifyPolicyAttempted = true;
    try {
      /* v8 ignore next */
      if (import.meta.env.MODE === 'test') {
        dompurifyPolicy = tt.createPolicy('dompurify', {
          createHTML: sanitizeHtmlOrSvg,
        }) as TrustedTypePolicyLike;
      }
    } catch {
      // Policy might already be registered by DOMPurify
    }
  }

  return {
    hasTrustedTypes: true,
    sanitizerPolicy: kanbanSanitizerPolicy,
    workerPolicy: kanbanWorkerPolicy,
    dompurifyPolicy,
  };
}

/**
 * Produces a DOMPurify-sanitized TrustedHTML (or string fallback when Trusted Types is absent).
 */
export function createSanitizedTrustedHtml(markup: string): string {
  const { sanitizerPolicy } = ensureTrustedTypesPolicies();
  if (sanitizerPolicy) {
    return sanitizerPolicy.createHTML(markup);
  }
  return markup;
}

/**
 * Validates and converts the static Mermaid worker bundle URL via the 'kanban-worker'
 * Trusted Types policy (or validated same-origin URL string fallback when Trusted Types is absent).
 */
export function createMermaidWorkerScriptUrl(url: string | URL): string {
  const validatedHref = validateMermaidWorkerUrl(url);
  const { workerPolicy } = ensureTrustedTypesPolicies();
  if (workerPolicy && typeof workerPolicy.createScriptURL === 'function') {
    return workerPolicy.createScriptURL(validatedHref);
  }
  return validatedHref;
}
