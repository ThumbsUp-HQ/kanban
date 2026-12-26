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

const DOC_SECTION_HREF_RE = /^\/docs\/([A-Za-z0-9._-]+)#([A-Za-z0-9._-]+)$/;
const SAFE_PATH_SEGMENT_RE = /^[A-Za-z0-9._-]+$/;
const SAFE_HOSTNAME_RE = /^[A-Za-z0-9.-]+$/;
const SAFE_PORT_RE = /^\d{1,5}$/;

function validateUrlSegments(pathname: string): string[] | null {
  const rawSegments = pathname.split('/').filter((segment) => segment.length > 0);
  const safeSegments: string[] = [];
  for (const segment of rawSegments) {
    if (segment === '.' || segment === '..' || !SAFE_PATH_SEGMENT_RE.test(segment)) {
      return null;
    }
    safeSegments.push(segment);
  }
  return safeSegments;
}

function validateOptionalHash(rawHashWithOctothorpe: string): string | null {
  if (rawHashWithOctothorpe === '') {
    return '';
  }
  const rawHash = rawHashWithOctothorpe.slice(1);
  if (!SAFE_PATH_SEGMENT_RE.test(rawHash)) {
    return null;
  }
  return `#${encodeURIComponent(rawHash)}`;
}

/**
 * Validates and reconstructs a canonical `/docs/<slug>#<anchor>` href from constant
 * prefixes and `encodeURIComponent`-encoded segments.
 */
export function sanitizeDocSectionHref(href: string | undefined): DocSectionHref | undefined {
  if (typeof href !== 'string') {
    return undefined;
  }
  const trimmed = href.trim();
  const match = DOC_SECTION_HREF_RE.exec(trimmed);
  const slug = match?.[1];
  const anchor = match?.[2];
  if (!slug || !anchor || slug === '.' || slug === '..') {
    return undefined;
  }
  return `/docs/${encodeURIComponent(slug)}#${encodeURIComponent(anchor)}`;
}

/**
 * Validates and reconstructs either a same-origin relative path (`/...`) or an
 * `https://` documentation URL from constant prefixes and `encodeURIComponent`-encoded
 * components.
 */
export function sanitizeSafeDocHref(href: string | undefined): string | undefined {
  if (typeof href !== 'string') {
    return undefined;
  }
  const trimmed = href.trim();
  if (
    trimmed === '' ||
    trimmed.startsWith('//') ||
    trimmed.startsWith('/\\') ||
    trimmed.includes('\\')
  ) {
    return undefined;
  }

  if (trimmed.startsWith('/')) {
    const hashIdx = trimmed.indexOf('#');
    const rawPathPart = hashIdx === -1 ? trimmed : trimmed.slice(0, hashIdx);
    const rawHashPart = hashIdx === -1 ? '' : trimmed.slice(hashIdx);
    if (validateUrlSegments(rawPathPart) === null) {
      return undefined;
    }
    let parsed: URL;
    try {
      parsed = new URL(trimmed, 'https://kanban.local');
    } catch {
      return undefined;
    }
    if (parsed.origin !== 'https://kanban.local' || parsed.search !== '') {
      return undefined;
    }
    const segments = validateUrlSegments(parsed.pathname);
    if (segments === null) {
      return undefined;
    }
    const hashPart = validateOptionalHash(rawHashPart);
    if (hashPart === null) {
      return undefined;
    }
    return `/${segments.map((s) => encodeURIComponent(s)).join('/')}${hashPart}`;
  }

  if (trimmed.startsWith('https://')) {
    const hashIdx = trimmed.indexOf('#');
    const rawHashPart = hashIdx === -1 ? '' : trimmed.slice(hashIdx);
    let parsed: URL;
    try {
      parsed = new URL(trimmed);
    } catch {
      return undefined;
    }
    if (
      parsed.protocol !== 'https:' ||
      parsed.username !== '' ||
      parsed.password !== '' ||
      parsed.search !== ''
    ) {
      return undefined;
    }
    if (
      !SAFE_HOSTNAME_RE.test(parsed.hostname) ||
      parsed.hostname.startsWith('.') ||
      parsed.hostname.endsWith('.') ||
      parsed.hostname.includes('..')
    ) {
      return undefined;
    }
    if (parsed.port !== '' && !SAFE_PORT_RE.test(parsed.port)) {
      return undefined;
    }
    const beforeHash = hashIdx === -1 ? trimmed : trimmed.slice(0, hashIdx);
    const firstSlashAfterHost = beforeHash.indexOf('/', 'https://'.length);
    if (firstSlashAfterHost !== -1) {
      if (validateUrlSegments(beforeHash.slice(firstSlashAfterHost)) === null) {
        return undefined;
      }
    }
    const segments = validateUrlSegments(parsed.pathname);
    if (segments === null) {
      return undefined;
    }
    const hashPart = validateOptionalHash(rawHashPart);
    if (hashPart === null) {
      return undefined;
    }
    const portPart = parsed.port !== '' ? `:${encodeURIComponent(parsed.port)}` : '';
    const pathPart =
      segments.length > 0 ? `/${segments.map((s) => encodeURIComponent(s)).join('/')}` : '';
    return `https://${encodeURIComponent(parsed.hostname)}${portPart}${pathPart}${hashPart}`;
  }

  return undefined;
}

export function isDocSectionHref(href: string | undefined): href is DocSectionHref {
  return sanitizeDocSectionHref(href) !== undefined;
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
  'the-13-typed-object-relationships': 'the-16-typed-object-relationships',
};

function findElementByIdInRoot(root: ParentNode, id: string): Element | null {
  if (!id) {
    return null;
  }
  if ('getElementById' in root && typeof root.getElementById === 'function') {
    return (root as Document | ShadowRoot).getElementById(id);
  }
  const candidates = root.querySelectorAll('[id]');
  for (const el of candidates) {
    if (el.id === id) {
      return el;
    }
  }
  return null;
}

export function resolveSectionElement(root: ParentNode, rawAnchor: string): Element | null {
  const cleanId = slugifyAnchor(rawAnchor);
  const direct = findElementByIdInRoot(root, cleanId);
  if (direct) {
    return direct;
  }
  const aliasedId = SECTION_ANCHOR_ALIASES[cleanId];
  if (aliasedId !== undefined) {
    const aliased = findElementByIdInRoot(root, aliasedId);
    if (aliased) {
      return aliased;
    }
  }
  const canonicalId = cleanId.replace(/^[0-9]+-/, '').replace(/-{2,}/g, '-');
  return canonicalId.length > 0 && canonicalId !== cleanId
    ? findElementByIdInRoot(root, canonicalId)
    : null;
}

export function parseDocHref(href: string): { slug: string; anchor?: string } {
  if (!href) {
    return { slug: 'home' };
  }

  // Handle #anchor directly
  if (href.startsWith('#')) {
    return { slug: 'custom-fields-and-calculated-metrics', anchor: href.slice(1) };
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
