// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useEffect, useRef, useState, type JSX, type ReactNode } from 'react';
import { MermaidBlockView } from '../../editor/mermaid/MermaidBlockView';
import { Callout } from '../../components/ui/Callout';
import { parseGfmAlertMarker } from '../../components/ui/gfmAlerts';
import {
  allocateHeadingSlug,
  CHAPTER_BY_SLUG,
  resolveChapterSlug,
  slugifyAnchor,
} from './docsService';
import * as wikiManifestMod from './wikiManifest';
import {
  stripEmptyNamedAnchorsLinear,
  stripHtmlCommentsLinear,
} from '../../utils/htmlText';
import './DocMarkdownViewer.css';

export interface DocMarkdownViewerProps {
  content: string;
  className?: string | undefined;
  testId?: string | undefined;
  activeAnchor?: string | null | undefined;
  eagerFirstImage?: boolean | undefined;
  onNavigateSection?: ((anchor: string) => void) | undefined;
  onNavigateDoc?: ((href: string) => void) | undefined;
}

export function resolveSafeDocLinkHref(url: string): string | null {
  const trimmed = url.trim();
  if (trimmed.includes('\\') || trimmed.startsWith('/\\')) {
    return null;
  }
  const lower = trimmed.toLowerCase();
  if (
    lower.startsWith('https://') ||
    lower.startsWith('http://') ||
    lower.startsWith('mailto:') ||
    lower.startsWith('#') ||
    (lower.startsWith('/') && !lower.startsWith('//'))
  ) {
    return trimmed;
  }
  if (/^[A-Za-z0-9][A-Za-z0-9_-]*(?:\.md)?(?:#[A-Za-z0-9_-]+)?$/.test(trimmed)) {
    const [rawPage, rawHash] = trimmed.split('#');
    const pageStem = (rawPage ?? '').replace(/\.md$/i, '');
    const resolved = resolveChapterSlug(pageStem);
    if (CHAPTER_BY_SLUG[resolved]) {
      return rawHash ? `/docs/${resolved}#${slugifyAnchor(rawHash)}` : `/docs/${resolved}`;
    }
  }
  return null;
}

export function resolveSafeDocImageUrl(url: string): string | null {
  const trimmed = url.trim();
  // Strict offline allowlist: reject empty, traversal, backslashes, any URL scheme (:), or protocol-relative (//)
  if (
    trimmed === '' ||
    trimmed.includes('..') ||
    trimmed.includes('\\') ||
    trimmed.includes(':') ||
    trimmed.startsWith('//')
  ) {
    return null;
  }
  const lower = trimmed.toLowerCase();
  if (lower.startsWith('images/')) {
    return `/docs-images/${trimmed.slice('images/'.length)}`;
  }
  if (lower.startsWith('./images/')) {
    return `/docs-images/${trimmed.slice('./images/'.length)}`;
  }
  if (lower.startsWith('/docs-images/')) {
    return trimmed;
  }
  if (lower.startsWith('docs-images/')) {
    return `/${trimmed}`;
  }
  return null;
}

const DEFAULT_DOC_IMAGE_DIMENSIONS = { width: 1440, height: 900 } as const;

export function resolveDocImageDimensions(safeSrc: string): { width: number; height: number } {
  const rawDims = Reflect.get(wikiManifestMod, 'IMAGE_DIMENSIONS') as
    | Record<string, { width: number; height: number }>
    | undefined;
  if (!rawDims || typeof rawDims !== 'object') {
    return DEFAULT_DOC_IMAGE_DIMENSIONS;
  }
  const filename = safeSrc.split('/').pop() ?? '';
  const candidate = rawDims[filename] ?? rawDims[safeSrc];
  if (
    candidate &&
    typeof candidate.width === 'number' &&
    candidate.width > 0 &&
    typeof candidate.height === 'number' &&
    candidate.height > 0
  ) {
    return { width: candidate.width, height: candidate.height };
  }
  return DEFAULT_DOC_IMAGE_DIMENSIONS;
}

export function renderWithBrandNoWrap(text: string, keyPrefix: string): ReactNode[] {
  const brandPattern = /(👍\uFE0F?kanban)/gi;
  if (!brandPattern.test(text)) {
    return [text];
  }
  brandPattern.lastIndex = 0;
  const parts: ReactNode[] = [];
  let cursor = 0;
  let partIdx = 0;
  let match: RegExpExecArray | null;
  while ((match = brandPattern.exec(text)) !== null) {
    if (match.index > cursor) {
      parts.push(text.slice(cursor, match.index));
    }
    parts.push(
      <span key={`${keyPrefix}-brand-${String(partIdx++)}`} className="kb-brand-nowrap">
        {match[0]}
      </span>,
    );
    cursor = brandPattern.lastIndex;
  }
  if (cursor < text.length) {
    parts.push(text.slice(cursor));
  }
  return parts;
}

export function renderInlineMarkdown(
  text: string,
  keyPrefix: string,
  onNavigateSection?: (anchor: string) => void,
  onNavigateDoc?: (href: string) => void,
  imageCounter?: { count: number; eagerFirst?: boolean },
  depth = 0,
): ReactNode[] {
  const cleanText = stripEmptyNamedAnchorsLinear(text);
  if (depth > 4) {
    return renderWithBrandNoWrap(cleanText, `${keyPrefix}-leaf`);
  }
  const nodes: ReactNode[] = [];
  const pattern =
    /(!\[([^\]]*)\]\(((?:[^()]|\([^()]*\))*)\))|(`[^`]+`)|(\[((?:[^[\]]|\[[^[\]]*\])+)\]\(((?:[^()]|\([^()]*\))*)\))|(\*\*([^*]+)\*\*)|(\*([^*]+)\*)/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let tokenIdx = 0;

  while ((match = pattern.exec(cleanText)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(
        ...renderWithBrandNoWrap(
          cleanText.slice(lastIndex, match.index),
          `${keyPrefix}-txt-${String(tokenIdx)}`,
        ),
      );
    }

    const [
      ,
      imgMatch,
      imgAlt,
      imgSrc,
      codeSpan,
      linkMatch,
      linkText,
      linkUrl,
      ,
      boldText,
      ,
      italicText,
    ] = match;

    if (imgMatch !== undefined && imgSrc !== undefined) {
      const safeSrc = resolveSafeDocImageUrl(imgSrc);
      if (safeSrc) {
        const altLabel = (imgAlt ?? '').trim();
        const dims = resolveDocImageDimensions(safeSrc);
        const isFirstEagerImage =
          imageCounter?.eagerFirst === true && imageCounter.count === 0;
        if (imageCounter) {
          imageCounter.count += 1;
        }
        nodes.push(
          <img
            key={`${keyPrefix}-img-${String(tokenIdx)}`}
            src={safeSrc}
            alt={altLabel.length > 0 ? altLabel : 'Documentation image'}
            width={dims.width}
            height={dims.height}
            decoding="async"
            loading={isFirstEagerImage ? 'eager' : 'lazy'}
            className="kb-doc-image"
            data-testid="doc-inline-image"
          />,
        );
      } else {
        nodes.push(imgAlt ?? '');
      }
    } else if (codeSpan) {
      nodes.push(
        <code key={`${keyPrefix}-code-${String(tokenIdx)}`} className="kb-doc-inline-code">
          {codeSpan.slice(1, -1)}
        </code>,
      );
    } else if (linkMatch && linkText && linkUrl) {
      const renderedLinkText = renderInlineMarkdown(
        linkText,
        `${keyPrefix}-linktxt-${String(tokenIdx)}`,
        onNavigateSection,
        onNavigateDoc,
        imageCounter,
        depth + 1,
      );
      const safeHref = resolveSafeDocLinkHref(linkUrl);
      if (safeHref) {
        if (safeHref.startsWith('#') && onNavigateSection) {
          nodes.push(
            <a
              key={`${keyPrefix}-link-${String(tokenIdx)}`}
              href={safeHref}
              className="kb-doc-link"
              onClick={(e) => {
                e.preventDefault();
                onNavigateSection(safeHref.slice(1));
              }}
            >
              {renderedLinkText}
            </a>,
          );
        } else if (safeHref.startsWith('/docs') && onNavigateDoc) {
          nodes.push(
            <a
              key={`${keyPrefix}-link-${String(tokenIdx)}`}
              href={safeHref}
              className="kb-doc-link"
              onClick={(e) => {
                e.preventDefault();
                onNavigateDoc(safeHref);
              }}
            >
              {renderedLinkText}
            </a>,
          );
        } else {
          nodes.push(
            <a
              key={`${keyPrefix}-link-${String(tokenIdx)}`}
              href={safeHref}
              className="kb-doc-link"
              target={safeHref.startsWith('http') ? '_blank' : undefined}
              rel={safeHref.startsWith('http') ? 'noopener noreferrer' : undefined}
            >
              {renderedLinkText}
            </a>,
          );
        }
      } else {
        nodes.push(...renderedLinkText);
      }
    } else if (boldText !== undefined) {
      nodes.push(
        <strong key={`${keyPrefix}-b-${String(tokenIdx)}`}>
          {renderInlineMarkdown(
            boldText,
            `${keyPrefix}-btxt-${String(tokenIdx)}`,
            onNavigateSection,
            onNavigateDoc,
            imageCounter,
            depth + 1,
          )}
        </strong>,
      );
    } else if (italicText !== undefined) {
      nodes.push(
        <em key={`${keyPrefix}-i-${String(tokenIdx)}`}>
          {renderInlineMarkdown(
            italicText,
            `${keyPrefix}-itxt-${String(tokenIdx)}`,
            onNavigateSection,
            onNavigateDoc,
            imageCounter,
            depth + 1,
          )}
        </em>,
      );
    }

    tokenIdx += 1;
    lastIndex = pattern.lastIndex;
  }

  if (lastIndex < cleanText.length) {
    nodes.push(
      ...renderWithBrandNoWrap(
        cleanText.slice(lastIndex),
        `${keyPrefix}-tail`,
      ),
    );
  }

  return nodes;
}

function splitTableCells(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, '').replace(/(?<!\\)\|$/, '');
  const cells: string[] = [];
  let current = '';
  let inCode = false;
  let codeFenceLen = 0;

  for (let i = 0; i < trimmed.length; i += 1) {
    const ch = trimmed[i];
    if (ch === '\\' && trimmed[i + 1] === '|') {
      current += '|';
      i += 1;
      continue;
    }
    if (ch === '`') {
      let run = 1;
      while (trimmed[i + run] === '`') {
        run += 1;
      }
      if (!inCode) {
        inCode = true;
        codeFenceLen = run;
      } else if (run === codeFenceLen) {
        inCode = false;
        codeFenceLen = 0;
      }
      current += trimmed.slice(i, i + run);
      i += run - 1;
      continue;
    }
    if (ch === '|' && !inCode) {
      cells.push(current.trim());
      current = '';
      continue;
    }
    current += ch ?? '';
  }
  cells.push(current.trim());
  return cells;
}

