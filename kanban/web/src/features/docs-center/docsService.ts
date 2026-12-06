// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import {
  WIKI_CHAPTERS,
  WIKI_CATEGORIES,
  CHAPTER_BY_SLUG,
  SLUG_ALIASES,
  CONFIG_REFERENCES,
  resolveChapterSlug,
  getChapter,
  type WikiChapter,
  type WikiSection,
  type WikiCategory,
  type ConfigReferenceItem,
  type WikiChapterCategory,
} from './wikiManifest';

export type DocSectionHref = `/docs/${string}#${string}`;

export function isDocSectionHref(href: string | undefined): href is DocSectionHref {
  if (typeof href !== 'string') {
    return false;
  }
  return /^\/docs\/[^#\s]+#[^#\s]+$/.test(href.trim());
}

export interface SearchResult {
  slug: string;
  title: string;
  category: string;
  snippet: string;
  matchedSection?: WikiSection;
}

export function slugifyAnchor(text: string): string {
  const clean = text
    .replace(/\[.*?\]\(.*?\)/g, '')
    .replace(/`([^`]*)`/g, '$1')
    .replace(/^[0-9]+\.\s*/, '')
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9\s_-]/g, '')
    .replace(/[\s_]+/g, '-');
  return clean.replace(/^-+|-+$/g, '') || 'section';
}

export function allocateHeadingSlug(
  seenCounts: Map<string, number>,
  rawHeading: string,
): string {
  const base = slugifyAnchor(rawHeading);
  const prev = seenCounts.get(base) ?? 0;
  seenCounts.set(base, prev + 1);
  return prev === 0 ? base : `${base}-${String(prev + 1)}`;
}

const SECTION_ANCHOR_ALIASES: Readonly<Record<string, string>> = {
  workspaces: 'workspace-studio',
  projects: 'project-studio-personal-settings',
  'workflow-states': 'step-by-step-guide-setting-project-wip-limits-and-workflow-states',
  passkeys: 'webauthn-passkeys-and-totp-enrollment',
  'envelope-encryption-master-kek': 'envelope-encryption',
  'restore-procedure': 'runbook-2-restoring-from-an-encrypted-backup-archive',
  'dry-run-simulation': 'the-non-persistent-dry-run-drawer',
  'state-deletion': 'state-deletion-and-dependency-remapping',
  avatars: 'user-avatars-profile-media',
  'user-avatars': 'user-avatars-profile-media',
  'profile-media': 'user-avatars-profile-media',
  'avatar-crop': 'user-avatars-profile-media',
  'avatar-lightbox': 'user-avatars-profile-media',
  'admin-escalation-and-sandbox-approvals': 'admin-escalation-sandbox-approvals',
  'escalation-approvals': 'admin-escalation-sandbox-approvals',
  'admin-escalation': 'admin-escalation-sandbox-approvals',
  // Wave B4b section anchor aliases (KAN-494)
  'saved-views': 'saved-views-and-custom-presets',
  'table-view-and-column-customization': 'table-view-layouttable',
  'csv-and-zip-import-and-export': 'csv-and-password-protected-zip-aes-256-import-and-export',
  'search-and-filtering': 'overview',
  'quick-create-work-item-modal-c': 'quick-create-work-item-modal-c',
  'the-960px-ticket-peek-drawer-peek': 'the-960px-ticket-peek-drawer-peek',
  'duplication-and-copying': 'postgresql-issue-copy-and-deep-subtree-duplication-procedure',
  'activity-stream-and-audit-ledger': '4-tab-activity-feed-and-audit-history',
};

export function resolveSectionElement(root: ParentNode, rawAnchor: string): Element | null {
  const cleanId = slugifyAnchor(rawAnchor);
  const direct = root.querySelector(`[id="${cleanId}"]`);
  if (direct) {
    return direct;
  }
  const aliasedId = SECTION_ANCHOR_ALIASES[cleanId];
  if (aliasedId !== undefined) {
    const aliased = root.querySelector(`[id="${aliasedId}"]`);
    if (aliased) {
      return aliased;
    }
  }
  const canonicalId = cleanId.replace(/^[0-9]+-/, '').replace(/-{2,}/g, '-');
  return canonicalId.length > 0 && canonicalId !== cleanId
    ? root.querySelector(`[id="${canonicalId}"]`)
    : null;
}

export function parseDocHref(href: string): { slug: string; anchor?: string } {
  if (!href) {
    return { slug: 'home' };
  }

  // Handle #anchor directly
  if (href.startsWith('#')) {
    return { slug: 'guide-custom-fields', anchor: href.slice(1) };
  }

  // Strip leading /docs or /help path prefixes
  const cleanHref = href.trim().replace(/^\/(?:docs|help)(?:\/|(?=#)|$)/, '');

  // Split slug and #anchor
  const [rawSlug, rawAnchor] = cleanHref.split('#');
  const targetSlug = rawSlug !== undefined && rawSlug.length > 0 ? rawSlug : 'home';
  const slug = resolveChapterSlug(targetSlug);
  const anchor = rawAnchor ? slugifyAnchor(rawAnchor) : undefined;

  if (anchor !== undefined) {
    return { slug, anchor };
  }
  return { slug };
}

export function searchDocs(query: string, maxResults = 10): SearchResult[] {
  const q = query.trim().toLowerCase();
  if (!q) {
    return [];
  }

  const results: SearchResult[] = [];

  for (const chapter of WIKI_CHAPTERS) {
    const titleLower = chapter.title.toLowerCase();
    const summaryLower = chapter.summary.toLowerCase();
    const contentLower = chapter.content.toLowerCase();

    let matchedSection: WikiSection | undefined;
    for (const sec of chapter.sections) {
      if (sec.title.toLowerCase().includes(q)) {
        matchedSection = sec;
        break;
      }
    }

    if (
      titleLower.includes(q) ||
      summaryLower.includes(q) ||
      matchedSection !== undefined ||
      contentLower.includes(q)
    ) {
      let snippet = chapter.summary;
      const matchIdx = contentLower.indexOf(q);
      /* v8 ignore next 6 */
      if (matchIdx !== -1) {
        const start = Math.max(0, matchIdx - 40);
        const end = Math.min(contentLower.length, matchIdx + q.length + 60);
        const rawSnippet = chapter.content.slice(start, end).replace(/\n+/g, ' ');
        snippet = (start > 0 ? '...' : '') + rawSnippet.trim() + (end < contentLower.length ? '...' : '');
      }

      results.push({
        slug: chapter.slug,
        title: chapter.title,
        category: chapter.category,
        snippet,
        ...(matchedSection ? { matchedSection } : {}),
      });

      if (results.length >= maxResults) {
        break;
      }
    }
  }

  return results;
}

export function getAllChapters(): WikiChapter[] {
  return WIKI_CHAPTERS;
}

export function getChapterCategories(): WikiCategory[] {
  return WIKI_CATEGORIES;
}

export function getConfigReference(): Record<string, ConfigReferenceItem[]> {
  return CONFIG_REFERENCES;
}

export {
  WIKI_CHAPTERS,
  WIKI_CATEGORIES,
  CHAPTER_BY_SLUG,
  SLUG_ALIASES,
  CONFIG_REFERENCES,
  resolveChapterSlug,
  getChapter,
  type WikiChapter,
  type WikiSection,
  type WikiCategory,
  type ConfigReferenceItem,
  type WikiChapterCategory,
};
