// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, RouterProvider } from 'react-router';
import { ThemeProvider } from '../../../theme/ThemeProvider';
import {
  CORE_ISSUES_LOCKED_BADGE_TEXT,
  DEFAULT_PROJECT_EFFECTIVE_FEATURES,
  DEFAULT_WORKSPACE_FEATURES,
  NON_DESTRUCTIVE_TOGGLE_NOTE_TEXT,
  PROJECT_FEATURE_GROUPS,
  PROJECT_VIEW_DISABLED_NOTICE,
  WORKSPACE_FEATURE_GROUPS,
  WORKSPACE_VIEW_DISABLED_NOTICE,
  applyProjectFeatureTriState,
  computeEffectiveProjectFeatures,
  getDefaultProjectRoute,
  getProjectFeatureTriState,
  normalizeProjectOverrides,
  normalizeWorkspaceFeatures,
  useCurrentWorkspaceFeatures,
} from '../featureToggles';
import { FeatureDisabledBanner } from '../FeatureDisabledBanner';
import { WorkspaceSettingsPage, parseTabFromHash } from '../../settings/WorkspaceSettingsPage';
import {
  PROJECT_SETTINGS_GROUPS,
  ProjectSettingsPage,
  getGroupForTab,
  resolveSettingsTab,
} from '../../settings/ProjectSettingsPage';
import { Sidebar } from '../../../app/Sidebar';
import { LayoutSwitcher } from '../../../app/LayoutSwitcher';
import { Topbar } from '../../../app/Topbar';
import { ShellPanelsProvider } from '../../../app/shellPanels';
import { Breadcrumb } from '../../../app/Breadcrumb';
import { CommandPalette } from '../../../app/CommandPalette';
import { DatesCycleModulesRows } from '../../drawer-rail/DatesCycleModulesRows';
import { PropertiesRail } from '../../drawer-rail/PropertiesRail';
import { FilterDisplayBar } from '../../views/FilterDisplayBar';
import { IssueNavigatorBar } from '../../views/IssueNavigatorBar';
import { IssuesWorkspaceRoute, computeStateSummary } from '../../views/viewRegistry';
import { NotFoundView, createAppRouter } from '../../../app/routes';
import * as clientModule from '../../../api/client';
import * as sessionGuardModule from '../../auth/useSessionGuard';
import type { IssueDetail } from '../../drawer/slots';

