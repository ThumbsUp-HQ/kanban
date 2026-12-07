// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, RouterProvider, Routes } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { App, isStoryEnabled } from '../../App';
import { AppShell } from '../AppShell';
import { DevStoryRoute, buildAppRoutes, createAppRouter } from '../routes';
import { ThemeProvider } from '../../theme/ThemeProvider';
import * as sessionGuardModule from '../../features/auth/useSessionGuard';
import { isPublicPath, resetSessionGuardCache } from '../../features/auth/useSessionGuard';
import { isPublicAuthPath } from '../../features/auth/AuthContext';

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

  it('1. Authorized Happy-Path Non-Regression (Positive): renders AppShell with explicit authenticated=true and dev stories when story mode is enabled', () => {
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
            <AppShell projectKey="KAN" projectName="kanban" modulesEnabled={true}>
              <div data-testid="auth-shell-child">Authenticated Workspace</div>
            </AppShell>
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    expect(screen.getByTestId('auth-shell-child')).toBeDefined();
    expect(screen.queryByTestId('app-shell-auth-loading')).toBeNull();
    unmount();
    spy.mockRestore();

    // Story-enabled route table mounts /__dev/realtime cleanly
    expect(isPublicPath('/__dev/realtime', true)).toBe(true);
    expect(isPublicAuthPath('/__dev/realtime', true)).toBe(true);
    const storyRoutes = buildAppRoutes(true);
    expect(storyRoutes[0]?.children?.some((r) => r.path === '__dev/*')).toBe(true);

    const storyRouter = createAppRouter(['/__dev/realtime'], true);
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RouterProvider router={storyRouter} />
        </ThemeProvider>
      </QueryClientProvider>,
    );
    expect(screen.getByTestId('realtime-story')).toBeDefined();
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
    unmountDirect();

    // (d) Router /__dev/realtime in production redirects unauthenticated AppShell via RootShellLayout + useSessionGuard
    const fetchSpy = vi.fn((url: string) => {
      if (url.includes('/api/v1/setup/status')) {
        return Promise.resolve(new Response(JSON.stringify({ initialized: true }), { status: 200 }));
      }
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(new Response(JSON.stringify({ authenticated: false }), { status: 401 }));
      }
      return Promise.reject(new Error(`Unexpected API call: ${url}`));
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

    await waitFor(() => {
      expect(prodRouter.state.location.pathname).toBe('/login');
    });
    expect(screen.queryByTestId('realtime-story')).toBeNull();
    expect(screen.queryByTestId('test-child-content')).toBeNull();
    unmountProdRouter();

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

    expect(screen.getByTestId('app-shell-auth-loading')).toBeDefined();
    expect(screen.queryByTestId('protected-shell-child')).toBeNull();
    unmountShell();
    guardSpy.mockRestore();

    // (f) AppContent falls through when DEV=false and VITE_ENABLE_STORY=0 without mounting RealtimeStory
    const origPath = window.location.pathname;
    try {
      window.history.pushState({}, '', '/__dev/realtime');
      render(
        <ThemeProvider>
          <App />
        </ThemeProvider>,
      );
      expect(screen.queryByTestId('realtime-story')).toBeNull();
    } finally {
      window.history.pushState({}, '', origPath);
    }
  });

  it('3. Environment & Mode Compatibility Parity: preserves VITE_ENABLE_STORY=1 stories and public non-dev auth routes in production', () => {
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
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RouterProvider router={drawerRouter} />
        </ThemeProvider>
      </QueryClientProvider>,
    );
    expect(screen.getByTestId('drawer-story')).toBeDefined();
    expect(screen.queryByTestId('app-shell-auth-loading')).toBeNull();
  });

  it('4. Resource, Concurrency & Boundary Limits: rejects lookalike /__dev prefixes and hostile traversal paths', () => {
    // Prefix lookalike boundaries MUST NOT match even when story mode is active
    for (const lookalike of ['/__dev-evil', '/__developer', '/__dev_admin', '/__dev2/tokens']) {
      expect(isPublicPath(lookalike, true)).toBe(false);
      expect(isPublicAuthPath(lookalike, true)).toBe(false);
    }

    // Traversal / unknown subpath under /__dev/* resolves fail-closed to NotFoundView
    const router = createAppRouter(['/__dev/../../admin/oauth'], true);
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RouterProvider router={router} />
        </ThemeProvider>
      </QueryClientProvider>,
    );
    expect(screen.getByTestId('not-found-view')).toBeDefined();
  });
});