function parseTableAlignments(separatorLine: string | undefined): ('left' | 'center' | 'right' | undefined)[] {
  if (!separatorLine) return [];
  return splitTableCells(separatorLine).map((cell) => {
    const t = cell.trim();
    const left = t.startsWith(':');
    const right = t.endsWith(':');
    if (left && right) return 'center';
    if (right) return 'right';
    if (left) return 'left';
    return undefined;
  });
}

type StatusTokenEntry =
  | {
      kind: 'emoji';
      description: string;
    }
  | {
      kind: 'fit';
      emoji: string;
      text: string;
      description: string;
    };

const STATUS_TOKEN_METADATA: Record<string, StatusTokenEntry> = {
  '✅': {
    kind: 'emoji',
    description:
      'Included: Built into the core product (free in FOSS/free tiers, or included in the entry commercial plan when no free tier exists).',
  },
  '⚠️': {
    kind: 'emoji',
    description:
      'Partial / Limited Scope: Basic, single-node, preview, or conditional subset is included with no commercial paywall; full enforcement, scale, or feature completeness is absent.',
  },
  '🔐': {
    kind: 'emoji',
    description:
      'Paywall-Capped: Included in the free or entry tier with user, quota, repo-visibility, or open-core limits; full scale or self-hosted/team governance is locked behind a paid tier.',
  },
  '🆓🔌': {
    kind: 'emoji',
    description:
      'Free Extension: Free via a separate official plugin, external MCP server package, or external CLI harness.',
  },
  '💰': {
    kind: 'emoji',
    description:
      'Paid Tier: Locked behind higher per-seat subscription tiers (Pro, Business, Premium, or Enterprise).',
  },
  '💸': {
    kind: 'emoji',
    description:
      'Extra Cost: Separate paid product, paid Marketplace add-on, or metered credit/runner billing.',
  },
  '❌': {
    kind: 'emoji',
    description: 'None: Unsupported.',
  },
  '🔗 Companion': {
    kind: 'fit',
    emoji: '🔗',
    text: 'Companion',
    description:
      'Companion: Keep 👍kanban as your hardened engineering and agentic hub, and bridge the specialized workload via links, safe SVG/PNG exports, REST, webhooks, or /mcp/agent.',
  },
  '🧭 Dedicated': {
    kind: 'fit',
    emoji: '🧭',
    text: 'Dedicated',
    description:
      'Dedicated: Use a purpose-built platform as your primary system of record when this domain governs your daily workflow or regulatory boundary.',
  },
};

