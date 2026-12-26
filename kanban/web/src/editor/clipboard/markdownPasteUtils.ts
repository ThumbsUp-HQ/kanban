// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Shared Markdown paste helpers (ReDoS-safe SVG XML detector and complete alt-text escaper).
 */

function isXmlWhitespace(ch: string | undefined): boolean {
  return ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r' || ch === '\f';
}

function skipXmlWhitespace(input: string, start: number): number {
  let pos = start;
  while (pos < input.length && isXmlWhitespace(input[pos])) {
    pos += 1;
  }
  return pos;
}

/**
 * Escapes backslashes and square brackets in a single pass so untrusted filenames
 * cannot break out of Markdown `![alt](uri)` or `[alt](uri)` syntax.
 */
export function escapeMarkdownAlt(name: string): string {
  return name.replace(/[\\[\]]/g, '\\$&');
}

function endsWithSvgCloseTag(lower: string): boolean {
  let end = lower.length;
  // Strip any trailing whitespace and trailing XML comments (<!-- ... -->)
  while (end > 0) {
    while (end > 0 && isXmlWhitespace(lower[end - 1])) {
      end -= 1;
    }
    if (end >= 3 && lower.slice(end - 3, end) === '-->') {
      const commentStart = lower.lastIndexOf('<!--', end - 3);
      if (commentStart === -1) {
        return false;
      }
      const innerClose = lower.indexOf('-->', commentStart + 4);
      if (innerClose !== end - 3) {
        return false;
      }
      end = commentStart;
      continue;
    }
    break;
  }

  if (end === 0 || lower[end - 1] !== '>') {
    return false;
  }
  let cursor = end - 1;
  while (cursor > 0 && isXmlWhitespace(lower[cursor - 1])) {
    cursor -= 1;
  }
  return cursor >= 5 && lower.slice(cursor - 5, cursor) === '</svg';
}

/**
 * Detects standalone SVG XML payloads in strictly O(N) linear time using
 * monotonic `indexOf` scanning (zero regular-expression backtracking).
 * Accepts XML declarations, comments, and benign DOCTYPE declarations in any
 * preamble order, rejects internal DTD subsets (`[`), and tolerates whitespace
 * inside `</svg >` or trailing XML comments.
 */
export function isStandaloneSvgXml(text: string): boolean {
  const trimmed = text.trim();
  if (trimmed === '') {
    return false;
  }

  const lower = trimmed.toLowerCase();
  if (!endsWithSvgCloseTag(lower)) {
    return false;
  }

  let pos = 0;
  let seenXmlDecl = false;
  let seenDoctype = false;

  while (pos < lower.length) {
    pos = skipXmlWhitespace(lower, pos);

    // 1. Optional XML declaration: <?xml ... ?>
    if (!seenXmlDecl && lower.startsWith('<?xml', pos)) {
      const afterXml = lower[pos + 5];
      if (afterXml !== '?' && !isXmlWhitespace(afterXml)) {
        return false;
      }
      const xmlEnd = lower.indexOf('?>', pos + 5);
      if (xmlEnd === -1) {
        return false;
      }
      seenXmlDecl = true;
      pos = xmlEnd + 2;
      continue;
    }

    // 2. Zero or more XML comments: <!-- ... -->
    if (lower.startsWith('<!--', pos)) {
      const commentEnd = lower.indexOf('-->', pos + 4);
      if (commentEnd === -1) {
        return false;
      }
      pos = commentEnd + 3;
      continue;
    }

    // 3. Optional benign SVG DOCTYPE declaration: <!doctype svg ...> (rejects '[' internal DTD subset)
    if (!seenDoctype && lower.startsWith('<!doctype', pos)) {
      const afterDoctype = pos + 9;
      if (!isXmlWhitespace(lower[afterDoctype])) {
        return false;
      }
      const rootPos = skipXmlWhitespace(lower, afterDoctype);
      if (!lower.startsWith('svg', rootPos)) {
        return false;
      }
      const afterRoot = lower[rootPos + 3];
      if (afterRoot !== '>' && !isXmlWhitespace(afterRoot)) {
        return false;
      }
      const doctypeEnd = lower.indexOf('>', rootPos + 3);
      if (doctypeEnd === -1) {
        return false;
      }
      if (lower.slice(rootPos + 3, doctypeEnd).includes('[')) {
        return false;
      }
      seenDoctype = true;
      pos = doctypeEnd + 1;
      continue;
    }

    break;
  }

  // 4. Root <svg> start tag followed by whitespace or '>'
  if (!lower.startsWith('<svg', pos)) {
    return false;
  }
  const afterSvg = lower[pos + 4];
  return afterSvg === '>' || isXmlWhitespace(afterSvg);
}
