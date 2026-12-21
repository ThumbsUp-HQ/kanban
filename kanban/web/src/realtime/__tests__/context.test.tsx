// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { act, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, RouterProvider, Routes, useNavigate } from 'react-router';
import { RealtimeClient } from '../../api/realtime';
import { createAppRouter } from '../../app/routes';
import { ShellPanelsProvider } from '../../app/shellPanels';
import { ThemeProvider } from '../../theme/ThemeProvider';
import { resetSessionGuardCache } from '../../features/auth/useSessionGuard';
import { RealtimeProvider, isAuthStorageKey, useRealtimeClient } from '../context';
import { getRealtimeClient, setRealtimeClient } from '../../api/realtime';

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

  closeWithCode(code: number): void {
    this.readyState = 3;
    this.onclose?.(new CloseEvent('close', { code }));
  }
}

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  closed = false;
  onerror: ((ev: Event) => void) | null = null;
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

function makeSessionResponse(
  body: unknown,
  status = 200,
): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function makeRouterFetchMock(overrides?: {
  onSession?: () => Promise<Response>;
}) {
  return vi.fn((input: RequestInfo | URL) => {
    const url =
      typeof input === 'string'
        ? input
        : input instanceof URL
          ? input.href
          : input.url;

    if (url.includes('/api/v1/auth/session')) {
      if (overrides?.onSession) {
        return overrides.onSession();
      }
      return Promise.resolve(
        makeSessionResponse({
          authenticated: true,
          mfa_pending: false,
          principal_id: 'prin-1',
          workspace_id: 'ws-1',
          aal_level: 2,
          csrf_token: 'csrf-1',
        }),
      );
    }
    if (url.includes('/api/v1/setup/status')) {
      return Promise.resolve(makeSessionResponse({ initialized: true }));
    }
    if (url.includes('/api/v1/workspaces')) {
      return Promise.resolve(
        makeSessionResponse([{ id: 'ws-1', name: 'Primary', slug: 'primary', is_current: true }]),
      );
    }
    if (url.includes('/api/v1/projects/KAN/issues')) {
      return Promise.resolve(makeSessionResponse({ items: [], total: 0 }));
    }
    if (url.includes('/api/v1/projects/KAN/states')) {
      return Promise.resolve(makeSessionResponse([]));
    }
    if (url.includes('/api/v1/projects/KAN')) {
      return Promise.resolve(
        makeSessionResponse({
          id: 'proj-1',
          identifier: 'KAN',
          name: 'Kanban',
          workspace_id: 'ws-1',
          capabilities: ['VIEW', 'EDIT', 'ADMIN'],
          is_project_admin: true,
        }),
      );
    }
    if (url.includes('/api/v1/projects')) {
      return Promise.resolve(makeSessionResponse({ items: [] }));
    }
    if (url.includes('/api/v1/auth/me')) {
      return Promise.resolve(
        makeSessionResponse({
          id: 'prin-1',
          handle: 'architect',
          display_name: 'Architect',
          is_server_admin: true,
          is_workspace_admin: true,
          workspace_role: 'WORKSPACE_ADMIN',
        }),
      );
    }
    if (url.includes('/api/v1/notifications')) {
      return Promise.resolve(makeSessionResponse({ items: [], unread_count: 0 }));
    }
    if (url.includes('/api/v1/public/shares/') && url.includes('/issues')) {
      return Promise.resolve(
        makeSessionResponse({
          items: [],
          total: 0,
          total_project: 0,
          state_counts: { 'st-1': 0 },
          has_more: false,
          next_offset: null,
        }),
      );
    }
    if (url.includes('/api/v1/public/shares/')) {
      return Promise.resolve(
        makeSessionResponse({
          share_id: 'shr-1',
          project: {
            id: 'proj-1',
            identifier: 'KAN',
            name: 'Kanban',
            workflow_states: [
              { id: 'st-1', name: 'Todo', state_group: 'unstarted', sort_order: 1, is_default: true },
            ],
            priorities: [],
            labels: [],
          },
          share_name: 'Public',
          default_view: 'list',
          shared_views: ['list'],
          metadata_policy: {
            show_descriptions: true,
            show_fields: false,
            show_assignees: false,
            show_comments: false,
            show_reactions: false,
            show_history: false,
            show_attachments: false,
          },
        }),
      );
    }
    if (url.includes('/api/v1/auth/webauthn/credentials')) {
      return Promise.resolve(makeSessionResponse([]));
    }
    return Promise.resolve(makeSessionResponse({ detail: 'not mocked' }, 404));
  });
}

