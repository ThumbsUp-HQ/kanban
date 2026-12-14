// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ProjectPublicSharePanel } from '../ProjectPublicSharePanel';
import { CreatePublicShareModal } from '../CreatePublicShareModal';
import {
  PROJECT_SETTINGS_GROUPS,
  getGroupForTab,
  resolveSettingsTab,
} from '../ProjectSettingsPage';
import { HeaderPills } from '../../../app/HeaderPills';
import { ShellPanelsProvider } from '../../../app/shellPanels';
import * as clientModule from '../../../api/client';
import {
  Aal2StepUpCancelledError,
  registerAal2StepUpHandler,
  resetAal2StepUpCoordinator,
} from '../../../api/client';
import {
  DEFAULT_PUBLIC_SHARE_METADATA_POLICY,
  emitPublicSharesChanged,
  type PublicShareAdminItem,
} from '../../public-share/publicShareApi';

const ACTIVE_SHARE_1: PublicShareAdminItem = {
  id: 'share-1',
  project_id: 'proj-1',
  name: 'Public Roadmap',
  description: 'Shared with customers on docs site',
  shared_views: ['list', 'board'],
  default_view: 'board',
  metadata_policy: {
    ...DEFAULT_PUBLIC_SHARE_METADATA_POLICY,
    show_comments: true,
    show_history: true,
    show_reactions: true,
    show_assignees: true,
    show_attachments: true,
  },
  share_url: 'https://kanban.example.test/share/shr_roadmap_token_123',
  share_path: '/share/shr_roadmap_token_123',
  is_revoked: false,
  created_by_id: 'user-1',
  acknowledged_at: '2026-12-01T10:00:00Z',
  acknowledged_by_id: 'user-1',
  created_at: '2026-12-01T10:00:00Z',
  updated_at: '2026-12-01T10:00:00Z',
  revoked_at: null,
  revoked_by_id: null,
};

const ACTIVE_SHARE_2: PublicShareAdminItem = {
  id: 'share-2',
  project_id: 'proj-1',
  name: 'Executive Summary',
  description: null,
  shared_views: ['list', 'analytics'],
  default_view: 'list',
  metadata_policy: {
    ...DEFAULT_PUBLIC_SHARE_METADATA_POLICY,
    show_descriptions: false,
    show_fields: false,
  },
  share_url: null,
  share_path: '/share/shr_exec_token_456',
  is_revoked: false,
  created_by_id: 'user-1',
  acknowledged_at: '2026-12-02T12:00:00Z',
  acknowledged_by_id: 'user-1',
  created_at: '2026-12-02T12:00:00Z',
  updated_at: '2026-12-02T12:00:00Z',
  revoked_at: null,
  revoked_by_id: null,
};

const REVOKED_SHARE: PublicShareAdminItem = {
  id: 'share-revoked',
  project_id: 'proj-1',
  name: 'Old Partner Link',
  description: null,
  shared_views: ['board'],
  default_view: 'board',
  metadata_policy: { ...DEFAULT_PUBLIC_SHARE_METADATA_POLICY },
  share_url: null,
  share_path: null,
  is_revoked: true,
  created_by_id: 'user-1',
  acknowledged_at: '2026-11-01T10:00:00Z',
  acknowledged_by_id: 'user-1',
  created_at: '2026-11-01T10:00:00Z',
  updated_at: '2026-11-15T10:00:00Z',
  revoked_at: '2026-11-15T10:00:00Z',
  revoked_by_id: 'user-2',
};

