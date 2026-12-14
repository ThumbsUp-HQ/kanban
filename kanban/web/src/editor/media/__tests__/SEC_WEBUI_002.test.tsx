// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import React from 'react';
import {
  createSafeSvgBlobUrl,
  MAX_CLIENT_SVG_BYTES,
  MAX_SVG_USE_DEPTH,
  MAX_SVG_EXPANDED_NODES,
  _resetPolicyForTesting,
  toTrustedScriptUrl,
} from '../safeSvg';
import { SafeMarkdownPreview } from '../../../features/activity/SafeMarkdownPreview';

describe('SEC-WEBUI-002 (KAN-694): Safe SVG DAG & Attribute Hardening', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    _resetPolicyForTesting();
  });

  it('1. Authorized happy-path: permits local gradients, fragment url(#id) paint/marker attrs, and valid acyclic <use>-to-<use> chains up to depth 4', () => {
    const validSvg = `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 120 120">
      <defs>
        <linearGradient id="gradBase">
          <stop offset="0%" stop-color="#0f172a" />
        </linearGradient>
        <linearGradient id="gradAlias" href="#gradBase" />
        <radialGradient id="radAlias" xlink:href="#gradBase" />
        <clipPath id="clip1"><rect width="40" height="40" /></clipPath>
        <marker id="mark1"><path d="M0,0 L4,2 L0,4 Z" /></marker>
        <rect id="leafRect" width="20" height="20" fill="url(#gradAlias)" stroke="url('#gradBase')" clip-path='url("#clip1")' marker="url(#mark1)" marker-start="url(#mark1)" marker-mid="url(#mark1)" marker-end="url(#mark1)" />
        <use id="u3" href="#leafRect" />
        <use id="u2" href="#u3" />
      </defs>
      <rect width="10" height="10" fill="url(#radAlias)" stroke="currentColor" />
      <use id="u1" href="#u2" />
    </svg>`;

    const result = createSafeSvgBlobUrl(validSvg);
    expect(result.ok).toBe(true);
    if (!result.ok) return;

    expect(result.blobUrl).toMatch(/^blob:/);
    expect(result.cleanSvg).toContain('href="#gradBase"');
    expect(result.cleanSvg).toContain('xlink:href="#gradBase"');
    expect(result.cleanSvg).toContain('fill="url(#gradAlias)"');
    expect(result.cleanSvg).toContain('marker-end="url(#mark1)"');
    result.revoke();

    // Verify fenced svg in SafeMarkdownPreview renders sandboxed blob <img>
    const md = `\`\`\`svg\n${validSvg}\n\`\`\``;
    const { container } = render(<SafeMarkdownPreview markdown={md} />);
    const img = container.querySelector('img[src^="blob:"]');
    expect(img).not.toBeNull();
  });

  it('2a. Exploit closure: rejects duplicate-ID shadowing cycle & expansion bombs (tree-order first-ID invariant)', () => {
    // Classic duplicate ID bypass: first id="x" contains cycle, second id="x" is empty decoy
    const shadowedCycleSvg = `<svg xmlns="http://www.w3.org/2000/svg">
      <defs>
        <g id="x">
          <use href="#x" />
        </g>
        <g id="x" />
      </defs>
      <use href="#x" />
    </svg>`;

    const cycleRes = createSafeSvgBlobUrl(shadowedCycleSvg);
    expect(cycleRes.ok).toBe(false);
    if (!cycleRes.ok) {
      expect(cycleRes.error).toBe('SVG_USE_CYCLE');
    }

    // Duplicate ID shadowing an expansion bomb (> 500 expanded nodes) followed by empty decoy
    const rects = Array.from({ length: 50 }, (_, i) => `<rect id="r${String(i)}" width="1" height="1" />`).join('');
    const uses = Array.from({ length: 11 }, () => '<use href="#bomb" />').join('');
    const shadowedBombSvg = `<svg xmlns="http://www.w3.org/2000/svg">
      <defs>
        <g id="bomb">${rects}</g>
        <g id="bomb" />
      </defs>
      ${uses}
    </svg>`;

    const bombRes = createSafeSvgBlobUrl(shadowedBombSvg);
    expect(bombRes.ok).toBe(false);
    if (!bombRes.ok) {
      expect(bombRes.error).toBe('SVG_EXPANSION_LIMIT_EXCEEDED');
    }
  });

  it('2b. Exploit closure: rejects direct <use>-to-<use> self, mutual, multi-hop cycles, and originating-id back-edges', () => {
    // Self-referential <use id="self" href="#self" />
    const selfUseSvg = `<svg xmlns="http://www.w3.org/2000/svg"><use id="self" href="#self" /></svg>`;
    const selfRes = createSafeSvgBlobUrl(selfUseSvg);
    expect(selfRes.ok).toBe(false);
    if (!selfRes.ok) {
      expect(selfRes.error).toBe('SVG_USE_CYCLE');
    }

    // Direct mutual <use>-to-<use> ping-pong: u1 -> u2 -> u1
    const mutualUseSvg = `<svg xmlns="http://www.w3.org/2000/svg">
      <use id="u1" href="#u2" />
      <use id="u2" xlink:href="#u1" />
    </svg>`;
    const mutualRes = createSafeSvgBlobUrl(mutualUseSvg);
    expect(mutualRes.ok).toBe(false);
    if (!mutualRes.ok) {
      expect(mutualRes.error).toBe('SVG_USE_CYCLE');
    }

    // Originating <use> id referenced back inside target group: entryUse -> g1 -> #entryUse
    const backEdgeSvg = `<svg xmlns="http://www.w3.org/2000/svg">
      <defs>
        <g id="g1">
          <use id="innerUse" href="#g2" />
        </g>
        <g id="g2">
          <use href="#innerUse" />
        </g>
      </defs>
      <use id="entryUse" href="#g1" />
    </svg>`;
    const backRes = createSafeSvgBlobUrl(backEdgeSvg);
    expect(backRes.ok).toBe(false);
    if (!backRes.ok) {
      expect(backRes.error).toBe('SVG_USE_CYCLE');
    }

    // Also verify SafeMarkdownPreview renders fail-closed alert placeholder and NO blob img
    const hostileMd = `\`\`\`svg\n${mutualUseSvg}\n\`\`\``;
    const { container } = render(<SafeMarkdownPreview markdown={hostileMd} />);
    expect(container.querySelector('img[src^="blob:"]')).toBeNull();
    const alert = screen.getByRole('alert');
    expect(alert.textContent).toContain('SVG_USE_CYCLE');
  });

  it('2c. Exploit closure: restricts href/xlink:href to use/linearGradient/radialGradient and strips unsafe url() and CSS escape tokens', () => {
    const hostileAttrsSvg = `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">
      <defs>
        <linearGradient id="okGrad"><stop offset="0%" stop-color="#000" /></linearGradient>
      </defs>
      <rect id="r1" href="#okGrad" xlink:href="#okGrad" width="10" height="10"
        fill="url(https://evil.example/leak.svg#g)"
        stroke="\\75 rl(https://evil.example/css-escape)"
        clip-path="url(#okGrad), url(https://evil.example/chain)"
        marker="url(data:image/svg+xml,%3Csvg/%3E)"
        marker-start="url(//evil.example/proto)"
        marker-mid="ur/*comment*/l(https://evil.example/comment)"
        marker-end="image-set(url(https://evil.example/img) 1x)" />
      <path id="p1" d="M0,0 L5,5" href="https://evil.example/path"
        fill="expression(alert(1))"
        stroke="javascript:alert(1)"
        clip-path="\\0 \\110000 url(/api/secret)" />
      <g id="gBad" href="#r1" xlink:href="javascript:alert(1)" />
      <circle cx="5" cy="5" r="2" fill="#16a34a" stroke="none" />
    </svg>`;

    const res = createSafeSvgBlobUrl(hostileAttrsSvg);
    expect(res.ok).toBe(true);
    if (!res.ok) return;

    expect(res.cleanSvg).not.toContain('evil.example');
    expect(res.cleanSvg).not.toContain('expression(');
    expect(res.cleanSvg).not.toContain('javascript:');
    expect(res.cleanSvg).not.toContain('data:image/svg');
    expect(res.cleanSvg).not.toContain('marker-end');
    expect(res.cleanSvg).not.toContain('href="#okGrad"');
    expect(res.cleanSvg).not.toContain('href="#r1"');
    expect(res.cleanSvg).toContain('fill="#16a34a"');
  });

  it('3. Environment & mode compatibility parity: works cleanly with/without Trusted Types and URL.createObjectURL fallback', () => {
    const origCreateDesc = Object.getOwnPropertyDescriptor(URL, 'createObjectURL');
    const origRevokeDesc = Object.getOwnPropertyDescriptor(URL, 'revokeObjectURL');
    const storyLikeSvg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">
      <defs><linearGradient id="g1"><stop offset="0%" stop-color="#2563eb" /></linearGradient></defs>
      <rect x="0" y="0" width="80" height="80" fill="url(#g1)" />
      <use href="#missingButLocal" />
    </svg>`;

    try {
      // Simulate environment without createObjectURL/revokeObjectURL
      Object.defineProperty(URL, 'createObjectURL', { configurable: true, writable: true, value: undefined });
      Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, writable: true, value: undefined });

      const noUrlApiRes = createSafeSvgBlobUrl(storyLikeSvg);
      expect(noUrlApiRes.ok).toBe(true);
      if (noUrlApiRes.ok) {
        expect(noUrlApiRes.blobUrl).toMatch(/^blob:http:\/\/localhost\//);
        expect(() => {
          noUrlApiRes.revoke();
        }).not.toThrow();
      }
      expect(toTrustedScriptUrl('/assets/mermaid.worker-abc123.js')).toBe(
        `${window.location.origin}/assets/mermaid.worker-abc123.js`,
      );
      expect(() => toTrustedScriptUrl('/assets/worker.js')).toThrow(TypeError);
    } finally {
      if (origCreateDesc) {
        Object.defineProperty(URL, 'createObjectURL', origCreateDesc);
      }
      if (origRevokeDesc) {
        Object.defineProperty(URL, 'revokeObjectURL', origRevokeDesc);
      }
    }
  });

  it('4. Resource & boundary limits: enforces direct <use> MAX_SVG_USE_DEPTH=4 vs 5, Billion-Laughs fanout <= 500 vs > 500, and byte cap', () => {
    // Direct <use>-to-<use> chain depth 5 exceeds MAX_SVG_USE_DEPTH (4)
    const directDepth5Svg = `<svg xmlns="http://www.w3.org/2000/svg">
      <defs>
        <rect id="leaf" width="5" height="5" />
        <use id="d5" href="#leaf" />
        <use id="d4" href="#d5" />
        <use id="d3" href="#d4" />
        <use id="d2" href="#d3" />
        <use id="d1" href="#d2" />
      </defs>
      <use href="#d1" />
    </svg>`;
    const depthRes = createSafeSvgBlobUrl(directDepth5Svg);
    expect(depthRes.ok).toBe(false);
    if (!depthRes.ok) {
      expect(depthRes.error).toBe('SVG_USE_MAX_DEPTH');
      expect(depthRes.message).toContain(String(MAX_SVG_USE_DEPTH));
    }

    // Direct <use>-to-<use> wrapping exact 500-node group -> 1 + 500 = 501 triggers expansion limit inside evaluateUseTarget
    const rects499 = Array.from({ length: 499 }, (_, i) => `<rect id="m${String(i)}" width="1" height="1" />`).join('');
    const direct501Svg = `<svg xmlns="http://www.w3.org/2000/svg">
      <use href="#u500" />
      <defs>
        <g id="g500">${rects499}</g>
        <use id="u500" href="#g500" />
      </defs>
    </svg>`;
    const res501Direct = createSafeSvgBlobUrl(direct501Svg);
    expect(res501Direct.ok).toBe(false);
    if (!res501Direct.ok) {
      expect(res501Direct.error).toBe('SVG_EXPANSION_LIMIT_EXCEEDED');
    }

    // Single oversized target (> 500 nodes) referenced directly
    const rects505 = Array.from({ length: 505 }, (_, i) => `<rect id="h${String(i)}" width="1" height="1" />`).join('');
    const hugeTargetSvg = `<svg xmlns="http://www.w3.org/2000/svg">
      <use href="#huge" />
      <defs><g id="huge">${rects505}</g></defs>
    </svg>`;
    const hugeRes = createSafeSvgBlobUrl(hugeTargetSvg);
    expect(hugeRes.ok).toBe(false);
    if (!hugeRes.ok) {
      expect(hugeRes.error).toBe('SVG_EXPANSION_LIMIT_EXCEEDED');
    }

    // Exponential Billion Laughs DAG placed before <defs> so top-level traversal hits childUse limit first
    const rects = Array.from({ length: 110 }, (_, i) => `<rect id="n${String(i)}" width="1" height="1" />`).join('');
    const dagBombSvg = `<svg xmlns="http://www.w3.org/2000/svg">
      <use href="#layer1" />
      <defs>
        <g id="layer3">${rects}</g>
        <g id="layer2"><use href="#layer3" /><use href="#layer3" /><use href="#layer3" /></g>
        <g id="layer1"><use href="#layer2" /><use href="#layer2" /></g>
      </defs>
    </svg>`;
    const bombRes = createSafeSvgBlobUrl(dagBombSvg);
    expect(bombRes.ok).toBe(false);
    if (!bombRes.ok) {
      expect(bombRes.error).toBe('SVG_EXPANSION_LIMIT_EXCEEDED');
      expect(bombRes.message).toContain(String(MAX_SVG_EXPANDED_NODES));
    }

    // Exact MAX_CLIENT_SVG_BYTES + 1 boundary
    const prefix = '<svg xmlns="http://www.w3.org/2000/svg"><desc>';
    const suffix = '</desc></svg>';
    const exactMax = prefix + 'x'.repeat(MAX_CLIENT_SVG_BYTES - prefix.length - suffix.length) + suffix;
    const overMax = `${exactMax} `;
    expect(createSafeSvgBlobUrl(exactMax).ok).toBe(true);
    const overRes = createSafeSvgBlobUrl(overMax);
    expect(overRes.ok).toBe(false);
    if (!overRes.ok) {
      expect(overRes.error).toBe('SVG_TOO_LARGE');
    }
  });
});
