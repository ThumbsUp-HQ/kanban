// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, RouterProvider, Routes } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { App, isStoryEnabled } from '../../App';
import { AppShell, computeCurrentSection } from '../AppShell';
import {
  DevStoryRoute,
  ProjectDefaultLandingRoute,
  ProjectFeatureRouteGuard,
  ProjectRouteContext,
  WorkspaceHomeView,
  WorkspaceWikiRoute,
  buildAppRoutes,
  createAppRouter,
} from '../routes';
import { WORKSPACE_PROJECT_CARD_DND_TYPE } from '../WorkspaceProjectCard';
import { ThemeProvider } from '../../theme/ThemeProvider';
import { qk } from '../../api/queryKeys';
import { PROJECTS_REORDERED_EVENT } from '../workspaceProjectOrder';
import * as switcherApi from '../../components/entity/switcherApi';
import * as sessionGuardModule from '../../features/auth/useSessionGuard';
import {
  isPublicPath,
  resetSessionGuardCache,
  useSessionGuard,
} from '../../features/auth/useSessionGuard';
import { AuthProvider, isPublicAuthPath, useAuth } from '../../features/auth/AuthContext';

async function flushAsyncEffects(ticks = 6): Promise<void> {
  await act(async () => {
    for (let i = 0; i < ticks; i += 1) {
      await Promise.resolve();
    }
  });
}