describe('ProjectPublicSharePanel & CreatePublicShareModal (KAN-605)', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    resetAal2StepUpCoordinator();
  });

  afterEach(() => {
    resetAal2StepUpCoordinator();
    vi.restoreAllMocks();
  });

  it('registers Public Share tab under Security group in ProjectSettingsPage', () => {
    const securityGroup = PROJECT_SETTINGS_GROUPS.find((g) => g.id === 'security');
    expect(securityGroup?.tabs.some((t) => t.id === 'public-share' && t.testId === 'tab-public-share')).toBe(true);
    expect(resolveSettingsTab('public-share')).toBe('public-share');
    expect(resolveSettingsTab('public-shares')).toBe('public-share');
    expect(resolveSettingsTab('sharing')).toBe('public-share');
    expect(getGroupForTab('public-share')).toBe('security');
  });

  it('renders Workspace Admin multi-link table, optional chips, filter toggle, revoked disclosure, rotate, revoke, and revoke-all', async () => {
    const onActiveCountChange = vi.fn();
    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (method, path) => {
      await Promise.resolve();
      const url = path;
      if (method === 'GET' && url.includes('/public-shares')) {
        return {
          items: [ACTIVE_SHARE_1, ACTIVE_SHARE_2, REVOKED_SHARE],
          active_count: 2,
          max_active_shares: 25,
        };
      }
      if (method === 'POST' && url.includes('/share-1/rotate')) {
        return {
          ...ACTIVE_SHARE_1,
          share_url: 'https://kanban.example.test/share/shr_rotated_999',
          share_path: '/share/shr_rotated_999',
        };
      }
      if (method === 'POST' && url.includes('/share-1/revoke')) {
        return {
          ...ACTIVE_SHARE_1,
          is_revoked: true,
          share_url: null,
          share_path: null,
          revoked_at: '2026-12-06T20:00:00Z',
        };
      }
      if (method === 'POST' && url.includes('/revoke-all')) {
        return { revoked_count: 1 };
      }
      return {};
    });

    render(
      <MemoryRouter>
        <ProjectPublicSharePanel
          projectKey="KAN"
          isWorkspaceAdmin={true}
          onActiveCountChange={onActiveCountChange}
        />
      </MemoryRouter>,
    );

    expect(await screen.findByTestId('public-share-active-table')).toBeDefined();
    expect(screen.getByTestId('public-share-panel-active-badge').textContent).toContain(
      '2 Public Links Active',
    );
    expect(onActiveCountChange).toHaveBeenCalledWith(2);

    // Verify Workspace Admin buttons & chips
    expect(screen.getByTestId('create-public-share-btn')).toBeDefined();
    expect(screen.getByTestId('revoke-all-public-shares-btn')).toBeDefined();
    expect(screen.queryByTestId('public-share-project-admin-callout')).toBeNull();

    const row1 = screen.getByTestId('public-share-row-share-1');
    expect(within(row1).getByText('Public Roadmap')).toBeDefined();
    expect(within(row1).getByTestId('public-share-default-pill-share-1').textContent).toBe(
      'Default: Board',
    );
    expect(within(row1).getByText('+ Comments')).toBeDefined();
    expect(within(row1).getByText('+ Work History')).toBeDefined();
    expect(within(row1).getByText('+ Reactions')).toBeDefined();
    expect(within(row1).getByText('+ People')).toBeDefined();
    expect(within(row1).getByText('+ Attachments')).toBeDefined();
    expect(within(row1).getByTestId('public-share-url-snippet-share-1')).toBeDefined();

    // Check collapsible revoked disclosure well
    expect(screen.getByTestId('public-share-revoked-disclosure')).toBeDefined();

    // Switch to Revoked filter tab and verify redacted non-copyable row
    fireEvent.click(screen.getByTestId('public-share-filter-revoked'));
    expect(screen.getByTestId('public-share-revoked-panel')).toBeDefined();
    const revokedRow = screen.getByTestId('public-share-row-share-revoked');
    expect(within(revokedRow).getByTestId('public-share-redacted-share-revoked')).toBeDefined();
    expect(within(revokedRow).queryByText('Copy')).toBeNull();

    // Switch back to Active and Rotate share-1
    fireEvent.click(screen.getByTestId('public-share-filter-active'));
    fireEvent.click(screen.getByTestId('rotate-public-share-btn-share-1'));
    expect(await screen.findByText(/Rotated URL token/)).toBeDefined();
    expect(screen.getByText(/shr_rotated_999/)).toBeDefined();

    // 1-click Revoke share-1 -> drops active count to 1
    fireEvent.click(screen.getByTestId('revoke-public-share-btn-share-1'));
    await waitFor(() => {
      expect(screen.getByTestId('public-share-panel-active-badge').textContent).toContain(
        '1 Public Link Active',
      );
    });

    // Revoke All remaining active links -> clears active count badge completely
    fireEvent.click(screen.getByTestId('revoke-all-public-shares-btn'));
    await waitFor(() => {
      expect(screen.queryByTestId('public-share-panel-active-badge')).toBeNull();
      expect(screen.queryByTestId('revoke-all-public-shares-btn')).toBeNull();
      expect(screen.getByTestId('public-share-active-empty')).toBeDefined();
    });
  });

  it('renders Project Admin info callout, omits Create/Edit/Rotate, and allows Copy and Revoke', async () => {
    const apiSpy = vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (method, path) => {
      await Promise.resolve();
      const url = path;
      if (method === 'GET' && url.includes('/public-shares')) {
        return {
          items: [ACTIVE_SHARE_1],
          active_count: 1,
          max_active_shares: 25,
        };
      }
      if (method === 'POST' && url.includes('/share-1/revoke')) {
        return {
          ...ACTIVE_SHARE_1,
          is_revoked: true,
          share_url: null,
          share_path: null,
          revoked_at: '2026-12-06T20:00:00Z',
        };
      }
      return {};
    });

    render(
      <MemoryRouter>
        <ProjectPublicSharePanel projectKey="KAN" isWorkspaceAdmin={false} />
      </MemoryRouter>,
    );

    const callout = await screen.findByTestId('public-share-project-admin-callout');
    expect(callout.getAttribute('role')).toBe('note');
    expect(callout.textContent).toContain(
      'Only Workspace Admins can create or expand public share URLs. You can inspect, copy, and revoke existing links for this project.',
    );

    expect(screen.queryByTestId('create-public-share-btn')).toBeNull();
    expect(screen.queryByTestId('edit-public-share-btn-share-1')).toBeNull();
    expect(screen.queryByTestId('rotate-public-share-btn-share-1')).toBeNull();

    // Project Admin can still inspect, copy, and revoke
    expect(screen.getByTestId('public-share-url-snippet-share-1')).toBeDefined();
    expect(screen.getByTestId('revoke-public-share-btn-share-1')).toBeDefined();
    expect(screen.getByTestId('revoke-all-public-shares-btn')).toBeDefined();

    fireEvent.click(screen.getByTestId('revoke-public-share-btn-share-1'));
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(
        'POST',
        '/api/v1/projects/KAN/public-shares/share-1/revoke',
      );
    });
  });

  it('handles load, rotate, revoke, and revoke-all errors gracefully and ignores AAL2 cancel', async () => {
    vi.spyOn(clientModule, 'apiFetch').mockRejectedValueOnce(new Error('Network down'));

    const { unmount } = render(
      <MemoryRouter>
        <ProjectPublicSharePanel projectKey="KAN" isWorkspaceAdmin={true} />
      </MemoryRouter>,
    );

    expect(await screen.findByTestId('public-share-error-banner')).toBeDefined();
    unmount();

    // Test rotate AAL2 cancellation & revoke error
    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (method, path) => {
      await Promise.resolve();
      const url = path;
      if (method === 'GET') {
        return { items: [ACTIVE_SHARE_1], active_count: 1, max_active_shares: 25 };
      }
      if (url.includes('/rotate')) {
        throw new Aal2StepUpCancelledError();
      }
      if (url.includes('/revoke-all')) {
        throw new Error('Revoke all failed');
      }
      throw new Error('Revoke failed');
    });

    render(
      <MemoryRouter>
        <ProjectPublicSharePanel projectKey="KAN" isWorkspaceAdmin={true} />
      </MemoryRouter>,
    );

    await screen.findByTestId('public-share-active-table');
    fireEvent.click(screen.getByTestId('rotate-public-share-btn-share-1'));
    await waitFor(() => {
      expect(screen.queryByTestId('public-share-error-banner')).toBeNull();
    });

    fireEvent.click(screen.getByTestId('revoke-public-share-btn-share-1'));
    expect(await screen.findByText('Revoke failed')).toBeDefined();

    fireEvent.click(screen.getByTestId('revoke-all-public-shares-btn'));
    expect(await screen.findByText('Revoke all failed')).toBeDefined();
  });

  it('CreatePublicShareModal enforces feature toggles, default_view reassignment, reactions lock, acknowledgement, and submit', async () => {
    const onSaved = vi.fn();
    const onClose = vi.fn();

    const apiSpy = vi.spyOn(clientModule, 'apiFetch').mockResolvedValue({
      ...ACTIVE_SHARE_1,
      id: 'share-new',
      name: 'Customer Board',
    });

    render(
      <MemoryRouter>
        <CreatePublicShareModal
          isOpen={true}
          projectKey="KAN"
          effectiveFeatures={{
            issues: true,
            board: true,
            table: true,
            calendar: false,
            timeline: true,
            cycles: false,
            modules: true,
            project_docs: true,
            project_stickies: true,
            analytics: true,
            saved_views: true,
          }}
          onClose={onClose}
          onSaved={onSaved}
        />
      </MemoryRouter>,
    );

    // Warning callout present
    const warning = screen.getByTestId('public-share-warning-callout');
    expect(warning.getAttribute('role')).toBe('note');

    // Disabled features are disabled
    expect(screen.getByTestId<HTMLInputElement>('public-share-view-checkbox-calendar').disabled).toBe(true);
    expect(screen.getByTestId('public-share-view-disabled-calendar')).toBeDefined();
    expect(screen.getByTestId<HTMLInputElement>('public-share-view-checkbox-cycles').disabled).toBe(true);

    // Default checked views are Issues List + Board, Default View = board
    const listBox = screen.getByTestId<HTMLInputElement>('public-share-view-checkbox-list');
    const boardBox = screen.getByTestId<HTMLInputElement>('public-share-view-checkbox-board');
    const defaultSelect = screen.getByTestId<HTMLSelectElement>('public-share-default-view-select');
    expect(listBox.checked).toBe(true);
    expect(boardBox.checked).toBe(true);
    expect(defaultSelect.value).toBe('board');

    // Unchecking Board reassigns Default View to Issues List with aria-live announcement
    fireEvent.click(boardBox);
    expect(defaultSelect.value).toBe('list');
    expect(screen.getByTestId('public-share-default-live').textContent).toContain(
      'Default view reassigned to Issues List',
    );
    // Cannot uncheck last view
    expect(listBox.disabled).toBe(true);

    // Re-check Board and also check Table, select Table as default
    fireEvent.click(boardBox);
    fireEvent.click(screen.getByTestId('public-share-view-checkbox-table'));
    fireEvent.change(defaultSelect, { target: { value: 'table' } });
    expect(defaultSelect.value).toBe('table');

    // Policy switches: Comments OFF -> Reactions disabled & OFF
    const commentsSwitch = screen.getByTestId<HTMLButtonElement>('public-share-toggle-comments');
    const reactionsSwitch = screen.getByTestId<HTMLButtonElement>('public-share-toggle-reactions');
    const historySwitch = screen.getByTestId<HTMLButtonElement>('public-share-toggle-history');
    const descSwitch = screen.getByTestId<HTMLButtonElement>('public-share-toggle-descriptions');
    const fieldsSwitch = screen.getByTestId<HTMLButtonElement>('public-share-toggle-fields');

    expect(commentsSwitch.getAttribute('aria-checked')).toBe('false');
    expect(historySwitch.getAttribute('aria-checked')).toBe('false');
    expect(reactionsSwitch.disabled).toBe(true);
    expect(descSwitch.getAttribute('aria-checked')).toBe('true');
    expect(fieldsSwitch.getAttribute('aria-checked')).toBe('true');

    // Enable Comments -> Reactions becomes enabled -> enable Reactions -> disable Comments forces Reactions OFF
    fireEvent.click(commentsSwitch);
    expect(commentsSwitch.getAttribute('aria-checked')).toBe('true');
    expect(reactionsSwitch.disabled).toBe(false);
    fireEvent.click(reactionsSwitch);
    expect(reactionsSwitch.getAttribute('aria-checked')).toBe('true');
    fireEvent.click(commentsSwitch);
    expect(reactionsSwitch.getAttribute('aria-checked')).toBe('false');
    expect(reactionsSwitch.disabled).toBe(true);

    // Re-enable Comments & Work History for payload
    fireEvent.click(commentsSwitch);
    fireEvent.click(historySwitch);

    // Submit remains disabled until Preset Name + Ack checkbox are filled
    const submitBtn = screen.getByTestId<HTMLButtonElement>('create-public-share-submit-btn');
    expect(submitBtn.disabled).toBe(true);

    fireEvent.change(screen.getByTestId('public-share-name-input'), {
      target: { value: 'Customer Board' },
    });
    fireEvent.change(screen.getByTestId('public-share-description-input'), {
      target: { value: 'External link' },
    });
    expect(submitBtn.disabled).toBe(true);

    fireEvent.click(screen.getByTestId('public-share-ack-checkbox'));
    expect(submitBtn.disabled).toBe(false);

    fireEvent.click(submitBtn);
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalled();
      const firstCall = apiSpy.mock.calls[0];
      expect(firstCall?.[0]).toBe('POST');
      expect(firstCall?.[1]).toBe('/api/v1/projects/KAN/public-shares');
      const sentBody = (firstCall?.[2] as { body?: Record<string, unknown> } | undefined)?.body;
      expect(sentBody?.name).toBe('Customer Board');
      expect(sentBody?.description).toBe('External link');
      expect(sentBody?.default_view).toBe('table');
      expect(sentBody?.acknowledged_public_exposure).toBe(true);
      expect(sentBody?.metadata_policy).toMatchObject({
        show_comments: true,
        show_history: true,
        show_reactions: false,
      });
      expect(onSaved).toHaveBeenCalled();
      expect(onClose).toHaveBeenCalled();
    });
  });

  it('CreatePublicShareModal supports edit mode, error handling, AAL2 cancel, and Escape close', async () => {
    const onSaved = vi.fn();
    const onClose = vi.fn();

    const apiSpy = vi
      .spyOn(clientModule, 'apiFetch')
      .mockRejectedValueOnce(new Error('Name conflict'))
      .mockRejectedValueOnce(new Aal2StepUpCancelledError())
      .mockResolvedValueOnce({ ...ACTIVE_SHARE_1, name: 'Updated Roadmap' });

    render(
      <MemoryRouter>
        <CreatePublicShareModal
          isOpen={true}
          projectKey="KAN"
          editingShare={ACTIVE_SHARE_1}
          onClose={onClose}
          onSaved={onSaved}
        />
      </MemoryRouter>,
    );

    expect(screen.queryByTestId('public-share-ack-checkbox')).toBeNull();
    fireEvent.change(screen.getByTestId('public-share-name-input'), {
      target: { value: 'Updated Roadmap' },
    });

    // First submit -> API error displayed
    fireEvent.click(screen.getByTestId('create-public-share-submit-btn'));
    expect(await screen.findByText('Name conflict')).toBeDefined();

    // Second submit -> AAL2 cancelled (no error shown, stays open)
    fireEvent.click(screen.getByTestId('create-public-share-submit-btn'));
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledTimes(2);
    });

    // Third submit -> succeeds via PATCH
    fireEvent.click(screen.getByTestId('create-public-share-submit-btn'));
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(
        'PATCH',
        '/api/v1/projects/KAN/public-shares/share-1',
        expect.anything(),
      );
      expect(onSaved).toHaveBeenCalled();
    });

    // Escape triggers onClose
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalled();
  });

  it('HeaderPills shows live 🌐 N Public Links Active badge and clears only when count reaches 0', async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/public-shares')) {
        return Promise.resolve(
          new Response(JSON.stringify({ items: [], active_count: 2, max_active_shares: 25 }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      return Promise.resolve(
        new Response(
          JSON.stringify({ deployment_mode: 'multi_container', persistent_volume: true }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    });

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <ShellPanelsProvider>
            <HeaderPills projectKey="KAN" isProjectAdmin={true} />
          </ShellPanelsProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const pill = await screen.findByTestId('header-public-share-pill');
    expect(pill.textContent).toBe('🌐 2 Public Links Active');
    expect(pill.getAttribute('href')).toBe('/projects/KAN/settings?tab=public-share');

    // Live update down to 1
    act(() => {
      emitPublicSharesChanged('KAN', 1);
    });
    await waitFor(() => {
      expect(screen.getByTestId('header-public-share-pill').textContent).toBe(
        '🌐 1 Public Link Active',
      );
    });

    // Live update down to 0 -> pill disappears completely
    act(() => {
      emitPublicSharesChanged('KAN', 0);
    });
    await waitFor(() => {
      expect(screen.queryByTestId('header-public-share-pill')).toBeNull();
    });
  });

  it('HeaderPills handles countOverride outside router, without projectKey, and handles non-OK/error fetches', async () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    // 1. Outside Router with projectKey + activePublicShareCount prop -> renders <a>
    const { rerender } = render(
      <QueryClientProvider client={queryClient}>
        <ShellPanelsProvider>
          <HeaderPills
            systemStatus={{ deployment_mode: 'multi_container', persistent_volume: true, air_gap_mode: false, local_llm_endpoint_host: null }}
            projectKey="KAN"
            activePublicShareCount={1}
          />
        </ShellPanelsProvider>
      </QueryClientProvider>,
    );
    const anchor = screen.getByTestId('header-public-share-pill');
    expect(anchor.tagName).toBe('A');
    expect(anchor.textContent).toBe('🌐 1 Public Link Active');

    // Event for another project is ignored
    act(() => {
      emitPublicSharesChanged('OTHER', 5);
    });
    expect(screen.getByTestId('header-public-share-pill').textContent).toBe(
      '🌐 1 Public Link Active',
    );

    // 2. Without projectKey -> renders <span role="status">
    rerender(
      <QueryClientProvider client={queryClient}>
        <ShellPanelsProvider>
          <HeaderPills
            systemStatus={{ deployment_mode: 'multi_container', persistent_volume: true, air_gap_mode: false, local_llm_endpoint_host: null }}
            activePublicShareCount={3}
          />
        </ShellPanelsProvider>
      </QueryClientProvider>,
    );
    const statusSpan = screen.getByTestId('header-public-share-pill');
    expect(statusSpan.tagName).toBe('SPAN');
    expect(statusSpan.textContent).toBe('🌐 3 Public Links Active');

    // 3. active_count: 0 returns cleanly with null pill
    vi.spyOn(window, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ items: [], active_count: 0 }), { status: 200 }),
    );
    const qcZero = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    rerender(
      <QueryClientProvider client={qcZero}>
        <ShellPanelsProvider>
          <HeaderPills
            systemStatus={{ deployment_mode: 'multi_container', persistent_volume: true, air_gap_mode: false, local_llm_endpoint_host: null }}
            projectKey="ZERO"
            isProjectAdmin={true}
          />
        </ShellPanelsProvider>
      </QueryClientProvider>,
    );
    await waitFor(() => {
      expect(screen.queryByTestId('header-public-share-pill')).toBeNull();
    });

    // 3. Non-OK and rejected fetch resolve safely to 0
    vi.spyOn(window, 'fetch').mockResolvedValueOnce(new Response('{}', { status: 403 }));
    const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    rerender(
      <QueryClientProvider client={qc2}>
        <ShellPanelsProvider>
          <HeaderPills
            systemStatus={{ deployment_mode: 'multi_container', persistent_volume: true, air_gap_mode: false, local_llm_endpoint_host: null }}
            projectKey="NOACCESS"
            isProjectAdmin={true}
          />
        </ShellPanelsProvider>
      </QueryClientProvider>,
    );
    await waitFor(() => {
      expect(screen.queryByTestId('header-public-share-pill')).toBeNull();
    });

    vi.spyOn(window, 'fetch').mockRejectedValueOnce(new Error('offline'));
    const qc3 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    rerender(
      <QueryClientProvider client={qc3}>
        <ShellPanelsProvider>
          <HeaderPills
            systemStatus={{ deployment_mode: 'multi_container', persistent_volume: true, air_gap_mode: false, local_llm_endpoint_host: null }}
            projectKey="OFFLINE"
            isProjectAdmin={true}
          />
        </ShellPanelsProvider>
      </QueryClientProvider>,
    );
    await waitFor(() => {
      expect(screen.queryByTestId('header-public-share-pill')).toBeNull();
    });
  });

  it('ProjectPublicSharePanel supports full Create and Edit modal flows and empty revoked state', async () => {
    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (method, path) => {
      await Promise.resolve();
      const url = path;
      if (method === 'GET' && url.includes('/public-shares')) {
        return {
          items: [
            {
              ...ACTIVE_SHARE_1,
              created_at: 'not-a-date',
              share_url: null,
              share_path: null,
            },
          ],
          active_count: 1,
          max_active_shares: 25,
        };
      }
      if (method === 'POST' && url.endsWith('/public-shares')) {
        return {
          ...ACTIVE_SHARE_2,
          id: 'share-created',
          name: 'Brand New Share',
        };
      }
      if (method === 'PATCH' && url.includes('/share-1')) {
        return {
          ...ACTIVE_SHARE_1,
          name: 'Edited Roadmap',
        };
      }
      return {};
    });

    render(
      <MemoryRouter>
        <ProjectPublicSharePanel projectKey="KAN" isWorkspaceAdmin={true} />
      </MemoryRouter>,
    );

    await screen.findByTestId('public-share-active-table');

    // Empty revoked state
    fireEvent.click(screen.getByTestId('public-share-filter-revoked'));
    expect(screen.getByTestId('public-share-revoked-empty')).toBeDefined();
    fireEvent.click(screen.getByTestId('public-share-filter-active'));

    // Open Create modal and submit
    fireEvent.click(screen.getByTestId('create-public-share-btn'));
    expect(screen.getByTestId('create-public-share-modal')).toBeDefined();
    fireEvent.change(screen.getByTestId('public-share-name-input'), {
      target: { value: 'Brand New Share' },
    });
    fireEvent.click(screen.getByTestId('public-share-ack-checkbox'));
    fireEvent.click(screen.getByTestId('create-public-share-submit-btn'));
    expect(await screen.findByText('Created public share "Brand New Share".')).toBeDefined();

    // Open Edit modal and submit
    fireEvent.click(screen.getByTestId('edit-public-share-btn-share-1'));
    fireEvent.change(screen.getByTestId('public-share-name-input'), {
      target: { value: 'Edited Roadmap' },
    });
    fireEvent.click(screen.getByTestId('create-public-share-submit-btn'));
    expect(await screen.findByText('Updated public share "Edited Roadmap".')).toBeDefined();

    // Open Create modal and close via cancel button
    fireEvent.click(screen.getByTestId('create-public-share-btn'));
    fireEvent.click(screen.getByTestId('create-public-share-cancel-btn'));
    expect(screen.queryByTestId('create-public-share-modal')).toBeNull();
  });

  it('CreatePublicShareModal returns null when closed and falls back to Issues List when board is disabled', () => {
    const onClose = vi.fn();
    const { rerender } = render(
      <MemoryRouter>
        <CreatePublicShareModal
          isOpen={false}
          projectKey="KAN"
          onClose={onClose}
          onSaved={vi.fn()}
        />
      </MemoryRouter>,
    );
    expect(screen.queryByTestId('create-public-share-modal')).toBeNull();

    rerender(
      <MemoryRouter>
        <CreatePublicShareModal
          isOpen={true}
          projectKey="KAN"
          effectiveFeatures={{ issues: true, board: false }}
          editingShare={{
            ...ACTIVE_SHARE_1,
            shared_views: ['board'],
            default_view: 'board',
          }}
          onClose={onClose}
          onSaved={vi.fn()}
        />
      </MemoryRouter>,
    );
    const defaultSelect = screen.getByTestId<HTMLSelectElement>('public-share-default-view-select');
    expect(defaultSelect.value).toBe('list');

    // Escape ignored when websudo backdrop is open
    const sudoEl = document.createElement('div');
    sudoEl.className = 'kb-websudo-modal-backdrop';
    document.body.appendChild(sudoEl);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).not.toHaveBeenCalled();
    sudoEl.remove();

    fireEvent.click(screen.getByTestId('create-public-share-close-btn'));
    expect(onClose).toHaveBeenCalled();
  });

  it('ProjectPublicSharePanel covers rotate error and revoke/revoke-all AAL2 cancellation', async () => {
    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (method, path) => {
      await Promise.resolve();
      const url = path;
      if (method === 'GET') {
        return { items: [ACTIVE_SHARE_1], active_count: 1, max_active_shares: 25 };
      }
      if (url.includes('/rotate')) {
        throw new Error('Rotate error');
      }
      throw new Aal2StepUpCancelledError();
    });

    render(
      <MemoryRouter>
        <ProjectPublicSharePanel projectKey="KAN" isWorkspaceAdmin={true} />
      </MemoryRouter>,
    );

    await screen.findByTestId('public-share-active-table');
    fireEvent.click(screen.getByTestId('rotate-public-share-btn-share-1'));
    expect(await screen.findByText('Rotate error')).toBeDefined();

    fireEvent.click(screen.getByTestId('revoke-public-share-btn-share-1'));
    fireEvent.click(screen.getByTestId('revoke-all-public-shares-btn'));
    await waitFor(() => {
      expect(screen.getByTestId('public-share-active-table')).toBeDefined();
    });
  });

  it('renders redacted active share indicator without empty Copy button and reveals URLs via AAL2 step-up', async () => {
    let elevated = false;
    const stepUpSpy = vi.fn(async () => {
      elevated = true;
      await Promise.resolve();
      return true;
    });
    registerAal2StepUpHandler(stepUpSpy);

    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (method, path) => {
      await Promise.resolve();
      if (method === 'GET' && path.includes('/public-shares')) {
        return {
          items: [
            {
              ...ACTIVE_SHARE_1,
              share_url: elevated ? ACTIVE_SHARE_1.share_url : null,
              share_path: elevated ? ACTIVE_SHARE_1.share_path : null,
            },
          ],
          active_count: 1,
          max_active_shares: 25,
        };
      }
      return {};
    });

    render(
      <MemoryRouter>
        <ProjectPublicSharePanel projectKey="KAN" isWorkspaceAdmin={true} />
      </MemoryRouter>,
    );

    const row = await screen.findByTestId('public-share-row-share-1');
    const lockedBadge = within(row).getByTestId('public-share-locked-share-1');
    expect(lockedBadge.textContent).toBe('Hidden - 2FA required');
    const revealBtn = within(row).getByTestId<HTMLButtonElement>('reveal-public-share-btn-share-1');
    expect(revealBtn.textContent).toBe('Verify 2FA to Reveal');
    expect(within(row).queryByTestId('public-share-url-snippet-share-1')).toBeNull();
    expect(within(row).queryByTestId('public-share-open-link-share-1')).toBeNull();
    expect(within(row).queryByText('Copy')).toBeNull();

    fireEvent.click(revealBtn);

    await waitFor(() => {
      expect(stepUpSpy).toHaveBeenCalledWith({
        challengeId: 'aal2-stepup',
        methods: ['webauthn', 'totp'],
      });
      expect(within(row).getByTestId('public-share-url-snippet-share-1')).toBeDefined();
      expect(within(row).getByTestId('public-share-open-link-share-1')).toBeDefined();
    });
    expect(within(row).queryByTestId('public-share-locked-share-1')).toBeNull();
    expect(within(row).queryByTestId('reveal-public-share-btn-share-1')).toBeNull();
    expect(screen.queryByTestId('public-share-error-banner')).toBeNull();
  });

  it('handles reveal error paths: missing step-up handler, cancel, MFA not enrolled, and error', async () => {
    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (method, path) => {
      await Promise.resolve();
      if (method === 'GET' && path.includes('/public-shares')) {
        return {
          items: [
            {
              ...ACTIVE_SHARE_1,
              share_url: null,
              share_path: null,
            },
          ],
          active_count: 1,
          max_active_shares: 25,
        };
      }
      return {};
    });

    render(
      <MemoryRouter>
        <ProjectPublicSharePanel projectKey="KAN" isWorkspaceAdmin={true} />
      </MemoryRouter>,
    );

    const revealBtn = await screen.findByTestId('reveal-public-share-btn-share-1');

    // 1. No step-up handler registered
    fireEvent.click(revealBtn);
    const noHandlerBanner = await screen.findByTestId('public-share-error-banner');
    expect(noHandlerBanner.textContent).toContain('Fresh 2FA (AAL2) verification is required');

    // 2. Step-up handler returns false (cancelled) -> clears error and stays locked
    const cancelSpy = vi.fn().mockResolvedValue(false);
    registerAal2StepUpHandler(cancelSpy);
    fireEvent.click(revealBtn);
    await waitFor(() => {
      expect(cancelSpy).toHaveBeenCalledTimes(1);
      expect(screen.queryByTestId('public-share-error-banner')).toBeNull();
    });

    // 3. Step-up handler throws Aal2StepUpCancelledError -> ignored cleanly
    const throwCancelSpy = vi.fn().mockRejectedValue(new Aal2StepUpCancelledError());
    registerAal2StepUpHandler(throwCancelSpy);
    fireEvent.click(revealBtn);
    await waitFor(() => {
      expect(throwCancelSpy).toHaveBeenCalledTimes(1);
      expect(screen.queryByTestId('public-share-error-banner')).toBeNull();
    });

    // 4. Step-up succeeds (true) but refreshed share is still null -> guides to enroll 2FA
    const mfaMissingSpy = vi.fn().mockResolvedValue(true);
    registerAal2StepUpHandler(mfaMissingSpy);
    fireEvent.click(revealBtn);
    const enrollBanner = await screen.findByTestId('public-share-error-banner');
    expect(enrollBanner.textContent).toContain('Passkey or Authenticator App in Personal Settings');

    // 5. Step-up throws unexpected error -> displays error banner
    const errorSpy = vi.fn().mockRejectedValue(new Error('WebSudo transport error'));
    registerAal2StepUpHandler(errorSpy);
    fireEvent.click(revealBtn);
    expect(await screen.findByText('WebSudo transport error')).toBeDefined();
  });

  it('auto-refreshes locked share URLs on kb:aal2-stepup-success event and handles refresh errors', async () => {
    let phase: 'locked' | 'unsealed' | 'error' = 'locked';
    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (method, path) => {
      await Promise.resolve();
      if (method === 'GET' && path.includes('/public-shares')) {
        if (phase === 'error') {
          throw new Error('Refresh failed after step-up');
        }
        return {
          items: [
            {
              ...ACTIVE_SHARE_1,
              share_url: phase === 'unsealed' ? ACTIVE_SHARE_1.share_url : null,
              share_path: phase === 'unsealed' ? ACTIVE_SHARE_1.share_path : null,
            },
          ],
          active_count: 1,
          max_active_shares: 25,
        };
      }
      return {};
    });

    render(
      <MemoryRouter>
        <ProjectPublicSharePanel projectKey="KAN" isWorkspaceAdmin={true} />
      </MemoryRouter>,
    );

    expect(await screen.findByTestId('public-share-locked-share-1')).toBeDefined();

    // Dispatch kb:aal2-stepup-success -> unseals URL automatically
    phase = 'unsealed';
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:aal2-stepup-success'));
    });

    await waitFor(() => {
      expect(screen.getByTestId('public-share-url-snippet-share-1')).toBeDefined();
      expect(screen.getByTestId('public-share-open-link-share-1')).toBeDefined();
    });
    expect(screen.queryByTestId('public-share-locked-share-1')).toBeNull();

    // Dispatch kb:aal2-stepup-success when refresh throws -> displays error banner
    phase = 'error';
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:aal2-stepup-success'));
    });
    expect(await screen.findByText('Refresh failed after step-up')).toBeDefined();
  });
});
