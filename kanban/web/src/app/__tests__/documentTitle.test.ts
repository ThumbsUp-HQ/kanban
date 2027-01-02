// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import {
  BRAND_TITLE,
  stripLeadingThumb,
  formatDocumentTitle,
  normalizeFullDocumentTitle,
  useDocumentTitle,
} from '../documentTitle';

describe('documentTitle module', () => {
  const originalTitle = document.title;

  beforeEach(() => {
    document.title = originalTitle;
  });

  afterEach(() => {
    document.title = originalTitle;
    vi.restoreAllMocks();
  });

  describe('BRAND_TITLE', () => {
    it('equals "👍kanban" per AGENTS.md brand convention', () => {
      expect(BRAND_TITLE).toBe('👍kanban');
    });
  });

  describe('stripLeadingThumb', () => {
    it('returns empty string for null, undefined, or empty input', () => {
      expect(stripLeadingThumb('')).toBe('');
      expect(stripLeadingThumb(null as unknown as string)).toBe('');
      expect(stripLeadingThumb(undefined as unknown as string)).toBe('');
    });

    it('returns empty string when input consists only of thumbs or whitespace', () => {
      expect(stripLeadingThumb('👍')).toBe('');
      expect(stripLeadingThumb('  👍  ')).toBe('');
      expect(stripLeadingThumb('👍👍')).toBe('');
      expect(stripLeadingThumb('   ')).toBe('');
    });

    it('strips leading thumb touching text directly', () => {
      expect(stripLeadingThumb('👍kanban')).toBe('kanban');
      expect(stripLeadingThumb('👍BugFix')).toBe('BugFix');
    });

    it('strips leading thumb with whitespace', () => {
      expect(stripLeadingThumb('👍 Critical Bug Fix')).toBe('Critical Bug Fix');
      expect(stripLeadingThumb('  👍   Issue Title   ')).toBe('Issue Title');
    });

    it('strips multiple leading thumbs and handles variation selector-16', () => {
      expect(stripLeadingThumb('👍 👍 KAN-42')).toBe('KAN-42');
      expect(stripLeadingThumb('👍\uFE0F Refactor Auth')).toBe('Refactor Auth');
    });

    it('preserves text without thumbs', () => {
      expect(stripLeadingThumb('Normal Title')).toBe('Normal Title');
      expect(stripLeadingThumb('kanban')).toBe('kanban');
    });

    it('preserves thumbs located in the middle or end of text', () => {
      expect(stripLeadingThumb('Feature with 👍 emoji')).toBe('Feature with 👍 emoji');
      expect(stripLeadingThumb('Thumbs at end 👍')).toBe('Thumbs at end 👍');
    });
  });

  describe('formatDocumentTitle', () => {
    it('returns BRAND_TITLE when parts array is empty or contains only null/undefined/empty', () => {
      expect(formatDocumentTitle([])).toBe(BRAND_TITLE);
      expect(formatDocumentTitle([null, undefined, '', '   '])).toBe(BRAND_TITLE);
    });

    it('appends BRAND_TITLE when not already present at the end', () => {
      expect(formatDocumentTitle(['Login'])).toBe('Login - 👍kanban');
      expect(formatDocumentTitle(['Docs', 'System Overview'])).toBe(
        'Docs - System Overview - 👍kanban',
      );
    });

    it('normalizes trailing brand segment without duplicating BRAND_TITLE', () => {
      expect(formatDocumentTitle(['kanban'])).toBe('👍kanban');
      expect(formatDocumentTitle(['👍kanban'])).toBe('👍kanban');
      expect(formatDocumentTitle(['Docs', 'kanban'])).toBe('Docs - 👍kanban');
      expect(formatDocumentTitle(['About', 'Kanban'])).toBe('About - 👍kanban');
    });

    it('strips leading thumbs from prefix parts to prevent double thumbs', () => {
      expect(formatDocumentTitle(['👍 Work Items', '👍 Alpha Project'])).toBe(
        'Work Items - Alpha Project - 👍kanban',
      );
      expect(formatDocumentTitle(['Docs', '👍kanban: System Overview'])).toBe(
        'Docs - kanban: System Overview - 👍kanban',
      );
    });

    it('filters out null, undefined, and blank parts while joining remaining parts', () => {
      expect(formatDocumentTitle(['Work Items', null, '  ', undefined, 'Project X'])).toBe(
        'Work Items - Project X - 👍kanban',
      );
    });
  });

  describe('useDocumentTitle hook', () => {
    it('sets document.title and restores previous title on unmount', () => {
      document.title = 'Initial Page Title';

      const { unmount } = renderHook(() => {
        useDocumentTitle('Custom Page');
      });
      expect(document.title).toBe('Custom Page - 👍kanban');

      unmount();
      expect(document.title).toBe('Initial Page Title');
    });

    it('does not double-append brand title if title already ends with BRAND_TITLE or kanban', () => {
      document.title = 'Initial Title';

      const { rerender, unmount } = renderHook(
        ({ t }: { t: string }) => {
          useDocumentTitle(t);
        },
        { initialProps: { t: 'Dashboard - 👍kanban' } },
      );
      expect(document.title).toBe('Dashboard - 👍kanban');

      rerender({ t: 'Dashboard - kanban' });
      expect(document.title).toBe('Dashboard - 👍kanban');

      rerender({ t: '👍kanban' });
      expect(document.title).toBe('👍kanban');

      rerender({ t: '👍' });
      expect(document.title).toBe('👍kanban');

      unmount();
      expect(document.title).toBe('Initial Title');
    });

    it('falls back to BRAND_TITLE when given empty or null title', () => {
      document.title = 'Previous Title';

      const { rerender, unmount } = renderHook(
        ({ title }: { title: string | null | undefined }) => {
          useDocumentTitle(title);
        },
        { initialProps: { title: undefined as string | null | undefined } },
      );
      expect(document.title).toBe('👍kanban');

      rerender({ title: null });
      expect(document.title).toBe('👍kanban');

      rerender({ title: 'New Title' });
      expect(document.title).toBe('New Title - 👍kanban');

      unmount();
      expect(document.title).toBe('Previous Title');
    });

    it('strips leading thumbs on prefix when formatting through useDocumentTitle', () => {
      document.title = 'Base Title';

      const { unmount } = renderHook(() => {
        useDocumentTitle('👍 Settings');
      });
      expect(document.title).toBe('Settings - 👍kanban');

      unmount();
      expect(document.title).toBe('Base Title');
    });

    it('updates document.title when title prop changes', () => {
      document.title = 'Base Title';

      const { rerender, unmount } = renderHook(
        ({ title }: { title: string }) => {
          useDocumentTitle(title);
        },
        { initialProps: { title: 'First Section' } },
      );
      expect(document.title).toBe('First Section - 👍kanban');

      rerender({ title: 'Second Section' });
      expect(document.title).toBe('Second Section - 👍kanban');

      unmount();
      expect(document.title).toBe('Base Title');
    });

    it('KAN-942-r3: strips repeated trailing brand suffixes and brand-only segments', () => {
      expect(formatDocumentTitle(['Docs', '👍kanban', 'Overview', 'kanban'])).toBe(
        'Docs - Overview - 👍kanban',
      );
      expect(formatDocumentTitle(['Docs - 👍kanban - Overview'])).toBe(
        'Docs - Overview - 👍kanban',
      );
      expect(formatDocumentTitle(['Dashboard - 👍kanban - kanban'])).toBe(
        'Dashboard - 👍kanban',
      );
      expect(formatDocumentTitle(['👍kanban', 'kanban', '👍'])).toBe(BRAND_TITLE);

      expect(normalizeFullDocumentTitle('Dashboard - 👍kanban - kanban - 👍kanban')).toBe(
        'Dashboard - 👍kanban',
      );
      expect(normalizeFullDocumentTitle('Docs - 👍kanban - System Overview - kanban')).toBe(
        'Docs - System Overview - 👍kanban',
      );
      expect(normalizeFullDocumentTitle('Dashboard - 👍\uFE0Fkanban')).toBe(
        'Dashboard - 👍kanban',
      );
      expect(normalizeFullDocumentTitle('👍kanban - kanban')).toBe(BRAND_TITLE);
    });

    it('KAN-942-r3: page priority wins when shell is mounted before page', () => {
      document.title = 'Initial Title';

      const shellHook = renderHook(() => {
        useDocumentTitle('Docs - 👍kanban', { priority: 'shell' });
      });
      expect(document.title).toBe('Docs - 👍kanban');

      const pageHook = renderHook(() => {
        useDocumentTitle('Documentation - 👍kanban', { priority: 'page' });
      });
      expect(document.title).toBe('Documentation - 👍kanban');

      pageHook.unmount();
      expect(document.title).toBe('Docs - 👍kanban');

      shellHook.unmount();
      expect(document.title).toBe('Initial Title');
    });

    it('KAN-942-r3: page enabled toggle true -> false -> true restores empty stack cleanly', () => {
      document.title = 'Empty Stack Title';

      const pageHook = renderHook(
        ({ enabled }: { enabled: boolean }) => {
          useDocumentTitle('Active Page', { priority: 'page', enabled });
        },
        { initialProps: { enabled: true } },
      );
      expect(document.title).toBe('Active Page - 👍kanban');

      pageHook.rerender({ enabled: false });
      expect(document.title).toBe('Empty Stack Title');

      pageHook.rerender({ enabled: true });
      expect(document.title).toBe('Active Page - 👍kanban');

      pageHook.unmount();
      expect(document.title).toBe('Empty Stack Title');
    });

    it('KAN-942-r3: breaks equal-priority ties by latest active registration and update seq', () => {
      document.title = 'Initial Title';

      const first = renderHook(
        ({ title }: { title: string }) => {
          useDocumentTitle(title, { priority: 'page' });
        },
        { initialProps: { title: 'First Page' } },
      );
      expect(document.title).toBe('First Page - 👍kanban');

      const second = renderHook(() => {
        useDocumentTitle('Second Page', { priority: 'page' });
      });
      expect(document.title).toBe('Second Page - 👍kanban');

      // Updating page A assigns a newer seq so it outranks page B
      first.rerender({ title: 'First Page Updated' });
      expect(document.title).toBe('First Page Updated - 👍kanban');

      first.unmount();
      expect(document.title).toBe('Second Page - 👍kanban');

      second.unmount();
      expect(document.title).toBe('Initial Title');
    });

    it('KAN-942-r3: page priority strictly outranks shell priority regardless of mount order', () => {
      document.title = 'Initial Title';

      // Mount page BEFORE shell (mirrors React child-before-parent useEffect flush order)
      const pageHook = renderHook(
        ({ t, enabled }: { t: string; enabled?: boolean }) => {
          useDocumentTitle(t, { priority: 'page', enabled });
        },
        { initialProps: { t: 'Documentation - 👍kanban', enabled: true } },
      );
      expect(document.title).toBe('Documentation - 👍kanban');

      const shellHook = renderHook(
        ({ t }: { t: string }) => {
          useDocumentTitle(t, { priority: 'shell' });
        },
        { initialProps: { t: 'Docs - 👍kanban' } },
      );
      expect(document.title).toBe('Documentation - 👍kanban');

      // Updating shell while page is active must not clobber page
      shellHook.rerender({ t: 'Other Shell Section - 👍kanban' });
      expect(document.title).toBe('Documentation - 👍kanban');

      // Disabling page entry restores active shell title
      pageHook.rerender({ t: 'Documentation - 👍kanban', enabled: false });
      expect(document.title).toBe('Other Shell Section - 👍kanban');

      // Re-enabling page entry immediately reclaims document.title
      pageHook.rerender({ t: 'KAN-1 - Issue Summary - 👍kanban', enabled: true });
      expect(document.title).toBe('KAN-1 - Issue Summary - 👍kanban');

      // Unmounting page restores active shell title
      pageHook.unmount();
      expect(document.title).toBe('Other Shell Section - 👍kanban');

      // Unmounting shell restores pre-stack snapshot
      shellHook.unmount();
      expect(document.title).toBe('Initial Title');
    });

    it('KAN-942-r3: breaks equal-priority ties by latest active registration', () => {
      document.title = 'Initial Title';

      const first = renderHook(() => {
        useDocumentTitle('First Page', { priority: 'page' });
      });
      expect(document.title).toBe('First Page - 👍kanban');

      const second = renderHook(() => {
        useDocumentTitle('Second Page', { priority: 'page' });
      });
      expect(document.title).toBe('Second Page - 👍kanban');

      second.unmount();
      expect(document.title).toBe('First Page - 👍kanban');

      first.unmount();
      expect(document.title).toBe('Initial Title');
    });

    it('KAN-942-r3: handles enabled=false without touching document.title on mount', () => {
      document.title = 'Untouched Title';

      const hook = renderHook(() => {
        useDocumentTitle('Ignored Title', { priority: 'page', enabled: false });
      });
      expect(document.title).toBe('Untouched Title');

      hook.unmount();
      expect(document.title).toBe('Untouched Title');
    });
  });
});
