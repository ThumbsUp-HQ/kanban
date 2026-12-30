/**
 * Unit Tests for Trusted Types Policies (KB-P3-46, SEC-WEBUI-005).
 */

import { describe, it, expect, afterEach, vi } from 'vitest';
import {
  ensureTrustedTypesPolicies,
  createSanitizedTrustedHtml,
  createMermaidWorkerScriptUrl,
  validateMermaidWorkerUrl,
  _resetPolicyForTesting,
} from './trustedTypes';

describe('trustedTypes', () => {
  afterEach(() => {
    _resetPolicyForTesting();
  });

  it('handles environment without window.trustedTypes gracefully', () => {
    const result = ensureTrustedTypesPolicies();
    expect(result.hasTrustedTypes).toBe(false);
    expect(result.sanitizerPolicy).toBeNull();
    expect(result.workerPolicy).toBeNull();
    expect(createSanitizedTrustedHtml('<b>plain</b>')).toBe('<b>plain</b>');
    expect(createMermaidWorkerScriptUrl('/src/editor/mermaid/mermaid.worker.ts')).toBe(
      `${window.location.origin}/src/editor/mermaid/mermaid.worker.ts`,
    );
  });

  it('handles malformed window.trustedTypes without createPolicy gracefully', () => {
    const originalTT = (window as unknown as { trustedTypes?: unknown }).trustedTypes;
    try {
      (window as unknown as { trustedTypes: unknown }).trustedTypes = {};
      const result = ensureTrustedTypesPolicies();
      expect(result.hasTrustedTypes).toBe(false);
      expect(result.sanitizerPolicy).toBeNull();
      expect(result.workerPolicy).toBeNull();
    } finally {
      (window as unknown as { trustedTypes?: unknown }).trustedTypes = originalTT;
    }
  });

  it('registers singleton kanban-sanitizer, kanban-worker, and dompurify policies cleanly', () => {
    const createdPolicies = new Map<string, unknown>();

    const fakeTrustedTypes = {
      createPolicy: (
        name: string,
        rules: { createHTML?: (s: string) => string; createScriptURL?: (u: string) => string },
      ) => {
        if (createdPolicies.has(name)) {
          throw new TypeError(`Duplicate policy ${name}`);
        }
        const policy = {
          name,
          ...(rules.createHTML ? { createHTML: rules.createHTML } : {}),
          ...(rules.createScriptURL ? { createScriptURL: rules.createScriptURL } : {}),
        };
        createdPolicies.set(name, policy);
        return policy;
      },
    };

    const originalTT = (window as unknown as { trustedTypes?: unknown }).trustedTypes;
    try {
      (window as unknown as { trustedTypes: unknown }).trustedTypes = fakeTrustedTypes;
      const res = ensureTrustedTypesPolicies();
      expect(res.hasTrustedTypes).toBe(true);
      expect(res.sanitizerPolicy?.name).toBe('kanban-sanitizer');
      expect(res.workerPolicy?.name).toBe('kanban-worker');
      expect(res.dompurifyPolicy?.name).toBe('dompurify');

      expect(res.sanitizerPolicy?.createHTML('<b>test</b><script>alert(1)</script>')).toBe(
        '<b>test</b>',
      );
      expect(
        res.sanitizerPolicy?.createHTML(
          '<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><rect width="10" height="10"/></svg>',
        ),
      ).toContain('<rect');
      expect(
        res.sanitizerPolicy?.createHTML(
          '<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><rect width="10" height="10"/></svg>',
        ),
      ).not.toContain('onload');

      expect(res.workerPolicy?.createScriptURL('/assets/mermaid.worker-abc.js')).toBe(
        `${window.location.origin}/assets/mermaid.worker-abc.js`,
      );
      expect(createSanitizedTrustedHtml('<i>clean</i>')).toBe('<i>clean</i>');
      expect(createMermaidWorkerScriptUrl('/src/editor/mermaid/mermaid.worker.ts')).toBe(
        `${window.location.origin}/src/editor/mermaid/mermaid.worker.ts`,
      );

      // Idempotent second call must not recreate policies
      const res2 = ensureTrustedTypesPolicies();
      expect(res2.sanitizerPolicy).toBe(res.sanitizerPolicy);
      expect(res2.workerPolicy).toBe(res.workerPolicy);
    } finally {
      (window as unknown as { trustedTypes?: unknown }).trustedTypes = originalTT;
    }
  });

  it('handles existing duplicate policy error gracefully', () => {
    const fakeTrustedTypes = {
      createPolicy: (name: string) => {
        throw new Error(`Policy ${name} already registered`);
      },
    };

    const originalTT = (window as unknown as { trustedTypes?: unknown }).trustedTypes;
    try {
      (window as unknown as { trustedTypes: unknown }).trustedTypes = fakeTrustedTypes;
      const res = ensureTrustedTypesPolicies();
      expect(res.hasTrustedTypes).toBe(true);
      expect(res.sanitizerPolicy).toBeNull();
      expect(res.workerPolicy).toBeNull();
      // Worker URL still passes validation and returns normalized href fallback
      expect(createMermaidWorkerScriptUrl('/assets/mermaid.worker-123.js')).toBe(
        `${window.location.origin}/assets/mermaid.worker-123.js`,
      );
    } finally {
      (window as unknown as { trustedTypes?: unknown }).trustedTypes = originalTT;
    }
  });

  it('validateMermaidWorkerUrl rejects invalid origins, schemes, credentials, queries, hashes, and paths', () => {
    const badInputs: (string | URL)[] = [
      '',
      '   ',
      '/assets/mermaid.worker-1.js\n',
      '/assets\\mermaid.worker-1.js',
      '/assets/../assets/mermaid.worker-1.js',
      '/assets/%2e%2e/mermaid.worker-1.js',
      'https://evil.example/assets/mermaid.worker-1.js',
      '//evil.example/assets/mermaid.worker-1.js',
      'blob:http://localhost:3000/123',
      'data:text/javascript,alert(1)',
      'javascript:alert(1)',
      `http://user:pass@${window.location.host}/assets/mermaid.worker-1.js`,
      '/assets/mermaid.worker-1.js?evil=1',
      '/assets/mermaid.worker-1.js?worker_file&type=module',
      '/src/editor/mermaid/mermaid.worker.ts?evil=1',
      '/assets/mermaid.worker-1.js#hash',
      '/assets/other.js',
      '/api/v1/attachments/mermaid.worker-1.js',
      new URL('https://evil.example/assets/mermaid.worker-1.js'),
    ];
    for (const bad of badInputs) {
      expect(() => validateMermaidWorkerUrl(bad)).toThrow(TypeError);
    }

    const origLocation = window.location;
    try {
      Object.defineProperty(window, 'location', {
        configurable: true,
        value: { origin: 'null' },
      });
      expect(() => validateMermaidWorkerUrl('/assets/mermaid.worker-1.js')).toThrow(TypeError);

      Object.defineProperty(window, 'location', {
        configurable: true,
        value: { origin: 'not a valid url' },
      });
      expect(() => validateMermaidWorkerUrl('/assets/mermaid.worker-1.js')).toThrow(TypeError);

      Object.defineProperty(window, 'location', {
        configurable: true,
        value: { origin: 'file://' },
      });
      expect(() => validateMermaidWorkerUrl('/assets/mermaid.worker-1.js')).toThrow(TypeError);
    } finally {
      Object.defineProperty(window, 'location', {
        configurable: true,
        value: origLocation,
      });
    }
  });

  it('sanitizes SVG via Trusted Types policy with zero USE_PROFILES warnings and strict allowlist', () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    const originalTT = (window as unknown as { trustedTypes?: unknown }).trustedTypes;
    const fakeTrustedTypes = {
      createPolicy: (
        name: string,
        rules: { createHTML?: (s: string) => string; createScriptURL?: (u: string) => string },
      ) => ({
        name,
        ...(rules.createHTML ? { createHTML: rules.createHTML } : {}),
        ...(rules.createScriptURL ? { createScriptURL: rules.createScriptURL } : {}),
      }),
    };

    try {
      (window as unknown as { trustedTypes: unknown }).trustedTypes = fakeTrustedTypes;
      const { sanitizerPolicy } = ensureTrustedTypesPolicies();
      expect(sanitizerPolicy).not.toBeNull();
      if (!sanitizerPolicy) return;

      const validOut = sanitizerPolicy.createHTML(
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 24 24"><defs><linearGradient id="lg1" gradientUnits="userSpaceOnUse" gradientTransform="rotate(45)"><stop offset="0%" stop-color="#000"/></linearGradient><radialGradient id="rg1"></radialGradient><clipPath id="cp1"><rect width="10" height="10"/></clipPath><path id="p" d="M0 0h24v24H0z"/></defs><use href="#p" xlink:href="#p" data-style="solid"/></svg>',
      );
      expect(validOut).toContain('<path');
      expect(validOut).toContain('viewBox="0 0 24 24"');
      expect(validOut).toContain('linearGradient');
      expect(validOut).toContain('radialGradient');
      expect(validOut).toContain('clipPath');
      expect(validOut).toContain('gradientUnits="userSpaceOnUse"');
      expect(validOut).toContain('gradientTransform="rotate(45)"');
      expect(validOut).toContain('href="#p"');
      expect(validOut).toContain('xlink:href="#p"');
      expect(validOut).toContain('data-style="solid"');

      const hostileOut = sanitizerPolicy.createHTML(
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" onload="alert(1)" action="https://evil.test" src="https://evil.test/s" srcdoc="<b>x</b>" begin="0s" dur="1s" repeatCount="indefinite" attributeName="href"><script>alert(1)</script><foreignObject><div>bad</div></foreignObject><filter><feGaussianBlur stdDeviation="4"/><feImage href="https://evil.test/x"/></filter><use href="https://evil.test/ext.svg#x" xlink:href="javascript:alert(2)"/><use href="data:image/svg+xml;base64,PHN2Zz4=" /><circle cx="12" cy="12" r="8"/></svg>',
      );
      const lower = hostileOut.toLowerCase();
      expect(lower).not.toContain('<script');
      expect(lower).not.toContain('<foreignobject');
      expect(lower).not.toContain('<filter');
      expect(lower).not.toContain('<fegaussianblur');
      expect(lower).not.toContain('<feimage');
      expect(lower).not.toContain('onload');
      expect(lower).not.toContain('action=');
      expect(lower).not.toContain('src=');
      expect(lower).not.toContain('srcdoc=');
      expect(lower).not.toContain('begin=');
      expect(lower).not.toContain('dur=');
      expect(lower).not.toContain('repeatcount=');
      expect(lower).not.toContain('attributename=');
      expect(lower).not.toContain('javascript:');
      expect(lower).not.toContain('data:image');
      expect(lower).not.toContain('https://evil.test');
      expect(lower).toContain('<circle');

      const useProfilesWarnings = warnSpy.mock.calls.filter((args) =>
        args.some((arg) => String(arg).includes('USE_PROFILES')),
      );
      expect(useProfilesWarnings).toHaveLength(0);
    } finally {
      (window as unknown as { trustedTypes?: unknown }).trustedTypes = originalTT;
      warnSpy.mockRestore();
    }
  });
});
