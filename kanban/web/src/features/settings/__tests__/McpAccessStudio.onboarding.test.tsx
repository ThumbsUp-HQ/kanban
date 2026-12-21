// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router';
import { McpAccessStudio, sanitizeProjectKeyParam } from '../McpAccessStudio';
import * as settingsApi from '../settingsApi';
import * as clientModule from '../../../api/client';

vi.mock('../../../app/useSystemStatus', () => ({
  useSystemStatus: vi.fn(() => ({
    data: { allow_unlimited_mcp_keys: true },
    isLoading: false,
    error: null,
  })),
}));

vi.mock('../McpUnifiedStudio', () => ({
  WorkloadFederationSection: () => <div data-testid="mock-workload-federation" />,
}));

function renderStudio(initialEntry: string) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <McpAccessStudio
          tier="personal"
          user={{
            is_server_admin: true,
            is_workspace_admin: true,
            is_project_admin: true,
            workspace_role: 'WORKSPACE_ADMIN',
          }}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('McpAccessStudio Onboarding Custody Takeover & CWE-451 Hygiene (KAN-853)', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(clientModule, 'apiFetch').mockImplementation((_method, path) => {
      if (path === '/api/v1/projects') {
        return Promise.resolve({ items: [{ id: 'p-gen', identifier: 'GEN', name: 'General' }] });
      }
      if (path === '/api/v1/workspaces') {
        return Promise.resolve([{ id: 'w-1', name: 'General', slug: 'general', is_current: true }]);
      }
      return Promise.resolve({});
    });
    vi.spyOn(settingsApi, 'fetchConnectedApps').mockResolvedValue([]);
  });

  it('validates project keys strictly against PROJECT_KEY_REGEX and prevents unvalidated DOM/<option> reflection', async () => {
    expect(sanitizeProjectKeyParam('GEN')).toBe('GEN');
    expect(sanitizeProjectKeyParam('KANBA1')).toBe('KANBA1');
    expect(sanitizeProjectKeyParam('lowercase')).toBeNull();
    expect(sanitizeProjectKeyParam('1BAD')).toBeNull();
    expect(sanitizeProjectKeyParam('<img onerror=alert(1)>')).toBeNull();
    expect(sanitizeProjectKeyParam('TOO_LONG_KEY')).toBeNull();

    vi.spyOn(settingsApi, 'fetchUnifiedMcpKeys').mockResolvedValue([]);

    const { container } = renderStudio(
      '/settings/mcp?scope=project&project=%3Cimg%20onerror%3Dalert(1)%3E&onboarding=%3Cscript%3Ealert(1)%3C%2Fscript%3E',
    );

    await waitFor(() => {
      expect(screen.getByTestId('mcp-access-studio')).toBeDefined();
    });

    expect(screen.queryByTestId('onboarding-mcp-token-callout')).toBeNull();
    expect(container.innerHTML).not.toContain('onerror=alert');
    expect(container.innerHTML).not.toContain('<script>');
    expect(container.querySelector('[style]')).toBeNull();
  });

  it('shows 0-active-keys integrity badge and quick-mints recommended local-coding-agent key', async () => {
    // Include a revoked key to confirm only active keys are counted
    vi.spyOn(settingsApi, 'fetchUnifiedMcpKeys').mockResolvedValue([
      {
        id: 'key-revoked',
        label: 'Old Revoked Key',
        display_hint: '0000',
        surface: 'agent',
        scope_tier: 'project',
        scopes: ['agent:read'],
        allowed_projects: ['GEN'],
        created_at: new Date().toISOString(),
        expires_at: new Date().toISOString(),
        last_used_at: null,
        revoked_at: new Date().toISOString(),
      },
    ]);

    const mintSpy = vi.spyOn(settingsApi, 'mintUnifiedMcpKey').mockResolvedValue({
      id: 'key-new-1',
      label: 'local-coding-agent',
      display_hint: 'abcd',
      raw_key: 'kb_' + 'agt_' + 'x'.repeat(43),
      surface: 'agent',
      scope_tier: 'project',
      scopes: ['agent:read', 'agent:write'],
      allowed_projects: ['GEN'],
      created_at: new Date().toISOString(),
      expires_at: new Date(Date.now() + 86400000 * 30).toISOString(),
      last_used_at: null,
      revoked_at: null,
    });

    renderStudio('/settings/mcp?scope=project&project=GEN&onboarding=token');

    const callout = await screen.findByTestId('onboarding-mcp-token-callout');
    expect(callout.getAttribute('role')).toBe('note');
    expect(await screen.findByTestId('onboarding-zero-keys-badge')).toBeDefined();
    expect(screen.queryByTestId('onboarding-existing-keys-badge')).toBeNull();

    fireEvent.click(screen.getByTestId('onboarding-quick-mint-btn'));

    await waitFor(() => {
      expect(screen.getByTestId('mint-modal-card')).toBeDefined();
    });

    expect(screen.getByTestId<HTMLInputElement>('mint-label-input').value).toBe(
      'local-coding-agent',
    );
    expect(screen.getByTestId<HTMLSelectElement>('mint-surface-select').value).toBe('agent');
    expect(screen.getByTestId<HTMLSelectElement>('mint-key-scope-type-select').value).toBe(
      'personal_user:project',
    );
    expect(screen.getByTestId<HTMLInputElement>('mint-project-input').value).toBe('GEN');
    expect(screen.getByTestId<HTMLSelectElement>('mint-expiry-select').value).toBe('30');
    expect(screen.queryByTestId('mint-overprivileged-agent-warning')).toBeNull();

    fireEvent.click(screen.getByTestId('mint-submit-btn'));

    await waitFor(() => {
      expect(mintSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          label: 'local-coding-agent',
          surface: 'agent',
          scope_tier: 'project',
          owner_kind: 'personal_user',
          capability_mask: 31,
          expires_in_days: 30,
          project_ref: 'GEN',
        }),
      );
    });
  });

  it('shows existing-keys warning badge when >0 active keys exist and warns on overprivileged settings', async () => {
    vi.spyOn(settingsApi, 'fetchUnifiedMcpKeys').mockResolvedValue([
      {
        id: 'key-active-1',
        label: 'Existing Active Key',
        display_hint: '1234',
        surface: 'agent',
        scope_tier: 'workspace',
        scopes: ['agent:read'],
        allowed_projects: null,
        created_at: new Date().toISOString(),
        expires_at: new Date().toISOString(),
        last_used_at: null,
        revoked_at: null,
      },
    ]);

    renderStudio('/settings/mcp?onboarding=token');

    const existingBadge = await screen.findByTestId('onboarding-existing-keys-badge');
    expect(existingBadge.textContent).toContain('1 active key');
    expect(screen.queryByTestId('onboarding-zero-keys-badge')).toBeNull();

    fireEvent.click(screen.getByTestId('onboarding-quick-mint-btn'));
    await waitFor(() => {
      expect(screen.getByTestId('mint-modal-card')).toBeDefined();
    });

    // 1. Switch surface to admin -> triggers danger warning
    fireEvent.change(screen.getByTestId('mint-surface-select'), { target: { value: 'admin' } });
    const adminWarning = screen.getByTestId('mint-overprivileged-agent-warning');
    expect(adminWarning.getAttribute('role')).toBe('note');

    // 2. Switch back to agent + mask 31 -> warning clears
    fireEvent.change(screen.getByTestId('mint-surface-select'), { target: { value: 'agent' } });
    expect(screen.queryByTestId('mint-overprivileged-agent-warning')).toBeNull();

    // 3. Switch scope to global -> triggers danger warning
    fireEvent.click(screen.getByTestId('scope-tier-pill-global'));
    expect(screen.getByTestId('mint-overprivileged-agent-warning')).toBeDefined();

    // 4. Switch scope back to workspace, enable ADMIN bit (64) -> triggers danger warning
    fireEvent.click(screen.getByTestId('scope-tier-pill-workspace'));
    expect(screen.queryByTestId('mint-overprivileged-agent-warning')).toBeNull();

    fireEvent.click(screen.getByTestId('cap-bit-64'));
    expect(screen.getByTestId('mint-overprivileged-agent-warning')).toBeDefined();
  });
});
