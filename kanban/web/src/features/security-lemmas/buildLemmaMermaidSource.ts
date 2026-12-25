// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Injection-safe Mermaid flowchart builder for the 4-tier Compositional
 * Security Lemma DAG (KB-LEMMA-SEC-06, S5.3).
 *
 * Security invariants:
 * - Emits deterministic `flowchart LR` capped at <= 120 nodes and <= 360 edges.
 * - Enforces strict `^[A-Za-z0-9_]{1,96}$` allowlist on lemma IDs and prefixes
 *   Mermaid identifiers as `L_<ID>` to prevent keyword collisions (`end`, `class`, `state`).
 * - Strips control characters, lone UTF-16 surrogates, BiDi overrides, HTML/shape
 *   delimiters, `%%` directives, and `@import`, normalizing Unicode dashes to ASCII `-`.
 * - Never emits `click`, `href`, `call`, `callback`, `style`, or `classDef` directives.
 */

import { LEMMA_TIER_ORDER, type LemmaNode, type LemmaTier } from './types';

export const MAX_LEMMA_MERMAID_NODES = 120;
export const MAX_LEMMA_MERMAID_EDGES = 360;
const MAX_LABEL_CHARS = 72;
const SAFE_NODE_ID_RE = /^[A-Za-z0-9_]{1,96}$/;
const FORBIDDEN_DIRECTIVE_RE = /(?:^|\n)\s*(?:click|href|call|callback)\b/i;

export interface BuildLemmaMermaidResult {
  source: string;
  renderedNodeCount: number;
  renderedEdgeCount: number;
  totalValidCount: number;
  truncated: boolean;
}

function stripUnsafeCodeUnits(input: string): string {
  let out = '';
  for (let i = 0; i < input.length; i += 1) {
    const code = input.charCodeAt(i);
    // Drop ASCII controls (0x00..0x1F, 0x7F), UTF-16 lone surrogates (0xD800..0xDFFF),
    // and zero-width / BiDi override characters.
    if (
      code <= 0x1f ||
      code === 0x7f ||
      (code >= 0xd800 && code <= 0xdfff) ||
      (code >= 0x200b && code <= 0x200f) ||
      (code >= 0x202a && code <= 0x202e) ||
      (code >= 0x2066 && code <= 0x2069)
    ) {
      out += ' ';
      continue;
    }
    if (code === 0x2013 || code === 0x2014) {
      out += '-';
      continue;
    }
    out += input.charAt(i);
  }
  return out;
}

/**
 * Sanitizes text for inclusion inside a quoted Mermaid node label `L_ID["..."]`.
 * Note: `beautiful-mermaid` renders SVG `<text>` directly rather than HTML-decoding
 * `&quot;`, so delimiter characters are normalized to safe plain ASCII equivalents.
 */
export function sanitizeMermaidLabelText(raw: string, maxChars = MAX_LABEL_CHARS): string {
  const cleaned = stripUnsafeCodeUnits(raw)
    .replaceAll('%%', '')
    .replace(/@import/gi, 'import')
    .replaceAll('"', "'")
    .replaceAll('`', "'")
    .replaceAll('\\', '/')
    .replaceAll('<', '(')
    .replaceAll('>', ')')
    .replaceAll('[', '(')
    .replaceAll(']', ')')
    .replaceAll('{', '(')
    .replaceAll('}', ')')
    .replaceAll('|', '/')
    .replaceAll(';', ',')
    .replace(/\s+/g, ' ')
    .trim();

  if (cleaned.length <= maxChars) {
    return cleaned;
  }
  return `${cleaned.slice(0, Math.max(1, maxChars - 3)).trimEnd()}...`;
}

function selectBoundedNodes(
  validNodes: readonly LemmaNode[],
  selectedLemmaId?: string | null,
  maxNodes = MAX_LEMMA_MERMAID_NODES,
): { nodes: LemmaNode[]; truncated: boolean } {
  if (validNodes.length <= maxNodes) {
    return { nodes: [...validNodes], truncated: false };
  }

  const byId = new Map<string, LemmaNode>();
  for (const n of validNodes) {
    byId.set(n.lemma_id, n);
  }

  const prioritizedIds = new Set<string>();
  if (selectedLemmaId && byId.has(selectedLemmaId)) {
    const queue: string[] = [selectedLemmaId];
    while (queue.length > 0 && prioritizedIds.size < maxNodes) {
      const curr = queue.shift();
      if (!curr || prioritizedIds.has(curr)) {
        continue;
      }
      const node = byId.get(curr);
      if (!node) {
        continue;
      }
      prioritizedIds.add(curr);
      for (const dep of node.depends_on ?? []) {
        if (byId.has(dep) && !prioritizedIds.has(dep)) {
          queue.push(dep);
        }
      }
      for (const child of node.depended_on_by ?? []) {
        if (byId.has(child) && !prioritizedIds.has(child)) {
          queue.push(child);
        }
      }
    }
  }

  // Fill remaining capacity preferring non-PROVEN findings, then theorems -> sources.
  for (const n of validNodes) {
    if (prioritizedIds.size >= maxNodes) {
      break;
    }
    if (n.verdict !== 'PROVEN') {
      prioritizedIds.add(n.lemma_id);
    }
  }
  for (const n of validNodes) {
    if (prioritizedIds.size >= maxNodes) {
      break;
    }
    prioritizedIds.add(n.lemma_id);
  }

  return {
    nodes: validNodes.filter((n) => prioritizedIds.has(n.lemma_id)).slice(0, maxNodes),
    truncated: true,
  };
}

