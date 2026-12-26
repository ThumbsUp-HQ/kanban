/**
 * Mermaid Directive & Resource Firewall (KB-P3-47, S5.3).
 * Sanitizes input Mermaid diagrams by stripping insecure directives,
 * callbacks (click, href, call), @import rules, and raw HTML tags inside labels.
 * Enforces strict byte, node, edge, and supported diagram type bounds.
 */

export const MAX_MERMAID_BYTES = 65536;
export const MAX_MERMAID_NODES = 400;
export const MAX_MERMAID_EDGES = 1000;
export const MERMAID_WATCHDOG_MS = 1500;

export const SUPPORTED_DIAGRAM_TYPES: readonly string[] = Object.freeze([
  'flowchart',
  'graph',
  'sequenceDiagram',
  'stateDiagram-v2',
  'stateDiagram',
  'classDiagram',
  'erDiagram',
  'xychart-beta',
]);

export type MermaidFirewallErrorCode =
  | 'SOURCE_TOO_LARGE'
  | 'EMPTY_SOURCE'
  | 'UNSUPPORTED_DIAGRAM_TYPE'
  | 'NODE_LIMIT_EXCEEDED'
  | 'EDGE_LIMIT_EXCEEDED';

export interface MermaidFirewallSuccess {
  readonly ok: true;
  readonly sanitizedSource: string;
  readonly nodeCount: number;
  readonly edgeCount: number;
  readonly diagramType: string;
  readonly strippedDirectives: readonly string[];
}

export interface MermaidFirewallFailure {
  readonly ok: false;
  readonly code: MermaidFirewallErrorCode;
  readonly message: string;
}

export type MermaidFirewallResult = MermaidFirewallSuccess | MermaidFirewallFailure;

const RESERVED_TOKENS = new Set([
  'flowchart',
  'graph',
  'sequenceDiagram',
  'stateDiagram-v2',
  'stateDiagram',
  'classDiagram',
  'erDiagram',
  'xychart-beta',
  'subgraph',
  'end',
  'direction',
  'TD',
  'TB',
  'BT',
  'RL',
  'LR',
  'autonumber',
  'title',
  'accTitle',
  'accDescr',
  'participant',
  'actor',
  'state',
  'class',
  'note',
  'loop',
  'alt',
  'else',
  'opt',
  'par',
]);

const ER_EDGE_END_CHARS = new Set(['|', 'o', '}', '{']);

// Sorted longest-first so compound arrows match before shorter prefixes.
const MERMAID_EDGE_TOKENS: readonly string[] = Object.freeze([
  '<-->',
  '<==>',
  '-.->',
  '-->>',
  '<|--',
  '--|>',
  '<|..',
  '..|>',
  '-->',
  '---',
  '-.-',
  '==>',
  '===',
  '<--',
  '->>',
  '--x',
  '--)',
  '*--',
  '--*',
  'o--',
  '--o',
  '..>',
  '->',
  '-x',
  '-)',
  '..',
]);

const BOUNDARY_SENSITIVE_EDGE_TOKENS = new Set([
  '..',
  '-x',
  '-)',
  'o--',
  '--o',
  '*--',
  '--*',
]);

const BLOCK_HTML_TAGS = new Set(['script', 'style', 'foreignobject', 'iframe', 'object']);

function isAsciiAlpha(ch: string | undefined): boolean {
  if (ch === undefined) {
    return false;
  }
  const code = ch.charCodeAt(0);
  return (code >= 65 && code <= 90) || (code >= 97 && code <= 122);
}

function isAsciiAlnum(ch: string | undefined): boolean {
  if (ch === undefined) {
    return false;
  }
  const code = ch.charCodeAt(0);
  return (
    (code >= 48 && code <= 57) ||
    (code >= 65 && code <= 90) ||
    (code >= 97 && code <= 122)
  );
}

function isWordOrPathChar(ch: string | undefined): boolean {
  return isAsciiAlnum(ch) || ch === '_' || ch === '/' || ch === '\\' || ch === '.';
}

