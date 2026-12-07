import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router';
import { LayoutSwitcher } from '../../../app/LayoutSwitcher';
import { ProjectIssuesRoute, ProjectRouteContainer } from '../../../app/routes';
import { AppShell } from '../../../app/AppShell';
import { ProjectRouteContext } from '../../../app/ProjectRouteContext';
import { ThemeProvider } from '../../../theme/ThemeProvider';
import { IssuesWorkspaceRoute } from '../viewRegistry';
import {
  resetSessionGuardCache,
  useSessionGuard,
} from '../../auth/useSessionGuard';
import { qk } from '../../../api/queryKeys';
import type { IssueItem, StateSummary } from '../viewsApi';

vi.mock('../../drawer-rail/railApi', async () => {
  const actual = await vi.importActual<Record<string, unknown>>('../../drawer-rail/railApi');
  return {
    ...actual,
    fetchAssigneeSuggestions: vi.fn().mockResolvedValue([]),
    fetchProjectLabels: vi.fn().mockResolvedValue([]),
    fetchProjectCycles: vi.fn().mockResolvedValue([]),
    fetchProjectModules: vi.fn().mockResolvedValue([]),
  };
});

const STATE_BACKLOG: StateSummary = {
  id: 'st-backlog',
  name: 'Backlog',
  group: 'backlog',
  sort_order: 1,
};
const STATE_TODO: StateSummary = {
  id: 'st-todo',
  name: 'Todo',
  group: 'unstarted',
  sort_order: 2,
  is_default: true,
};
const STATE_PROGRESS: StateSummary = {
  id: 'st-progress',
  name: 'In Progress',
  group: 'started',
  sort_order: 3,
};
const STATE_DONE: StateSummary = {
  id: 'st-done',
  name: 'Done',
  group: 'completed',
  sort_order: 4,
};

const WORKFLOW_STATES: StateSummary[] = [
  STATE_BACKLOG,
  STATE_TODO,
  STATE_PROGRESS,
  STATE_DONE,
];

function buildMultiPageIssues(count = 135): IssueItem[] {
  const items: IssueItem[] = [];
  for (let i = 1; i <= count; i += 1) {
    const state =
      i <= 50
        ? STATE_TODO
        : i <= 105
          ? STATE_PROGRESS
          : STATE_BACKLOG;
    items.push({
      id: `issue-id-${String(i)}`,
      key: `KAN-${String(i)}`,
      summary: `Work item ${String(i)}`,
      state,
      priority: { slug: 'medium', label: 'Medium', emoji: '🔹' },
      board_rank: String(i).padStart(6, '0'),
      updated_at: new Date(2026, 0, 1, 0, 0, i).toISOString(),
    });
  }
  return items;
}

function createGate(): {
  promise: Promise<boolean>;
  release: () => void;
} {
  let resolveFn!: (value: boolean) => void;
  const promise = new Promise<boolean>((resolve) => {
    resolveFn = resolve;
  });
  return {
    promise,
    release: () => {
      resolveFn(true);
    },
  };
}

