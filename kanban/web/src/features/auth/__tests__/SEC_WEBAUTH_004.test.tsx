// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { AppShell } from '../../../app/AppShell';
import { ThemeProvider } from '../../../theme/ThemeProvider';
import { RealtimeClient, RealtimeProvider } from '../../../realtime';
import { isStoryEnabled } from '../../../config/storyMode';
import {
  isPublicPath,
  resetSessionGuardCache,
  useSessionGuard,
} from '../useSessionGuard';

function LocationEcho() {
  const loc = useLocation();
  return <div data-testid="location-echo">{`${loc.pathname}${loc.search}`}</div>;
}

function GuardProbe({
  enabled = true,
  requireSession = false,
}: {
  enabled?: boolean;
  requireSession?: boolean;
}) {
  const guard = useSessionGuard({ enabled, requireSession });
  return (
    <div data-testid="guard-probe">
      <span data-testid="probe-status">{guard.status}</span>
      <span data-testid="probe-auth">{String(guard.authenticated)}</span>
      <span data-testid="probe-ws">{guard.workspaceId ?? 'none'}</span>
      <span data-testid="probe-init">{String(guard.initialized)}</span>
      <span data-testid="probe-mfa">{String(guard.mfaPending)}</span>
    </div>
  );
}

function trackSubscriptions(client: RealtimeClient) {
  const subscribed: string[] = [];
  const unsubscribed: string[] = [];
  const origSubscribe = client.subscribe.bind(client);
  vi.spyOn(client, 'subscribe').mockImplementation((channel, handler) => {
    subscribed.push(channel);
    const origUnsub = origSubscribe(channel, handler);
    return () => {
      unsubscribed.push(channel);
      origUnsub();
    };
  });
  return { subscribed, unsubscribed };
}

