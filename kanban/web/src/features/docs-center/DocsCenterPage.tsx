// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, {
  useEffect,
  useId,
  useRef,
  useState,
  type JSX,
  type ChangeEvent,
} from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router';
import { DocMarkdownViewer, renderWithBrandNoWrap } from './DocMarkdownViewer';
import {
  CHAPTER_BY_SLUG,
  getChapter,
  resolveChapterSlug,
  resolveSectionElement,
  searchDocs,
  WIKI_CATEGORIES,
  WIKI_CHAPTERS,
  type SearchResult,
  type WikiChapter,
  type WikiChapterCategory,
} from './docsService';
import { formatDocumentTitle, useDocumentTitle } from '../../app/documentTitle';
import { BrandMark } from '../../components/ui/BrandMark';
import { useFocusTrap } from '../drawer/useFocusTrap';
import { buildAgentOnboardingPrompt } from '../settings/agentOnboardingPrompt';
import { copyToClipboard } from '../../utils/clipboard';
import { handleRovingTablistKeyDown } from '../../utils/rovingTablist';
import {
  isTopLevelOverlayOpen,
  useBackdropDismiss,
} from '../../hooks/useBackdropDismiss';
import { useOutsideClickDismiss } from '../../hooks/useOutsideClickDismiss';
import { countWords, useReadCompletionObserver } from '../achievements/useReadCompletionObserver';
import './DocsCenterPage.css';

