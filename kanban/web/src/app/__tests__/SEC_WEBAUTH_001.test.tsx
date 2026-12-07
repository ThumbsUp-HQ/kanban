// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, act, fireEvent, waitFor } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Topbar } from '../Topbar';
import { CommandPalette } from '../CommandPalette';
import { ThemeProvider } from '../../theme/ThemeProvider';
import { ShellPanelsProvider } from '../shellPanels';
import { apiFetch, getCsrfToken, setCsrfToken } from '../../api/client';
import { LoginPage } from '../../features/auth/LoginPage';
import type { AuthCard } from '../../features/auth/authApi';

const SAMPLE_CARDS: AuthCard[] = [
  {
    id: 'local-1',
    slug: 'local',
    provider_kind: 'LOCAL_ADMIN',
    display_name: 'Local Admin',
    button_subtext: null,
    icon_preset: 'key',
  },
];

describe('SEC-WEBAUTH-001 (KAN-660): Logout & 204/401 Cache and CSRF Teardown', () => {
  let queryClient: QueryClient;
  const origLocation = window.location;
  let assignMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    setCsrfToken(null);
    localStorage.clear();
    assignMock = vi.fn();
    Object.defineProperty(window, 'location', {
      configurable: true,
      writable: true,
      value: {
        assign: assignMock,
        pathname: '/projects/KAN/issues',
        search: '',
        protocol: 'http:',
        origin: 'http://localhost',
        href: 'http://localhost/projects/KAN/issues',
      },
    });
  });

  afterEach(() => {
    setCsrfToken(null);
    localStorage.clear();
    vi.restoreAllMocks();
    Object.defineProperty(window, 'location', {
      configurable: true,
      writable: true,
      value: origLocation,
    });
  });

  it('1. Authorized happy-path: HTTP 204 logout sends CSRF, clears cache/CSRF, and redirects with ?logged_out=1', async () => {
    setCsrfToken('user-a-csrf-secret');
    queryClient.setQueryData(['projects', 'KAN', 'issues'], [
      { key: 'KAN-99', summary: 'Confidential Project Roadmap' },
    ]);
    const clearSpy = vi.spyOn(queryClient, 'clear');

    const fetchSpy = vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/auth/logout')) {
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
    });

    const logoutEventSpy = vi.fn();
    window.addEventListener('kb:auth-logout', logoutEventSpy);

    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter initialEntries={['/projects/KAN/issues']}>
              <Topbar user={{ handle: 'alice', display_name: 'Alice' }} />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const avatarBtn = screen.getByRole('button', { name: 'User profile and settings' });
    fireEvent.click(avatarBtn);

    const logoutBtn = screen.getByTestId('logout-button');
    fireEvent.click(logoutBtn);

    await waitFor(() => {
      expect(assignMock).toHaveBeenCalledWith('/login?logged_out=1');
    });

    const logoutCall = fetchSpy.mock.calls.find(
      (c) => typeof c[0] === 'string' && c[0].includes('/api/v1/auth/logout'),
    );
    expect(logoutCall).toBeDefined();
    const reqHeaders = logoutCall?.[1]?.headers as Record<string, string> | undefined;
    expect(reqHeaders?.['X-CSRF-Token']).toBe('user-a-csrf-secret');

    expect(getCsrfToken()).toBeNull();
    expect(clearSpy).toHaveBeenCalled();
    expect(queryClient.getQueryData(['projects', 'KAN', 'issues'])).toBeUndefined();
    expect(logoutEventSpy).toHaveBeenCalled();

    window.removeEventListener('kb:auth-logout', logoutEventSpy);
  });

  it('2a. Exploit closure: HTTP 204 apiFetch logout clears CSRF before early return and CommandPalette purges prior user cache', async () => {
    setCsrfToken('victim-csrf-token');
    queryClient.setQueryData(['issues', 'list'], [
      { key: 'SEC-101', summary: 'User A Confidential Issue' },
    ]);

    vi.spyOn(window, 'fetch').mockResolvedValueOnce(new Response(null, { status: 204 }));

    const onClose = vi.fn();
    const { rerender } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter>
            <CommandPalette isOpen={true} onClose={onClose} />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    fireEvent.change(screen.getByTestId('command-palette-input'), {
      target: { value: 'Confidential' },
    });
    expect(screen.getByText(/User A Confidential Issue/)).toBeDefined();

    await act(async () => {
      await apiFetch('POST', '/api/v1/auth/logout');
    });

    expect(getCsrfToken()).toBeNull();
    expect(queryClient.getQueryCache().getAll()).toHaveLength(0);
    expect(onClose).toHaveBeenCalled();

    // Re-open palette (as User B) and search -> zero stale issues from User A
    rerender(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter>
            <CommandPalette isOpen={true} onClose={onClose} />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );
    fireEvent.change(screen.getByTestId('command-palette-input'), {
      target: { value: 'Confidential' },
    });
    expect(screen.queryByText(/User A Confidential Issue/)).toBeNull();
  });

  it('2b. Exploit closure: HTTP 401 dispatches kb:auth-unauthorized, clears CSRF token, and clears Topbar + CommandPalette queryClient', async () => {
    setCsrfToken('stale-401-csrf');
    queryClient.setQueryData(['issues', 'list'], [
      { key: 'SEC-202', summary: 'Leaked After 401 Issue' },
    ]);

    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(
          new Response(JSON.stringify({ code: 'UNAUTHENTICATED' }), {
            status: 401,
            headers: { 'Content-Type': 'application/problem+json' },
          }),
        );
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
    });

    const onClose = vi.fn();
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter>
              <Topbar user={{ handle: 'alice' }} />
              <CommandPalette isOpen={true} onClose={onClose} />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    fireEvent.change(screen.getByTestId('command-palette-input'), {
      target: { value: 'Leaked' },
    });
    expect(screen.getByText(/Leaked After 401 Issue/)).toBeDefined();

    await act(async () => {
      await expect(apiFetch('GET', '/api/v1/auth/session')).rejects.toMatchObject({ status: 401 });
    });

    expect(getCsrfToken()).toBeNull();
    expect(queryClient.getQueryCache().getAll()).toHaveLength(0);
    fireEvent.change(screen.getByTestId('command-palette-input'), {
      target: { value: 'Leaked' },
    });
    expect(screen.queryByText(/Leaked After 401 Issue/)).toBeNull();
  });

  it('2c. Exploit closure: LoginPage suppresses automatic Passkey prompt on ?logged_out=1 and on kb:auth-logout/kb:auth-unauthorized', async () => {
    localStorage.setItem('kb_passkey_preferred', '1');
    const getCredMock = vi.fn();
    Object.defineProperty(window, 'PublicKeyCredential', {
      configurable: true,
      writable: true,
      value: vi.fn(),
    });
    Object.defineProperty(navigator, 'credentials', {
      configurable: true,
      writable: true,
      value: { get: getCredMock },
    });

    // Case 1: Redirected via ?logged_out=1 -> never auto-prompts passkey
    Object.defineProperty(window, 'location', {
      configurable: true,
      writable: true,
      value: {
        assign: assignMock,
        pathname: '/login',
        search: '?logged_out=1',
        protocol: 'http:',
        origin: 'http://localhost',
        href: 'http://localhost/login?logged_out=1',
      },
    });
    vi.spyOn(window, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ authenticated: false, csrf_token: null }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    const { unmount } = render(<LoginPage initialCards={SAMPLE_CARDS} />);
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /Kanban Workspace Sign-in/i })).toBeDefined();
    });
    expect(getCredMock).not.toHaveBeenCalled();
    unmount();

    // Case 2: kb:auth-unauthorized dispatched during LoginPage mount clears CSRF & skips passkey auto-prompt
    setCsrfToken('leftover-csrf');
    Object.defineProperty(window, 'location', {
      configurable: true,
      writable: true,
      value: {
        assign: assignMock,
        pathname: '/login',
        search: '',
        protocol: 'http:',
        origin: 'http://localhost',
        href: 'http://localhost/login',
      },
    });
    window.dispatchEvent(new CustomEvent('kb:auth-unauthorized'));

    render(<LoginPage initialCards={SAMPLE_CARDS} />);
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:auth-logout'));
    });
    await waitFor(() => {
      expect(getCsrfToken()).toBeNull();
    });
    expect(getCredMock).not.toHaveBeenCalled();
  });

  it('3 & 4. Mode parity & concurrency bounds: concurrent 204/401 logout & auth resets remain idempotent with zero leaks', async () => {
    setCsrfToken('concurrent-csrf');
    queryClient.setQueryData(['projects'], [{ identifier: 'SEC', key: 'SEC' }]);

    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/auth/logout')) {
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(
          new Response(JSON.stringify({ code: 'UNAUTHORIZED' }), {
            status: 401,
            headers: { 'Content-Type': 'application/problem+json' },
          }),
        );
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
    });

    const onClose = vi.fn();
    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter>
              <Topbar user={{ handle: 'bob' }} />
              <CommandPalette isOpen={false} onClose={onClose} />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    await act(async () => {
      const results = await Promise.allSettled([
        apiFetch('POST', '/api/v1/auth/logout'),
        apiFetch('GET', '/api/v1/auth/session'),
      ]);
      expect(results[0].status).toBe('fulfilled');
      expect(results[1].status).toBe('rejected');
    });

    expect(getCsrfToken()).toBeNull();
    expect(queryClient.getQueryCache().getAll()).toHaveLength(0);
    // CommandPalette was closed -> onClose not spuriously called
    expect(onClose).not.toHaveBeenCalled();

    // After unmount, dispatching logout event does not throw or leak
    unmount();
    expect(() => {
      window.dispatchEvent(new CustomEvent('kb:auth-logout'));
      window.dispatchEvent(new CustomEvent('kb:auth-unauthorized'));
    }).not.toThrow();
  });
});
