/**
 * IDE Syntax-Highlighted Code Wrapper Bypass (KB-P3-46, S5.2).
 * Detects VS Code or editor syntax-highlighted HTML snippets and converts them into clean fenced code blocks.
 */

import { pruneHiddenDom, stripInvisibleUnicode } from './hiddenDomPruner';
import { ensureTrustedTypesPolicies } from './trustedTypes';

export interface IdeCodePasteResult {
  isIdeCode: boolean;
  codeText: string;
  language: string;
  prunedHiddenNodes: number;
}

const VSCODE_MODE_MAP: Record<string, string> = {
  typescript: 'ts',
  typescriptreact: 'tsx',
  javascript: 'js',
  javascriptreact: 'jsx',
  python: 'py',
  markdown: 'md',
  shellscript: 'sh',
  bash: 'sh',
  sh: 'sh',
  dockerfile: 'dockerfile',
  rust: 'rs',
  golang: 'go',
  ruby: 'rb',
  csharp: 'cs',
  cpp: 'cpp',
  c: 'c',
  html: 'html',
  css: 'css',
  scss: 'scss',
  json: 'json',
  yaml: 'yaml',
  sql: 'sql',
};

const DISALLOWED_SEMANTIC_TAGS = new Set([
  'H1',
  'H2',
  'H3',
  'H4',
  'H5',
  'H6',
  'P',
  'UL',
  'OL',
  'LI',
  'TABLE',
  'THEAD',
  'TBODY',
  'TR',
  'TD',
  'TH',
  'BLOCKQUOTE',
  'A',
  'IMG',
  'HR',
]);

const ALLOWED_CODE_WRAPPER_TAGS = new Set(['PRE', 'DIV', 'CODE', 'SPAN', 'BR']);

const CODE_BLOCK_TAGS = new Set([
  'DIV',
  'PRE',
  'P',
  'LI',
  'TR',
  'BLOCKQUOTE',
  'H1',
  'H2',
  'H3',
  'H4',
  'H5',
  'H6',
  'SECTION',
  'ARTICLE',
  'HEADER',
  'FOOTER',
]);

function endsWithNewline(parts: string[]): boolean {
  return Boolean(parts[parts.length - 1]?.endsWith('\n'));
}

function isInterBlockFormattingWhitespace(node: Node, insidePre: boolean): boolean {
  if (insidePre) {
    return false;
  }
  const text = node.textContent ?? '';
  if (!/^\s*[\r\n]\s*$/.test(text)) {
    return false;
  }
  const isBlockSibling = (sib: ChildNode | null): boolean =>
    sib !== null &&
    sib.nodeType === Node.ELEMENT_NODE &&
    CODE_BLOCK_TAGS.has((sib as Element).tagName.toUpperCase());
  const parentTag = node.parentElement?.tagName.toUpperCase() ?? '';
  const insideBlock = CODE_BLOCK_TAGS.has(parentTag);
  return (
    isBlockSibling(node.previousSibling) ||
    isBlockSibling(node.nextSibling) ||
    (insideBlock && (node.previousSibling === null || node.nextSibling === null))
  );
}

/**
 * Extracts visible code text from a pruned DOM root while preserving <br> and block line breaks.
 */
export function extractVisibleCodeText(root: Element): string {
  const parts: string[] = [];
  let needNewlineBeforeInline = false;

  function walk(node: Node, insidePre: boolean): void {
    if (node.nodeType === Node.TEXT_NODE) {
      if (isInterBlockFormattingWhitespace(node, insidePre)) {
        return;
      }
      const txt = (node.textContent ?? '').replace(/\r\n?/g, '\n');
      if (txt.length > 0) {
        if (needNewlineBeforeInline) {
          if (parts.length > 0 && !endsWithNewline(parts) && !txt.startsWith('\n')) {
            parts.push('\n');
          }
          needNewlineBeforeInline = false;
        }
        parts.push(txt);
      }
      return;
    }

    if (node.nodeType !== Node.ELEMENT_NODE) {
      return;
    }

    const el = node as Element;
    const tag = el.tagName.toUpperCase();
    if (tag === 'BR') {
      needNewlineBeforeInline = false;
      parts.push('\n');
      return;
    }

    const isBlock = CODE_BLOCK_TAGS.has(tag);
    if (isBlock) {
      if (parts.length > 0 && !endsWithNewline(parts)) {
        parts.push('\n');
      }
      needNewlineBeforeInline = false;
    }

    const nextInsidePre = insidePre || tag === 'PRE';
    for (const child of Array.from(el.childNodes)) {
      walk(child, nextInsidePre);
    }

    if (isBlock && parts.length > 0 && !endsWithNewline(parts)) {
      needNewlineBeforeInline = true;
    }
  }

  for (const child of Array.from(root.childNodes)) {
    walk(child, false);
  }

  return stripInvisibleUnicode(parts.join(''));
}

/**
 * Detects whether pasted clipboard content originates from an IDE code editor wrapper.
 */