function makeSessionFetchMock(options: {
  initialized?: boolean;
  sessionResponse?: () => Response | Promise<Response>;
  workspaces?: { id: string; name: string; slug: string; is_current: boolean }[];
  onSwitch?: (targetId: string) => void;
}) {
  return vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url =
      typeof input === 'string'
        ? input
        : input instanceof URL
          ? input.href
          : input.url;

    if (url.includes('/api/v1/setup/status')) {
      return Promise.resolve(
        new Response(
          JSON.stringify({ initialized: options.initialized ?? true }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    }

    if (url.includes('/api/v1/auth/session')) {
      if (options.sessionResponse) {
        return Promise.resolve(options.sessionResponse());
      }
      return Promise.resolve(
        new Response(
          JSON.stringify({
            authenticated: true,
            mfa_pending: false,
            principal_id: 'prin-1',
            workspace_id: 'ws-a',
            aal_level: 2,
            csrf_token: 'csrf-tok-1',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    }

    if (url.includes('/api/v1/workspaces/') && url.endsWith('/switch') && init?.method === 'POST') {
      const match = /\/api\/v1\/workspaces\/([^/]+)\/switch/.exec(url);
      const targetId = match?.[1] ?? '';
      options.onSwitch?.(targetId);
      return Promise.resolve(
        new Response(
          JSON.stringify({
            status: 'switched',
            workspace_id: targetId,
            csrf_token: 'csrf-switched',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    }

    if (url.includes('/api/v1/workspaces')) {
      return Promise.resolve(
        new Response(
          JSON.stringify(
            options.workspaces ?? [
              { id: 'ws-a', name: 'Alpha Workspace', slug: 'alpha', is_current: true },
              { id: 'ws-b', name: 'Beta Workspace', slug: 'beta', is_current: false },
            ],
          ),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    }

    if (url.includes('/api/v1/projects')) {
      return Promise.resolve(
        new Response(JSON.stringify({ items: [] }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    }

    if (url.includes('/api/v1/auth/me')) {
      return Promise.resolve(
        new Response(
          JSON.stringify({
            id: 'prin-1',
            handle: 'alice',
            display_name: 'Alice',
            is_server_admin: true,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    }

    return Promise.resolve(
      new Response(JSON.stringify({}), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
  });
}

describe('SEC-WEBAUTH-004 (KAN-764): Fail-Closed SessionGuard, Reactive Auth Events & Workspace Channel Refresh', () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    resetSessionGuardCache();
    localStorage.clear();
    queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  afterEach(() => {
    resetSessionGuardCache();
    localStorage.clear();
    queryClient.clear();
    vi.restoreAllMocks();
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it('1. Happy-path non-regression: mounts AppShell, subscribes to workspace channel, and preserves /setup, MFA, and /share/:token', async () => {
    vi.stubEnv('NODE_ENV', 'production');
    const rtClient = new RealtimeClient({
      session: { authenticated: true, mfa_pending: false, workspace_id: 'ws-alpha' },
    });
    vi.spyOn(rtClient, 'connect').mockImplementation(() => undefined);
    const { subscribed } = trackSubscriptions(rtClient);

    vi.stubGlobal(
      'fetch',
      makeSessionFetchMock({
        sessionResponse: () =>
          new Response(
            JSON.stringify({
              authenticated: true,
              mfa_pending: false,
              principal_id: 'prin-alpha',
              workspace_id: 'ws-alpha',
              aal_level: 2,
              csrf_token: 'csrf-alpha',
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
      }),
    );

    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RealtimeProvider client={rtClient} autoConnect={false} bindInvalidation={false}>
            <MemoryRouter initialEntries={['/']}>
              <Routes>
                <Route
                  path="/"
                  element={
                    <AppShell>
                      <div data-testid="protected-home">Authorized Home</div>
                    </AppShell>
                  }
                />
                <Route path="/login" element={<LocationEcho />} />
                <Route path="/setup" element={<LocationEcho />} />
              </Routes>
            </MemoryRouter>
          </RealtimeProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('protected-home')).toBeDefined();
      expect(subscribed).toContain('workspace:ws-alpha');
    });
    unmount();

    // Public /share/:token route bypasses session redirect
    resetSessionGuardCache();
    const shareFetch = vi.fn();
    vi.stubGlobal('fetch', shareFetch);
    const { unmount: unmountShare } = render(
      <MemoryRouter initialEntries={['/share/pub-tok-123']}>
        <Routes>
          <Route path="/share/:token" element={<GuardProbe />} />
          <Route path="/login" element={<LocationEcho />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByTestId('probe-status').textContent).toBe('authenticated');
    expect(shareFetch).not.toHaveBeenCalled();
    unmountShare();

    // /setup first-boot redirection preserved
    resetSessionGuardCache();
    vi.stubGlobal('fetch', makeSessionFetchMock({ initialized: false }));
    const { unmount: unmountSetup } = render(
      <MemoryRouter initialEntries={['/projects/KAN']}>
        <Routes>
          <Route path="/projects/:projectKey" element={<GuardProbe />} />
          <Route path="/setup" element={<LocationEcho />} />
          <Route path="/login" element={<LocationEcho />} />
        </Routes>
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('location-echo').textContent).toBe('/setup');
    });
    unmountSetup();

    // MFA step-up pending redirection preserved
    resetSessionGuardCache();
    vi.stubGlobal(
      'fetch',
      makeSessionFetchMock({
        sessionResponse: () =>
          new Response(
            JSON.stringify({
              authenticated: true,
              mfa_pending: true,
              principal_id: 'prin-mfa',
              workspace_id: 'ws-alpha',
              aal_level: 1,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
      }),
    );
    const { unmount: unmountMfa } = render(
      <MemoryRouter initialEntries={['/projects/KAN']}>
        <Routes>
          <Route path="/projects/:projectKey" element={<GuardProbe />} />
          <Route path="/login" element={<LocationEcho />} />
        </Routes>
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('location-echo').textContent).toBe(
        '/login?next=%2Fprojects%2FKAN',
      );
    });
    unmountMfa();
  });

  it('2a. Exploit closure: kb:auth-unauthorized & kb:auth-logout immediately tear down mounted AppShell, clear cache, unsubscribe channels, and navigate to /login?next=...', async () => {
    vi.stubEnv('NODE_ENV', 'production');
    const rtClient = new RealtimeClient({
      session: { authenticated: true, mfa_pending: false, workspace_id: 'ws-sec' },
    });
    vi.spyOn(rtClient, 'connect').mockImplementation(() => undefined);
    const { subscribed, unsubscribed } = trackSubscriptions(rtClient);

    vi.stubGlobal(
      'fetch',
      makeSessionFetchMock({
        sessionResponse: () =>
          new Response(
            JSON.stringify({
              authenticated: true,
              mfa_pending: false,
              principal_id: 'prin-sec',
              workspace_id: 'ws-sec',
              aal_level: 2,
              csrf_token: 'csrf-sec',
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
      }),
    );

    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RealtimeProvider client={rtClient} autoConnect={false} bindInvalidation={false}>
            <MemoryRouter initialEntries={['/projects/KAN/issues?layout=board']}>
              <Routes>
                <Route
                  path="/projects/:projectKey/issues"
                  element={
                    <AppShell projectKey="KAN" projectName="Kanban">
                      <div data-testid="secret-shell-child">Sensitive Board Data</div>
                    </AppShell>
                  }
                />
                <Route path="/login" element={<LocationEcho />} />
              </Routes>
            </MemoryRouter>
          </RealtimeProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('secret-shell-child')).toBeDefined();
      expect(subscribed).toContain('workspace:ws-sec');
    });

    // Mid-session 401 triggers kb:auth-unauthorized -> must immediately unmount protected shell and redirect
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:auth-unauthorized'));
    });

    await waitFor(() => {
      expect(screen.getByTestId('location-echo').textContent).toBe(
        '/login?next=%2Fprojects%2FKAN%2Fissues%3Flayout%3Dboard',
      );
      expect(screen.queryByTestId('secret-shell-child')).toBeNull();
      expect(unsubscribed).toContain('workspace:ws-sec');
    });
    unmount();

    // Cached session MUST be cleared (subsequent mount starts in 'checking', not 'authenticated')
    const deferredSession = new Promise<Response>(() => undefined);
    vi.stubGlobal(
      'fetch',
      makeSessionFetchMock({ sessionResponse: () => deferredSession }),
    );
    const { unmount: unmountVerifyCacheCleared } = render(
      <MemoryRouter initialEntries={['/']}>
        <GuardProbe />
      </MemoryRouter>,
    );
    expect(screen.getByTestId('probe-status').textContent).toBe('checking');
    unmountVerifyCacheCleared();

    // Also verify kb:auth-logout on mounted AppShell at '/' redirects to '/login' without ?next=
    vi.stubGlobal(
      'fetch',
      makeSessionFetchMock({
        sessionResponse: () =>
          new Response(
            JSON.stringify({
              authenticated: true,
              mfa_pending: false,
              principal_id: 'prin-sec',
              workspace_id: 'ws-sec',
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
      }),
    );
    const { unmount: unmountLogout } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/']}>
            <Routes>
              <Route
                path="/"
                element={
                  <AppShell>
                    <div data-testid="secret-home-child">Sensitive Home</div>
                  </AppShell>
                }
              />
              <Route path="/login" element={<LocationEcho />} />
            </Routes>
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('secret-home-child')).toBeDefined();
    });

    act(() => {
      window.dispatchEvent(new CustomEvent('kb:auth-logout'));
    });

    await waitFor(() => {
      expect(screen.getByTestId('location-echo').textContent).toBe('/login');
    });
    expect(screen.queryByTestId('secret-home-child')).toBeNull();
    unmountLogout();
  });

  it('2b. Exploit closure: non-2xx HTTP responses (403, 500, 503) and TypeError("Failed to fetch") clear cache and fail closed to /login', async () => {
    const failureCases: {
      label: string;
      envMode: 'production' | 'test';
      responseFactory: () => Promise<Response>;
    }[] = [
      {
        label: '403-prod',
        envMode: 'production',
        responseFactory: () => Promise.resolve(new Response('Forbidden', { status: 403 })),
      },
      {
        label: '500-prod',
        envMode: 'production',
        responseFactory: () => Promise.resolve(new Response('Internal Error', { status: 500 })),
      },
      {
        label: '503-test',
        envMode: 'test',
        responseFactory: () => Promise.resolve(new Response('Service Unavailable', { status: 503 })),
      },
      {
        label: '404-prod',
        envMode: 'production',
        responseFactory: () => Promise.resolve(new Response('Not Found', { status: 404 })),
      },
      {
        label: 'network-typeerror-prod',
        envMode: 'production',
        responseFactory: () => Promise.reject(new TypeError('Failed to fetch')),
      },
      {
        label: 'network-typeerror-test',
        envMode: 'test',
        responseFactory: () => Promise.reject(new TypeError('Failed to fetch')),
      },
    ];

    for (const testCase of failureCases) {
      vi.unstubAllEnvs();
      vi.stubEnv('NODE_ENV', testCase.envMode);
      resetSessionGuardCache();

      // First prime cache with a valid session, then mount protected AppShell on failing session probe
      vi.stubGlobal(
        'fetch',
        makeSessionFetchMock({
          sessionResponse: () =>
            new Response(
              JSON.stringify({
                authenticated: true,
                mfa_pending: false,
                principal_id: 'prin-cached',
                workspace_id: 'ws-cached',
              }),
              { status: 200, headers: { 'Content-Type': 'application/json' } },
            ),
        }),
      );
      const { unmount: unmountPrimer } = render(
        <MemoryRouter initialEntries={['/']}>
          <GuardProbe />
        </MemoryRouter>,
      );
      await waitFor(() => {
        expect(screen.getByTestId('probe-ws').textContent).toBe('ws-cached');
      });
      unmountPrimer();

      vi.stubGlobal(
        'fetch',
        makeSessionFetchMock({
          sessionResponse: testCase.responseFactory,
        }),
      );

      const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      const { unmount } = render(
        <QueryClientProvider client={qc}>
          <ThemeProvider>
            <MemoryRouter initialEntries={['/projects/KAN/issues']}>
              <Routes>
                <Route
                  path="/projects/:projectKey/issues"
                  element={
                    <AppShell projectKey="KAN">
                      <div data-testid={`protected-${testCase.label}`}>Protected</div>
                    </AppShell>
                  }
                />
                <Route path="/login" element={<LocationEcho />} />
              </Routes>
            </MemoryRouter>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      await waitFor(() => {
        expect(screen.getByTestId('location-echo').textContent).toBe(
          '/login?next=%2Fprojects%2FKAN%2Fissues',
        );
      });
      expect(screen.queryByTestId(`protected-${testCase.label}`)).toBeNull();
      unmount();

      // Verify cachedVerifiedSession was wiped (never remains cached after fail-closed)
      vi.stubEnv('NODE_ENV', 'production');
      vi.stubGlobal(
        'fetch',
        makeSessionFetchMock({
          sessionResponse: () => new Promise<Response>(() => undefined),
        }),
      );
      const { unmount: unmountCheck } = render(
        <MemoryRouter initialEntries={['/']}>
          <GuardProbe />
        </MemoryRouter>,
      );
      expect(screen.getByTestId('probe-status').textContent).toBe('checking');
      unmountCheck();
    }
  });

  it('2c. Exploit closure: switching workspaces via Sidebar while staying at "/" re-verifies session and refreshes workspace realtime channel', async () => {
    vi.stubEnv('NODE_ENV', 'production');
    let currentWorkspaceId = 'ws-a';
    const rtClient = new RealtimeClient({
      session: { authenticated: true, mfa_pending: false, workspace_id: 'ws-a' },
    });
    vi.spyOn(rtClient, 'connect').mockImplementation(() => undefined);
    const { subscribed, unsubscribed } = trackSubscriptions(rtClient);

    const switchedEvents: { workspaceId?: string; workspaceSlug?: string }[] = [];
    const onSwitched = (e: Event) => {
      const detail = (
        e as CustomEvent<{ workspaceId?: string; workspaceSlug?: string } | null | undefined>
      ).detail;
      switchedEvents.push(detail ?? {});
    };
    window.addEventListener('kb:workspace-switched', onSwitched);

    vi.stubGlobal(
      'fetch',
      makeSessionFetchMock({
        workspaces: [
          { id: 'ws-a', name: 'Alpha Workspace', slug: 'alpha', is_current: true },
          { id: 'ws-b', name: 'Beta Workspace', slug: 'beta', is_current: false },
        ],
        onSwitch: (targetId) => {
          currentWorkspaceId = targetId;
        },
        sessionResponse: () =>
          new Response(
            JSON.stringify({
              authenticated: true,
              mfa_pending: false,
              principal_id: 'prin-1',
              workspace_id: currentWorkspaceId,
              aal_level: 2,
              csrf_token: `csrf-${currentWorkspaceId}`,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
      }),
    );

    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RealtimeProvider client={rtClient} autoConnect={false} bindInvalidation={false}>
            <MemoryRouter initialEntries={['/']}>
              <Routes>
                <Route
                  path="/"
                  element={
                    <AppShell>
                      <div data-testid="workspace-home-marker">Workspace Home</div>
                      <GuardProbe />
                    </AppShell>
                  }
                />
                <Route path="/login" element={<LocationEcho />} />
              </Routes>
            </MemoryRouter>
          </RealtimeProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('workspace-home-marker')).toBeDefined();
      expect(screen.getByTestId('probe-ws').textContent).toBe('ws-a');
      expect(subscribed).toContain('workspace:ws-a');
    });

    // Open Sidebar workspace switcher and switch to Beta Workspace (no projects -> stays at '/')
    const switcherBtn = await screen.findByTestId('sidebar-workspace-switcher-btn');
    fireEvent.click(switcherBtn);
    const betaOption = await screen.findByRole('option', { name: /Beta Workspace/ });
    fireEvent.click(betaOption);

    await waitFor(() => {
      expect(screen.getByTestId('probe-ws').textContent).toBe('ws-b');
      expect(unsubscribed).toContain('workspace:ws-a');
      expect(subscribed).toContain('workspace:ws-b');
    });
    expect(switchedEvents).toEqual([{ workspaceId: 'ws-b', workspaceSlug: 'beta' }]);

    window.removeEventListener('kb:workspace-switched', onSwitched);
    unmount();
  });

  it('3. Mode parity: preserves VITE_ENABLE_STORY=1 /__dev/* public bypass and ignores AbortError cancellations', async () => {
    // Story mode gating parity
    expect(isStoryEnabled(false, '1')).toBe(true);
    expect(isStoryEnabled(false, '0')).toBe(false);
    expect(isPublicPath('/__dev/tokens', isStoryEnabled(false, '1'))).toBe(true);
    expect(isPublicPath('/__dev/tokens', isStoryEnabled(false, '0'))).toBe(false);

    vi.stubEnv('DEV', false);
    vi.stubEnv('VITE_ENABLE_STORY', '1');
    vi.stubEnv('NODE_ENV', 'production');
    const storyFetch = vi.fn();
    vi.stubGlobal('fetch', storyFetch);

    const { unmount: unmountStory } = render(
      <MemoryRouter initialEntries={['/__dev/tokens']}>
        <Routes>
          <Route path="/__dev/*" element={<GuardProbe />} />
          <Route path="/login" element={<LocationEcho />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByTestId('probe-status').textContent).toBe('authenticated');
    expect(storyFetch).not.toHaveBeenCalled();
    unmountStory();

    // AbortError (both DOMException and Error with name='AbortError') must NOT trigger fail-closed redirect
    resetSessionGuardCache();
    vi.stubGlobal(
      'fetch',
      makeSessionFetchMock({
        sessionResponse: () => Promise.reject(new DOMException('The user aborted a request.', 'AbortError')),
      }),
    );

    const { unmount: unmountAbort } = render(
      <MemoryRouter initialEntries={['/projects/KAN']}>
        <Routes>
          <Route path="/projects/:projectKey" element={<GuardProbe />} />
          <Route path="/login" element={<LocationEcho />} />
        </Routes>
      </MemoryRouter>,
    );

    await act(async () => {
      await new Promise((r) => setTimeout(r, 25));
    });
    expect(screen.getByTestId('probe-status').textContent).toBe('checking');
    expect(screen.queryByTestId('location-echo')).toBeNull();
    unmountAbort();

    resetSessionGuardCache();
    const abortErr = new Error('aborted');
    abortErr.name = 'AbortError';
    vi.stubGlobal(
      'fetch',
      makeSessionFetchMock({
        sessionResponse: () => Promise.reject(abortErr),
      }),
    );
    const { unmount: unmountAbortErr } = render(
      <MemoryRouter initialEntries={['/projects/KAN']}>
        <Routes>
          <Route path="/projects/:projectKey" element={<GuardProbe />} />
          <Route path="/login" element={<LocationEcho />} />
        </Routes>
      </MemoryRouter>,
    );
    await act(async () => {
      await new Promise((r) => setTimeout(r, 25));
    });
    expect(screen.getByTestId('probe-status').textContent).toBe('checking');
    expect(screen.queryByTestId('location-echo')).toBeNull();
    unmountAbortErr();

    // Public /share/:token ignores kb:auth-unauthorized without redirecting away
    resetSessionGuardCache();
    const { unmount: unmountShareEvent } = render(
      <MemoryRouter initialEntries={['/share/pub-tok-999']}>
        <Routes>
          <Route path="/share/:token" element={<GuardProbe />} />
          <Route path="/login" element={<LocationEcho />} />
        </Routes>
      </MemoryRouter>,
    );
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:auth-unauthorized'));
    });
    expect(screen.getByTestId('probe-status').textContent).toBe('authenticated');
    expect(screen.queryByTestId('location-echo')).toBeNull();
    unmountShareEvent();

    // NODE_ENV=test preserves unmocked relative URL fetch degradation & 404 stub tolerance
    vi.stubEnv('NODE_ENV', 'test');
    resetSessionGuardCache();
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new TypeError('Failed to parse URL from /api/v1/setup/status'))),
    );
    const { unmount: unmountUnmocked } = render(
      <MemoryRouter initialEntries={['/projects/KAN']}>
        <Routes>
          <Route path="/projects/:projectKey" element={<GuardProbe />} />
          <Route path="/login" element={<LocationEcho />} />
        </Routes>
      </MemoryRouter>,
    );
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(screen.getByTestId('probe-status').textContent).toBe('authenticated');
    unmountUnmocked();

    resetSessionGuardCache();
    vi.stubGlobal(
      'fetch',
      makeSessionFetchMock({
        sessionResponse: () => Promise.resolve(new Response(null, { status: 404 })),
      }),
    );
    const { unmount: unmountTest404 } = render(
      <MemoryRouter initialEntries={['/projects/KAN']}>
        <Routes>
          <Route path="/projects/:projectKey" element={<GuardProbe />} />
          <Route path="/login" element={<LocationEcho />} />
        </Routes>
      </MemoryRouter>,
    );
    await act(async () => {
      await new Promise((r) => setTimeout(r, 20));
    });
    expect(screen.getByTestId('probe-status').textContent).toBe('authenticated');
    unmountTest404();
  });

  it('4. Concurrency & boundary limits: rapid concurrent kb:workspace-switched + kb:auth-unauthorized causes zero race leaks', async () => {
    vi.stubEnv('NODE_ENV', 'production');
    const pendingResolvers: ((res: Response) => void)[] = [];
    let sessionCallCount = 0;

    vi.stubGlobal(
      'fetch',
      makeSessionFetchMock({
        sessionResponse: () => {
          sessionCallCount += 1;
          if (sessionCallCount === 1) {
            return new Response(
              JSON.stringify({
                authenticated: true,
                mfa_pending: false,
                principal_id: 'prin-race',
                workspace_id: 'ws-1',
              }),
              { status: 200, headers: { 'Content-Type': 'application/json' } },
            );
          }
          return new Promise<Response>((resolve) => {
            pendingResolvers.push(resolve);
          });
        },
      }),
    );

    const { unmount } = render(
      <MemoryRouter initialEntries={['/projects/KAN']}>
        <Routes>
          <Route path="/projects/:projectKey" element={<GuardProbe />} />
          <Route path="/login" element={<LocationEcho />} />
        </Routes>
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('probe-status').textContent).toBe('authenticated');
      expect(screen.getByTestId('probe-ws').textContent).toBe('ws-1');
    });

    // Fire rapid workspace switch bursts while auth invalidation lands concurrently
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:workspace-switched', { detail: { workspaceId: 'ws-2' } }));
      window.dispatchEvent(new CustomEvent('kb:workspace-switched', { detail: { workspaceId: 'ws-3' } }));
    });

    await act(async () => {
      await new Promise((r) => setTimeout(r, 10));
    });

    act(() => {
      window.dispatchEvent(new CustomEvent('kb:auth-unauthorized'));
      // Subsequent workspace switch after auth invalidation must remain fail-closed
      window.dispatchEvent(new CustomEvent('kb:workspace-switched', { detail: { workspaceId: 'ws-4' } }));
    });

    await waitFor(() => {
      expect(screen.getByTestId('location-echo').textContent).toBe('/login?next=%2Fprojects%2FKAN');
    });

    // Even if stale in-flight session responses later resolve 200, state must NOT resurrect
    act(() => {
      for (const resolve of pendingResolvers) {
        resolve(
          new Response(
            JSON.stringify({
              authenticated: true,
              mfa_pending: false,
              principal_id: 'prin-race',
              workspace_id: 'ws-stale',
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
    });

    await act(async () => {
      await new Promise((r) => setTimeout(r, 15));
    });
    expect(screen.getByTestId('location-echo').textContent).toBe('/login?next=%2Fprojects%2FKAN');

    // Unmount and verify post-unmount event dispatch does not throw or leak
    unmount();
    expect(() => {
      window.dispatchEvent(new CustomEvent('kb:auth-unauthorized'));
      window.dispatchEvent(new CustomEvent('kb:auth-logout'));
      window.dispatchEvent(new CustomEvent('kb:workspace-switched', { detail: { workspaceId: 'ws-5' } }));
    }).not.toThrow();

    // Aborting mid-JSON decode during setup/session probes never mutates state after abort
    resetSessionGuardCache();
    let resolveSetupJson: ((val: { initialized: boolean }) => void) | undefined;
    let resolveSessionJson: ((val: { authenticated: boolean; workspace_id: string }) => void) | undefined;
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/api/v1/setup/status')) {
          return Promise.resolve({
            ok: true,
            status: 200,
            json: () =>
              new Promise<{ initialized: boolean }>((resolve) => {
                resolveSetupJson = resolve;
              }),
          } as unknown as Response);
        }
        return Promise.resolve({
          ok: true,
          status: 200,
          json: () =>
            new Promise<{ authenticated: boolean; workspace_id: string }>((resolve) => {
              resolveSessionJson = resolve;
            }),
        } as unknown as Response);
      }),
    );

    const { unmount: unmountJsonAbort1 } = render(
      <MemoryRouter initialEntries={['/projects/KAN']}>
        <Routes>
          <Route path="/projects/:projectKey" element={<GuardProbe />} />
          <Route path="/login" element={<LocationEcho />} />
        </Routes>
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(resolveSetupJson).toBeDefined();
    });
    unmountJsonAbort1();
    resolveSetupJson?.({ initialized: true });

    resetSessionGuardCache();
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/api/v1/setup/status')) {
          return Promise.resolve(new Response(JSON.stringify({ initialized: true }), { status: 200 }));
        }
        return Promise.resolve({
          ok: true,
          status: 200,
          json: () =>
            new Promise<{ authenticated: boolean; workspace_id: string }>((resolve) => {
              resolveSessionJson = resolve;
            }),
        } as unknown as Response);
      }),
    );
    const { unmount: unmountJsonAbort2 } = render(
      <MemoryRouter initialEntries={['/projects/KAN']}>
        <Routes>
          <Route path="/projects/:projectKey" element={<GuardProbe />} />
          <Route path="/login" element={<LocationEcho />} />
        </Routes>
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(resolveSessionJson).toBeDefined();
    });
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:auth-unauthorized'));
    });
    resolveSessionJson?.({ authenticated: true, workspace_id: 'ws-never' });
    await waitFor(() => {
      expect(screen.getByTestId('location-echo').textContent).toBe('/login?next=%2Fprojects%2FKAN');
    });
    unmountJsonAbort2();
  });
});