function isTagNameChar(ch: string | undefined): boolean {
  if (ch === undefined) {
    return false;
  }
  const code = ch.charCodeAt(0);
  return (
    (code >= 65 && code <= 90) ||
    (code >= 97 && code <= 122) ||
    (code >= 48 && code <= 57) ||
    ch === ':' ||
    ch === '-'
  );
}

function isHtmlWhitespace(ch: string | undefined): boolean {
  return ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r' || ch === '\f';
}

function matchErCrowsFootLength(line: string, start: number): number {
  const c0 = line[start];
  if (c0 === undefined || !ER_EDGE_END_CHARS.has(c0)) {
    return 0;
  }
  for (const leftLen of [2, 1] as const) {
    if (leftLen === 2) {
      const c1 = line[start + 1];
      if (c1 === undefined || !ER_EDGE_END_CHARS.has(c1)) {
        continue;
      }
    }
    const mid = start + leftLen;
    const m0 = line[mid];
    const m1 = line[mid + 1];
    if ((m0 !== '-' && m0 !== '.') || (m1 !== '-' && m1 !== '.')) {
      continue;
    }
    const rightStart = mid + 2;
    const r0 = line[rightStart];
    if (r0 === undefined || !ER_EDGE_END_CHARS.has(r0)) {
      continue;
    }
    const r1 = line[rightStart + 1];
    const rightLen = r1 !== undefined && ER_EDGE_END_CHARS.has(r1) ? 2 : 1;
    const totalLen = leftLen + 2 + rightLen;
    if (c0 === 'o' && isAsciiAlnum(line[start - 1])) {
      continue;
    }
    const lastChar = line[start + totalLen - 1];
    if (lastChar === 'o' && isAsciiAlnum(line[start + totalLen])) {
      continue;
    }
    return totalLen;
  }
  return 0;
}

function matchExtendedArrowLength(line: string, start: number): number {
  const ch = line[start];
  if (ch === '<') {
    if (line[start + 1] === '-' && line[start + 2] === '-') {
      let dashEnd = start + 3;
      while (dashEnd < line.length && line[dashEnd] === '-') {
        dashEnd += 1;
      }
      if (line[dashEnd] === '>') {
        return dashEnd + 1 - start;
      }
      return dashEnd - start;
    }
    if (line[start + 1] === '=' && line[start + 2] === '=') {
      let eqEnd = start + 3;
      while (eqEnd < line.length && line[eqEnd] === '=') {
        eqEnd += 1;
      }
      if (line[eqEnd] === '>') {
        return eqEnd + 1 - start;
      }
    }
    return 0;
  }

  if (ch === '-') {
    let dashEnd = start + 1;
    while (dashEnd < line.length && line[dashEnd] === '-') {
      dashEnd += 1;
    }
    const dashLen = dashEnd - start;
    if (dashLen >= 2) {
      if (line[dashEnd] === '>') {
        const end = line[dashEnd + 1] === '>' ? dashEnd + 2 : dashEnd + 1;
        return end - start;
      }
      if (dashLen >= 3) {
        if (line[dashEnd] === '|' && line[dashEnd + 1] === '>') {
          return dashEnd + 2 - start;
        }
        return dashLen;
      }
    }
    return 0;
  }

  if (ch === '=') {
    let eqEnd = start + 1;
    while (eqEnd < line.length && line[eqEnd] === '=') {
      eqEnd += 1;
    }
    const eqLen = eqEnd - start;
    if (eqLen >= 2 && line[eqEnd] === '>') {
      return eqEnd + 1 - start;
    }
    if (eqLen >= 3) {
      return eqLen;
    }
  }

  return 0;
}

/**
 * Counts Mermaid edge tokens on a single line in O(N) time without regexes.
 * Ignores comments, Note prose lines, and double-quoted label strings, greedily
 * consumes extended arrow runs as single edges, and enforces word/path boundaries
 * on short ambiguous tokens.
 */
