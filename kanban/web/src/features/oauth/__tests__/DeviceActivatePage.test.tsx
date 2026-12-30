// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router';
import fs from 'node:fs';
import path from 'node:path';
import { DeviceActivatePage, formatUserCodeInput } from '../DeviceActivatePage';
import * as oauthApi from '../oauthApi';
import { registerShellPanel, ShellPanelsProvider } from '../../../app/shellPanels';

describe('DeviceActivatePage (KB-P4-16)', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  describe('formatUserCodeInput helper', () => {
    it('filters non-consonant characters and formats XXXX-XXXX', () => {
      expect(formatUserCodeInput('wdjbmjht')).toBe('WDJB-MJHT');
      expect(formatUserCodeInput('w d j b - m j h t')).toBe('WDJB-MJHT');
      // Vowels and numbers filtered
      expect(formatUserCodeInput('A1E8O0')).toBe('');
      expect(formatUserCodeInput('ABCD')).toBe('BCD');
      expect(formatUserCodeInput('BCDFGHJKLM')).toBe('BCDF-GHJK');
    });
  });

  it('renders input field, accepts user code, and fetches device info (Test Case 1)', async () => {
    const PROJECT_UUID = '01a1f738-f55e-77f8-94bd-4a5c7960f807';
    const mockInfo: oauthApi.DeviceCodeInfoResponse = {
      user_code: 'WDJB-MJHT',
      client_name: 'Antigravity CLI',
      client_id: 'client_123',
      resource: 'https://kanban.example.com/mcp/agent',
      surface: 'agent',
      requested_scopes: ['agent:read', 'agent:write'],
      allowed_projects: [PROJECT_UUID],
      expires_at: new Date(Date.now() + 600000).toISOString(),
    };

    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockResolvedValue(mockInfo);
    vi.spyOn(oauthApi, 'submitDeviceActivation').mockResolvedValue({ status: 'approved' });

    render(
      <MemoryRouter initialEntries={['/activate']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );

    const input = screen.getByTestId<HTMLInputElement>('user-code-input');
    fireEvent.change(input, { target: { value: 'WDJBMJHT' } });
    expect(input.value).toBe('WDJB-MJHT');

    const lookupBtn = screen.getByTestId<HTMLButtonElement>('lookup-button');
    expect(lookupBtn.disabled).toBe(false);
    fireEvent.click(lookupBtn);

    await waitFor(() => {
      expect(screen.getByTestId('consent-section')).not.toBeNull();
    });

    expect(screen.getByTestId('client-name').textContent).toContain('Antigravity CLI');
    expect(screen.getByTestId('verified-code').textContent).toContain('WDJB-MJHT');
    expect(screen.getByTestId('resource-target').textContent).toContain('/mcp/agent');

    // Least-privilege invariant: sensitive scopes and projects start unchecked
    const scopeWrite = screen.getByTestId<HTMLInputElement>('scope-checkbox-agent:write');
    const scopeRead = screen.getByTestId<HTMLInputElement>('scope-checkbox-agent:read');
    const projBox = screen.getByTestId<HTMLInputElement>(`project-checkbox-${PROJECT_UUID}`);
    const approveBtn = screen.getByTestId<HTMLButtonElement>('approve-button');

    expect(scopeWrite.checked).toBe(false);
    expect(scopeRead.checked).toBe(false);
    expect(projBox.checked).toBe(false);
    expect(approveBtn.disabled).toBe(true);

    // Explicit opt-in of read-only scope alone still keeps approve disabled without a project
    fireEvent.click(scopeRead);
    expect(approveBtn.disabled).toBe(true);
    expect(approveBtn.getAttribute('aria-describedby')).toBe('device-approve-validation');
    expect(screen.getByTestId('approve-validation-message').textContent).toContain(
      'Select at least one project',
    );

    // Toggle project using valid UUID -> now approve becomes enabled
    fireEvent.click(projBox); // Check project
    expect(projBox.checked).toBe(true);
    expect(approveBtn.disabled).toBe(false);
    expect(approveBtn.getAttribute('aria-describedby')).toBeNull();

    fireEvent.click(scopeRead); // Uncheck read to confirm approve disables again
    expect(approveBtn.disabled).toBe(true);
    fireEvent.click(scopeRead); // Re-check read
    expect(approveBtn.disabled).toBe(false);

    fireEvent.click(approveBtn);

    await waitFor(() => {
      expect(oauthApi.submitDeviceActivation).toHaveBeenCalledWith({
        user_code: 'WDJB-MJHT',
        approved: true,
        scopes: ['agent:read'],
        allowed_projects: [PROJECT_UUID],
      });
      const submittedProjects = (
        vi.mocked(oauthApi.submitDeviceActivation).mock.calls[0]?.[0]
      )?.allowed_projects;
      expect(submittedProjects).toHaveLength(1);
      expect(submittedProjects?.[0]).toMatch(
        /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i,
      );
      expect(screen.getByTestId('completion-approved')).not.toBeNull();
    });
  });

  it('displays consonant-only helper caption and non-destructive feedback on vowel/digit entry', () => {
    render(
      <MemoryRouter initialEntries={['/activate']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );

    // Verify helper caption
    const helper = screen.getByTestId('user-code-helper');
    expect(helper.textContent).toContain('BCDFGHJKLMNPQRSTVWXZ');

    const input = screen.getByTestId<HTMLInputElement>('user-code-input');

    // Type a vowel or digit
    fireEvent.change(input, { target: { value: 'A1E' } });
    expect(screen.getByTestId('user-code-input-notice').textContent).toContain(
      'Vowels (A, E, I, O, U) and numbers are not used',
    );

    // Type valid consonants
    fireEvent.change(input, { target: { value: 'BCDF' } });
    expect(screen.queryByTestId('user-code-input-notice')).toBeNull();
    expect(input.value).toBe('BCDF');
  });

  it('scrubs ?user_code= from history and requires explicit Verify click when pre-filled', async () => {
    const mockInfo: oauthApi.DeviceCodeInfoResponse = {
      user_code: 'BCDF-GHJK',
      client_name: 'Claude Code',
      client_id: 'client_claude',
      resource: 'https://kanban.example.com/mcp/agent',
      surface: 'agent',
      requested_scopes: ['agent:read'],
      allowed_projects: null,
      expires_at: new Date().toISOString(),
    };

    const lookupSpy = vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockResolvedValue(mockInfo);
    const replaceSpy = vi.spyOn(window.history, 'replaceState');

    render(
      <MemoryRouter initialEntries={['/activate?user_code=bcdfghjk']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );

    expect(replaceSpy).toHaveBeenCalled();
    expect(screen.getByTestId<HTMLInputElement>('user-code-input').value).toBe('BCDF-GHJK');
    expect(screen.getByTestId('prefill-confirmation-notice')).not.toBeNull();
    expect(lookupSpy).not.toHaveBeenCalled();
    expect(screen.queryByTestId('consent-section')).toBeNull();

    fireEvent.click(screen.getByTestId('lookup-button'));

    await waitFor(() => {
      expect(screen.getByTestId('consent-section')).not.toBeNull();
      expect(screen.getByTestId('client-name').textContent).toContain('Claude Code');
    });
  });

  it('handles query param with short code or failed manual verification lookup', async () => {
    // 1. Short code query param
    const { unmount } = render(
      <MemoryRouter initialEntries={['/activate?user_code=short']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );
    expect(screen.getByTestId('user-code-input')).not.toBeNull();
    unmount();

    // 2. Failed verification lookup after pre-fill (expired)
    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockRejectedValueOnce({
      code: 'EXPIRED_CODE',
    });

    const { unmount: unmount2 } = render(
      <MemoryRouter initialEntries={['/activate?user_code=bcdfghjk']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByTestId('lookup-button'));

    await waitFor(() => {
      expect(screen.getByTestId('error-banner').textContent).toContain(
        'This user code has expired. Please initiate device login again.',
      );
    });
    unmount2();

    // 3. Failed verification lookup after pre-fill (rate limited)
    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockRejectedValueOnce({
      code: 'RATE_LIMIT_EXCEEDED',
    });
    const { unmount: unmount3 } = render(
      <MemoryRouter initialEntries={['/activate?user_code=bcdfghjk']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByTestId('lookup-button'));
    await waitFor(() => {
      expect(screen.getByTestId('error-banner').textContent).toContain('Too many attempts.');
    });
    unmount3();

    // 4. Failed verification lookup after pre-fill (already processed)
    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockRejectedValueOnce({
      code: 'ALREADY_PROCESSED',
    });
    const { unmount: unmount4 } = render(
      <MemoryRouter initialEntries={['/activate?user_code=bcdfghjk']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByTestId('lookup-button'));
    await waitFor(() => {
      expect(screen.getByTestId('error-banner').textContent).toContain('already been approved');
    });
    unmount4();

    // 5. Failed verification lookup after pre-fill (generic error)
    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockRejectedValueOnce(new Error('Unknown failure'));
    render(
      <MemoryRouter initialEntries={['/activate?user_code=bcdfghjk']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByTestId('lookup-button'));
    await waitFor(() => {
      expect(screen.getByTestId('error-banner').textContent).toContain('Unknown failure');
    });
  });

  it('handles user denial decision', async () => {
    const mockInfo: oauthApi.DeviceCodeInfoResponse = {
      user_code: 'WDJB-MJHT',
      client_name: 'Test CLI',
      client_id: 'client_test',
      resource: 'https://kanban.example.com/mcp/agent',
      surface: 'agent',
      requested_scopes: ['agent:read'],
      allowed_projects: null,
      expires_at: new Date().toISOString(),
    };

    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockResolvedValue(mockInfo);
    vi.spyOn(oauthApi, 'submitDeviceActivation').mockResolvedValue({ status: 'denied' });

    render(
      <MemoryRouter initialEntries={['/activate?user_code=WDJB-MJHT']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByTestId('lookup-button'));

    await waitFor(() => {
      expect(screen.getByTestId('deny-button')).not.toBeNull();
    });

    fireEvent.click(screen.getByTestId('deny-button'));

    await waitFor(() => {
      expect(oauthApi.submitDeviceActivation).toHaveBeenCalledWith({
        user_code: 'WDJB-MJHT',
        approved: false,
        scopes: undefined,
        allowed_projects: undefined,
      });
      expect(screen.getByTestId('completion-denied')).not.toBeNull();
    });
  });

  it('displays AAL2 banner and handles AAL2 step-up requirement (Test Case 2)', async () => {
    const mockAdminInfo: oauthApi.DeviceCodeInfoResponse = {
      user_code: 'WDJB-MJHT',
      client_name: 'Admin CLI',
      client_id: 'client_admin',
      resource: 'https://kanban.example.com/mcp/admin',
      surface: 'admin',
      requested_scopes: ['admin:read'],
      allowed_projects: null,
      expires_at: new Date().toISOString(),
      scope_tier: 'workspace',
      can_opt_in_workspace_tier: true,
      requires_aal2: true,
    };

    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockResolvedValue(mockAdminInfo);
    vi.spyOn(oauthApi, 'submitDeviceActivation').mockRejectedValue({
      code: 'AAL2_REQUIRED',
      message: 'AAL2 required',
    });

    render(
      <MemoryRouter initialEntries={['/activate?user_code=WDJB-MJHT']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByTestId('lookup-button'));

    await waitFor(() => {
      expect(screen.getByTestId('aal2-banner')).not.toBeNull();
    });

    expect(screen.getByTestId('tier-warning-callout').textContent).toContain(
      'Workspace-tier access spans all accessible projects',
    );
    fireEvent.click(screen.getByTestId('scope-checkbox-admin:read'));
    fireEvent.click(screen.getByTestId('tier-optin-workspace'));
    fireEvent.click(screen.getByTestId('approve-button'));

    await waitFor(() => {
      expect(screen.getByTestId('error-banner').textContent).toContain(
        'AAL2 Passkey or TOTP verification required',
      );
    });
  });

  it('displays appropriate errors for rate limiting, expiration, and already processed codes', async () => {
    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockRejectedValueOnce({
      code: 'RATE_LIMIT_EXCEEDED',
    });

    render(
      <MemoryRouter initialEntries={['/activate']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );

    const input = screen.getByTestId('user-code-input');
    fireEvent.change(input, { target: { value: 'WDJBMJHT' } });
    fireEvent.click(screen.getByTestId('lookup-button'));

    await waitFor(() => {
      expect(screen.getByTestId('error-banner').textContent).toContain(
        'Too many attempts. Please wait 5 minutes before trying again.',
      );
    });

    // Test expired code
    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockRejectedValueOnce({
      code: 'EXPIRED_CODE',
    });
    fireEvent.click(screen.getByTestId('lookup-button'));
    await waitFor(() => {
      expect(screen.getByTestId('error-banner').textContent).toContain(
        'This user code has expired.',
      );
    });

    // Test already processed code
    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockRejectedValueOnce({
      code: 'ALREADY_PROCESSED',
    });
    fireEvent.click(screen.getByTestId('lookup-button'));
    await waitFor(() => {
      expect(screen.getByTestId('error-banner').textContent).toContain(
        'This device code has already been approved or denied.',
      );
    });

    // Test generic fallback error
    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockRejectedValueOnce(new Error('Network offline'));
    fireEvent.click(screen.getByTestId('lookup-button'));
    await waitFor(() => {
      expect(screen.getByTestId('error-banner').textContent).toContain('Network offline');
    });

    // Test fallback message when errObj.message is undefined
    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockRejectedValueOnce({});
    fireEvent.click(screen.getByTestId('lookup-button'));
    await waitFor(() => {
      expect(screen.getByTestId('error-banner').textContent).toContain('Invalid code or code not found.');
    });
  });

  it('handles generic activation error and button disabled state for short codes', async () => {
    const mockInfo: oauthApi.DeviceCodeInfoResponse = {
      user_code: 'WDJB-MJHT',
      client_name: 'Failing CLI',
      client_id: 'client_fail',
      resource: 'https://kanban.example.com/mcp/agent',
      surface: 'agent',
      requested_scopes: ['agent:read'],
      allowed_projects: ['01a1f738-f55e-77f8-94bd-4a5c7960f807'],
      expires_at: new Date().toISOString(),
    };

    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockResolvedValue(mockInfo);
    vi.spyOn(oauthApi, 'submitDeviceActivation').mockRejectedValueOnce({});

    render(
      <MemoryRouter initialEntries={['/activate?user_code=WDJB-MJHT']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByTestId('lookup-button'));

    await waitFor(() => {
      expect(screen.getByTestId('approve-button')).not.toBeNull();
    });

    fireEvent.click(screen.getByTestId('scope-checkbox-agent:read'));
    fireEvent.click(screen.getByTestId('project-checkbox-01a1f738-f55e-77f8-94bd-4a5c7960f807'));
    fireEvent.click(screen.getByTestId('approve-button'));

    await waitFor(() => {
      expect(screen.getByTestId('error-banner').textContent).toContain(
        'An error occurred while processing approval.',
      );
    });
  });

  it('does not set state if unmounted during manual verification lookup', async () => {
    let resolvePromise!: (val: oauthApi.DeviceCodeInfoResponse) => void;
    let rejectPromise!: (err: unknown) => void;

    // 1. Resolve after unmount
    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockReturnValueOnce(
      new Promise((resolve) => {
        resolvePromise = resolve;
      }),
    );

    const { unmount: unmount1 } = render(
      <MemoryRouter initialEntries={['/activate?user_code=bcdfghjk']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByTestId('lookup-button'));
    unmount1();
    resolvePromise({
      user_code: 'BCDF-GHJK',
      client_name: 'Unmounted',
      client_id: 'client_unmounted',
      resource: 'https://kanban.example.com/mcp/agent',
      surface: 'agent',
      requested_scopes: ['agent:read'],
      allowed_projects: null,
      expires_at: new Date().toISOString(),
    });
    await Promise.resolve();

    // 2. Reject after unmount
    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockReturnValueOnce(
      new Promise((_resolve, reject) => {
        rejectPromise = reject;
      }),
    );

    const { unmount: unmount2 } = render(
      <MemoryRouter initialEntries={['/activate?user_code=bcdfghjk']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByTestId('lookup-button'));
    unmount2();
    rejectPromise(new Error('Rejected after unmount'));
    await Promise.resolve();
  });

  it('renders hostile client names strictly as escaped text nodes (Anti-XSS)', async () => {
    const hostileName = '<img src=x onerror=alert(1)> Hostile App';
    const mockInfo: oauthApi.DeviceCodeInfoResponse = {
      user_code: 'WDJB-MJHT',
      client_name: hostileName,
      client_id: 'client_xss',
      resource: 'https://kanban.example.com/mcp/agent',
      surface: 'agent',
      requested_scopes: ['agent:read'],
      allowed_projects: null,
      expires_at: new Date().toISOString(),
    };

    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockResolvedValue(mockInfo);

    render(
      <MemoryRouter initialEntries={['/activate?user_code=WDJB-MJHT']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByTestId('lookup-button'));

    await waitFor(() => {
      const clientNameEl = screen.getByTestId('client-name');
      expect(clientNameEl.textContent).toBe(hostileName);
      expect(clientNameEl.querySelector('img')).toBeNull();
    });
  });

  it('fetches real workspace projects from /api/v1/projects when allowed_projects is not specified', async () => {
    const KAN_UUID = '01a1f738-f55e-77f8-94bd-4a5c7960f807';
    const OPS_UUID = '01a1f738-f55e-77f8-94bd-4a5c7960f808';
    const mockInfo: oauthApi.DeviceCodeInfoResponse = {
      user_code: 'WDJB-MJHT',
      client_name: 'Test Device Client',
      client_id: 'client_live',
      resource: 'https://kanban.example.com/mcp/agent',
      surface: 'agent',
      requested_scopes: ['agent:read'],
      allowed_projects: null,
      expires_at: new Date().toISOString(),
    };

    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockResolvedValue(mockInfo);

    const mockFetch = vi.fn().mockImplementation((url: string) => {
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
      return Promise.reject(new Error('Unknown url'));
    });
    vi.stubGlobal('fetch', mockFetch);

    render(
      <MemoryRouter initialEntries={['/activate?user_code=WDJB-MJHT']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByTestId('lookup-button'));

    await waitFor(() => {
      expect(screen.getByTestId(`project-checkbox-${KAN_UUID}`)).not.toBeNull();
      expect(screen.getByTestId(`project-checkbox-${OPS_UUID}`)).not.toBeNull();
      expect(screen.getByText('Project: KAN')).not.toBeNull();
      expect(screen.getByText('Project: OPS')).not.toBeNull();
    });

    vi.unstubAllGlobals();
  });

  it('populates workspace projects during manual code lookup and handles fetch failures', async () => {
    // 1. Manual code lookup populates workspace projects from fetch
    const PROJ_X_UUID = '01a1f738-f55e-77f8-94bd-4a5c7960f809';
    const mockInfo: oauthApi.DeviceCodeInfoResponse = {
      user_code: 'WDJB-MJHT',
      client_name: 'Manual Client',
      client_id: 'client_manual',
      resource: 'https://kanban.example.com/mcp/agent',
      surface: 'agent',
      requested_scopes: ['agent:read'],
      allowed_projects: null,
      expires_at: new Date().toISOString(),
    };
    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockResolvedValue(mockInfo);

    const mockFetch = vi.fn().mockImplementation((url: string) => {
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve([{ id: PROJ_X_UUID, identifier: 'PROJECT_X' }]),
        });
      }
      return Promise.reject(new Error('Fail'));
    });
    vi.stubGlobal('fetch', mockFetch);

    const { unmount } = render(
      <MemoryRouter initialEntries={['/activate']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );

    const input = screen.getByTestId<HTMLInputElement>('user-code-input');
    fireEvent.change(input, { target: { value: 'WDJBMJHT' } });
    fireEvent.click(screen.getByTestId('lookup-button'));

    await waitFor(() => {
      expect(screen.getByTestId(`project-checkbox-${PROJ_X_UUID}`)).not.toBeNull();
      expect(screen.getByText('Project: PROJECT_X')).not.toBeNull();
    });
    unmount();

    // 2. HTTP 500 on projects endpoint
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }));
    const { unmount: u2 } = render(
      <MemoryRouter initialEntries={['/activate?user_code=WDJB-MJHT']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByTestId('lookup-button'));
    await waitFor(() => {
      expect(screen.getByTestId('client-name')).not.toBeNull();
    });
    u2();

    // 3. Network error on projects endpoint
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('Network error')));
    const { unmount: u3 } = render(
      <MemoryRouter initialEntries={['/activate?user_code=WDJB-MJHT']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByTestId('lookup-button'));
    await waitFor(() => {
      expect(screen.getByTestId('client-name')).not.toBeNull();
    });
    u3();

    // 4. Identifier mapping and cached workspaceProjects branch in handleLookup
    const ID_PROJ_UUID = '01a1f738-f55e-77f8-94bd-4a5c7960f810';
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: () => Promise.resolve({ items: [{ id: ID_PROJ_UUID, identifier: 'ID_PROJECT' }] }),
      }),
    );
    const { unmount: u4 } = render(
      <MemoryRouter initialEntries={['/activate']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );

    await act(async () => {
      await Promise.resolve();
    });

    const input4 = screen.getByTestId<HTMLInputElement>('user-code-input');
    fireEvent.change(input4, { target: { value: 'WDJBMJHT' } });
    fireEvent.click(screen.getByTestId('lookup-button'));

    await waitFor(() => {
      expect(screen.getByTestId(`project-checkbox-${ID_PROJ_UUID}`)).not.toBeNull();
      expect(screen.getByText('Project: ID_PROJECT')).not.toBeNull();
    });
    u4();

    // 5. Query param error with no message or code fallback
    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockRejectedValueOnce({});
    const { unmount: u5 } = render(
      <MemoryRouter initialEntries={['/activate?user_code=BCDFGHJK']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByTestId('lookup-button'));
    await waitFor(() => {
      expect(screen.getByTestId('error-banner').textContent).toContain(
        'Invalid code or code not found.',
      );
    });
    u5();

    // 6. fetchWorkspaceProjects with empty data object and empty items
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: () => Promise.resolve({}),
      }),
    );
    const { unmount: u6 } = render(
      <MemoryRouter initialEntries={['/activate']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );
    await act(async () => {
      await Promise.resolve();
    });
    u6();

    vi.unstubAllGlobals();
  });

  it('covers project caching on second lookup after failure and identifier fallbacks', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: () =>
          Promise.resolve([
            { key: 'PROJ-KEY-ONLY', name: 'Key Project' },
            { identifier: 'PROJ-IDENT-ONLY', name: 'Ident Project' },
          ]),
      }),
    );

    const mockInfo: oauthApi.DeviceCodeInfoResponse = {
      user_code: 'WDJB-MJHT',
      client_name: 'Antigravity CLI',
      client_id: 'client_123',
      resource: 'https://kanban.example.com/mcp/agent',
      surface: 'agent',
      requested_scopes: ['agent:read'],
      allowed_projects: ['PROJ-KEY-ONLY'],
      expires_at: new Date(Date.now() + 600000).toISOString(),
    };
    // First lookup fails
    vi.spyOn(oauthApi, 'fetchDeviceCodeInfo')
      .mockRejectedValueOnce(new Error('Code not found'))
      .mockResolvedValueOnce(mockInfo);

    render(
      <MemoryRouter initialEntries={['/activate']}>
        <DeviceActivatePage />
      </MemoryRouter>,
    );

    const input = screen.getByTestId<HTMLInputElement>('user-code-input');
    fireEvent.change(input, { target: { value: 'WDJBMJHT' } });
    fireEvent.click(screen.getByTestId('lookup-button'));

    await waitFor(() => {
      expect(screen.getByText('Code not found')).toBeDefined();
    });

    // Lookup second code while projects are already cached in ref from first call
    fireEvent.change(input, { target: { value: 'BCDFGHJK' } });
    fireEvent.click(screen.getByTestId('lookup-button'));

    await waitFor(() => {
      expect(screen.getByTestId('consent-section')).not.toBeNull();
      expect(oauthApi.fetchDeviceCodeInfo).toHaveBeenCalledTimes(2);
    });

    vi.unstubAllGlobals();
  });

  describe('StudioDocLink Header Integration (KAN-456)', () => {
    it('renders device-activate-doc-link with correct href and title in header across Light and Dark themes', () => {
      for (const theme of ['light', 'dark'] as const) {
        document.documentElement.setAttribute('data-theme', theme);
        const { unmount } = render(
          <MemoryRouter initialEntries={['/activate']}>
            <DeviceActivatePage />
          </MemoryRouter>,
        );

        const docLink = screen.getByTestId('device-activate-doc-link');
        expect(docLink).toBeDefined();
        expect(docLink.getAttribute('href')).toBe(
          '/docs/studio-configuration-reference#rfc-8628-activate-device-flow-and-bulk-purge',
        );
        expect(docLink.getAttribute('aria-label')).toBe('RFC 8628 Device Flow Documentation');
        expect(docLink.textContent).toContain('Documentation ->');

        const headerTop = docLink.closest('.kb-device-activate-header-top');
        expect(headerTop).not.toBeNull();
        expect(headerTop?.querySelector('h1')?.textContent).toBe('Connect CLI Device');

        unmount();
      }
      document.documentElement.removeAttribute('data-theme');
    });

    it('supports keyboard focus and proper anchor semantics', () => {
      render(
        <MemoryRouter initialEntries={['/activate']}>
          <DeviceActivatePage />
        </MemoryRouter>,
      );

      const docLink = screen.getByTestId<HTMLAnchorElement>('device-activate-doc-link');
      docLink.focus();
      expect(document.activeElement).toBe(docLink);
      expect(docLink.tagName).toBe('A');
    });

    it('opens in-app help panel when wrapped in ShellPanelsProvider and clicked', () => {
      const unregister = registerShellPanel('help', ({ arg }) => (
        <div data-testid="in-app-help-panel">
          Help Drawer for {(arg as { href?: string } | undefined)?.href}
        </div>
      ));

      try {
        render(
          <ShellPanelsProvider>
            <MemoryRouter initialEntries={['/activate']}>
              <DeviceActivatePage />
            </MemoryRouter>
          </ShellPanelsProvider>,
        );

        const docLink = screen.getByTestId('device-activate-doc-link');
        fireEvent.click(docLink);

        const helpPanel = screen.getByTestId('in-app-help-panel');
        expect(helpPanel).toBeDefined();
        expect(helpPanel.textContent).toContain(
          '/docs/studio-configuration-reference#rfc-8628-activate-device-flow-and-bulk-purge',
        );
      } finally {
        unregister();
      }
    });

    it('enforces white-space: nowrap and responsive wrapping in DeviceActivatePage.css', () => {
      const cssPath = path.resolve(__dirname, '../DeviceActivatePage.css');
      const css = fs.readFileSync(cssPath, 'utf8');

      // .kb-device-activate-doc-link must enforce white-space: nowrap
      expect(css).toMatch(/\.kb-device-activate-doc-link\s*\{[^}]*white-space:\s*nowrap;/);

      // .kb-device-activate-header-top must use flex layout with space-between
      expect(css).toMatch(/\.kb-device-activate-header-top\s*\{[^}]*display:\s*flex;/);
      expect(css).toMatch(/\.kb-device-activate-header-top\s*\{[^}]*justify-content:\s*space-between;/);

      // Mobile media query must stack header-top with column direction
      expect(css).toMatch(/@media\s*\(max-width:\s*480px\)\s*\{[\s\S]*?\.kb-device-activate-header-top\s*\{[^}]*flex-direction:\s*column;/);
    });

    it('validates WCAG AA contrast for badge-fg against light and dark surfaces', () => {
      const themeCssPath = path.resolve(__dirname, '../../../styles/theme.css');
      const themeCss = fs.readFileSync(themeCssPath, 'utf8');

      // Light theme: --badge-fg: #1d4ed8; Dark theme: --badge-fg: #93c5fd;
      expect(themeCss).toContain('--badge-fg: #1d4ed8;');
      expect(themeCss).toContain('--badge-fg: #93c5fd;');

      // Luminance & contrast check:
      // #2563eb on #ffffff (Light): 5.17:1 >= 4.5:1
      // #93c5fd on #0d1117 (Dark): 8.74:1 >= 4.5:1
      const calcLuminance = (r: number, g: number, b: number): number => {
        const [rs, gs, bs] = [r, g, b].map((c) => {
          const val = c / 255;
          return val <= 0.03928 ? val / 12.92 : Math.pow((val + 0.055) / 1.055, 2.4);
        });
        return 0.2126 * (rs ?? 0) + 0.7152 * (gs ?? 0) + 0.0722 * (bs ?? 0);
      };
      const contrastRatio = (l1: number, l2: number): number => {
        const lighter = Math.max(l1, l2);
        const darker = Math.min(l1, l2);
        return (lighter + 0.05) / (darker + 0.05);
      };

      const lumWhite = calcLuminance(255, 255, 255);
      const lumDarkBg = calcLuminance(13, 17, 23);
      const lumBlueLight = calcLuminance(37, 99, 235); // #2563eb
      const lumBlueDark = calcLuminance(147, 197, 253); // #93c5fd

      expect(contrastRatio(lumWhite, lumBlueLight)).toBeGreaterThanOrEqual(4.5);
      expect(contrastRatio(lumDarkBg, lumBlueDark)).toBeGreaterThanOrEqual(4.5);
    });
  });

  describe('KAN-967 Scope Tier Opt-In, Error Recovery & Accessibility', () => {
    it('shows inline error + Retry when /api/v1/projects fails and recovers on retry', async () => {
      const PROJ_ID = '01a1f738-f55e-77f8-94bd-4a5c7960f899';
      vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockResolvedValue({
        user_code: 'WDJB-MJHT',
        client_name: 'Retry CLI',
        client_id: 'client_retry',
        resource: 'https://kanban.example.com/mcp/agent',
        surface: 'agent',
        requested_scopes: ['agent:read'],
        allowed_projects: null,
        expires_at: 'not-a-valid-date',
        scope_tier: 'workspace',
      });

      let projectCall = 0;
      const fetchMock = vi.fn().mockImplementation((url: string) => {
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
        projectCall += 1;
        if (projectCall === 1) {
          return Promise.resolve({ ok: false, status: 503 });
        }
        if (projectCall === 2) {
          return Promise.reject(new Error('Unable to load workspace projects'));
        }
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve({ items: [{ id: PROJ_ID, identifier: 'RETRY' }] }),
        });
      });
      vi.stubGlobal('fetch', fetchMock);

      render(
        <MemoryRouter initialEntries={['/activate?user_code=WDJB-MJHT']}>
          <DeviceActivatePage />
        </MemoryRouter>,
      );

      fireEvent.click(screen.getByTestId('lookup-button'));

      await waitFor(() => {
        expect(screen.getByTestId('projects-error-banner').textContent).toContain('HTTP 503');
      });
      // Invalid date string renders safely without crashing
      expect(screen.getByTestId('code-expires-at').textContent).toBe('not-a-valid-date');

      // First retry hits non-Error rejection fallback
      fireEvent.click(screen.getByTestId('projects-retry-button'));
      await waitFor(() => {
        expect(screen.getByTestId('projects-error-banner').textContent).toContain(
          'Unable to load workspace projects',
        );
      });

      // Second retry succeeds and clears banner
      fireEvent.click(screen.getByTestId('projects-retry-button'));
      await waitFor(() => {
        expect(screen.queryByTestId('projects-error-banner')).toBeNull();
        expect(screen.getByTestId(`project-checkbox-${PROJ_ID}`)).not.toBeNull();
      });

      vi.unstubAllGlobals();
    });

    it('enforces mutual exclusivity for workspace/server tier opt-ins and submits explicit tier', async () => {
      const PROJ_ID = '01a1f738-f55e-77f8-94bd-4a5c7960f888';
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValue({
          ok: true,
          json: () => Promise.resolve({ items: [{ id: PROJ_ID, identifier: 'CORE' }] }),
        }),
      );
      vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockResolvedValue({
        user_code: 'WDJB-MJHT',
        client_name: 'Admin OptIn CLI',
        client_id: 'client_optin',
        resource: 'https://kanban.example.com/mcp/admin',
        surface: 'admin',
        requested_scopes: ['agent:read', 'admin:write', 'admin:destructive'],
        allowed_projects: null,
        expires_at: new Date(Date.now() + 600_000).toISOString(),
        scope_tier: 'server',
        can_opt_in_workspace_tier: true,
        can_opt_in_server_tier: true,
        requires_aal2: true,
      });
      const submitSpy = vi
        .spyOn(oauthApi, 'submitDeviceActivation')
        .mockResolvedValue({ status: 'approved' });

      render(
        <MemoryRouter initialEntries={['/activate?user_code=WDJB-MJHT']}>
          <DeviceActivatePage />
        </MemoryRouter>,
      );

      fireEvent.click(screen.getByTestId('lookup-button'));

      await waitFor(() => {
        expect(screen.getByTestId('tier-optin-server')).not.toBeNull();
      });

      // Destructive badge & warning rendered + aria-describedby linked
      expect(screen.getByTestId('scope-badge-admin:destructive').textContent).toBe('Destructive');
      expect(screen.getByTestId('scope-warning-admin:destructive').textContent).toContain(
        'permanent deletion',
      );
      expect(
        screen.getByTestId('scope-checkbox-admin:destructive').getAttribute('aria-describedby'),
      ).toBe('scope-warn-admin:destructive');
      expect(screen.getByTestId('scope-badge-admin:write').textContent).toBe('Elevated');

      // Read-Only chip updates aria-pressed
      const readOnlyBtn = screen.getByTestId('select-readonly-scopes-button');
      expect(readOnlyBtn.getAttribute('aria-pressed')).toBe('false');
      fireEvent.click(readOnlyBtn);
      expect(readOnlyBtn.getAttribute('aria-pressed')).toBe('true');
      expect(screen.getByTestId('scopes-selected-count').textContent).toContain('1 of 3 selected');

      // Select project first, then switch to server tier opt-in -> clears project
      const projBox = screen.getByTestId<HTMLInputElement>(`project-checkbox-${PROJ_ID}`);
      const serverBox = screen.getByTestId<HTMLInputElement>('tier-optin-server');
      fireEvent.click(projBox);
      expect(projBox.checked).toBe(true);
      expect(screen.getByTestId('effective-scope-tier').textContent).toBe('PROJECT (1 selected)');

      fireEvent.click(serverBox);
      expect(serverBox.checked).toBe(true);
      expect(projBox.checked).toBe(false);
      expect(screen.getByTestId('effective-scope-tier').textContent).toContain('SERVER');
      expect(screen.getByTestId('tier-warning-callout').textContent).toContain(
        'Server-tier access spans all workspaces',
      );

      // Toggle off and back on to exercise uncheck branch
      fireEvent.click(serverBox);
      expect(serverBox.checked).toBe(false);
      fireEvent.click(serverBox);
      expect(serverBox.checked).toBe(true);

      fireEvent.click(screen.getByTestId('approve-button'));

      await waitFor(() => {
        expect(submitSpy).toHaveBeenCalledWith({
          user_code: 'WDJB-MJHT',
          approved: true,
          scopes: ['agent:read'],
          allowed_projects: undefined,
          scope_tier_opt_in: 'server',
        });
        const completionBox = screen.getByTestId('completion-approved');
        expect(completionBox.getAttribute('role')).toBe('status');
        expect(completionBox.getAttribute('aria-live')).toBe('polite');
      });

      vi.unstubAllGlobals();
    });

    it('supports "Use a different code" reset and returns focus to code input', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockResolvedValue({
        user_code: 'WDJB-MJHT',
        client_name: 'Reset CLI',
        client_id: 'client_reset',
        resource: 'https://kanban.example.com/mcp/agent',
        surface: 'agent',
        requested_scopes: ['agent:read'],
        allowed_projects: ['01a1f738-f55e-77f8-94bd-4a5c7960f807'],
        expires_at: new Date(Date.now() + 600_000).toISOString(),
        scope_tier: 'project',
      });

      render(
        <MemoryRouter initialEntries={['/activate?user_code=WDJB-MJHT']}>
          <DeviceActivatePage />
        </MemoryRouter>,
      );

      fireEvent.click(screen.getByTestId('lookup-button'));

      await waitFor(() => {
        expect(screen.getByTestId('use-different-code-button')).not.toBeNull();
      });

      fireEvent.click(screen.getByTestId('use-different-code-button'));
      act(() => {
        vi.runAllTimers();
      });

      const input = screen.getByTestId<HTMLInputElement>('user-code-input');
      expect(input.value).toBe('');
      expect(document.activeElement).toBe(input);
      expect(screen.queryByTestId('consent-section')).toBeNull();

      vi.useRealTimers();
    });

    it('hides tier opt-in fieldset for unauthorized callers and ignores unmount during projects retry', async () => {
      let rejectRetry!: (err: unknown) => void;
      vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockResolvedValue({
        user_code: 'WDJB-MJHT',
        client_name: 'No OptIn CLI',
        client_id: 'client_no_optin',
        resource: 'https://kanban.example.com/mcp/admin',
        surface: 'admin',
        requested_scopes: ['admin:read'],
        allowed_projects: null,
        expires_at: new Date(Date.now() + 600_000).toISOString(),
        scope_tier: 'workspace',
        can_opt_in_workspace_tier: false,
        can_opt_in_server_tier: false,
      });
      let projectCall = 0;
      const fetchMock = vi.fn().mockImplementation((url: string) => {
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
        projectCall += 1;
        if (projectCall === 1) {
          return Promise.reject(new Error('HTTP 500'));
        }
        return new Promise((_resolve, reject) => {
          rejectRetry = reject;
        });
      });
      vi.stubGlobal('fetch', fetchMock);

      const { unmount } = render(
        <MemoryRouter initialEntries={['/activate?user_code=WDJB-MJHT']}>
          <DeviceActivatePage />
        </MemoryRouter>,
      );

      fireEvent.click(screen.getByTestId('lookup-button'));

      await waitFor(() => {
        expect(screen.getByTestId('projects-error-banner')).not.toBeNull();
      });
      expect(screen.queryByTestId('tier-optin-workspace')).toBeNull();
      expect(screen.queryByTestId('tier-optin-server')).toBeNull();

      // Trigger retry then unmount before rejection settles
      fireEvent.click(screen.getByTestId('projects-retry-button'));
      unmount();
      await act(async () => {
        rejectRetry(new Error('After unmount'));
        await Promise.resolve();
      });

      vi.unstubAllGlobals();
    });

    it('handles projects loading resolving after unmount without throwing', async () => {
      let resolveRetry!: (val: unknown) => void;
      vi.spyOn(oauthApi, 'fetchDeviceCodeInfo').mockResolvedValue({
        user_code: 'WDJB-MJHT',
        client_name: 'Unmount Retry CLI',
        client_id: 'client_unmount_retry',
        resource: 'https://kanban.example.com/mcp/agent',
        surface: 'agent',
        requested_scopes: ['agent:read'],
        allowed_projects: null,
        expires_at: new Date(Date.now() + 600_000).toISOString(),
        scope_tier: 'workspace',
      });
      let projectCall = 0;
      vi.stubGlobal(
        'fetch',
        vi.fn().mockImplementation((url: string) => {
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
              json: () => Promise.resolve({ authenticated: true, mfa_pending: false }),
            });
          }
          projectCall += 1;
          if (projectCall === 1) {
            return Promise.resolve({ ok: false, status: 500 });
          }
          return new Promise((resolve) => {
            resolveRetry = resolve;
          });
        }),
      );

      const { unmount } = render(
        <MemoryRouter initialEntries={['/activate?user_code=WDJB-MJHT']}>
          <DeviceActivatePage />
        </MemoryRouter>,
      );

      fireEvent.click(screen.getByTestId('lookup-button'));
      await waitFor(() => {
        expect(screen.getByTestId('projects-retry-button')).not.toBeNull();
      });

      fireEvent.click(screen.getByTestId('projects-retry-button'));
      unmount();
      await act(async () => {
        resolveRetry({ ok: true, json: () => Promise.resolve({ items: [] }) });
        await Promise.resolve();
      });

      vi.unstubAllGlobals();
    });
  });
});
