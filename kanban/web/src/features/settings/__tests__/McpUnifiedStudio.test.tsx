// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within, act } from '@testing-library/react';
import React from 'react';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router';
import { McpAccessStudio } from '../McpAccessStudio';
import { WorkloadFederationSection, type WorkloadIdentityPolicyItem } from '../McpUnifiedStudio';
import * as settingsApi from '../settingsApi';
import * as clientModule from '../../../api/client';
import { ProjectMcpRedirect, WorkspaceMcpRedirect, AdminMcpRedirect } from '../../../app/routes';

vi.mock('../../../app/useSystemStatus', () => ({
  useSystemStatus: vi.fn(() => ({
    data: { allow_unlimited_mcp_keys: true },
    isLoading: false,
    error: null,
  })),
}));

vi.mock('../../auth/SecondFactorStep', () => ({
  SecondFactorStep: ({
    onSuccess,
    onError,
    onSessionExpired,
    onCancel,
  }: {
    onSuccess?: () => void;
    onError?: () => void;
    onSessionExpired?: () => void;
    onCancel?: () => void;
  }) => (
    <div data-testid="second-factor-step-mock">
      <button type="button" data-testid="mfa-success-btn" onClick={() => onSuccess?.()}>
        MFA Success
      </button>
      <button type="button" data-testid="mfa-expired-btn" onClick={() => onSessionExpired?.()}>
        MFA Expired
      </button>
      <button type="button" data-testid="mfa-cancel-btn" onClick={() => onCancel?.()}>
        MFA Cancel
      </button>
      <button type="button" data-testid="mfa-error-btn" onClick={() => onError?.()}>
        MFA Error
      </button>
    </div>
  ),
}));

