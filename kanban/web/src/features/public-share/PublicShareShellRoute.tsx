// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Isolated Unauthenticated Public Share Viewer Shell (`/share/:token/*`, KAN-605).
 *
 * Mounted outside `<RootShellLayout />` and `<ProjectRouteContainer />`:
 * - Zero Sidebar, Workspace/Project switchers, `+ New Issue`, `Cmd+K`, Notifications, or user menu.
 * - Zero calls to `/login`, `/api/v1/auth/me`, `/api/v1/workspaces`, or `/ws`.
 * - Fetches `GET /api/v1/public/shares/:token` and redirects via `replace` to `default_view`
 *   when no view segment is supplied or when visiting an unchecked view.
 * - Renders strictly read-only views (`draggable={false}`, zero mutation controls) and
 *   `PublicIssueDrawer` for `?peek=ISSUE-KEY`.
 */

import React, { useCallback, useEffect, useMemo, useState, type JSX } from 'react';
import { Navigate, useNavigate, useParams, useSearchParams } from 'react-router';
import { EntityAvatar } from '../../components/entity/EntityAvatar';
import { formatDocumentTitle, useDocumentTitle } from '../../app/documentTitle';
import { useTheme, type Theme } from '../../theme/ThemeProvider';
import { SafeMarkdownPreview } from '../activity/SafeMarkdownPreview';
import { CfdAreaChart } from '../analytics/charts/CfdAreaChart';
import { CycleTimeScatterChart } from '../analytics/charts/CycleTimeScatterChart';
import { AgingWipChart } from '../analytics/charts/AgingWipChart';
import { MonteCarloForecastCard } from '../analytics/charts/MonteCarloForecastCard';
import {
  buildPublicShareAttachmentUrl,
  fetchPublicShareAnalytics,
  fetchPublicShareCycles,
  fetchPublicShareDocs,
  fetchPublicShareIssues,
  fetchPublicShareManifest,
  fetchPublicShareModules,
  fetchPublicShareStickies,
  fetchPublicShareViews,
  getPublicViewShortLabel,
  PublicShareHttpError,
  resolvePublicViewKeyFromSegment,
  type PublicShareAnalyticsResponse,
  type PublicShareCycle,
  type PublicShareDoc,
  type PublicShareIssueSummary,
  type PublicShareManifestResponse,
  type PublicShareModule,
  type PublicShareSavedView,
  type PublicShareSticky,
  type PublicShareViewKey,
} from './publicShareApi';
import { PublicIssueDrawer } from './PublicIssueDrawer';
import { PublicShareUnavailableView } from './PublicShareUnavailableView';
import './PublicShareShellRoute.css';

const THEME_OPTIONS: readonly { readonly id: Theme; readonly label: string; readonly icon: string }[] =
  [
    { id: 'light', label: 'Light', icon: '☀️' },
    { id: 'dark', label: 'Dark', icon: '🌙' },
    { id: 'system', label: 'System', icon: '💻' },
  ] as const;

const ISSUE_BEARING_VIEWS: ReadonlySet<PublicShareViewKey> = new Set([
  'list',
  'board',
  'table',
  'calendar',
  'timeline',
  'cycles',
  'modules',
  'saved_views',
]);

function normalizeStatePillClass(group: string): string {
  const clean = group.toLowerCase();
  if (
    clean === 'backlog' ||
    clean === 'unstarted' ||
    clean === 'started' ||
    clean === 'completed' ||
    clean === 'cancelled'
  ) {
    return `kb-public-state-pill--${clean}`;
  }
  return 'kb-public-state-pill--unstarted';
}

function normalizeStickyColorClass(token: string): string {
  const clean = token.toLowerCase();
  const allowed = new Set([
    'amber',
    'mint',
    'sky',
    'lavender',
    'coral',
    'slate',
    'yellow',
    'green',
    'blue',
    'purple',
    'orange',
    'pink',
  ]);
  return allowed.has(clean) ? `kb-public-sticky--${clean}` : 'kb-public-sticky--amber';
}

function formatShortDate(iso: string | null | undefined): string {
  if (!iso) return 'TBD';
  const parsed = new Date(iso);
  /* v8 ignore next */
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}

function SafeThemeControl(): JSX.Element {
  let theme: Theme = 'system';
  let setTheme: (next: Theme) => void = () => undefined;

  try {
    const ctx = useTheme();
    theme = ctx.theme;
    setTheme = ctx.setTheme;
  } catch {
    // Graceful fallback when unit tested outside ThemeProvider
  }

  return (
    <div
      className="kb-public-theme-group"
      role="group"
      aria-label="Theme preference"
      data-testid="public-share-theme-toggle"
    >
      {THEME_OPTIONS.map((opt) => {
        const isActive = theme === opt.id;
        return (
          <button
            key={opt.id}
            type="button"
            aria-pressed={isActive}
            data-testid={`public-theme-${opt.id}`}
            className={`kb-public-theme-btn ${isActive ? 'kb-public-theme-btn--active' : ''}`}
            onClick={() => {
              setTheme(opt.id);
            }}
          >
            <span aria-hidden="true">{opt.icon}</span>
            <span className="kb-public-theme-btn__label">{opt.label}</span>
          </button>
        );
      })}
    </div>
  );
}

