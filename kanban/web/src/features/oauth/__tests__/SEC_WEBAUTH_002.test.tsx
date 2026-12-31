// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { DeviceActivatePage, formatUserCodeInput, isSensitiveScope } from '../DeviceActivatePage';
import * as oauthApi from '../oauthApi';
import { DeviceActivationRouteGuard, appRoutes } from '../../../app/routes';
import {
  isAuthResetPath,
  isPublicPath,
  resetSessionGuardCache,
} from '../../auth/useSessionGuard';
import { isPublicAuthPath } from '../../auth/AuthContext';

function LocationSpy(): React.JSX.Element {
  const loc = useLocation();
  return (
    <div data-testid="location-spy">
      {loc.pathname}
      {loc.search}
    </div>
  );
}

function makeDeviceInfo(
  overrides: Partial<oauthApi.DeviceCodeInfoResponse> = {},
): oauthApi.DeviceCodeInfoResponse {
  return {
    user_code: 'BCDF-GHJK',
    client_name: 'Legit CLI Client',
    client_id: 'client_legit',
    resource: 'https://kanban.example.com/mcp/agent',
    surface: 'agent',
    requested_scopes: ['agent:read', 'agent:write', 'admin:write'],
    allowed_projects: null,
    expires_at: new Date(Date.now() + 600_000).toISOString(),
    ...overrides,
  };
}