export function countEdgesInLine(line: string): number {
  const trimmed = line.trim();
  if (trimmed === '' || trimmed.startsWith('%%') || /^note\s+/i.test(trimmed)) {
    return 0;
  }

  let count = 0;
  let i = 0;
  while (i < line.length) {
    // Skip double-quoted label literals ("...", handling \")
    if (line[i] === '"') {
      i += 1;
      while (i < line.length) {
        if (line[i] === '\\' && i + 1 < line.length) {
          i += 2;
          continue;
        }
        if (line[i] === '"') {
          i += 1;
          break;
        }
        i += 1;
      }
      continue;
    }

    const erLen = matchErCrowsFootLength(line, i);
    if (erLen > 0) {
      count += 1;
      i += erLen;
      continue;
    }

    const extLen = matchExtendedArrowLength(line, i);
    if (extLen > 0) {
      count += 1;
      i += extLen;
      continue;
    }

    let matchedTokenLen = 0;
    for (const token of MERMAID_EDGE_TOKENS) {
      if (!line.startsWith(token, i)) {
        continue;
      }
      if (BOUNDARY_SENSITIVE_EDGE_TOKENS.has(token)) {
        const prevCh = i > 0 ? line[i - 1] : undefined;
        const nextCh = line[i + token.length];
        if (isWordOrPathChar(prevCh) || isWordOrPathChar(nextCh)) {
          continue;
        }
      }
      matchedTokenLen = token.length;
      break;
    }
    if (matchedTokenLen > 0) {
      count += 1;
      i += matchedTokenLen;
      continue;
    }

    i += 1;
  }
  return count;
}

function stripDangerousHtmlOnce(input: string): string {
  const lower = input.toLowerCase();
  let out = '';
  let i = 0;

  while (i < input.length) {
    const lt = input.indexOf('<', i);
    if (lt === -1) {
      out += input.slice(i);
      break;
    }

    out += input.slice(i, lt);
    let cursor = lt + 1;
    let isClosing = false;
    if (input[cursor] === '/') {
      isClosing = true;
      cursor += 1;
    }

    // Preserve Mermaid arrows (<-->, <--, <--, <|--) and comparisons (x < 5)
    if (!isAsciiAlpha(input[cursor])) {
      out += '<';
      i = lt + 1;
      continue;
    }

    const nameStart = cursor;
    while (cursor < input.length && isTagNameChar(input[cursor])) {
      cursor += 1;
    }
    const tagName = lower.slice(nameStart, cursor);
    const boundary = input[cursor];
    if (
      boundary !== undefined &&
      !isHtmlWhitespace(boundary) &&
      boundary !== '>' &&
      boundary !== '/'
    ) {
      out += '<';
      i = lt + 1;
      continue;
    }

    if (!isClosing && BLOCK_HTML_TAGS.has(tagName)) {
      const openEnd = input.indexOf('>', cursor);
      if (openEnd === -1) {
        i = input.length;
        break;
      }

      let back = openEnd - 1;
      while (back >= cursor && isHtmlWhitespace(input[back])) {
        back -= 1;
      }
      if (input[back] === '/') {
        i = openEnd + 1;
        continue;
      }

      const closeNeedle = `</${tagName}`;
      let searchFrom = openEnd + 1;
      let closeEnd = -1;
      while (searchFrom < input.length) {
        const closeIdx = lower.indexOf(closeNeedle, searchFrom);
        if (closeIdx === -1) {
          break;
        }
        let scan = closeIdx + closeNeedle.length;
        while (scan < input.length && isHtmlWhitespace(input[scan])) {
          scan += 1;
        }
        if (input[scan] === '>') {
          closeEnd = scan + 1;
          break;
        }
        searchFrom = closeIdx + closeNeedle.length;
      }

      if (closeEnd === -1) {
        i = input.length;
        break;
      }
      i = closeEnd;
      continue;
    }

    const closeAngle = input.indexOf('>', cursor);
    if (closeAngle === -1) {
      if (BLOCK_HTML_TAGS.has(tagName)) {
        i = input.length;
        break;
      }
      out += '<';
      i = lt + 1;
      continue;
    }

    const nestedLt = input.indexOf('<', cursor);
    if (nestedLt !== -1 && nestedLt < closeAngle) {
      out += '<';
      i = lt + 1;
      continue;
    }

    i = closeAngle + 1;
  }

  return out;
}

/**
 * Strips raw HTML tags and dangerous block elements (script, style, foreignObject,
 * iframe, object) using a fixpoint linear scanner that preserves Mermaid arrows
 * and fails closed if nested reconstruction does not converge within 32 passes.
 */