export type CategoryFilter = 'all' | WikiChapterCategory;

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
  const location = useLocation();
  const navigate = useNavigate();

  const currentSlug = resolveChapterSlug(rawSlug ?? 'home');
  const fallbackChapter: WikiChapter = {
    slug: 'home',
    title: 'Documentation',
    category: 'informational',
    track: 'Overview',
    subtrack: '',
    audience: 'All Users',
    order: 1,
    summary: 'System documentation overview.',
    sections: [],
    content: '# Documentation\n\nNo content available.',
  };
  const chapter: WikiChapter =
    getChapter(currentSlug) ?? WIKI_CHAPTERS[0] ?? fallbackChapter;

  useDocumentTitle(formatDocsChapterTitle(chapter.title));

  const wikiReadSentinelRef = useReadCompletionObserver({
    objectId: chapter.slug,
    objectKind: 'wiki',
    contentRevision: `order-${String(chapter.order)}-len-${String(chapter.content.length)}`,
    wordCount: countWords(chapter.content),
    enabled: Boolean(chapter.slug),
  });

  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState<SearchResult[]>([]);
  const [isSearchOpen, setIsSearchOpen] = useState(false);
  const [activeSearchIndex, setActiveSearchIndex] = useState<number>(-1);
  const [isMobileChaptersOpen, setIsMobileChaptersOpen] = useState(false);
  const [categoryFilter, setCategoryFilter] = useState<CategoryFilter>('all');
  const [isCopiedPrompt, setIsCopiedPrompt] = useState(false);

  const activeAnchor = location.hash.replace(/^#+/, '') || null;

  const pageRef = useRef<HTMLDivElement | null>(null);
  const headerRef = useRef<HTMLElement | null>(null);
  const contentRef = useRef<HTMLDivElement | null>(null);
  const searchContainerRef = useRef<HTMLDivElement | null>(null);
  const mobileChaptersBtnRef = useRef<HTMLButtonElement | null>(null);
  const mobileChaptersDrawerRef = useRef<HTMLElement | null>(null);
  const wasMobileChaptersOpenRef = useRef<boolean>(false);

  // Dynamically measure sticky docs header height so anchor scroll-margin-top clears it at all widths/zooms
  useEffect(() => {
    const pageEl = pageRef.current;
    const headerEl = headerRef.current;
    if (!pageEl || !headerEl) return;
    const updateHeaderHeight = (): void => {
      const h = Math.ceil(headerEl.getBoundingClientRect().height);
      if (h > 0) {
        pageEl.style.setProperty('--docs-header-h', `${String(h + 16)}px`);
      }
    };
    updateHeaderHeight();
    if (typeof ResizeObserver === 'function') {
      const ro = new ResizeObserver(updateHeaderHeight);
      ro.observe(headerEl);
      return () => {
        ro.disconnect();
      };
    }
    window.addEventListener('resize', updateHeaderHeight);
    return () => {
      window.removeEventListener('resize', updateHeaderHeight);
    };
  }, []);

  const docsSearchId = useId();
  useFocusTrap(isMobileChaptersOpen, mobileChaptersDrawerRef, {
    autoFocus: true,
    restoreFocus: true,
    onEscape: () => {
      setIsMobileChaptersOpen(false);
    },
  });

  useEffect(() => {
    if (
      wasMobileChaptersOpenRef.current &&
      !isMobileChaptersOpen &&
      (document.activeElement === null || document.activeElement === document.body)
    ) {
      mobileChaptersBtnRef.current?.focus();
    }
    wasMobileChaptersOpenRef.current = isMobileChaptersOpen;
  }, [isMobileChaptersOpen]);

  // Scroll to anchor on hash change or navigation
  const scrollToAnchor = (anchorId: string): void => {
    /* v8 ignore next */
    if (!contentRef.current) return;
    const targetEl = resolveSectionElement(contentRef.current, anchorId);
    if (targetEl) {
      /* v8 ignore start */
      const prefersReducedMotion =
        typeof window !== 'undefined' &&
        typeof window.matchMedia === 'function' &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      targetEl.scrollIntoView({
        behavior: prefersReducedMotion ? 'auto' : 'smooth',
        block: 'start',
      });
      /* v8 ignore stop */
    }
  };

  useEffect(() => {
    const rawHash = location.hash.replace(/^#+/, '');
    if (rawHash) {
      const timer = window.setTimeout(() => {
        scrollToAnchor(rawHash);
      }, 50);
      return () => {
        window.clearTimeout(timer);
      };
    } else {
      /* v8 ignore start */
      const prefersReducedMotion =
        typeof window !== 'undefined' &&
        typeof window.matchMedia === 'function' &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      window.scrollTo({ top: 0, behavior: prefersReducedMotion ? 'auto' : 'smooth' });
      /* v8 ignore stop */
    }
  }, [location.hash, currentSlug]);

  // Instant client-side search
  const handleSearchChange = (e: ChangeEvent<HTMLInputElement>): void => {
    const q = e.target.value;
    setSearchQuery(q);
    if (q.trim().length > 0) {
      const results = searchDocs(q, 8);
      setSearchResults(results);
      setIsSearchOpen(true);
      setActiveSearchIndex(results.length > 0 ? 0 : -1);
    } else {
      setSearchResults([]);
      setIsSearchOpen(false);
      setActiveSearchIndex(-1);
    }
  };

  const handleSearchKeyDown = (e: React.KeyboardEvent<HTMLInputElement>): void => {
    if (e.key === 'Escape') {
      if (isSearchOpen) {
        e.preventDefault();
        setIsSearchOpen(false);
        setActiveSearchIndex(-1);
      }
      return;
    }
    if (searchResults.length === 0) {
      return;
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (!isSearchOpen) {
        setIsSearchOpen(true);
        setActiveSearchIndex(0);
      } else {
        setActiveSearchIndex((prev) => (prev + 1) % searchResults.length);
      }
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (!isSearchOpen) {
        setIsSearchOpen(true);
        setActiveSearchIndex(searchResults.length - 1);
      } else {
        setActiveSearchIndex((prev) =>
          prev <= 0 ? searchResults.length - 1 : prev - 1,
        );
      }
    } else if (e.key === 'Enter' && isSearchOpen) {
      const chosen = searchResults[activeSearchIndex >= 0 ? activeSearchIndex : 0];
      if (chosen) {
        e.preventDefault();
        const targetUrl = `/docs/${chosen.slug}${chosen.matchedSection ? `#${chosen.matchedSection.id}` : ''}`;
        setIsSearchOpen(false);
        setSearchQuery('');
        setActiveSearchIndex(-1);
        void navigate(targetUrl);
      }
    }
  };

  // Close search dropdown on click outside
  useOutsideClickDismiss({
    isOpen: isSearchOpen,
    refs: [searchContainerRef],
    onDismiss: () => {
      setIsSearchOpen(false);
    },
    shouldIgnoreTarget: () => isTopLevelOverlayOpen(),
  });

  const mobileDrawerBackdropProps = useBackdropDismiss(
    () => {
      setIsMobileChaptersOpen(false);
    },
    {
      enabled: isMobileChaptersOpen,
      shouldDismiss: () => !isTopLevelOverlayOpen(),
    },
  );

  // Compute Prev / Next chapters
  const currentIndex = WIKI_CHAPTERS.findIndex((c) => c.slug === chapter.slug);
  const prevChapter = currentIndex > 0 ? WIKI_CHAPTERS[currentIndex - 1] : null;
  const nextChapter =
    currentIndex !== -1 && currentIndex < WIKI_CHAPTERS.length - 1
      ? WIKI_CHAPTERS[currentIndex + 1]
      : null;

  // Filter categories and chapters by selected category filter
  const filteredCategories = WIKI_CATEGORIES.map((cat) => {
    const chapters = cat.chapters.filter((ch) => {
      if (categoryFilter === 'all') return true;
      const chapterData = CHAPTER_BY_SLUG[ch.slug];
      /* v8 ignore next */
      const catType = ch.category ?? chapterData?.category;
      return catType === categoryFilter;
    });
    return { ...cat, chapters };
  }).filter((cat) => cat.chapters.length > 0);

  const formatCategoryBadge = (cat?: string): string => {
    /* v8 ignore next */
    const lower = (cat ?? '').toLowerCase();
    if (lower === 'guide') return '[Guide]';
    if (lower === 'architectural') return '[Architectural]';
    return '[Informational]';
  };

  const stripCategoryPrefix = (title: string): string =>
    title.replace(/^\[(Guide|Informational|Architectural)\]\s+/i, '');

  const renderFilterTabs = (scopePrefix: 'sidebar' | 'drawer' = 'sidebar'): JSX.Element => (
    <div
      className="kb-docs-filter-tabs docs-category-filter-bar"
      role="tablist"
      aria-label="Documentation category filters"
      data-testid="docs-category-filter-bar"
      onKeyDown={handleRovingTablistKeyDown}
    >
      <button
        id={`${scopePrefix}-docs-tab-all`}
        type="button"
        role="tab"
        aria-selected={categoryFilter === 'all'}
        aria-controls={`${scopePrefix}-docs-tabpanel`}
        tabIndex={categoryFilter === 'all' ? 0 : -1}
        className={`kb-docs-filter-tab ${categoryFilter === 'all' ? 'active' : ''}`}
        data-testid="docs-filter-all"
        onClick={() => {
          setCategoryFilter('all');
        }}
      >
        All
      </button>
      <button
        id={`${scopePrefix}-docs-tab-guide`}
        type="button"
        role="tab"
        aria-selected={categoryFilter === 'guide'}
        aria-controls={`${scopePrefix}-docs-tabpanel`}
        tabIndex={categoryFilter === 'guide' ? 0 : -1}
        className={`kb-docs-filter-tab ${categoryFilter === 'guide' ? 'active' : ''}`}
        data-testid="docs-filter-guide"
        onClick={() => {
          setCategoryFilter('guide');
        }}
      >
        Guides
      </button>
      <button
        id={`${scopePrefix}-docs-tab-informational`}
        type="button"
        role="tab"
        aria-selected={categoryFilter === 'informational'}
        aria-controls={`${scopePrefix}-docs-tabpanel`}
        tabIndex={categoryFilter === 'informational' ? 0 : -1}
        className={`kb-docs-filter-tab ${categoryFilter === 'informational' ? 'active' : ''}`}
        data-testid="docs-filter-informational"
        onClick={() => {
          setCategoryFilter('informational');
        }}
      >
        Informational
      </button>
      <button
        id={`${scopePrefix}-docs-tab-architectural`}
        type="button"
        role="tab"
        aria-selected={categoryFilter === 'architectural'}
        aria-controls={`${scopePrefix}-docs-tabpanel`}
        tabIndex={categoryFilter === 'architectural' ? 0 : -1}
        className={`kb-docs-filter-tab ${categoryFilter === 'architectural' ? 'active' : ''}`}
        data-testid="docs-filter-architectural"
        onClick={() => {
          setCategoryFilter('architectural');
        }}
      >
        Architectural
      </button>
    </div>
  );

  const handleSkipToMain = (e: React.MouseEvent<HTMLAnchorElement>): void => {
    e.preventDefault();
    /* v8 ignore start */
    const mainEl = document.getElementById('main') ?? contentRef.current;
    if (mainEl) {
      mainEl.focus();
    }
    /* v8 ignore stop */
  };

  const handleCopyAgentPrompt = async (): Promise<void> => {
    const prompt = buildAgentOnboardingPrompt();
    const ok = await copyToClipboard(prompt);
    if (ok) {
      setIsCopiedPrompt(true);
      /* v8 ignore start */
      window.setTimeout(() => {
        setIsCopiedPrompt(false);
      }, 2000);
      /* v8 ignore stop */
    }
  };

  return (
    <div ref={pageRef} className="kb-docs-page" data-testid="docs-center-page">
      {/* Skip to Content Link (A11y) */}
      <a
        href="#main"
        className="kb-skip-link"
        onClick={handleSkipToMain}
      >
        Skip to content
      </a>

      {/* Top Header */}
      <header ref={headerRef} className="kb-docs-header">
        <span className="sr-only">Kanban Documentation Center</span>
        <div className="kb-docs-header-row-1">
          <div className="kb-docs-header-left">
            <Link to="/" className="kb-docs-logo">
              <BrandMark size="md" testId="docs-brand-mark" />
              <span className="kb-docs-logo-label">Docs</span>
              <span className="sr-only"> (Return to Board)</span>
            </Link>
            <span className="kb-docs-badge">Offline Center</span>
          </div>

          <button
            ref={mobileChaptersBtnRef}
            type="button"
            className="kb-docs-mobile-chapters-btn"
            data-testid="docs-mobile-chapters-btn"
            aria-expanded={isMobileChaptersOpen}
            aria-label="Toggle chapters navigation"
            onClick={() => {
              setIsMobileChaptersOpen((prev) => !prev);
            }}
          >
            <span aria-hidden="true">&#128218;</span> Chapters
          </button>
        </div>

        <div ref={searchContainerRef} className="kb-docs-search-container">
          <span className="kb-docs-search-icon" aria-hidden="true">
            &#128269;
          </span>
          <input
            id={docsSearchId}
            name="docs_search"
            type="search"
            role="combobox"
            aria-autocomplete="list"
            aria-expanded={isSearchOpen && searchResults.length > 0}
            aria-controls={
              isSearchOpen && searchResults.length > 0 ? 'docs-search-listbox' : undefined
            }
            aria-activedescendant={
              isSearchOpen &&
              searchResults.length > 0 &&
              activeSearchIndex >= 0 &&
              searchResults[activeSearchIndex]
                ? `docs-search-opt-${String(activeSearchIndex)}`
                : undefined
            }
            className="kb-docs-search-input"
            data-testid="docs-search-input"
            placeholder="Search offline docs..."
            value={searchQuery}
            onChange={handleSearchChange}
            onKeyDown={handleSearchKeyDown}
            onFocus={() => {
              if (searchQuery.trim().length > 0) {
                setIsSearchOpen(true);
                if (activeSearchIndex < 0 && searchResults.length > 0) {
                  setActiveSearchIndex(0);
                }
              }
            }}
            aria-label="Search documentation"
          />

          {isSearchOpen && searchResults.length > 0 && (
            <div
              id="docs-search-listbox"
              className="kb-docs-search-dropdown"
              data-testid="docs-search-results"
              role="listbox"
              aria-label="Documentation search results"
            >
              {searchResults.map((res, idx) => {
                const targetUrl = `/docs/${res.slug}${res.matchedSection ? `#${res.matchedSection.id}` : ''}`;
                const isActiveOption = idx === activeSearchIndex;
                return (
                  <Link
                    key={`${res.slug}-${res.matchedSection?.id ?? 'main'}`}
                    id={`docs-search-opt-${String(idx)}`}
                    to={targetUrl}
                    className={`kb-docs-search-item${isActiveOption ? ' active' : ''}`}
                    role="option"
                    aria-selected={isActiveOption}
                    tabIndex={-1}
                    onMouseEnter={() => {
                      setActiveSearchIndex(idx);
                    }}
                    onClick={() => {
                      setIsSearchOpen(false);
                      setSearchQuery('');
                      setActiveSearchIndex(-1);
                    }}
                  >
                    <div className="kb-docs-search-item-title">
                      {renderWithBrandNoWrap(res.title, `search-title-${String(idx)}`)}
                      {res.matchedSection && (
                        <>
                          {' > '}
                          {renderWithBrandNoWrap(
                            res.matchedSection.title,
                            `search-sec-${String(idx)}`,
                          )}
                        </>
                      )}
                    </div>
                    <div className="kb-docs-search-item-cat">
                      <span className={`kb-docs-badge-pill kb-badge-${res.category.toLowerCase()}`}>
                        {formatCategoryBadge(res.category)}
                      </span>
                    </div>
                    <div className="kb-docs-search-item-snippet">
                      {renderWithBrandNoWrap(res.snippet, `search-snippet-${String(idx)}`)}
                    </div>
                  </Link>
                );
              })}
            </div>
          )}
        </div>

        <div className="kb-docs-header-tools" data-testid="docs-header-tools">
          <a
            href="/llms.txt"
            target="_blank"
            rel="noopener noreferrer"
            className="kb-docs-llms-txt-link"
            data-testid="docs-llms-txt-link"
          >
            <span aria-hidden="true">&#129302;</span> /llms.txt
          </a>
          <button
            type="button"
            className="kb-docs-copy-prompt-btn"
            data-testid="docs-copy-agent-prompt-btn"
            title="Copy Agent Onboarding Prompt"
            onClick={() => {
              void handleCopyAgentPrompt();
            }}
          >
            <span aria-hidden="true">&#128203;</span> {isCopiedPrompt ? 'Copied!' : 'Copy Agent Prompt'}
          </button>
        </div>
      </header>

      {/* Mobile & Tablet Chapters Slide-Over Drawer */}
      {isMobileChaptersOpen && (
        <>
          <div
            className="kb-docs-mobile-drawer-backdrop"
            data-testid="docs-mobile-drawer-backdrop"
            aria-hidden="true"
            {...mobileDrawerBackdropProps}
          />
          <aside
            ref={mobileChaptersDrawerRef}
            className="kb-docs-mobile-drawer"
            role="dialog"
            aria-modal="true"
            aria-label="Documentation Chapters"
            data-testid="docs-mobile-chapters-drawer"
          >
            <div className="kb-docs-mobile-drawer-header">
              <h2 className="kb-docs-mobile-drawer-title">Chapters</h2>
              <button
                type="button"
                className="kb-docs-mobile-drawer-close"
                data-testid="docs-mobile-drawer-close"
                aria-label="Close chapters drawer"
                onClick={() => {
                  setIsMobileChaptersOpen(false);
                }}
              >
                &#10005;
              </button>
            </div>
            {renderFilterTabs('drawer')}
            <nav
              id="drawer-docs-tabpanel"
              role="tabpanel"
              aria-labelledby={`drawer-docs-tab-${categoryFilter}`}
              className="kb-docs-mobile-drawer-nav"
              aria-label="Mobile Chapters Navigation"
            >
              {filteredCategories.map((cat) => (
                <div key={cat.name} className="kb-docs-cat-group">
                  <div className="kb-docs-cat-title">{cat.name}</div>
                  <ul className="kb-docs-nav-list">
                    {cat.chapters.map((ch) => {
                      const isActive = ch.slug === chapter.slug;
                      return (
                        <li key={ch.slug}>
                          <Link
                            to={`/docs/${ch.slug}`}
                            className={`kb-docs-nav-link ${isActive ? 'active' : ''}`}
                            aria-current={isActive ? 'page' : undefined}
                            onClick={() => {
                              setIsMobileChaptersOpen(false);
                            }}
                          >
                            <span className="kb-docs-nav-link-text">
                              {renderWithBrandNoWrap(stripCategoryPrefix(ch.title), `drawer-${ch.slug}`)}
                            </span>
                            {/* v8 ignore start */}
                            <span
                              className={`kb-docs-badge-pill kb-badge-${ch.category ?? 'informational'}`}
                            >
                              {formatCategoryBadge(ch.category)}
                            </span>
                            {/* v8 ignore stop */}
                          </Link>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              ))}
            </nav>
          </aside>
        </>
      )}

      {/* Main Body Layout */}
      <div className="kb-docs-layout">
        {/* Navigation Sidebar */}
        <nav
          className="kb-docs-sidebar"
          aria-label="Documentation Chapters"
          data-testid="docs-categories-sidebar"
        >
          {renderFilterTabs('sidebar')}
          <div
            id="sidebar-docs-tabpanel"
            role="tabpanel"
            aria-labelledby={`sidebar-docs-tab-${categoryFilter}`}
          >
            {filteredCategories.map((cat) => (
              <div key={cat.name} className="kb-docs-cat-group">
                <div className="kb-docs-cat-title">{cat.name}</div>
                <ul className="kb-docs-nav-list">
                  {cat.chapters.map((ch) => {
                    const isActive = ch.slug === chapter.slug;
                    return (
                      <li key={ch.slug}>
                        <Link
                          to={`/docs/${ch.slug}`}
                          className={`kb-docs-nav-link ${isActive ? 'active' : ''}`}
                          aria-current={isActive ? 'page' : undefined}
                        >
                          <span className="kb-docs-nav-link-text">
                            {renderWithBrandNoWrap(stripCategoryPrefix(ch.title), `sidebar-${ch.slug}`)}
                          </span>
                          {/* v8 ignore start */}
                          <span
                            className={`kb-docs-badge-pill kb-badge-${ch.category ?? 'informational'}`}
                          >
                            {formatCategoryBadge(ch.category)}
                          </span>
                          {/* v8 ignore stop */}
                        </Link>
                      </li>
                    );
                  })}
                </ul>
              </div>
            ))}
          </div>
        </nav>

        {/* Content Area */}
        <main
          id="main"
          tabIndex={-1}
          className="kb-docs-main"
          ref={contentRef}
          data-testid="docs-main-content"
        >
          <div className="kb-docs-content-wrapper">
            <div className="kb-docs-meta-bar" data-testid="docs-meta-bar">
              <span
                className={`kb-docs-badge-pill kb-badge-${chapter.category}`}
                data-testid="docs-category-badge"
              >
                {formatCategoryBadge(chapter.category)}
              </span>
              <span className="kb-docs-meta-track">{chapter.track}</span>
              {chapter.subtrack &&
                chapter.subtrack.trim().toLowerCase() !== chapter.track.trim().toLowerCase() && (
                  <span className="kb-docs-meta-subtrack">{chapter.subtrack}</span>
                )}
              <span className="kb-docs-meta-audience">{chapter.audience}</span>
              <span className="kb-docs-meta-order">
                Chapter {chapter.order} of {WIKI_CHAPTERS.length}
              </span>
            </div>

            <DocMarkdownViewer
              content={chapter.content}
              testId="docs-markdown-viewer"
              activeAnchor={activeAnchor}
              eagerFirstImage
              onNavigateSection={(secId) => {
                void navigate(`/docs/${chapter.slug}#${secId}`);
                scrollToAnchor(secId);
              }}
              onNavigateDoc={(href) => {
                void navigate(href);
              }}
            />

            {/* Pagination Controls */}
            <nav className="kb-docs-pagination" aria-label="Chapter Pagination">
              {prevChapter ? (
                <Link
                  to={`/docs/${prevChapter.slug}`}
                  className="kb-docs-pager-btn"
                  data-testid="docs-prev-chapter"
                >
                  <span className="kb-docs-pager-label">&larr; Previous Chapter</span>
                  <span className="kb-docs-pager-title">
                    {renderWithBrandNoWrap(stripCategoryPrefix(prevChapter.title), `prev-${prevChapter.slug}`)}
                  </span>
                </Link>
              ) : (
                <div />
              )}

              {nextChapter ? (
                <Link
                  to={`/docs/${nextChapter.slug}`}
                  className="kb-docs-pager-btn"
                  data-testid="docs-next-chapter"
                >
                  <span className="kb-docs-pager-label">Next Chapter &rarr;</span>
                  <span className="kb-docs-pager-title">
                    {renderWithBrandNoWrap(stripCategoryPrefix(nextChapter.title), `next-${nextChapter.slug}`)}
                  </span>
                </Link>
              ) : (
                <div />
              )}
            </nav>
            <div
              ref={wikiReadSentinelRef}
              className="kb-read-sentinel"
              aria-hidden="true"
              data-testid="wiki-read-sentinel"
            />
          </div>
        </main>

        {/* Right Section TOC Rail */}
        {chapter.sections.length > 0 && (
          <aside
            className="kb-docs-toc-rail"
            aria-label="On this page"
            data-testid="docs-toc-rail"
          >
            <div className="kb-docs-toc-title">On This Page</div>
            <ul className="kb-docs-toc-list">
              {chapter.sections.map((sec, secIdx) => (
                <li
                  key={`${sec.id}-${String(secIdx)}`}
                  className={`kb-docs-toc-item level-${String(sec.level)}`}
                >
                  <a
                    href={`#${sec.id}`}
                    className={`kb-docs-toc-link ${activeAnchor === sec.id ? 'active' : ''}`}
                    onClick={(e) => {
                      e.preventDefault();
                      void navigate(`/docs/${chapter.slug}#${sec.id}`);
                      scrollToAnchor(sec.id);
                    }}
                  >
                    {renderWithBrandNoWrap(sec.title.replace(/`/g, ''), `toc-${String(secIdx)}`)}
                  </a>
                </li>
              ))}
            </ul>
          </aside>
        )}
      </div>
    </div>
  );
}
