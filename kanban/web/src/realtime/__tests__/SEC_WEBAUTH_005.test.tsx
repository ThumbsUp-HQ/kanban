// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, RouterProvider, Routes, useNavigate } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { App } from '../../App';
import { createAppRouter } from '../../app/routes';
import { ShellPanelsProvider } from '../../app/shellPanels';
import { ThemeProvider } from '../../theme/ThemeProvider';
import { resetSessionGuardCache } from '../../features/auth/useSessionGuard';
import {
  RealtimeClient,
  RealtimeProvider,
  getRealtimeClient,
  isPublicAuthRoute,
  setRealtimeClient,
} from '../index';

class FakeWebSocket {
  static readonly OPEN = 1;
  static instances: FakeWebSocket[] = [];
  readyState = 0;
  sent: string[] = [];
  closed = false;
  onopen: (() => void) | null = null;
  onclose: ((ev?: CloseEvent) => void) | null = null;
  onmessage: ((e: MessageEvent) => void) | null = null;
  constructor(readonly url: string) {
    FakeWebSocket.instances.push(this);
  }
  send(data: string): void {
    this.sent.push(data);
  }
  close(): void {
    this.closed = true;
    this.readyState = 3;
  }
  open(): void {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.();
  }
  push(data: unknown): void {
    this.onmessage?.({
      data: typeof data === 'string' ? data : JSON.stringify(data),
    } as MessageEvent);
  }
}

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  closed = false;
  constructor(readonly url: string) {
    FakeEventSource.instances.push(this);
  }
  addEventListener(): void {
    // no-op
  }
  close(): void {
    this.closed = true;
  }
}

const SAMPLE_SHARE_MANIFEST = {
  share_id: 'shr-1',
  project: {
    id: 'proj-1',
    identifier: 'KAN',
    name: 'Kanban Platform',
    workflow_states: [
      { id: 'st-1', name: 'Todo', state_group: 'unstarted', sort_order: 1, is_default: true },
    ],
    priorities: [],
    labels: [],
  },
  share_name: 'Public Roadmap',
  default_view: 'list',
  shared_views: ['list', 'board'],
  metadata_policy: {
    show_descriptions: true,
    show_fields: false,
    show_assignees: false,
    show_comments: false,
    show_reactions: false,
    show_history: false,
    show_attachments: false,
  },
};