function DocsTableWrap({
  isMatrix,
  legendNode,
  isWideTable,
  tableAriaLabel,
  tableNode,
}: {
  isMatrix: boolean;
  legendNode: ReactNode;
  isWideTable: boolean;
  tableAriaLabel: string;
  tableNode: ReactNode;
}): JSX.Element {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [isScrollable, setIsScrollable] = useState(false);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return undefined;
    const measure = () => {
      setIsScrollable(el.scrollWidth > el.clientWidth + 1);
    };
    measure();
    if (typeof ResizeObserver === 'function') {
      const ro = new ResizeObserver(measure);
      ro.observe(el);
      const tableEl = el.firstElementChild;
      if (tableEl) ro.observe(tableEl);
      return () => {
        ro.disconnect();
      };
    }
    return undefined;
  }, []);

  const wrapClass = isMatrix
    ? 'kb-doc-table-wrap kb-doc-table-wrap--matrix'
    : 'kb-doc-table-wrap kb-doc-table-wrap--prose';

  return (
    <div className={wrapClass} data-scrollable={isScrollable ? 'true' : 'false'}>
      {legendNode}
      {isWideTable && (
        <p className="kb-doc-table-scroll-cue" aria-hidden="true">
          Scroll table horizontally &rarr;
        </p>
      )}
      <div
        ref={containerRef}
        className="kb-doc-table-container"
        role="region"
        aria-label={tableAriaLabel}
        tabIndex={0}
      >
        {tableNode}
      </div>
    </div>
  );
}

