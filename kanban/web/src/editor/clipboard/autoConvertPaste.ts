/**
 * 5-Branch Clipboard Classifier & Auto-Convert Paste Plugin (KB-P3-46, S5.2).
 * Implements:
 * 1. Image/.svg binary paste upload
 * 2. IDE syntax-highlighted code wrapper bypass
 * 3. Rich HTML paste (Step A hidden-DOM prune -> Step B DOMPurify + hast-util-to-mdast -> remark-gfm)
 * 4. Structural Markdown in text/plain
 * 5. Plain text fallback + 2-step Cmd/Ctrl+Z undo contract
 */

import { Plugin } from 'prosemirror-state';
import { type EditorView } from 'prosemirror-view';
import { closeHistory } from 'prosemirror-history';
import { type Node as ProsemirrorNode } from 'prosemirror-model';
import DOMPurify from 'dompurify';
import { fromDom } from 'hast-util-from-dom';
import { toMdast } from 'hast-util-to-mdast';
import { unified } from 'unified';
import remarkGfm from 'remark-gfm';
import remarkStringify from 'remark-stringify';
import { pruneHiddenDom, stripInvisibleUnicode } from './hiddenDomPruner';
import { detectIdeCodePaste } from './ideWrapperBypass';
import { isStructuralMarkdown } from './markdownDensity';
import { ensureTrustedTypesPolicies } from './trustedTypes';
import { parseMarkdown } from '../parseMarkdown';
import { apiFetch } from '../../api/client';

export const MAX_ATTACHMENT_BYTES = 26_214_400; // 25 MiB

export const ALLOWED_IMAGE_MIME_TYPES = new Set([
  'image/png',
  'image/jpeg',
  'image/webp',
  'image/avif',
  'image/gif',
  'image/svg+xml',
]);

export interface ConvertedPasteInfo {
  kind: 'html' | 'ide' | 'markdown';
  prunedHiddenNodes: number;
}

export type UploadAttachmentFn = (
  file: File,
  projectId: string,
  issueId?: string,
) => Promise<{ markdownUri: string; id: string }>;

export interface AutoConvertPasteOptions {
  projectId?: string | undefined;
  issueId?: string | undefined;
  onAnnounce?: ((message: string) => void) | undefined;
  onConverted?: ((info: ConvertedPasteInfo) => void) | undefined;
  uploadAttachment?: UploadAttachmentFn | undefined;
}

function getDomPurify(): typeof DOMPurify {
  /* v8 ignore start */
  if (typeof DOMPurify.sanitize !== 'function') {
    return (DOMPurify as unknown as (w: Window) => typeof DOMPurify)(window);
  }
  /* v8 ignore stop */
  return DOMPurify;
}

export async function defaultUploadAttachment(
  file: File,
  projectId: string,
  issueId?: string,
): Promise<{ markdownUri: string; id: string }> {
  const formData = new FormData();
  formData.append('file', file);
  if (issueId) {
    formData.append('issue_id', issueId);
  }

  const data = (await apiFetch('POST', '/api/v1/projects/{project_ref}/attachments', {
    params: { project_ref: projectId },
    body: formData,
  })) as { markdown_uri?: string; id?: string };

  const id = data.id ?? '';
  // CASCADING CONTRACT [URI-02]: Canonical embedded Markdown attachment URI (attachment://att_<uuid>).
  const cleanId = id.replace(/^att_/, '');
  const markdownUri =
    data.markdown_uri && data.markdown_uri !== ''
      ? data.markdown_uri
      : cleanId !== ''
        ? `attachment://att_${cleanId}`
        : '';

  return {
    markdownUri,
    id,
  };
}

const BLOCK_TEXT_TAGS = new Set([
  'ADDRESS',
  'ARTICLE',
  'ASIDE',
  'BLOCKQUOTE',
  'DD',
  'DIV',
  'DL',
  'DT',
  'FIGCAPTION',
  'FIGURE',
  'FOOTER',
  'H1',
  'H2',
  'H3',
  'H4',
  'H5',
  'H6',
  'HEADER',
  'LI',
  'MAIN',
  'NAV',
  'OL',
  'P',
  'PRE',
  'SECTION',
  'TABLE',
  'TR',
  'UL',
]);

/**
 * Positive URI scheme allowlist for pasted hyperlinks:
 * permits https://, http://, mailto:, attachment://, and safe relative / or # paths (excluding // and /\).
 */
