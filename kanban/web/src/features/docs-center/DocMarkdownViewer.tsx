// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { type JSX, type ReactNode } from 'react';
import { MermaidBlockView } from '../../editor/mermaid/MermaidBlockView';
import { Callout } from '../../components/ui/Callout';
import { parseGfmAlertMarker } from '../../components/ui/gfmAlerts';
import {
  CHAPTER_BY_SLUG,
  resolveChapterSlug,
  slugifyAnchor,
} from './docsService';
import './DocMarkdownViewer.css';

export interface DocMarkdownViewerProps {
  content: string;
  className?: string | undefined;
  testId?: string | undefined;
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
  if (trimmed.includes('..') || trimmed.includes('\\')) {
    return null;
  }
  const lower = trimmed.toLowerCase();
  // 0 external URLs allowed!
  if (
    lower.startsWith('http://') ||
    lower.startsWith('https://') ||
    lower.startsWith('//') ||
    lower.startsWith('data:') ||
    lower.startsWith('javascript:')
  ) {
    return null;
  }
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

export function renderInlineMarkdown(
  text: string,
  keyPrefix: string,
  onNavigateSection?: (anchor: string) => void,
  onNavigateDoc?: (href: string) => void,
): ReactNode[] {
  const cleanText = text.replace(/<a\s+(?:id|name)=["'][^"']*["']\s*>\s*<\/a>/gi, '');
  const nodes: ReactNode[] = [];
  const pattern =
    /(!\[([^\]]*)\]\(((?:[^()]|\([^()]*\))*)\))|(`[^`]+`)|(\[((?:[^[\]]|\[[^[\]]*\])+)\]\(((?:[^()]|\([^()]*\))*)\))|(\*\*([^*]+)\*\*)|(\*([^*]+)\*)/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let tokenIdx = 0;

  while ((match = pattern.exec(cleanText)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(cleanText.slice(lastIndex, match.index));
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
        nodes.push(
          <img
            key={`${keyPrefix}-img-${String(tokenIdx)}`}
            src={safeSrc}
            alt={altLabel.length > 0 ? altLabel : 'Documentation image'}
            className="kb-doc-image"
            loading="lazy"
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
              {linkText}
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
              {linkText}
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
              {linkText}
            </a>,
          );
        }
      } else {
        nodes.push(linkText);
      }
    } else if (boldText !== undefined) {
      nodes.push(<strong key={`${keyPrefix}-b-${String(tokenIdx)}`}>{boldText}</strong>);
    } else if (italicText !== undefined) {
      nodes.push(<em key={`${keyPrefix}-i-${String(tokenIdx)}`}>{italicText}</em>);
    }

    tokenIdx += 1;
    lastIndex = pattern.lastIndex;
  }

  if (lastIndex < cleanText.length) {
    nodes.push(cleanText.slice(lastIndex));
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

function parseMarkdownTable(
  lines: string[],
  keyPrefix: string,
  onNavigateSection?: (anchor: string) => void,
  onNavigateDoc?: (href: string) => void,
): JSX.Element | null {
  if (lines.length < 2) return null;
  /* v8 ignore next */
  const headerLine = lines[0];
  if (!headerLine) return null;
  const alignments = parseTableAlignments(lines[1]);
  const bodyLines = lines.slice(2); // skip separator line | :--- | :--- |

  const headers = splitTableCells(headerLine);

  return (
    <div key={keyPrefix} className="kb-doc-table-container">
      <table className="kb-doc-table">
        <thead>
          <tr className="kb-doc-tr">
            {headers.map((h, i) => (
              <th key={`th-${String(i)}`} className="kb-doc-th" data-align={alignments[i]}>
                {renderInlineMarkdown(
                  h,
                  `${keyPrefix}-th-${String(i)}`,
                  onNavigateSection,
                  onNavigateDoc,
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {bodyLines.map((b, rowIdx) => {
            const cells = splitTableCells(b);
            return (
              <tr key={`tr-${String(rowIdx)}`} className="kb-doc-tr">
                {cells.map((cell, colIdx) => (
                  <td
                    key={`td-${String(rowIdx)}-${String(colIdx)}`}
                    className="kb-doc-td"
                    data-align={alignments[colIdx]}
                  >
                    {renderInlineMarkdown(
                      cell,
                      `${keyPrefix}-td-${String(rowIdx)}-${String(colIdx)}`,
                      onNavigateSection,
                      onNavigateDoc,
                    )}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function DocMarkdownViewer({
  content,
  className = 'kb-doc-viewer',
  testId = 'kb-doc-viewer',
  onNavigateSection,
  onNavigateDoc,
}: DocMarkdownViewerProps): JSX.Element {
  const blocks: ReactNode[] = [];
  const normalized = content
    .replace(/\r\n/g, '\n')
    .replace(/<a\s+(?:id|name)=["'][^"']*["']\s*>\s*<\/a>/gi, '')
    .replace(/<!--[\s\S]*?-->/g, '');
  const lines = normalized.split('\n');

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
          {renderInlineMarkdown(p, `${keySeed}-p-${String(idx)}`, onNavigateSection, onNavigateDoc)}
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
      const indentMatch = /^(\s*)/.exec(raw);
      const indent = indentMatch?.[1]?.length ?? 0;
      const t = raw.trim();
      const ordered = /^\d+\.\s/.test(t);
      const text = ordered ? t.replace(/^\d+\.\s*/, '') : t.replace(/^[-*]\s*/, '');
      return { indent, ordered, text, children: [] };
    });

    const roots: ListEntry[] = [];
    const stack: ListEntry[] = [];
    for (const entry of parsed) {
      while (stack.length > 0 && (stack[stack.length - 1]?.indent ?? 0) >= entry.indent) {
        stack.pop();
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
              )}
              {entry.children.length > 0 &&
                renderListTree(
                  entry.children,
                  entry.children[0]?.ordered ?? false,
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
        blocks.push(
          <figure key={`fig-${String(blockIdx++)}`} className="kb-doc-figure">
            <img
              src={safeSrc}
              alt={altText || 'Documentation media'}
              className="kb-doc-image"
              loading="lazy"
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

    // Headings H1, H2, H3, H4
    const h1Match = /^#\s+(.+)$/.exec(trimmed);
    if (h1Match?.[1] !== undefined) {
      flushAll();
      const rawTitle = h1Match[1]
        .replace(/<a\s+(?:id|name)=["'][^"']*["']\s*>\s*<\/a>/gi, '')
        .replace(/\s*\(`#[^`]+`\)$/, '')
        .trim();
      const headingId = slugifyAnchor(rawTitle);
      blocks.push(
        <h1 key={`h1-${String(blockIdx++)}`} id={headingId} className="kb-doc-h1">
          {renderInlineMarkdown(rawTitle, `h1-${String(blockIdx)}`, onNavigateSection, onNavigateDoc)}
        </h1>,
      );
      continue;
    }

    const h2Match = /^##\s+(.+)$/.exec(trimmed);
    if (h2Match?.[1] !== undefined) {
      flushAll();
      const rawTitle = h2Match[1]
        .replace(/<a\s+(?:id|name)=["'][^"']*["']\s*>\s*<\/a>/gi, '')
        .replace(/\s*\(`#[^`]+`\)$/, '')
        .trim();
      const headingId = slugifyAnchor(rawTitle);
      blocks.push(
        <h2 key={`h2-${String(blockIdx++)}`} id={headingId} className="kb-doc-h2">
          {renderInlineMarkdown(rawTitle, `h2-${String(blockIdx)}`, onNavigateSection, onNavigateDoc)}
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
        </h2>,
      );
      continue;
    }

    const h3Match = /^###\s+(.+)$/.exec(trimmed);
    if (h3Match?.[1] !== undefined) {
      flushAll();
      const rawTitle = h3Match[1]
        .replace(/<a\s+(?:id|name)=["'][^"']*["']\s*>\s*<\/a>/gi, '')
        .replace(/\s*\(`#[^`]+`\)$/, '')
        .trim();
      const headingId = slugifyAnchor(rawTitle);
      blocks.push(
        <h3 key={`h3-${String(blockIdx++)}`} id={headingId} className="kb-doc-h3">
          {renderInlineMarkdown(rawTitle, `h3-${String(blockIdx)}`, onNavigateSection, onNavigateDoc)}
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
        </h3>,
      );
      continue;
    }

    const h4Match = /^####\s+(.+)$/.exec(trimmed);
    if (h4Match?.[1] !== undefined) {
      flushAll();
      const rawTitle = h4Match[1]
        .replace(/<a\s+(?:id|name)=["'][^"']*["']\s*>\s*<\/a>/gi, '')
        .replace(/\s*\(`#[^`]+`\)$/, '')
        .trim();
      const headingId = slugifyAnchor(rawTitle);
      blocks.push(
        <h4 key={`h4-${String(blockIdx++)}`} id={headingId} className="kb-doc-h4">
          {renderInlineMarkdown(rawTitle, `h4-${String(blockIdx)}`, onNavigateSection, onNavigateDoc)}
        </h4>,
      );
      continue;
    }

    const h5Match = /^#####\s+(.+)$/.exec(trimmed);
    if (h5Match?.[1] !== undefined) {
      flushAll();
      const rawTitle = h5Match[1]
        .replace(/<a\s+(?:id|name)=["'][^"']*["']\s*>\s*<\/a>/gi, '')
        .replace(/\s*\(`#[^`]+`\)$/, '')
        .trim();
      const headingId = slugifyAnchor(rawTitle);
      blocks.push(
        <h5 key={`h5-${String(blockIdx++)}`} id={headingId} className="kb-doc-h5">
          {renderInlineMarkdown(rawTitle, `h5-${String(blockIdx)}`, onNavigateSection, onNavigateDoc)}
        </h5>,
      );
      continue;
    }

    const h6Match = /^######\s+(.+)$/.exec(trimmed);
    if (h6Match?.[1] !== undefined) {
      flushAll();
      const rawTitle = h6Match[1]
        .replace(/<a\s+(?:id|name)=["'][^"']*["']\s*>\s*<\/a>/gi, '')
        .replace(/\s*\(`#[^`]+`\)$/, '')
        .trim();
      const headingId = slugifyAnchor(rawTitle);
      blocks.push(
        <h6 key={`h6-${String(blockIdx++)}`} id={headingId} className="kb-doc-h6">
          {renderInlineMarkdown(rawTitle, `h6-${String(blockIdx)}`, onNavigateSection, onNavigateDoc)}
        </h6>,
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
