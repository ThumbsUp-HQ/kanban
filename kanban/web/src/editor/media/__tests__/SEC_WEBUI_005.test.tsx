/**
 * SEC-WEBUI-005 Security Regression & Boundary Suite (KAN-768, CWE-693).
 * Covers:
 * 1. Authorized Happy-Path Non-Regression (SVG + Mermaid + rich HTML paste w/ 2-step Cmd+Z undo in BOTH init orders under strict no-'allow-duplicates' Trusted Types)
 * 2. Exploit / Bypass Closure ('kanban-sanitizer' has no createScriptURL and is DOMPurify-backed, never identity pass-through; 'kanban-worker' strictly allowlists static Mermaid worker URL and throws TypeError fail-closed; window.Worker is never monkey-patched)
 * 3. Environment & Mode Compatibility Parity (Firefox/Safari fallback without window.trustedTypes, Vite dev vs hashed production asset URL, CSP directive parity)
 * 4. Resource, Concurrency & Boundary Limits (idempotent singleton registration across repeated calls and worker respawns)
 */

import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, cleanup } from '@testing-library/react';
import { EditorState, TextSelection } from 'prosemirror-state';
import { EditorView } from 'prosemirror-view';
import { history, undo } from 'prosemirror-history';
import { editorSchema } from '../../schema';
import { parseMarkdown } from '../../parseMarkdown';
import { serializeMarkdown } from '../../serializeMarkdown';
import { createSourceSlicePlugin } from '../../sourceSlicePlugin';
import { autoConvertPastePlugin } from '../../clipboard/autoConvertPaste';
import {
  ensureTrustedTypesPolicies,
  createMermaidWorkerScriptUrl,
  _resetPolicyForTesting,
} from '../../clipboard/trustedTypes';
import { createSafeSvgBlobUrl, toTrustedScriptUrl } from '../safeSvg';
import { MermaidWorkerClient, getMermaidWorkerUrl } from '../../mermaid/mermaidClient';
import { SafeMarkdownPreview } from '../../../features/activity/SafeMarkdownPreview';
import { PRODUCTION_CSP } from '../../../../e2e/support/csp';

const ALLOWED_CSP_POLICIES = new Set(['kanban-sanitizer', 'kanban-worker', 'dompurify']);

interface StrictTrustedTypesHarness {
  readonly factory: {
    createPolicy: (
      name: string,
      rules: {
        createHTML?: (input: string) => string;
        createScriptURL?: (input: string) => string;
      },
    ) => {
      name: string;
      createHTML?: (input: string) => string;
      createScriptURL?: (input: string) => string;
    };
  };
  readonly registrationCounts: Map<string, number>;
  readonly policies: Map<
    string,
    {
      name: string;
      createHTML?: (input: string) => string;
      createScriptURL?: (input: string) => string;
    }
  >;
}

/**
 * Simulates strict Chromium CSP `trusted-types kanban-sanitizer kanban-worker dompurify`
 * WITHOUT `'allow-duplicates'`: throws TypeError on unlisted or duplicate policy names,
 * and wraps created values in branded TrustedHTML / TrustedScriptURL objects.
 */
function createStrictTrustedTypesHarness(): StrictTrustedTypesHarness {
  const registrationCounts = new Map<string, number>();
  const policies = new Map<
    string,
    {
      name: string;
      createHTML?: (input: string) => string;
      createScriptURL?: (input: string) => string;
    }
  >();

  const factory = {
    createPolicy: (
      name: string,
      rules: {
        createHTML?: (input: string) => string;
        createScriptURL?: (input: string) => string;
      },
    ) => {
      if (!ALLOWED_CSP_POLICIES.has(name)) {
        throw new TypeError(`Refused to create TrustedTypePolicy '${name}': not in CSP allowlist`);
      }
      if (policies.has(name)) {
        throw new TypeError(
          `Failed to execute 'createPolicy' on 'TrustedTypePolicyFactory': Policy with name "${name}" already exists.`,
        );
      }
      registrationCounts.set(name, (registrationCounts.get(name) ?? 0) + 1);

      const policy: {
        name: string;
        createHTML?: (input: string) => string;
        createScriptURL?: (input: string) => string;
      } = { name };

      if (typeof rules.createHTML === 'function') {
        const htmlFn = rules.createHTML;
        policy.createHTML = (input: string): string => {
          const sanitized = htmlFn(input);
          return ({
            __trustedType: 'TrustedHTML',
            toString: () => sanitized,
            valueOf: () => sanitized,
          }) as unknown as string;
        };
      }

      if (typeof rules.createScriptURL === 'function') {
        const scriptUrlFn = rules.createScriptURL;
        policy.createScriptURL = (input: string): string => {
          const validated = scriptUrlFn(input);
          return ({
            __trustedType: 'TrustedScriptURL',
            toString: () => validated,
            valueOf: () => validated,
          }) as unknown as string;
        };
      }

      policies.set(name, policy);
      return policy;
    },
  };

  return { factory, registrationCounts, policies };
}

