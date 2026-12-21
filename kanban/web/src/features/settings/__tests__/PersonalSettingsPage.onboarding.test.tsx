// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import { PersonalSettingsPage } from '../PersonalSettingsPage';
import * as api from '../personalSettingsApi';
import * as authApi from '../../auth/authApi';

vi.mock('../personalSettingsApi');
vi.mock('../../auth/authApi');

function LocationEcho() {
  const loc = useLocation();
  return <div data-testid="location-echo">{`${loc.pathname}${loc.search}${loc.hash}`}</div>;
}

function renderPersonalSettings(initialEntry: string) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route
            path="/settings/profile"
            element={
              <>
                <PersonalSettingsPage />
                <LocationEcho />
              </>
            }
          />
          <Route path="/settings/mcp" element={<LocationEcho />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('PersonalSettingsPage 2-Tab Onboarding Custody Takeover (KAN-853)', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.mocked(api.fetchMyProfile).mockResolvedValue({
      principal_id: '11111111-1111-4111-8111-111111111111',
      display_name: 'Admin User',
      username: 'admin',
      email: 'admin@example.com',
      timezone: 'UTC',
      avatar_url: null,
      roles: ['admin'],
      is_server_admin: true,
    });
    vi.mocked(api.fetchMfaStatus).mockResolvedValue({
      totp_enabled: true,
      passkeys_count: 0,
      recovery_codes_remaining: 10,
    });
    vi.mocked(api.fetchPasskeys).mockResolvedValue([]);
    vi.mocked(api.fetchExternalIdentities).mockResolvedValue([]);
    vi.mocked(api.fetchUserPreferences).mockResolvedValue({
      principal_id: '11111111-1111-4111-8111-111111111111',
      workspace_id: 'ws-1',
      agent_onboarding_prefs: {
        scope: 'local_only',
        execution_mode: 'swarm',
        model_strategy: 'quota_sipping_flash',
        qa_rigor: 'strict_forensic',
        custom_notes: '',
      },
    });
    vi.mocked(authApi.fetchAuthCards).mockResolvedValue({ cards: [] });
  });

  it('auto-scrolls respecting reduced motion, focuses #current-password, spotlights #change-password, and rotates password cleanly', async () => {
    const scrollIntoViewMock = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoViewMock;

    Object.defineProperty(window, 'matchMedia', {
      writable: true,
      configurable: true,
      value: vi.fn().mockReturnValue({ matches: true }),
    });

    vi.mocked(api.changePassword).mockResolvedValue({ status: 'ok' } as never);

    renderPersonalSettings('/settings/profile?onboarding=password#change-password');

    const callout = await screen.findByTestId('onboarding-password-callout');
    expect(callout.getAttribute('role')).toBe('note');

    const section = document.getElementById('change-password');
    expect(section).not.toBeNull();
    expect(section?.className).toContain('kb-personal-settings-section--spotlight');

    await waitFor(() => {
      expect(scrollIntoViewMock).toHaveBeenCalledWith({
        behavior: 'auto',
        block: 'start',
      });
      expect(document.activeElement).toBe(screen.getByTestId('current-password-input'));
    });

    fireEvent.change(screen.getByTestId('current-password-input'), {
      target: { value: 'AgentTempPass14Chars!' },
    });
    fireEvent.change(screen.getByTestId('new-password-input'), {
      target: { value: 'HumanCustodyPass14!' },
    });
    fireEvent.change(screen.getByTestId('confirm-password-input'), {
      target: { value: 'HumanCustodyPass14!' },
    });

    fireEvent.click(screen.getByTestId('change-password-btn'));

    await waitFor(() => {
      expect(api.changePassword).toHaveBeenCalledWith({
        current_password: 'AgentTempPass14Chars!',
        new_password: 'HumanCustodyPass14!',
      });
      expect(screen.getByTestId('onboarding-password-rotated-callout')).toBeDefined();
      expect(screen.getByTestId('location-echo').textContent).not.toContain('onboarding=password');
    });

    const continueLink = screen.getByTestId('onboarding-continue-to-mcp-link');
    expect(continueLink.getAttribute('href')).toBe('/settings/mcp?onboarding=token');
  });

  it('offers Replace Authenticator App when TOTP is enabled without hitting 409 LAST_FACTOR', async () => {
    vi.mocked(api.enrollTotp).mockResolvedValue({
      secret: 'JBSWY3DPEHPK3PXP',
      provisioning_uri: 'otpauth://totp/kanban:admin?secret=JBSWY3DPEHPK3PXP',
    });
    vi.mocked(api.confirmTotp).mockResolvedValue({
      ok: true,
      recovery_codes: ['code-1', 'code-2'],
    });

    renderPersonalSettings('/settings/profile?onboarding=password#change-password');

    const replaceBtn = await screen.findByTestId('replace-totp-btn');
    expect(screen.getByTestId('disable-totp-btn')).toBeDefined();

    fireEvent.click(replaceBtn);

    await waitFor(() => {
      expect(api.enrollTotp).toHaveBeenCalledTimes(1);
      expect(api.deleteTotp).not.toHaveBeenCalled();
      expect(screen.getByTestId('totp-secret-key')).toBeDefined();
    });
  });

  it('rejects hostile onboarding query parameter values without reflecting them into DOM', async () => {
    const { container } = renderPersonalSettings(
      '/settings/profile?onboarding=%3Cscript%3Ealert(1)%3C%2Fscript%3E',
    );

    await screen.findByTestId('personal-settings-page');
    expect(screen.queryByTestId('onboarding-password-callout')).toBeNull();
    expect(container.innerHTML).not.toContain('<script>');
    expect(container.querySelector('[style]')).toBeNull();
  });
});