function makeAppFetchMock(options: {
  sessionCalls?: string[];
  shareCalls?: string[];
  workspaceId?: string;
} = {}) {
  const workspaceId = options.workspaceId ?? 'ws-1';
  return vi.fn((input: RequestInfo | URL) => {
    const url =
      typeof input === 'string'
        ? input
        : input instanceof URL
          ? input.href
          : input.url;

    if (url.includes('/api/v1/auth/session')) {
      options.sessionCalls?.push(url);
      return Promise.resolve(
        new Response(
          JSON.stringify({
            authenticated: true,
            mfa_pending: false,
            principal_id: 'prin-1',
            workspace_id: workspaceId,
            aal_level: 2,
            csrf_token: 'csrf-tok-1',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    }

    if (url.includes('/api/v1/setup/status')) {
      return Promise.resolve(
        new Response(JSON.stringify({ initialized: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    }

    if (url.includes('/api/v1/public/shares/')) {
      options.shareCalls?.push(url);
      if (url.includes('/issues')) {
        return Promise.resolve(
          new Response(JSON.stringify({ items: [], total: 0 }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify(SAMPLE_SHARE_MANIFEST), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    }

    if (url.includes('/api/v1/workspaces')) {
      return Promise.resolve(
        new Response(
          JSON.stringify([
            { id: workspaceId, name: 'Primary Workspace', slug: 'primary', is_current: true },
          ]),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    }

    if (url.includes('/api/v1/projects/KAN/issues')) {
      return Promise.resolve(
        new Response(JSON.stringify({ items: [], total: 0 }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    }

    if (url.includes('/api/v1/projects/KAN/states')) {
      return Promise.resolve(
        new Response(
          JSON.stringify([
            { id: 'st-todo', name: 'Todo', group: 'unstarted', sort_order: 1 },
          ]),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    }

    if (url.includes('/api/v1/projects/KAN')) {
      return Promise.resolve(
        new Response(
          JSON.stringify({
            id: 'proj-1',
            identifier: 'KAN',
            name: 'Kanban Platform',
            workspace_id: workspaceId,
            capabilities: ['VIEW', 'EDIT', 'ADMIN'],
            is_project_admin: true,
          }),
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

    if (url.includes('/api/v1/auth/providers')) {
      return Promise.resolve(
        new Response(JSON.stringify({ cards: [], providers: [] }), {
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
            handle: 'architect',
            display_name: 'Security Architect',
            is_server_admin: false,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    }

    if (url.includes('/api/v1/notifications')) {
      return Promise.resolve(
        new Response(JSON.stringify({ items: [], unread_count: 0 }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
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

async function flushAsync(ticks = 6): Promise<void> {
  await act(async () => {
    for (let i = 0; i < ticks; i += 1) {
      await Promise.resolve();
    }
  });
}

describe('SEC-WEBAUTH-005 (KAN-765): Router-Scoped RealtimeProvider, Fail-Closed Null Session & Dev Bridge Gating', () => {
  let queryClient: QueryClient;
  let originalClient: RealtimeClient;
  let originalPathname: string;

  beforeEach(() => {
    originalClient = getRealtimeClient();
    originalPathname = window.location.pathname;
    FakeWebSocket.instances = [];
    FakeEventSource.instances = [];
    vi.stubGlobal('WebSocket', FakeWebSocket);
    vi.stubGlobal('EventSource', FakeEventSource);
    const freshClient = new RealtimeClient({ random: () => 0.5 });
    setRealtimeClient(freshClient);
    queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    resetSessionGuardCache();
    delete (window as unknown as { __kanbanRealtimeClient?: unknown }).__kanbanRealtimeClient;
  });

  afterEach(() => {
    getRealtimeClient().close();
    setRealtimeClient(originalClient);
    resetSessionGuardCache();
    queryClient.clear();
    delete (window as unknown as { __kanbanRealtimeClient?: unknown }).__kanbanRealtimeClient;
    window.history.pushState({}, '', originalPathname || '/');
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('1. Authorized happy-path non-regression: authenticated workspace & project shells mount RealtimeProvider, connect /ws, receive live updates, and switch workspaces', async () => {
    vi.stubGlobal('fetch', makeAppFetchMock());

    const router = createAppRouter(['/projects/KAN/issues'], false);
    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <RouterProvider router={router} />
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(FakeWebSocket.instances.length).toBeGreaterThanOrEqual(1);
    });

    const activeClient = getRealtimeClient();
    expect(activeClient.isSessionAllowed()).toBe(true);

    const sock = FakeWebSocket.instances.at(-1);
    expect(sock?.url).toContain('/ws');

    const received: string[] = [];
    const unsub = activeClient.subscribe('project:KAN', (ev) => {
      received.push(ev.id);
    });

    act(() => {
      sock?.open();
      sock?.push({
        type: 'event',
        topic: 'issue.updated',
        channel: 'project:KAN',
        event_id: 'ev-765-1',
        object_id: 'obj-1',
        payload: { key: 'KAN-1', project_key: 'KAN' },
      });
    });

    expect(activeClient.state).toBe('open');
    expect(received).toEqual(['ev-765-1']);

    // Workspace switch reconnects cleanly
    const countBeforeSwitch = FakeWebSocket.instances.length;
    act(() => {
      activeClient.setSession({
        authenticated: true,
        mfa_pending: false,
        principal_id: 'prin-1',
        workspace_id: 'ws-2',
      });
    });
    expect(FakeWebSocket.instances.length).toBe(countBeforeSwitch + 1);
    expect(sock?.closed).toBe(true);

    unsub();
    unmount();
    expect(activeClient.state).toBe('closed');
    expect(activeClient.isSessionAllowed()).toBe(false);
  });

  it('2a. Exploit closure: in-SPA navigation from authenticated shell to /share/:token unmounts RealtimeProvider, closes /ws, clears session, and triggers zero session or ws calls on /share', async () => {
    const sessionCalls: string[] = [];
    const shareCalls: string[] = [];
    vi.stubGlobal('fetch', makeAppFetchMock({ sessionCalls, shareCalls }));

    const router = createAppRouter(['/'], false);
    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <RouterProvider router={router} />
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(FakeWebSocket.instances.length).toBe(1);
    });
    const authSocket = FakeWebSocket.instances[0];
    act(() => {
      authSocket?.open();
    });
    expect(getRealtimeClient().state).toBe('open');
    expect(
      (window as unknown as { __kanbanRealtimeClient?: RealtimeClient }).__kanbanRealtimeClient,
    ).toBe(getRealtimeClient());

    // Record counts before in-SPA navigation to /share/:token
    const wsCountBeforeShare = FakeWebSocket.instances.length;
    const sessionCountBeforeShare = sessionCalls.length;

    await act(async () => {
      await router.navigate('/share/tok-secret-123');
    });
    await flushAsync();

    // RealtimeProvider unmounted: socket closed, session cleared, window bridge removed
    expect(authSocket?.closed).toBe(true);
    expect(getRealtimeClient().state).toBe('closed');
    expect(getRealtimeClient().isSessionAllowed()).toBe(false);
    expect(
      (window as unknown as { __kanbanRealtimeClient?: RealtimeClient }).__kanbanRealtimeClient,
    ).toBeUndefined();

    // Zero new /ws or /api/v1/auth/session calls while on /share/:token
    await waitFor(() => {
      expect(shareCalls.length).toBeGreaterThanOrEqual(1);
    });
    expect(FakeWebSocket.instances.length).toBe(wsCountBeforeShare);
    expect(FakeEventSource.instances.length).toBe(0);
    expect(sessionCalls.length).toBe(sessionCountBeforeShare);

    unmount();
  });

  it('2b. Exploit closure: /login, /setup, /oauth/device, /activate, /docs, /help, and /__dev never mount RealtimeProvider or open /ws', async () => {
    const publicRoutes = [
      '/login',
      '/setup',
      '/oauth/device',
      '/activate',
      '/docs',
      '/docs/getting-started',
      '/help',
      '/help/api',
      '/__dev/tokens',
    ];

    for (const route of publicRoutes) {
      FakeWebSocket.instances = [];
      FakeEventSource.instances = [];
      const sessionCalls: string[] = [];
      vi.stubGlobal('fetch', makeAppFetchMock({ sessionCalls }));

      const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      const router = createAppRouter([route], true);
      const { unmount } = render(
        <QueryClientProvider client={qc}>
          <ThemeProvider>
            <ShellPanelsProvider>
              <RouterProvider router={router} />
            </ShellPanelsProvider>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      await flushAsync();
      expect(FakeWebSocket.instances).toHaveLength(0);
      expect(FakeEventSource.instances).toHaveLength(0);
      expect(
        (window as unknown as { __kanbanRealtimeClient?: RealtimeClient }).__kanbanRealtimeClient,
      ).toBeUndefined();
      // /oauth/device & /activate use DeviceActivationRouteGuard and /login checks existing login/MFA state,
      // while public docs/help/__dev/share must never call /api/v1/auth/session at all.
      if (route !== '/oauth/device' && route !== '/activate' && route !== '/login' && route !== '/setup') {
        expect(sessionCalls).toHaveLength(0);
      }

      unmount();
      qc.clear();
    }
  });

  it('2c. Exploit closure: standalone RealtimeProvider defense-in-depth blocks /share, /docs, /help, /__dev, /oauth/device, /activate, /login, /setup and closes on in-router public transitions', async () => {
    window.history.pushState({}, '', '/');
    expect(isPublicAuthRoute()).toBe(false);
    expect(isPublicAuthRoute('')).toBe(false);
    expect(isPublicAuthRoute('/')).toBe(false);
    expect(isPublicAuthRoute('/projects/KAN/docs')).toBe(false);
    for (const pub of [
      '/share',
      '/share/tok-1',
      '/login',
      '/login/sso',
      '/setup',
      '/oauth/device',
      '/activate',
      '/docs',
      '/docs#anchor',
      '/docs/intro?tab=1#top',
      '/help',
      '/help/webhooks',
      '/__dev',
      '/__dev/drawer',
    ]) {
      expect(isPublicAuthRoute(pub)).toBe(true);
    }

    const sessionCalls: string[] = [];
    vi.stubGlobal('fetch', makeAppFetchMock({ sessionCalls }));

    const client = new RealtimeClient({ random: () => 0.5 });
    const connectSpy = vi.spyOn(client, 'connect');
    const closeSpy = vi.spyOn(client, 'close');

    let navigateToShare: (() => void) | null = null;
    function NavHarness({ label }: { label: string }) {
      const navigate = useNavigate();
      navigateToShare = () => {
        void navigate('/share/tok-9');
      };
      return <div data-testid="nav-path">{label}</div>;
    }

    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/']}>
          <RealtimeProvider client={client} autoConnect={true}>
            <Routes>
              <Route path="/" element={<NavHarness label="auth" />} />
              <Route path="/share/:token" element={<NavHarness label="share" />} />
            </Routes>
          </RealtimeProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(connectSpy).toHaveBeenCalledTimes(1);
    });
    expect(client.state).toBe('connecting');

    act(() => {
      navigateToShare?.();
    });

    await flushAsync();
    expect(screen.getByTestId('nav-path').textContent).toBe('share');
    expect(closeSpy).toHaveBeenCalled();
    expect(client.state).toBe('closed');
    expect(client.isSessionAllowed()).toBe(false);

    unmount();

    // Standalone RealtimeProvider outside any Router reacts to popstate and unmounts open stale sockets cleanly
    window.history.pushState({}, '', '/');
    const staticClient = new RealtimeClient({ random: () => 0.5 });
    const staticConnectSpy = vi.spyOn(staticClient, 'connect');
    const staticCloseSpy = vi.spyOn(staticClient, 'close');
    const { unmount: unmountStatic } = render(
      <QueryClientProvider client={queryClient}>
        <RealtimeProvider client={staticClient} autoConnect={true}>
          <div>Static Standalone</div>
        </RealtimeProvider>
      </QueryClientProvider>,
    );
    await waitFor(() => {
      expect(staticConnectSpy).toHaveBeenCalledTimes(1);
    });
    window.history.pushState({}, '', '/help/guides');
    act(() => {
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    await flushAsync();
    expect(staticCloseSpy).toHaveBeenCalled();
    expect(staticClient.state).toBe('closed');

    // Force open state even with null session to exercise unmount defensive close()
    staticClient.state = 'open';
    unmountStatic();
    expect(staticClient.state).toBe('closed');
  });

  it('2d. Exploit closure: RealtimeClient.isSessionAllowed() fails closed on null session and connect()/reconnect() open zero sockets', () => {
    const nullClient = new RealtimeClient();
    expect(nullClient.getSession()).toBeNull();
    expect(nullClient.isSessionAllowed()).toBe(false);
    nullClient.connect();
    expect(nullClient.state).toBe('closed');
    expect(FakeWebSocket.instances).toHaveLength(0);

    nullClient.reconnect();
    expect(nullClient.state).toBe('closed');
    expect(FakeWebSocket.instances).toHaveLength(0);

    nullClient.setSession(null);
    expect(nullClient.isSessionAllowed()).toBe(false);

    nullClient.setSession({ authenticated: false, mfa_pending: false });
    expect(nullClient.isSessionAllowed()).toBe(false);
    nullClient.connect();
    expect(FakeWebSocket.instances).toHaveLength(0);

    nullClient.setSession({ authenticated: true, mfa_pending: true });
    expect(nullClient.isSessionAllowed()).toBe(false);
    nullClient.connect();
    expect(FakeWebSocket.instances).toHaveLength(0);
  });

  it('2e. Exploit closure: production mode (DEV=false, VITE_ENABLE_STORY unset) never exposes window.__kanbanRealtimeClient and cleans stale refs', () => {
    vi.stubEnv('DEV', false);
    vi.stubEnv('VITE_ENABLE_STORY', '');

    const client = new RealtimeClient();
    // Pre-seed stale reference matching client to verify active cleanup
    (window as unknown as { __kanbanRealtimeClient?: RealtimeClient }).__kanbanRealtimeClient =
      client;

    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <RealtimeProvider
          client={client}
          autoConnect={false}
          session={{ authenticated: true, mfa_pending: false }}
        >
          <div data-testid="prod-child">Prod</div>
        </RealtimeProvider>
      </QueryClientProvider>,
    );

    expect(screen.getByTestId('prod-child')).toBeDefined();
    expect(
      (window as unknown as { __kanbanRealtimeClient?: RealtimeClient }).__kanbanRealtimeClient,
    ).toBeUndefined();

    // Even if another client ref is unrelated, unmount doesn't touch foreign refs
    const foreignClient = new RealtimeClient();
    (window as unknown as { __kanbanRealtimeClient?: RealtimeClient }).__kanbanRealtimeClient =
      foreignClient;
    unmount();
    expect(
      (window as unknown as { __kanbanRealtimeClient?: RealtimeClient }).__kanbanRealtimeClient,
    ).toBe(foreignClient);
  });

  it('2f. Exploit closure: <App /> on /share/:token and /__dev/drawer never mounts RealtimeProvider or exposes window.__kanbanRealtimeClient', async () => {
    vi.stubGlobal('fetch', makeAppFetchMock());

    // 1. /share/:token via <App /> in production mode
    vi.stubEnv('DEV', false);
    vi.stubEnv('VITE_ENABLE_STORY', '0');
    window.history.pushState({}, '', '/share/shr_app_test');
    const { unmount: unmountShareApp } = render(
      <ThemeProvider>
        <App />
      </ThemeProvider>,
    );
    await flushAsync(8);
    expect(FakeWebSocket.instances).toHaveLength(0);
    expect(
      (window as unknown as { __kanbanRealtimeClient?: RealtimeClient }).__kanbanRealtimeClient,
    ).toBeUndefined();
    unmountShareApp();

    // 2. /__dev/drawer via <App /> in story mode must NOT wrap in RealtimeProvider
    vi.stubEnv('VITE_ENABLE_STORY', '1');
    window.history.pushState({}, '', '/__dev/drawer');
    const { unmount: unmountDrawerApp } = render(
      <ThemeProvider>
        <App />
      </ThemeProvider>,
    );
    await flushAsync(4);
    expect(screen.getByTestId('drawer-story')).toBeDefined();
    expect(FakeWebSocket.instances).toHaveLength(0);
    expect(
      (window as unknown as { __kanbanRealtimeClient?: RealtimeClient }).__kanbanRealtimeClient,
    ).toBeUndefined();
    unmountDrawerApp();
  });

  it('3. Environment & mode compatibility parity: VITE_ENABLE_STORY=1 exposes bridge on authenticated routes, and setSession autoConnect options behave deterministically', () => {
    vi.stubEnv('DEV', false);
    vi.stubEnv('VITE_ENABLE_STORY', '1');

    const client = new RealtimeClient();
    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <RealtimeProvider
          client={client}
          autoConnect={false}
          session={{ authenticated: true, mfa_pending: false }}
        >
          <div data-testid="story-auth">Story Bridge</div>
        </RealtimeProvider>
      </QueryClientProvider>,
    );

    expect(
      (window as unknown as { __kanbanRealtimeClient?: RealtimeClient }).__kanbanRealtimeClient,
    ).toBe(client);
    unmount();
    expect(
      (window as unknown as { __kanbanRealtimeClient?: RealtimeClient }).__kanbanRealtimeClient,
    ).toBeUndefined();

    // Verify setSession({ autoConnect: false }) workspace switch while closed vs open
    const c2 = new RealtimeClient({
      session: { authenticated: true, mfa_pending: false, workspace_id: 'ws-a' },
    });
    c2.setSession(
      { authenticated: true, mfa_pending: false, workspace_id: 'ws-b' },
      { autoConnect: false },
    );
    expect(c2.state).toBe('closed');
    c2.connect();
    expect(c2.state).toBe('connecting');
    c2.setSession(
      { authenticated: true, mfa_pending: false, workspace_id: 'ws-c' },
      { autoConnect: false },
    );
    expect(c2.state).toBe('connecting');
    c2.close();
  });

  it('4. Resource, concurrency & boundary limits: rapid auth -> /share/:token -> auth route switches leak zero sockets or timers', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.stubGlobal('fetch', makeAppFetchMock());

    const router = createAppRouter(['/'], false);
    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <RouterProvider router={router} />
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    for (let i = 0; i < 4; i += 1) {
      await act(async () => {
        await router.navigate('/projects/KAN/issues');
      });
      await flushAsync(4);
      const activeSocketsWhileAuth = FakeWebSocket.instances.filter((s) => !s.closed);
      expect(activeSocketsWhileAuth.length).toBeLessThanOrEqual(1);

      await act(async () => {
        await router.navigate(`/share/tok-cycle-${String(i)}`);
      });
      await flushAsync(4);
      const activeSocketsOnShare = FakeWebSocket.instances.filter((s) => !s.closed);
      expect(activeSocketsOnShare).toHaveLength(0);
      expect(getRealtimeClient().state).toBe('closed');
      expect(getRealtimeClient().isSessionAllowed()).toBe(false);
    }

    unmount();
    expect(FakeWebSocket.instances.every((s) => s.closed)).toBe(true);
    vi.useRealTimers();
  });
});