class PolyfilledClipboardEvent extends Event {
  clipboardData: DataTransfer;
  constructor(
    type: string,
    init?: { clipboardData?: DataTransfer; bubbles?: boolean; cancelable?: boolean },
  ) {
    super(type, init);
    this.clipboardData = init?.clipboardData ?? ({} as DataTransfer);
  }
}

const SafeClipboardEvent =
  typeof ClipboardEvent !== 'undefined' ? ClipboardEvent : PolyfilledClipboardEvent;

function createMockDataTransfer(html: string, text: string): DataTransfer {
  const store: Record<string, string> = {
    'text/html': html,
    'text/plain': text,
  };
  const emptyFiles = [] as unknown as FileList;
  return {
    getData: (format: string) => store[format] ?? '',
    types: Object.keys(store),
    files: emptyFiles,
    items: {
      length: 0,
      add: () => undefined,
      remove: () => undefined,
      clear: () => undefined,
    } as unknown as DataTransferItemList,
    clearData: () => undefined,
    setData: () => undefined,
    dropEffect: 'none',
    effectAllowed: 'none',
  } as unknown as DataTransfer;
}

function runPasteAndTwoStepUndo(): {
  convertedMd: string;
  undo1Text: string;
  undo2Text: string;
} {
  const container = document.createElement('div');
  document.body.appendChild(container);

  const { doc } = parseMarkdown('Initial line.');
  const state = EditorState.create({
    doc,
    schema: editorSchema,
    plugins: [history(), createSourceSlicePlugin(), autoConvertPastePlugin()],
  });
  const view = new EditorView(container, { state });
  const endPos = view.state.doc.content.size - 1;
  view.dispatch(view.state.tr.setSelection(TextSelection.create(view.state.doc, endPos)));

  const dt = createMockDataTransfer(
    '<h2>Architecture</h2><p><strong>Hardened</strong> flow</p>',
    'Architecture Hardened flow',
  );
  const event = new SafeClipboardEvent('paste', {
    clipboardData: dt,
    bubbles: true,
    cancelable: true,
  });
  let handled = false;
  view.someProp('handlePaste', (fn) => {
    handled = Boolean(fn(view, event, view.state.doc.slice(0, 0)));
    return handled;
  });
  expect(handled).toBe(true);
  const convertedMd = serializeMarkdown(view.state.doc, 'Initial line.');

  // Step 1 Cmd+Z: revert Markdown conversion to clean visible plain text
  undo(view.state, (tr) => {
    view.dispatch(tr);
  });
  const undo1Text = view.state.doc.textContent;

  // Step 2 Cmd+Z: revert plain text back to pre-paste state
  undo(view.state, (tr) => {
    view.dispatch(tr);
  });
  const undo2Text = view.state.doc.textContent;

  view.destroy();
  container.remove();
  return { convertedMd, undo1Text, undo2Text };
}