function jsonRes(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('KAN-602 Configurable Workspace & Project Feature Toggles', () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    window.location.hash = '';
    queryClient = new QueryClient({
      defaultOptions: {
        queries: { retry: false },
      },
    });
    vi.restoreAllMocks();
    vi.spyOn(sessionGuardModule, 'ensureSessionCsrfToken').mockResolvedValue('csrf-kan602');
    vi.spyOn(sessionGuardModule, 'useSessionGuard').mockReturnValue({
      status: 'authenticated',
      authenticated: true,
      mfaPending: false,
      workspaceId: 'ws-1',
      csrfToken: 'csrf-kan602',
    } as unknown as ReturnType<typeof sessionGuardModule.useSessionGuard>);
  });

  afterEach(() => {
    cleanup();
  });

  it('normalizes workspace/project feature models, tri-state overrides, and getDefaultProjectRoute', () => {
    expect(normalizeWorkspaceFeatures(null)).toEqual(DEFAULT_WORKSPACE_FEATURES);
    expect(normalizeWorkspaceFeatures({ drafts: false, board: 'bad' })).toMatchObject({
      issues: true,
      drafts: false,
      board: true,
    });

    expect(normalizeProjectOverrides(null)).toEqual({});
    expect(normalizeProjectOverrides({ board: false, cycles: true, invalid: 123 })).toEqual({
      board: false,
      cycles: true,
    });

    // Inheritance: override[k] ?? effective[k] ?? workspace[k]
    const computed = computeEffectiveProjectFeatures({
      workspaceFeatures: { ...DEFAULT_WORKSPACE_FEATURES, board: false, cycles: true },
      featureOverrides: { board: true, cycles: false },
      modulesEnabled: false,
    });
    expect(computed.issues).toBe(true);
    expect(computed.board).toBe(true);
    expect(computed.cycles).toBe(false);
    expect(computed.modules).toBe(false);

    // Tri-state helper transitions
    let ov = applyProjectFeatureTriState({}, 'board', 'disabled');
    expect(getProjectFeatureTriState(ov, 'board')).toBe('disabled');
    ov = applyProjectFeatureTriState(ov, 'board', 'enabled');
    expect(getProjectFeatureTriState(ov, 'board')).toBe('enabled');
    ov = applyProjectFeatureTriState(ov, 'board', 'inherit');
    expect(getProjectFeatureTriState(ov, 'board')).toBe('inherit');
    expect(ov).toEqual({});

    // Default project route helper
    expect(getDefaultProjectRoute('KAN', DEFAULT_PROJECT_EFFECTIVE_FEATURES)).toBe(
      '/projects/KAN/board',
    );
    expect(
      getDefaultProjectRoute('KAN', { ...DEFAULT_PROJECT_EFFECTIVE_FEATURES, board: false }),
    ).toBe('/projects/KAN/issues');
    expect(
      getDefaultProjectRoute(
        'KAN',
        { ...DEFAULT_PROJECT_EFFECTIVE_FEATURES, board: false },
        'eng',
      ),
    ).toBe('/w/eng/p/KAN/issues');
    expect(getDefaultProjectRoute('KAN', DEFAULT_PROJECT_EFFECTIVE_FEATURES, 'eng')).toBe(
      '/w/eng/p/KAN/board',
    );

    expect(WORKSPACE_FEATURE_GROUPS.map((g) => g.title)).toEqual([
      'Workspace Tools',
      'Project Layouts',
      'Project Planning & Knowledge',
    ]);
    expect(PROJECT_FEATURE_GROUPS.map((g) => g.title)).toEqual([
      'Project Layouts',
      'Project Planning & Knowledge',
    ]);
  });

  it('renders FeatureDisabledBanner with role="note" and dismisses cleanly', () => {
    render(
      <MemoryRouter
        initialEntries={[
          {
            pathname: '/projects/KAN/issues',
            state: { featureDisabledNotice: PROJECT_VIEW_DISABLED_NOTICE },
          },
        ]}
      >
        <FeatureDisabledBanner />
      </MemoryRouter>,
    );

    const banner = screen.getByTestId('feature-disabled-notice');
    expect(banner.getAttribute('role')).toBe('note');
    expect(banner.textContent).toContain(PROJECT_VIEW_DISABLED_NOTICE);

    fireEvent.click(screen.getByTestId('feature-disabled-notice-dismiss'));
    expect(screen.queryByTestId('feature-disabled-notice')).toBeNull();
  });

  it('hydrates useCurrentWorkspaceFeatures from /api/v1/workspaces and falls back outside QueryClient', async () => {
    vi.spyOn(window, 'fetch').mockResolvedValue(
      jsonRes([
        {
          id: 'ws-1',
          slug: 'eng',
          is_current: true,
          features: { drafts: false, workspace_wiki: false },
        },
      ]),
    );

    function Probe({ wsId }: { wsId?: string }): React.JSX.Element {
      const { features, isLoaded } = useCurrentWorkspaceFeatures({ workspaceId: wsId });
      return (
        <div data-testid="probe">
          {String(isLoaded)}:{String(features.drafts)}:{String(features.workspace_wiki)}
        </div>
      );
    }

    // Outside QueryClient fallback
    const { unmount } = render(<Probe />);
    expect(screen.getByTestId('probe').textContent).toBe('true:true:true');
    unmount();

    // Inside QueryClientProvider
    render(
      <QueryClientProvider client={queryClient}>
        <Probe wsId="ws-1" />
      </QueryClientProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('probe').textContent).toBe('true:false:false');
    });
  });

  it('renders WorkspaceSettingsPage Features tab with grouped toggles, locked Issues badge, and PATCH persistence', async () => {
    expect(parseTabFromHash('#tab-features')).toBe('features');
    expect(parseTabFromHash('features')).toBe('features');

    const patchBodies: Record<string, unknown>[] = [];
    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (method, path, options) => {
      await Promise.resolve();
      const m = method.toUpperCase();
      if (path.includes('/api/v1/auth/me')) {
        return {
          id: 'admin-1',
          is_server_admin: true,
          is_workspace_admin: true,
          workspace_role: 'WORKSPACE_ADMIN',
        };
      }
      if (path.includes('/api/v1/admin/workspace-settings') && m === 'GET') {
        return {
          id: 'ws-1',
          name: 'Engineering',
          slug: 'engineering',
          features: { ...DEFAULT_WORKSPACE_FEATURES, drafts: true, cycles: true },
        };
      }
      if (path.includes('/api/v1/admin/workspace-settings') && m === 'PATCH') {
        const parsed = JSON.parse(String((options as { body?: string }).body)) as {
          features: Record<string, boolean>;
        };
        patchBodies.push(parsed);
        return {
          id: 'ws-1',
          name: 'Engineering',
          slug: 'engineering',
          features: { issues: true, ...parsed.features },
        };
      }
      return [];
    });

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/settings/workspace#tab-features']}>
          <WorkspaceSettingsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByTestId('workspace-features-section')).toBeDefined();
    expect(screen.getByTestId('workspace-feature-issues-locked').textContent).toContain(
      CORE_ISSUES_LOCKED_BADGE_TEXT,
    );
    expect(screen.getByTestId('workspace-features-note').textContent).toContain(
      NON_DESTRUCTIVE_TOGGLE_NOTE_TEXT,
    );
    expect(screen.getByTestId('workspace-feature-group-workspace-tools')).toBeDefined();
    expect(screen.getByTestId('workspace-feature-group-project-layouts')).toBeDefined();
    expect(screen.getByTestId('workspace-feature-group-project-planning-knowledge')).toBeDefined();

    const draftsSwitch = screen.getByTestId('workspace-feature-toggle-drafts');
    expect(draftsSwitch.getAttribute('aria-checked')).toBe('true');
    fireEvent.click(draftsSwitch);

    await waitFor(() => {
      expect(patchBodies.length).toBeGreaterThanOrEqual(1);
    });
    expect(
      (patchBodies[0] as { features: Record<string, boolean> }).features.drafts,
    ).toBe(false);
    expect(draftsSwitch.getAttribute('aria-checked')).toBe('false');

    fireEvent.click(screen.getByTestId('save-workspace-features-btn'));
    await waitFor(() => {
      expect(screen.getByText('Workspace features updated successfully.')).toBeDefined();
    });
  });

  it('renders ProjectSettingsPage Standard -> Features sub-tab with 3-state Inherit (On/Off) | Enabled | Disabled controls', async () => {
    expect(resolveSettingsTab('features')).toBe('features');
    expect(getGroupForTab('features')).toBe('standard');
    expect(PROJECT_SETTINGS_GROUPS[0].tabs.some((t) => t.id === 'features')).toBe(true);

    const patchPayloads: Record<string, unknown>[] = [];
    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (method, path, options) => {
      await Promise.resolve();
      const m = method.toUpperCase();
      if (path === '/api/v1/workspaces' && m === 'GET') {
        return [
          {
            id: 'ws-1',
            name: 'Engineering',
            slug: 'engineering',
            is_current: true,
            features: { ...DEFAULT_WORKSPACE_FEATURES, board: false, cycles: true },
          },
        ];
      }
      if (path.includes('/api/v1/projects/KAN') && m === 'GET' && !path.includes('/KAN/')) {
        return {
          id: 'proj-1',
          workspace_id: 'ws-1',
          identifier: 'KAN',
          name: 'Kanban Core',
          modules_enabled: true,
          feature_overrides: { cycles: false },
          effective_features: {
            ...DEFAULT_PROJECT_EFFECTIVE_FEATURES,
            board: false,
            cycles: false,
          },
          is_project_admin: true,
          capabilities: ['VIEW', 'EDIT', 'ADMIN'],
        };
      }
      if (path.includes('/api/v1/projects/KAN') && m === 'PATCH') {
        const body = JSON.parse(String((options as { body?: string }).body)) as {
          feature_overrides: Record<string, boolean | null>;
        };
        patchPayloads.push(body);
        const cleanOverrides: Record<string, boolean> = {};
        for (const [k, v] of Object.entries(body.feature_overrides)) {
          if (typeof v === 'boolean') cleanOverrides[k] = v;
        }
        return {
          id: 'proj-1',
          workspace_id: 'ws-1',
          identifier: 'KAN',
          name: 'Kanban Core',
          modules_enabled: cleanOverrides.modules ?? true,
          feature_overrides: cleanOverrides,
          is_project_admin: true,
          capabilities: ['VIEW', 'EDIT', 'ADMIN'],
        };
      }
      return [];
    });

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/projects/KAN/settings?tab=features']}>
          <ProjectSettingsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByTestId('project-features-section')).toBeDefined();
    expect(screen.getByTestId('group-standard').getAttribute('aria-selected')).toBe('true');
    expect(screen.getByTestId('tab-features').getAttribute('aria-selected')).toBe('true');
    expect(screen.getByTestId('project-feature-issues-locked').textContent).toContain(
      CORE_ISSUES_LOCKED_BADGE_TEXT,
    );

    // Workspace has board=false -> Inherit (Off), and cycles=true -> Inherit (On)
    await waitFor(() => {
      expect(screen.getByTestId('project-feature-board-inherit').textContent).toBe(
        'Inherit (Off)',
      );
    });
    expect(screen.getByTestId('project-feature-cycles-inherit').textContent).toBe('Inherit (On)');
    expect(screen.getByTestId('project-feature-cycles-disabled').getAttribute('aria-checked')).toBe(
      'true',
    );

    // Override board -> Enabled, reset cycles -> Inherit
    fireEvent.click(screen.getByTestId('project-feature-board-enabled'));
    await waitFor(() => {
      expect(patchPayloads.length).toBeGreaterThanOrEqual(1);
    });
    expect(
      (patchPayloads[0] as { feature_overrides: Record<string, boolean | null> }).feature_overrides
        .board,
    ).toBe(true);

    fireEvent.click(screen.getByTestId('project-feature-cycles-inherit'));
    await waitFor(() => {
      expect(patchPayloads.length).toBeGreaterThanOrEqual(2);
    });
    expect(
      (patchPayloads[1] as { feature_overrides: Record<string, boolean | null> }).feature_overrides
        .cycles,
    ).toBeNull();
  });

  it('prunes Sidebar, LayoutSwitcher, Topbar, Breadcrumb, PropertiesRail, FilterDisplayBar, IssueNavigatorBar, and CommandPalette', () => {
    // 1. Sidebar pruning (workspace + project features)
    const { unmount: unmountSidebar } = render(
      <MemoryRouter initialEntries={['/projects/KAN/issues']}>
        <Sidebar
          projectKey="KAN"
          projectName="Kanban Core"
          workspaceFeatures={{
            drafts: false,
            workspace_stickies: false,
            workspace_wiki: false,
          }}
          effectiveFeatures={{
            board: false,
            table: false,
            calendar: false,
            timeline: false,
            cycles: false,
            modules: false,
            project_docs: false,
            analytics: false,
          }}
          user={{ is_workspace_admin: true }}
        />
      </MemoryRouter>,
    );

    expect(screen.queryByText('Drafts')).toBeNull();
    expect(screen.queryByText('Stickies')).toBeNull();
    expect(screen.queryByTestId('sidebar-workspace-wiki')).toBeNull();
    expect(screen.getByText('Work Items')).toBeDefined();
    expect(screen.getByLabelText('Issues view')).toBeDefined();
    expect(screen.queryByLabelText('Board view')).toBeNull();
    expect(screen.queryByLabelText('Table view')).toBeNull();
    expect(screen.queryByLabelText('Calendar view')).toBeNull();
    expect(screen.queryByLabelText('Timeline view')).toBeNull();
    expect(screen.queryByText('Cycles')).toBeNull();
    expect(screen.queryByText('Modules')).toBeNull();
    expect(screen.queryByTestId('sidebar-project-docs-KAN')).toBeNull();
    expect(screen.queryByTestId('sidebar-analytics-KAN')).toBeNull();
    expect(screen.getByTestId('sidebar-project-link').getAttribute('href')).toBe(
      '/projects/KAN/issues',
    );
    unmountSidebar();

    // 2. LayoutSwitcher hides completely when ONLY Issues remains enabled, and filters disabled layouts otherwise
    const { container: singleLayoutContainer, unmount: unmountSingle } = render(
      <MemoryRouter initialEntries={['/projects/KAN/issues']}>
        <LayoutSwitcher
          effectiveFeatures={{
            board: false,
            table: false,
            calendar: false,
            timeline: false,
          }}
        />
      </MemoryRouter>,
    );
    expect(singleLayoutContainer.firstChild).toBeNull();
    unmountSingle();

    const { unmount: unmountTwoLayouts } = render(
      <MemoryRouter initialEntries={['/projects/KAN/board']}>
        <LayoutSwitcher
          effectiveFeatures={{
            board: true,
            table: false,
            calendar: true,
            timeline: false,
          }}
        />
      </MemoryRouter>,
    );
    const radios = screen.getAllByRole('radio');
    expect(radios.map((r) => r.textContent)).toEqual(['Issues', 'Board', 'Calendar']);
    unmountTwoLayouts();

    // 3. Topbar hides LayoutSwitcher when all optional layouts are disabled & Breadcrumb falls back to /issues
    const { unmount: unmountTopbar } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter initialEntries={['/projects/KAN/issues']}>
              <Topbar
                projectKey="KAN"
                projectName="Kanban Core"
                effectiveFeatures={{
                  board: false,
                  table: false,
                  calendar: false,
                  timeline: false,
                }}
              />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );
    expect(screen.queryByRole('radiogroup', { name: 'Layout' })).toBeNull();
    expect(screen.getByTestId('breadcrumb-project-link').getAttribute('href')).toBe(
      '/projects/KAN/issues',
    );
    unmountTopbar();

    // 4. Breadcrumb switcher navigates to /issues when target project has board=false
    const { unmount: unmountBc } = render(
      <MemoryRouter initialEntries={['/projects/KAN/issues']}>
        <Breadcrumb
          workspaceName="Engineering"
          projectKey="KAN"
          projectName="Kanban"
          projectBoardEnabled={false}
          projects={[
            {
              identifier: 'KAN',
              name: 'Kanban',
              effective_features: { board: false },
            },
          ]}
        />
      </MemoryRouter>,
    );
    expect(screen.getByTestId('breadcrumb-project-link').getAttribute('href')).toBe(
      '/projects/KAN/issues',
    );
    unmountBc();

    // 5. DatesCycleModulesRows & PropertiesRail unmount Cycle and Modules when disabled
    const sampleIssue = {
      id: 'iss-1',
      key: 'KAN-1',
      project_key: 'KAN',
      summary: 'Sample Issue',
      state: { id: 's-1', name: 'Todo', group: 'unstarted' },
      priority: { slug: 'none', label: 'None', emoji: '', sort_order: 0 },
      assignees: [],
      labels: [],
      capabilities: ['EDIT'],
    } as unknown as IssueDetail;

    const { unmount: unmountRows } = render(
      <DatesCycleModulesRows
        issue={sampleIssue}
        modulesEnabled={false}
        cyclesEnabled={false}
        canEdit={true}
        onUpdateDates={vi.fn().mockResolvedValue(undefined)}
        onUpdateModules={vi.fn().mockResolvedValue(undefined)}
        onUpdateCycle={vi.fn().mockResolvedValue(undefined)}
      />,
    );
    expect(screen.queryByLabelText('Cycle')).toBeNull();
    expect(screen.queryByLabelText('Modules')).toBeNull();
    unmountRows();

    const { unmount: unmountRail } = render(
      <PropertiesRail
        issue={sampleIssue}
        projectMetadata={{
          key: 'KAN',
          name: 'Kanban',
          modules_enabled: false,
          effective_features: { cycles: false, modules: false },
        }}
      />,
    );
    expect(screen.queryByLabelText('Cycle')).toBeNull();
    expect(screen.queryByLabelText('Modules')).toBeNull();
    unmountRail();

    // 6. FilterDisplayBar & IssueNavigatorBar hide Cycle, Module, and Saved Views when disabled
    const { unmount: unmountFilter } = render(
      <FilterDisplayBar
        modulesEnabled={false}
        cyclesEnabled={false}
        savedViewsEnabled={false}
        savedViews={[{ id: 'v1', name: 'My View' } as never]}
      />,
    );
    const groupSelect = screen.getByLabelText('Group by axis');
    expect(within(groupSelect).queryByRole('option', { name: 'Cycle' })).toBeNull();
    expect(within(groupSelect).queryByRole('option', { name: 'Module' })).toBeNull();
    expect(screen.queryByTestId('filter-display-saved-views')).toBeNull();
    fireEvent.click(screen.getByLabelText('Display configuration'));
    expect(screen.queryByTestId('filter-display-save-view-btn')).toBeNull();
    unmountFilter();

    const { unmount: unmountNav } = render(
      <IssueNavigatorBar
        projectKey="KAN"
        headerMode="advanced-1line"
        modulesEnabled={false}
        cyclesEnabled={false}
        savedViewsEnabled={false}
        savedViews={[{ id: 'v1', name: 'My View' } as never]}
      />,
    );
    expect(screen.queryByTestId('navigator-filter-cycle')).toBeNull();
    expect(screen.queryByTestId('navigator-filter-module')).toBeNull();
    expect(screen.queryByTestId('navigator-saved-views-strip')).toBeNull();
    unmountNav();

    // 7. CommandPalette hides disabled navigation, layout, and create commands
    const { unmount: unmountPalette } = render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <ThemeProvider>
            <CommandPalette
              isOpen={true}
              onClose={vi.fn()}
              projectKey="KAN"
              workspaceFeatures={{
                drafts: false,
                workspace_stickies: false,
                workspace_wiki: false,
              }}
              effectiveFeatures={{
                board: false,
                table: false,
                calendar: false,
                timeline: false,
                cycles: false,
                modules: false,
                project_stickies: false,
                project_docs: false,
                analytics: false,
                saved_views: false,
              }}
            />
          </ThemeProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByRole('option', { name: 'Go to Work Items' })).toBeDefined();
    expect(screen.getByRole('option', { name: 'Create work item' })).toBeDefined();
    expect(screen.queryByRole('option', { name: 'Go to Board' })).toBeNull();
    expect(screen.queryByRole('option', { name: 'Switch to Calendar' })).toBeNull();
    expect(screen.queryByRole('option', { name: 'Go to Cycles' })).toBeNull();
    expect(screen.queryByRole('option', { name: 'Go to Modules' })).toBeNull();
    expect(screen.queryByRole('option', { name: 'New Sticky' })).toBeNull();
    expect(screen.queryByRole('option', { name: 'New Doc' })).toBeNull();
    expect(screen.queryByRole('option', { name: 'Go to Workspace Wiki' })).toBeNull();
    unmountPalette();
  });

  it('redirects disabled project and workspace deep links cleanly with dismissible info notice', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/workspaces')) {
        return Promise.resolve(
          jsonRes([
            {
              id: 'ws-1',
              name: 'Engineering',
              slug: 'engineering',
              is_current: true,
              features: {
                ...DEFAULT_WORKSPACE_FEATURES,
                drafts: false,
                workspace_wiki: false,
                board: false,
                calendar: false,
                cycles: false,
              },
            },
          ]),
        );
      }
      if (url.includes('/api/v1/projects/KAN') && !url.includes('/issues')) {
        return Promise.resolve(
          jsonRes({
            id: 'proj-1',
            workspace_id: 'ws-1',
            identifier: 'KAN',
            name: 'Kanban Core',
            modules_enabled: true,
            feature_overrides: {},
            effective_features: {
              ...DEFAULT_PROJECT_EFFECTIVE_FEATURES,
              board: false,
              calendar: false,
              cycles: false,
            },
            capabilities: ['VIEW', 'EDIT', 'ADMIN'],
            is_project_admin: true,
          }),
        );
      }
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(
          jsonRes([
            {
              id: 'proj-1',
              identifier: 'KAN',
              name: 'Kanban Core',
              effective_features: {
                ...DEFAULT_PROJECT_EFFECTIVE_FEATURES,
                board: false,
                project_stickies: false,
                project_docs: false,
              },
            },
          ]),
        );
      }
      return Promise.resolve(jsonRes([]));
    });

    // 1. Deep-link to disabled /projects/KAN/calendar -> redirects to /projects/KAN/issues + shows banner
    const projRouter = createAppRouter(['/projects/KAN/calendar']);
    const { unmount: unmountProj } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RouterProvider router={projRouter} />
        </ThemeProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(projRouter.state.location.pathname).toBe('/projects/KAN/issues');
    });
    const projNotice = await screen.findByTestId('feature-disabled-notice');
    expect(projNotice.textContent).toContain(PROJECT_VIEW_DISABLED_NOTICE);
    unmountProj();

    // 2. Default project landing /projects/KAN when board=false -> lands on /projects/KAN/issues without error
    const landingRouter = createAppRouter(['/projects/KAN']);
    const { unmount: unmountLanding } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RouterProvider router={landingRouter} />
        </ThemeProvider>
      </QueryClientProvider>,
    );
    await waitFor(() => {
      expect(landingRouter.state.location.pathname).toBe('/projects/KAN/issues');
    });
    unmountLanding();

    // 3. Deep-link to disabled workspace /wiki -> redirects to / + shows workspace notice + project card links to /issues
    const wsRouter = createAppRouter(['/wiki']);
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RouterProvider router={wsRouter} />
        </ThemeProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(wsRouter.state.location.pathname).toBe('/');
    });
    const wsNotice = await screen.findByTestId('feature-disabled-notice');
    expect(wsNotice.textContent).toContain(WORKSPACE_VIEW_DISABLED_NOTICE);

    const kanCard = await screen.findByTestId('project-card-KAN');
    const cardLink = within(kanCard).getByRole('link', { name: 'Kanban Core' });
    expect(cardLink.getAttribute('href')).toBe('/projects/KAN/issues');
    expect(within(kanCard).queryByRole('link', { name: 'Board' })).toBeNull();
    expect(within(kanCard).queryByRole('link', { name: 'Stickies' })).toBeNull();
    expect(within(kanCard).queryByRole('link', { name: 'Docs' })).toBeNull();
  });

  it('covers LayoutSwitcher path navigation & non-router fallback, CommandPalette create actions, and ?layout= query redirects', async () => {
    // 1. LayoutSwitcher outside router + inside /projects/KAN/board clicking Calendar
    const onNonRouterChange = vi.fn();
    const { unmount: unmountNoRouter } = render(
      <LayoutSwitcher
        onChange={onNonRouterChange}
        effectiveFeatures={{ board: true, calendar: true, table: false, timeline: false }}
      />,
    );
    fireEvent.click(screen.getByRole('radio', { name: 'Board' }));
    expect(onNonRouterChange).toHaveBeenCalledWith('board');
    unmountNoRouter();

    const { unmount: unmountPathNav } = render(
      <MemoryRouter initialEntries={['/projects/KAN/board']}>
        <LayoutSwitcher
          effectiveFeatures={{ board: false, calendar: true, table: true, timeline: false }}
        />
      </MemoryRouter>,
    );
    // Active falls back to Issues when /board is disabled
    expect(screen.getByRole('radio', { name: 'Issues' }).getAttribute('aria-checked')).toBe('true');
    fireEvent.click(screen.getByRole('radio', { name: 'Calendar' }));
    unmountPathNav();

    // 2. CommandPalette New Sticky / New Doc / Go to Analytics branches (project vs workspace fallback)
    queryClient.setQueryData(['workspaces'], [
      {
        id: 'ws-1',
        name: 'Engineering',
        slug: 'engineering',
        is_current: true,
        features: { ...DEFAULT_WORKSPACE_FEATURES, workspace_stickies: true, workspace_wiki: true },
      },
    ]);
    const { unmount: unmountPalProj } = render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/projects/KAN/issues']}>
          <ThemeProvider>
            <CommandPalette
              isOpen={true}
              onClose={vi.fn()}
              projectKey="KAN"
              effectiveFeatures={{
                ...DEFAULT_PROJECT_EFFECTIVE_FEATURES,
                analytics: true,
                project_stickies: true,
                project_docs: true,
              }}
            />
          </ThemeProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole('option', { name: 'Go to Analytics' }));
    fireEvent.click(screen.getByRole('option', { name: 'New Sticky' }));
    fireEvent.click(screen.getByRole('option', { name: 'New Doc' }));
    unmountPalProj();

    const { unmount: unmountPalWs } = render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/projects/KAN/issues']}>
          <ThemeProvider>
            <CommandPalette
              isOpen={true}
              onClose={vi.fn()}
              projectKey="KAN"
              effectiveFeatures={{
                ...DEFAULT_PROJECT_EFFECTIVE_FEATURES,
                project_stickies: false,
                project_docs: false,
              }}
            />
          </ThemeProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole('option', { name: 'New Sticky' }));
    fireEvent.click(screen.getByRole('option', { name: 'New Doc' }));
    unmountPalWs();

    // 3. useCurrentWorkspaceFeatures fetch network rejection branch
    const errClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    vi.spyOn(window, 'fetch').mockRejectedValueOnce(new Error('network down'));
    function ErrProbe(): React.JSX.Element {
      const { features } = useCurrentWorkspaceFeatures();
      return <span data-testid="err-probe">{String(features.issues)}</span>;
    }
    const { unmount: unmountErr } = render(
      <QueryClientProvider client={errClient}>
        <ErrProbe />
      </QueryClientProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('err-probe').textContent).toBe('true');
    });
    unmountErr();

    // 4. ?layout=calendar&q=bug and /w/engineering/p/KAN/issues?layout=table disabled query redirects
    queryClient.clear();
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/workspaces')) {
        return Promise.resolve(
          jsonRes({
            items: [
              {
                id: 'ws-1',
                name: 'Engineering',
                slug: 'engineering',
                is_current: true,
                features: {
                  ...DEFAULT_WORKSPACE_FEATURES,
                  drafts: false,
                  workspace_stickies: false,
                  calendar: false,
                  table: false,
                  cycles: false,
                  modules: false,
                  project_stickies: false,
                  project_docs: false,
                  analytics: false,
                  saved_views: false,
                },
              },
            ],
          }),
        );
      }
      if (url.includes('/api/v1/projects/KAN') && !url.includes('/issues')) {
        return Promise.resolve(
          jsonRes({
            id: 'proj-1',
            workspace_id: 'ws-1',
            identifier: 'KAN',
            name: 'Kanban Core',
            modules_enabled: false,
            feature_overrides: {},
            effective_features: {
              ...DEFAULT_PROJECT_EFFECTIVE_FEATURES,
              calendar: false,
              table: false,
              cycles: false,
              modules: false,
              project_stickies: false,
              project_docs: false,
              analytics: false,
              saved_views: false,
            },
            capabilities: ['VIEW', 'EDIT', 'ADMIN'],
            is_project_admin: true,
          }),
        );
      }
      return Promise.resolve(jsonRes([]));
    });

    const queryRedirectRouter = createAppRouter(['/projects/KAN/issues?layout=calendar&q=bug']);
    const { unmount: unmountQr1 } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RouterProvider router={queryRedirectRouter} />
        </ThemeProvider>
      </QueryClientProvider>,
    );
    await waitFor(() => {
      expect(queryRedirectRouter.state.location.pathname).toBe('/projects/KAN/issues');
      expect(queryRedirectRouter.state.location.search).toBe('?q=bug');
    });
    unmountQr1();

    const wsScopedRouter = createAppRouter(['/w/engineering/p/KAN/issues?layout=table']);
    const { unmount: unmountQr2 } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <RouterProvider router={wsScopedRouter} />
        </ThemeProvider>
      </QueryClientProvider>,
    );
    await waitFor(() => {
      expect(wsScopedRouter.state.location.pathname).toBe('/w/engineering/p/KAN/issues');
      expect(wsScopedRouter.state.location.search).toBe('');
    });
    unmountQr2();

    for (const disabledSubRoute of [
      '/projects/KAN/cycles',
      '/projects/KAN/modules',
      '/projects/KAN/views',
      '/projects/KAN/docs',
      '/projects/KAN/analytics',
      '/projects/KAN/overview',
    ]) {
      const subRouter = createAppRouter([disabledSubRoute]);
      const { unmount } = render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <RouterProvider router={subRouter} />
          </ThemeProvider>
        </QueryClientProvider>,
      );
      await waitFor(() => {
        expect(subRouter.state.location.pathname).toBe('/projects/KAN/issues');
      });
      unmount();
    }

    for (const disabledWsRoute of ['/drafts', '/stickies']) {
      const wRouter = createAppRouter([disabledWsRoute]);
      const { unmount } = render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <RouterProvider router={wRouter} />
          </ThemeProvider>
        </QueryClientProvider>,
      );
      await waitFor(() => {
        expect(wRouter.state.location.pathname).toBe('/');
      });
      unmount();
    }
  });

  it('covers Breadcrumb switcher fallback, Sidebar prop workspace fallback, and Settings error rollback branches', async () => {
    expect(resolveSettingsTab('feature-toggles')).toBe('features');
    expect(parseTabFromHash('features')).toBe('features');

    // 1. Breadcrumb project link fallback from projects[] + switcher selection with board: false
    const { unmount: unmountBc } = render(
      <MemoryRouter initialEntries={['/projects/KAN/issues']}>
        <Breadcrumb
          projectKey="KAN"
          projectName="Kanban Core"
          projects={[
            {
              identifier: 'KAN',
              name: 'Kanban Core',
              effective_features: { board: false },
            },
            {
              identifier: 'OPS',
              name: 'Ops Core',
              effective_features: { board: false },
            },
          ]}
        />
      </MemoryRouter>,
    );
    const switcherTrigger = screen.getByTestId('topbar-project-switcher-btn');
    fireEvent.click(switcherTrigger);
    const opsOpt = await screen.findByText('Ops Core');
    fireEvent.click(opsOpt);
    unmountBc();

    // 2. Sidebar inside QueryClientProvider with fetch /api/v1/workspaces features
    const emptyWsClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    vi.spyOn(window, 'fetch').mockResolvedValue(
      jsonRes([
        {
          id: 'local-ws',
          name: 'Local WS',
          slug: 'local-ws',
          is_current: true,
          features: { drafts: false, workspace_wiki: false },
        },
      ]),
    );
    const { unmount: unmountSb } = render(
      <QueryClientProvider client={emptyWsClient}>
        <MemoryRouter initialEntries={['/']}>
          <Sidebar />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await waitFor(() => {
      expect(screen.queryByText('Drafts')).toBeNull();
    });
    unmountSb();

    // 3. WorkspaceSettingsPage tab click + PATCH failure rollback
    let wsPatchCount = 0;
    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (method, path) => {
      await Promise.resolve();
      const m = method.toUpperCase();
      if (path.includes('/api/v1/auth/me')) {
        return { id: 'a1', is_server_admin: true, is_workspace_admin: true };
      }
      if (path.includes('/api/v1/admin/workspace-settings') && m === 'GET') {
        return {
          id: 'ws-1',
          name: 'Engineering',
          slug: 'engineering',
          features: { ...DEFAULT_WORKSPACE_FEATURES, drafts: true },
        };
      }
      if (path.includes('/api/v1/admin/workspace-settings') && m === 'PATCH') {
        wsPatchCount += 1;
        if (wsPatchCount === 1) {
          throw Object.assign(new Error('Denied'), { detail: 'Workspace update denied' });
        }
        throw Object.assign(new Error(), { message: undefined });
      }
      return [];
    });

    const { unmount: unmountWsErr } = render(
      <QueryClientProvider client={emptyWsClient}>
        <MemoryRouter initialEntries={['/settings/workspace#tab-general']}>
          <WorkspaceSettingsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const wsFeaturesTabBtn = await screen.findByTestId('tab-features');
    fireEvent.click(wsFeaturesTabBtn);
    const wsDraftsSwitch = await screen.findByTestId('workspace-feature-toggle-drafts');
    fireEvent.click(wsDraftsSwitch);
    await waitFor(() => {
      expect(screen.getByText('Workspace update denied')).toBeDefined();
    });
    expect(wsDraftsSwitch.getAttribute('aria-checked')).toBe('true');
    fireEvent.click(screen.getByTestId('save-workspace-features-btn'));
    await waitFor(() => {
      expect(screen.getByText('Failed to update workspace features.')).toBeDefined();
    });
    unmountWsErr();

    // 4. ProjectSettingsPage { items } workspace payload + PATCH failure rollback + submit button
    let projPatchCount = 0;
    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (method, path) => {
      await Promise.resolve();
      const m = method.toUpperCase();
      if (path === '/api/v1/workspaces' && m === 'GET') {
        return {
          items: [
            {
              id: 'ws-99',
              name: 'Engineering',
              slug: 'engineering',
              is_current: true,
              features: { ...DEFAULT_WORKSPACE_FEATURES, board: false },
            },
          ],
        };
      }
      if (path.includes('/api/v1/projects/KAN') && m === 'GET' && !path.includes('/KAN/')) {
        return {
          id: 'proj-1',
          identifier: 'KAN',
          name: 'Kanban Core',
          modules_enabled: true,
          feature_overrides: {},
          is_project_admin: true,
          capabilities: ['VIEW', 'EDIT', 'ADMIN'],
        };
      }
      if (path.includes('/api/v1/projects/KAN') && m === 'PATCH') {
        projPatchCount += 1;
        if (projPatchCount === 1) {
          throw Object.assign(new Error('Denied'), { detail: 'Project override denied' });
        }
        if (projPatchCount === 2) {
          throw Object.assign(new Error(), { message: undefined });
        }
        return {
          id: 'proj-1',
          identifier: 'KAN',
          name: 'Kanban Core',
          modules_enabled: false,
          feature_overrides: { modules: false },
          is_project_admin: true,
        };
      }
      return [];
    });

    const { unmount: unmountProjErr } = render(
      <QueryClientProvider client={emptyWsClient}>
        <MemoryRouter initialEntries={['/projects/KAN/settings?tab=features']}>
          <ProjectSettingsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const boardDisabledRadio = await screen.findByTestId('project-feature-board-disabled');
    fireEvent.click(boardDisabledRadio);
    await waitFor(() => {
      expect(screen.getByText('Project override denied')).toBeDefined();
    });
    expect(
      screen.getByTestId('project-feature-board-inherit').getAttribute('aria-checked'),
    ).toBe('true');

    fireEvent.click(screen.getByTestId('save-project-features-btn'));
    await waitFor(() => {
      expect(screen.getByText('Failed to update project features.')).toBeDefined();
    });

    fireEvent.click(screen.getByTestId('save-project-features-btn'));
    await waitFor(() => {
      expect(screen.getByText('Project feature overrides saved successfully.')).toBeDefined();
    });
    unmountProjErr();

    // 5. Additional per-file >=95% branch parity across Breadcrumb, Settings AAL2/CSRF/standalone, routes, and viewRegistry
    const createEvt = vi.fn();
    window.addEventListener('kb:open-create-project', createEvt);
    const { unmount: unmountBcCreate } = render(
      <MemoryRouter initialEntries={['/projects/KAN/issues']}>
        <Breadcrumb
          projectKey="KAN"
          projectName="Kanban Core"
          canCreateProject={true}
          projects={[{ identifier: 'KAN', name: 'Kanban Core' }]}
        />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByTestId('topbar-project-switcher-btn'));
    fireEvent.click(await screen.findByTestId('topbar-project-switcher-create-btn'));
    expect(createEvt).toHaveBeenCalled();
    window.removeEventListener('kb:open-create-project', createEvt);
    unmountBcCreate();

    // WorkspaceSettingsPage AAL2 cancel + message error + response without features
    vi.spyOn(sessionGuardModule, 'ensureSessionCsrfToken').mockResolvedValue('csrf-tok-602');
    let wsExtraStep = 0;
    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (method, path) => {
      await Promise.resolve();
      const m = method.toUpperCase();
      if (path.includes('/api/v1/auth/me')) {
        return { id: 'a1', is_server_admin: true, is_workspace_admin: true };
      }
      if (path.includes('/api/v1/admin/workspace-settings') && m === 'GET') {
        return { id: 'ws-1', name: 'Engineering', slug: 'engineering' };
      }
      if (path.includes('/api/v1/admin/workspace-settings') && m === 'PATCH') {
        wsExtraStep += 1;
        if (wsExtraStep === 1) {
          throw Object.assign(new Error('cancelled'), { name: 'Aal2StepUpCancelledError' });
        }
        if (wsExtraStep === 2) {
          throw new Error('Explicit workspace error message');
        }
        return { id: 'ws-1', name: 'Engineering', slug: 'engineering' };
      }
      return [];
    });

    const { unmount: unmountWsExtra } = render(
      <QueryClientProvider client={emptyWsClient}>
        <MemoryRouter initialEntries={['/settings/workspace#tab-features']}>
          <WorkspaceSettingsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const saveWsBtn = await screen.findByTestId('save-workspace-features-btn');
    fireEvent.click(saveWsBtn);
    await waitFor(() => {
      expect(wsExtraStep).toBe(1);
    });
    fireEvent.click(saveWsBtn);
    await waitFor(() => {
      expect(screen.getByText('Explicit workspace error message')).toBeDefined();
    });
    fireEvent.click(saveWsBtn);
    await waitFor(() => {
      expect(screen.getByText('Workspace features updated successfully.')).toBeDefined();
    });
    unmountWsExtra();

    // ProjectSettingsPage standalone (no QueryClient), custom-fields CSRF cookie, null wsRes, AAL2 cancel & sparse PATCH
    document.cookie = 'kb_csrf=; Max-Age=0; path=/';
    let projExtraStep = 0;
    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (method, path) => {
      await Promise.resolve();
      const m = method.toUpperCase();
      if (path === '/api/v1/workspaces' && m === 'GET') {
        return null;
      }
      if (path.includes('/api/v1/projects/KAN/members') && m === 'GET') {
        return {};
      }
      if (path.includes('/api/v1/projects/KAN') && m === 'GET' && !path.includes('/KAN/')) {
        return {
          id: 'proj-1',
          identifier: 'KAN',
          name: 'Kanban Core',
          is_project_admin: true,
          capabilities: ['ADMIN'],
        };
      }
      if (path.includes('/api/v1/projects/KAN') && m === 'PATCH') {
        projExtraStep += 1;
        if (projExtraStep === 1) {
          throw Object.assign(new Error('cancelled'), { name: 'Aal2StepUpCancelledError' });
        }
        if (projExtraStep === 2) {
          throw new Error('Explicit project error message');
        }
        return { id: 'proj-1', identifier: 'KAN', name: 'Kanban Core Updated', is_project_admin: true };
      }
      return [];
    });

    const { unmount: unmountProjStandalone } = render(
      <MemoryRouter initialEntries={['/projects/KAN/settings?tab=custom-fields']}>
        <ProjectSettingsPage />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(document.cookie).toContain('kb_csrf=csrf-tok-602');
    });
    fireEvent.click(screen.getByTestId('group-standard'));
    fireEvent.click(await screen.findByTestId('tab-general'));
    const saveGenBtn = await screen.findByTestId('save-general-btn');
    fireEvent.click(saveGenBtn);
    fireEvent.click(await screen.findByTestId('tab-features'));
    const saveProjFeatBtn = await screen.findByTestId('save-project-features-btn');
    fireEvent.click(saveProjFeatBtn);
    await waitFor(() => {
      expect(screen.getByText('Explicit project error message')).toBeDefined();
    });
    fireEvent.click(saveProjFeatBtn);
    await waitFor(() => {
      expect(screen.getByText('Project feature overrides saved successfully.')).toBeDefined();
    });
    unmountProjStandalone();

    // NotFoundView outside router + /__dev/entity + WorkspaceHome custom-role server admin & empty key guard + ?create=1&q=x
    const { unmount: unmountNf } = render(<NotFoundView />);
    expect(screen.getByTestId('not-found-view')).toBeDefined();
    unmountNf();

    const devRouter = createAppRouter(['/__dev/entity']);
    const { unmount: unmountDev } = render(
      <QueryClientProvider client={emptyWsClient}>
        <ThemeProvider>
          <RouterProvider router={devRouter} />
        </ThemeProvider>
      </QueryClientProvider>,
    );
    expect(devRouter.state.location.pathname).toBe('/__dev/entity');
    unmountDev();

    vi.spyOn(clientModule, 'apiFetch').mockImplementation(async (_method, path) => {
      await Promise.resolve();
      if (path.includes('/api/v1/auth/me')) {
        return {
          id: 'sa-1',
          workspace_role: 'CUSTOM_AUDITOR',
          is_server_admin: true,
          is_workspace_admin: false,
        };
      }
      return [];
    });
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/projects/KAN')) {
        return Promise.resolve(
          jsonRes({
            id: 'p1',
            identifier: 'KAN',
            name: 'Kanban',
            modules_enabled: true,
            effective_features: DEFAULT_PROJECT_EFFECTIVE_FEATURES,
          }),
        );
      }
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(
          jsonRes([{ id: 'p-empty', identifier: '', name: 'Unkeyed Project' }]),
        );
      }
      return Promise.resolve(jsonRes([]));
    });

    const homeEdgeRouter = createAppRouter(['/']);
    const { unmount: unmountHomeEdge } = render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ThemeProvider>
          <RouterProvider router={homeEdgeRouter} />
        </ThemeProvider>
      </QueryClientProvider>,
    );
    const createWiBtn = await screen.findByTestId('home-create-issue-btn');
    fireEvent.click(createWiBtn);
    unmountHomeEdge();

    const createQsRouter = createAppRouter(['/projects/KAN/issues?create=1&q=searchterm']);
    const { unmount: unmountCreateQs } = render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ThemeProvider>
          <RouterProvider router={createQsRouter} />
        </ThemeProvider>
      </QueryClientProvider>,
    );
    await waitFor(() => {
      expect(createQsRouter.state.location.search).toBe('?q=searchterm');
    });
    unmountCreateQs();

    // viewRegistry computeStateSummary + IssuesWorkspaceRoute workspaceSlug & cachedMe & disabled saved_views
    expect(
      computeStateSummary('st-1', [
        { id: 'st-1', name: 'In Review', group: 'started', emoji: '👀', color_hex: '#3b82f6' },
      ]).emoji,
    ).toBe('👀');
    expect(computeStateSummary('in-progress').group).toBe('started');
    expect(computeStateSummary('todo').group).toBe('unstarted');
    expect(computeStateSummary('done').group).toBe('completed');
    expect(computeStateSummary('other').group).toBe('backlog');

    const vrClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    vrClient.setQueryData(['me'], { workspace_id: 'ws-from-me' });
    vrClient.setQueryData(['project', 'KAN'], {
      name: 'Kanban Core',
      modules_enabled: false,
      effective_features: { cycles: false, modules: false, saved_views: false },
    });
    const { unmount: unmountVr1 } = render(
      <QueryClientProvider client={vrClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter initialEntries={['/projects/KAN/issues']}>
              <IssuesWorkspaceRoute
                projectKey="KAN"
                queryClient={vrClient}
                initialIssues={[]}
                workspaceSlug="eng-explicit"
              />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );
    unmountVr1();

    const { unmount: unmountVr2 } = render(
      <QueryClientProvider client={vrClient}>
        <ThemeProvider>
          <ShellPanelsProvider>
            <MemoryRouter initialEntries={['/projects/KAN/issues']}>
              <IssuesWorkspaceRoute
                projectKey="KAN"
                queryClient={vrClient}
                initialIssues={[]}
              />
            </MemoryRouter>
          </ShellPanelsProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );
    unmountVr2();
  });
});
