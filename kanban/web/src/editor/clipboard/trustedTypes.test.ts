/**
 * Unit Tests for Trusted Types Policies (KB-P3-46, SEC-WEBUI-005).
 */

import { describe, it, expect, afterEach } from 'vitest';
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
});