export function isSafeHref(rawHref: string | null | undefined): boolean {
  if (!rawHref) {
    return false;
  }
  const cleaned = stripInvisibleUnicode(rawHref).trim();
  if (cleaned === '') {
    return false;
  }
  // Reject whitespace/control characters embedded inside scheme prefix
  if (/[\s]/.test(cleaned) && !cleaned.startsWith('/') && !cleaned.startsWith('#')) {
    const colonIdx = cleaned.indexOf(':');
    if (colonIdx !== -1 && /\s/.test(cleaned.slice(0, colonIdx))) {
      return false;
    }
  }
  if (cleaned.startsWith('#')) {
    return true;
  }
  if (cleaned.startsWith('/')) {
    return !cleaned.startsWith('//') && !cleaned.startsWith('/\\');
  }
  const lower = cleaned.toLowerCase();
  return (
    lower.startsWith('https://') ||
    lower.startsWith('http://') ||
    lower.startsWith('mailto:') ||
    lower.startsWith('attachment://')
  );
}

function sanitizeHtmlToFragment(html: string): DocumentFragment | null {
  if (!html || html.trim() === '') {
    return null;
  }

  const { sanitizerPolicy } = ensureTrustedTypesPolicies();
  /* v8 ignore next */
  const initialPolicyInput = sanitizerPolicy ? sanitizerPolicy.createHTML(html) : html;

  const parser = new DOMParser();
  const doc = parser.parseFromString(initialPolicyInput, 'text/html');

  // 1. Disarm links outside the explicit safe URI scheme allowlist
  const anchors = Array.from(doc.body.querySelectorAll('a'));
  for (const a of anchors) {
    const href = a.getAttribute('href');
    if (!isSafeHref(href)) {
      const text = a.textContent;
      a.replaceWith(doc.createTextNode(text));
    }
  }

  // 2. Remove non-checkbox inputs so task checkboxes are preserved
  const inputs = Array.from(doc.body.querySelectorAll('input'));
  for (const input of inputs) {
    const type = (input.getAttribute('type') ?? '').toLowerCase();
    if (type !== 'checkbox') {
      input.remove();
    }
  }

  /* v8 ignore next */
  const policyInput = sanitizerPolicy ? sanitizerPolicy.createHTML(doc.body.innerHTML) : doc.body.innerHTML;

  const purify = getDomPurify();
  return purify.sanitize(policyInput, {
    RETURN_DOM_FRAGMENT: true,
    ALLOWED_URI_REGEXP: /^(?:(?:https?|mailto|attachment):|[^a-z]|[a-z+.\-]+(?:[^a-z+.\-:]|$))/i,
    FORBID_TAGS: ['style', 'script', 'iframe', 'form'],
    FORBID_ATTR: ['style', 'onerror', 'onload', 'onclick', 'onmouseover'],
  });
}

function fragmentToMarkdown(clean: DocumentFragment): string {
  const hast = fromDom(clean);
  const mdast = toMdast(hast);
  /* v8 ignore next 3 */
  const rootNode =
    typeof mdast === 'object' && 'type' in mdast && mdast.type === 'root'
      ? mdast
      : { type: 'root', children: [mdast] };

  const processor = unified()
    .use(remarkGfm)
    .use(remarkStringify, { bullet: '-', fence: '`' });

  const markdown = processor.stringify(rootNode as never);

  return stripInvisibleUnicode(markdown.trim());
}

function extractVisiblePlainText(fragment: DocumentFragment): string {
  const parts: string[] = [];

  function walk(node: Node): void {
    if (node.nodeType === Node.TEXT_NODE) {
      parts.push(node.textContent ?? '');
      return;
    }
    if (node.nodeType !== Node.ELEMENT_NODE && node.nodeType !== Node.DOCUMENT_FRAGMENT_NODE) {
      return;
    }
    if (node.nodeType === Node.ELEMENT_NODE) {
      const tag = (node as Element).tagName.toUpperCase();
      if (tag === 'BR' || tag === 'HR') {
        parts.push('\n');
        return;
      }
      if (tag === 'TR') {
        const cells = Array.from(node.childNodes).filter(
          (c) =>
            c.nodeType === Node.ELEMENT_NODE &&
            ((c as Element).tagName.toUpperCase() === 'TD' ||
              (c as Element).tagName.toUpperCase() === 'TH'),
        );
        if (cells.length > 0) {
          cells.forEach((cell, idx) => {
            if (idx > 0) {
              parts.push(' | ');
            }
            for (const cellChild of Array.from(cell.childNodes)) {
              walk(cellChild);
            }
          });
          parts.push('\n');
          return;
        }
      }
      const isBlock = BLOCK_TEXT_TAGS.has(tag);
      if (isBlock && parts.length > 0 && !parts[parts.length - 1]?.endsWith('\n')) {
        parts.push('\n\n');
      }
      for (const child of Array.from(node.childNodes)) {
        walk(child);
      }
      if (isBlock) {
        parts.push('\n\n');
      }
      return;
    }
    for (const child of Array.from(node.childNodes)) {
      walk(child);
    }
  }

  walk(fragment);
  return stripInvisibleUnicode(parts.join('').replace(/\n{3,}/g, '\n\n').trim());
}