describe('KAN-865 RealtimeProvider filtered storage, recovery, and refcounted singleton', () => {
  let queryClient: QueryClient;
  let originalSingleton: RealtimeClient;

  beforeEach(() => {
    originalSingleton = getRealtimeClient();
    FakeWebSocket.instances = [];
    FakeEventSource.instances = [];
    vi.stubGlobal('WebSocket', FakeWebSocket);
    vi.stubGlobal('EventSource', FakeEventSource);
    Object.defineProperty(window.navigator, 'onLine', { configurable: true, value: true });
    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'visible' });
    setRealtimeClient(new RealtimeClient({ random: () => 0.5 }));
    queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    resetSessionGuardCache();
  });

  afterEach(() => {
    getRealtimeClient().close();
    setRealtimeClient(originalSingleton);
    resetSessionGuardCache();
    queryClient.clear();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('ignores unrelated storage events (theme, sidebar, drafts) and verifies session/principal change for auth keys', async () => {
    expect(isAuthStorageKey('kb_theme')).toBe(false);
    expect(isAuthStorageKey('kb_sidebar_collapsed')).toBe(false);
    expect(isAuthStorageKey('kb.drafts.v1')).toBe(false);
    expect(isAuthStorageKey('kb_passkey_preferred')).toBe(false);
    expect(isAuthStorageKey('kb_auth_session')).toBe(true);
    expect(isAuthStorageKey('kb_logout')).toBe(true);
    expect(isAuthStorageKey(null)).toBe(true);

    let currentSession: Record<string, unknown> = {
      authenticated: true,
      mfa_pending: false,
      principal_id: 'prin-1',
      workspace_id: 'ws-1',
    };
    const fetchMock = makeRouterFetchMock({
      onSession: () => Promise.resolve(makeSessionResponse(currentSession)),
    });
    vi.stubGlobal('fetch', fetchMock);

    const client = new RealtimeClient({ random: () => 0.5 });
    const closeSpy = vi.spyOn(client, 'close');

    render(
      <QueryClientProvider client={queryClient}>
        <RealtimeProvider client={client} autoConnect={true}>
          <div>App</div>
        </RealtimeProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(FakeWebSocket.instances).toHaveLength(1);
    });
    act(() => {
      FakeWebSocket.instances[0]?.open();
    });
    expect(client.state).toBe('open');
    closeSpy.mockClear();
    const fetchCountAfterOpen = fetchMock.mock.calls.length;

    // 1. Unrelated storage events must be ignored completely (zero fetch, zero close)
    act(() => {
      window.dispatchEvent(new StorageEvent('storage', { key: 'kb_theme', newValue: 'dark' }));
      window.dispatchEvent(new StorageEvent('storage', { key: 'kb_sidebar_collapsed', newValue: '1' }));
      window.dispatchEvent(new StorageEvent('storage', { key: 'kb.drafts.v1', newValue: '{}' }));
    });
    expect(fetchMock.mock.calls.length).toBe(fetchCountAfterOpen);
    expect(closeSpy).not.toHaveBeenCalled();
    expect(client.state).toBe('open');

    // 2. Auth storage event or localStorage.clear() where server session is STILL the same user -> stays open!
    act(() => {
      window.dispatchEvent(new StorageEvent('storage', { key: null }));
    });
    await waitFor(() => {
      expect(fetchMock.mock.calls.length).toBe(fetchCountAfterOpen + 1);
    });
    expect(closeSpy).not.toHaveBeenCalled();
    expect(client.state).toBe('open');

    // 3. Auth storage event where server session truly logged out -> closes client!
    currentSession = { authenticated: false, mfa_pending: false };
    act(() => {
      window.dispatchEvent(new StorageEvent('storage', { key: 'kb_auth_logout', newValue: '1' }));
    });
    await waitFor(() => {
      expect(client.state).toBe('closed');
    });
    expect(closeSpy).toHaveBeenCalled();
  });

  it('preserves active session on transient 503/network error and recovers on online, visibilitychange, and healthy session recovery', async () => {
    let mode: 'healthy' | '503' | 'network-error' = 'healthy';
    const fetchMock = makeRouterFetchMock({
      onSession: () => {
        if (mode === 'network-error') {
          return Promise.reject(new Error('ETIMEDOUT'));
        }
        if (mode === '503') {
          return Promise.resolve(makeSessionResponse({ detail: 'unavailable' }, 503));
        }
        return Promise.resolve(
          makeSessionResponse({
            authenticated: true,
            mfa_pending: false,
            principal_id: 'prin-1',
            workspace_id: 'ws-1',
          }),
        );
      },
    });
    vi.stubGlobal('fetch', fetchMock);

    const client = new RealtimeClient({ random: () => 0.5 });

    render(
      <QueryClientProvider client={queryClient}>
        <RealtimeProvider client={client} autoConnect={true}>
          <div>Resilient</div>
        </RealtimeProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(FakeWebSocket.instances).toHaveLength(1);
    });
    act(() => {
      FakeWebSocket.instances[0]?.open();
    });
    expect(client.state).toBe('open');

    // Transient 503 and network error during session refetch MUST NOT tear down valid session
    mode = '503';
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: ['auth', 'session'] });
    });
    expect(client.isSessionAllowed()).toBe(true);
    expect(client.state).toBe('open');

    mode = 'network-error';
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: ['auth', 'session'] });
    });
    expect(client.isSessionAllowed()).toBe(true);
    expect(client.state).toBe('open');

    // Simulate offline -> online recovery without page reload
    mode = 'healthy';
    act(() => {
      Object.defineProperty(window.navigator, 'onLine', { configurable: true, value: false });
      window.dispatchEvent(new Event('offline'));
    });
    expect(client.state).toBe('closed');

    vi.useFakeTimers();
    act(() => {
      Object.defineProperty(window.navigator, 'onLine', { configurable: true, value: true });
      window.dispatchEvent(new Event('online'));
    });
    expect(client.state).toBe('reconnecting');
    act(() => {
      vi.runOnlyPendingTimers();
    });
    expect(FakeWebSocket.instances.length).toBeGreaterThanOrEqual(2);
    act(() => {
      FakeWebSocket.instances.at(-1)?.open();
    });
    expect(client.state).toBe('open');
  });

  it('reference-counts RealtimeProvider across ProjectRouteContainer and RootShellLayout swaps without closing singleton mid-navigation', async () => {
    vi.stubGlobal('fetch', makeRouterFetchMock());

    const router = createAppRouter(['/projects/KAN/issues'], false);
    const activeClient = getRealtimeClient();
    const closeSpy = vi.spyOn(activeClient, 'close');
    const setSessionSpy = vi.spyOn(activeClient, 'setSession');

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
    const sock = FakeWebSocket.instances.at(-1);
    act(() => {
      sock?.open();
    });
    expect(activeClient.state).toBe('open');
    closeSpy.mockClear();
    setSessionSpy.mockClear();

    // Navigate from ProjectRouteContainer -> RootShellLayout (/admin/diagnostics and /settings/profile)
    await act(async () => {
      await router.navigate('/admin/diagnostics');
    });
    expect(closeSpy).not.toHaveBeenCalled();
    expect(setSessionSpy).not.toHaveBeenCalledWith(null, expect.anything());
    expect(activeClient.state).toBe('open');
    expect(sock?.closed).toBe(false);

    await act(async () => {
      await router.navigate('/settings/profile');
    });
    expect(closeSpy).not.toHaveBeenCalled();
    expect(activeClient.state).toBe('open');

    // Navigate back to project -> still open with zero mid-navigation closes
    await act(async () => {
      await router.navigate('/projects/KAN/issues');
    });
    expect(closeSpy).not.toHaveBeenCalled();
    expect(activeClient.state).toBe('open');

    // Now navigate to public /share/:token -> unmounts all providers -> closes immediately!
    await act(async () => {
      await router.navigate('/share/tok-public');
    });
    expect(closeSpy).toHaveBeenCalled();
    expect(activeClient.state).toBe('closed');
    expect(activeClient.isSessionAllowed()).toBe(false);

    unmount();
  });

  it('also preserves refcounted singleton across direct sibling RealtimeProvider swaps without outer layout', async () => {
    vi.stubGlobal('fetch', makeRouterFetchMock());
    const sharedClient = new RealtimeClient({ random: () => 0.5 });
    setRealtimeClient(sharedClient);
    const closeSpy = vi.spyOn(sharedClient, 'close');

    let goToRoot: (() => void) | null = null;
    let goToShare: (() => void) | null = null;

    function ProjectPage() {
      const navigate = useNavigate();
      const c = useRealtimeClient();
      goToRoot = () => void navigate('/settings/profile');
      return <div data-testid="proj">{c.state}</div>;
    }

    function RootPage() {
      const navigate = useNavigate();
      const c = useRealtimeClient();
      goToShare = () => void navigate('/share/tok');
      return <div data-testid="root">{c.state}</div>;
    }

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/projects/KAN/issues']}>
          <Routes>
            <Route
              path="/projects/:projectKey/issues"
              element={
                <RealtimeProvider>
                  <ProjectPage />
                </RealtimeProvider>
              }
            />
            <Route
              path="/settings/profile"
              element={
                <RealtimeProvider>
                  <RootPage />
                </RealtimeProvider>
              }
            />
            <Route path="/share/:token" element={<div data-testid="share">public</div>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(FakeWebSocket.instances).toHaveLength(1);
    });
    act(() => {
      FakeWebSocket.instances[0]?.open();
    });
    expect(screen.getByTestId('proj').textContent).toBe('open');
    closeSpy.mockClear();

    act(() => {
      goToRoot?.();
    });
    expect(screen.getByTestId('root').textContent).toBe('open');
    expect(closeSpy).not.toHaveBeenCalled();
    expect(sharedClient.state).toBe('open');

    act(() => {
      goToShare?.();
    });
    expect(screen.getByTestId('share')).toBeDefined();
    expect(closeSpy).toHaveBeenCalledTimes(1);
    expect(sharedClient.state).toBe('closed');
  });

  it('handles controlled propSession storage diffs, principal/workspace switch on storage, 401 session revocation, and visibilitychange recovery', async () => {
    const controlledClient = new RealtimeClient({ random: () => 0.5 });
    const closeSpy = vi.spyOn(controlledClient, 'close');

    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <RealtimeProvider
          client={controlledClient}
          autoConnect={true}
          session={{
            authenticated: true,
            mfa_pending: false,
            principal_id: 'prin-1',
            workspace_id: 'ws-1',
          }}
        >
          <div>Controlled</div>
        </RealtimeProvider>
      </QueryClientProvider>,
    );

    act(() => {
      FakeWebSocket.instances.at(-1)?.open();
    });
    expect(controlledClient.state).toBe('open');
    closeSpy.mockClear();

    // Unchanged JSON / raw principal / key=null / logout='0' do not close
    act(() => {
      window.dispatchEvent(
        new StorageEvent('storage', {
          key: 'kb_auth_session',
          newValue: JSON.stringify({
            authenticated: true,
            principal_id: 'prin-1',
            workspace_id: 'ws-1',
          }),
        }),
      );
      window.dispatchEvent(
        new StorageEvent('storage', { key: 'kb_auth_principal', newValue: 'prin-1' }),
      );
      window.dispatchEvent(new StorageEvent('storage', { key: 'kb_logout', newValue: '0' }));
      window.dispatchEvent(new StorageEvent('storage', { key: null }));
    });
    expect(closeSpy).not.toHaveBeenCalled();

    // Controlled JSON with authenticated:false closes client
    act(() => {
      window.dispatchEvent(
        new StorageEvent('storage', {
          key: 'kb_auth_session',
          newValue: JSON.stringify({ authenticated: false }),
        }),
      );
    });
    expect(closeSpy).toHaveBeenCalledTimes(1);

    // Controlled non-JSON / removal / mfa_pending storage events
    controlledClient.state = 'open';
    act(() => {
      window.dispatchEvent(
        new StorageEvent('storage', { key: 'kb_auth_token', oldValue: 'a', newValue: 'b' }),
      );
    });
    expect(closeSpy).toHaveBeenCalledTimes(2);
    controlledClient.state = 'open';
    act(() => {
      window.dispatchEvent(
        new StorageEvent('storage', { key: 'kb_auth_token', oldValue: 'a', newValue: null }),
      );
    });
    expect(closeSpy).toHaveBeenCalledTimes(3);
    controlledClient.state = 'open';
    act(() => {
      window.dispatchEvent(
        new StorageEvent('storage', {
          key: 'kb_auth_session',
          newValue: JSON.stringify({ authenticated: true, mfa_pending: true }),
        }),
      );
    });
    expect(closeSpy).toHaveBeenCalledTimes(4);
    unmount();

    // Uncontrolled session verification for principal change, workspace change, 401, 503, network error, and visibilitychange
    let sessionResp: Response | Promise<Response> = makeSessionResponse({
      authenticated: true,
      mfa_pending: false,
      principal_id: 'prin-1',
      workspace_id: 'ws-1',
    });
    const fetchMock = makeRouterFetchMock({
      onSession: () =>
        sessionResp instanceof Promise ? sessionResp : Promise.resolve(sessionResp),
    });
    vi.stubGlobal('fetch', fetchMock);

    const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const liveClient = new RealtimeClient({ random: () => 0.5 });
    const reconnectSpy = vi.spyOn(liveClient, 'reconnect');

    const { unmount: unmountNested } = render(
      <QueryClientProvider client={qc2}>
        <RealtimeProvider client={liveClient} autoConnect={true}>
          <RealtimeProvider client={liveClient} autoConnect={true}>
            <div>Live Nested</div>
          </RealtimeProvider>
        </RealtimeProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(liveClient.state).toBe('connecting');
    });
    act(() => {
      FakeWebSocket.instances.at(-1)?.open();
    });

    // Storage 503 and network failure keep liveClient open
    sessionResp = makeSessionResponse({ detail: 'err' }, 503);
    act(() => {
      window.dispatchEvent(new StorageEvent('storage', { key: 'kb_auth_check', newValue: '1' }));
    });
    await new Promise((r) => setTimeout(r, 10));
    expect(liveClient.state).toBe('open');

    sessionResp = Promise.reject(new Error('network fail'));
    sessionResp.catch(() => undefined);
    act(() => {
      window.dispatchEvent(new StorageEvent('storage', { key: 'kb_auth_check', newValue: '2' }));
    });
    await new Promise((r) => setTimeout(r, 10));
    expect(liveClient.state).toBe('open');

    // Principal change triggers reconnect
    sessionResp = makeSessionResponse({
      authenticated: true,
      mfa_pending: false,
      principal_id: 'prin-2',
      workspace_id: 'ws-1',
    });
    act(() => {
      window.dispatchEvent(new StorageEvent('storage', { key: 'kb_auth_principal', newValue: 'prin-2' }));
    });
    await waitFor(() => {
      expect(reconnectSpy).toHaveBeenCalled();
    });
    act(() => {
      FakeWebSocket.instances.at(-1)?.open();
    });

    // Workspace change updates session
    sessionResp = makeSessionResponse({
      authenticated: true,
      mfa_pending: false,
      principal_id: 'prin-2',
      workspace_id: 'ws-2',
    });
    act(() => {
      window.dispatchEvent(new StorageEvent('storage', { key: 'kb_session', newValue: 'ws-2' }));
    });
    await waitFor(() => {
      expect(liveClient.getSession()?.workspace_id).toBe('ws-2');
    });
    act(() => {
      FakeWebSocket.instances.at(-1)?.open();
    });

    // visibilitychange -> visible while offline (ignored by guard) -> online + visible triggers recovery
    act(() => {
      Object.defineProperty(window.navigator, 'onLine', { configurable: true, value: false });
      window.dispatchEvent(new Event('offline'));
      Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'visible' });
      document.dispatchEvent(new Event('visibilitychange'));
    });
    expect(liveClient.state).toBe('closed');
    act(() => {
      Object.defineProperty(window.navigator, 'onLine', { configurable: true, value: true });
      document.dispatchEvent(new Event('visibilitychange'));
    });
    expect(liveClient.state).toBe('reconnecting');

    // 200 { authenticated: false } on storage verification closes client permanently
    sessionResp = makeSessionResponse({ authenticated: false, mfa_pending: false }, 200);
    act(() => {
      window.dispatchEvent(new StorageEvent('storage', { key: 'kb_auth_logout', newValue: '1' }));
    });
    await waitFor(() => {
      expect(liveClient.state).toBe('closed');
    });

    // 401 on storage verification also closes client permanently
    liveClient.setSession({ authenticated: true, mfa_pending: false, principal_id: 'prin-2', workspace_id: 'ws-2' });
    act(() => {
      FakeWebSocket.instances.at(-1)?.open();
    });
    sessionResp = makeSessionResponse({ detail: 'unauthorized' }, 401);
    act(() => {
      window.dispatchEvent(new StorageEvent('storage', { key: 'kb_auth_logout', newValue: '2' }));
    });
    await waitFor(() => {
      expect(liveClient.state).toBe('closed');
    });

    // 401 on initial sessionQuery fails closed immediately
    const qc3 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const unauthClient = new RealtimeClient({ random: () => 0.5 });
    render(
      <QueryClientProvider client={qc3}>
        <RealtimeProvider client={unauthClient} autoConnect={true}>
          <div>Unauth</div>
        </RealtimeProvider>
      </QueryClientProvider>,
    );
    await waitFor(() => {
      expect(unauthClient.isSessionAllowed()).toBe(false);
    });

    // online/visibilitychange on autoConnect=false does not trigger recovery
    const qc4 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const manualClient = new RealtimeClient({ random: () => 0.5 });
    render(
      <QueryClientProvider client={qc4}>
        <RealtimeProvider client={manualClient} autoConnect={false}>
          <div>Manual</div>
        </RealtimeProvider>
      </QueryClientProvider>,
    );
    act(() => {
      window.dispatchEvent(new Event('online'));
      document.dispatchEvent(new Event('visibilitychange'));
    });
    expect(manualClient.state).toBe('closed');

    unmountNested();
    qc2.clear();
    qc3.clear();
    qc4.clear();
  });
});
