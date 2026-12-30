import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, act, fireEvent, waitFor } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { HeaderPills } from './HeaderPills';
import { ShellPanelsProvider } from './shellPanels';
import * as ShellPanelsModule from './shellPanels';
import type { SystemStatus } from './useSystemStatus';
import { PUBLIC_SHARES_CHANGED_EVENT } from '../features/public-share/publicShareApi';

describe('HeaderPills', () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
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

  describe('KAN-947: Compact responsive public share pill', () => {
    const prodStatus: SystemStatus = {
      deployment_mode: 'multi_container',
      persistent_volume: true,
      air_gap_mode: false,
      local_llm_endpoint_host: null,
    };

    it('renders Link in router with compact icon/count spans, responsive label span, singular aria-label, and zero inline styles', () => {
      const { container } = render(
        <QueryClientProvider client={queryClient}>
          <MemoryRouter>
            <ShellPanelsProvider>
              <HeaderPills
                systemStatus={prodStatus}
                projectKey="KAN"
                activePublicShareCount={1}
              />
            </ShellPanelsProvider>
          </MemoryRouter>
        </QueryClientProvider>,
      );

      const pill = screen.getByTestId('header-public-share-pill');
      expect(pill.tagName).toBe('A');
      expect(pill.getAttribute('href')).toBe('/projects/KAN/settings?tab=public-share');
      expect(pill.getAttribute('aria-label')).toBe('1 public link active');
      expect(pill.getAttribute('title')).toBe('1 public link active');
      expect(pill.textContent).toBe('🌐 1 Public Link Active');

      const icon = pill.querySelector('.kb-header-public-share-pill-icon');
      const count = pill.querySelector('.kb-header-public-share-pill-count');
      const label = pill.querySelector('.kb-header-public-share-pill-label');
      expect(icon?.getAttribute('aria-hidden')).toBe('true');
      expect(icon?.textContent).toBe('🌐');
      expect(count?.textContent).toBe('1');
      expect(label?.textContent).toBe(' Public Link Active');
      expect(container.querySelectorAll('[style]').length).toBe(0);
    });

    it('renders plural anchor outside router and status span without projectKey', () => {
      const { rerender, container } = render(
        <QueryClientProvider client={queryClient}>
          <ShellPanelsProvider>
            <HeaderPills
              systemStatus={prodStatus}
              projectKey="SEC TEAM"
              activePublicShareCount={3}
            />
          </ShellPanelsProvider>
        </QueryClientProvider>,
      );

      const anchor = screen.getByTestId('header-public-share-pill');
      expect(anchor.tagName).toBe('A');
      expect(anchor.getAttribute('href')).toBe('/projects/SEC%20TEAM/settings?tab=public-share');
      expect(anchor.getAttribute('aria-label')).toBe('3 public links active');
      expect(anchor.textContent).toBe('🌐 3 Public Links Active');
      expect(anchor.querySelector('.kb-header-public-share-pill-count')?.textContent).toBe('3');
      expect(anchor.querySelector('.kb-header-public-share-pill-label')?.textContent).toBe(
        ' Public Links Active',
      );
      expect(container.querySelectorAll('[style]').length).toBe(0);

      rerender(
        <QueryClientProvider client={queryClient}>
          <ShellPanelsProvider>
            <HeaderPills systemStatus={prodStatus} activePublicShareCount={3} />
          </ShellPanelsProvider>
        </QueryClientProvider>,
      );

      const span = screen.getByTestId('header-public-share-pill');
      expect(span.tagName).toBe('SPAN');
      expect(span.getAttribute('role')).toBe('status');
      expect(span.getAttribute('aria-label')).toBe('3 public links active');
      expect(span.textContent).toBe('🌐 3 Public Links Active');
      expect(container.querySelectorAll('[style]').length).toBe(0);
    });

    it('fetches active public shares for project admins and handles live updates and failures', async () => {
      vi.spyOn(window, 'fetch').mockImplementation((input) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/public-shares')) {
          return Promise.resolve(
            new Response(JSON.stringify({ active_count: 2 }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            }),
          );
        }
        return Promise.resolve(
          new Response(JSON.stringify({ deployment_mode: 'multi_container', persistent_volume: true }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      });

      render(
        <QueryClientProvider client={queryClient}>
          <MemoryRouter>
            <ShellPanelsProvider>
              <HeaderPills
                systemStatus={prodStatus}
                projectKey="KAN"
                isProjectAdmin={true}
              />
            </ShellPanelsProvider>
          </MemoryRouter>
        </QueryClientProvider>,
      );

      const pill = await screen.findByTestId('header-public-share-pill');
      expect(pill.getAttribute('aria-label')).toBe('2 public links active');

      // Ignore event for another project
      act(() => {
        window.dispatchEvent(
          new CustomEvent(PUBLIC_SHARES_CHANGED_EVENT, {
            detail: { projectKey: 'OTHER', activeCount: 9 },
          }),
        );
      });
      expect(screen.getByTestId('header-public-share-pill').getAttribute('aria-label')).toBe(
        '2 public links active',
      );

      // Update for matching project
      act(() => {
        window.dispatchEvent(
          new CustomEvent(PUBLIC_SHARES_CHANGED_EVENT, {
            detail: { projectKey: 'KAN', activeCount: 1 },
          }),
        );
      });
      await waitFor(() => {
        expect(screen.getByTestId('header-public-share-pill').getAttribute('aria-label')).toBe(
          '1 public link active',
        );
      });

      // Update to 0 hides pill
      act(() => {
        window.dispatchEvent(
          new CustomEvent(PUBLIC_SHARES_CHANGED_EVENT, {
            detail: { projectKey: 'KAN', activeCount: 0 },
          }),
        );
      });
      await waitFor(() => {
        expect(screen.queryByTestId('header-public-share-pill')).toBeNull();
      });

      // Non-OK response resolves to 0
      const qcFail = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      vi.spyOn(window, 'fetch').mockImplementation((input) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/public-shares')) {
          return Promise.resolve(new Response('{}', { status: 500 }));
        }
        return Promise.resolve(
          new Response(JSON.stringify({ deployment_mode: 'multi_container', persistent_volume: true }), {
            status: 200,
          }),
        );
      });
      render(
        <QueryClientProvider client={qcFail}>
          <ShellPanelsProvider>
            <HeaderPills systemStatus={prodStatus} projectKey="ERR" isProjectAdmin={true} />
          </ShellPanelsProvider>
        </QueryClientProvider>,
      );
      await waitFor(() => {
        expect(screen.queryByTestId('header-public-share-pill')).toBeNull();
      });

      // Zero active_count response resolves to 0
      const qcZero = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      vi.spyOn(window, 'fetch').mockImplementation((input) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/public-shares')) {
          return Promise.resolve(new Response(JSON.stringify({ active_count: 0 }), { status: 200 }));
        }
        return Promise.resolve(
          new Response(JSON.stringify({ deployment_mode: 'multi_container', persistent_volume: true }), {
            status: 200,
          }),
        );
      });
      render(
        <QueryClientProvider client={qcZero}>
          <ShellPanelsProvider>
            <HeaderPills systemStatus={prodStatus} projectKey="ZER" isProjectAdmin={true} />
          </ShellPanelsProvider>
        </QueryClientProvider>,
      );
      await waitFor(() => {
        expect(screen.queryByTestId('header-public-share-pill')).toBeNull();
      });

      // Network error resolves to 0
      const qcNet = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      vi.spyOn(window, 'fetch').mockImplementation((input) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/public-shares')) {
          return Promise.reject(new Error('network error'));
        }
        return Promise.resolve(
          new Response(JSON.stringify({ deployment_mode: 'multi_container', persistent_volume: true }), {
            status: 200,
          }),
        );
      });
      render(
        <QueryClientProvider client={qcNet}>
          <ShellPanelsProvider>
            <HeaderPills systemStatus={prodStatus} projectKey="NET" isProjectAdmin={true} />
          </ShellPanelsProvider>
        </QueryClientProvider>,
      );
      await waitFor(() => {
        expect(screen.queryByTestId('header-public-share-pill')).toBeNull();
      });
    });
  });
});
