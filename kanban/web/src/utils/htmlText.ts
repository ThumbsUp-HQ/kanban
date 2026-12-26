// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Linear-time HTML text sanitization helpers (zero backtracking, fixpoint-safe).
 * Shared across Markdown preview, docs outline extraction, and docs viewer rendering.
 */

export interface StripHtmlTagsOptions {
  readonly stripEmptyAngles?: boolean;
}

function isAsciiWhitespace(ch: string | undefined): boolean {
  return ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r' || ch === '\f';
}

function skipWhitespace(input: string, start: number): number {
  let cursor = start;
  while (cursor < input.length && isAsciiWhitespace(input[cursor])) {
    cursor += 1;
  }
  return cursor;
}

function isTagOpenerSecondChar(
  nextCh: string | undefined,
  stripEmptyAngles: boolean,
): boolean {
  if (nextCh === undefined) {
    return false;
  }
  const code = nextCh.charCodeAt(0);
  if ((code >= 65 && code <= 90) || (code >= 97 && code <= 122)) {
    return true;
  }
  return (
    nextCh === '/' ||
    nextCh === '!' ||
    nextCh === '?' ||
    (stripEmptyAngles && nextCh === '>')
  );
}

function stripHtmlTagsOnce(input: string, stripEmptyAngles: boolean): string {
  const chars: string[] = [];
  const openStarts: number[] = [];

  for (let idx = 0; idx < input.length; idx += 1) {
    const ch = input[idx];
    if (ch === undefined) {
      continue;
    }
    if (ch === '<') {
      if (isTagOpenerSecondChar(input[idx + 1], stripEmptyAngles)) {
        openStarts.push(chars.length);
      }
      chars.push('<');
      continue;
    }
    if (ch === '>' && openStarts.length > 0) {
      const startIdx = openStarts.pop();
      if (startIdx !== undefined) {
        if (chars.length === startIdx + 1 && !stripEmptyAngles) {
          chars.push('>');
        } else {
          chars.length = startIdx;
        }
        continue;
      }
    }
    chars.push(ch);
  }

  return chars.join('');
}

/**
 * Strips HTML tags in linear time without regexes.
 * Only treats `<` as a tag opener when followed by an ASCII letter, `/`, `!`, `?`
 * (or `>` when `stripEmptyAngles` is enabled) so mathematical/prose comparisons
 * like `Latency < 5ms and Throughput > 100` or `if a < b && c > d` remain intact.
 * Repeats to a fixpoint (failing closed on non-convergence) so nested bypass
 * payloads such as `<scr<script>ipt>` or `<<script></script>img src=x>` cannot survive.
 */
export function stripHtmlTagsLinear(
  input: string,
  options?: StripHtmlTagsOptions,
): string {
  if (!input.includes('<')) {
    return input;
  }

  const stripEmptyAngles = options?.stripEmptyAngles ?? false;
  let current = input;
  for (let pass = 0; pass < 32; pass += 1) {
    const next = stripHtmlTagsOnce(current, stripEmptyAngles);
    if (next === current) {
      return next;
    }
    current = next;
  }

  // Fail closed if adversarial tag reconstruction did not converge within 32 passes
  return stripHtmlTagsOnce(current, stripEmptyAngles) === current
    ? current
    : current.replace(/[<>]/g, '');
}

function findHtmlCommentEnd(input: string, from: number): number {
  const stdEnd = input.indexOf('-->', from);
  const bangEnd = input.indexOf('--!>', from);
  if (stdEnd === -1 && bangEnd === -1) {
    return -1;
  }
  if (stdEnd !== -1 && (bangEnd === -1 || stdEnd < bangEnd)) {
    return stdEnd + 3;
  }
  return bangEnd + 4;
}

/**
 * Strips HTML comments (`<!-- ... -->` and HTML5 `<!-- ... --!>`) using a
 * fixpoint linear scanner. Unclosed comments fail closed by dropping to EOF.
 */
export function stripHtmlCommentsLinear(input: string): string {
  if (!input.includes('<!--')) {
    return input;
  }

  let current = input;
  for (let pass = 0; pass < 32; pass += 1) {
    let out = '';
    let cursor = 0;
    while (cursor < current.length) {
      const start = current.indexOf('<!--', cursor);
      if (start === -1) {
        out += current.slice(cursor);
        break;
      }
      out += current.slice(cursor, start);
      const end = findHtmlCommentEnd(current, start + 4);
      if (end === -1) {
        cursor = current.length;
        break;
      }
      cursor = end;
    }
    if (out === current) {
      return out;
    }
    current = out;
  }

  // Fail closed if nested comment reconstruction did not converge within 32 passes
  const remainingCommentIdx = current.indexOf('<!--');
  if (remainingCommentIdx !== -1) {
    return current.slice(0, remainingCommentIdx);
  }
  return current;
}

function matchEmptyNamedAnchorEnd(input: string, lower: string, start: number): number {
  if (!lower.startsWith('<a', start)) {
    return -1;
  }
  if (!isAsciiWhitespace(input[start + 2])) {
    return -1;
  }

  let cursor = skipWhitespace(input, start + 2);
  if (lower.startsWith('id=', cursor)) {
    cursor += 3;
  } else if (lower.startsWith('name=', cursor)) {
    cursor += 5;
  } else {
    return -1;
  }

  const quote = input[cursor];
  if (quote !== '"' && quote !== "'") {
    return -1;
  }
  cursor += 1;

  const closeQuote = input.indexOf(quote, cursor);
  if (closeQuote === -1) {
    return -1;
  }
  const openGtBeforeQuote = input.indexOf('>', cursor);
  if (openGtBeforeQuote !== -1 && openGtBeforeQuote < closeQuote) {
    return -1;
  }

  cursor = skipWhitespace(input, closeQuote + 1);
  if (input[cursor] !== '>') {
    return -1;
  }
  cursor = skipWhitespace(input, cursor + 1);

  if (!lower.startsWith('</a', cursor)) {
    return -1;
  }
  cursor = skipWhitespace(input, cursor + 3);
  if (input[cursor] !== '>') {
    return -1;
  }
  return cursor + 1;
}

/**
 * Strips empty named HTML anchor tags (`<a id="..."></a>` or `<a name="..."></a>`)
 * using a fixpoint linear scanner to prevent nested tag reconstruction.
 */
export function stripEmptyNamedAnchorsLinear(input: string): string {
  if (!input.includes('<')) {
    return input;
  }

  let current = input;
  for (let pass = 0; pass < 32; pass += 1) {
    const lower = current.toLowerCase();
    let out = '';
    let cursor = 0;
    while (cursor < current.length) {
      const start = lower.indexOf('<a', cursor);
      if (start === -1) {
        out += current.slice(cursor);
        break;
      }
      const anchorEnd = matchEmptyNamedAnchorEnd(current, lower, start);
      if (anchorEnd === -1) {
        out += current.slice(cursor, start + 2);
        cursor = start + 2;
        continue;
      }
      out += current.slice(cursor, start);
      cursor = anchorEnd;
    }
    if (out === current) {
      return out;
    }
    current = out;
  }

  // Fail closed if nested empty named anchors did not converge within 32 passes
  return stripHtmlTagsLinear(current, { stripEmptyAngles: true });
}
