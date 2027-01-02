# Primary Source Excerpts - KAN-942 (r3)

Generated programmatically from current repository files with exact line ranges.

## kanban/web/src/app/documentTitle.ts (L1-L187)
- Single-owner document.title precedence stack and brand deduplication

```ts
// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { useEffect, useRef } from 'react';

export const BRAND_TITLE = '👍kanban';
const BRAND_BARE_LOWER = 'kanban';
const TRAILING_BRAND_RE = /\s+-\s+(?:\u{1F44D}\u{FE0F}?\s*)?kanban$/iu;

export type DocumentTitlePriority = 'shell' | 'page';

export interface UseDocumentTitleOptions {
  /**
   * Precedence level for concurrent title writers:
   * - 'page' (default): route/view-specific titles that always outrank shell fallbacks.
   * - 'shell': ambient layout titles (for example AppShell) used only when no page title is active.
   */
  priority?: DocumentTitlePriority | undefined;
  /**
   * Set false to skip registering this hook in the active title stack.
   */
  enabled?: boolean | undefined;
}

interface TitleEntry {
  id: number;
  title: string;
  priority: DocumentTitlePriority;
  seq: number;
}

const PRIORITY_RANK: Record<DocumentTitlePriority, number> = {
  shell: 0,
  page: 1,
};

let nextEntryId = 1;
let nextSeq = 1;
let baseTitleSnapshot: string | null = null;
const activeEntries = new Map<number, TitleEntry>();

function resolveWinningTitle(): string | null {
  let winner: TitleEntry | null = null;
  for (const entry of activeEntries.values()) {
    if (
      winner === null ||
      PRIORITY_RANK[entry.priority] > PRIORITY_RANK[winner.priority] ||
      (PRIORITY_RANK[entry.priority] === PRIORITY_RANK[winner.priority] &&
        entry.seq > winner.seq)
    ) {
      winner = entry;
    }
  }
  return winner ? winner.title : null;
}

function applyTopTitle(doc: Document): void {
  const winningTitle = resolveWinningTitle();
  if (winningTitle !== null) {
    doc.title = winningTitle;
    return;
  }
  if (baseTitleSnapshot !== null) {
    doc.title = baseTitleSnapshot;
    baseTitleSnapshot = null;
  } else {
    doc.title = BRAND_TITLE;
  }
}

/**
 * Strips leading thumbs-up emoji (👍 / U+1F44D with optional variation selector)
 * and direct surrounding whitespace from a string.
 */
export function stripLeadingThumb(text: string): string {
  if (!text) {
    return '';
  }
  return text.replace(/^(?:\s|\u{1F44D}\u{FE0F}?)+/u, '').trim();
}

function stripTrailingBrandSuffixes(text: string): string {
  let current = text.trim();
  while (TRAILING_BRAND_RE.test(current)) {
    current = current.replace(TRAILING_BRAND_RE, '').trim();
  }
  return current;
}

function isBrandOnlySegment(text: string): boolean {
  return stripLeadingThumb(text).toLowerCase() === BRAND_BARE_LOWER;
}

/**
 * Formats document title from parts, ensuring no leading thumbs on prefix segments,
 * stripping repeated trailing brand suffixes and brand-only segments, and appending
 * BRAND_TITLE ('👍kanban') once at the end.
 */
export function formatDocumentTitle(parts: readonly (string | null | undefined)[]): string {
  const cleanedParts: string[] = [];
  for (const part of parts) {
    if (part === null || part === undefined) continue;
    const withoutLeadingThumb = stripLeadingThumb(part);
    const withoutTrailingBrand = stripTrailingBrandSuffixes(withoutLeadingThumb);
    if (withoutTrailingBrand.length === 0 || isBrandOnlySegment(withoutTrailingBrand)) {
      continue;
    }
    cleanedParts.push(withoutTrailingBrand);
  }

  if (cleanedParts.length === 0) {
    return BRAND_TITLE;
  }

  cleanedParts.push(BRAND_TITLE);
  return cleanedParts.join(' - ');
}

/**
 * Normalizes a full document title string by stripping repeated trailing brand suffixes
 * and redundant brand-only segments, then formatting through formatDocumentTitle.
 */
export function normalizeFullDocumentTitle(rawTitle: string): string {
  const stripped = stripTrailingBrandSuffixes(stripLeadingThumb(rawTitle));
  if (!stripped || isBrandOnlySegment(stripped)) {
    return BRAND_TITLE;
  }

  const segments = stripped.split(/\s+-\s+/);
  return formatDocumentTitle(segments);
}

/**
 * Synchronizes document.title using a deterministic single-owner precedence stack.
 * Entries with priority 'page' (default) strictly outrank 'shell' entries regardless
 * of React child-before-parent useEffect flush order. Ties break by latest registration.
 * Unmounting the highest-ranked entry reveals the next active entry, or restores the
 * title captured before the stack became non-empty.
 */
export function useDocumentTitle(
  title: string | null | undefined,
  options?: UseDocumentTitleOptions,
): void {
  const priority: DocumentTitlePriority = options?.priority ?? 'page';
  const enabled = options?.enabled ?? true;
  const entryIdRef = useRef<number | null>(null);

  useEffect(() => {
    if (typeof globalThis === 'undefined' || typeof globalThis.document === 'undefined') {
      return;
    }
    const doc = globalThis.document;

    if (!enabled) {
      if (entryIdRef.current !== null && activeEntries.delete(entryIdRef.current)) {
        applyTopTitle(doc);
      }
      entryIdRef.current = null;
      return;
    }

    entryIdRef.current ??= nextEntryId++;
    const id = entryIdRef.current;

    if (activeEntries.size === 0) {
      baseTitleSnapshot = doc.title;
    }

    const formatted =
      title !== null && title !== undefined && title.trim().length > 0
        ? normalizeFullDocumentTitle(title)
        : BRAND_TITLE;

    activeEntries.set(id, {
      id,
      title: formatted,
      priority,
      seq: nextSeq++,
    });
    applyTopTitle(doc);

    return () => {
      activeEntries.delete(id);
      applyTopTitle(doc);
    };
  }, [title, priority, enabled]);
}
```

