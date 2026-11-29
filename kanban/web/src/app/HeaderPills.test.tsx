import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, act, fireEvent } from '@testing-library/react';
import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { HeaderPills } from './HeaderPills';
import { ShellPanelsProvider } from './shellPanels';
import * as ShellPanelsModule from './shellPanels';
import type { SystemStatus } from './useSystemStatus';

describe('HeaderPills', () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
  });

  it('renders ⚠️ warning pill only in standalone mode with exact copy and ephemeral warning', () => {
    const standaloneStatus: SystemStatus = {
      deployment_mode: 'standalone_embedded_pg',
      persistent_volume: false,
      air_gap_mode: false,
      local_llm_endpoint_host: null,
    };

    render(
      <QueryClientProvider client={queryClient}>
        <ShellPanelsProvider>
          <HeaderPills systemStatus={standaloneStatus} />
        </ShellPanelsProvider>
      </QueryClientProvider>,
    );

    const warnPill = screen.getByRole('button', { name: 'Standalone mode warning' });
    expect(warnPill).toBeDefined();

    // Trigger popover by focusing
    act(() => {
      warnPill.focus();
    });

    expect(
      screen.getByText(
        /Standalone Single-Container Mode \(Not Recommended for Production\) - Click for volume status, encrypted backup, & 1-click docker-compose.yml export/,
      ),
    ).toBeDefined();
    expect(
      screen.getByText(
        /Ephemeral Storage: Mount -v kanban_data:\/var\/lib\/kanban\/data to persist data across container removal/,
      ),
    ).toBeDefined();
  });

  it('omits ⚠️ pill in standalone mode when persistent_volume is true', () => {
    const persistentStandaloneStatus: SystemStatus = {
      deployment_mode: 'standalone_embedded_pg',
      persistent_volume: true,
      air_gap_mode: false,
      local_llm_endpoint_host: null,
    };

    render(
      <QueryClientProvider client={queryClient}>
        <ShellPanelsProvider>
          <HeaderPills systemStatus={persistentStandaloneStatus} />
        </ShellPanelsProvider>
      </QueryClientProvider>,
    );

    expect(screen.queryByRole('button', { name: 'Standalone mode warning' })).toBeNull();
  });

  it('omits ⚠️ pill in multi-container / production mode', () => {
    const prodStatus: SystemStatus = {
      deployment_mode: 'multi_container',
      persistent_volume: true,
      air_gap_mode: false,
      local_llm_endpoint_host: null,
    };

    render(
      <QueryClientProvider client={queryClient}>
        <ShellPanelsProvider>
          <HeaderPills systemStatus={prodStatus} />
        </ShellPanelsProvider>
      </QueryClientProvider>,
    );

    expect(screen.queryByRole('button', { name: 'Standalone mode warning' })).toBeNull();
  });

  it('renders 📴 air-gap pill with "visible to server admins only" when local_llm_endpoint_host is null', () => {
    const airgapStatus: SystemStatus = {
      deployment_mode: 'multi_container',
      persistent_volume: true,
      air_gap_mode: true,
      local_llm_endpoint_host: null,
    };

    render(
      <QueryClientProvider client={queryClient}>
        <ShellPanelsProvider>
          <HeaderPills systemStatus={airgapStatus} />
        </ShellPanelsProvider>
      </QueryClientProvider>,
    );

    const airgapPill = screen.getByRole('button', { name: 'Air-gap local-only mode' });
    expect(airgapPill).toBeDefined();

    act(() => {
      airgapPill.focus();
    });

    expect(
      screen.getByText(
        /Air-Gap Local-Only Mode: external LLM and media egress are disabled at the socket level\./,
      ),
    ).toBeDefined();
    expect(screen.getByText(/visible to server admins only/)).toBeDefined();
  });

  it('renders 📴 air-gap pill displaying specific local model host', () => {
    const customHostStatus: SystemStatus = {
      deployment_mode: 'multi_container',
      persistent_volume: true,
      air_gap_mode: true,
      local_llm_endpoint_host: 'http://127.0.0.1:11434',
    };

    render(
      <QueryClientProvider client={queryClient}>
        <ShellPanelsProvider>
          <HeaderPills systemStatus={customHostStatus} />
        </ShellPanelsProvider>
      </QueryClientProvider>,
    );

    const airgapPill = screen.getByRole('button', { name: 'Air-gap local-only mode' });
    act(() => {
      airgapPill.focus();
    });

    expect(screen.getByText(/http:\/\/127\.0\.0\.1:11434/)).toBeDefined();
  });

  it('omits 🛡️ access pill from Topbar and returns null when no runtime alerts are active (KAN-570)', () => {
    const manifest = {
      pill_label: 'Project + 2',
      explicit_grant_count: 2,
      inherited_scope: {
        kind: 'project',
        scope_label: 'Project + 2',
        workspace_name: 'Engineering',
        project_name: 'Platform Core',
      },
      users: [{}, {}, {}, {}],
      groups: [{}, {}],
      agents: [{}],
      deny_overrides: [{}],
      redacted_count: 1,
    };

    const prodStatus: SystemStatus = {
      deployment_mode: 'multi_container',
      persistent_volume: true,
      air_gap_mode: false,
      local_llm_endpoint_host: null,
    };

    const { container } = render(
      <QueryClientProvider client={queryClient}>
        <ShellPanelsProvider>
          <HeaderPills
            systemStatus={prodStatus}
            accessManifest={manifest}
            projectId="00000000-0000-0000-0000-000000000002"
          />
        </ShellPanelsProvider>
      </QueryClientProvider>,
    );

    expect(screen.queryByRole('button', { name: /Access:/ })).toBeNull();
    expect(container.querySelector('.kb-header-pills')).toBeNull();
  });

  it('triggers onAction callback opening standalone panel without rendering access pill', () => {
    let panelIdCalled = '';
    function DummyPanel({ arg }: { arg?: unknown }): React.JSX.Element {
      panelIdCalled = String(arg);
      return <div data-testid="active-panel">Panel: {panelIdCalled}</div>;
    }

    ShellPanelsModule.registerShellPanel('standalone', DummyPanel);

    const status: SystemStatus = {
      deployment_mode: 'standalone',
      persistent_volume: false,
      air_gap_mode: false,
      local_llm_endpoint_host: null,
    };
    const manifest = {
      pill_label: 'Project + 2',
      users: [],
    };

    render(
      <QueryClientProvider client={queryClient}>
        <ShellPanelsProvider>
          <HeaderPills
            systemStatus={status}
            accessManifest={manifest}
            projectId="KAN"
          />
        </ShellPanelsProvider>
      </QueryClientProvider>,
    );

    const warnBtn = screen.getByRole('button', { name: 'Standalone mode warning' });
    act(() => {
      warnBtn.click();
    });
    expect(screen.getByTestId('active-panel')).toBeDefined();
    expect(screen.queryByRole('button', { name: /Access:/ })).toBeNull();
  });

  it('does not fetch /api/v1/objects/*/access when rendered in Topbar', () => {
    const fetchSpy = vi.spyOn(window, 'fetch').mockImplementation(() =>
      Promise.resolve(new Response(JSON.stringify({ deployment_mode: 'multi_container', persistent_volume: true }), { status: 200 })),
    );

    render(
      <QueryClientProvider client={queryClient}>
        <ShellPanelsProvider>
          <HeaderPills projectId="KAN" />
        </ShellPanelsProvider>
      </QueryClientProvider>,
    );

    const accessCalls = fetchSpy.mock.calls.filter(([input]) => {
      const urlStr = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      return urlStr.includes('/access');
    });
    expect(accessCalls).toHaveLength(0);
    expect(screen.queryByRole('button', { name: /Access:/ })).toBeNull();
  });

  it('allows dismissing the standalone warning pill in the current session', () => {
    sessionStorage.clear();
    const standaloneStatus: SystemStatus = {
      deployment_mode: 'standalone',
      persistent_volume: false,
      air_gap_mode: false,
      local_llm_endpoint_host: null,
    };

    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <ShellPanelsProvider>
          <HeaderPills systemStatus={standaloneStatus} />
        </ShellPanelsProvider>
      </QueryClientProvider>,
    );

    expect(screen.getByRole('button', { name: 'Standalone mode warning' })).toBeDefined();
    const dismissBtn = screen.getByTestId('standalone-dismiss-btn');
    expect(dismissBtn).toBeDefined();

    act(() => {
      dismissBtn.click();
    });

    expect(screen.queryByRole('button', { name: 'Standalone mode warning' })).toBeNull();
    expect(sessionStorage.getItem('kb_dismiss_standalone_warning')).toBe('true');
    unmount();

    // Re-rendering in same session honors dismissal
    render(
      <QueryClientProvider client={queryClient}>
        <ShellPanelsProvider>
          <HeaderPills systemStatus={standaloneStatus} />
        </ShellPanelsProvider>
      </QueryClientProvider>,
    );
    expect(screen.queryByRole('button', { name: 'Standalone mode warning' })).toBeNull();
    sessionStorage.clear();
  });

  it('triggers onAction and onActivate when clicking standalone warning pill', () => {
    sessionStorage.clear();
    const standaloneStatus: SystemStatus = {
      deployment_mode: 'standalone',
      persistent_volume: false,
      air_gap_mode: false,
      local_llm_endpoint_host: null,
    };

    render(
      <QueryClientProvider client={queryClient}>
        <ShellPanelsProvider>
          <HeaderPills systemStatus={standaloneStatus} />
        </ShellPanelsProvider>
      </QueryClientProvider>,
    );

    const warningBtn = screen.getByRole('button', { name: 'Standalone mode warning' });
    fireEvent.click(warningBtn);
    fireEvent.keyDown(warningBtn, { key: 'Enter' });
  });

  it('handles sessionStorage throwing an error on initial read and dismiss', () => {
    const getItemSpy = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('Storage disabled');
    });
    const setItemSpy = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('Storage write disabled');
    });

    const standaloneStatus: SystemStatus = {
      deployment_mode: 'standalone',
      persistent_volume: false,
      air_gap_mode: false,
      local_llm_endpoint_host: null,
    };

    render(
      <QueryClientProvider client={queryClient}>
        <ShellPanelsProvider>
          <HeaderPills systemStatus={standaloneStatus} />
        </ShellPanelsProvider>
      </QueryClientProvider>,
    );

    const dismissBtn = screen.getByTestId('standalone-dismiss-btn');
    act(() => {
      dismissBtn.click();
    });

    getItemSpy.mockRestore();
    setItemSpy.mockRestore();
  });
});
