// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { describe, expect, it } from 'vitest';
import {
  MAX_LEMMA_MERMAID_NODES,
  buildLemmaMermaidDiagram,
  buildLemmaMermaidSource,
  sanitizeMermaidLabelText,
} from './buildLemmaMermaidSource';
import type { LemmaNode } from './types';

function makeNode(overrides: Partial<LemmaNode> & { lemma_id: string }): LemmaNode {
  return {
    lemma_id: overrides.lemma_id,
    tier: overrides.tier ?? 'sources',
    domain: overrides.domain ?? 'auth_aal2',
    title: overrides.title ?? `Title for ${overrides.lemma_id}`,
    description: overrides.description ?? 'Description',
    predicate_summary: overrides.predicate_summary ?? 'A => B',
    depends_on: overrides.depends_on ?? [],
    depended_on_by: overrides.depended_on_by ?? [],
    verdict: overrides.verdict ?? 'PROVEN',
    spec_sha256: overrides.spec_sha256 ?? 'a'.repeat(64),
    merkle_sha256: overrides.merkle_sha256 ?? 'b'.repeat(64),
    canaries_killed: overrides.canaries_killed ?? 1,
    canaries_total: overrides.canaries_total ?? 1,
    counterexample_redacted: overrides.counterexample_redacted ?? false,
    drt: overrides.drt ?? null,
    counterexample: overrides.counterexample ?? null,
  };
}