describe('SEC-WEBAUTH-003 Production /__dev/* & AppShell Session Hardening (KAN-662)', () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    resetSessionGuardCache();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    resetSessionGuardCache();
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('1. Authorized Happy-Path Non-Regression (Positive): renders AppShell with explicit authenticated=true and dev stories when story mode is enabled', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 })),
      ),
    );
    const spy = vi.spyOn(sessionGuardModule, 'useSessionGuard').mockReturnValue({
      status: 'authenticated',
      initialized: true,
      authenticated: true,
      csrfToken: 'csrf-ok',
      principalId: 'user-1',
      workspaceId: 'ws-1',
      aalLevel: 1,
      mfaPending: false,
    });

    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/projects/KAN/issues']}>
            <AppShell
              projectKey="KAN"
              projectId="proj-1"
              projectName="kanban"
              modulesEnabled={true}
            >
              <div data-testid="auth-shell-child">Authenticated Workspace</div>
            </AppShell>
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );
    await flushAsyncEffects();

    expect(screen.getByTestId('auth-shell-child')).toBeDefined();
    expect(screen.queryByTestId('app-shell-auth-loading')).toBeNull();
    act(() => {
      unmount();
    });
    spy.mockRestore();

    // Story-enabled route table mounts /__dev/realtime cleanly
    expect(isPublicPath('/__dev/realtime', true)).toBe(true);
    expect(isPublicAuthPath('/__dev/realtime', true)).toBe(true);
    const storyRoutes = buildAppRoutes(true);
    expect(storyRoutes[0]?.children?.some((r) => r.path === '__dev/*')).toBe(true);

    const storyRouter = createAppRouter(['/__dev/realtime'], true);
    const { unmount: unmountStory } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RouterProvider router={storyRouter} />
        </ThemeProvider>
      </QueryClientProvider>,
    );
    await flushAsyncEffects();
    expect(screen.getByTestId('realtime-story')).toBeDefined();
    act(() => {
      unmountStory();
    });
  });

  it('2. Exploit / Bypass Closure: blocks /__dev/* routes, PUBLIC_PATH_PREFIXES bypass, and AppShell authenticated=null in production', async () => {
    vi.stubEnv('DEV', false);
    vi.stubEnv('VITE_ENABLE_STORY', '0');

    // (a) Removed /__dev from PUBLIC_PATH_PREFIXES in production mode
    expect(isStoryEnabled(import.meta.env.DEV, import.meta.env.VITE_ENABLE_STORY)).toBe(false);
    expect(isPublicPath('/__dev')).toBe(false);
    expect(isPublicPath('/__dev/realtime')).toBe(false);
    expect(isPublicPath('/__dev/tokens')).toBe(false);
    expect(isPublicAuthPath('/__dev')).toBe(false);
    expect(isPublicAuthPath('/__dev/realtime')).toBe(false);

    // (b) Production route table excludes __dev/* completely
    const prodRoutes = buildAppRoutes(false);
    const topLevelChildren = prodRoutes[0]?.children ?? [];
    expect(topLevelChildren.some((r) => r.path === '__dev/*')).toBe(false);
    const shellChildren = topLevelChildren.find((r) => !r.path)?.children ?? [];
    expect(shellChildren.some((r) => r.path === '__dev/*')).toBe(false);

    // (c) Direct DevStoryRoute fails closed to NotFoundView when stories disabled
    const { unmount: unmountDirect } = render(
      <MemoryRouter initialEntries={['/__dev/realtime']}>
        <Routes>
          <Route path="/__dev/*" element={<DevStoryRoute />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByTestId('not-found-view')).toBeDefined();
    expect(screen.queryByTestId('realtime-story')).toBeNull();
    act(() => {
      unmountDirect();
    });

    // (d) Router /__dev/realtime in production redirects unauthenticated AppShell via RootShellLayout + useSessionGuard
    const fetchSpy = vi.fn((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/setup/status')) {
        return Promise.resolve(new Response(JSON.stringify({ initialized: true }), { status: 200 }));
      }
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(new Response(JSON.stringify({ authenticated: false }), { status: 401 }));
      }
      return Promise.resolve(new Response(JSON.stringify({ items: [], providers: [] }), { status: 200 }));
    });
    vi.stubGlobal('fetch', fetchSpy);

    const prodRouter = createAppRouter(['/__dev/realtime'], false);
    const { unmount: unmountProdRouter } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RouterProvider router={prodRouter} />
        </ThemeProvider>
      </QueryClientProvider>,
    );

    await flushAsyncEffects(10);
    expect(prodRouter.state.location.pathname).toBe('/login');
    expect(screen.queryByTestId('realtime-story')).toBeNull();
    expect(screen.queryByTestId('test-child-content')).toBeNull();
    act(() => {
      unmountProdRouter();
    });

    // (e) AppShell requires strict sessionGuard.authenticated === true (rejects authenticated: null bypass)
    const guardSpy = vi.spyOn(sessionGuardModule, 'useSessionGuard').mockReturnValue({
      status: 'authenticated',
      initialized: null,
      authenticated: null,
      csrfToken: null,
      principalId: null,
      workspaceId: null,
      aalLevel: 0,
      mfaPending: false,
    });

    const { unmount: unmountShell } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/']}>
            <AppShell>
              <div data-testid="protected-shell-child">Leaked Shell Child</div>
            </AppShell>
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );
    await flushAsyncEffects();

    expect(screen.getByTestId('app-shell-auth-loading')).toBeDefined();
    expect(screen.queryByTestId('protected-shell-child')).toBeNull();
    act(() => {
      unmountShell();
    });
    guardSpy.mockRestore();

    // (f) AppContent falls through when DEV=false and VITE_ENABLE_STORY=0 without mounting RealtimeStory
    const origPath = window.location.pathname;
    try {
      window.history.pushState({}, '', '/__dev/realtime');
      const { unmount: unmountApp } = render(
        <ThemeProvider>
          <App />
        </ThemeProvider>,
      );
      await flushAsyncEffects(10);
      expect(screen.queryByTestId('realtime-story')).toBeNull();
      act(() => {
        unmountApp();
      });
    } finally {
      window.history.pushState({}, '', origPath);
    }
  });

  it('3. Environment & Mode Compatibility Parity: preserves VITE_ENABLE_STORY=1 stories and public non-dev auth routes in production', async () => {
    vi.stubEnv('DEV', false);
    vi.stubEnv('VITE_ENABLE_STORY', '1');

    expect(isStoryEnabled(import.meta.env.DEV, import.meta.env.VITE_ENABLE_STORY)).toBe(true);
    expect(isPublicPath('/__dev/drawer')).toBe(true);
    expect(isPublicAuthPath('/__dev/tokens')).toBe(true);

    // Public auth & documentation routes remain accessible in production builds too
    for (const pub of ['/login', '/setup', '/activate', '/oauth/device', '/docs', '/help', '/share/tok1']) {
      expect(isPublicPath(pub, false)).toBe(true);
    }

    // Story /__dev/drawer mounts outside AppShell cleanly without requiring /api/v1/auth/session
    const drawerRouter = createAppRouter(['/__dev/drawer'], true);
    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RouterProvider router={drawerRouter} />
        </ThemeProvider>
      </QueryClientProvider>,
    );
    await flushAsyncEffects();
    expect(screen.getByTestId('drawer-story')).toBeDefined();
    expect(screen.queryByTestId('app-shell-auth-loading')).toBeNull();
    act(() => {
      unmount();
    });
  });

  it('4. Resource, Concurrency & Boundary Limits: rejects lookalike /__dev prefixes and hostile traversal paths', async () => {
    // Prefix lookalike boundaries MUST NOT match even when story mode is active
    for (const lookalike of ['/__dev-evil', '/__developer', '/__dev_admin', '/__dev2/tokens']) {
      expect(isPublicPath(lookalike, true)).toBe(false);
      expect(isPublicAuthPath(lookalike, true)).toBe(false);
    }

    // Traversal / unknown subpath under /__dev/* resolves fail-closed to NotFoundView
    const router = createAppRouter(['/__dev/../../admin/oauth'], true);
    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RouterProvider router={router} />
        </ThemeProvider>
      </QueryClientProvider>,
    );
    await flushAsyncEffects();
    expect(screen.getByTestId('not-found-view')).toBeDefined();
    act(() => {
      unmount();
    });
  });

  it('5. SessionGuard & AuthContext Edge Branches: buildSafeNextTarget, cachedVerifiedSession, 401 root, non-ok session, and non-ok setup', async () => {
    const locationsSeen: string[] = [];

    function GuardProbe({ label }: { label: string }) {
      const guard = useSessionGuard(true);
      return (
        <div>
          <span data-testid={`status-${label}`}>{guard.status}</span>
          <span data-testid={`auth-${label}`}>{String(guard.authenticated)}</span>
          <span data-testid={`csrf-${label}`}>{String(guard.csrfToken)}</span>
        </div>
      );
    }

    // (a) 401 with search params (?layout=board&user_code=SECRET) strips user_code and preserves layout=board
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/setup/status')) {
        return Promise.resolve(new Response(JSON.stringify({ initialized: true }), { status: 200 }));
      }
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(new Response(JSON.stringify({ authenticated: false }), { status: 401 }));
      }
      return Promise.resolve(new Response('{}', { status: 200 }));
    });
    vi.stubGlobal('fetch', fetchMock);

    const r1 = createAppRouter(['/projects/KAN/issues?layout=board&user_code=SECRET'], false);
    const { unmount: u1 } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RouterProvider router={r1} />
        </ThemeProvider>
      </QueryClientProvider>,
    );
    await flushAsyncEffects(8);
    expect(r1.state.location.pathname).toBe('/login');
    expect(r1.state.location.search).toBe('?next=%2Fprojects%2FKAN%2Fissues%3Flayout%3Dboard');
    locationsSeen.push(r1.state.location.search);
    act(() => {
      u1();
    });

    // (b) 401 with only ?user_code=SECRET strips query completely when building next
    const r2 = createAppRouter(['/projects/KAN/issues?user_code=SECRET'], false);
    const { unmount: u2 } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RouterProvider router={r2} />
        </ThemeProvider>
      </QueryClientProvider>,
    );
    await flushAsyncEffects(8);
    expect(r2.state.location.pathname).toBe('/login');
    expect(r2.state.location.search).toBe('?next=%2Fprojects%2FKAN%2Fissues');
    act(() => {
      u2();
    });

    // (c) 401 on root '/' redirects to '/login' without ?next=
    const r3 = createAppRouter(['/'], false);
    const { unmount: u3 } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RouterProvider router={r3} />
        </ThemeProvider>
      </QueryClientProvider>,
    );
    await flushAsyncEffects(8);
    expect(r3.state.location.pathname).toBe('/login');
    expect(r3.state.location.search).toBe('');
    act(() => {
      u3();
    });

    // (d) sessionRes non-ok (500) degrades without redirect, and mfa_pending without csrf_token sets csrfToken=null
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/api/v1/setup/status')) {
          return Promise.resolve(new Response(JSON.stringify({ initialized: true }), { status: 200 }));
        }
        if (url.includes('/api/v1/auth/session')) {
          return Promise.resolve(new Response('server error', { status: 500 }));
        }
        return Promise.resolve(new Response('{}', { status: 200 }));
      }),
    );
    const { unmount: u4 } = render(
      <MemoryRouter initialEntries={['/projects/KAN']}>
        <GuardProbe label="500" />
      </MemoryRouter>,
    );
    await flushAsyncEffects(8);
    expect(screen.getByTestId('status-500').textContent).toBe('authenticated');
    act(() => {
      u4();
    });

    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/api/v1/setup/status')) {
          return Promise.resolve(new Response(JSON.stringify({ initialized: true }), { status: 200 }));
        }
        if (url.includes('/api/v1/auth/session')) {
          return Promise.resolve(
            new Response(JSON.stringify({ authenticated: true, mfa_pending: true }), { status: 200 }),
          );
        }
        return Promise.resolve(new Response('{}', { status: 200 }));
      }),
    );
    const { unmount: u5 } = render(
      <MemoryRouter initialEntries={['/projects/KAN']}>
        <GuardProbe label="mfa-no-csrf" />
      </MemoryRouter>,
    );
    await flushAsyncEffects(8);
    expect(screen.getByTestId('status-mfa-no-csrf').textContent).toBe('redirecting');
    expect(screen.getByTestId('csrf-mfa-no-csrf').textContent).toBe('null');
    act(() => {
      u5();
    });

    // (e) Populate cachedVerifiedSession then mount a second protected GuardProbe without resetting cache
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/api/v1/setup/status')) {
          return Promise.resolve(new Response(JSON.stringify({ initialized: true }), { status: 200 }));
        }
        if (url.includes('/api/v1/auth/session')) {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                authenticated: true,
                mfa_pending: false,
                principal_id: 'cached-user',
                workspace_id: 'cached-ws',
                csrf_token: 'cached-csrf',
              }),
              { status: 200 },
            ),
          );
        }
        return Promise.resolve(new Response('{}', { status: 200 }));
      }),
    );
    const { unmount: u6 } = render(
      <MemoryRouter initialEntries={['/projects/KAN']}>
        <GuardProbe label="prime-cache" />
      </MemoryRouter>,
    );
    await flushAsyncEffects(8);
    expect(screen.getByTestId('csrf-prime-cache').textContent).toBe('cached-csrf');
    act(() => {
      u6();
    });

    // Second mount hits cachedVerifiedSession on initial state (line 194)
    const { unmount: u7 } = render(
      <MemoryRouter initialEntries={['/projects/KAN']}>
        <GuardProbe label="from-cache" />
      </MemoryRouter>,
    );
    expect(screen.getByTestId('csrf-from-cache').textContent).toBe('cached-csrf');
    await flushAsyncEffects(8);
    act(() => {
      u7();
    });

    // (f) AuthProvider when /api/v1/setup/status returns non-ok (500) still fetches session cleanly
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/api/v1/setup/status')) {
          return Promise.resolve(new Response('err', { status: 500 }));
        }
        if (url.includes('/api/v1/auth/session')) {
          return Promise.resolve(
            new Response(
              JSON.stringify({
                authenticated: true,
                principal_id: 'u-auth',
                workspace_id: 'ws-auth',
                aal_level: 1,
                mfa_pending: false,
                csrf_token: null,
              }),
              { status: 200 },
            ),
          );
        }
        return Promise.resolve(new Response('{}', { status: 200 }));
      }),
    );
    function AuthProbe() {
      const { session } = useAuth();
      return <span data-testid="auth-probe-principal">{session?.principal_id ?? 'none'}</span>;
    }
    const { unmount: u8 } = render(
      <MemoryRouter initialEntries={['/projects/KAN']}>
        <AuthProvider>
          <AuthProbe />
        </AuthProvider>
      </MemoryRouter>,
    );
    await flushAsyncEffects(8);
    expect(screen.getByTestId('auth-probe-principal').textContent).toBe('u-auth');
    act(() => {
      u8();
    });
    expect(locationsSeen.length).toBe(1);
  });

  it('6. AppShell Edge Branches: admin/analytics sections, switcher fetch error, PROJECTS_REORDERED_EVENT, and modal shortcut guard', async () => {
    // (a) Admin and analytics computeCurrentSection branches
    expect(computeCurrentSection('/admin/imports')).toBe('Migration Import Studio');
    expect(computeCurrentSection('/admin/auth')).toBe('Auth Cards');
    expect(computeCurrentSection('/admin/oauth')).toBe('OAuth Clients');
    expect(computeCurrentSection('/admin/agent-runners')).toBe('Agent Runners');
    expect(computeCurrentSection('/admin/ai')).toBe('AI Providers');
    expect(computeCurrentSection('/admin/agents')).toBe('Autonomous Agents');
    expect(computeCurrentSection('/admin/diagnostics')).toBe('Diagnostics');
    expect(computeCurrentSection('/admin/link-auditor')).toBe('Diagnostics');
    expect(computeCurrentSection('/projects/KAN/analytics')).toBe('Analytics');

    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 })),
      ),
    );
    vi.spyOn(switcherApi, 'fetchProjectsForSwitcher').mockImplementation((opts) => {
      if (opts?.signal) {
        return Promise.reject(new Error('switcher unavailable'));
      }
      return Promise.resolve({ items: [], hasMore: false, totalCount: 0 });
    });
    vi.spyOn(sessionGuardModule, 'useSessionGuard').mockReturnValue({
      status: 'authenticated',
      initialized: true,
      authenticated: true,
      csrfToken: 'csrf-ok',
      principalId: 'user-1',
      workspaceId: 'ws-1',
      aalLevel: 1,
      mfaPending: false,
    });

    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/projects/KAN/issues']}>
            <AppShell projectKey="KAN" projectId="p1" projectName="Kanban">
              <div data-testid="shell-edge-child">Child</div>
            </AppShell>
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );
    await flushAsyncEffects(8);

    // (b) PROJECTS_REORDERED_EVENT invalid / empty / valid with cached array / valid with undefined cache
    act(() => {
      queryClient.setQueryData(qk.projects(), [
        { id: 'p1', identifier: 'KAN', name: 'Kanban' },
        { id: 'p2', identifier: 'ALPHA', name: 'Alpha' },
      ]);
      window.dispatchEvent(
        new CustomEvent(PROJECTS_REORDERED_EVENT, { detail: { project_keys: 'not-an-array' } }),
      );
      window.dispatchEvent(
        new CustomEvent(PROJECTS_REORDERED_EVENT, { detail: { project_keys: [123, null] } }),
      );
      window.dispatchEvent(
        new CustomEvent(PROJECTS_REORDERED_EVENT, { detail: { project_keys: ['ALPHA', 'KAN'] } }),
      );
    });
    const reordered = queryClient.getQueryData<{ identifier: string }[]>(qk.projects());
    expect(reordered?.map((p) => p.identifier)).toEqual(['ALPHA', 'KAN']);

    act(() => {
      queryClient.removeQueries({ queryKey: qk.projects() });
      window.dispatchEvent(
        new CustomEvent(PROJECTS_REORDERED_EVENT, { detail: { project_keys: ['KAN', 'ALPHA'] } }),
      );
    });
    expect(queryClient.getQueryData(qk.projects())).toBeUndefined();

    // (c) Shift+W and Shift+P blocked while a modal dialog is open
    const modalDialog = document.createElement('dialog');
    modalDialog.setAttribute('open', '');
    document.body.appendChild(modalDialog);
    try {
      act(() => {
        fireEvent.keyDown(window, { key: 'W', shiftKey: true });
        fireEvent.keyDown(window, { key: 'P', shiftKey: true });
      });
      expect(screen.queryByTestId('sidebar-workspace-dropdown')).toBeNull();
      expect(screen.queryByTestId('topbar-project-switcher-menu')).toBeNull();
    } finally {
      modalDialog.remove();
    }

    // (d) Resize while innerWidth <= 1279 keeps mobile sidebar open
    vi.stubGlobal('innerWidth', 800);
    const hamburger = screen.getByRole('button', { name: 'Open navigation' });
    act(() => {
      hamburger.click();
    });
    expect(screen.getByRole('dialog', { name: 'Sidebar navigation' })).toBeDefined();
    act(() => {
      window.dispatchEvent(new Event('resize'));
    });
    expect(screen.getByRole('dialog', { name: 'Sidebar navigation' })).toBeDefined();

    act(() => {
      unmount();
    });
  });

  it('2e. enforces zero tick-0 AppShell chrome flash under NODE_ENV=production before 401 session probe resolves', async () => {
    vi.stubEnv('NODE_ENV', 'production');
    vi.stubEnv('DEV', false);
    vi.stubEnv('VITE_ENABLE_STORY', '0');
    resetSessionGuardCache();

    let resolveSession: ((res: Response) => void) | undefined;
    const pendingSession = new Promise<Response>((resolve) => {
      resolveSession = resolve;
    });

    const fetchSpy = vi.fn((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/setup/status')) {
        return Promise.resolve(new Response(JSON.stringify({ initialized: true }), { status: 200 }));
      }
      if (url.includes('/api/v1/auth/session')) {
        return pendingSession;
      }
      return Promise.resolve(new Response(JSON.stringify({ items: [], providers: [] }), { status: 200 }));
    });
    vi.stubGlobal('fetch', fetchSpy);

    const prodRouter = createAppRouter(['/__dev/realtime'], false);
    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RouterProvider router={prodRouter} />
        </ThemeProvider>
      </QueryClientProvider>,
    );

    // Tick 0: before /api/v1/auth/session resolves, AppShell MUST show auth-loading skeleton only
    expect(screen.getByTestId('app-shell-auth-loading')).toBeDefined();
    expect(screen.queryByRole('navigation', { name: /Primary/i })).toBeNull();
    expect(screen.queryByTestId('realtime-story')).toBeNull();
    expect(screen.queryByTestId('not-found-view')).toBeNull();

    // Resolve 401 unauthenticated session -> redirects cleanly to /login without ever flashing shell
    act(() => {
      resolveSession?.(new Response(JSON.stringify({ authenticated: false }), { status: 401 }));
    });
    await flushAsyncEffects(12);
    expect(prodRouter.state.location.pathname).toBe('/login');
    expect(screen.queryByTestId('realtime-story')).toBeNull();

    act(() => {
      unmount();
    });

    // Also verify WorkspaceWikiRoute renders without regression
    const { unmount: unmountWiki } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/wiki']}>
            <Routes>
              <Route path="/wiki" element={<WorkspaceWikiRoute />} />
            </Routes>
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );
    act(() => {
      unmountWiki();
    });
  });

  it('4f. covers WorkspaceHomeView drag-monitor boundary guards without regressions', async () => {
    const fetchSpy = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/setup/status')) {
        return Promise.resolve(new Response(JSON.stringify({ initialized: true }), { status: 200 }));
      }
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ authenticated: true, principal_id: 'u-1', workspace_id: 'ws-1', aal_level: 1 }),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/api/v1/projects') && (!init?.method || init.method === 'GET')) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              { id: 'p-1', identifier: 'KAN', name: 'Kanban' },
              { id: 'p-2', identifier: 'OPS', name: 'Operations' },
            ]),
            { status: 200 },
          ),
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify({ project_order: ['OPS', 'KAN'] }), { status: 200 }),
      );
    });
    vi.stubGlobal('fetch', fetchSpy);

    interface CapturedMonitor {
      canMonitor: (args: { source: { data: Record<string, unknown> } }) => boolean;
      onDragStart: (args: { source: { data: Record<string, unknown> } }) => void;
      onDrop: (args: {
        source: { data: Record<string, unknown> };
        location: { current: { dropTargets: { data: Record<string, unknown> }[] } };
      }) => void;
    }
    let captured: CapturedMonitor | null = null;
    const fakeMonitorFactory = ((cfg: unknown) => {
      captured = cfg as CapturedMonitor;
      return () => undefined;
    }) as unknown as NonNullable<Parameters<typeof WorkspaceHomeView>[0]>['monitorFactory'];

    const { unmount } = render(
      <MemoryRouter initialEntries={['/']}>
        <WorkspaceHomeView monitorFactory={fakeMonitorFactory} />
      </MemoryRouter>,
    );
    await flushAsyncEffects(10);

    expect(captured).not.toBeNull();
    const mon = captured as unknown as CapturedMonitor;
    expect(mon.canMonitor({ source: { data: { type: WORKSPACE_PROJECT_CARD_DND_TYPE } } })).toBe(true);
    expect(mon.canMonitor({ source: { data: { type: 'other' } } })).toBe(false);

    act(() => {
      mon.onDragStart({ source: { data: { projectKey: 'KAN' } } });
      mon.onDragStart({ source: { data: { projectKey: 123 } } });
      // Empty dropTargets -> no-op
      mon.onDrop({
        source: { data: { projectKey: 'KAN' } },
        location: { current: { dropTargets: [] } },
      });
      // Non-string / missing / same-key guards -> no-op
      mon.onDrop({
        source: { data: { projectKey: null } },
        location: { current: { dropTargets: [{ data: { projectKey: 'OPS', edge: 'before' } }] } },
      });
      mon.onDrop({
        source: { data: { projectKey: 'KAN' } },
        location: { current: { dropTargets: [{ data: { projectKey: 42, edge: 'before' } }] } },
      });
      mon.onDrop({
        source: { data: { projectKey: 'KAN' } },
        location: { current: { dropTargets: [{ data: { projectKey: 'KAN', edge: 'before' } }] } },
      });
      // Valid 'after' and 'before' drops
      mon.onDrop({
        source: { data: { projectKey: 'KAN' } },
        location: { current: { dropTargets: [{ data: { projectKey: 'OPS', edge: 'after' } }] } },
      });
      mon.onDrop({
        source: { data: { projectKey: 'OPS' } },
        location: { current: { dropTargets: [{ data: { projectKey: 'KAN', edge: 'before' } }] } },
      });
    });
    await flushAsyncEffects(6);

    act(() => {
      unmount();
    });

    // Cover ProjectDefaultLandingRoute and ProjectFeatureRouteGuard fallback branches
    const loadingCtx = {
      projectKey: '',
      projectName: 'kanban',
      modulesEnabled: false,
      effectiveFeatures: undefined,
      featureOverrides: {},
      projectLoaded: false,
      capabilities: [],
      isProjectAdmin: false,
    } as unknown as React.ContextType<typeof ProjectRouteContext>;

    const { unmount: u1 } = render(
      <ProjectRouteContext.Provider value={loadingCtx}>
        <MemoryRouter initialEntries={['/']}>
          <ProjectDefaultLandingRoute />
        </MemoryRouter>
      </ProjectRouteContext.Provider>,
    );
    expect(screen.getByTestId('project-landing-loading')).toBeDefined();
    act(() => {
      u1();
    });

    const loadedEmptyKeyCtx = { ...loadingCtx, projectLoaded: true };
    const { unmount: u2 } = render(
      <ProjectRouteContext.Provider value={loadedEmptyKeyCtx}>
        <MemoryRouter initialEntries={['/']}>
          <Routes>
            <Route path="/" element={<ProjectDefaultLandingRoute />} />
            <Route path="*" element={<div data-testid="landed-kan" />} />
          </Routes>
        </MemoryRouter>
      </ProjectRouteContext.Provider>,
    );
    expect(screen.getByTestId('landed-kan')).toBeDefined();
    act(() => {
      u2();
    });

    const { unmount: u3 } = render(
      <ProjectRouteContext.Provider value={loadedEmptyKeyCtx}>
        <MemoryRouter initialEntries={['/w/acme/modules']}>
          <Routes>
            <Route
              path="/w/:workspaceSlug/modules"
              element={
                <ProjectFeatureRouteGuard feature="modules">
                  <div>Modules</div>
                </ProjectFeatureRouteGuard>
              }
            />
            <Route
              path="/w/acme/p/KAN/issues"
              element={<div data-testid="ws-slug-fallback" />}
            />
          </Routes>
        </MemoryRouter>
      </ProjectRouteContext.Provider>,
    );
    expect(screen.getByTestId('ws-slug-fallback')).toBeDefined();
    act(() => {
      u3();
    });
  });
});