## kanban/web/src/app/AppShell.tsx (L102-L116)
- Split admin section labels in computeCurrentSection()

```ts
  if (pathname.includes('/admin/agents')) {
    return 'Autonomous Agents';
  }
  if (pathname.includes('/admin/link-auditor')) {
    return 'Link Auditor';
  }
  if (pathname.includes('/admin/lemmas')) {
    return 'Security Lemmas';
  }
  if (pathname.includes('/admin/diagnostics')) {
    return 'Diagnostics';
  }
  if (pathname.includes('/workspaces/settings/ai') || pathname.includes('/settings/workspace/ai')) {
    return 'AI Providers';
  }
```

## kanban/web/src/app/AppShell.tsx (L171-L181)
- Fullscreen issue key matcher in computeCurrentSection()

```ts
  if (pathname.includes('/overview')) {
    return 'Overview';
  }
  const issueDetailMatch = /\/issues\/([A-Z][A-Z0-9]*-\d+)\/?$/.exec(pathname);
  if (issueDetailMatch?.[1]) {
    return issueDetailMatch[1];
  }
  if (
    pathname.includes('/issues') ||
    /\/(?:board|table|calendar|timeline)\/?$/.test(pathname)
  ) {
```

## kanban/web/src/app/AppShell.tsx (L256-L266)
- AppShell calls useDocumentTitle(shellTitle, { priority: 'shell' })

```ts
  const shellTitle =
    location.pathname === '/'
      ? BRAND_TITLE
      : formatDocumentTitle(
          isInsideProject && projectName && projectName.toLowerCase() !== BRAND_TITLE.toLowerCase()
            ? [computedSection, projectName]
            : [computedSection],
        );
  useDocumentTitle(shellTitle, { priority: 'shell' });

  const meQuery = useQuery<TopbarUser | null>({
```

## kanban/web/src/features/docs-center/DocsCenterPage.tsx (L42-L56)
- formatDocsChapterTitle() strips embedded brand before formatting

```ts
export function formatDocsChapterTitle(rawTitle: string): string {
  const withoutBrand = rawTitle
    .replace(/\bWelcome to\s+\u{1F44D}\u{FE0F}?\s*kanban\s+/iu, '')
    .replace(/\s+\bwith\s+\u{1F44D}\u{FE0F}?\s*kanban\b/iu, '')
    .replace(/\s*\u{1F44D}\u{FE0F}?\s*kanban\s*/giu, ' ')
    .replace(/\s{2,}/g, ' ')
    .trim();
  if (!withoutBrand || withoutBrand === 'Documentation') {
    return formatDocumentTitle(['Documentation']);
  }
  return formatDocumentTitle(['Docs', withoutBrand]);
}

export function DocsCenterPage(): JSX.Element {
  const { slug: rawSlug } = useParams<{ slug?: string }>();
```

## kanban/web/src/features/docs-center/DocsCenterPage.tsx (L72-L78)
- DocsCenterPage calls useDocumentTitle with default 'page' priority

```ts
  };
  const chapter: WikiChapter =
    getChapter(currentSlug) ?? WIKI_CHAPTERS[0] ?? fallbackChapter;

  useDocumentTitle(formatDocsChapterTitle(chapter.title));

  const wikiReadSentinelRef = useReadCompletionObserver({
```

## kanban/web/src/app/routes.tsx (L2197-L2218)
- FullScreenIssueRoute uses useDocumentTitle with priority 'page' and enabled guard

```ts
export function FullScreenIssueRoute(): JSX.Element {
  const { issueKey } = useParams<{ issueKey: string }>();
  const { data: issue } = useQuery<IssueDetail>({
    queryKey: qk.issue(issueKey ?? ''),
    queryFn: async () => {
      return (await apiClient.get(
        '/api/v1/issues/{issue_key}',
        { params: { issue_key: issueKey ?? '' } },
      )) as unknown as IssueDetail;
    },
    enabled: Boolean(issueKey),
  });

  const cleanSummary = issue?.summary ? stripLeadingThumb(issue.summary) : '';
  const issueDocumentTitle = issueKey
    ? formatDocumentTitle(cleanSummary ? [issueKey, cleanSummary] : [issueKey])
    : null;
  useDocumentTitle(issueDocumentTitle, { priority: 'page', enabled: Boolean(issueKey) });

  return <div data-testid="full-screen-route-anchor" />;
}

```

## kanban/web/src/app/Breadcrumb.tsx (L488-L497)
- Breadcrumb renders terminal currentSection item inside breadcrumb-current-section

```tsx
        {!hideCurrentSection && (
          <li aria-current="page" className="kb-breadcrumb-current">
            <span data-testid="breadcrumb-current-section">{currentSection}</span>
            {issueCount !== undefined && issueCount !== null && (
              <span className="kb-breadcrumb-count">
                {`(${String(issueCount)})`}
              </span>
            )}
          </li>
        )}
```

EXCERPT_MISMATCHES=0
