// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { useEffect } from 'react';

export const BRAND_TITLE = '👍kanban';
const BRAND_BARE_LOWER = 'kanban';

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

/**
 * Formats document title from parts, ensuring no leading thumbs on prefix segments,
 * omitting empty parts, and appending BRAND_TITLE ('👍kanban') once at the end.
 */
export function formatDocumentTitle(parts: readonly (string | null | undefined)[]): string {
  const cleanedParts: string[] = [];
  for (const part of parts) {
    if (part === null || part === undefined) continue;
    const cleaned = stripLeadingThumb(part);
    if (cleaned.length > 0) {
      cleanedParts.push(cleaned);
    }
  }

  if (cleanedParts.length === 0) {
    return BRAND_TITLE;
  }

  const lastIndex = cleanedParts.length - 1;
  const lastPart = cleanedParts[lastIndex];
  if (lastPart?.toLowerCase() === BRAND_BARE_LOWER) {
    cleanedParts[lastIndex] = BRAND_TITLE;
  } else {
    cleanedParts.push(BRAND_TITLE);
  }

  return cleanedParts.join(' - ');
}

function normalizeFullDocumentTitle(rawTitle: string): string {
  const trimmed = rawTitle.trim();
  const stripped = stripLeadingThumb(trimmed);
  if (!stripped || stripped.toLowerCase() === BRAND_BARE_LOWER) {
    return BRAND_TITLE;
  }

  const suffixMatch = /^(.*)\s-\s(?:\u{1F44D}\u{FE0F}?\s*)?kanban$/iu.exec(trimmed);
  if (suffixMatch) {
    const prefix = stripLeadingThumb(suffixMatch[1] ?? '');
    return prefix.length > 0 ? `${prefix} - ${BRAND_TITLE}` : BRAND_TITLE;
  }

  return formatDocumentTitle([trimmed]);
}

/**
 * Synchronizes document.title with the provided title, formatting with BRAND_TITLE,
 * and restoring previous title on unmount.
 */
export function useDocumentTitle(title: string | null | undefined): void {
  useEffect(() => {
    if (typeof globalThis === 'undefined' || typeof globalThis.document === 'undefined') {
      return;
    }
    const doc = globalThis.document;
    const prevTitle = doc.title;
    if (title !== null && title !== undefined && title.trim().length > 0) {
      doc.title = normalizeFullDocumentTitle(title);
    } else {
      doc.title = BRAND_TITLE;
    }
    return () => {
      doc.title = prevTitle;
    };
  }, [title]);
}