export function stripDangerousHtml(input: string): string {
  let current = input;
  for (let pass = 0; pass < 32; pass += 1) {
    const next = stripDangerousHtmlOnce(current);
    if (next === current) {
      return next;
    }
    current = next;
  }
  return stripDangerousHtmlOnce(current) === current
    ? current
    : current.replace(/[<>]/g, '');
}

function detectDiagramType(source: string): { type: string | null; firstToken: string } {
  const lines = source.split('\n');
  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('%%')) {
      continue;
    }
    const tokenMatch = /^([a-zA-Z0-9_-]+)/.exec(trimmed);
    const token = tokenMatch?.[1] ?? '';
    for (const supported of SUPPORTED_DIAGRAM_TYPES) {
      if (
        trimmed === supported ||
        trimmed.startsWith(`${supported} `) ||
        trimmed.startsWith(`${supported}\t`) ||
        trimmed.startsWith(`${supported}\n`) ||
        trimmed.startsWith(`${supported}:`)
      ) {
        return { type: supported, firstToken: token };
      }
    }
    return { type: null, firstToken: token };
  }
  return { type: null, firstToken: '' };
}

function countNodesAndEdges(
  source: string,
  diagramType: string,
): { nodeCount: number; edgeCount: number } {
  const lines = source.split('\n');
  const nodeSet = new Set<string>();
  let edgeCount = 0;

  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('%%')) {
      continue;
    }

    edgeCount += countEdgesInLine(trimmed);

    switch (diagramType) {
      case 'flowchart':
      case 'graph': {
        const nodeDefRegex =
          /\b([a-zA-Z0-9_#-]+)(?=\s*(?:\[|\(|\{|\>|\/|\||-->|---|-.->|-\.-|==>|===|<--|<-->|<==>|\s*$))/g;
        let m: RegExpExecArray | null;
        while ((m = nodeDefRegex.exec(trimmed)) !== null) {
          const id = m[1];
          if (id && !RESERVED_TOKENS.has(id) && !/^\d+$/.test(id)) {
            nodeSet.add(id);
          }
        }
        break;
      }
      case 'sequenceDiagram': {
        const pMatch = /^(?:participant|actor)\s+([a-zA-Z0-9_]+(?:-[a-zA-Z0-9_]+)*)/i.exec(trimmed);
        if (pMatch?.[1]) {
          nodeSet.add(pMatch[1]);
        } else {
          const mMatch = /^([a-zA-Z0-9_]+(?:-[a-zA-Z0-9_]+)*)\s*(?:->>|-->>|->|-->)\s*([a-zA-Z0-9_]+(?:-[a-zA-Z0-9_]+)*)/.exec(trimmed);
          if (mMatch?.[1] && mMatch[2]) {
            nodeSet.add(mMatch[1]);
            nodeSet.add(mMatch[2]);
          }
        }
        break;
      }
      case 'stateDiagram':
      case 'stateDiagram-v2': {
        const sMatch = /^state\s+([a-zA-Z0-9_#-]+)/i.exec(trimmed);
        if (sMatch?.[1]) {
          nodeSet.add(sMatch[1]);
        } else {
          const tMatch = /^(\[\*\]|[a-zA-Z0-9_#-]+)\s*-->\s*(\[\*\]|[a-zA-Z0-9_#-]+)/.exec(trimmed);
          if (tMatch?.[1] && tMatch[2]) {
            if (tMatch[1] !== '[*]') nodeSet.add(tMatch[1]);
            if (tMatch[2] !== '[*]') nodeSet.add(tMatch[2]);
          }
        }
        break;
      }
      case 'classDiagram': {
        const cMatch = /^class\s+([a-zA-Z0-9_#-]+)/i.exec(trimmed);
        if (cMatch?.[1]) {
          nodeSet.add(cMatch[1]);
        } else {
          const rMatch = /^([a-zA-Z0-9_#-]+)\s*[<|\*\.o-]+\s*([a-zA-Z0-9_#-]+)/.exec(trimmed);
          if (rMatch?.[1] && rMatch[2] && !RESERVED_TOKENS.has(rMatch[1])) {
            nodeSet.add(rMatch[1]);
            nodeSet.add(rMatch[2]);
          }
        }
        break;
      }
      case 'erDiagram': {
        const erMatch = /^([a-zA-Z0-9_#-]+)\s*[|o}{.-]+\s*([a-zA-Z0-9_#-]+)/.exec(trimmed);
        if (erMatch?.[1] && erMatch[2] && !RESERVED_TOKENS.has(erMatch[1])) {
          nodeSet.add(erMatch[1]);
          nodeSet.add(erMatch[2]);
        }
        break;
      }
      case 'xychart-beta':
        nodeSet.add('xychart');
        break;
    }
  }

  return { nodeCount: nodeSet.size, edgeCount };
}

/**
 * Validates and sanitizes untrusted Mermaid diagram source text.
 */
export function sanitizeAndValidateMermaid(rawSource: string): MermaidFirewallResult {
  // Normalize escaped \n if rawSource contains no real newlines (e.g. from attributes or JSON)
  let normalizedSource = rawSource;
  if (!normalizedSource.includes('\n') && normalizedSource.includes('\\n')) {
    normalizedSource = normalizedSource.replace(/\\n/g, '\n');
  }

  // 1. Rejects UTF-8 byte length > 65536
  const encoder = new TextEncoder();
  const byteLength = encoder.encode(normalizedSource).length;
  if (byteLength > MAX_MERMAID_BYTES) {
    return {
      ok: false,
      code: 'SOURCE_TOO_LARGE',
      message: `Diagram source byte length (${String(byteLength)}) exceeds maximum of ${String(MAX_MERMAID_BYTES)} bytes.`,
    };
  }

  // 2. Strip all %%{...}%% directives and record them
  const strippedDirectives: string[] = [];
  let source = normalizedSource.replace(/%%\{[\s\S]*?\}%%/g, (match) => {
    strippedDirectives.push(match.trim());
    return '';
  });

  // 3. Strip CSS @import rules
  source = source.replace(/@import\s+[^;\n]+;?/gi, '');

  // 4. Strip interactive click statements, hrefs, and callbacks line-by-line
  const rawLines = source.split('\n');
  const filteredLines: string[] = [];
  for (const line of rawLines) {
    const trimmed = line.trim();
    if (/^click\s+/i.test(trimmed)) {
      continue;
    }
    if (/^href\s+/i.test(trimmed) || /^call\s+/i.test(trimmed)) {
      continue;
    }
    filteredLines.push(line);
  }
  source = filteredLines.join('\n');

  // 5. Strip raw HTML tags inside labels
  source = stripDangerousHtml(source);

  // 6. Verify first non-comment diagram header token is in supported allowlist
  const { type: diagramType, firstToken } = detectDiagramType(source);
  if (!diagramType) {
    if (!firstToken) {
      return {
        ok: false,
        code: 'EMPTY_SOURCE',
        message: 'Diagram source is empty or contains only comments.',
      };
    }
    return {
      ok: false,
      code: 'UNSUPPORTED_DIAGRAM_TYPE',
      message: `Diagram type '${firstToken}' is not supported. Supported types: ${SUPPORTED_DIAGRAM_TYPES.join(', ')}.`,
    };
  }

  // 7. Count nodes and edges and enforce caps
  const { nodeCount, edgeCount } = countNodesAndEdges(source, diagramType);
  if (nodeCount > MAX_MERMAID_NODES) {
    return {
      ok: false,
      code: 'NODE_LIMIT_EXCEEDED',
      message: `Diagram node count (${String(nodeCount)}) exceeds maximum limit of ${String(MAX_MERMAID_NODES)}.`,
    };
  }
  if (edgeCount > MAX_MERMAID_EDGES) {
    return {
      ok: false,
      code: 'EDGE_LIMIT_EXCEEDED',
      message: `Diagram edge count (${String(edgeCount)}) exceeds maximum limit of ${String(MAX_MERMAID_EDGES)}.`,
    };
  }

  return {
    ok: true,
    sanitizedSource: source.trim(),
    nodeCount,
    edgeCount,
    diagramType,
    strippedDirectives,
  };
}