export function detectIdeCodePaste(clipboardData: DataTransfer): IdeCodePasteResult {
  const rawPlainText = clipboardData.getData('text/plain');
  const sanitizedPlainText = stripInvisibleUnicode(rawPlainText);
  const rawHtml = clipboardData.getData('text/html');
  const hasHtml = rawHtml.trim().length > 0;

  // Run hidden-DOM pruner FIRST whenever HTML is present so hidden nodes cannot
  // trigger code-styling heuristics or smuggle payloads via raw text/plain.
  const pruned = hasHtml ? pruneHiddenDom(rawHtml) : { prunedHtml: '', prunedHiddenNodes: 0 };
  const hasHiddenOrInvisible =
    pruned.prunedHiddenNodes > 0 ||
    sanitizedPlainText !== rawPlainText ||
    (hasHtml && stripInvisibleUnicode(rawHtml) !== rawHtml);

  let prunedDoc: Document | null = null;
  if (hasHtml && pruned.prunedHtml.trim() !== '') {
    const { sanitizerPolicy } = ensureTrustedTypesPolicies();
    /* v8 ignore next */
    const policyInput = sanitizerPolicy
      ? sanitizerPolicy.createHTML(pruned.prunedHtml)
      : pruned.prunedHtml;
    const parser = new DOMParser();
    prunedDoc = parser.parseFromString(policyInput, 'text/html');
  }

  // 1. Check for vscode-editor-data
  const vscodeData = clipboardData.getData('vscode-editor-data');
  if (vscodeData) {
    try {
      const parsed = JSON.parse(vscodeData) as { mode?: string };
      const rawMode = (parsed.mode ?? '').trim().toLowerCase();
      const language = VSCODE_MODE_MAP[rawMode] ?? (/^[a-z0-9_-]+$/.test(rawMode) ? rawMode : '');
      const codeText =
        hasHtml && hasHiddenOrInvisible
          ? prunedDoc
            ? extractVisibleCodeText(prunedDoc.body)
            : ''
          : sanitizedPlainText;

      if (codeText.trim() === '') {
        return {
          isIdeCode: false,
          codeText: '',
          language: '',
          prunedHiddenNodes: pruned.prunedHiddenNodes,
        };
      }

      return {
        isIdeCode: true,
        codeText,
        language,
        prunedHiddenNodes: pruned.prunedHiddenNodes,
      };
    } catch {
      // Invalid JSON in vscode-editor-data, fall through to HTML heuristic
    }
  }

  // 2. Check pruned HTML structure for single <pre>/<div> code wrapper with only inline color spans
  if (!prunedDoc) {
    return {
      isIdeCode: false,
      codeText: '',
      language: '',
      prunedHiddenNodes: pruned.prunedHiddenNodes,
    };
  }

  // Verify there are no semantic block elements
  const allElements = Array.from(prunedDoc.body.querySelectorAll('*'));
  for (const el of allElements) {
    const tag = el.tagName.toUpperCase();
    if (DISALLOWED_SEMANTIC_TAGS.has(tag) || !ALLOWED_CODE_WRAPPER_TAGS.has(tag)) {
      return {
        isIdeCode: false,
        codeText: '',
        language: '',
        prunedHiddenNodes: pruned.prunedHiddenNodes,
      };
    }
  }

  // Check that root element is a single <pre> or <div>
  const rootElements = Array.from(prunedDoc.body.children);
  if (rootElements.length !== 1) {
    return {
      isIdeCode: false,
      codeText: '',
      language: '',
      prunedHiddenNodes: pruned.prunedHiddenNodes,
    };
  }

  const root = rootElements[0];
  /* v8 ignore start */
  if (!root) {
    return {
      isIdeCode: false,
      codeText: '',
      language: '',
      prunedHiddenNodes: pruned.prunedHiddenNodes,
    };
  }
  /* v8 ignore stop */
  const rootTag = root.tagName.toUpperCase();
  if (rootTag !== 'PRE' && rootTag !== 'DIV') {
    return {
      isIdeCode: false,
      codeText: '',
      language: '',
      prunedHiddenNodes: pruned.prunedHiddenNodes,
    };
  }

  // Check if remaining visible spans or root contain inline styling (color, background, font-family)
  let hasCodeStyling = false;
  let detectedLang = '';

  const classAttr =
    (root.getAttribute('class') ?? '') +
    ' ' +
    allElements.map((e) => e.getAttribute('class') ?? '').join(' ');
  const langMatch = /\b(?:lang|language)-([a-z0-9_-]+)\b/i.exec(classAttr);
  if (langMatch?.[1]) {
    const raw = langMatch[1].toLowerCase();
    detectedLang = VSCODE_MODE_MAP[raw] ?? raw;
    hasCodeStyling = true;
  }

  for (const el of [root, ...allElements]) {
    const style = el.getAttribute('style') ?? '';
    if (/color\s*:/i.test(style) || /background\s*:/i.test(style) || /font-family\s*:\s*.*mono/i.test(style)) {
      hasCodeStyling = true;
      break;
    }
  }

  if (hasCodeStyling) {
    const extractedDomText = extractVisibleCodeText(prunedDoc.body);
    const codeText =
      !hasHiddenOrInvisible && sanitizedPlainText !== ''
        ? sanitizedPlainText
        : extractedDomText;

    if (codeText.trim() === '') {
      return {
        isIdeCode: false,
        codeText: '',
        language: '',
        prunedHiddenNodes: pruned.prunedHiddenNodes,
      };
    }

    return {
      isIdeCode: true,
      codeText,
      language: detectedLang,
      prunedHiddenNodes: pruned.prunedHiddenNodes,
    };
  }

  return {
    isIdeCode: false,
    codeText: '',
    language: '',
    prunedHiddenNodes: pruned.prunedHiddenNodes,
  };
}