describe('Unified MCP Studio (KAN-31)', () => {
  const mockKeys: settingsApi.McpApiKeyItem[] = [
    {
      id: 'key-personal',
      label: 'Personal Developer Key',
      display_hint: '1a2b',
      surface: 'agent',
      scope_tier: 'personal_user',
      scopes: ['agent:read', 'agent:write'],
      allowed_projects: null,
      created_at: new Date().toISOString(),
      expires_at: null,
      last_used_at: null,
      revoked_at: null,
    },
    {
      id: 'key-project-kanba',
      label: 'KANBA Automation Bot',
      display_hint: '3c4d',
      surface: 'agent',
      scope_tier: 'project',
      scopes: ['agent:read', 'agent:write'],
      allowed_projects: ['KANBA'],
      created_at: new Date().toISOString(),
      expires_at: null,
      last_used_at: null,
      revoked_at: null,
    },
    {
      id: 'key-project-qaadm',
      label: 'QAADM Automation Bot',
      display_hint: '5e6f',
      surface: 'agent',
      scope_tier: 'project',
      scopes: ['agent:read', 'agent:write'],
      allowed_projects: ['QAADM'],
      created_at: new Date().toISOString(),
      expires_at: null,
      last_used_at: null,
      revoked_at: null,
    },
    {
      id: 'key-workspace',
      label: 'Workspace Shared Bot',
      display_hint: '7g8h',
      surface: 'agent',
      scope_tier: 'workspace',
      scopes: ['agent:read'],
      allowed_projects: null,
      created_at: new Date().toISOString(),
      expires_at: null,
      last_used_at: null,
      revoked_at: null,
    },
    {
      id: 'key-server',
      label: 'Server Administrative Bot',
      display_hint: '9i0j',
      surface: 'admin',
      scope_tier: 'global',
      scopes: ['admin:read'],
      allowed_projects: null,
      created_at: new Date().toISOString(),
      expires_at: null,
      last_used_at: null,
      revoked_at: null,
    },
  ];

  const adminUser = {
    is_server_admin: true,
    is_workspace_admin: true,
    is_project_admin: true,
    workspace_role: 'SERVER_ADMIN',
  };

  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(clientModule, 'apiFetch').mockResolvedValue(adminUser);
    vi.spyOn(settingsApi, 'fetchPersonalMcpKeys').mockResolvedValue(mockKeys);
    vi.spyOn(settingsApi, 'fetchUnifiedMcpKeys').mockResolvedValue(mockKeys);
    vi.spyOn(settingsApi, 'fetchConnectedApps').mockResolvedValue([]);
  });

  it('renders unified scope pills and explanatory architecture card', async () => {
    render(
      <MemoryRouter initialEntries={['/settings/mcp']}>
        <McpAccessStudio user={adminUser} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('mcp-access-studio')).toBeDefined();
      expect(screen.getByTestId('mcp-scope-explainer')).toBeDefined();
      expect(screen.getByTestId('scope-pill-all')).toBeDefined();
      expect(screen.getByTestId('scope-pill-project')).toBeDefined();
      expect(screen.getByTestId('scope-pill-workspace')).toBeDefined();
      expect(screen.getByTestId('scope-pill-server')).toBeDefined();
    });

    // Check explainer text content contains key distinctions
    const explainer = screen.getByTestId('mcp-scope-explainer');
    expect(explainer.textContent).toContain('Personal Keys vs Service Bot Keys');
    expect(explainer.textContent).toContain('Scope Tiers');
  });

  it('filters keys by scope pills and shows project selector when Project scope is active', async () => {
    render(
      <MemoryRouter initialEntries={['/settings/mcp']}>
        <McpAccessStudio user={adminUser} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('key-row-key-personal')).toBeDefined();
      expect(screen.getByTestId('key-row-key-project-kanba')).toBeDefined();
      expect(screen.getByTestId('key-row-key-workspace')).toBeDefined();
      expect(screen.getByTestId('key-row-key-server')).toBeDefined();
    });

    // Switch to Workspace pill
    fireEvent.click(screen.getByTestId('scope-pill-workspace'));
    await waitFor(() => {
      expect(screen.getByTestId('key-row-key-workspace')).toBeDefined();
      expect(screen.queryByTestId('key-row-key-personal')).toBeNull();
      expect(screen.queryByTestId('key-row-key-server')).toBeNull();
    });

    // Switch to Server pill
    fireEvent.click(screen.getByTestId('scope-pill-server'));
    await waitFor(() => {
      expect(screen.getByTestId('key-row-key-server')).toBeDefined();
      expect(screen.queryByTestId('key-row-key-workspace')).toBeNull();
    });

    // Switch to Project pill
    fireEvent.click(screen.getByTestId('scope-pill-project'));
    await waitFor(() => {
      expect(screen.getByTestId('scope-project-container')).toBeDefined();
      expect(screen.getByTestId('scope-project-select')).toBeDefined();
      expect(screen.getByTestId('key-row-key-project-kanba')).toBeDefined();
      expect(screen.queryByTestId('key-row-key-project-qaadm')).toBeNull();
    });

    // Change project selector to QAADM
    fireEvent.change(screen.getByTestId('scope-project-select'), {
      target: { value: 'QAADM' },
    });
    await waitFor(() => {
      expect(screen.getByTestId('key-row-key-project-qaadm')).toBeDefined();
      expect(screen.queryByTestId('key-row-key-project-kanba')).toBeNull();
    });
  });

  it('switches between My Keys and Governance views and updates title', async () => {
    render(
      <MemoryRouter initialEntries={['/settings/mcp']}>
        <McpAccessStudio user={adminUser} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('admin-view-toggle')).toBeDefined();
      expect(screen.getByTestId('studio-title').textContent).toContain('Personal MCP Keys & Connected Apps');
    });

    // Switch to Governance
    fireEvent.click(screen.getByTestId('view-governance-btn'));
    await waitFor(() => {
      expect(screen.getByTestId('studio-title').textContent).toContain('Governance');
      expect(settingsApi.fetchUnifiedMcpKeys).toHaveBeenCalledWith(
        expect.objectContaining({ view: 'governance' }),
      );
    });

    // Switch back to My Keys
    fireEvent.click(screen.getByTestId('view-mine-btn'));
    await waitFor(() => {
      expect(screen.getByTestId('studio-title').textContent).toContain('Personal MCP Keys & Connected Apps');
    });
  });

  it('hides admin view toggle when caller is non-admin viewer or guest', async () => {
    const regularUser = {
      is_server_admin: false,
      is_workspace_admin: false,
      is_project_admin: false,
      workspace_role: 'WORKSPACE_MEMBER',
    };

    render(
      <MemoryRouter initialEntries={['/settings/mcp']}>
        <McpAccessStudio user={regularUser} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('mcp-access-studio')).toBeDefined();
      expect(screen.queryByTestId('admin-view-toggle')).toBeNull();
    });
  });

  it('pre-fills scope tier in mint modal according to active scope filter', async () => {
    render(
      <MemoryRouter initialEntries={['/settings/mcp?scope=server']}>
        <McpAccessStudio user={adminUser} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('mint-key-button')).toBeDefined();
    });

    fireEvent.click(screen.getByTestId('mint-key-button'));
    await waitFor(() => {
      expect(screen.getByTestId('mint-modal-card')).toBeDefined();
      const scopeSelect = screen.getByTestId<HTMLSelectElement>('mint-key-scope-type-select');
      expect(scopeSelect.value).toBe('service_bot:global');
    });
  });

  it('handles AAL2 cancellation on loadData in governance view without error banners', async () => {
    vi.spyOn(settingsApi, 'fetchUnifiedMcpKeys')
      .mockRejectedValueOnce(new clientModule.Aal2StepUpCancelledError())
      .mockResolvedValueOnce(mockKeys);

    render(
      <MemoryRouter initialEntries={['/settings/mcp?view=governance']}>
        <McpAccessStudio user={adminUser} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(settingsApi.fetchUnifiedMcpKeys).toHaveBeenCalled();
    });
    expect(screen.queryByTestId('aal2-modal-card')).toBeNull();
    expect(screen.queryByTestId('studio-error-banner')).toBeNull();
  });

  it('handles AAL2 cancellation silently on loadData retry', async () => {
    const fetchSpy = vi
      .spyOn(settingsApi, 'fetchUnifiedMcpKeys')
      .mockRejectedValueOnce(new clientModule.Aal2StepUpCancelledError())
      .mockResolvedValueOnce(mockKeys);

    render(
      <MemoryRouter initialEntries={['/settings/mcp?view=governance']}>
        <McpAccessStudio user={adminUser} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalled();
    });
    expect(screen.queryByTestId('aal2-modal-card')).toBeNull();
  });

  it('handles AAL2 cancellation on minting and retries without error banners', async () => {
    const mintSpy = vi
      .spyOn(settingsApi, 'mintUnifiedMcpKey')
      .mockRejectedValueOnce(new clientModule.Aal2StepUpCancelledError())
      .mockResolvedValueOnce({
        id: 'new-key-1',
        token: 'kb_mcp_sec_secret123',
        raw_key: 'kb_mcp_sec_secret123',
        label: 'Step-up Key',
        surface: 'agent',
        scope_tier: 'workspace',
        scopes: ['agent:read'],
        display_hint: '1234',
        key_prefix: 'kb_mcp_sec_',
        created_at: new Date().toISOString(),
        expires_at: null,
        last_used_at: null,
        revoked_at: null,
      } as unknown as settingsApi.McpApiKeyItem);

    render(
      <MemoryRouter initialEntries={['/settings/mcp']}>
        <McpAccessStudio user={adminUser} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('mint-key-button')).toBeDefined();
    });

    fireEvent.click(screen.getByTestId('mint-key-button'));
    await waitFor(() => {
      expect(screen.getByTestId('mint-modal-card')).toBeDefined();
    });

    // Fill label and change scope
    const labelInput = screen.getByTestId<HTMLInputElement>('mint-label-input');
    fireEvent.change(labelInput, { target: { value: 'Step-up Key' } });

    const scopeSelect = screen.getByTestId<HTMLSelectElement>('mint-key-scope-type-select');
    fireEvent.change(scopeSelect, { target: { value: 'personal_user:project' } });

    await waitFor(() => {
      expect(screen.getByTestId('mint-project-input')).toBeDefined();
    });
    const projInput = screen.getByTestId<HTMLInputElement>('mint-project-input');
    fireEvent.change(projInput, { target: { value: 'KANBA' } });

    // Submit -> hits cancellation
    const submitBtn = screen.getByRole('button', { name: 'Mint Key' });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(mintSpy).toHaveBeenCalledTimes(1);
    });
    expect(screen.queryByTestId('mint-error-banner')).toBeNull();

    // Re-submit -> succeeds
    fireEvent.click(submitBtn);
    await waitFor(() => {
      expect(mintSpy).toHaveBeenCalledTimes(2);
      expect(screen.getByTestId('mcp-snippet-modal')).toBeDefined();
    });
  });

  it('handles MFA cancellation on minting without error banners', async () => {
    vi.spyOn(settingsApi, 'mintUnifiedMcpKey').mockRejectedValue(new clientModule.Aal2StepUpCancelledError());

    render(
      <MemoryRouter initialEntries={['/settings/mcp']}>
        <McpAccessStudio user={adminUser} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('mint-key-button')).toBeDefined();
    });
    fireEvent.click(screen.getByTestId('mint-key-button'));
    await waitFor(() => {
      expect(screen.getByTestId('mint-modal-card')).toBeDefined();
    });
    const labelInput = screen.getByTestId<HTMLInputElement>('mint-label-input');
    fireEvent.change(labelInput, { target: { value: 'Cancel Key' } });
    fireEvent.click(screen.getByRole('button', { name: 'Mint Key' }));

    await waitFor(() => {
      expect(settingsApi.mintUnifiedMcpKey).toHaveBeenCalled();
    });
    expect(screen.queryByTestId('mint-error-banner')).toBeNull();
  });

  it('handles mint error reporting on generic failure', async () => {
    vi.spyOn(settingsApi, 'mintUnifiedMcpKey').mockRejectedValueOnce(
      new Error('Quota limit reached'),
    );

    render(
      <MemoryRouter initialEntries={['/settings/mcp']}>
        <McpAccessStudio user={adminUser} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('mint-key-button')).toBeDefined();
    });

    fireEvent.click(screen.getByTestId('mint-key-button'));
    await waitFor(() => {
      expect(screen.getByTestId('mint-modal-card')).toBeDefined();
    });

    const labelInput = screen.getByTestId<HTMLInputElement>('mint-label-input');
    fireEvent.change(labelInput, { target: { value: 'Quota Key' } });

    const submitBtn = screen.getByRole('button', { name: 'Mint Key' });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(screen.getByText('Quota limit reached')).toBeDefined();
    });
  });

  it('handles AAL2 cancellation on revoking keys without error banners', async () => {
    const revokeSpy = vi
      .spyOn(settingsApi, 'revokeUnifiedMcpKey')
      .mockRejectedValueOnce(new clientModule.Aal2StepUpCancelledError())
      .mockResolvedValueOnce(undefined);

    render(
      <MemoryRouter initialEntries={['/settings/mcp?view=governance']}>
        <McpAccessStudio user={adminUser} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('key-row-key-project-kanba')).toBeDefined();
    });

    // Click revoke button for key-project-kanba
    const revokeBtn = screen.getByTestId('revoke-btn-key-project-kanba');
    fireEvent.click(revokeBtn);

    await waitFor(() => {
      expect(screen.getByTestId('confirm-revoke-btn')).toBeDefined();
    });

    // Confirm revocation inline -> cancelled
    fireEvent.click(screen.getByTestId('confirm-revoke-btn'));

    await waitFor(() => {
      expect(revokeSpy).toHaveBeenCalledTimes(1);
    });
    expect(screen.queryByTestId('studio-error-banner')).toBeNull();

    // Second try succeeds
    fireEvent.click(screen.getByTestId('revoke-btn-key-project-kanba'));
    await waitFor(() => {
      expect(screen.getByTestId('confirm-revoke-btn')).toBeDefined();
    });
    fireEvent.click(screen.getByTestId('confirm-revoke-btn'));
    await waitFor(() => {
      expect(revokeSpy).toHaveBeenCalledTimes(2);
    });
  });

  it('handles scope filter changes and clears scope on All pill', async () => {
    render(
      <MemoryRouter initialEntries={['/settings/mcp?scope=workspace']}>
        <McpAccessStudio user={adminUser} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('scope-pill-workspace')).toBeDefined();
    });

    // Click All pill to delete scope
    fireEvent.click(screen.getByTestId('scope-pill-all'));
    await waitFor(() => {
      expect(screen.getByTestId('scope-pill-all').className).toContain(
        'kb-mcp-filter-pill-active',
      );
    });

    // Open mint modal from workspace scope to verify initialTier workspace
    fireEvent.click(screen.getByTestId('scope-pill-workspace'));
    fireEvent.click(screen.getByTestId('mint-key-button'));
    await waitFor(() => {
      const scopeSelect = screen.getByTestId<HTMLSelectElement>('mint-key-scope-type-select');
      expect(scopeSelect.value).toBe('personal_user:workspace');
    });
  });

  it('handles global tier personal key revocation and connected app revocation', async () => {
    const revokeUnifiedSpy = vi
      .spyOn(settingsApi, 'revokeUnifiedMcpKey')
      .mockResolvedValue(undefined);

    const mockApps: settingsApi.OAuthConnectedApp[] = [
      {
        id: 'grant-123',
        client_id: 'client-ci-runner',
        client_name: 'External CI Runner',
        surface: 'agent',
        scopes: ['agent:read'],
        allowed_projects: null,
        created_at: new Date().toISOString(),
        revoked_at: null,
      },
    ];
    vi.spyOn(settingsApi, 'fetchConnectedApps').mockResolvedValue(mockApps);

    render(
      <MemoryRouter initialEntries={['/admin/mcp']}>
        <McpAccessStudio user={adminUser} tier="global" />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('key-row-key-server')).toBeDefined();
    });

    // Revoke key-server
    const revokeBtn = screen.getByTestId('revoke-btn-key-server');
    fireEvent.click(revokeBtn);
    await waitFor(() => {
      expect(screen.getByTestId('confirm-revoke-btn')).toBeDefined();
    });
    fireEvent.click(screen.getByTestId('confirm-revoke-btn'));
    await waitFor(() => {
      expect(revokeUnifiedSpy).toHaveBeenCalledWith('key-server');
    });
  });

  it('handles connected app revocation in personal view', async () => {
    const mockApps: settingsApi.OAuthConnectedApp[] = [
      {
        id: 'grant-123',
        client_id: 'client-ci-runner',
        client_name: 'External CI Runner',
        surface: 'agent',
        scopes: ['agent:read'],
        allowed_projects: null,
        created_at: new Date().toISOString(),
        revoked_at: null,
      },
    ];
    vi.spyOn(settingsApi, 'fetchConnectedApps').mockResolvedValue(mockApps);
    const revokeAppSpy = vi
      .spyOn(settingsApi, 'revokeConnectedApp')
      .mockResolvedValue(undefined);

    render(
      <MemoryRouter initialEntries={['/settings/mcp']}>
        <McpAccessStudio user={adminUser} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('app-row-grant-123')).toBeDefined();
    });

    // Revoke connected app
    const disconnectBtn = screen.getByTestId('disconnect-btn-grant-123');
    fireEvent.click(disconnectBtn);
    await waitFor(() => {
      expect(screen.getByTestId('confirm-disconnect-btn')).toBeDefined();
    });
    fireEvent.click(screen.getByTestId('confirm-disconnect-btn'));
    await waitFor(() => {
      expect(revokeAppSpy).toHaveBeenCalledWith('grant-123');
    });
  });

  it('covers branch edges: custom project option, fallback project in mint, stale AAL2, and empty allowed_projects', async () => {
    const keysWithEdgeCases: settingsApi.McpApiKeyItem[] = [
      {
        id: 'key-edge-proj',
        label: 'Edge Project Key',
        display_hint: '9999',
        surface: 'agent',
        scope_tier: 'project',
        scopes: ['agent:read'],
        allowed_projects: null,
        created_at: new Date().toISOString(),
        expires_at: null,
        last_used_at: null,
        revoked_at: null,
      },
    ];

    const staleError = new clientModule.Aal2StepUpCancelledError();

    vi.spyOn(settingsApi, 'fetchUnifiedMcpKeys')
      .mockResolvedValueOnce(keysWithEdgeCases);

    const mintSpy = vi
      .spyOn(settingsApi, 'mintUnifiedMcpKey')
      .mockRejectedValueOnce(staleError)
      .mockResolvedValueOnce({
        id: 'new-key-custom',
        token: 'kb_mcp_sec_custom',
        raw_key: 'kb_mcp_sec_custom',
        label: 'Custom Key',
        surface: 'agent',
        scope_tier: 'project',
        scopes: ['agent:read'],
        display_hint: '8888',
        key_prefix: 'kb_mcp_sec_',
        created_at: new Date().toISOString(),
        expires_at: null,
        last_used_at: null,
        revoked_at: null,
      } as unknown as settingsApi.McpApiKeyItem);

    const revokeSpy = vi
      .spyOn(settingsApi, 'revokeUnifiedMcpKey')
      .mockRejectedValueOnce(staleError)
      .mockResolvedValueOnce(undefined);

    render(
      <MemoryRouter initialEntries={['/settings/mcp?view=governance&scope=project&project=CUSTOM']}>
        <McpAccessStudio user={adminUser} allowUnlimitedKeys={false} />
      </MemoryRouter>,
    );

    // 1. Project select should include custom option 'CUSTOM' and key-edge-proj is visible
    await waitFor(() => {
      expect(screen.getByTestId('key-row-key-edge-proj')).toBeDefined();
      const projSelect = screen.getByTestId<HTMLSelectElement>('scope-project-select');
      expect(projSelect.value).toBe('CUSTOM');
    });

    // 2. Open mint modal in project scope, test project input onChange and minting
    fireEvent.click(screen.getByTestId('mint-key-button'));
    await waitFor(() => {
      expect(screen.getByTestId('mint-project-input')).toBeDefined();
    });
    const projInput = screen.getByTestId<HTMLInputElement>('mint-project-input');
    fireEvent.change(projInput, { target: { value: 'CUSTOM_PRJ' } });
    const labelInput = screen.getByTestId<HTMLInputElement>('mint-label-input');
    fireEvent.change(labelInput, { target: { value: 'Custom Key' } });

    // Submit minting -> hits cancellation
    fireEvent.click(screen.getByRole('button', { name: 'Mint Key' }));
    await waitFor(() => {
      expect(mintSpy).toHaveBeenCalledTimes(1);
    });
    expect(screen.queryByTestId('mint-error-banner')).toBeNull();

    // Re-submit succeeds
    fireEvent.click(screen.getByRole('button', { name: 'Mint Key' }));
    await waitFor(() => {
      expect(mintSpy).toHaveBeenCalledTimes(2);
    });

    // 3. Revoke key-edge-proj -> hits cancellation
    fireEvent.click(screen.getByTestId('revoke-btn-key-edge-proj'));
    await waitFor(() => {
      expect(screen.getByTestId('confirm-revoke-btn')).toBeDefined();
    });
    fireEvent.click(screen.getByTestId('confirm-revoke-btn'));
    await waitFor(() => {
      expect(revokeSpy).toHaveBeenCalledTimes(1);
    });
    expect(screen.queryByTestId('studio-error-banner')).toBeNull();

    // Re-revoke succeeds
    fireEvent.click(screen.getByTestId('revoke-btn-key-edge-proj'));
    fireEvent.click(screen.getByTestId('confirm-revoke-btn'));
    await waitFor(() => {
      expect(revokeSpy).toHaveBeenCalledTimes(2);
    });
  });

  it('redirects old routes preserving scope and project search params', () => {
    function RouteInspector(): React.JSX.Element {
      const loc = useLocation();
      return <div data-testid="resolved-location">{loc.pathname}{loc.search}</div>;
    }

    // 1. Project redirect: /projects/:projectKey/settings/mcp -> /projects/:projectKey/settings?tab=mcp (KAN-601)
    const { unmount: u1 } = render(
      <MemoryRouter initialEntries={['/projects/PRJ1/settings/mcp?extra=1']}>
        <Routes>
          <Route path="/projects/:projectKey/settings/mcp" element={<ProjectMcpRedirect />} />
          <Route path="/projects/:projectKey/settings" element={<RouteInspector />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByTestId('resolved-location').textContent).toBe(
      '/projects/PRJ1/settings?extra=1&tab=mcp',
    );
    u1();

    // 2. Workspace redirect: /workspaces/settings/mcp
    const { unmount: u2 } = render(
      <MemoryRouter initialEntries={['/workspaces/settings/mcp?foo=bar']}>
        <Routes>
          <Route path="/workspaces/settings/mcp" element={<WorkspaceMcpRedirect />} />
          <Route path="/settings/mcp" element={<RouteInspector />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByTestId('resolved-location').textContent).toBe(
      '/settings/mcp?foo=bar&scope=workspace',
    );
    u2();

    // 3. Admin redirect: /admin/mcp-keys -> /admin/mcp
    render(
      <MemoryRouter initialEntries={['/admin/mcp-keys?scope=server']}>
        <Routes>
          <Route path="/admin/mcp-keys" element={<AdminMcpRedirect />} />
          <Route path="/admin/mcp" element={<RouteInspector />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByTestId('resolved-location').textContent).toBe(
      '/admin/mcp?scope=server',
    );
  });
});

describe('WorkloadFederationSection (KAN-74)', () => {
  const samplePolicy: WorkloadIdentityPolicyItem = {
    id: 'pol-1',
    workspace_id: 'ws-1',
    name: 'GitHub Actions Main CI',
    description: 'Production build runner',
    issuer: 'https://token.actions.githubusercontent.com',
    client_id: 'https://kanban.example.com',
    subject_pattern: 'repo:my-org/my-repo:ref:refs/heads/main',
    required_claims_json: {},
    surface: 'agent',
    scopes: ['agent:read', 'agent:write'],
    allowed_project_ids: [],
    capability_mask: 255,
    allowed_cidrs: ['10.0.0.0/8'],
    max_ttl_seconds: 3600,
    is_enabled: true,
    created_by_id: 'usr-1',
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  };

  it('renders nothing when isAdmin is false', () => {
    const { container } = render(<WorkloadFederationSection isAdmin={false} />);
    expect(container.firstChild).toBeNull();
  });

  it('renders policies table when isAdmin is true and policies exist', async () => {
    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (_method, path) => {
      await Promise.resolve();
      if ((path as string) === '/api/v1/admin/workload-identities') {
        return [samplePolicy];
      }
      return undefined;
    });

    render(<WorkloadFederationSection isAdmin={true} />);

    await waitFor(() => {
      expect(screen.getByTestId('workload-federation-section')).toBeDefined();
      expect(screen.getByText('GitHub Actions Main CI')).toBeDefined();
      expect(screen.getByText('https://token.actions.githubusercontent.com')).toBeDefined();
      expect(screen.getByTestId('policy-status-pol-1').textContent).toBe('Active');
    });
  });

  it('renders empty state when no policies exist', async () => {
    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (_method, path) => {
      await Promise.resolve();
      if ((path as string) === '/api/v1/admin/workload-identities') {
        return [];
      }
      return undefined;
    });

    render(<WorkloadFederationSection isAdmin={true} />);

    await waitFor(() => {
      expect(screen.getByTestId('workload-empty-state')).toBeDefined();
    });
  });

  it('opens create modal, creates a policy, and closes modal', async () => {
    const apiSpy = vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (method, path) => {
      await Promise.resolve();
      if (method === 'GET' && (path as string) === '/api/v1/admin/workload-identities') {
        return [];
      }
      if (method === 'POST' && (path as string) === '/api/v1/admin/workload-identities') {
        return { ...samplePolicy, id: 'pol-new', name: 'New CI Runner' };
      }
      return undefined;
    });

    render(<WorkloadFederationSection isAdmin={true} />);

    await waitFor(() => {
      expect(screen.getByTestId('add-workload-policy-btn')).toBeDefined();
    });

    fireEvent.click(screen.getByTestId('add-workload-policy-btn'));
    expect(screen.getByTestId('workload-policy-modal')).toBeDefined();

    fireEvent.change(screen.getByTestId('policy-name-input'), { target: { value: 'New CI Runner' } });
    fireEvent.change(screen.getByTestId('policy-issuer-input'), {
      target: { value: 'https://token.actions.githubusercontent.com' },
    });
    fireEvent.change(screen.getByTestId('policy-client-id-input'), {
      target: { value: 'https://kanban.example.com' },
    });
    fireEvent.change(screen.getByTestId('policy-subject-pattern-input'), {
      target: { value: 'repo:org/repo:*' },
    });

    fireEvent.click(screen.getByTestId('policy-submit-btn'));

    await waitFor(() => {
      const calls = apiSpy.mock.calls;
      const postCall = calls.find(
        (c) => c[0] === 'POST' && (c[1] as string) === '/api/v1/admin/workload-identities',
      );
      expect(postCall).toBeDefined();
      const opts = postCall?.[2] as { body?: { name?: string; issuer?: string } } | undefined;
      expect(opts?.body?.name).toBe('New CI Runner');
      expect(opts?.body?.issuer).toBe('https://token.actions.githubusercontent.com');
    });
  });

  it('handles toggle and delete actions', async () => {
    const apiSpy = vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (method, path) => {
      await Promise.resolve();
      if (method === 'GET' && (path as string) === '/api/v1/admin/workload-identities') {
        return [samplePolicy];
      }
      if (method === 'PATCH' && (path as string) === '/api/v1/admin/workload-identities/pol-1') {
        return { ...samplePolicy, is_enabled: false };
      }
      if (method === 'DELETE' && (path as string) === '/api/v1/admin/workload-identities/pol-1') {
        return undefined;
      }
      return undefined;
    });

    render(<WorkloadFederationSection isAdmin={true} />);

    await waitFor(() => {
      expect(screen.getByTestId('toggle-policy-btn-pol-1')).toBeDefined();
    });

    fireEvent.click(screen.getByTestId('toggle-policy-btn-pol-1'));
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(
        'PATCH',
        '/api/v1/admin/workload-identities/pol-1',
        { body: { is_enabled: false } },
      );
    });

    fireEvent.click(screen.getByTestId('delete-policy-btn-pol-1'));
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(
        'DELETE',
        '/api/v1/admin/workload-identities/pol-1',
      );
    });
  });

  it('handles AAL2 cancellation when fetching workload identities without error banners', async () => {
    let callCount = 0;
    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (_method, path) => {
      await Promise.resolve();
      if ((path as string) === '/api/v1/admin/workload-identities') {
        callCount++;
        if (callCount === 1) {
          throw new clientModule.Aal2StepUpCancelledError();
        }
        return [samplePolicy];
      }
      return undefined;
    });

    render(<WorkloadFederationSection isAdmin={true} />);

    await waitFor(() => {
      expect(callCount).toBeGreaterThanOrEqual(1);
    });
    expect(screen.queryByTestId('workload-error-banner')).toBeNull();
  });

  it('covers policy editing, disabled/empty-CIDR rendering, modal cancel/close, error banners, and AAL2 cancellation across mutations', async () => {
    const disabledPolicy: WorkloadIdentityPolicyItem = {
      ...samplePolicy,
      id: 'pol-disabled',
      name: 'Disabled Runner',
      description: null,
      allowed_cidrs: [],
      is_enabled: false,
    };

    let mode: 'normal' | 'aal2' | 'err' | 'str_err' = 'normal';
    const apiSpy = vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (method, path) => {
      await Promise.resolve();
      if (mode === 'aal2' && method !== 'GET') {
        mode = 'normal';
        throw new clientModule.Aal2StepUpCancelledError();
      }
      if (mode === 'err' && method !== 'GET') {
        throw new Error('Mutation failed');
      }
      if (mode === 'str_err' && method !== 'GET') {
        // eslint-disable-next-line @typescript-eslint/only-throw-error
        throw 'Non-Error rejection';
      }
      if (method === 'GET' && (path as string) === '/api/v1/admin/workload-identities') {
        return [samplePolicy, disabledPolicy];
      }
      return { ...samplePolicy };
    });

    render(<WorkloadFederationSection isAdmin={true} />);

    await waitFor(() => {
      expect(screen.getByTestId('policy-status-pol-disabled').textContent).toBe('Disabled');
      expect(screen.getByText('Any')).toBeDefined();
    });

    // Open create modal, test field changes and cancel button
    fireEvent.click(screen.getByTestId('add-workload-policy-btn'));
    fireEvent.change(screen.getByTestId('policy-description-input'), { target: { value: 'Desc' } });
    fireEvent.change(screen.getByTestId('policy-surface-select'), { target: { value: 'docs' } });
    fireEvent.change(screen.getByTestId('policy-cap-mask-input'), { target: { value: '' } });
    fireEvent.change(screen.getByTestId('policy-cidrs-input'), { target: { value: '10.0.0.0/8, 192.168.1.0/24' } });
    fireEvent.change(screen.getByTestId('policy-ttl-input'), { target: { value: '' } });
    fireEvent.click(screen.getByTestId('policy-cancel-btn'));
    expect(screen.queryByTestId('workload-policy-modal')).toBeNull();

    // Open edit modal on disabledPolicy (description is null -> '')
    fireEvent.click(screen.getByTestId('edit-policy-btn-pol-disabled'));
    expect(screen.getByText('Edit Workload Policy')).toBeDefined();
    fireEvent.change(screen.getByTestId('policy-description-input'), { target: { value: 'Updated desc' } });

    // Submit with AAL2 cancellation
    mode = 'aal2';
    fireEvent.click(screen.getByTestId('policy-submit-btn'));
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalled();
    });
    expect(screen.queryByTestId('workload-error-banner')).toBeNull();

    // Submit error & non-Error branches
    fireEvent.click(screen.getByTestId('edit-policy-btn-pol-1'));
    mode = 'err';
    fireEvent.click(screen.getByTestId('policy-submit-btn'));
    await waitFor(() => {
      expect(screen.getByTestId('workload-error-banner').textContent).toContain('Mutation failed');
    });
    mode = 'str_err';
    fireEvent.click(screen.getByTestId('policy-submit-btn'));
    await waitFor(() => {
      expect(screen.getByTestId('workload-error-banner').textContent).toContain('Failed to save workload policy');
    });
    // Close modal via 'x' button
    fireEvent.click(within(screen.getByTestId('workload-policy-modal')).getByText('x'));

    // Toggle with AAL2, Error, and non-Error
    mode = 'aal2';
    fireEvent.click(screen.getByTestId('toggle-policy-btn-pol-disabled'));
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalled();
    });
    expect(screen.queryByTestId('workload-error-banner')).toBeNull();

    mode = 'err';
    fireEvent.click(screen.getByTestId('toggle-policy-btn-pol-disabled'));
    await waitFor(() => {
      expect(screen.getByTestId('workload-error-banner').textContent).toContain('Mutation failed');
    });
    mode = 'str_err';
    fireEvent.click(screen.getByTestId('toggle-policy-btn-pol-disabled'));
    await waitFor(() => {
      expect(screen.getByTestId('workload-error-banner').textContent).toContain('Failed to toggle policy');
    });

    // Delete with AAL2, Error, and non-Error
    mode = 'aal2';
    fireEvent.click(screen.getByTestId('delete-policy-btn-pol-disabled'));
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalled();
    });
    expect(screen.queryByTestId('workload-error-banner')).toBeNull();

    mode = 'err';
    fireEvent.click(screen.getByTestId('delete-policy-btn-pol-disabled'));
    await waitFor(() => {
      expect(screen.getByTestId('workload-error-banner').textContent).toContain('Mutation failed');
    });
    mode = 'str_err';
    fireEvent.click(screen.getByTestId('delete-policy-btn-pol-disabled'));
    await waitFor(() => {
      expect(screen.getByTestId('workload-error-banner').textContent).toContain('Failed to delete policy');
    });
  });

  it('displays error banner when initial fetchPolicies fails', async () => {
    vi.spyOn(clientModule, 'apiFetch').mockRejectedValueOnce(new Error('Load error'));
    const { unmount } = render(<WorkloadFederationSection isAdmin={true} />);
    await waitFor(() => {
      expect(screen.getByTestId('workload-error-banner').textContent).toContain('Load error');
    });
    unmount();

    vi.spyOn(clientModule, 'apiFetch').mockRejectedValueOnce('String load error');
    render(<WorkloadFederationSection isAdmin={true} />);
    await waitFor(() => {
      expect(screen.getByTestId('workload-error-banner').textContent).toContain('Failed to load workload policies');
    });
  });

  it('pre-populates policy fields with 1-click Workload OIDC preset buttons (KAN-417)', async () => {
    vi.spyOn(clientModule, 'apiFetch').mockResolvedValue([]);
    render(<WorkloadFederationSection isAdmin={true} />);

    await waitFor(() => {
      expect(screen.getByTestId('add-workload-policy-btn')).toBeDefined();
    });

    fireEvent.click(screen.getByTestId('add-workload-policy-btn'));

    expect(screen.getByTestId('workload-presets-bar')).toBeDefined();

    // Click GitHub Actions preset
    fireEvent.click(screen.getByTestId('preset-github-actions'));
    expect(screen.getByTestId<HTMLInputElement>('policy-name-input').value).toBe('GitHub Actions CI');
    expect(screen.getByTestId<HTMLInputElement>('policy-issuer-input').value).toBe('https://token.actions.githubusercontent.com');
    expect(screen.getByTestId<HTMLInputElement>('policy-subject-pattern-input').value).toBe('repo:org/repo:ref:refs/heads/*');

    // Clear name and click GitLab CI preset
    fireEvent.change(screen.getByTestId('policy-name-input'), { target: { value: '' } });
    fireEvent.click(screen.getByTestId('preset-gitlab-ci'));
    expect(screen.getByTestId<HTMLInputElement>('policy-name-input').value).toBe('GitLab CI');
    expect(screen.getByTestId<HTMLInputElement>('policy-issuer-input').value).toBe('https://gitlab.com');
    expect(screen.getByTestId<HTMLInputElement>('policy-subject-pattern-input').value).toBe('project_path:group/project:ref:*:ref_type:branch');

    // Clear name and click Kubernetes preset
    fireEvent.change(screen.getByTestId('policy-name-input'), { target: { value: '' } });
    fireEvent.click(screen.getByTestId('preset-kubernetes'));
    expect(screen.getByTestId<HTMLInputElement>('policy-name-input').value).toBe('Kubernetes Workload');
    expect(screen.getByTestId<HTMLInputElement>('policy-issuer-input').value).toBe('https://kubernetes.default.svc.cluster.local');
    expect(screen.getByTestId<HTMLInputElement>('policy-subject-pattern-input').value).toBe('system:serviceaccount:default:*');

    // Click preset when name is already set
    fireEvent.click(screen.getByTestId('preset-github-actions'));
    expect(screen.getByTestId<HTMLInputElement>('policy-name-input').value).toBe('Kubernetes Workload');
    fireEvent.click(screen.getByTestId('preset-gitlab-ci'));
    expect(screen.getByTestId<HTMLInputElement>('policy-name-input').value).toBe('Kubernetes Workload');
    fireEvent.click(screen.getByTestId('preset-kubernetes'));
    expect(screen.getByTestId<HTMLInputElement>('policy-name-input').value).toBe('Kubernetes Workload');
  });

  it('covers fallback defaults when submitting policy with empty capMask, ttl, and desc (KAN-417)', async () => {
    let sentBody: Record<string, unknown> | null = null;
    vi.spyOn(clientModule, 'apiFetch').mockImplementation((_method, _url, opts) => {
      if (opts?.body) {
        sentBody = opts.body as Record<string, unknown>;
      }
      return Promise.resolve([]);
    });

    render(<WorkloadFederationSection isAdmin={true} />);
    await waitFor(() => {
      expect(screen.getByTestId('add-workload-policy-btn')).toBeDefined();
    });

    // 1. Create with empty capMask, ttl, and desc
    fireEvent.click(screen.getByTestId('add-workload-policy-btn'));
    fireEvent.click(screen.getByTestId('preset-github-actions'));
    fireEvent.change(screen.getByTestId('policy-description-input'), { target: { value: '' } });
    fireEvent.change(screen.getByTestId('policy-cap-mask-input'), { target: { value: '' } });
    fireEvent.change(screen.getByTestId('policy-ttl-input'), { target: { value: '' } });
    fireEvent.click(screen.getByTestId('policy-submit-btn'));

    await waitFor(() => {
      expect(sentBody).not.toBeNull();
      expect(sentBody?.capability_mask).toBe(255);
      expect(sentBody?.max_ttl_seconds).toBe(3600);
      expect(sentBody?.description).toBeUndefined();
    });

    // 2. Edit with empty capMask, ttl, and desc
    const mockPolicy: WorkloadIdentityPolicyItem = {
      id: 'pol-custom-1',
      workspace_id: 'ws-1',
      name: 'Custom',
      description: 'Existing Desc',
      issuer: 'https://custom.issuer',
      client_id: 'client-1',
      subject_pattern: 'sub:*',
      required_claims_json: {},
      surface: 'agent',
      scopes: ['agent:read'],
      allowed_project_ids: [],
      capability_mask: 7,
      allowed_cidrs: ['10.0.0.0/8'],
      max_ttl_seconds: 1800,
      is_enabled: true,
      created_by_id: 'usr-1',
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    };

    vi.spyOn(clientModule, 'apiFetch').mockImplementation((method, _url, opts) => {
      if (method === 'PATCH' && opts?.body) {
        sentBody = opts.body as Record<string, unknown>;
        return Promise.resolve(mockPolicy);
      }
      return Promise.resolve([mockPolicy]);
    });

    const { unmount } = render(<WorkloadFederationSection isAdmin={true} />);
    await waitFor(() => {
      expect(screen.getByTestId('edit-policy-btn-pol-custom-1')).toBeDefined();
    });

    fireEvent.click(screen.getByTestId('edit-policy-btn-pol-custom-1'));
    fireEvent.change(screen.getByTestId('policy-description-input'), { target: { value: '' } });
    fireEvent.change(screen.getByTestId('policy-cap-mask-input'), { target: { value: '' } });
    fireEvent.change(screen.getByTestId('policy-ttl-input'), { target: { value: '' } });
    fireEvent.click(screen.getByTestId('policy-submit-btn'));

    await waitFor(() => {
      expect(sentBody?.capability_mask).toBe(255);
      expect(sentBody?.max_ttl_seconds).toBe(3600);
      expect(sentBody?.description).toBeUndefined();
    });

    // 3. Submit with explicit capability_mask = 0 (prevents escalation to 255)
    fireEvent.click(screen.getByTestId('edit-policy-btn-pol-custom-1'));
    fireEvent.change(screen.getByTestId('policy-cap-mask-input'), { target: { value: '0' } });
    fireEvent.click(screen.getByTestId('policy-submit-btn'));

    await waitFor(() => {
      expect(sentBody?.capability_mask).toBe(0);
    });
    unmount();
  });

  it('renders StudioDocLink and header FieldHelpHint in Light and Dark themes without breaking Add Workload Policy (KAN-515)', async () => {
    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (_method, path) => {
      await Promise.resolve();
      if ((path as string) === '/api/v1/admin/workload-identities') {
        return [];
      }
      return undefined;
    });

    const { container, unmount } = render(<WorkloadFederationSection isAdmin={true} />);

    await waitFor(() => {
      expect(screen.getByTestId('workload-federation-section')).toBeDefined();
    });

    // 1. Verify StudioDocLink rendering, href, title, and label
    const docLink = screen.getByTestId('workload-federation-doc-link');
    expect(docLink).toBeDefined();
    expect(docLink.getAttribute('href')).toBe('/docs/zero-trust-service-auth-and-workload-oidc#headless-workload-identity-federation-rfc-8693');
    expect(docLink.getAttribute('aria-label')).toBe('Workload Identity Federation Documentation');
    expect(docLink.textContent).toContain('Documentation ->');

    // 2. Verify header FieldHelpHint trigger, ARIA semantics, popover contents, and Escape dismissal
    const helpBtn = screen.getByTestId('workload-federation-header-help');
    expect(helpBtn).toBeDefined();
    expect(helpBtn.getAttribute('aria-label')).toBe('Help for Workload Identity Federation');
    expect(helpBtn.getAttribute('aria-haspopup')).toBeNull();
    expect(helpBtn.getAttribute('tabindex')).toBe('-1');
    expect(helpBtn.getAttribute('aria-expanded')).toBe('false');

    act(() => {
      fireEvent.click(helpBtn);
    });
    expect(helpBtn.getAttribute('aria-expanded')).toBe('true');

    const helpPopover = screen.getByTestId('workload-federation-header-help-popover');
    expect(helpPopover).toBeDefined();
    expect(helpPopover.getAttribute('role')).toBe('region');
    expect(helpPopover.textContent).toContain('Workload Identity Federation');
    expect(helpPopover.textContent).toContain('keyless OIDC JWT token exchange (RFC 8693)');
    expect(helpPopover.textContent).toContain('Kubernetes workloads');
    const helpDocLink = screen.getByTestId('workload-federation-header-help-doc-link');
    expect(helpDocLink.getAttribute('href')).toBe('/docs/zero-trust-service-auth-and-workload-oidc#headless-workload-identity-federation-rfc-8693');

    // Dismiss popover via Escape key on trigger
    act(() => {
      fireEvent.keyDown(helpBtn, { key: 'Escape' });
    });
    expect(helpBtn.getAttribute('aria-expanded')).toBe('false');
    expect(screen.queryByTestId('workload-federation-header-help-popover')).toBeNull();

    // 3. Verify + Add Workload Policy button renders alongside docLink and opens create modal cleanly
    const addBtn = screen.getByTestId('add-workload-policy-btn');
    expect(addBtn).toBeDefined();
    expect(addBtn.textContent).toContain('+ Add Workload Policy');
    fireEvent.click(addBtn);

    expect(screen.getByTestId('workload-policy-modal')).toBeDefined();
    fireEvent.click(screen.getByTestId('policy-cancel-btn'));
    expect(screen.queryByTestId('workload-policy-modal')).toBeNull();

    // 4. Verify Theme switching (Light & Dark) retains valid structure
    document.documentElement.setAttribute('data-theme', 'light');
    expect(container.querySelector('[data-testid="workload-federation-doc-link"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="workload-federation-header-help"]')).not.toBeNull();

    document.documentElement.setAttribute('data-theme', 'dark');
    expect(container.querySelector('[data-testid="workload-federation-doc-link"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="workload-federation-header-help"]')).not.toBeNull();
    document.documentElement.removeAttribute('data-theme');

    unmount();
  });

  it('renders FieldHelpHint on Issuer URL, Client ID / Audience, and Subject Pattern fields with full accessibility and theme support (KAN-516)', async () => {
    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (_method, path) => {
      await Promise.resolve();
      if ((path as string) === '/api/v1/admin/workload-identities') {
        return [];
      }
      return undefined;
    });

    const { container, unmount } = render(<WorkloadFederationSection isAdmin={true} />);

    await waitFor(() => {
      expect(screen.getByTestId('workload-federation-section')).toBeDefined();
    });

    // Open create policy modal
    fireEvent.click(screen.getByTestId('add-workload-policy-btn'));
    expect(screen.getByTestId('workload-policy-modal')).toBeDefined();

    // Verify 1-Click presets bar has zero inline styles
    const presetsBar = screen.getByTestId('workload-presets-bar');
    expect(presetsBar.style.length).toBe(0);

    // Locate the 3 FieldHelpHint trigger buttons
    const issuerHelp = screen.getByTestId('policy-issuer-help');
    const clientIdHelp = screen.getByTestId('policy-client-id-help');
    const subjectHelp = screen.getByTestId('policy-subject-pattern-help');

    // Zero inline styles on triggers
    expect(issuerHelp.style.length).toBe(0);
    expect(clientIdHelp.style.length).toBe(0);
    expect(subjectHelp.style.length).toBe(0);

    // Initial ARIA semantics
    expect(issuerHelp.getAttribute('aria-label')).toBe('Help for Issuer URL');
    expect(issuerHelp.getAttribute('aria-haspopup')).toBeNull();
    expect(issuerHelp.getAttribute('tabindex')).toBe('-1');
    expect(issuerHelp.getAttribute('aria-expanded')).toBe('false');

    expect(clientIdHelp.getAttribute('aria-label')).toBe('Help for Client ID / Audience');
    expect(clientIdHelp.getAttribute('aria-haspopup')).toBeNull();
    expect(clientIdHelp.getAttribute('tabindex')).toBe('-1');
    expect(clientIdHelp.getAttribute('aria-expanded')).toBe('false');

    expect(subjectHelp.getAttribute('aria-label')).toBe('Help for Subject Pattern');
    expect(subjectHelp.getAttribute('aria-haspopup')).toBeNull();
    expect(subjectHelp.getAttribute('tabindex')).toBe('-1');
    expect(subjectHelp.getAttribute('aria-expanded')).toBe('false');

    // 1. Click Issuer URL Help trigger -> opens popover
    act(() => {
      fireEvent.click(issuerHelp);
    });
    expect(issuerHelp.getAttribute('aria-expanded')).toBe('true');
    const issuerPopover = screen.getByTestId('policy-issuer-help-popover');
    expect(issuerPopover).toBeDefined();
    expect(issuerPopover.getAttribute('role')).toBe('region');
    expect(issuerPopover.textContent).toContain('Issuer URL');
    expect(issuerPopover.textContent).toContain('OpenID Connect issuer URL');
    expect(issuerPopover.textContent).toContain('RFC 8693');
    expect(issuerPopover.textContent).toContain('https://token.actions.githubusercontent.com');
    const issuerDocLink = screen.getByTestId('policy-issuer-help-doc-link');
    expect(issuerDocLink.getAttribute('href')).toBe('/docs/studio-configuration-reference#workload-identity-federation-settings');

    // Dismiss Issuer URL popover via Escape
    act(() => {
      fireEvent.keyDown(issuerHelp, { key: 'Escape' });
    });
    expect(issuerHelp.getAttribute('aria-expanded')).toBe('false');
    expect(screen.queryByTestId('policy-issuer-help-popover')).toBeNull();

    // 2. Click Client ID / Audience Help trigger -> opens popover
    act(() => {
      fireEvent.click(clientIdHelp);
    });
    expect(clientIdHelp.getAttribute('aria-expanded')).toBe('true');
    const clientIdPopover = screen.getByTestId('policy-client-id-help-popover');
    expect(clientIdPopover).toBeDefined();
    expect(clientIdPopover.getAttribute('role')).toBe('region');
    expect(clientIdPopover.textContent).toContain('Client ID / Audience');
    expect(clientIdPopover.textContent).toContain('Expected audience claim matching the aud field');
    expect(clientIdPopover.textContent).toContain('RFC 8693');
    expect(clientIdPopover.textContent).toContain('https://kanban.example.com');
    const clientIdDocLink = screen.getByTestId('policy-client-id-help-doc-link');
    expect(clientIdDocLink.getAttribute('href')).toBe('/docs/studio-configuration-reference#workload-identity-federation-settings');

    // Dismiss Client ID popover via Escape
    act(() => {
      fireEvent.keyDown(clientIdHelp, { key: 'Escape' });
    });
    expect(clientIdHelp.getAttribute('aria-expanded')).toBe('false');
    expect(screen.queryByTestId('policy-client-id-help-popover')).toBeNull();

    // 3. Click Subject Pattern Help trigger -> opens popover
    act(() => {
      fireEvent.click(subjectHelp);
    });
    expect(subjectHelp.getAttribute('aria-expanded')).toBe('true');
    const subjectPopover = screen.getByTestId('policy-subject-pattern-help-popover');
    expect(subjectPopover).toBeDefined();
    expect(subjectPopover.getAttribute('role')).toBe('region');
    expect(subjectPopover.textContent).toContain('Subject Pattern');
    expect(subjectPopover.textContent).toContain('Glob or regex pattern matched against incoming OIDC JWT sub claims');
    expect(subjectPopover.textContent).toContain('RFC 8693');
    expect(subjectPopover.textContent).toContain('repo:org/repo:ref:refs/heads/*');
    const subjectDocLink = screen.getByTestId('policy-subject-pattern-help-doc-link');
    expect(subjectDocLink.getAttribute('href')).toBe('/docs/studio-configuration-reference#workload-identity-federation-settings');

    // Dismiss Subject Pattern popover via Escape
    act(() => {
      fireEvent.keyDown(subjectHelp, { key: 'Escape' });
    });
    expect(subjectHelp.getAttribute('aria-expanded')).toBe('false');
    expect(screen.queryByTestId('policy-subject-pattern-help-popover')).toBeNull();

    // 4. Verify Theme switching (Light & Dark)
    document.documentElement.setAttribute('data-theme', 'light');
    expect(container.querySelector('[data-testid="policy-issuer-help"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="policy-client-id-help"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="policy-subject-pattern-help"]')).not.toBeNull();

    document.documentElement.setAttribute('data-theme', 'dark');
    expect(container.querySelector('[data-testid="policy-issuer-help"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="policy-client-id-help"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="policy-subject-pattern-help"]')).not.toBeNull();
    document.documentElement.removeAttribute('data-theme');

    // Close modal
    fireEvent.click(screen.getByTestId('policy-cancel-btn'));
    expect(screen.queryByTestId('workload-policy-modal')).toBeNull();

    unmount();
  });

  it('verifies CSS rules in McpAccessStudio.css for label adjacency, themes, and mobile layout (KAN-516)', () => {
    const cssPath = path.resolve(import.meta.dirname, '../McpAccessStudio.css');
    const cssContent = fs.readFileSync(cssPath, 'utf8');

    // Form label adjacency and flex alignment
    expect(cssContent).toContain('.kb-mcp-form-label');
    expect(cssContent).toContain('display: inline-flex;');
    expect(cssContent).toContain('gap: 6px;');
    expect(cssContent).toContain('.kb-mcp-form-label .field-help-hint');
    expect(cssContent).toContain('margin: 0;');
    expect(cssContent).toContain('margin-left: 0;');

    // Presets bar and label
    expect(cssContent).toContain('.kb-mcp-presets-bar');
    expect(cssContent).toContain('.kb-mcp-presets-label');

    // Dark theme and prefers-color-scheme rules
    expect(cssContent).toContain("[data-theme='dark'] .kb-mcp-form-label");
    expect(cssContent).toContain(":root:not([data-theme='light']) .kb-mcp-form-label");
    expect(cssContent).toContain("[data-theme='dark'] .kb-mcp-presets-label");
    expect(cssContent).toContain(":root:not([data-theme='light']) .kb-mcp-presets-label");

    // Mobile responsiveness
    expect(cssContent).toContain('@media (max-width: 480px)');
    expect(cssContent).toContain('.kb-snippet-modal-card');
  });

  it('enforces KAN-936 title cleanup, [Cancel][Mint Key] footer order, 16x16 SVG close button, and plain warning copy', async () => {
    render(
      <MemoryRouter initialEntries={['/admin/mcp']}>
        <McpAccessStudio tier="global" user={{ is_server_admin: true }} />
      </MemoryRouter>,
    );

    const title = await screen.findByTestId('studio-title');
    expect(title.textContent).toBe('Global Cross-Workspace Bot Keys');
    expect(title.textContent).not.toContain('meatloaf-bot');

    fireEvent.click(screen.getByTestId('mint-key-button'));
    const modal = await screen.findByTestId('mint-modal-card');

    const closeBtn = within(modal).getByRole('button', { name: 'Close dialog' });
    const svg = closeBtn.querySelector('svg');
    expect(svg).not.toBeNull();
    expect(svg?.getAttribute('width')).toBe('16');
    expect(svg?.getAttribute('height')).toBe('16');

    const footerButtons = Array.from(modal.querySelectorAll('.kb-mcp-form-actions button')).map(
      (btn) => btn.textContent.trim(),
    );
    expect(footerButtons).toEqual(['Cancel', 'Mint Key']);

    fireEvent.change(screen.getByTestId('mint-surface-select'), { target: { value: 'admin' } });
    const warning = screen.getByTestId('mint-overprivileged-agent-warning');
    expect(warning.textContent).toContain('This key grants elevated admin, delete, or server-wide access.');
    expect(within(warning).getByTestId('mint-overprivileged-tech-details')).toBeDefined();

    fireEvent.click(within(warning).getByRole('button', { name: /Technical details/i }));
    expect(warning.textContent).toContain('bits 64/128');
    expect(warning.textContent).toContain('mask 31');

    fireEvent.click(closeBtn);
    expect(screen.queryByTestId('mint-modal-card')).toBeNull();
  });
});