function parseMarkdownTable(
  lines: string[],
  keyPrefix: string,
  onNavigateSection?: (anchor: string) => void,
  onNavigateDoc?: (href: string) => void,
  imageCounter?: { count: number; eagerFirst?: boolean },
): JSX.Element | null {
  if (lines.length < 2) return null;
  /* v8 ignore next */
  const headerLine = lines[0];
  if (!headerLine) return null;
  const alignments = parseTableAlignments(lines[1]);
  const bodyLines = lines.slice(2); // skip separator line | :--- | :--- |

  const headers = splitTableCells(headerLine);
  const headerSummary = headers
    .map((h) => h.replace(/[`*_~[\]()]/g, '').trim())
    .filter(Boolean)
    .slice(0, 3)
    .join(', ');
  const tableAriaLabel = headerSummary ? `Table: ${headerSummary}` : 'Documentation table';

  const usedStatusTokens = new Map<string, StatusTokenEntry>();
  const parsedRows = bodyLines.map((b) => {
    const cells = splitTableCells(b);
    cells.forEach((cell) => {
      const trimmedCell = cell.trim();
      if (Object.hasOwn(STATUS_TOKEN_METADATA, trimmedCell)) {
        const meta = STATUS_TOKEN_METADATA[trimmedCell];
        if (meta && !usedStatusTokens.has(trimmedCell)) {
          usedStatusTokens.set(trimmedCell, meta);
        }
      }
    });
    return cells;
  });

  const hasLegend = usedStatusTokens.size > 0;
  const isWideTable = headers.length >= 4;
  const isMatrix = hasLegend && headers.length >= 6;
  const legendNode = hasLegend ? (
    <details className="kb-doc-status-legend" data-testid={`${keyPrefix}-status-legend`}>
      <summary className="kb-doc-status-legend__summary">
        Status symbol legend ({String(usedStatusTokens.size)} symbols)
      </summary>
      <dl className="kb-doc-status-legend__list">
        {Array.from(usedStatusTokens.entries()).map(([tokenKey, meta]) => (
          <div key={tokenKey} className="kb-doc-status-legend__item">
            <dt className="kb-doc-status-legend__term">
              <span role="img" aria-label={meta.kind === 'emoji' ? tokenKey : meta.emoji}>
                {meta.kind === 'emoji' ? tokenKey : `${meta.emoji} ${meta.text}`}
              </span>
            </dt>
            <dd className="kb-doc-status-legend__desc">
              {renderWithBrandNoWrap(meta.description, `${keyPrefix}-leg-${tokenKey}`)}
            </dd>
          </div>
        ))}
      </dl>
    </details>
  ) : null;

  return (
    <DocsTableWrap
      key={keyPrefix}
      isMatrix={isMatrix}
      legendNode={legendNode}
      isWideTable={isWideTable}
      tableAriaLabel={tableAriaLabel}
      tableNode={
        <table className="kb-doc-table">
          <thead>
            <tr className="kb-doc-tr">
              {headers.map((h, i) => (
                <th
                  key={`th-${String(i)}`}
                  scope="col"
                  className="kb-doc-th"
                  data-align={alignments[i]}
                >
                  {renderInlineMarkdown(
                    h,
                    `${keyPrefix}-th-${String(i)}`,
                    onNavigateSection,
                    onNavigateDoc,
                    imageCounter,
                  )}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {parsedRows.map((cells, rowIdx) => (
              <tr key={`tr-${String(rowIdx)}`} className="kb-doc-tr">
                {cells.map((cell, colIdx) => {
                  const trimmedCell = cell.trim();
                  const statusMeta = Object.hasOwn(STATUS_TOKEN_METADATA, trimmedCell)
                    ? STATUS_TOKEN_METADATA[trimmedCell]
                    : undefined;
                  const isEmojiStatus = statusMeta?.kind === 'emoji';
                  return (
                    <td
                      key={`td-${String(rowIdx)}-${String(colIdx)}`}
                      className={isEmojiStatus ? 'kb-doc-td kb-doc-td--status' : 'kb-doc-td'}
                      data-align={alignments[colIdx]}
                    >
                      {statusMeta ? (
                        statusMeta.kind === 'emoji' ? (
                          <span
                            className="kb-doc-status-token"
                            role="img"
                            aria-label={statusMeta.description}
                            title={statusMeta.description}
                            data-tooltip={statusMeta.description}
                          >
                            {trimmedCell}
                          </span>
                        ) : (
                          <span
                            className="kb-doc-status-token kb-doc-status-token--fit"
                            title={statusMeta.description}
                            data-tooltip={statusMeta.description}
                          >
                            <span role="img" aria-label={statusMeta.emoji}>
                              {statusMeta.emoji}
                            </span>{' '}
                            {statusMeta.text}
                          </span>
                        )
                      ) : (
                        renderInlineMarkdown(
                          cell,
                          `${keyPrefix}-td-${String(rowIdx)}-${String(colIdx)}`,
                          onNavigateSection,
                          onNavigateDoc,
                          imageCounter,
                        )
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      }
    />
  );
}

export function DocMarkdownViewer({
  content,
  className = 'kb-doc-viewer',
  testId = 'kb-doc-viewer',
  activeAnchor,
  eagerFirstImage = false,
  onNavigateSection,
  onNavigateDoc,
}: DocMarkdownViewerProps): JSX.Element {
  const blocks: ReactNode[] = [];
  const normalized = stripEmptyNamedAnchorsLinear(
    stripHtmlCommentsLinear(content.replace(/\r\n/g, '\n')),
  );
  const lines = normalized.split('\n');
  const seenHeadingSlugs = new Map<string, number>();
  const normalizedActiveAnchor = activeAnchor ? slugifyAnchor(activeAnchor) : null;

  let inCodeBlock = false;
  let fenceChar: '`' | '~' | null = null;
  let fenceLen = 0;
  let codeLang = '';
  let codeLines: string[] = [];
  let inDetails = false;
  let detailsSummary = 'Details';
  let detailsLines: string[] = [];
  let inTable = false;
  let tableLines: string[] = [];
  let blockquoteLines: string[] = [];
  let listLines: string[] = [];
  let isNumberedList = false;
  let textLines: string[] = [];
  let blockIdx = 0;
  const imageCounter = {
    count: testId === 'kb-doc-details-body' ? 1 : 0,
    eagerFirst: eagerFirstImage && testId !== 'kb-doc-details-body',
  };

  const flushTextLines = (): void => {
    if (textLines.length === 0) return;
    const text = textLines.join('\n').trim();
    textLines = [];
    if (!text) return;

    const paragraphs = text.split(/\n\s*\n/).filter((p) => p.trim() !== '');
    paragraphs.forEach((p, pIdx) => {
      blocks.push(
        <p key={`p-${String(blockIdx++)}-${String(pIdx)}`} className="kb-doc-p">
          {renderInlineMarkdown(
            p.trim(),
            `p-${String(blockIdx)}-${String(pIdx)}`,
            onNavigateSection,
            onNavigateDoc,
            imageCounter,
          )}
        </p>,
      );
    });
  };

  const flushTable = (): void => {
    if (tableLines.length === 0) return;
    const tableEl = parseMarkdownTable(
      tableLines,
      `tbl-${String(blockIdx++)}`,
      onNavigateSection,
      onNavigateDoc,
      imageCounter,
    );
    if (tableEl) {
      blocks.push(tableEl);
    }
    tableLines = [];
    inTable = false;
  };

  const flushBlockquote = (): void => {
    if (blockquoteLines.length === 0) return;
    const rawLines = [...blockquoteLines];
    blockquoteLines = [];

    const firstNonEmptyIdx = rawLines.findIndex((l) => l.trim().length > 0);
    const firstLine = firstNonEmptyIdx >= 0 ? (rawLines[firstNonEmptyIdx] ?? '') : '';
    const alertMatch = parseGfmAlertMarker(firstLine);

    const buildParagraphs = (linesToRender: string[], keySeed: string): ReactNode[] => {
      const paragraphs: string[] = [];
      let current: string[] = [];
      for (const l of linesToRender) {
        if (l.trim() === '') {
          if (current.length > 0) {
            paragraphs.push(current.join(' ').trim());
            current = [];
          }
        } else {
          current.push(l.trim());
        }
      }
      if (current.length > 0) {
        paragraphs.push(current.join(' ').trim());
      }
      return paragraphs.map((p, idx) => (
        <p key={`${keySeed}-p-${String(idx)}`}>
          {renderInlineMarkdown(
            p,
            `${keySeed}-p-${String(idx)}`,
            onNavigateSection,
            onNavigateDoc,
            imageCounter,
          )}
        </p>
      ));
    };

    if (alertMatch && firstNonEmptyIdx >= 0) {
      const bodyLines = [...rawLines.slice(firstNonEmptyIdx + 1)];
      if (alertMatch.rest) {
        bodyLines.unshift(alertMatch.rest);
      }
      const keySeed = `callout-${String(blockIdx++)}`;
      blocks.push(
        <Callout
          key={keySeed}
          variant={alertMatch.spec.variant}
          title={alertMatch.spec.title}
          className="kb-doc-callout"
        >
          {buildParagraphs(bodyLines, keySeed)}
        </Callout>,
      );
      return;
    }

    const keySeed = `bq-${String(blockIdx++)}`;
    blocks.push(
      <blockquote key={keySeed} className="kb-doc-blockquote">
        {buildParagraphs(rawLines, keySeed)}
      </blockquote>,
    );
  };

  const flushList = (): void => {
    if (listLines.length === 0) return;
    const currentLines = [...listLines];
    const numbered = isNumberedList;
    listLines = [];
    isNumberedList = false;

    interface ListEntry {
      indent: number;
      ordered: boolean;
      text: string;
      children: ListEntry[];
    }

    const parsed: ListEntry[] = currentLines.map((raw) => {
      const indent = raw.length - raw.trimStart().length;
      const t = raw.trim();
      const ordered = /^\d+\.\s/.test(t);
      const text = ordered ? t.replace(/^\d+\.\s*/, '') : t.replace(/^[-*]\s*/, '');
      return { indent, ordered, text, children: [] };
    });

    const roots: ListEntry[] = [];
    const stack: ListEntry[] = [];
    for (const entry of parsed) {
      let top = stack[stack.length - 1];
      while (top && top.indent >= entry.indent) {
        stack.pop();
        top = stack[stack.length - 1];
      }
      const parent = stack[stack.length - 1];
      if (parent) {
        parent.children.push(entry);
      } else {
        roots.push(entry);
      }
      stack.push(entry);
    }

    const renderListTree = (entries: ListEntry[], ordered: boolean, prefix: string): JSX.Element => {
      const Tag = ordered ? 'ol' : 'ul';
      const cls = ordered ? 'kb-doc-ol' : 'kb-doc-ul';
      return (
        <Tag key={prefix} className={cls}>
          {entries.map((entry, idx) => (
            <li key={`${prefix}-li-${String(idx)}`} className="kb-doc-li">
              {renderInlineMarkdown(
                entry.text,
                `${prefix}-${String(idx)}`,
                onNavigateSection,
                onNavigateDoc,
                imageCounter,
              )}
              {entry.children[0] &&
                renderListTree(
                  entry.children,
                  entry.children[0].ordered,
                  `${prefix}-${String(idx)}-sub`,
                )}
            </li>
          ))}
        </Tag>
      );
    };

    blocks.push(renderListTree(roots, numbered, `${numbered ? 'ol' : 'ul'}-${String(blockIdx++)}`));
  };

  const flushAll = (): void => {
    flushTable();
    flushBlockquote();
    flushList();
    flushTextLines();
  };

  for (const line of lines) {
    const trimmed = line.trim();

    if (inDetails) {
      if (/^<\/details>$/i.test(trimmed)) {
        const innerContent = detailsLines.join('\n').trim();
        const summaryLabel = detailsSummary;
        inDetails = false;
        detailsSummary = 'Details';
        detailsLines = [];
        blocks.push(
          <details key={`details-${String(blockIdx++)}`} className="kb-doc-details">
            <summary className="kb-doc-summary">
              {renderInlineMarkdown(
                summaryLabel,
                `details-sum-${String(blockIdx)}`,
                onNavigateSection,
                onNavigateDoc,
              )}
            </summary>
            {innerContent && (
              <DocMarkdownViewer
                content={innerContent}
                className="kb-doc-details-body"
                testId="kb-doc-details-body"
                activeAnchor={activeAnchor}
                onNavigateSection={onNavigateSection}
                onNavigateDoc={onNavigateDoc}
              />
            )}
          </details>,
        );
        continue;
      }
      const sumMatch = /^<summary>(.*?)<\/summary>$/i.exec(trimmed);
      if (sumMatch?.[1] !== undefined) {
        const text = sumMatch[1].trim();
        detailsSummary = text.length > 0 ? text : 'Details';
        continue;
      }
      detailsLines.push(line);
      continue;
    }

    const openDetailsMatch = /^<details>(?:\s*<summary>(.*?)<\/summary>)?$/i.exec(trimmed);
    if (!inCodeBlock && openDetailsMatch) {
      flushAll();
      inDetails = true;
      const inlineSummary = (openDetailsMatch[1] ?? '').trim();
      detailsSummary = inlineSummary.length > 0 ? inlineSummary : 'Details';
      detailsLines = [];
      continue;
    }

    // Code block toggle (CommonMark-compliant backtick/tilde fence length tracking)
    if (inCodeBlock) {
      const closeMatch = /^(`{3,}|~{3,})\s*$/.exec(trimmed);
      if (
        closeMatch?.[1] &&
        fenceChar !== null &&
        closeMatch[1].startsWith(fenceChar) &&
        closeMatch[1].length >= fenceLen
      ) {
        if (codeLang === 'mermaid') {
          blocks.push(
            <MermaidBlockView
              key={`mermaid-${String(blockIdx++)}`}
              source={codeLines.join('\n')}
              readOnly={true}
            />,
          );
        } else {
          blocks.push(
            <div key={`code-scroll-${String(blockIdx++)}`} className="kb-docs-code-scroll-container">
              <pre key={`code-${String(blockIdx)}`} className="kb-doc-code-block">
                <code className={`kb-doc-code ${codeLang ? `language-${codeLang}` : ''}`}>
                  {codeLines.join('\n')}
                </code>
              </pre>
            </div>,
          );
        }
        inCodeBlock = false;
        fenceChar = null;
        fenceLen = 0;
        codeLang = '';
        codeLines = [];
        continue;
      }
      codeLines.push(line);
      continue;
    }

    const openFenceMatch = /^(`{3,}|~{3,})(.*)$/.exec(trimmed);
    if (openFenceMatch?.[1]) {
      const marker = openFenceMatch[1];
      const info = (openFenceMatch[2] ?? '').trim();
      const isValidBacktickFence = !marker.startsWith('`') || !info.includes('`');
      if (isValidBacktickFence) {
        flushAll();
        inCodeBlock = true;
        fenceChar = marker.startsWith('~') ? '~' : '`';
        fenceLen = marker.length;
        codeLang = info.toLowerCase();
        codeLines = [];
        continue;
      }
    }

    // Markdown Table line
    if (trimmed.startsWith('|') && trimmed.endsWith('|')) {
      flushBlockquote();
      flushList();
      flushTextLines();
      inTable = true;
      tableLines.push(line);
      continue;
    } else if (inTable) {
      flushTable();
    }

    // Blockquote
    if (trimmed.startsWith('>')) {
      flushList();
      flushTextLines();
      blockquoteLines.push(trimmed.replace(/^>\s*/, ''));
      continue;
    } else if (blockquoteLines.length > 0) {
      flushBlockquote();
    }

    // Horizontal Rule
    if (trimmed === '---' || trimmed === '***' || trimmed === '___') {
      flushAll();
      blocks.push(<hr key={`hr-${String(blockIdx++)}`} className="kb-doc-hr" />);
      continue;
    }

    // Standalone Image Line
    const standaloneImgMatch = /^!\[([^\]]*)\]\(((?:[^()]|\([^()]*\))*)\)$/.exec(trimmed);
    if (standaloneImgMatch?.[1] !== undefined && standaloneImgMatch[2] !== undefined) {
      flushAll();
      const altText = standaloneImgMatch[1].trim();
      const safeSrc = resolveSafeDocImageUrl(standaloneImgMatch[2]);
      if (safeSrc) {
        const dims = resolveDocImageDimensions(safeSrc);
        const isFirstEagerImage =
          imageCounter.eagerFirst && imageCounter.count === 0;
        imageCounter.count += 1;
        blocks.push(
          <figure key={`fig-${String(blockIdx++)}`} className="kb-doc-figure">
            <img
              src={safeSrc}
              alt={altText || 'Documentation media'}
              width={dims.width}
              height={dims.height}
              decoding="async"
              loading={isFirstEagerImage ? 'eager' : 'lazy'}
              className="kb-doc-image"
              data-testid="doc-image"
            />
            {altText && (
              <figcaption className="kb-doc-figcaption">{altText}</figcaption>
            )}
          </figure>,
        );
      }
      continue;
    }

    // Headings H1 through H6 with deterministic slug deduplication and target highlight
    const headingMatch = /^(#{1,6})\s+(.+)$/.exec(trimmed);
    if (headingMatch?.[1] !== undefined && headingMatch[2] !== undefined) {
      flushAll();
      const level = headingMatch[1].length as 1 | 2 | 3 | 4 | 5 | 6;
      const rawTitle = stripEmptyNamedAnchorsLinear(headingMatch[2])
        .replace(/\s*\(`#[^`]+`\)$/, '')
        .trim();
      const headingId = allocateHeadingSlug(seenHeadingSlugs, rawTitle);
      const isHighlighted =
        normalizedActiveAnchor !== null && normalizedActiveAnchor === headingId;
      const headingClassName = `kb-doc-h${String(level)}${
        isHighlighted ? ' kb-doc-heading--highlighted' : ''
      }`;
      const HeadingTag = `h${String(level)}` as 'h1' | 'h2' | 'h3' | 'h4' | 'h5' | 'h6';
      const keyPrefix = `h${String(level)}-${String(blockIdx++)}`;
      const anchorControl =
        level === 2 || level === 3 ? (
          <a
            href={`#${headingId}`}
            className="kb-doc-anchor-link"
            aria-label={`Link to ${rawTitle.replace(/`/g, '')}`}
            onClick={(e) => {
              if (onNavigateSection) {
                e.preventDefault();
                onNavigateSection(headingId);
              }
            }}
          >
            #
          </a>
        ) : null;

      blocks.push(
        <HeadingTag
          key={keyPrefix}
          id={headingId}
          className={headingClassName}
          data-anchor-active={isHighlighted ? 'true' : undefined}
        >
          {anchorControl ? (
            <>
              <span className="kb-doc-heading-text">
                {renderInlineMarkdown(rawTitle, keyPrefix, onNavigateSection, onNavigateDoc)}
              </span>
              {anchorControl}
            </>
          ) : (
            renderInlineMarkdown(rawTitle, keyPrefix, onNavigateSection, onNavigateDoc)
          )}
        </HeadingTag>,
      );
      continue;
    }

    // Lists
    const isBulletItem = trimmed.startsWith('- ') || trimmed.startsWith('* ');
    const isNumberItem = /^\d+\.\s/.test(trimmed);

    if (isBulletItem || isNumberItem) {
      flushTextLines();
      if (listLines.length === 0) {
        isNumberedList = isNumberItem;
      }
      listLines.push(line);
      continue;
    } else if (listLines.length > 0) {
      flushList();
    }

    // Blank line flushes paragraphs
    if (!trimmed) {
      flushTextLines();
      continue;
    }

    textLines.push(line);
  }

  flushAll();

  return (
    <div className={className} data-testid={testId}>
      {blocks}
    </div>
  );
}