interface PublicViewSwitcherProps {
  readonly views: readonly PublicShareViewKey[];
  readonly activeView: PublicShareViewKey;
  readonly onSelect: (view: PublicShareViewKey) => void;
}

export function PublicViewSwitcher({
  views,
  activeView,
  onSelect,
}: PublicViewSwitcherProps): JSX.Element | null {
  // Hide switcher cleanly when only 1 view is enabled
  if (views.length <= 1) {
    return null;
  }

  return (
    <div className="kb-public-switcher" data-testid="public-view-switcher">
      <nav className="kb-public-switcher__desktop" aria-label="Shared project views">
        {views.map((viewKey) => {
          const isSelected = viewKey === activeView;
          return (
            <button
              key={viewKey}
              type="button"
              aria-current={isSelected ? 'page' : undefined}
              data-testid={`public-view-tab-${viewKey}`}
              className={`kb-public-switcher__btn ${
                isSelected ? 'kb-public-switcher__btn--active' : ''
              }`}
              onClick={() => {
                onSelect(viewKey);
              }}
            >
              {getPublicViewShortLabel(viewKey)}
            </button>
          );
        })}
      </nav>

      <label className="kb-public-switcher__mobile">
        <span className="kb-visually-hidden">Switch shared view</span>
        <select
          className="kb-public-switcher__select"
          aria-label="Switch shared view"
          data-testid="public-view-select"
          value={activeView}
          onChange={(e) => {
            onSelect(e.target.value as PublicShareViewKey);
          }}
        >
          {views.map((viewKey) => (
            <option key={viewKey} value={viewKey}>
              {getPublicViewShortLabel(viewKey)}
            </option>
          ))}
        </select>
      </label>
    </div>
  );
}

