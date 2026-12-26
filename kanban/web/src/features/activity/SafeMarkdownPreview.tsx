/**
 * Deterministic zero-HTML safe GFM Markdown preview renderer (KAN-579, KB-P3-44, S5.1).
 * Uses unified + remark-parse + remark-gfm MDAST to render full GitHub Flavored Markdown
 * without dangerouslySetInnerHTML or inline style={{...}} attributes.
 */

import React, { useLayoutEffect, useState, type JSX, type ReactNode } from 'react';
import { unified } from 'unified';
import remarkParse from 'remark-parse';
import remarkGfm from 'remark-gfm';
import { MediaViewport } from '../../editor/media/MediaViewport';
import { createSafeSvgBlobUrl } from '../../editor/media/safeSvg';
import { MermaidBlockView } from '../../editor/mermaid/MermaidBlockView';
import { resolveMediaUrl } from '../../editor/media/mediaUrlResolver';
import { PdfAttachmentCard } from '../../components/attachments/PdfAttachmentCard';
import { Callout } from '../../components/ui/Callout';
import { parseGfmAlertMarker } from '../../components/ui/gfmAlerts';
import { useCachedAirGapMode } from '../../app/useSystemStatus';
import { stripHtmlTagsLinear } from '../../utils/htmlText';
import './SafeMarkdownPreview.css';

export type CommentBodyRenderer = (markdown: string) => ReactNode;

let customRenderer: CommentBodyRenderer | null = null;

export function registerCommentBodyRenderer(renderer: CommentBodyRenderer | null): void {
  customRenderer = renderer;
}

export function getCommentBodyRenderer(): CommentBodyRenderer | null {
  return customRenderer;
}

interface SafeMarkdownPreviewProps {
  readonly markdown: string;
  readonly className?: string;
  readonly disableMedia?: boolean;
  readonly suppressRawHtml?: boolean;
  readonly airGapMode?: boolean | undefined;
  readonly resolveAttachmentUrl?: ((attachmentId: string) => string) | undefined;
}

export interface MdastNode {
  type: string;
  value?: string;
  children?: MdastNode[];
  depth?: number;
  lang?: string | null;
  meta?: string | null;
  ordered?: boolean | null;
  start?: number | null;
  checked?: boolean | null;
  align?: ('left' | 'center' | 'right' | null)[] | null;
  url?: string;
  title?: string | null;
  alt?: string | null;
}

const remarkProcessor = unified().use(remarkParse).use(remarkGfm);

export function isSafeUrl(url: string): boolean {
  const trimmed = url.trim();
  const lower = trimmed.toLowerCase();
  if (lower.startsWith('//') || lower.startsWith('/\\') || lower.startsWith('\\')) {
    return false;
  }
  // CASCADING CONTRACT [URI-02]: Allow attachment://att_<uuid>, attachment://<uuid>, and /api/v1/attachments/<uuid>.
  // Security (SEC-WEBUI-006): Ban blob: on anchor links (matches server html_to_gfm.py);
  // internal sanitized SVG/diagram <img> previews use isSafeImageUrl / direct MediaViewport props.
  return (
    lower.startsWith('https://') ||
    lower.startsWith('http://') ||
    lower.startsWith('mailto:') ||
    lower.startsWith('attachment://') ||
    lower.startsWith('#') ||
    lower.startsWith('/api/') ||
    lower.startsWith('/') ||
    lower.startsWith('?gatetranscript=')
  );
}

export function isSafeImageUrl(url: string): boolean {
  const trimmed = url.trim();
  const lower = trimmed.toLowerCase();
  if (lower.startsWith('//') || lower.startsWith('/\\') || lower.startsWith('\\')) {
    return false;
  }
  return lower.startsWith('blob:') || isSafeUrl(trimmed);
}

export function isGateTranscriptUrl(url: string): boolean {
  const trimmed = url.trim();
  const isSafeRelative =
    trimmed.startsWith('?') ||
    (trimmed.startsWith('/') && !trimmed.startsWith('//') && !trimmed.startsWith('/\\'));
  if (!isSafeRelative) {
    return false;
  }
  try {
    const origin =
      typeof window !== 'undefined' &&
      window.location.origin &&
      window.location.origin !== 'null'
        ? window.location.origin
        : 'https://kanban.local';
    const parsed = new URL(trimmed, origin);
    return parsed.origin === origin && parsed.searchParams.has('gateTranscript');
  } catch {
    return false;
  }
}