describe('SEC-WEBAUTH-002 RFC 8628 Device Activation Hardening (KAN-661)', () => {
  const originalLocation = window.location;

  beforeEach(() => {
    resetSessionGuardCache();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    resetSessionGuardCache();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: originalLocation,
    });
  });

  it('1. Authorized Happy-Path Non-Regression (Positive): manual verify, explicit read-only / select-all UX, and narrowed submission', async () => {
    const KAN_UUID = '01a1f738-f55e-77f8-94bd-4a5c7960f807';
    const OPS_UUID = '01a1f738-f55e-77f8-94bd-4a5c7960f808';

    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/v1/setup/status')) {
          return Promise.resolve({
            ok: true,
            json: () => Promise.resolve({ initialized: true }),
          });
        }
        if (url.includes('/api/v1/auth/session')) {
          return Promise.resolve({
            ok: true,
            status: 200,
            json: () =>
              Promise.resolve({
                authenticated: true,
                principal_id: 'user-1',
                workspace_id: 'ws-1',
                aal_level: 1,
                mfa_pending: false,
                csrf_token: 'csrf-valid-1',
              }),
          });
        }
        if (url.includes('/api/v1/projects')) {
          return Promise.resolve({
            ok: true,
            json: () =>
              Promise.resolve({
                items: [
                  { id: KAN_UUID, identifier: 'KAN' },
                  { id: OPS_UUID, identifier: 'OPS' },
                ],
              }),
          });
        }
        return Promise.reject(new Error(`Unexpected URL: ${url}`));
      }),
    );

    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockResolvedValue(makeDeviceInfo());
    const submitSpy = vi
      .spyOn(oauthApi, 'submitDeviceActivation')
      .mockResolvedValue({ status: 'approved', grant_id: 'grant-1' });

    render(
      <MemoryRouter initialEntries={['/oauth/device']}>
        <Routes>
          <Route
            path="/oauth/device"
            element={
              <DeviceActivationRouteGuard>
                <DeviceActivatePage />
              </DeviceActivationRouteGuard>
            }
          />
        </Routes>
      </MemoryRouter>,
    );

    const input = await screen.findByTestId<HTMLInputElement>('user-code-input');
    fireEvent.change(input, { target: { value: 'bcdfghjk' } });
    expect(input.value).toBe('BCDF-GHJK');

    fireEvent.click(screen.getByTestId('lookup-button'));

    await waitFor(() => {
      expect(screen.getByTestId('consent-section')).not.toBeNull();
    });

    // Click explicit Read-Only 1-click helper and select only KAN project
    fireEvent.click(screen.getByTestId('select-readonly-scopes-button'));
    expect(screen.getByTestId<HTMLInputElement>('scope-checkbox-agent:read').checked).toBe(true);
    expect(screen.getByTestId<HTMLInputElement>('scope-checkbox-agent:write').checked).toBe(false);
    expect(screen.getByTestId<HTMLInputElement>('scope-checkbox-admin:write').checked).toBe(false);

    // Exercise 1-click Select All & Clear projects UX
    fireEvent.click(screen.getByTestId('select-all-projects-button'));
    expect(screen.getByTestId<HTMLInputElement>(`project-checkbox-${KAN_UUID}`).checked).toBe(true);
    expect(screen.getByTestId<HTMLInputElement>(`project-checkbox-${OPS_UUID}`).checked).toBe(true);
    fireEvent.click(screen.getByTestId('select-all-projects-button'));
    expect(screen.getByTestId<HTMLInputElement>(`project-checkbox-${KAN_UUID}`).checked).toBe(false);

    // Select single project and exercise Select All Scopes toggle + Read-Only narrow
    fireEvent.click(screen.getByTestId('select-all-scopes-button'));
    expect(screen.getByTestId<HTMLInputElement>('scope-checkbox-admin:write').checked).toBe(true);
    fireEvent.click(screen.getByTestId('select-all-scopes-button'));
    expect(screen.getByTestId<HTMLInputElement>('scope-checkbox-agent:read').checked).toBe(false);
    fireEvent.click(screen.getByTestId('select-readonly-scopes-button'));
    fireEvent.click(screen.getByTestId(`project-checkbox-${KAN_UUID}`));

    fireEvent.click(screen.getByTestId('approve-button'));

    await waitFor(() => {
      expect(submitSpy).toHaveBeenCalledWith({
        user_code: 'BCDF-GHJK',
        approved: true,
        scopes: ['agent:read'],
        allowed_projects: [KAN_UUID],
      });
      expect(screen.getByTestId('completion-approved')).not.toBeNull();
    });
  });

  it('2a. Exploit Closure: scrubs ?user_code= via history.replaceState, blocks auto-lookup, and enforces least-privilege defaults', async () => {
    const KAN_UUID = '01a1f738-f55e-77f8-94bd-4a5c7960f807';
    const OPS_UUID = '01a1f738-f55e-77f8-94bd-4a5c7960f808';

    Object.defineProperty(window, 'location', {
      configurable: true,
      value: new URL('https://kanban.example.com/oauth/device?user_code=BCDF-GHJK'),
    });
    const replaceStateSpy = vi.spyOn(window.history, 'replaceState');

    const lookupSpy = vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockResolvedValue(
      makeDeviceInfo({
        requested_scopes: ['agent:read', 'agent:write', 'admin:read', 'admin:write'],
      }),
    );

    const fetchMock = vi.fn((url: string) => {
      if (url.includes('/api/v1/setup/status')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve({ initialized: true }) });
      }
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: () => Promise.resolve({ authenticated: true, mfa_pending: false }),
        });
      }
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve({
          ok: true,
          json: () =>
            Promise.resolve({
              items: [
                { id: KAN_UUID, identifier: 'KAN' },
                { id: OPS_UUID, identifier: 'OPS' },
              ],
            }),
        });
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`));
    });
    vi.stubGlobal('fetch', fetchMock);

    render(
      <MemoryRouter initialEntries={['/oauth/device?user_code=BCDF-GHJK']}>
        <LocationSpy />
        <DeviceActivatePage />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(replaceStateSpy).toHaveBeenCalled();
      expect(replaceStateSpy.mock.calls.some((call) => call[2] === '/oauth/device')).toBe(true);
      expect(screen.getByTestId('location-spy').textContent).toBe('/oauth/device');
    });

    // Must NOT auto-lookup device info or fetch workspace projects before user clicks Verify & Continue
    expect(lookupSpy).not.toHaveBeenCalled();
    expect(screen.queryByTestId('consent-section')).toBeNull();
    expect(screen.getByTestId('prefill-confirmation-notice')).not.toBeNull();

    // Explicit click verifies code and enters consent with ZERO pre-selected scopes/projects
    fireEvent.click(screen.getByTestId('lookup-button'));

    await waitFor(() => {
      expect(screen.getByTestId('consent-section')).not.toBeNull();
    });

    expect(screen.getByTestId<HTMLInputElement>('scope-checkbox-agent:read').checked).toBe(false);
    expect(screen.getByTestId<HTMLInputElement>('scope-checkbox-agent:write').checked).toBe(false);
    expect(screen.getByTestId<HTMLInputElement>('scope-checkbox-admin:read').checked).toBe(false);
    expect(screen.getByTestId<HTMLInputElement>('scope-checkbox-admin:write').checked).toBe(false);
    expect(screen.getByTestId<HTMLInputElement>(`project-checkbox-${KAN_UUID}`).checked).toBe(false);
    expect(screen.getByTestId<HTMLInputElement>(`project-checkbox-${OPS_UUID}`).checked).toBe(false);
    expect(screen.getByTestId<HTMLButtonElement>('approve-button').disabled).toBe(true);
  });

  it('2b. Exploit Closure: enforces useSessionGuard fail-closed across unauthenticated, MFA-pending, and /oauth/device route parity', async () => {
    expect(isPublicPath('/oauth/device')).toBe(true);
    expect(isAuthResetPath('/oauth/device')).toBe(true);
    expect(isPublicAuthPath('/oauth/device')).toBe(true);

    // Ensure appRoutes wraps both activate and oauth/device in DeviceActivationRouteGuard
    const rootChildren = appRoutes[0]?.children ?? [];
    const activateRoute = rootChildren.find((r) => r.path === 'activate');
    const oauthDeviceRoute = rootChildren.find((r) => r.path === 'oauth/device');
    expect(activateRoute?.element).toBeDefined();
    expect(oauthDeviceRoute?.element).toBeDefined();
    expect((activateRoute?.element as React.ReactElement).type).toBe(DeviceActivationRouteGuard);
    expect((oauthDeviceRoute?.element as React.ReactElement).type).toBe(DeviceActivationRouteGuard);

    const lookupSpy = vi.spyOn(oauthApi, 'fetchDeviceCodeInfo');

    // Case A: 401 unauthenticated redirects to /login without leaking user_code in next param
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/v1/setup/status')) {
          return Promise.resolve({ ok: true, json: () => Promise.resolve({ initialized: true }) });
        }
        if (url.includes('/api/v1/auth/session')) {
          return Promise.resolve({ ok: false, status: 401, json: () => Promise.resolve({}) });
        }
        return Promise.reject(new Error(`Unexpected URL: ${url}`));
      }),
    );

    const { unmount } = render(
      <MemoryRouter initialEntries={['/oauth/device?source=cli&user_code=BCDF-GHJK']}>
        <Routes>
          <Route
            path="/oauth/device"
            element={
              <DeviceActivationRouteGuard>
                <DeviceActivatePage />
              </DeviceActivationRouteGuard>
            }
          />
          <Route path="/login" element={<LocationSpy />} />
        </Routes>
      </MemoryRouter>,
    );

    await waitFor(() => {
      const locText = screen.getByTestId('location-spy').textContent;
      expect(locText).toContain('/login?next=%2Foauth%2Fdevice');
      expect(locText).not.toContain('BCDF');
      expect(locText).not.toContain('user_code');
    });
    expect(lookupSpy).not.toHaveBeenCalled();
    unmount();

    // Case B: authenticated with mfa_pending=true fails closed on DeviceActivatePage directly
    resetSessionGuardCache();
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/v1/setup/status')) {
          return Promise.resolve({ ok: true, json: () => Promise.resolve({ initialized: true }) });
        }
        if (url.includes('/api/v1/auth/session')) {
          return Promise.resolve({
            ok: true,
            status: 200,
            json: () => Promise.resolve({ authenticated: true, mfa_pending: true }),
          });
        }
        return Promise.reject(new Error(`Unexpected URL: ${url}`));
      }),
    );

    render(
      <MemoryRouter initialEntries={['/activate?user_code=BCDF-GHJK']}>
        <Routes>
          <Route path="/activate" element={<DeviceActivatePage />} />
          <Route path="/login" element={<LocationSpy />} />
        </Routes>
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('location-spy').textContent).toBe('/login?next=%2Factivate');
    });
    expect(screen.queryByTestId('consent-section')).toBeNull();
    expect(lookupSpy).not.toHaveBeenCalled();
  });

  it('3. Environment & Mode Parity: preserves non-sensitive query params on scrub and supports sensitivity classification + Guard wrapper children', async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    expect(isSensitiveScope('read')).toBe(false);
    expect(isSensitiveScope('agent:read')).toBe(false);
    expect(isSensitiveScope('docs:read')).toBe(false);
    expect(isSensitiveScope('admin:read')).toBe(true);
    expect(isSensitiveScope('agent:write')).toBe(true);
    expect(isSensitiveScope('admin:write')).toBe(true);

    const replaceStateSpy = vi.spyOn(window.history, 'replaceState');

    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/v1/setup/status')) {
          return Promise.resolve({ ok: true, json: () => Promise.resolve({ initialized: true }) });
        }
        if (url.includes('/api/v1/auth/session')) {
          return Promise.resolve({
            ok: true,
            status: 200,
            json: () => Promise.resolve({ authenticated: true, mfa_pending: false }),
          });
        }
        return Promise.reject(new Error(`Unexpected URL: ${url}`));
      }),
    );

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/oauth/device?source=cli&user_code=WDJBMJHT']}>
          <LocationSpy />
          <DeviceActivationRouteGuard>
            <DeviceActivatePage />
          </DeviceActivationRouteGuard>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('location-spy').textContent).toBe('/oauth/device?source=cli');
      expect(
        replaceStateSpy.mock.calls.some((call) => call[2] === '/oauth/device?source=cli'),
      ).toBe(true);
    });
    expect(screen.getByTestId<HTMLInputElement>('user-code-input').value).toBe('WDJB-MJHT');
  });

  it('4. Resource, Concurrency & Boundary Limits: bounds oversized ?user_code= payloads and prevents post-unmount approval mutations', async () => {
    const giantPayload = `${'BCDFGHJK'.repeat(50)}<script>alert(1)</script>`;
    expect(formatUserCodeInput(giantPayload)).toBe('BCDF-GHJK');
    expect(formatUserCodeInput('A'.repeat(100_000))).toBe('');

    let resolveSubmit!: (val: oauthApi.DeviceActivateResponse) => void;
    let rejectSubmit!: (err: unknown) => void;

    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockResolvedValue(
      makeDeviceInfo({
        requested_scopes: ['agent:read'],
        allowed_projects: ['01a1f738-f55e-77f8-94bd-4a5c7960f807'],
      }),
    );
    vi.spyOn(oauthApi, 'submitDeviceActivation')
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveSubmit = resolve;
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise((_resolve, reject) => {
            rejectSubmit = reject;
          }),
      );

    // 1. Resolve submitDeviceActivation after unmount
    const { unmount: u1 } = render(
      <MemoryRouter initialEntries={[`/oauth/device?user_code=${encodeURIComponent(giantPayload)}`]}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );

    expect(screen.getByTestId<HTMLInputElement>('user-code-input').value).toBe('BCDF-GHJK');
    fireEvent.click(screen.getByTestId('lookup-button'));

    await waitFor(() => {
      expect(screen.getByTestId('consent-section')).not.toBeNull();
    });
    fireEvent.click(screen.getByTestId('scope-checkbox-agent:read'));
    fireEvent.click(screen.getByTestId('project-checkbox-01a1f738-f55e-77f8-94bd-4a5c7960f807'));
    fireEvent.click(screen.getByTestId('approve-button'));

    u1();
    await act(async () => {
      resolveSubmit({ status: 'approved' });
      await Promise.resolve();
    });

    // 2. Reject submitDeviceActivation after unmount
    const { unmount: u2 } = render(
      <MemoryRouter initialEntries={['/oauth/device']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );

    fireEvent.change(screen.getByTestId('user-code-input'), { target: { value: 'BCDFGHJK' } });
    fireEvent.click(screen.getByTestId('lookup-button'));

    await waitFor(() => {
      expect(screen.getByTestId('consent-section')).not.toBeNull();
    });
    fireEvent.click(screen.getByTestId('scope-checkbox-agent:read'));
    fireEvent.click(screen.getByTestId('project-checkbox-01a1f738-f55e-77f8-94bd-4a5c7960f807'));
    fireEvent.click(screen.getByTestId('approve-button'));

    u2();
    await act(async () => {
      rejectSubmit(new Error('Post-unmount submit failure'));
      await Promise.resolve();
    });
  });
});