describe('buildLemmaMermaidSource', () => {
  it('emits empty-filter placeholder flowchart when input list has zero valid nodes', () => {
    const empty = buildLemmaMermaidDiagram([]);
    expect(empty.source).toContain('flowchart LR');
    expect(empty.source).toContain('L_EMPTY["No matching security lemmas in active filter"]');
    expect(empty.renderedNodeCount).toBe(0);
    expect(empty.truncated).toBe(false);
  });

  it('builds deterministic 4-tier flowchart LR with safe L_ prefixes and selected node marker', () => {
    const nodes: LemmaNode[] = [
      makeNode({ lemma_id: 'SRC_E1_ORIGIN', tier: 'sources' }),
      makeNode({
        lemma_id: 'REUSE_OBO_MASK',
        tier: 'reuse',
        depends_on: ['SRC_E1_ORIGIN'],
      }),
      makeNode({
        lemma_id: 'INV_TENANT_CONFINEMENT',
        tier: 'invariant',
        depends_on: ['REUSE_OBO_MASK'],
      }),
      makeNode({
        lemma_id: 'THM_ZERO_CROSS_TENANT_LEAK',
        tier: 'theorem',
        depends_on: ['INV_TENANT_CONFINEMENT', 'MISSING_DEP'],
      }),
      makeNode({
        lemma_id: 'CUSTOM_TIER_NODE',
        tier: 'custom',
        depends_on: ['CUSTOM_TIER_NODE'],
      }),
    ];

    const src = buildLemmaMermaidSource(nodes, 'INV_TENANT_CONFINEMENT');
    expect(src.startsWith('flowchart LR\n')).toBe(true);
    expect(src).toContain('subgraph TIER_SOURCES["Tier 0 - Sources"]');
    expect(src).toContain('subgraph TIER_REUSE["Tier 1 - Reuse"]');
    expect(src).toContain('subgraph TIER_INVARIANT["Tier 2 - Invariant"]');
    expect(src).toContain('subgraph TIER_THEOREM["Tier 3 - Theorem"]');
    expect(src).toContain('L_INV_TENANT_CONFINEMENT["* INV_TENANT_CONFINEMENT (PROVEN)"]');
    expect(src).toContain('L_CUSTOM_TIER_NODE["CUSTOM_TIER_NODE (PROVEN)"]');
    expect(src).toContain('L_SRC_E1_ORIGIN --> L_REUSE_OBO_MASK');
    expect(src).toContain('L_REUSE_OBO_MASK --> L_INV_TENANT_CONFINEMENT');
    expect(src).toContain('L_INV_TENANT_CONFINEMENT --> L_THM_ZERO_CROSS_TENANT_LEAK');
    expect(src).not.toContain('MISSING_DEP');
    // Self-loops are omitted
    expect(src).not.toContain('L_CUSTOM_TIER_NODE --> L_CUSTOM_TIER_NODE');
    // Zero Unicode dashes
    expect(src).not.toMatch(/[\u2013\u2014]/);
  });

  it('rejects hostile node IDs and neutralizes directives, HTML delimiters, surrogates, and Unicode dashes', () => {
    const cleaned = sanitizeMermaidLabelText(
      '%%{init: {"securityLevel":"loose"}}%% <script>"alert"</script> [a]{b}|c;\\` @import \u2014 \u2013 \u0007 \u007f \u200b \u202e \u2066 \ud800 ' +
        'X'.repeat(90),
    );
    expect(cleaned).not.toContain('%%');
    expect(cleaned).not.toContain('<');
    expect(cleaned).not.toContain('>');
    expect(cleaned).not.toContain('"');
    expect(cleaned).not.toContain('@import');
    expect(cleaned).not.toMatch(/[\u2013\u2014\u0007\u202e]/);
    expect(cleaned.endsWith('...')).toBe(true);
    expect(cleaned.length).toBeLessThanOrEqual(72);

    const nodes: LemmaNode[] = [
      makeNode({ lemma_id: 'BAD"]; click A "javascript:alert(1)', tier: 'sources' }),
      makeNode({ lemma_id: 'end', tier: 'sources', verdict: 'COUNTEREXAMPLE\u2014<h2>x</h2>' }),
      makeNode({ lemma_id: 'end', tier: 'sources' }), // duplicate skipped
      makeNode({
        lemma_id: 'SECOND_NODE',
        tier: 'reuse',
        verdict: '',
        depends_on: ['end', 'end'], // duplicate edge deduplicated
      }),
    ];
    const diagram = buildLemmaMermaidDiagram(nodes);
    expect(diagram.renderedNodeCount).toBe(2);
    expect(diagram.renderedEdgeCount).toBe(1);
    expect(diagram.source).toContain('L_end["end (COUNTEREXAMPLE-(h2)x(/h2))"]');
    expect(diagram.source).toContain('L_SECOND_NODE["SECOND_NODE (UNVERIFIED)"]');
    expect(diagram.source).not.toMatch(/\bclick\b|\bhref\b|javascript:/i);
  });

  it('enforces <= 120 node cap and edge cap while prioritizing selected lineage and non-PROVEN findings', () => {
    const many: LemmaNode[] = [];
    for (let i = 0; i < 145; i += 1) {
      const prev = i > 0 ? [`NODE_${String(i - 1)}`] : [];
      const next = i < 144 ? [`NODE_${String(i + 1)}`] : [];
      many.push(
        makeNode({
          lemma_id: `NODE_${String(i)}`,
          tier: i % 2 === 0 ? 'sources' : 'theorem',
          verdict: i >= 135 ? 'COUNTEREXAMPLE' : 'PROVEN',
          depends_on: prev,
          depended_on_by: next,
        }),
      );
    }

    const bounded = buildLemmaMermaidDiagram(many, {
      selectedLemmaId: 'NODE_10',
      maxNodes: 8,
      maxEdges: 3,
    });
    expect(bounded.truncated).toBe(true);
    expect(bounded.totalValidCount).toBe(145);
    expect(bounded.renderedNodeCount).toBe(8);
    expect(bounded.renderedEdgeCount).toBe(3);
    expect(bounded.source).toContain('L_NODE_10["* NODE_10 (PROVEN)"]');

    // Unselected > maxNodes fills from non-PROVEN findings first, then remaining valid nodes
    const disconnected = many.map((n) => ({ ...n, depends_on: [], depended_on_by: [] }));
    const boundedDefaultCap = buildLemmaMermaidDiagram(disconnected);
    expect(boundedDefaultCap.renderedNodeCount).toBe(MAX_LEMMA_MERMAID_NODES);
    const boundedUnselected = buildLemmaMermaidDiagram(disconnected, { maxNodes: 15 });
    expect(boundedUnselected.truncated).toBe(true);
    expect(boundedUnselected.renderedNodeCount).toBe(15);
    expect(boundedUnselected.source).toContain('L_NODE_140["NODE_140 (COUNTEREXAMPLE)"]');
  });
});