function makePaginatedFetch(
  dataset: IssueItem[],
  opts?: {
    onIssuesFetch?: (pageIndex: number) => void;
    page2Gate?: () => Promise<boolean>;
    states?: StateSummary[];
    views?: unknown[];
  },
): typeof fetch {
  const pageSize = 100;
  return vi.fn(async (input: string | URL | Request) => {
    const urlStr =
      typeof input === 'string'
        ? input
        : input instanceof URL
          ? input.toString()
          : input.url;

    if (urlStr.includes('/api/v1/setup/status')) {
      return new Response(JSON.stringify({ initialized: true }), { status: 200 });
    }
    if (urlStr.includes('/api/v1/auth/session')) {
      return new Response(
        JSON.stringify({
          authenticated: true,
          mfa_pending: false,
          principal_id: 'prin-1',
          workspace_id: 'ws-1',
          aal_level: 2,
          csrf_token: 'csrf-tok-1',
        }),
        { status: 200 },
      );
    }
    if (urlStr.includes('/api/v1/auth/me')) {
      return new Response(
        JSON.stringify({
          id: 'prin-1',
          handle: 'adam',
          display_name: 'Adam',
          workspace_role: 'WORKSPACE_ADMIN',
          is_workspace_admin: true,
        }),
        { status: 200 },
      );
    }
    if (urlStr.includes('/states')) {
      return new Response(JSON.stringify({ items: opts?.states ?? WORKFLOW_STATES }), {
        status: 200,
      });
    }
    if (urlStr.includes('/views')) {
      return new Response(JSON.stringify({ items: opts?.views ?? [] }), { status: 200 });
    }
    if (urlStr.includes('/projects/') && urlStr.includes('/issues')) {
      const parsed = new URL(urlStr, 'http://localhost');
      const cursorParam = parsed.searchParams.get('cursor');
      const offset = cursorParam ? Number.parseInt(cursorParam.replace('offset:', ''), 10) : 0;
      const pageIndex = Math.floor(offset / pageSize);
      opts?.onIssuesFetch?.(pageIndex);
      if (pageIndex >= 1 && opts?.page2Gate) {
        await opts.page2Gate();
      }
      const slice = dataset.slice(offset, offset + pageSize);
      const nextOffset = offset + slice.length;
      const nextCursor = nextOffset < dataset.length ? `offset:${String(nextOffset)}` : null;
      return new Response(
        JSON.stringify({
          items: slice,
          next_cursor: nextCursor,
          total: dataset.length,
        }),
        { status: 200 },
      );
    }
    if (urlStr.includes('/api/v1/projects/')) {
      const match = /\/api\/v1\/projects\/([^/?]+)/.exec(urlStr);
      const key = match?.[1] ?? 'KAN';
      return new Response(
        JSON.stringify({
          id: `proj-${key.toLowerCase()}`,
          identifier: key,
          name: `Project ${key}`,
          modules_enabled: true,
          capabilities: ['VIEW', 'EDIT', 'ADMIN'],
          is_project_admin: true,
        }),
        { status: 200 },
      );
    }
    return new Response(JSON.stringify({ items: [] }), { status: 200 });
  });
}