describe('SEC-WEBUI-005 (KAN-768): Consolidated Trusted Types & Worker Isolation', () => {
  let originalTrustedTypesDesc: PropertyDescriptor | undefined;
  let originalWorker: typeof Worker;

  beforeEach(() => {
    originalTrustedTypesDesc = Object.getOwnPropertyDescriptor(window, 'trustedTypes');
    originalWorker = window.Worker;
    _resetPolicyForTesting();
  });

  afterEach(() => {
    cleanup();
    _resetPolicyForTesting();
    window.Worker = originalWorker;
    globalThis.Worker = originalWorker;
    if (originalTrustedTypesDesc) {
      Object.defineProperty(window, 'trustedTypes', originalTrustedTypesDesc);
    } else {
      delete (window as unknown as { trustedTypes?: unknown }).trustedTypes;
    }
    vi.restoreAllMocks();
  });

  describe('1. Authorized Happy-Path Non-Regression (Both Initialization Orders)', () => {
    const validSvg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 60">
      <defs><linearGradient id="g"><stop offset="0%" stop-color="#2563eb"/></linearGradient></defs>
      <rect width="120" height="60" fill="url(#g)"/>
    </svg>`;

    function installCapturingWorkerClass(): { spawnedUrls: unknown[]; NativeWorkerRef: typeof Worker } {
      const spawnedUrls: unknown[] = [];
      class CapturingWorker implements Worker {
        public postMessage = vi.fn((msg: { requestId: string }) => {
          queueMicrotask(() => {
            this.onmessage?.({
              data: {
                requestId: msg.requestId,
                ok: true,
                svg: '<svg xmlns="http://www.w3.org/2000/svg"><rect width="20" height="20"/></svg>',
              },
            } as MessageEvent);
          });
        });
        public terminate = vi.fn();
        public onmessage: ((event: MessageEvent) => void) | null = null;
        public onerror: ((event: ErrorEvent) => void) | null = null;
        public onmessageerror: ((event: MessageEvent) => void) | null = null;
        public addEventListener = vi.fn();
        public removeEventListener = vi.fn();
        public dispatchEvent = vi.fn(() => true);
        public constructor(url: string | URL) {
          spawnedUrls.push(url);
        }
      }
      const NativeWorkerRef = CapturingWorker as unknown as typeof Worker;
      window.Worker = NativeWorkerRef;
      globalThis.Worker = NativeWorkerRef;
      return { spawnedUrls, NativeWorkerRef };
    }

    it('Order A: SVG + Mermaid render FIRST, then rich HTML paste + 2-step Cmd+Z undo under strict no-duplicates CSP', async () => {
      const harness = createStrictTrustedTypesHarness();
      Object.defineProperty(window, 'trustedTypes', {
        configurable: true,
        writable: true,
        value: harness.factory,
      });
      const { spawnedUrls, NativeWorkerRef } = installCapturingWorkerClass();

      // 1a. Render fenced SVG
      const { container } = render(<SafeMarkdownPreview markdown={`\`\`\`svg\n${validSvg}\n\`\`\``} />);
      expect(container.querySelector('img[src^="blob:"]')).not.toBeNull();

      // 1b. Render Mermaid via defaultWorkerFactory
      const client = new MermaidWorkerClient();
      const mermaidRes = await client.render('graph TD\n  A --> B');
      expect(mermaidRes.ok).toBe(true);
      if (mermaidRes.ok) {
        const blobRes = createSafeSvgBlobUrl(mermaidRes.svg);
        expect(blobRes.ok).toBe(true);
        if (blobRes.ok) blobRes.revoke();
      }
      expect(spawnedUrls).toHaveLength(1);
      expect((spawnedUrls[0] as { __trustedType?: string }).__trustedType).toBe('TrustedScriptURL');
      expect(String(spawnedUrls[0])).toBe(getMermaidWorkerUrl().href);
      expect(window.Worker).toBe(NativeWorkerRef);
      client.destroy();

      // 2. Paste rich HTML + 2-step Cmd+Z undo
      const { convertedMd, undo1Text, undo2Text } = runPasteAndTwoStepUndo();
      expect(convertedMd).toContain('## Architecture');
      expect(convertedMd).toContain('**Hardened** flow');
      expect(undo1Text).toContain('Architecture');
      expect(undo2Text).toBe('Initial line.');

      expect(harness.registrationCounts.get('kanban-sanitizer')).toBe(1);
      expect(harness.registrationCounts.get('kanban-worker')).toBe(1);
    });

    it('Order B: rich HTML paste + 2-step Cmd+Z undo FIRST, then SVG + Mermaid render under strict no-duplicates CSP', async () => {
      const harness = createStrictTrustedTypesHarness();
      Object.defineProperty(window, 'trustedTypes', {
        configurable: true,
        writable: true,
        value: harness.factory,
      });
      const { spawnedUrls, NativeWorkerRef } = installCapturingWorkerClass();

      // 1. Paste rich HTML + 2-step Cmd+Z undo FIRST
      const { convertedMd, undo1Text, undo2Text } = runPasteAndTwoStepUndo();
      expect(convertedMd).toContain('## Architecture');
      expect(undo1Text).toContain('Architecture');
      expect(undo2Text).toBe('Initial line.');

      // 2a. Render fenced SVG SECOND
      const { container } = render(<SafeMarkdownPreview markdown={`\`\`\`svg\n${validSvg}\n\`\`\``} />);
      expect(container.querySelector('img[src^="blob:"]')).not.toBeNull();

      // 2b. Render Mermaid SECOND
      const client = new MermaidWorkerClient();
      const mermaidRes = await client.render('graph LR\n  S --> T');
      expect(mermaidRes.ok).toBe(true);
      expect(spawnedUrls).toHaveLength(1);
      expect((spawnedUrls[0] as { __trustedType?: string }).__trustedType).toBe('TrustedScriptURL');
      expect(window.Worker).toBe(NativeWorkerRef);
      client.destroy();

      expect(harness.registrationCounts.get('kanban-sanitizer')).toBe(1);
      expect(harness.registrationCounts.get('kanban-worker')).toBe(1);
    });
  });

  describe('2. SEC-WEBUI-005 Exploit & Bypass Closure', () => {
    it('kanban-sanitizer registers ONLY DOMPurify-backed createHTML (never createScriptURL, never identity pass-through)', () => {
      const harness = createStrictTrustedTypesHarness();
      Object.defineProperty(window, 'trustedTypes', {
        configurable: true,
        writable: true,
        value: harness.factory,
      });

      const { sanitizerPolicy } = ensureTrustedTypesPolicies();
      expect(sanitizerPolicy).not.toBeNull();
      const rawPolicy = harness.policies.get('kanban-sanitizer');
      expect(rawPolicy).toBeDefined();
      expect(rawPolicy?.createScriptURL).toBeUndefined();
      expect('createScriptURL' in (rawPolicy ?? {})).toBe(false);

      const xssSvg = String(
        sanitizerPolicy?.createHTML('<svg onload=alert(1)><rect width="10" height="10"/></svg>'),
      );
      expect(xssSvg).not.toContain('onload');
      expect(xssSvg).not.toContain('alert(1)');
      expect(xssSvg).toContain('<rect');

      const xssImg = String(sanitizerPolicy?.createHTML('<img src=x onerror=alert(1)>'));
      expect(xssImg).not.toContain('onerror');
      expect(xssImg).not.toContain('alert(1)');
    });

    it('kanban-worker createScriptURL throws TypeError fail-closed on evil origins, blob:, data:, non-worker paths, and smuggling', () => {
      const harness = createStrictTrustedTypesHarness();
      Object.defineProperty(window, 'trustedTypes', {
        configurable: true,
        writable: true,
        value: harness.factory,
      });

      const { workerPolicy } = ensureTrustedTypesPolicies();
      expect(workerPolicy).not.toBeNull();
      const rawWorkerPolicy = harness.policies.get('kanban-worker');
      expect(rawWorkerPolicy?.createHTML).toBeUndefined();
      expect('createHTML' in (rawWorkerPolicy ?? {})).toBe(false);

      const maliciousUrls = [
        'https://evil.example/w.js',
        '//evil.example/assets/mermaid.worker-abc.js',
        'blob:http://localhost:3000/550e8400-e29b-41d4-a716-446655440000',
        'data:text/javascript,alert(1)',
        'javascript:alert(1)',
        '/api/v1/attachments/att_1234',
        '/api/v1/attachments/mermaid.worker-abc.js',
        '/assets/other.js',
        '/assets/mermaid.worker-abc.js?token=leak',
        '/assets/mermaid.worker-abc.js?worker_file&type=module',
        '/src/editor/mermaid/mermaid.worker.ts?token=leak',
        '/assets/mermaid.worker-abc.js#fragment',
        '/assets/../other.js',
        '/assets/%2e%2e/other.js',
        '\\evil\\mermaid.worker-abc.js',
        '',
      ];

      for (const bad of maliciousUrls) {
        expect(() => workerPolicy?.createScriptURL(bad)).toThrow(TypeError);
        expect(() => createMermaidWorkerScriptUrl(bad)).toThrow(TypeError);
        expect(() => toTrustedScriptUrl(bad)).toThrow(TypeError);
      }
    });

    it('window.Worker remains the untouched native constructor and is never monkey-patched', async () => {
      const harness = createStrictTrustedTypesHarness();
      Object.defineProperty(window, 'trustedTypes', {
        configurable: true,
        writable: true,
        value: harness.factory,
      });

      class NativeWorkerSentinel implements Worker {
        public postMessage = vi.fn();
        public terminate = vi.fn();
        public onmessage: ((event: MessageEvent) => void) | null = null;
        public onerror: ((event: ErrorEvent) => void) | null = null;
        public onmessageerror: ((event: MessageEvent) => void) | null = null;
        public addEventListener = vi.fn();
        public removeEventListener = vi.fn();
        public dispatchEvent = vi.fn(() => true);
      }

      const untouched = NativeWorkerSentinel as unknown as typeof Worker;
      window.Worker = untouched;
      globalThis.Worker = untouched;

      const client = new MermaidWorkerClient();
      const renderPromise = client.render('graph TD\n  A --> B');
      expect(window.Worker).toBe(untouched);
      expect(globalThis.Worker).toBe(untouched);
      client.destroy();
      await renderPromise;
      expect(window.Worker).toBe(untouched);
    });
  });

  describe('3. Environment & Mode Compatibility Parity', () => {
    it('supports browsers without window.trustedTypes (Firefox/Safari fallback) while keeping strict worker URL checks', () => {
      delete (window as unknown as { trustedTypes?: unknown }).trustedTypes;

      const policies = ensureTrustedTypesPolicies();
      expect(policies.hasTrustedTypes).toBe(false);
      expect(policies.sanitizerPolicy).toBeNull();
      expect(policies.workerPolicy).toBeNull();

      const svgRes = createSafeSvgBlobUrl('<svg xmlns="http://www.w3.org/2000/svg"><circle cx="5" cy="5" r="4"/></svg>');
      expect(svgRes.ok).toBe(true);
      if (svgRes.ok) svgRes.revoke();

      const { convertedMd } = runPasteAndTwoStepUndo();
      expect(convertedMd).toContain('## Architecture');

      expect(createMermaidWorkerScriptUrl('/src/editor/mermaid/mermaid.worker.ts')).toBe(
        `${window.location.origin}/src/editor/mermaid/mermaid.worker.ts`,
      );
      expect(createMermaidWorkerScriptUrl('/assets/mermaid.worker-DpboCUmS.js')).toBe(
        `${window.location.origin}/assets/mermaid.worker-DpboCUmS.js`,
      );
      expect(() => createMermaidWorkerScriptUrl('https://evil.example/w.js')).toThrow(TypeError);
    });

    it('accepts both Vite dev and production hashed Mermaid worker URLs and verifies CSP directive parity', () => {
      const harness = createStrictTrustedTypesHarness();
      Object.defineProperty(window, 'trustedTypes', {
        configurable: true,
        writable: true,
        value: harness.factory,
      });

      const devUrl = createMermaidWorkerScriptUrl('/src/editor/mermaid/mermaid.worker.ts');
      const prodUrl = createMermaidWorkerScriptUrl('/assets/mermaid.worker-DpboCUmS.js');
      expect((devUrl as unknown as { toString: () => string }).toString()).toBe(
        `${window.location.origin}/src/editor/mermaid/mermaid.worker.ts`,
      );
      expect((prodUrl as unknown as { toString: () => string }).toString()).toBe(
        `${window.location.origin}/assets/mermaid.worker-DpboCUmS.js`,
      );

      expect(PRODUCTION_CSP).toContain('trusted-types kanban-sanitizer kanban-worker dompurify');
      expect(PRODUCTION_CSP).not.toContain('allow-duplicates');
    });
  });

  describe('4. Resource, Concurrency & Boundary Limits', () => {
    it('repeated concurrent policy resolutions and worker respawns register each policy at most once', async () => {
      const harness = createStrictTrustedTypesHarness();
      Object.defineProperty(window, 'trustedTypes', {
        configurable: true,
        writable: true,
        value: harness.factory,
      });

      class RespawnableFakeWorker implements Worker {
        public postMessage = vi.fn((msg: { requestId: string }) => {
          queueMicrotask(() => {
            this.onmessage?.({
              data: {
                requestId: msg.requestId,
                ok: true,
                svg: '<svg xmlns="http://www.w3.org/2000/svg"><rect width="5" height="5"/></svg>',
              },
            } as MessageEvent);
          });
        });
        public terminate = vi.fn();
        public onmessage: ((event: MessageEvent) => void) | null = null;
        public onerror: ((event: ErrorEvent) => void) | null = null;
        public onmessageerror: ((event: MessageEvent) => void) | null = null;
        public addEventListener = vi.fn();
        public removeEventListener = vi.fn();
        public dispatchEvent = vi.fn(() => true);
      }
      window.Worker = RespawnableFakeWorker;
      globalThis.Worker = RespawnableFakeWorker;

      for (let i = 0; i < 10; i++) {
        ensureTrustedTypesPolicies();
      }

      const svgRes = createSafeSvgBlobUrl(
        '<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1"/></svg>',
      );
      expect(svgRes.ok).toBe(true);
      if (svgRes.ok) svgRes.revoke();

      await Promise.all([
        new MermaidWorkerClient().render('graph TD\n  A --> B'),
        new MermaidWorkerClient().render('graph TD\n  B --> C'),
      ]);

      expect(harness.registrationCounts.get('kanban-sanitizer')).toBe(1);
      expect(harness.registrationCounts.get('kanban-worker')).toBe(1);
    });
  });
});