/**
 * Converts rich HTML to canonical GFM Markdown via AST transformation pipeline.
 */
export function convertHtmlToMarkdown(html: string): string {
  const clean = sanitizeHtmlToFragment(html);
  if (!clean) {
    return '';
  }
  return fragmentToMarkdown(clean);
}

/**
 * Executes the two-step undo transaction contract:
 * Tr1 inserts plain text (followed by closeHistory).
 * Tr2 replaces that range with the converted Markdown slice (followed by closeHistory).
 * Cmd+Z once reverts to plain text; Cmd+Z twice restores pre-paste state.
 */
export function applyTwoStepPaste(
  view: EditorView,
  plainText: string,
  convertedMarkdown: string,
): void {
  const { from, to } = view.state.selection;

  // Step 1: Insert plain text
  const tr1 = view.state.tr.insertText(plainText, from, to);
  closeHistory(tr1);
  view.dispatch(tr1);

  // Step 2: Replace plain text with converted Markdown blocks
  const insertedEnd = from + plainText.length;
  const { doc } = parseMarkdown(convertedMarkdown);
  const slice = doc.slice(0, doc.content.size);

  const tr2 = view.state.tr.replaceRange(from, insertedEnd, slice);
  closeHistory(tr2);
  view.dispatch(tr2);
}

function findTextPosition(doc: ProsemirrorNode, text: string): number | null {
  let result: number | null = null;
  doc.descendants((node, pos) => {
    if (node.isText && node.text?.includes(text)) {
      result = pos + node.text.indexOf(text);
      return false;
    }
    return true;
  });
  return result;
}