export function PublicShareShellRoute(): JSX.Element {
  const { token = '', '*': wildcard = '' } = useParams<{ token?: string; '*'?: string }>();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();

  const [manifest, setManifest] = useState<PublicShareManifestResponse | null>(null);
  const [manifestStatus, setManifestStatus] = useState<'loading' | 'ready' | 'unavailable'>(
    'loading',
  );

  const [issues, setIssues] = useState<PublicShareIssueSummary[]>([]);
  const [issuesLoading, setIssuesLoading] = useState<boolean>(false);

  const [cycles, setCycles] = useState<PublicShareCycle[]>([]);
  const [modules, setModules] = useState<PublicShareModule[]>([]);
  const [docs, setDocs] = useState<PublicShareDoc[]>([]);
  const [stickies, setStickies] = useState<PublicShareSticky[]>([]);
  const [savedViews, setSavedViews] = useState<PublicShareSavedView[]>([]);
  const [analytics, setAnalytics] = useState<PublicShareAnalyticsResponse | null>(null);
  const [sectionLoading, setSectionLoading] = useState<boolean>(false);

  // Interactive read-only filters (client-side only)
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [stateFilter, setStateFilter] = useState<string>('all');
  const [selectedDocId, setSelectedDocId] = useState<string | null>(null);
  const [selectedPageId, setSelectedPageId] = useState<string | null>(null);
  const [selectedSavedViewId, setSelectedSavedViewId] = useState<string | null>(null);
  const [calendarOffsetMonths, setCalendarOffsetMonths] = useState<number>(0);

  const rawSegment = wildcard.split('/').find(Boolean) ?? '';
  const requestedView = resolvePublicViewKeyFromSegment(rawSegment);
  const peekIssueKey = searchParams.get('peek');

  /* v8 ignore next 4 */
  const [prevToken, setPrevToken] = useState<string>(token);
  if (prevToken !== token) {
    setPrevToken(token);
    setManifestStatus(token ? 'loading' : 'unavailable');
  }

  // Load bootstrap manifest
  useEffect(() => {
    /* v8 ignore next */
    if (!token) return;
    const controller = new AbortController();

    void (async () => {
      try {
        const res = await fetchPublicShareManifest(token, controller.signal);
        /* v8 ignore next */
        if (!controller.signal.aborted) {
          setManifest(res);
          setManifestStatus('ready');
        }
      } catch {
        /* v8 ignore next */
        if (!controller.signal.aborted) {
          setManifestStatus('unavailable');
        }
      }
    })();

    return () => {
      controller.abort();
    };
  }, [token]);

  const activeView: PublicShareViewKey | null = useMemo(() => {
    if (!manifest) return null;
    if (requestedView && manifest.shared_views.includes(requestedView)) {
      return requestedView;
    }
    return null;
  }, [manifest, requestedView]);

  const titleParts = manifest
    ? [manifest.project.name, activeView ? getPublicViewShortLabel(activeView) : 'Public Share']
    : ['Public Share'];
  useDocumentTitle(formatDocumentTitle(titleParts));

  const handleShareRevoked = useCallback(() => {
    setManifestStatus('unavailable');
  }, []);

  const resolveAttachmentUrl = useCallback(
    (attachmentId: string) => buildPublicShareAttachmentUrl(token, attachmentId),
    [token],
  );

  // Fetch issues whenever activeView is issue-bearing
  useEffect(() => {
    if (manifestStatus !== 'ready' || !manifest || !activeView) return;
    if (!ISSUE_BEARING_VIEWS.has(activeView)) return;

    const controller = new AbortController();
    void (async () => {
      try {
        setIssuesLoading(true);
        const res = await fetchPublicShareIssues(token, { limit: 200 }, controller.signal);
        /* v8 ignore next */
        if (!controller.signal.aborted) {
          setIssues(res.items);
          setIssuesLoading(false);
        }
      } catch (err: unknown) {
        /* v8 ignore next */
        if (controller.signal.aborted) return;
        setIssuesLoading(false);
        /* v8 ignore next */
        if (err instanceof PublicShareHttpError && err.status === 404) {
          setManifestStatus('unavailable');
        }
      }
    })();

    return () => {
      controller.abort();
    };
  }, [manifestStatus, manifest, activeView, token]);

  // Fetch secondary view datasets on demand
  useEffect(() => {
    if (manifestStatus !== 'ready' || !manifest || !activeView) return;
    const controller = new AbortController();

    const loadSecondary = async (): Promise<void> => {
      if (activeView === 'cycles') {
        setSectionLoading(true);
        const res = await fetchPublicShareCycles(token, controller.signal);
        /* v8 ignore next */
        if (!controller.signal.aborted) setCycles(res.items);
      } else if (activeView === 'modules') {
        setSectionLoading(true);
        const res = await fetchPublicShareModules(token, controller.signal);
        /* v8 ignore next */
        if (!controller.signal.aborted) setModules(res.items);
      } else if (activeView === 'project_docs') {
        setSectionLoading(true);
        const res = await fetchPublicShareDocs(token, controller.signal);
        /* v8 ignore next */
        if (!controller.signal.aborted) {
          setDocs(res.items);
          setSelectedDocId((prev) => prev ?? res.items[0]?.id ?? null);
        }
      } else if (activeView === 'project_stickies') {
        setSectionLoading(true);
        const res = await fetchPublicShareStickies(token, controller.signal);
        /* v8 ignore next */
        if (!controller.signal.aborted) setStickies(res.items);
      } else if (activeView === 'saved_views') {
        setSectionLoading(true);
        const res = await fetchPublicShareViews(token, controller.signal);
        /* v8 ignore next */
        if (!controller.signal.aborted) {
          setSavedViews(res.items);
          setSelectedSavedViewId((prev) => prev ?? res.items[0]?.id ?? null);
        }
      } else if (activeView === 'analytics') {
        setSectionLoading(true);
        const res = await fetchPublicShareAnalytics(token, controller.signal);
        /* v8 ignore next */
        if (!controller.signal.aborted) setAnalytics(res);
      }
      /* v8 ignore next */
      if (!controller.signal.aborted) {
        setSectionLoading(false);
      }
    };

    void loadSecondary().catch((err: unknown) => {
      /* v8 ignore next */
      if (controller.signal.aborted) return;
      setSectionLoading(false);
      /* v8 ignore next */
      if (err instanceof PublicShareHttpError && err.status === 404) {
        setManifestStatus('unavailable');
      }
    });

    return () => {
      controller.abort();
    };
  }, [manifestStatus, manifest, activeView, token]);

  const openPeek = useCallback(
    (issueKey: string) => {
      const next = new URLSearchParams(searchParams);
      next.set('peek', issueKey);
      setSearchParams(next);
    },
    [searchParams, setSearchParams],
  );

  const closePeek = useCallback(() => {
    const next = new URLSearchParams(searchParams);
    next.delete('peek');
    setSearchParams(next);
  }, [searchParams, setSearchParams]);

  const handleSwitchView = useCallback(
    (nextView: PublicShareViewKey) => {
      const qs = searchParams.toString();
      void navigate(
        `/share/${encodeURIComponent(token)}/${nextView}${qs ? `?${qs}` : ''}`,
      );
    },
    [navigate, searchParams, token],
  );

  const filteredIssues = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return issues.filter((issue) => {
      if (stateFilter !== 'all' && issue.state.id !== stateFilter) {
        return false;
      }
      if (q.length > 0) {
        const hay = `${issue.key} ${issue.summary}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [issues, searchQuery, stateFilter]);

  const peekInitialIssue = useMemo(
    () => (peekIssueKey ? issues.find((i) => i.key === peekIssueKey) ?? null : null),
    [issues, peekIssueKey],
  );

  if (manifestStatus === 'unavailable') {
    return <PublicShareUnavailableView />;
  }

  if (manifestStatus === 'loading' || !manifest) {
    return (
      <div className="kb-public-shell" data-testid="public-share-loading">
        <div className="kb-public-loading-state">Loading public project view...</div>
      </div>
    );
  }

  // Redirect cleanly to default_view when visiting /share/:token or an unchecked view
  if (!activeView) {
    const qs = searchParams.toString();
    const target = `/share/${encodeURIComponent(token)}/${manifest.default_view}${qs ? `?${qs}` : ''}`;
    return <Navigate to={target} replace />;
  }

  const { project, metadata_policy: policy } = manifest;

  const renderIssueCardMeta = (issue: PublicShareIssueSummary) => (
    <div className="kb-public-card__meta">
      {policy.show_fields && (
        <span className="kb-public-card__priority">
          {issue.priority.emoji ? `${issue.priority.emoji} ` : ''}
          {issue.priority.label}
        </span>
      )}
      {policy.show_fields &&
        issue.labels.slice(0, 3).map((lbl) => (
          <span key={lbl.id} className="kb-public-card__label">
            {lbl.name}
          </span>
        ))}
      {policy.show_fields && issue.due_date && (
        <span className="kb-public-card__due">Due {formatShortDate(issue.due_date)}</span>
      )}
      {policy.show_assignees &&
        issue.assignees.slice(0, 2).map((assignee, idx) => (
          <span
            key={`${assignee.display_name}-${String(idx)}`}
            className="kb-public-card__assignee"
          >
            {assignee.display_name}
          </span>
        ))}
    </div>
  );

  const renderBoardView = () => {
    const orderedStates = [...project.workflow_states].sort((a, b) => a.sort_order - b.sort_order);
    return (
      <div className="kb-public-board" data-testid="public-board-view">
        {orderedStates.map((st) => {
          const colIssues = filteredIssues.filter((i) => i.state.id === st.id);
          return (
            <section
              key={st.id}
              className="kb-public-board__column"
              data-testid={`public-board-col-${st.id}`}
              aria-label={st.name}
            >
              <header className="kb-public-board__col-header">
                <span className={`kb-public-state-pill ${normalizeStatePillClass(st.state_group)}`}>
                  {st.emoji ? `${st.emoji} ` : ''}
                  {st.name}
                </span>
                <span className="kb-public-board__col-count">{colIssues.length}</span>
              </header>
              <div className="kb-public-board__cards">
                {colIssues.length === 0 ? (
                  <p className="kb-public-board__empty">No work items</p>
                ) : (
                  colIssues.map((issue) => (
                    <article
                      key={issue.key}
                      draggable={false}
                      className="kb-public-card"
                      data-testid={`public-board-card-${issue.key}`}
                    >
                      <button
                        type="button"
                        draggable={false}
                        className="kb-public-card__trigger"
                        onClick={() => {
                          openPeek(issue.key);
                        }}
                      >
                        <span className="kb-public-card__key">{issue.key}</span>
                        <span className="kb-public-card__summary">{issue.summary}</span>
                        {renderIssueCardMeta(issue)}
                      </button>
                    </article>
                  ))
                )}
              </div>
            </section>
          );
        })}
      </div>
    );
  };

  const renderListView = () => (
    <div className="kb-public-list-wrap" data-testid="public-list-view">
      <div className="kb-public-filter-bar">
        <label htmlFor="public-issue-search" className="kb-visually-hidden">
          Filter shared work items
        </label>
        <input
          id="public-issue-search"
          type="search"
          className="kb-input kb-public-filter-input"
          data-testid="public-issue-search-input"
          placeholder="Filter by key or summary..."
          value={searchQuery}
          onChange={(e) => {
            setSearchQuery(e.target.value);
          }}
        />
        <label htmlFor="public-state-filter" className="kb-visually-hidden">
          Filter by workflow state
        </label>
        <select
          id="public-state-filter"
          className="kb-select"
          data-testid="public-state-filter-select"
          value={stateFilter}
          onChange={(e) => {
            setStateFilter(e.target.value);
          }}
        >
          <option value="all">All states ({issues.length})</option>
          {project.workflow_states.map((st) => (
            <option key={st.id} value={st.id}>
              {st.name}
            </option>
          ))}
        </select>
      </div>

      {filteredIssues.length === 0 ? (
        <div className="kb-public-empty-state">No matching work items in this shared view.</div>
      ) : (
        <ul className="kb-public-issue-list">
          {filteredIssues.map((issue) => (
            <li key={issue.key} className="kb-public-issue-list__item" draggable={false}>
              <button
                type="button"
                draggable={false}
                className="kb-public-issue-row"
                data-testid={`public-list-row-${issue.key}`}
                onClick={() => {
                  openPeek(issue.key);
                }}
              >
                <span className="kb-public-issue-row__key">{issue.key}</span>
                <span className="kb-public-issue-row__summary">{issue.summary}</span>
                <span
                  className={`kb-public-state-pill ${normalizeStatePillClass(issue.state.state_group)}`}
                >
                  {issue.state.emoji ? `${issue.state.emoji} ` : ''}
                  {issue.state.name}
                </span>
                {policy.show_fields && (
                  <span className="kb-public-card__priority">
                    {issue.priority.emoji ? `${issue.priority.emoji} ` : ''}
                    {issue.priority.label}
                  </span>
                )}
                {policy.show_assignees && issue.assignees.length > 0 && (
                  <span className="kb-public-card__assignee">
                    {issue.assignees.map((a) => a.display_name).join(', ')}
                  </span>
                )}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );

  const renderTableView = () => (
    <div className="kb-public-table-card" data-testid="public-table-view">
      {filteredIssues.length === 0 ? (
        <div className="kb-public-empty-state">No work items in this shared table.</div>
      ) : (
        <div className="kb-public-table-scroll">
          <table className="kb-public-table">
            <thead>
              <tr>
                <th>Key</th>
                <th>Summary</th>
                <th>State</th>
                {policy.show_fields && <th>Priority</th>}
                {policy.show_fields && <th>Due Date</th>}
                {policy.show_assignees && <th>Assignees</th>}
              </tr>
            </thead>
            <tbody>
              {filteredIssues.map((issue) => (
                <tr key={issue.key} draggable={false}>
                  <td data-label="Key">
                    <button
                      type="button"
                      className="kb-public-table-link"
                      data-testid={`public-table-row-${issue.key}`}
                      onClick={() => {
                        openPeek(issue.key);
                      }}
                    >
                      {issue.key}
                    </button>
                  </td>
                  <td data-label="Summary">{issue.summary}</td>
                  <td data-label="State">
                    <span
                      className={`kb-public-state-pill ${normalizeStatePillClass(issue.state.state_group)}`}
                    >
                      {issue.state.name}
                    </span>
                  </td>
                  {policy.show_fields && (
                    <td data-label="Priority">
                      {issue.priority.emoji ? `${issue.priority.emoji} ` : ''}
                      {issue.priority.label}
                    </td>
                  )}
                  {policy.show_fields && (
                    <td data-label="Due Date">{formatShortDate(issue.due_date)}</td>
                  )}
                  {policy.show_assignees && (
                    <td data-label="Assignees">
                      {issue.assignees.length > 0
                        ? issue.assignees.map((a) => a.display_name).join(', ')
                        : 'Unassigned'}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );

  const renderCalendarView = () => {
    const baseDate = new Date();
    const target = new Date(baseDate.getFullYear(), baseDate.getMonth() + calendarOffsetMonths, 1);
    const monthLabel = target.toLocaleDateString(undefined, { month: 'long', year: 'numeric' });
    const year = target.getFullYear();
    const month = target.getMonth();
    const daysInMonth = new Date(year, month + 1, 0).getDate();
    const scheduledMap = new Map<number, PublicShareIssueSummary[]>();
    const unscheduled: PublicShareIssueSummary[] = [];

    for (const issue of filteredIssues) {
      const dateStr = issue.due_date ?? issue.start_date;
      if (!dateStr) {
        unscheduled.push(issue);
        continue;
      }
      const d = new Date(`${dateStr}T00:00:00`);
      if (d.getFullYear() === year && d.getMonth() === month) {
        const dayNum = d.getDate();
        const existing = scheduledMap.get(dayNum) ?? [];
        existing.push(issue);
        scheduledMap.set(dayNum, existing);
      }
    }

    return (
      <div className="kb-public-calendar" data-testid="public-calendar-view">
        <div className="kb-public-calendar__header">
          <h2 className="kb-public-section-heading">{monthLabel}</h2>
          <div className="kb-public-calendar__controls">
            <button
              type="button"
              className="kb-btn kb-btn-secondary"
              onClick={() => {
                setCalendarOffsetMonths((m) => m - 1);
              }}
            >
              Prev
            </button>
            <button
              type="button"
              className="kb-btn kb-btn-secondary"
              onClick={() => {
                setCalendarOffsetMonths(0);
              }}
            >
              Today
            </button>
            <button
              type="button"
              className="kb-btn kb-btn-secondary"
              onClick={() => {
                setCalendarOffsetMonths((m) => m + 1);
              }}
            >
              Next
            </button>
          </div>
        </div>
        <div className="kb-public-calendar__grid">
          {Array.from({ length: daysInMonth }, (_, idx) => {
            const day = idx + 1;
            const dayIssues = scheduledMap.get(day) ?? [];
            return (
              <div key={day} className="kb-public-calendar__cell">
                <span className="kb-public-calendar__day">{day}</span>
                {dayIssues.map((issue) => (
                  <button
                    key={issue.key}
                    type="button"
                    className="kb-public-calendar__chip"
                    onClick={() => {
                      openPeek(issue.key);
                    }}
                  >
                    {issue.key}: {issue.summary}
                  </button>
                ))}
              </div>
            );
          })}
        </div>
        {unscheduled.length > 0 && (
          <div className="kb-public-unscheduled">
            <h3 className="kb-public-subheading">Unscheduled ({unscheduled.length})</h3>
            <div className="kb-public-unscheduled__list">
              {unscheduled.map((issue) => (
                <button
                  key={issue.key}
                  type="button"
                  className="kb-public-calendar__chip"
                  onClick={() => {
                    openPeek(issue.key);
                  }}
                >
                  {issue.key}: {issue.summary}
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    );
  };

  const renderTimelineView = () => (
    <div className="kb-public-timeline" data-testid="public-timeline-view">
      {filteredIssues.length === 0 ? (
        <div className="kb-public-empty-state">No work items to display on timeline.</div>
      ) : (
        <ul className="kb-public-timeline__list">
          {filteredIssues.map((issue) => (
            <li key={issue.key} className="kb-public-timeline__item">
              <button
                type="button"
                className="kb-public-timeline__row"
                onClick={() => {
                  openPeek(issue.key);
                }}
              >
                <span className="kb-public-issue-row__key">{issue.key}</span>
                <span className="kb-public-issue-row__summary">{issue.summary}</span>
                <span className="kb-public-timeline__dates">
                  {formatShortDate(issue.start_date)} -&gt; {formatShortDate(issue.due_date)}
                </span>
                <span
                  className={`kb-public-state-pill ${normalizeStatePillClass(issue.state.state_group)}`}
                >
                  {issue.state.name}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );

  const renderCyclesView = () => (
    <div className="kb-public-cards-grid" data-testid="public-cycles-view">
      {cycles.length === 0 ? (
        <div className="kb-public-empty-state">No sprint cycles available in this project.</div>
      ) : (
        cycles.map((cyc) => (
          <article key={cyc.id} className="kb-public-info-card">
            <div className="kb-public-info-card__header">
              <h3 className="kb-public-info-card__title">{cyc.name}</h3>
              <span className="kb-public-info-card__badge">{cyc.status}</span>
            </div>
            <p className="kb-public-info-card__meta">
              {formatShortDate(cyc.start_date)} -&gt; {formatShortDate(cyc.end_date)}
            </p>
            <p className="kb-public-info-card__meta">
              {cyc.completed_count} / {cyc.issue_count} completed
            </p>
          </article>
        ))
      )}
    </div>
  );

  const renderModulesView = () => (
    <div className="kb-public-cards-grid" data-testid="public-modules-view">
      {modules.length === 0 ? (
        <div className="kb-public-empty-state">No modules available in this project.</div>
      ) : (
        modules.map((mod) => (
          <article key={mod.id} className="kb-public-info-card">
            <div className="kb-public-info-card__header">
              <h3 className="kb-public-info-card__title">{mod.name}</h3>
              <span className="kb-public-info-card__badge">{mod.status}</span>
            </div>
            <p className="kb-public-info-card__meta">
              {formatShortDate(mod.start_date)} -&gt; {formatShortDate(mod.target_date)}
              {mod.lead_display_name ? ` | Lead: ${mod.lead_display_name}` : ''}
            </p>
            <p className="kb-public-info-card__meta">
              {mod.completed_count} / {mod.issue_count} completed
            </p>
            {policy.show_descriptions && mod.description_markdown && (
              <SafeMarkdownPreview
                markdown={mod.description_markdown}
                className="kb-public-drawer__markdown"
                disableMedia={!policy.show_attachments}
                resolveAttachmentUrl={policy.show_attachments ? resolveAttachmentUrl : undefined}
              />
            )}
          </article>
        ))
      )}
    </div>
  );

  const renderDocsView = () => {
    const activeDoc = docs.find((d) => d.id === selectedDocId) ?? docs[0] ?? null;
    const activePage = activeDoc?.pages.find((p) => p.id === selectedPageId) ?? null;
    const displayTitle = activePage ? activePage.title : (activeDoc?.title ?? '');
    const displayMarkdown = activePage ? activePage.body_markdown : (activeDoc?.body_markdown ?? '');

    return (
      <div className="kb-public-docs" data-testid="public-docs-view">
        {docs.length === 0 ? (
          <div className="kb-public-empty-state">No shared project documentation pages yet.</div>
        ) : (
          <div className="kb-public-docs__layout">
            <nav className="kb-public-docs__nav" aria-label="Shared documentation">
              {docs.map((doc) => (
                <div key={doc.id} className="kb-public-docs__group">
                  <button
                    type="button"
                    className={`kb-public-docs__item ${
                      activeDoc?.id === doc.id && !activePage ? 'kb-public-docs__item--active' : ''
                    }`}
                    onClick={() => {
                      setSelectedDocId(doc.id);
                      setSelectedPageId(null);
                    }}
                  >
                    📄 {doc.title}
                  </button>
                  {doc.pages.map((page) => (
                    <button
                      key={page.id}
                      type="button"
                      className={`kb-public-docs__subitem ${
                        activePage?.id === page.id ? 'kb-public-docs__item--active' : ''
                      }`}
                      onClick={() => {
                        setSelectedDocId(doc.id);
                        setSelectedPageId(page.id);
                      }}
                    >
                      {page.title}
                    </button>
                  ))}
                </div>
              ))}
            </nav>
            <article className="kb-public-docs__body">
              <h2 className="kb-public-section-heading">{displayTitle}</h2>
              <SafeMarkdownPreview
                markdown={displayMarkdown}
                className="kb-public-drawer__markdown"
                disableMedia={!policy.show_attachments}
                resolveAttachmentUrl={policy.show_attachments ? resolveAttachmentUrl : undefined}
              />
            </article>
          </div>
        )}
      </div>
    );
  };

  const renderStickiesView = () => (
    <div className="kb-public-stickies-grid" data-testid="public-stickies-view">
      {stickies.length === 0 ? (
        <div className="kb-public-empty-state">No project stickies in this shared view.</div>
      ) : (
        stickies.map((sticky) => (
          <article
            key={sticky.id}
            className={`kb-public-sticky-card ${normalizeStickyColorClass(sticky.color_token)}`}
          >
            <h3 className="kb-public-sticky-card__title">{sticky.title}</h3>
            <SafeMarkdownPreview
              markdown={sticky.body_markdown}
              className="kb-public-sticky-card__body"
              disableMedia={!policy.show_attachments}
              resolveAttachmentUrl={policy.show_attachments ? resolveAttachmentUrl : undefined}
            />
          </article>
        ))
      )}
    </div>
  );

  const renderAnalyticsView = () => (
    <div className="kb-public-analytics" data-testid="public-analytics-view">
      {!analytics ? (
        <div className="kb-public-empty-state">No flow analytics data available yet.</div>
      ) : (
        <>
          <div className="kb-public-kpi-grid">
            <div className="kb-public-kpi-card">
              <span className="kb-public-kpi-card__label">Throughput</span>
              <strong className="kb-public-kpi-card__value">
                {analytics.monte_carlo.average_daily_throughput.toFixed(1)} issues/day
              </strong>
              <span className="kb-public-kpi-card__sub">
                {analytics.cycle_lead_time.total_completed_in_window} completed ({analytics.window_days}d)
              </span>
            </div>
            <div className="kb-public-kpi-card">
              <span className="kb-public-kpi-card__label">Cycle Time (P50 / P85)</span>
              <strong className="kb-public-kpi-card__value">
                {analytics.cycle_lead_time.cycle_time_percentiles.p50}d /{' '}
                {analytics.cycle_lead_time.cycle_time_percentiles.p85}d
              </strong>
              <span className="kb-public-kpi-card__sub">
                Lead Time P50: {analytics.cycle_lead_time.lead_time_percentiles.p50}d
              </span>
            </div>
            <div className="kb-public-kpi-card">
              <span className="kb-public-kpi-card__label">Active WIP</span>
              <strong className="kb-public-kpi-card__value">
                {analytics.aging_wip.total_active_wip} in progress
              </strong>
              <span className="kb-public-kpi-card__sub">Read-only flow telemetry</span>
            </div>
          </div>
          <CfdAreaChart points={analytics.cfd.points} states={analytics.cfd.states} />
          <div className="kb-public-analytics-grid">
            <CycleTimeScatterChart
              points={analytics.cycle_lead_time.points.map((pt) => ({
                issue_id: pt.issue_key,
                issue_key: pt.issue_key,
                title: pt.title,
                completed_at: pt.completed_at,
                cycle_time_days: pt.cycle_time_days,
                lead_time_days: pt.lead_time_days,
              }))}
              cycleTimePercentiles={analytics.cycle_lead_time.cycle_time_percentiles}
              leadTimePercentiles={analytics.cycle_lead_time.lead_time_percentiles}
              totalCompleted={analytics.cycle_lead_time.total_completed_in_window}
            />
            <AgingWipChart
              activeIssues={analytics.aging_wip.active_issues.map((ai) => ({
                issue_id: ai.issue_key,
                issue_key: ai.issue_key,
                title: ai.title,
                state_id:
                  project.workflow_states.find((s) => s.name === ai.state_name)?.id ??
                  ai.state_name,
                state_name: ai.state_name,
                state_color_hex: ai.state_color_hex,
                age_in_current_state_hours: ai.age_in_current_state_hours,
                total_wip_hours: ai.total_wip_hours,
                state_entered_at: ai.state_entered_at,
                first_started_at: ai.first_started_at,
              }))}
              columnThresholds={analytics.aging_wip.column_thresholds}
              totalActiveWip={analytics.aging_wip.total_active_wip}
            />
            <MonteCarloForecastCard forecast={analytics.monte_carlo} />
          </div>
        </>
      )}
    </div>
  );

  const renderSavedViewsView = () => {
    const selected = savedViews.find((v) => v.id === selectedSavedViewId) ?? savedViews[0] ?? null;
    return (
      <div className="kb-public-saved-views" data-testid="public-saved-views">
        {savedViews.length === 0 ? (
          <div className="kb-public-empty-state">No public saved views in this project.</div>
        ) : (
          <>
            <div className="kb-public-cards-grid">
              {savedViews.map((sv) => (
                <button
                  key={sv.id}
                  type="button"
                  className={`kb-public-info-card kb-public-info-card--selectable ${
                    selected?.id === sv.id ? 'kb-public-info-card--selected' : ''
                  }`}
                  onClick={() => {
                    setSelectedSavedViewId(sv.id);
                  }}
                >
                  <div className="kb-public-info-card__header">
                    <span className="kb-public-info-card__title">{sv.name}</span>
                    <span className="kb-public-info-card__badge">{sv.layout}</span>
                  </div>
                  {sv.summary_markdown && (
                    <p className="kb-public-info-card__meta">{sv.summary_markdown}</p>
                  )}
                </button>
              ))}
            </div>
            {selected && (
              <div className="kb-public-saved-views__preview">
                <h3 className="kb-public-subheading">
                  {selected.name} ({filteredIssues.length} items)
                </h3>
                {renderListView()}
              </div>
            )}
          </>
        )}
      </div>
    );
  };

  return (
    <div className="kb-public-shell" data-testid="public-share-shell">
      <header className="kb-public-header" data-testid="public-share-header">
        <div className="kb-public-header__left">
          <span className="kb-public-header__brand" data-testid="public-share-brand">
            👍kanban
          </span>
          <span className="kb-public-header__sep" aria-hidden="true">
            /
          </span>
          <div className="kb-public-header__project">
            <EntityAvatar
              name={project.name}
              identifier={project.identifier}
              iconType={project.icon_type}
              iconEmoji={project.icon_emoji}
              iconUrl={project.icon_url}
              size="sm"
              testId="public-share-project-avatar"
            />
            <h1 className="kb-public-header__project-name" data-testid="public-share-project-name">
              {project.name}
            </h1>
            <span className="kb-public-header__project-key" data-testid="public-share-project-key">
              {project.identifier}
            </span>
          </div>
          <span
            className="kb-public-header__readonly-badge"
            data-testid="public-share-readonly-badge"
          >
            👁️ Public Read-Only View
          </span>
        </div>

        <div className="kb-public-header__right">
          <PublicViewSwitcher
            views={manifest.shared_views}
            activeView={activeView}
            onSelect={handleSwitchView}
          />
          <SafeThemeControl />
        </div>
      </header>

      <main className="kb-public-main" id="main" data-testid="public-share-main" tabIndex={0}>
        {issuesLoading || sectionLoading ? (
          <div className="kb-public-loading-state" data-testid="public-share-view-loading">
            Loading {getPublicViewShortLabel(activeView)}...
          </div>
        ) : (
          <>
            {activeView === 'board' && renderBoardView()}
            {activeView === 'list' && renderListView()}
            {activeView === 'table' && renderTableView()}
            {activeView === 'calendar' && renderCalendarView()}
            {activeView === 'timeline' && renderTimelineView()}
            {activeView === 'cycles' && renderCyclesView()}
            {activeView === 'modules' && renderModulesView()}
            {activeView === 'project_docs' && renderDocsView()}
            {activeView === 'project_stickies' && renderStickiesView()}
            {activeView === 'analytics' && renderAnalyticsView()}
            {activeView === 'saved_views' && renderSavedViewsView()}
          </>
        )}
      </main>

      {peekIssueKey && (
        <PublicIssueDrawer
          token={token}
          issueKey={peekIssueKey}
          initialIssue={peekInitialIssue}
          policy={policy}
          onClose={closePeek}
          onShareRevoked={handleShareRevoked}
        />
      )}
    </div>
  );
}
