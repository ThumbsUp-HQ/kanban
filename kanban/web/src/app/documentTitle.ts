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