export function handleClipboardPaste(
  view: EditorView,
  event: ClipboardEvent,
  options?: AutoConvertPasteOptions,
): boolean {
  const projectId = options?.projectId ?? 'KAN';
  const clipboardData = event.clipboardData;
  if (!clipboardData) {
    return false;
  }

  // Branch 1: Binary Image / .svg / .pdf paste
  const files = Array.from(clipboardData.files);
  if (files.length > 0) {
    const targetFile = files.find(
      (f) =>
        ALLOWED_IMAGE_MIME_TYPES.has(f.type) ||
        f.name.toLowerCase().endsWith('.svg') ||
        f.type === 'application/pdf' ||
        f.name.toLowerCase().endsWith('.pdf'),
    );

    if (targetFile) {
      // Guard: Reject files exceeding 25 MB client-side without network upload
      if (targetFile.size > MAX_ATTACHMENT_BYTES) {
        options?.onAnnounce?.('Attachment exceeds 25 MB limit');
        return true;
      }

      const isPdf =
        targetFile.type === 'application/pdf' || targetFile.name.toLowerCase().endsWith('.pdf');
      const rawName =
        targetFile.name !== '' ? targetFile.name : isPdf ? 'document.pdf' : 'image.png';
      const sanitizedName = rawName.replace(/[^\w.-]/g, '_');
      const placeholder = `[Uploading ${sanitizedName}...]`;

      // Insert optimistic placeholder
      const { from, to } = view.state.selection;
      const tr = view.state.tr.insertText(placeholder, from, to);
      view.dispatch(tr);

      // Execute upload asynchronously
      const doUpload = options?.uploadAttachment ?? defaultUploadAttachment;
      void doUpload(targetFile, projectId, options?.issueId)
        .then((result) => {
          const foundPos = findTextPosition(view.state.doc, placeholder);
          /* v8 ignore start */
          if (foundPos === null) {
            return;
          }
          /* v8 ignore stop */
          // CASCADING CONTRACT [URI-02]: Normalize fallback paste URI to canonical attachment://att_<uuid>.
          const cleanResultId = result.id.replace(/^att_/, '');
          const targetUri =
            result.markdownUri !== '' ? result.markdownUri : `attachment://att_${cleanResultId}`;
          const insertMarkdown = isPdf
            ? `[${sanitizedName}](${targetUri})`
            : `![${sanitizedName}](${targetUri})`;
          const replaceTr = view.state.tr.insertText(
            insertMarkdown,
            foundPos,
            foundPos + placeholder.length,
          );
          view.dispatch(replaceTr);
        })
        .catch(() => {
          // Roll back placeholder on error
          const foundPos = findTextPosition(view.state.doc, placeholder);
          /* v8 ignore start */
          if (foundPos === null) {
            return;
          }
          /* v8 ignore stop */
          const rollbackTr = view.state.tr.delete(foundPos, foundPos + placeholder.length);
          view.dispatch(rollbackTr);
          options?.onAnnounce?.('Attachment upload failed');
        });

      return true;
    }
  }

  // Branch 2: IDE syntax-highlighted code wrapper bypass
  const ideResult = detectIdeCodePaste(clipboardData);
  if (ideResult.isIdeCode) {
    const lang = ideResult.language;
    const code = ideResult.codeText;
    const fence = code.includes('```') ? '````' : '```';
    const convertedMarkdown = `${fence}${lang}\n${code}\n${fence}`;

    applyTwoStepPaste(view, code, convertedMarkdown);
    options?.onConverted?.({ kind: 'ide', prunedHiddenNodes: ideResult.prunedHiddenNodes });
    return true;
  }

  // Branch 3: Rich HTML paste
  const rawHtml = clipboardData.getData('text/html');
  if (rawHtml.trim().length > 0) {
    const { prunedHtml, prunedHiddenNodes } = pruneHiddenDom(rawHtml);
    const cleanFragment = sanitizeHtmlToFragment(prunedHtml);
    const sanitizedPlainText = cleanFragment ? extractVisiblePlainText(cleanFragment) : '';
    const hasEmbeddedMedia = Boolean(cleanFragment?.querySelector('img, input[type="checkbox"]'));
    const convertedMarkdown =
      cleanFragment && (prunedHiddenNodes === 0 || sanitizedPlainText !== '' || hasEmbeddedMedia)
        ? fragmentToMarkdown(cleanFragment)
        : '';

    if (convertedMarkdown.length > 0) {
      // Derive 2-step undo plain text strictly from the pruned & sanitized DOM, never raw text/plain
      applyTwoStepPaste(
        view,
        sanitizedPlainText !== '' ? sanitizedPlainText : convertedMarkdown,
        convertedMarkdown,
      );
      options?.onConverted?.({ kind: 'html', prunedHiddenNodes });
      return true;
    }

    if (prunedHiddenNodes > 0 && clipboardData.getData('text/plain').trim().length > 0) {
      options?.onConverted?.({ kind: 'html', prunedHiddenNodes });
      return true;
    }
  }

  // Branch 4: Raw Markdown in text/plain
  const rawPlainText = clipboardData.getData('text/plain');
  const plainText = stripInvisibleUnicode(rawPlainText);
  if (plainText.length > 0 && isStructuralMarkdown(plainText)) {
    applyTwoStepPaste(view, plainText, plainText);
    options?.onConverted?.({ kind: 'markdown', prunedHiddenNodes: 0 });
    return true;
  }

  // Branch 5: Plain text fallback — strip invisible Unicode/BiDi/control chars if present
  if (rawPlainText !== '' && plainText !== rawPlainText) {
    const { from, to } = view.state.selection;
    if (plainText.length > 0) {
      view.dispatch(view.state.tr.insertText(plainText, from, to));
    } else if (from !== to) {
      view.dispatch(view.state.tr.delete(from, to));
    }
    return true;
  }

  return false;
}

/**
 * ProseMirror Plugin for 5-branch auto-convert clipboard paste handling.
 */
export function autoConvertPastePlugin(options?: AutoConvertPasteOptions): Plugin {
  return new Plugin({
    props: {
      handleDOMEvents: {
        paste(view: EditorView, event: Event): boolean {
          const clipboardEvent = event as ClipboardEvent;
          if (handleClipboardPaste(view, clipboardEvent, options)) {
            event.preventDefault();
            return true;
          }
          return false;
        },
      },
      handlePaste(view: EditorView, event: ClipboardEvent): boolean {
        return handleClipboardPaste(view, event, options);
      },
    },
  });
}