describe('KAN-632: View-Switch No-Blanking & Stale-While-Revalidate Cache', () => {
  let origFetch: typeof fetch;

  beforeEach(() => {
    origFetch = globalThis.fetch;
    resetSessionGuardCache();
    document.cookie = 'kb_issue_state_filter=; Path=/; Max-Age=0';
    window.history.pushState({}, '', '/projects/KAN/issues');
    window.innerWidth = 1440;
  });

  afterEach(() => {
    globalThis.fetch = origFetch;
    resetSessionGuardCache();
    vi.restoreAllMocks();
  });

  it('(a) switching list -> board -> table -> list with >120 issues keeps IssuesWorkspaceRoute mounted with zero blanking and zero Page-1 truncation', async () => {
    const dataset = buildMultiPageIssues(135);
    const fetchedPages: number[] = [];
    globalThis.fetch = makePaginatedFetch(dataset, {
      onIssuesFetch: (pageIdx) => {
        fetchedPages.push(pageIdx);
      },
    });

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/projects/KAN/issues?layout=list']}>
          <ProjectRouteContext.Provider
            value={{
              projectKey: 'KAN',
              projectName: 'Kanban Core',
              modulesEnabled: true,
              projectLoaded: true,
              capabilities: ['VIEW', 'EDIT', 'ADMIN'],
              isProjectAdmin: true,
            }}
          >
            <LayoutSwitcher />
            <Routes>
              <Route path="/projects/:projectKey/issues" element={<ProjectIssuesRoute />} />
            </Routes>
          </ProjectRouteContext.Provider>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    // Wait for initial 2-page load of all 135 issues
    await waitFor(() => {
      const cached = queryClient.getQueryData<IssueItem[]>(qk.issues('KAN', {}));
      expect(cached?.length).toBe(135);
    });

    const workspaceEl = screen.getByTestId('issues-workspace');
    expect(workspaceEl.getAttribute('data-layout')).toBe('list');
    expect(screen.queryByTestId('issue-list-rail')).not.toBeNull();

    const fetchesBeforeSwitch = fetchedPages.length;
    expect(fetchesBeforeSwitch).toBe(2);

    // Switch List -> Board via LayoutSwitcher
    act(() => {
      fireEvent.click(screen.getByRole('radio', { name: 'Board' }));
    });

    // Exact same DOM node stays mounted (zero remount)
    expect(screen.getByTestId('issues-workspace')).toBe(workspaceEl);
    expect(workspaceEl.getAttribute('data-layout')).toBe('board');
    // Zero extra issue fetches triggered by layout switch
    expect(fetchedPages.length).toBe(fetchesBeforeSwitch);
    // All 135 issues preserved across columns (50 Todo + 55 In Progress + 30 Backlog = 135)
    expect(screen.getByLabelText('Todo lane, 50 issues')).toBeDefined();
    expect(screen.getByLabelText('In Progress lane, 55 issues')).toBeDefined();
    expect(screen.getByLabelText('Backlog lane, 30 issues')).toBeDefined();
    expect(screen.queryByTestId('issues-staged-loading-indicator')).toBeNull();

    // Switch Board -> Table
    act(() => {
      fireEvent.click(screen.getByRole('radio', { name: 'Table' }));
    });
    expect(screen.getByTestId('issues-workspace')).toBe(workspaceEl);
    expect(workspaceEl.getAttribute('data-layout')).toBe('table');
    expect(screen.getByRole('table')).toBeDefined();
    expect(fetchedPages.length).toBe(fetchesBeforeSwitch);
    expect(queryClient.getQueryData<IssueItem[]>(qk.issues('KAN', {}))?.length).toBe(135);

    // Switch Table -> List
    act(() => {
      fireEvent.click(screen.getByRole('radio', { name: 'Issues' }));
    });
    expect(screen.getByTestId('issues-workspace')).toBe(workspaceEl);
    expect(workspaceEl.getAttribute('data-layout')).toBe('list');
    // Never flashes skeleton loading state on switch back to list
    expect(screen.queryByLabelText('Loading work items')).toBeNull();
    expect(screen.getByTestId('issue-list-rail')).toBeDefined();
    expect(fetchedPages.length).toBe(fetchesBeforeSwitch);
    expect(queryClient.getQueryData<IssueItem[]>(qk.issues('KAN', {}))?.length).toBe(135);
  });

  it('(b) cold load uses Phase-1 fast TTFD while warm cache keeps all 135 items intact during refreshLive() and kb:issue-updated', async () => {
    const dataset = buildMultiPageIssues(135);
    let page2Gate = createGate();
    globalThis.fetch = makePaginatedFetch(dataset, {
      page2Gate: () => page2Gate.promise,
    });

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <IssuesWorkspaceRoute
        projectKey="KAN"
        initialLayout="board"
        queryClient={queryClient}
      />,
    );

    // Cold load: Phase 1 arrives immediately (100 items) and shows staged loading pill while Page 2 is pending
    await waitFor(() => {
      expect(queryClient.getQueryData<IssueItem[]>(qk.issues('KAN', {}))?.length).toBe(100);
    });
    expect(screen.getByTestId('issues-staged-loading-indicator')).toBeDefined();

    // Release Phase 2 -> all 135 issues loaded
    await act(async () => {
      page2Gate.release();
      await Promise.resolve();
    });

    await waitFor(() => {
      expect(queryClient.getQueryData<IssueItem[]>(qk.issues('KAN', {}))?.length).toBe(135);
    });
    expect(screen.queryByTestId('issues-staged-loading-indicator')).toBeNull();
    expect(screen.getByLabelText('Backlog lane, 30 issues')).toBeDefined();

    // Now test warm cache refresh via kb:issue-updated with a newly added 136th issue while Page 2 is delayed
    const updatedDataset = buildMultiPageIssues(136);
    page2Gate = createGate();
    let page1Done = false;
    globalThis.fetch = makePaginatedFetch(updatedDataset, {
      onIssuesFetch: (pageIdx) => {
        if (pageIdx === 0) page1Done = true;
      },
      page2Gate: () => page2Gate.promise,
    });

    act(() => {
      window.dispatchEvent(new CustomEvent('kb:issue-updated'));
    });

    await waitFor(() => {
      expect(page1Done).toBe(true);
    });

    // While Page 2 is in flight, warm cache MUST NOT be truncated to 100 items or flash staged indicator
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(queryClient.getQueryData<IssueItem[]>(qk.issues('KAN', {}))?.length).toBe(135);
    expect(screen.queryByTestId('issues-staged-loading-indicator')).toBeNull();
    expect(screen.getByLabelText('Backlog lane, 30 issues')).toBeDefined();

    // Once Page 2 completes, atomically swap in all 136 issues
    await act(async () => {
      page2Gate.release();
      await Promise.resolve();
    });

    await waitFor(() => {
      expect(queryClient.getQueryData<IssueItem[]>(qk.issues('KAN', {}))?.length).toBe(136);
    });
    expect(screen.getByLabelText('Backlog lane, 31 issues')).toBeDefined();
  });

  it('(c) persists projectStates in query cache and hydrates synchronously on remount without loading skeleton', async () => {
    const triageState: StateSummary = {
      id: 'st-triage',
      name: 'Triage',
      group: 'backlog',
      sort_order: 1,
    };
    const buildState: StateSummary = {
      id: 'st-build',
      name: 'Building',
      group: 'started',
      sort_order: 2,
    };
    const customStates: StateSummary[] = [triageState, buildState];
    const dataset: IssueItem[] = [
      {
        id: 'i-1',
        key: 'KAN-1',
        summary: 'Triage task',
        state: triageState,
        priority: { slug: 'high', label: 'High', emoji: '⚡' },
      },
      {
        id: 'i-2',
        key: 'KAN-2',
        summary: 'Building task',
        state: buildState,
        priority: { slug: 'medium', label: 'Medium', emoji: '🔹' },
      },
    ];

    globalThis.fetch = makePaginatedFetch(dataset, { states: customStates });
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    const { unmount } = render(
      <IssuesWorkspaceRoute
        projectKey="KAN"
        initialLayout="board"
        queryClient={queryClient}
      />,
    );

    await waitFor(() => {
      expect(screen.getByLabelText('Triage lane, 1 issues')).toBeDefined();
      expect(screen.getByLabelText('Building lane, 1 issues')).toBeDefined();
    });

    // Verify states are persisted in QueryClient cache
    expect(queryClient.getQueryData<StateSummary[]>(['states', 'KAN'])).toEqual(customStates);

    unmount();

    // Remount (simulating returning from Docs/Cycles/Modules) with slow network
    const neverResolvingFetch = vi.fn(
      () =>
        new Promise<Response>(() => {
          /* pending */
        }),
    );
    globalThis.fetch = neverResolvingFetch;

    const { unmount: unmountBoard } = render(
      <IssuesWorkspaceRoute
        projectKey="KAN"
        initialLayout="board"
        queryClient={queryClient}
      />,
    );

    // Frame 0 synchronous hydration: custom state lanes render immediately with zero flicker
    expect(screen.getByLabelText('Triage lane, 1 issues')).toBeDefined();
    expect(screen.getByLabelText('Building lane, 1 issues')).toBeDefined();
    expect(queryClient.getQueryData<IssueItem[]>(qk.issues('KAN', {}))?.length).toBe(2);
    unmountBoard();

    // Also verify List layout hydrates synchronously on Frame 0 with zero loading skeleton
    render(
      <IssuesWorkspaceRoute
        projectKey="KAN"
        initialLayout="list"
        queryClient={queryClient}
      />,
    );
    expect(screen.queryByLabelText('Loading work items')).toBeNull();
    expect(screen.getAllByText('Triage task').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Building task').length).toBeGreaterThan(0);
  });

  it('(d) useSessionGuard caches verified session across remounts & skips re-fetch on ?layout= / ?peek= query-only changes, resetting on logout/401/auth routes', async () => {
    const origEnv = process.env.NODE_ENV;
    process.env.NODE_ENV = 'production';
    try {
      let setupCalls = 0;
      let sessionCalls = 0;

      globalThis.fetch = vi.fn((input: string | URL | Request) => {
        const url =
          typeof input === 'string'
            ? input
            : input instanceof URL
              ? input.toString()
              : input.url;
        if (url.includes('/api/v1/setup/status')) {
          setupCalls += 1;
          return Promise.resolve(
            new Response(JSON.stringify({ initialized: true }), { status: 200 }),
          );
        }
        if (url.includes('/api/v1/auth/session')) {
          sessionCalls += 1;
          return Promise.resolve(
            new Response(
              JSON.stringify({
                authenticated: true,
                mfa_pending: false,
                principal_id: 'prin-42',
                workspace_id: 'ws-42',
                aal_level: 2,
                csrf_token: 'csrf-warm',
              }),
              { status: 200 },
            ),
          );
        }
        return Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 }));
      });

      function QuerySwitchProbe() {
        const guard = useSessionGuard();
        const navigate = useNavigate();
        return (
          <div>
            <span data-testid="guard-status">{guard.status}</span>
            <span data-testid="guard-principal">{guard.principalId ?? 'none'}</span>
            <button
              type="button"
              data-testid="switch-layout-btn"
              onClick={() => {
                void navigate('/projects/KAN/issues?layout=board&peek=KAN-1');
              }}
            >
              Switch
            </button>
          </div>
        );
      }

      const firstRender = render(
        <MemoryRouter initialEntries={['/projects/KAN/issues?layout=list']}>
          <QuerySwitchProbe />
        </MemoryRouter>,
      );

      // Cold start starts in checking
      expect(screen.getByTestId('guard-status').textContent).toBe('checking');

      await waitFor(() => {
        expect(screen.getByTestId('guard-status').textContent).toBe('authenticated');
        expect(screen.getByTestId('guard-principal').textContent).toBe('prin-42');
      });
      expect(setupCalls).toBe(1);
      expect(sessionCalls).toBe(1);

      // Query-only change (?layout=board&peek=KAN-1) MUST NOT re-trigger /setup/status or /auth/session
      act(() => {
        fireEvent.click(screen.getByTestId('switch-layout-btn'));
      });
      await act(async () => {
        await new Promise((r) => setTimeout(r, 20));
      });
      expect(setupCalls).toBe(1);
      expect(sessionCalls).toBe(1);
      firstRender.unmount();

      // Remount AppShell on a new route (simulating Workspace <-> Project navigation) -> ZERO app-shell-auth-loading flash!
      const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      const secondRender = render(
        <ThemeProvider>
          <QueryClientProvider client={qc}>
            <MemoryRouter initialEntries={['/projects/KAN/issues']}>
              <AppShell projectKey="KAN">
                <div data-testid="warm-shell-child">Visible Frame 0</div>
              </AppShell>
            </MemoryRouter>
          </QueryClientProvider>
        </ThemeProvider>,
      );
      expect(screen.queryByTestId('app-shell-auth-loading')).toBeNull();
      expect(screen.getByTestId('warm-shell-child')).toBeDefined();
      secondRender.unmount();

      // Logout event clears cache so next mount starts in checking
      act(() => {
        window.dispatchEvent(new CustomEvent('kb:auth-logout'));
      });
      const thirdRender = render(
        <MemoryRouter initialEntries={['/projects/KAN/issues']}>
          <QuerySwitchProbe />
        </MemoryRouter>,
      );
      expect(screen.getByTestId('guard-status').textContent).toBe('checking');
      await waitFor(() => {
        expect(screen.getByTestId('guard-status').textContent).toBe('authenticated');
      });
      thirdRender.unmount();

      // 401 from /api/v1/auth/session resets cache and redirects to /login
      globalThis.fetch = vi.fn((input: string | URL | Request) => {
        const url =
          typeof input === 'string'
            ? input
            : input instanceof URL
              ? input.toString()
              : input.url;
        if (url.includes('/api/v1/setup/status')) {
          return Promise.resolve(
            new Response(JSON.stringify({ initialized: true }), { status: 200 }),
          );
        }
        if (url.includes('/api/v1/auth/session')) {
          return Promise.resolve(new Response(null, { status: 401 }));
        }
        return Promise.resolve(new Response(null, { status: 404 }));
      });

      const fourthRender = render(
        <MemoryRouter initialEntries={['/projects/KAN/issues?layout=table']}>
          <Routes>
            <Route path="/projects/:projectKey/issues" element={<QuerySwitchProbe />} />
            <Route path="/login" element={<div data-testid="login-landed">Login</div>} />
          </Routes>
        </MemoryRouter>,
      );
      await waitFor(() => {
        expect(screen.getByTestId('login-landed')).toBeDefined();
      });
      fourthRender.unmount();

      // Navigating to /login clears cache so subsequent protected mount checks again
      const fifthRender = render(
        <MemoryRouter initialEntries={['/projects/KAN/issues']}>
          <QuerySwitchProbe />
        </MemoryRouter>,
      );
      expect(screen.getByTestId('guard-status').textContent).toBe('checking');
      fifthRender.unmount();
    } finally {
      process.env.NODE_ENV = origEnv;
    }
  });

  it('(e) ProjectRouteContainer seeds initialData from qk.projects() and preserves layout with keepPreviousData across project switches', () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    queryClient.setQueryData(qk.projects(), [
      {
        id: 'proj-kan',
        identifier: 'KAN',
        name: 'Kanban Alpha',
        modules_enabled: true,
        capabilities: ['VIEW', 'EDIT', 'ADMIN'],
        is_project_admin: true,
      },
      {
        id: 'proj-ops',
        identifier: 'OPS',
        name: 'Operations Beta',
        modules_enabled: true,
        capabilities: ['VIEW', 'EDIT', 'ADMIN'],
        is_project_admin: true,
      },
    ]);

    // Hold network fetches open so only cached initialData / keepPreviousData can render on frame 0
    globalThis.fetch = vi.fn(
      () =>
        new Promise<Response>(() => {
          /* pending */
        }),
    );

    function ProjectSwitcherChild() {
      const navigate = useNavigate();
      return (
        <div>
          <div data-testid="project-child-ready">Project Content Ready</div>
          <button
            type="button"
            data-testid="go-ops-btn"
            onClick={() => {
              void navigate('/projects/OPS/issues');
            }}
          >
            Go OPS
          </button>
          <button
            type="button"
            data-testid="go-uncached-btn"
            onClick={() => {
              void navigate('/projects/NEWP/issues');
            }}
          >
            Go NEWP
          </button>
        </div>
      );
    }

    render(
      <ThemeProvider>
        <QueryClientProvider client={queryClient}>
          <MemoryRouter initialEntries={['/projects/KAN/issues']}>
            <Routes>
              <Route path="/projects/:projectKey" element={<ProjectRouteContainer />}>
                <Route path="issues" element={<ProjectSwitcherChild />} />
              </Route>
            </Routes>
          </MemoryRouter>
        </QueryClientProvider>
      </ThemeProvider>,
    );

    // Frame 0: seeded from qk.projects() -> zero kb-loading-state flash
    expect(screen.getByTestId('project-child-ready')).toBeDefined();
    expect(document.querySelector('.kb-loading-state')).toBeNull();

    // Switch KAN -> OPS (also in qk.projects())
    act(() => {
      fireEvent.click(screen.getByTestId('go-ops-btn'));
    });
    expect(screen.getByTestId('project-child-ready')).toBeDefined();
    expect(document.querySelector('.kb-loading-state')).toBeNull();

    // Switch OPS -> NEWP (not in qk.projects(), keeps previous data smoothly)
    act(() => {
      fireEvent.click(screen.getByTestId('go-uncached-btn'));
    });
    expect(screen.getByTestId('project-child-ready')).toBeDefined();
    expect(document.querySelector('.kb-loading-state')).toBeNull();
  });

  it('(f) standalone IssuesWorkspaceRoute updates layout reactively via popstate and saved view selection', async () => {
    const savedViews = [
      {
        id: 'sv-board',
        name: 'Team Board',
        layout: 'board',
        group_by: 'state',
        sub_group_by: 'none',
      },
    ];
    const dataset = buildMultiPageIssues(3);
    globalThis.fetch = makePaginatedFetch(dataset, { views: savedViews });

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <IssuesWorkspaceRoute
        projectKey="KAN"
        initialIssues={dataset}
        queryClient={queryClient}
      />,
    );

    expect(screen.getByTestId('issues-workspace').getAttribute('data-layout')).toBe('list');

    // Update layout via popstate in standalone mode
    act(() => {
      window.history.pushState({}, '', '/projects/KAN/issues?layout=table');
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    expect(screen.getByTestId('issues-workspace').getAttribute('data-layout')).toBe('table');

    // Selecting saved view with layout='board' updates layout and URL ?layout=board
    const savedChip = await screen.findByTestId('saved-view-chip-sv-board');
    act(() => {
      fireEvent.click(savedChip);
    });
    expect(screen.getByTestId('issues-workspace').getAttribute('data-layout')).toBe('board');
    expect(new URLSearchParams(window.location.search).get('layout')).toBe('board');
  });

  it('(g) ProjectIssuesRoute wires onLayoutChange for saved views and RouterPeekSync tracks ?layout= when initialLayout is omitted', async () => {
    const savedViews = [
      {
        id: 'sv-table',
        name: 'Table View',
        layout: 'table',
        group_by: 'state',
        sub_group_by: 'none',
      },
    ];
    const dataset = buildMultiPageIssues(4);
    globalThis.fetch = makePaginatedFetch(dataset, { views: savedViews });

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/projects/KAN/issues?layout=list']}>
          <ProjectRouteContext.Provider
            value={{
              projectKey: 'KAN',
              projectName: 'Kanban Core',
              modulesEnabled: true,
              projectLoaded: true,
              capabilities: ['VIEW', 'EDIT', 'ADMIN'],
              isProjectAdmin: true,
            }}
          >
            <Routes>
              <Route path="/projects/:projectKey/issues" element={<ProjectIssuesRoute />} />
            </Routes>
          </ProjectRouteContext.Provider>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const savedChip = await screen.findByTestId('saved-view-chip-sv-table');
    act(() => {
      fireEvent.click(savedChip);
    });
    expect(screen.getByTestId('issues-workspace').getAttribute('data-layout')).toBe('table');
    unmount();

    // Standalone IssuesWorkspaceRoute inside MemoryRouter without initialLayout syncs ?layout= changes
    function RouterLayoutDriver() {
      const navigate = useNavigate();
      return (
        <div>
          <button
            type="button"
            data-testid="nav-board-btn"
            onClick={() => {
              void navigate('/projects/KAN/issues?layout=board');
            }}
          >
            Go Board
          </button>
          <IssuesWorkspaceRoute projectKey="KAN" initialIssues={dataset} queryClient={queryClient} />
        </div>
      );
    }

    render(
      <MemoryRouter initialEntries={['/projects/KAN/issues?layout=list']}>
        <Routes>
          <Route path="/projects/:projectKey/issues" element={<RouterLayoutDriver />} />
        </Routes>
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('issues-workspace').getAttribute('data-layout')).toBe('list');
    });
    act(() => {
      fireEvent.click(screen.getByTestId('nav-board-btn'));
    });
    await waitFor(() => {
      expect(screen.getByTestId('issues-workspace').getAttribute('data-layout')).toBe('board');
    });
  });
});