function extractPlainText(nodes: MdastNode[] | undefined): string {
  if (!nodes) return '';
  return nodes
    .map((n) => {
      if (typeof n.value === 'string') return n.value;
      if (typeof n.alt === 'string') return n.alt;
      return extractPlainText(n.children);
    })
    .join('');
}

const HTML_ENTITY_DECODE_MAP: Readonly<Record<string, string>> = {
  '&amp;': '&',
  '&lt;': '<',
  '&gt;': '>',
  '&quot;': '"',
  '&#39;': "'",
};

export function stripTagsToText(raw: string): string {
  const withoutTags = stripHtmlTagsLinear(raw, { stripEmptyAngles: true });
  return withoutTags
    .replace(/&(?:amp|lt|gt|quot|#39);/g, (entity) => HTML_ENTITY_DECODE_MAP[entity] ?? entity)
    .trim();
}

export interface RenderContext {
  blockIdx: number;
  svgIdx: number;
  disableMedia: boolean;
  suppressRawHtml: boolean;
  airGapMode?: boolean | undefined;
  resolveAttachmentUrl?: ((attachmentId: string) => string) | undefined;
}

interface InlineOptions {
  readonly pdfCounterRef?: { count: number };
  readonly disableMedia?: boolean;
  readonly suppressRawHtml?: boolean;
  readonly airGapMode?: boolean;
  readonly resolveAttachmentUrl?: ((attachmentId: string) => string) | undefined;
}

function computeSuppressedHtmlRanges(nodes: MdastNode[]): Set<number> {
  const suppressed = new Set<number>();
  const openStack: { tag: 'script' | 'style'; idx: number }[] = [];

  nodes.forEach((node, idx) => {
    if (node.type !== 'html') return;
    const rawTag = (node.value ?? '').trim();
    const openMatch = /^<(script|style)\b/i.exec(rawTag);
    if (openMatch?.[1] && !rawTag.endsWith('/>') && !/<\/(?:script|style)\s*>$/i.test(rawTag)) {
      openStack.push({ tag: openMatch[1].toLowerCase() as 'script' | 'style', idx });
      return;
    }
    const closeMatch = /^<\/(script|style)\s*>$/i.exec(rawTag);
    if (closeMatch?.[1]) {
      const targetTag = closeMatch[1].toLowerCase();
      for (let s = openStack.length - 1; s >= 0; s -= 1) {
        const entry = openStack[s];
        if (entry?.tag === targetTag) {
          openStack.splice(s, 1);
          for (let k = entry.idx; k <= idx; k += 1) {
            suppressed.add(k);
          }
          break;
        }
      }
    }
  });

  return suppressed;
}

export function renderInlineNodes(
  nodes: MdastNode[] | undefined,
  keyPrefix: string,
  options?: InlineOptions,
): ReactNode[] {
  if (!nodes || nodes.length === 0) return [];
  const pdfRef = options?.pdfCounterRef ?? { count: 0 };
  const disableMedia = Boolean(options?.disableMedia);
  const suppressRawHtml = Boolean(options?.suppressRawHtml);
  const airGapMode = Boolean(options?.airGapMode);
  const resolveAttachmentUrl = options?.resolveAttachmentUrl;
  const nextOpts: InlineOptions = {
    pdfCounterRef: pdfRef,
    disableMedia,
    suppressRawHtml,
    airGapMode,
    resolveAttachmentUrl,
  };
  const out: ReactNode[] = [];
  const suppressedIndices = suppressRawHtml ? computeSuppressedHtmlRanges(nodes) : null;

  nodes.forEach((node, idx) => {
    const key = `${keyPrefix}-${String(idx)}`;
    if (suppressRawHtml && (node.type === 'html' || suppressedIndices?.has(idx))) {
      return;
    }

    switch (node.type) {
      case 'text':
        out.push(node.value ?? '');
        break;

      case 'strong':
        out.push(<strong key={key}>{renderInlineNodes(node.children, key, nextOpts)}</strong>);
        break;

      case 'emphasis':
        out.push(<em key={key}>{renderInlineNodes(node.children, key, nextOpts)}</em>);
        break;

      case 'delete':
        out.push(
          <del key={key} className="safe-md__del">
            {renderInlineNodes(node.children, key, nextOpts)}
          </del>,
        );
        break;

      case 'inlineCode':
        out.push(
          <code key={key} className="safe-md__inline-code">
            {node.value ?? ''}
          </code>,
        );
        break;

      case 'break':
        out.push(<br key={key} />);
        break;

      case 'image': {
        if (disableMedia) {
          break;
        }
        const imgUrl = node.url ?? '';
        const imgAlt = node.alt ?? '';
        if (imgUrl && isSafeImageUrl(imgUrl)) {
          out.push(
            <MediaViewport
              key={key}
              src={imgUrl}
              alt={imgAlt}
              airGapMode={airGapMode}
              resolveAttachmentUrl={resolveAttachmentUrl}
              testId={`${keyPrefix}-media-${String(idx)}`}
            />,
          );
        } else {
          out.push(imgAlt);
        }
        break;
      }

      case 'link': {
        const linkUrl = node.url ?? '';
        const linkLabel = extractPlainText(node.children);
        const linkChildren = renderInlineNodes(node.children, key, nextOpts);
        if (linkUrl && isSafeUrl(linkUrl)) {
          const lowerUrl = linkUrl.toLowerCase();
          const lowerText = linkLabel.toLowerCase();
          const isAttachmentProto = lowerUrl.startsWith('attachment://');
          const isRelativeAttachmentPath =
            lowerUrl.startsWith('/api/v1/attachments/') &&
            !lowerUrl.startsWith('//') &&
            !lowerUrl.includes('\\');
          const isPdfAttachment =
            !disableMedia &&
            (isAttachmentProto || isRelativeAttachmentPath) &&
            (lowerText.endsWith('.pdf') || lowerUrl.endsWith('.pdf'));

          if (isPdfAttachment) {
            const resolved = resolveMediaUrl(linkUrl, {
              resolveAttachmentUrl,
              airGapMode,
            });
            if (resolved.url && (resolved.kind === 'attachment' || resolved.kind === 'relative')) {
              const pdfIdx = pdfRef.count++;
              out.push(
                <PdfAttachmentCard
                  key={key}
                  filename={linkLabel || 'attachment.pdf'}
                  downloadUrl={resolved.url}
                  testId={`${keyPrefix}-pdf-${String(pdfIdx)}`}
                />,
              );
            } else {
              out.push(linkLabel || 'attachment.pdf');
            }
          } else if (isAttachmentProto && resolveAttachmentUrl) {
            const resolved = resolveMediaUrl(linkUrl, {
              resolveAttachmentUrl,
              airGapMode,
            });
            if (resolved.url && resolved.kind === 'attachment') {
              out.push(
                <a
                  key={key}
                  href={resolved.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="safe-md__link"
                  title={node.title ?? undefined}
                >
                  {linkChildren}
                </a>,
              );
            } else {
              out.push(linkChildren);
            }
          } else if (isGateTranscriptUrl(linkUrl)) {
            const safeGateUrl = linkUrl.trim();
            out.push(
              <a
                key={key}
                href={safeGateUrl}
                className="safe-md__link safe-md__link--in-app"
                title={node.title ?? undefined}
                onClick={(e) => {
                  e.preventDefault();
                  const nextUrl = safeGateUrl.startsWith('?')
                    ? `${window.location.pathname}${safeGateUrl}${window.location.hash}`
                    : safeGateUrl;
                  window.history.pushState({}, '', nextUrl);
                  window.dispatchEvent(new PopStateEvent('popstate'));
                }}
              >
                {linkChildren}
              </a>,
            );
          } else if (
            linkUrl.trim().startsWith('#') ||
            (linkUrl.trim().startsWith('/') && !linkUrl.trim().startsWith('//'))
          ) {
            out.push(
              <a
                key={key}
                href={linkUrl}
                className="safe-md__link"
                title={node.title ?? undefined}
              >
                {linkChildren}
              </a>,
            );
          } else {
            out.push(
              <a
                key={key}
                href={linkUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="safe-md__link"
                title={node.title ?? undefined}
              >
                {linkChildren}
              </a>,
            );
          }
        } else {
          out.push(linkChildren.length > 0 ? <React.Fragment key={key}>{linkChildren}</React.Fragment> : linkLabel);
        }
        break;
      }

      case 'html': {
        const raw = (node.value ?? '').trim();
        if (/^<!--[\s\S]*-->$/.test(raw)) {
          break;
        }
        if (/^<br\s*\/?>$/i.test(raw)) {
          out.push(<br key={key} />);
          break;
        }
        out.push(node.value ?? '');
        break;
      }

      default:
        if (node.children) {
          out.push(...renderInlineNodes(node.children, key, nextOpts));
        } else if (typeof node.value === 'string') {
          out.push(node.value);
        }
        break;
    }
  });

  return out;
}

export function renderInlineContent(text: string, keyPrefix: string): ReactNode[] {
  if (!text) return [];
  const tree = remarkProcessor.parse(text) as unknown as MdastNode;
  const firstChild = tree.children?.[0];
  if (firstChild?.type === 'paragraph') {
    return renderInlineNodes(firstChild.children, keyPrefix);
  }
  return renderInlineNodes(tree.children, keyPrefix);
}

interface SafeSvgFenceBlockProps {
  readonly rawSvg: string;
  readonly testId: string;
}

function SafeSvgFenceBlock({ rawSvg, testId }: SafeSvgFenceBlockProps): JSX.Element | null {
  const [svgResult, setSvgResult] = useState<ReturnType<typeof createSafeSvgBlobUrl> | null>(null);

  useLayoutEffect(() => {
    const next = createSafeSvgBlobUrl(rawSvg);
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setSvgResult(next);
    return () => {
      if (next.ok) {
        next.revoke();
      }
    };
  }, [rawSvg]);

  if (!svgResult) {
    return null;
  }

  if (!svgResult.ok) {
    return (
      <div className="media-airgap-placeholder" role="alert" data-testid={`${testId}-error`}>
        <span>Unsafe or invalid SVG ({svgResult.error}): {svgResult.message}</span>
      </div>
    );
  }

  return (
    <MediaViewport
      src={svgResult.blobUrl}
      rawSource={rawSvg}
      safeFilename="diagram.svg"
      testId={testId}
    />
  );
}

function hasImageNode(nodes: MdastNode[] | undefined): boolean {
  if (!nodes) return false;
  return nodes.some((n) => n.type === 'image' || hasImageNode(n.children));
}

function inlineOptsFromCtx(ctx: RenderContext): InlineOptions {
  return {
    disableMedia: ctx.disableMedia,
    suppressRawHtml: ctx.suppressRawHtml,
    airGapMode: Boolean(ctx.airGapMode),
    resolveAttachmentUrl: ctx.resolveAttachmentUrl,
  };
}

function renderListNode(node: MdastNode, ctx: RenderContext, keyPrefix: string): JSX.Element {
  const isOrdered = Boolean(node.ordered);
  const items = node.children ?? [];
  const renderedItems = items.map((item, idx) => {
    const itemKey = `${keyPrefix}-li-${String(idx)}`;
    const isTask = typeof item.checked === 'boolean';
    const itemChildren = item.children ?? [];
    const singleParagraph =
      itemChildren.length === 1 && itemChildren[0]?.type === 'paragraph';

    const content = singleParagraph
      ? renderInlineNodes(itemChildren[0]?.children, itemKey, inlineOptsFromCtx(ctx))
      : renderBlockNodes(itemChildren, ctx, itemKey);

    if (isTask) {
      return (
        <li key={itemKey} className="safe-md__li safe-md__task-item">
          <input
            type="checkbox"
            className="safe-md__task-checkbox"
            checked={Boolean(item.checked)}
            readOnly
            disabled
            aria-label={item.checked ? 'Completed task' : 'Incomplete task'}
          />
          <span className="safe-md__task-label">{content}</span>
        </li>
      );
    }

    return (
      <li key={itemKey} className="safe-md__li">
        {content}
      </li>
    );
  });

  if (isOrdered) {
    const startAttr = typeof node.start === 'number' && node.start !== 1 ? node.start : undefined;
    return (
      <ol key={keyPrefix} className="safe-md__ol" start={startAttr}>
        {renderedItems}
      </ol>
    );
  }

  return (
    <ul key={keyPrefix} className="safe-md__ul">
      {renderedItems}
    </ul>
  );
}

function renderTableNode(
  node: MdastNode,
  ctx: RenderContext,
  keyPrefix: string,
): JSX.Element | null {
  const rows = node.children ?? [];
  if (rows.length === 0) return null;
  const aligns = node.align ?? [];
  const headerRow = rows[0];
  const bodyRows = rows.slice(1);
  const inlOpts = inlineOptsFromCtx(ctx);

  return (
    <div key={keyPrefix} className="safe-md__table-wrap">
      <table className="safe-md__table">
        {headerRow && (
          <thead>
            <tr>
              {(headerRow.children ?? []).map((cell, colIdx) => {
                const align = aligns[colIdx] ?? undefined;
                return (
                  <th
                    key={`${keyPrefix}-th-${String(colIdx)}`}
                    className="safe-md__th"
                    data-align={align ?? undefined}
                  >
                    {renderInlineNodes(cell.children, `${keyPrefix}-th-${String(colIdx)}`, inlOpts)}
                  </th>
                );
              })}
            </tr>
          </thead>
        )}
        {bodyRows.length > 0 && (
          <tbody>
            {bodyRows.map((row, rowIdx) => (
              <tr key={`${keyPrefix}-tr-${String(rowIdx)}`}>
                {(row.children ?? []).map((cell, colIdx) => {
                  const align = aligns[colIdx] ?? undefined;
                  return (
                    <td
                      key={`${keyPrefix}-td-${String(rowIdx)}-${String(colIdx)}`}
                      className="safe-md__td"
                      data-align={align ?? undefined}
                    >
                      {renderInlineNodes(
                        cell.children,
                        `${keyPrefix}-td-${String(rowIdx)}-${String(colIdx)}`,
                        inlOpts,
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        )}
      </table>
    </div>
  );
}

function renderDetailsBlock(
  openTagHtml: string,
  innerNodes: MdastNode[],
  ctx: RenderContext,
  keyPrefix: string,
): JSX.Element {
  const isOpen = /\bopen\b/i.test(openTagHtml);
  const sumMatch = /<summary(?:\s+[^>]*)?>([\s\S]*?)<\/summary>/i.exec(openTagHtml);
  let summaryText = sumMatch?.[1] ? stripTagsToText(sumMatch[1]) : '';

  let bodyNodes = innerNodes;
  if (!summaryText && bodyNodes.length > 0 && bodyNodes[0]?.type === 'html') {
    const firstHtml = bodyNodes[0].value ?? '';
    const firstSum = /<summary(?:\s+[^>]*)?>([\s\S]*?)<\/summary>/i.exec(firstHtml);
    if (firstSum?.[1] !== undefined) {
      summaryText = stripTagsToText(firstSum[1]);
      bodyNodes = bodyNodes.slice(1);
    }
  }

  return (
    <details key={keyPrefix} className="safe-md__details" open={isOpen}>
      <summary className="safe-md__summary">{summaryText || 'Details'}</summary>
      <div className="safe-md__details-body">
        {renderBlockNodes(bodyNodes, ctx, `${keyPrefix}-body`)}
      </div>
    </details>
  );
}

function renderSingleHtmlDetails(
  rawHtml: string,
  keyPrefix: string,
  ctx: RenderContext,
): JSX.Element | null {
  const match = /^<details([^>]*)>([\s\S]*)<\/details>$/i.exec(rawHtml.trim());
  if (!match) return null;
  const attrs = match[1] ?? '';
  let inner = match[2] ?? '';
  const isOpen = /\bopen\b/i.test(attrs);
  let summaryText = 'Details';

  const sumMatch = /<summary(?:\s+[^>]*)?>([\s\S]*?)<\/summary>/i.exec(inner);
  if (sumMatch) {
    summaryText = stripTagsToText(sumMatch[1] ?? '') || 'Details';
    inner = inner.replace(sumMatch[0], '');
  }

  const trimmedBody = inner.trim();
  return (
    <details key={keyPrefix} className="safe-md__details" open={isOpen}>
      <summary className="safe-md__summary">{summaryText}</summary>
      {trimmedBody && (
        <div className="safe-md__details-body">
          <SafeMarkdownPreview
            markdown={trimmedBody}
            className="safe-md__details-inner"
            disableMedia={ctx.disableMedia}
            suppressRawHtml={ctx.suppressRawHtml}
            resolveAttachmentUrl={ctx.resolveAttachmentUrl}
          />
        </div>
      )}
    </details>
  );
}

export function renderBlockNodes(
  nodes: MdastNode[],
  ctx: RenderContext,
  scopePrefix = '',
): ReactNode[] {
  const blocks: ReactNode[] = [];
  let i = 0;

  while (i < nodes.length) {
    const node = nodes[i];
    if (!node) {
      i += 1;
      continue;
    }

    const idx = ctx.blockIdx++;
    const prefix = scopePrefix ? `${scopePrefix}-b-${String(idx)}` : `b-${String(idx)}`;

    switch (node.type) {
      case 'heading': {
        const level = Math.min(6, Math.max(1, node.depth ?? 1));
        const hKey = `${scopePrefix ? `${scopePrefix}-` : ''}h-${String(idx)}`;
        const content = renderInlineNodes(node.children, hKey, inlineOptsFromCtx(ctx));
        const className = `safe-md__h${String(level)}`;
        switch (level) {
          case 1:
            blocks.push(<h1 key={hKey} className={className}>{content}</h1>);
            break;
          case 2:
            blocks.push(<h2 key={hKey} className={className}>{content}</h2>);
            break;
          case 3:
            blocks.push(<h3 key={hKey} className={className}>{content}</h3>);
            break;
          case 4:
            blocks.push(<h4 key={hKey} className={className}>{content}</h4>);
            break;
          case 5:
            blocks.push(<h5 key={hKey} className={className}>{content}</h5>);
            break;
          default:
            blocks.push(<h6 key={hKey} className={className}>{content}</h6>);
            break;
        }
        break;
      }

      case 'paragraph': {
        const pKey = `${scopePrefix ? `${scopePrefix}-` : ''}p-${String(idx)}`;
        const content = renderInlineNodes(node.children, pKey, inlineOptsFromCtx(ctx));
        if (!ctx.disableMedia && hasImageNode(node.children)) {
          blocks.push(
            <div key={pKey} className="safe-md__p safe-md__media-block">
              {content}
            </div>,
          );
        } else if (content.length > 0) {
          blocks.push(
            <p key={pKey} className="safe-md__p">
              {content}
            </p>,
          );
        }
        break;
      }

      case 'blockquote': {
        const bqChildren = node.children ?? [];
        const firstChildBlock = bqChildren[0];
        const firstInline =
          firstChildBlock?.type === 'paragraph' ? firstChildBlock.children?.[0] : undefined;
        const alertMatch =
          firstInline?.type === 'text'
            ? parseGfmAlertMarker(firstInline.value ?? '')
            : null;

        if (alertMatch && firstChildBlock) {
          const restInlines = firstChildBlock.children?.slice(1) ?? [];
          const nextFirstParagraphChildren: MdastNode[] = alertMatch.rest
            ? [{ type: 'text', value: alertMatch.rest }, ...restInlines]
            : restInlines;
          const bodyNodes: MdastNode[] =
            nextFirstParagraphChildren.length > 0
              ? [{ ...firstChildBlock, children: nextFirstParagraphChildren }, ...bqChildren.slice(1)]
              : bqChildren.slice(1);

          blocks.push(
            <Callout
              key={prefix}
              variant={alertMatch.spec.variant}
              title={alertMatch.spec.title}
              className="safe-md__callout"
            >
              {renderBlockNodes(bodyNodes, ctx, prefix)}
            </Callout>,
          );
          break;
        }

        blocks.push(
          <blockquote key={prefix} className="safe-md__blockquote">
            {renderBlockNodes(bqChildren, ctx, prefix)}
          </blockquote>,
        );
        break;
      }

      case 'list':
        blocks.push(renderListNode(node, ctx, prefix));
        break;

      case 'table': {
        const tableEl = renderTableNode(node, ctx, prefix);
        if (tableEl) blocks.push(tableEl);
        break;
      }

      case 'code': {
        const codeLang = (node.lang ?? '').trim().toLowerCase();
        const codeValue = node.value ?? '';
        if (!ctx.disableMedia && codeLang === 'mermaid') {
          blocks.push(
            <MermaidBlockView
              key={`mermaid-${String(idx)}`}
              source={codeValue}
              readOnly={true}
            />,
          );
        } else if (!ctx.disableMedia && codeLang === 'svg') {
          const svgId = ctx.svgIdx++;
          blocks.push(
            <SafeSvgFenceBlock
              key={`svg-${String(idx)}`}
              rawSvg={codeValue}
              testId={`safe-md-svg-${String(svgId)}`}
            />,
          );
        } else {
          blocks.push(
            <pre key={`code-${String(idx)}`} className="safe-md__code-block">
              <code className={codeLang ? `language-${codeLang}` : undefined}>
                {codeValue}
              </code>
            </pre>,
          );
        }
        break;
      }

      case 'thematicBreak':
        blocks.push(<hr key={`hr-${String(idx)}`} className="safe-md__hr" />);
        break;

      case 'html': {
        if (ctx.suppressRawHtml) {
          break;
        }
        const raw = (node.value ?? '').trim();
        if (/^<!--[\s\S]*-->$/.test(raw)) {
          break;
        }
        if (/^<br\s*\/?>$/i.test(raw)) {
          blocks.push(<br key={`br-${String(idx)}`} />);
          break;
        }
        if (/^<hr\s*\/?>$/i.test(raw)) {
          blocks.push(<hr key={`hr-${String(idx)}`} className="safe-md__hr" />);
          break;
        }
        const singleDetails = renderSingleHtmlDetails(raw, `details-${String(idx)}`, ctx);
        if (singleDetails) {
          blocks.push(singleDetails);
          break;
        }
        if (/^<details(?:\s+[^>]*)?>/i.test(raw)) {
          let depth = 1;
          let endIdx = i + 1;
          const inner: MdastNode[] = [];
          while (endIdx < nodes.length && depth > 0) {
            const candidate = nodes[endIdx];
            if (candidate?.type === 'html') {
              const candRaw = (candidate.value ?? '').trim();
              if (/^<details(?:\s+[^>]*)?>/i.test(candRaw) && !/<\/details>$/i.test(candRaw)) {
                depth += 1;
              } else if (/^<\/details>$/i.test(candRaw)) {
                depth -= 1;
                if (depth === 0) break;
              }
            }
            if (candidate) inner.push(candidate);
            endIdx += 1;
          }
          blocks.push(renderDetailsBlock(raw, inner, ctx, `details-${String(idx)}`));
          i = endIdx + 1;
          continue;
        }
        blocks.push(
          <p key={`raw-${String(idx)}`} className="safe-md__p">
            {node.value ?? ''}
          </p>,
        );
        break;
      }

      default:
        break;
    }

    i += 1;
  }

  return blocks;
}

export function SafeMarkdownPreview({
  markdown,
  className = 'safe-md-preview',
  disableMedia = false,
  suppressRawHtml = false,
  airGapMode: airGapModeProp,
  resolveAttachmentUrl,
}: SafeMarkdownPreviewProps): JSX.Element {
  const cachedAirGapMode = useCachedAirGapMode();
  const effectiveAirGapMode = airGapModeProp ?? cachedAirGapMode;
  const rootClassName = className.split(/\s+/).includes('safe-md-preview')
    ? className
    : `safe-md-preview ${className}`.trim();

  if (customRenderer) {
    const customResult = customRenderer(markdown);
    if (customResult !== null && customResult !== undefined) {
      return <div className={rootClassName}>{customResult}</div>;
    }
  }

  const normalized = markdown.replace(/\r\n/g, '\n');
  const tree = remarkProcessor.parse(normalized) as unknown as MdastNode;
  const ctx: RenderContext = {
    blockIdx: 0,
    svgIdx: 0,
    disableMedia,
    suppressRawHtml,
    airGapMode: effectiveAirGapMode,
    resolveAttachmentUrl,
  };
  const blocks = renderBlockNodes(tree.children ?? [], ctx);

  return <div className={rootClassName}>{blocks}</div>;
}