const TIER_SUBGRAPH_TITLES: Record<LemmaTier, string> = {
  sources: 'Tier 0 - Sources',
  reuse: 'Tier 1 - Reuse',
  invariant: 'Tier 2 - Invariant',
  theorem: 'Tier 3 - Theorem',
};

export function buildLemmaMermaidDiagram(
  lemmas: readonly LemmaNode[],
  options?: {
    selectedLemmaId?: string | null | undefined;
    maxNodes?: number | undefined;
    maxEdges?: number | undefined;
  },
): BuildLemmaMermaidResult {
  const maxNodes = Math.min(
    MAX_LEMMA_MERMAID_NODES,
    Math.max(1, options?.maxNodes ?? MAX_LEMMA_MERMAID_NODES),
  );
  const maxEdges = Math.min(
    MAX_LEMMA_MERMAID_EDGES,
    Math.max(1, options?.maxEdges ?? MAX_LEMMA_MERMAID_EDGES),
  );

  const seen = new Set<string>();
  const validNodes: LemmaNode[] = [];
  for (const node of lemmas) {
    if (!SAFE_NODE_ID_RE.test(node.lemma_id) || seen.has(node.lemma_id)) {
      continue;
    }
    seen.add(node.lemma_id);
    validNodes.push(node);
  }

  if (validNodes.length === 0) {
    return {
      source: 'flowchart LR\n  L_EMPTY["No matching security lemmas in active filter"]',
      renderedNodeCount: 0,
      renderedEdgeCount: 0,
      totalValidCount: 0,
      truncated: false,
    };
  }

  const { nodes: boundedNodes, truncated } = selectBoundedNodes(
    validNodes,
    options?.selectedLemmaId,
    maxNodes,
  );

  const renderedIds = new Set<string>(boundedNodes.map((n) => n.lemma_id));
  const lines: string[] = ['flowchart LR'];

  const byTier: Record<LemmaTier, LemmaNode[]> = {
    sources: [],
    reuse: [],
    invariant: [],
    theorem: [],
  };
  const otherNodes: LemmaNode[] = [];

  for (const node of boundedNodes) {
    if (
      node.tier === 'sources' ||
      node.tier === 'reuse' ||
      node.tier === 'invariant' ||
      node.tier === 'theorem'
    ) {
      byTier[node.tier].push(node);
    } else {
      otherNodes.push(node);
    }
  }

  const formatNodeLine = (node: LemmaNode): string => {
    const safeId = `L_${node.lemma_id}`;
    const safeVerdict = sanitizeMermaidLabelText(node.verdict || 'UNVERIFIED', 28);
    const selectedPrefix = options?.selectedLemmaId === node.lemma_id ? '* ' : '';
    const label = sanitizeMermaidLabelText(
      `${selectedPrefix}${node.lemma_id} (${safeVerdict})`,
      MAX_LABEL_CHARS,
    );
    return `    ${safeId}["${label}"]`;
  };

  for (const tier of LEMMA_TIER_ORDER) {
    const tierNodes = byTier[tier];
    if (tierNodes.length === 0) {
      continue;
    }
    const subgraphId = `TIER_${tier.toUpperCase()}`;
    lines.push(`  subgraph ${subgraphId}["${TIER_SUBGRAPH_TITLES[tier]}"]`);
    for (const node of tierNodes) {
      lines.push(formatNodeLine(node));
    }
    lines.push('  end');
  }

  for (const node of otherNodes) {
    lines.push(formatNodeLine(node));
  }

  let edgeCount = 0;
  const emittedEdges = new Set<string>();
  for (const node of boundedNodes) {
    if (edgeCount >= maxEdges) {
      break;
    }
    for (const depId of node.depends_on ?? []) {
      if (edgeCount >= maxEdges) {
        break;
      }
      if (!SAFE_NODE_ID_RE.test(depId) || !renderedIds.has(depId) || depId === node.lemma_id) {
        continue;
      }
      const edgeKey = `${depId}->${node.lemma_id}`;
      if (emittedEdges.has(edgeKey)) {
        continue;
      }
      emittedEdges.add(edgeKey);
      lines.push(`  L_${depId} --> L_${node.lemma_id}`);
      edgeCount += 1;
    }
  }

  const source = lines.join('\n');
  /* v8 ignore start */
  if (FORBIDDEN_DIRECTIVE_RE.test(source) || source.includes('%%{')) {
    throw new Error('Generated Mermaid source violated directive safety policy');
  }
  /* v8 ignore stop */

  return {
    source,
    renderedNodeCount: boundedNodes.length,
    renderedEdgeCount: edgeCount,
    totalValidCount: validNodes.length,
    truncated,
  };
}

/**
 * Convenience string builder returning injection-safe `flowchart LR` Mermaid syntax.
 */
export function buildLemmaMermaidSource(
  lemmas: readonly LemmaNode[],
  selectedLemmaId?: string | null,
): string {
  return buildLemmaMermaidDiagram(lemmas, { selectedLemmaId }).source;
}
