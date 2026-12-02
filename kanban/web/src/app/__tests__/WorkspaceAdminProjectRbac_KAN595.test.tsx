import React from 'react';
import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent, cleanup } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Sidebar } from '../Sidebar';
import { Topbar } from '../Topbar';
import { ShellPanelsProvider } from '../shellPanels';
import { ThemeProvider } from '../../theme/ThemeProvider';
import { WorkspaceHomeView } from '../routes';
import { ProjectSettingsPage } from '../../features/settings/ProjectSettingsPage';

function makeClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false },
    },
  });
}

function requestUrl(input: RequestInfo | URL): string {
  if (typeof input === 'string') {
    return input;
  }
  if (input instanceof URL) {
    return input.toString();
  }
  return input.url;
}

function mockJsonResponse(payload: unknown, status = 200): Promise<Response> {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(payload),
  } as Response);
}

describe('KAN-595 WORKSPACE_ADMIN Project Settings RBAC', () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    global.fetch = originalFetch;
    cleanup();
  });

  it('Sidebar shows Workflows, Custom Fields, and Settings for WORKSPACE_ADMIN and hides for plain MEMBER or explicit deny', () => {
    const qc1 = makeClient();
    const { unmount: unmountWsAdmin } = render(
      <QueryClientProvider client={qc1}>
        <MemoryRouter initialEntries={['/projects/KAN/issues']}>
          <Sidebar
            projectKey="KAN"
            projectName="Kanban"
            user={{ is_server_admin: false, is_workspace_admin: true }}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByText('Workflows')).toBeDefined();
    expect(screen.getByText('Custom Fields')).toBeDefined();
    expect(screen.getByText('Project Settings')).toBeDefined();
    unmountWsAdmin();

    const qc2 = makeClient();
    const { unmount: unmountMember } = render(
      <QueryClientProvider client={qc2}>
        <MemoryRouter initialEntries={['/projects/KAN/issues']}>
          <Sidebar
            projectKey="KAN"
            projectName="Kanban"
            user={{ is_server_admin: false, is_workspace_admin: false }}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.queryByText('Workflows')).toBeNull();
    expect(screen.queryByText('Custom Fields')).toBeNull();
    expect(screen.queryByText('Project Settings')).toBeNull();
    unmountMember();

    const qc3 = makeClient();
    render(
      <QueryClientProvider client={qc3}>
        <MemoryRouter initialEntries={['/projects/KAN/issues']}>
          <Sidebar
            projectKey="KAN"
            projectName="Kanban"
            projectIsAdmin={false}
            projectCapabilities={['VIEW']}
            user={{ is_server_admin: false, is_workspace_admin: true }}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.queryByText('Workflows')).toBeNull();
    expect(screen.queryByText('Custom Fields')).toBeNull();
    expect(screen.queryByText('Project Settings')).toBeNull();
  });

  it('Topbar shows Workspace Settings for WORKSPACE_ADMIN and hides for plain MEMBER', () => {
    const qc1 = makeClient();
    const { unmount } = render(
      <QueryClientProvider client={qc1}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter>
              <Topbar
                user={{
                  id: 'u-ws',
                  handle: 'wsadmin',
                  display_name: 'WS Admin',
                  is_server_admin: false,
                  is_workspace_admin: true,
                }}
              />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'User profile and settings' }));
    expect(screen.getByTestId('topbar-workspace-settings-link')).toBeDefined();
    unmount();

    const qc2 = makeClient();
    render(
      <QueryClientProvider client={qc2}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter>
              <Topbar
                user={{
                  id: 'u-mem',
                  handle: 'member',
                  display_name: 'Plain Member',
                  is_server_admin: false,
                  is_workspace_admin: false,
                }}
              />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'User profile and settings' }));
    expect(screen.queryByTestId('topbar-workspace-settings-link')).toBeNull();
  });

  it('WorkspaceHomeView renders Settings and Custom Fields links for WORKSPACE_ADMIN and respects explicit deny', async () => {
    global.fetch = vi.fn((input: RequestInfo | URL) => {
      const url = requestUrl(input);
      if (url.includes('/api/v1/auth/me')) {
        return mockJsonResponse({
          id: 'u-ws',
          is_server_admin: false,
          is_workspace_admin: true,
          workspace_role: 'WORKSPACE_ADMIN',
        });
      }
      if (url.includes('/api/v1/projects')) {
        return mockJsonResponse({
          items: [
            {
              id: 'p-1',
              identifier: 'KAN',
              name: 'Kanban Core',
              is_project_admin: true,
              capabilities: ['ADMIN'],
            },
            {
              id: 'p-2',
              identifier: 'DENY',
              name: 'Denied Proj',
              is_project_admin: false,
              capabilities: ['VIEW'],
            },
          ],
        });
      }
      return mockJsonResponse({}, 404);
    });

    const qc = makeClient();
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <WorkspaceHomeView />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('project-card-KAN')).toBeDefined();
    });

    const settingsLinks = screen.getAllByText('Settings');
    expect(settingsLinks).toHaveLength(1);
    expect(settingsLinks[0]?.getAttribute('href')).toBe('/projects/KAN/settings');

    const cfLinks = screen.getAllByText('Custom Fields');
    expect(cfLinks).toHaveLength(1);
    expect(cfLinks[0]?.getAttribute('href')).toBe('/projects/KAN/settings/custom-fields');
  });

  it('ProjectSettingsPage allows WORKSPACE_ADMIN (is_project_admin=true) and blocks plain MEMBER', async () => {
    global.fetch = vi.fn((input: RequestInfo | URL) => {
      const url = requestUrl(input);
      if (url.includes('/api/v1/projects/KAN')) {
        return mockJsonResponse({
          id: 'p-1',
          identifier: 'KAN',
          name: 'Kanban Core',
          is_project_admin: true,
          capabilities: ['VIEW', 'EDIT', 'ADMIN'],
          project_role: 'PROJECT_ADMIN',
          modules_enabled: true,
        });
      }
      if (url.includes('/api/v1/auth/me')) {
        return mockJsonResponse({
          id: 'u-ws',
          is_server_admin: false,
          is_workspace_admin: true,
        });
      }
      return mockJsonResponse({ items: [] });
    });

    const qc1 = makeClient();
    const { unmount } = render(
      <QueryClientProvider client={qc1}>
        <MemoryRouter initialEntries={['/projects/KAN/settings']}>
          <Routes>
            <Route path="/projects/:projectKey/settings" element={<ProjectSettingsPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('project-settings-page')).toBeDefined();
      expect(screen.queryByRole('alert')).toBeNull();
    });
    unmount();

    global.fetch = vi.fn((input: RequestInfo | URL) => {
      const url = requestUrl(input);
      if (url.includes('/api/v1/projects/KAN')) {
        return mockJsonResponse({
          id: 'p-1',
          identifier: 'KAN',
          name: 'Kanban Core',
          is_project_admin: false,
          capabilities: ['VIEW', 'EDIT'],
          project_role: 'MEMBER',
          modules_enabled: true,
        });
      }
      return mockJsonResponse({ items: [] });
    });

    const qc2 = makeClient();
    render(
      <QueryClientProvider client={qc2}>
        <MemoryRouter initialEntries={['/projects/KAN/settings']}>
          <Routes>
            <Route path="/projects/:projectKey/settings" element={<ProjectSettingsPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByRole('alert')).toBeDefined();
    });
  });
});
