import { describe, it, expect, vi, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { render, screen, act, fireEvent, waitFor } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { AppShell, computeCurrentSection } from './AppShell';
import { ThemeProvider } from '../theme/ThemeProvider';
import * as sessionGuardModule from '../features/auth/useSessionGuard';
import { qk } from '../api/queryKeys';
import * as switcherApi from '../components/entity/switcherApi';

describe('AppShell', () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    vi.restoreAllMocks();
  });

  it('renders app shell with skip link, sidebar rail, topbar header, main canvas, and anchors', () => {
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/projects/KAN/issues']}>
            <AppShell
              projectKey="KAN"
              projectName="kanban"
              modulesEnabled={true}
              issueCount={7}
              currentSection="Work Items"
            >
              <div data-testid="test-child-content">Main Canvas Content</div>
            </AppShell>
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    // Skip link
    expect(screen.getByRole('link', { name: 'Skip to content' })).toBeDefined();

    // Main canvas
    const mainEl = document.getElementById('main');
    expect(mainEl).toBeDefined();
    expect(screen.getByTestId('test-child-content')).toBeDefined();

    // Anchors
    expect(document.getElementById('kb-surface-host')).toBeDefined();
    expect(document.getElementById('kb-hint-root')).toBeDefined();

    // Topbar and Breadcrumb (KAN-573: Work Items label omitted on project issues route; + New Work Item in Topbar)
    expect(screen.queryByTestId('breadcrumb-current-section')).toBeNull();
    expect(screen.getByTestId('topbar-new-issue-btn')).toBeDefined();
    expect(screen.queryByTestId('sidebar-new-item-btn')).toBeNull();
  });

  it('toggles mobile sidebar via hamburger button and closes it', () => {
    vi.stubGlobal('innerWidth', 1024);

    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter>
            <AppShell />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    // Skip link click
    const skipLink = screen.getByRole('link', { name: 'Skip to content' });
    fireEvent.click(skipLink);

    // Skip link click when main does not exist
    const spy = vi.spyOn(document, 'getElementById').mockReturnValue(null);
    fireEvent.click(skipLink);
    spy.mockRestore();

    // Open and close palette via search trigger button
    const searchBtn = screen.getByRole('button', { name: /search/i });
    act(() => {
      searchBtn.click();
    });
    expect(screen.getByRole('dialog', { name: 'Command palette' })).toBeDefined();

    // Close palette via Escape
    fireEvent.keyDown(window, { key: 'Escape' });

    // Open palette via Mod+K
    const isMac = /Mac|iPhone|iPad|iPod/i.test(navigator.userAgent);
    fireEvent.keyDown(window, {
      key: 'k',
      metaKey: isMac,
      ctrlKey: !isMac,
    });
    expect(screen.getByRole('dialog', { name: 'Command palette' })).toBeDefined();

    // Toggle hamburger
    const hamburger = screen.getByRole('button', { name: 'Open navigation' });
    act(() => {
      hamburger.click();
    });

    const dialog = screen.getByRole('dialog', { name: 'Sidebar navigation' });
    expect(dialog).toBeDefined();

    const scrim = document.querySelector('.kb-sidebar-scrim');
    expect(scrim).not.toBeNull();
    if (scrim) {
      act(() => {
        fireEvent.click(scrim);
      });
    }

    // Select Toggle sidebar from Command palette on mobile (innerWidth = 1024)
    act(() => {
      searchBtn.click();
    });
    const toggleSidebarOption = screen.getByText('Toggle sidebar');
    act(() => {
      toggleSidebarOption.click();
    });
    expect(screen.getByRole('dialog', { name: 'Sidebar navigation' })).toBeDefined();

    // Test Toggle sidebar on desktop (innerWidth = 1440)
    vi.stubGlobal('innerWidth', 1440);
    act(() => {
      searchBtn.click();
    });
    const toggleSidebarDesktop = screen.getByText('Toggle sidebar');
    act(() => {
      toggleSidebarDesktop.click();
    });

    vi.unstubAllGlobals();
  });

  it('renders with all optional props passed explicitly', () => {
    const status = {
      deployment_mode: 'standalone' as const,
      persistent_volume: true,
      air_gap_mode: false,
      local_llm_endpoint_host: null,
    };
    const manifest = {
      pill_label: 'Project + 3',
      users: [],
    };
    const issues = [{ key: 'KAN-1', summary: 'Cached item' }];

    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/projects/KAN/overview']}>
            <AppShell
              projectKey="KAN"
              projectName="kanban"
              modulesEnabled={false}
              issueCount={42}
              currentSection="Custom Section"
              accessManifest={manifest}
              systemStatus={status}
              cachedIssues={issues}
            />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    expect(screen.getByText('(42)')).toBeDefined();
    expect(screen.getAllByText('Custom Section').length).toBeGreaterThan(0);
    expect(screen.queryByRole('link', { name: /Modules/ })).toBeNull();
  });

  it('covers computeCurrentSection branches and kb:open-manage-access events', () => {
    expect(computeCurrentSection('/')).toBe('Workspace Home');
    expect(computeCurrentSection('/w/acme')).toBe('Workspace Home');
    expect(computeCurrentSection('/w/acme/')).toBe('Workspace Home');
    expect(computeCurrentSection('/drafts')).toBe('Drafts');
    expect(computeCurrentSection('/your-work')).toBe('Your Work');
    expect(computeCurrentSection('/stickies')).toBe('Stickies');
    expect(computeCurrentSection('/wiki')).toBe('Wiki');
    expect(computeCurrentSection('/wiki/page-1')).toBe('Wiki');
    expect(computeCurrentSection('/workspaces/settings/ai')).toBe('AI Providers');
    expect(computeCurrentSection('/workspaces/settings/agents')).toBe('Autonomous Agents');
    expect(computeCurrentSection('/workspaces/settings')).toBe('Workspace Settings');
    expect(computeCurrentSection('/settings/profile')).toBe('Personal Settings');
    expect(computeCurrentSection('/settings/mcp')).toBe('MCP Keys & OAuth Apps');
    expect(computeCurrentSection('/about')).toBe('About');
    expect(computeCurrentSection('/projects/KAN/settings/workflows')).toBe('Workflows');
    expect(computeCurrentSection('/workflows')).toBe('Workflows');
    expect(computeCurrentSection('/projects/KAN/settings/custom-fields')).toBe('Custom Fields');
    expect(computeCurrentSection('/projects/KAN/settings')).toBe('Settings');
    expect(computeCurrentSection('/projects/KAN/cycles')).toBe('Cycles');
    expect(computeCurrentSection('/projects/KAN/modules')).toBe('Modules');
    expect(computeCurrentSection('/projects/KAN/docs')).toBe('Docs');
    expect(computeCurrentSection('/projects/KAN/stickies')).toBe('Stickies');
    expect(computeCurrentSection('/projects/KAN/views')).toBe('Views');
    expect(computeCurrentSection('/projects/KAN/activity')).toBe('Activity');
    expect(computeCurrentSection('/projects/KAN/overview')).toBe('Overview');
    expect(computeCurrentSection('/projects/KAN/issues')).toBe('Work Items');
    expect(computeCurrentSection('/projects/KAN/issues/KAN-1')).toBe('KAN-1');
    expect(computeCurrentSection('/w/acme/p/KAN/issues/KAN-42/')).toBe('KAN-42');
    expect(computeCurrentSection('/admin/diagnostics')).toBe('Diagnostics');
    expect(computeCurrentSection('/admin/link-auditor')).toBe('Link Auditor');
    expect(computeCurrentSection('/admin/lemmas')).toBe('Security Lemmas');
    expect(computeCurrentSection('/other/path', 'Fallback')).toBe('Fallback');

    // Test initial collapsed sidebar state from localStorage
    localStorage.setItem('kb.sidebar', 'collapsed');
    const { unmount: unmountCollapsed } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/projects/KAN/issues']}>
            <AppShell projectKey="KAN" />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );
    unmountCollapsed();
    localStorage.removeItem('kb.sidebar');

    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/projects/KAN/issues']}>
            <AppShell projectKey="KAN" />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    act(() => {
      window.dispatchEvent(
        new CustomEvent('kb:open-manage-access', { detail: { projectKey: 'KAN' } }),
      );
    });

    act(() => {
      window.dispatchEvent(
        new CustomEvent('kb:open-manage-access', { detail: {} }),
      );
    });

    unmount();

    // Also without projectKey prop
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/workspaces']}>
            <AppShell />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    act(() => {
      window.dispatchEvent(
        new CustomEvent('kb:open-manage-access', { detail: {} }),
      );
    });
  });

  it('toggles sidebar collapse state via [ shortcut and header buttons', () => {
    localStorage.removeItem('kb.sidebar');

    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/projects/KAN/issues']}>
            <AppShell projectKey="KAN" projectName="kanban" />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const shell = document.querySelector('.kb-app-shell');
    expect(shell).not.toBeNull();
    expect(shell?.classList.contains('kb-app-shell--sidebar-collapsed')).toBe(false);

    // Toggle collapse via [ shortcut
    act(() => {
      fireEvent.keyDown(window, { key: '[' });
    });
    expect(shell?.classList.contains('kb-app-shell--sidebar-collapsed')).toBe(true);
    expect(localStorage.getItem('kb.sidebar')).toBe('collapsed');

    // Toggle expand via [ shortcut
    act(() => {
      fireEvent.keyDown(window, { key: '[' });
    });
    expect(shell?.classList.contains('kb-app-shell--sidebar-collapsed')).toBe(false);
    expect(localStorage.getItem('kb.sidebar')).toBe('open');

    // Click collapse button in sidebar header
    const collapseBtn = screen.getByRole('button', { name: 'Collapse navigation sidebar' });
    act(() => {
      collapseBtn.click();
    });
    expect(shell?.classList.contains('kb-app-shell--sidebar-collapsed')).toBe(true);

    // Click expand button in topbar
    const expandBtn = screen.getByRole('button', { name: 'Expand navigation sidebar' });
    act(() => {
      expandBtn.click();
    });
    expect(shell?.classList.contains('kb-app-shell--sidebar-collapsed')).toBe(false);

    // Shortcuts modal via '?' and 'kb:open-shortcuts'
    act(() => {
      fireEvent.keyDown(window, { key: '?' });
    });
    expect(screen.getByRole('dialog', { name: /Keyboard Shortcuts/i })).toBeDefined();

    // Close shortcuts modal via Escape
    act(() => {
      fireEvent.keyDown(window, { key: 'Escape' });
    });

    // Open via kb:open-shortcuts event
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-shortcuts'));
    });
    expect(screen.getByRole('dialog', { name: /Keyboard Shortcuts/i })).toBeDefined();

    // Close via close button
    const closeShortcutsBtn = screen.getByTestId('shortcuts-modal-close-btn');
    act(() => {
      closeShortcutsBtn.click();
    });
    expect(screen.queryByRole('dialog', { name: /Keyboard Shortcuts/i })).toBeNull();

    // 'c' shortcut triggers kb:create-issue
    const createIssueSpy = vi.fn();
    window.addEventListener('kb:create-issue', createIssueSpy);
    act(() => {
      fireEvent.keyDown(window, { key: 'c' });
    });
    expect(createIssueSpy).toHaveBeenCalled();
    window.removeEventListener('kb:create-issue', createIssueSpy);
  });

  it('renders minimal clean shell placeholder without Topbar/Sidebar/Outlet when sessionGuard is checking or redirecting (fail-closed)', () => {
    const spy = vi.spyOn(sessionGuardModule, 'useSessionGuard');

    // Case 1: checking
    spy.mockReturnValue({
      status: 'checking',
      initialized: null,
      authenticated: null,
      csrfToken: null,
      principalId: null,
      workspaceId: null,
      aalLevel: 0,
      mfaPending: false,
    });

    const { unmount: unmount1 } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/']}>
            <AppShell>
              <div data-testid="protected-canvas-child">Child Content</div>
            </AppShell>
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const placeholder = screen.getByTestId('app-shell-auth-loading');
    expect(placeholder).toBeDefined();
    expect(placeholder.className).toBe('kb-app-shell');
    expect(placeholder.getAttribute('style')).toBeNull();
    expect(screen.queryByTestId('protected-canvas-child')).toBeNull();
    expect(screen.queryByRole('link', { name: 'Skip to content' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Open navigation' })).toBeNull();
    unmount1();

    // Case 2: redirecting
    spy.mockReturnValue({
      status: 'redirecting',
      initialized: false,
      authenticated: null,
      csrfToken: null,
      principalId: null,
      workspaceId: null,
      aalLevel: 0,
      mfaPending: false,
    });

    const { unmount: unmount2 } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/']}>
            <AppShell>
              <div data-testid="protected-canvas-child">Child Content</div>
            </AppShell>
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    expect(screen.getByTestId('app-shell-auth-loading')).toBeDefined();
    expect(screen.queryByTestId('protected-canvas-child')).toBeNull();
    unmount2();

    // Case 3: authenticated=true, but mfaPending=true
    spy.mockReturnValue({
      status: 'redirecting',
      initialized: true,
      authenticated: true,
      csrfToken: null,
      principalId: 'p1',
      workspaceId: 'w1',
      aalLevel: 1,
      mfaPending: true,
    });

    const { unmount: unmount3 } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/']}>
            <AppShell>
              <div data-testid="protected-canvas-child">Child Content</div>
            </AppShell>
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    expect(screen.getByTestId('app-shell-auth-loading')).toBeDefined();
    expect(screen.queryByTestId('protected-canvas-child')).toBeNull();
    unmount3();

    // Case 4: authenticated=false
    spy.mockReturnValue({
      status: 'redirecting',
      initialized: true,
      authenticated: false,
      csrfToken: null,
      principalId: null,
      workspaceId: null,
      aalLevel: 0,
      mfaPending: false,
    });

    const { unmount: unmount4 } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/']}>
            <AppShell>
              <div data-testid="protected-canvas-child">Child Content</div>
            </AppShell>
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    expect(screen.getByTestId('app-shell-auth-loading')).toBeDefined();
    expect(screen.queryByTestId('protected-canvas-child')).toBeNull();
    unmount4();

    spy.mockRestore();
  });

  it('does not mount duplicate global IssueSurface drawer when layout is list on project issues route', () => {
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/projects/KAN/issues?layout=list&peek=KAN-1']}>
            <AppShell projectKey="KAN" projectName="kanban" />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const surfaceHost = document.getElementById('kb-surface-host');
    expect(surfaceHost).toBeDefined();
    expect(surfaceHost?.querySelector('.surface--drawer')).toBeNull();
  });

  it('KAN-58: does not mount duplicate global drawer when layout is omitted on /issues route', () => {
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/projects/KAN/issues?peek=KAN-1']}>
            <AppShell projectKey="KAN" projectName="kanban" />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const surfaceHost = document.getElementById('kb-surface-host');
    expect(surfaceHost).toBeDefined();
    expect(surfaceHost?.querySelector('.surface--drawer')).toBeNull();
  });

  it('KAN-58: Topbar & Hamburger Always Accessible Above Ticket Views and auto-closes mobile sidebar on resize', () => {
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/projects/KAN/issues']}>
            <AppShell projectKey="KAN" projectName="kanban" />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    // Topbar is rendered with sticky positioning and topbar header
    const topbar = document.querySelector('.kb-topbar');
    expect(topbar).toBeDefined();

    // Open mobile sidebar via hamburger button
    const hamburger = screen.getByRole('button', { name: 'Open navigation' });
    expect(hamburger).toBeDefined();
    act(() => {
      hamburger.click();
    });
    expect(screen.getByRole('dialog', { name: 'Sidebar navigation' })).toBeDefined();

    // Resize viewport past 1279px auto-closes mobile sidebar
    act(() => {
      window.innerWidth = 1440;
      window.dispatchEvent(new Event('resize'));
    });
    expect(screen.queryByRole('dialog', { name: 'Sidebar navigation' })).toBeNull();
  });

  it('KAN-568: supports /w/:workspaceSlug/p/:projectKey and resolves active workspace identity without hardcoded kanban', () => {
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/w/default/p/KAN/issues']}>
            <AppShell
              projectKey="KAN"
              projectName="Kanban Platform"
              activeProjectWorkspace={{
                workspace_id: 'ws-dw',
                workspace_name: 'Default Workspace',
                workspace_slug: 'default',
                workspace_icon_type: 'letters',
              }}
            />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const wsLink = screen.getByTestId('breadcrumb-workspace-link');
    expect(wsLink.textContent).toContain('Default Workspace');
    expect(wsLink.textContent).toContain('DW');
    expect(screen.getByTestId('breadcrumb-project-link').textContent).toContain('Kanban Platform');
    expect(screen.queryByTestId('breadcrumb-current-section')).toBeNull();

    act(() => {
      window.dispatchEvent(new CustomEvent('kb:project-created'));
    });
  });

  it('KAN-568: renders Workspace Home without / Work Items on /', () => {
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/']}>
            <AppShell />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    expect(screen.getByTestId('breadcrumb-current-section').textContent).toBe('Workspace Home');
    expect(screen.queryByTestId('breadcrumb-project-link')).toBeNull();
    expect(screen.queryByTestId('sidebar-project-bar')).toBeNull();
    expect(screen.queryByTestId('topbar-new-issue-btn')).toBeNull();
  });

  it('KAN-573: hides topbar-new-issue-btn when ProjectRouteContext or listed project restricts capabilities to VIEW', async () => {
    const { ProjectRouteContext } = await import('./ProjectRouteContext');
    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <ProjectRouteContext.Provider
            value={{
              projectKey: 'KAN',
              projectName: 'Kanban Platform',
              modulesEnabled: true,
              capabilities: ['VIEW'],
              isProjectAdmin: false,
            }}
          >
            <MemoryRouter initialEntries={['/projects/KAN/issues']}>
              <AppShell projectKey="KAN" projectName="Kanban Platform" />
            </MemoryRouter>
          </ProjectRouteContext.Provider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    expect(screen.queryByTestId('topbar-new-issue-btn')).toBeNull();
    unmount();

    vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [{ identifier: 'KAN', name: 'Kanban Platform', capabilities: ['VIEW'] }],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response('{}', { status: 200 }));
    });

    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/projects/KAN/issues']}>
            <AppShell projectKey="KAN" projectName="Kanban Platform" />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    await vi.waitFor(() => {
      expect(screen.queryByTestId('topbar-new-issue-btn')).toBeNull();
    });
  });

  it('KAN-575: Shift+W opens Workspace switcher, Shift+P opens Project switcher, and Ctrl+W/Cmd+P do not trigger', () => {
    localStorage.removeItem('kb.sidebar');
    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/projects/KAN/issues']}>
            <AppShell projectKey="KAN" projectName="Kanban Platform" />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    // Ctrl+W / Meta+P must NOT open switchers
    fireEvent.keyDown(window, { key: 'w', ctrlKey: true });
    expect(screen.queryByTestId('sidebar-workspace-dropdown')).toBeNull();
    fireEvent.keyDown(window, { key: 'p', metaKey: true });
    expect(screen.queryByTestId('topbar-project-switcher-menu')).toBeNull();

    // Shift+W opens sidebar workspace combobox
    fireEvent.keyDown(window, { key: 'W', shiftKey: true });
    expect(screen.getByTestId('sidebar-workspace-combobox-input')).toBeDefined();
    expect(screen.getByTestId('sidebar-workspace-dropdown')).toBeDefined();
    fireEvent.keyDown(screen.getByTestId('sidebar-workspace-combobox-input'), { key: 'Escape' });
    expect(screen.queryByTestId('sidebar-workspace-dropdown')).toBeNull();

    // Shift+P opens topbar project combobox when inside project
    fireEvent.keyDown(window, { key: 'P', shiftKey: true });
    expect(screen.getByTestId('topbar-project-combobox-input')).toBeDefined();
    expect(screen.getByTestId('topbar-project-switcher-menu')).toBeDefined();
    fireEvent.keyDown(screen.getByTestId('topbar-project-combobox-input'), { key: 'Escape' });
    expect(screen.queryByTestId('topbar-project-switcher-menu')).toBeNull();
  });

  it('KAN-601: handles /settings/workspace section, collapsed desktop Shift+W/Escape callbacks, and mobile Shift+W open', () => {
    // 1. Collapsed desktop sidebar -> Shift+W calls onExpandSidebar, Escape calls onCollapseSidebar
    vi.stubGlobal('innerWidth', 1440);
    localStorage.setItem('kb.sidebar', 'collapsed');
    const { unmount: uDesktop } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/settings/workspace/ai']}>
            <AppShell />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const desktopAside = screen.getByRole('complementary', { name: 'Sidebar navigation' });
    expect(desktopAside.className).toContain('kb-sidebar-collapsed');
    fireEvent.keyDown(window, { key: 'W', shiftKey: true });
    expect(desktopAside.className).not.toContain('kb-sidebar-collapsed');
    fireEvent.keyDown(screen.getByTestId('sidebar-workspace-combobox-input'), { key: 'Escape' });
    expect(desktopAside.className).toContain('kb-sidebar-collapsed');
    uDesktop();

    // 2. Mobile viewport -> Shift+W calls onRequestMobileOpen
    vi.stubGlobal('innerWidth', 390);
    localStorage.setItem('kb.sidebar', 'expanded');
    const { unmount: uMobile } = render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/settings/workspace']}>
            <AppShell />
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    const mobileAside = screen.getByRole('complementary', { name: 'Sidebar navigation' });
    fireEvent.keyDown(window, { key: 'W', shiftKey: true });
    expect(mobileAside.className).toContain('kb-sidebar-overlay');
    uMobile();
    vi.unstubAllGlobals();
  });

  it('KAN-950: AppShell.css enforces balanced project grid, 3-line desc clamp, unbroken titles, footer spacing, and compact touch header', () => {
    const css = readFileSync(resolve(import.meta.dirname, 'AppShell.css'), 'utf8');

    // Balanced grid with 300px minimum track and top alignment (no row stretch)
    expect(css).toMatch(
      /\.kb-workspace-projects-grid\s*\{[^}]*minmax\(min\(100%,\s*300px\),\s*1fr\)[^}]*align-items:\s*start;/,
    );

    // Description clamped to 3 lines
    expect(css).toMatch(
      /\.kb-project-card-desc\s*\{[^}]*display:\s*-webkit-box;[^}]*-webkit-box-orient:\s*vertical;[^}]*-webkit-line-clamp:\s*3;[^}]*overflow:\s*hidden;/,
    );

    // Inline code styling uses theme tokens
    expect(css).toMatch(
      /\.kb-project-card-code\s*\{[^}]*font-family:\s*var\(--font-mono/,
    );

    // Title wrapping avoids mid-word break-all
    const titleBlock = /\.kb-project-card-title\s*\{[^}]*\}/.exec(css)?.[0] ?? '';
    expect(titleBlock).toContain('overflow-wrap: break-word;');
    expect(titleBlock).toContain('word-break: normal;');
    expect(titleBlock).not.toContain('word-break: break-all');

    // Balanced footer links
    expect(css).toMatch(/\.kb-project-card-links\s*\{[^}]*gap:\s*6px;/);
    expect(css).toMatch(
      /\.kb-project-card-primary-link,\s*\.kb-project-card-secondary-link\s*\{[^}]*padding:\s*3px 6px;[^}]*font-size:\s*12px;/,
    );

    // Touch/tablet header places key badge and reorder controls cleanly on a horizontal row
    expect(css).toMatch(
      /@media \(max-width: 1024px\), \(pointer: coarse\), \(any-pointer: coarse\)[\s\S]*?\.kb-project-card-header\s*\{[^}]*flex-direction:\s*column;/,
    );
    expect(css).toMatch(
      /@media \(max-width: 1024px\), \(pointer: coarse\), \(any-pointer: coarse\)[\s\S]*?\.kb-project-card-header-actions\s*\{[^}]*flex-direction:\s*row;[^}]*justify-content:\s*space-between;/,
    );

    // KAN-929 status pill additions remain intact
    expect(css).toContain('.kb-status-pill--active');
  });

  it('KAN-954: deduplicates startup projects autocomplete request across AppShell and Sidebar and refreshes both on invalidation', async () => {
    vi.spyOn(sessionGuardModule, 'useSessionGuard').mockReturnValue({
      status: 'authenticated',
      initialized: true,
      authenticated: true,
      csrfToken: 'test-csrf',
      principalId: 'u-1',
      workspaceId: 'ws-1',
      aalLevel: 1,
      mfaPending: false,
    });

    let callCount = 0;
    const switcherSpy = vi.spyOn(switcherApi, 'fetchProjectsForSwitcher').mockImplementation(() => {
      callCount += 1;
      const name = callCount === 1 ? 'Alpha Initial' : 'Alpha Refreshed';
      return Promise.resolve({
        items: [{ id: 'p-1', identifier: 'ALP', key: 'ALP', name, modules_enabled: true }],
        hasMore: false,
        totalCount: 1,
      });
    });

    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/workspaces')) {
        return Promise.resolve(
          new Response(
            JSON.stringify([{ id: 'ws-1', name: 'Main Workspace', slug: 'main', is_current: true }]),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/api/v1/auth/me')) {
        return Promise.resolve(new Response(JSON.stringify({ id: 'u-1', display_name: 'Admin' }), { status: 200 }));
      }
      return Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 }));
    });

    render(
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <MemoryRouter initialEntries={['/projects/ALP/issues']}>
            <AppShell projectKey="ALP" modulesEnabled={true}>
              <div data-testid="kan954-child">Child</div>
            </AppShell>
          </MemoryRouter>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('sidebar-project-link').textContent).toContain('Alpha Initial');
    });

    // Exactly one deduplicated request on mount (not 2x from AppShell + Sidebar)
    expect(switcherSpy).toHaveBeenCalledTimes(1);
    expect(queryClient.getQueryData<switcherApi.SwitcherProjectRecord[]>(qk.projects())?.[0]?.name).toBe(
      'Alpha Initial',
    );

    // Invalidating the shared project switcher query refreshes both AppShell cache and Sidebar UI simultaneously
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: qk.projects() });
    });

    await waitFor(() => {
      expect(screen.getByTestId('sidebar-project-link').textContent).toContain('Alpha Refreshed');
    });
    expect(switcherSpy).toHaveBeenCalledTimes(2);
    expect(queryClient.getQueryData<switcherApi.SwitcherProjectRecord[]>(qk.projects())?.[0]?.name).toBe(
      'Alpha Refreshed',
    );
  });

  it('KAN-954: manifest.json and manifest.webmanifest reference /favicon.svg and zero /favicon.ico', () => {
    for (const filename of ['manifest.json', 'manifest.webmanifest']) {
      const manifestPath = resolve(import.meta.dirname, '../../public', filename);
      const raw = readFileSync(manifestPath, 'utf8');
      expect(raw).not.toContain('/favicon.ico');
      const parsed = JSON.parse(raw) as { icons?: { src?: string; type?: string }[] };
      expect(parsed.icons).toBeDefined();
      expect(parsed.icons?.some((icon) => icon.src === '/favicon.svg' && icon.type === 'image/svg+xml')).toBe(true);
    }
  });

  it('KAN-942: renders distinct document.title ending in " - 👍kanban" for /admin/diagnostics, /admin/link-auditor, and /admin/lemmas', async () => {
    const adminRoutes = [
      '/admin/diagnostics',
      '/admin/link-auditor',
      '/admin/lemmas',
    ] as const;
    const observedTitles: string[] = [];

    for (const route of adminRoutes) {
      document.title = 'Initial Title';
      const { unmount } = render(
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <MemoryRouter initialEntries={[route]}>
              <AppShell>
                <div data-testid="admin-route-child">{route}</div>
              </AppShell>
            </MemoryRouter>
          </ThemeProvider>
        </QueryClientProvider>,
      );

      await waitFor(() => {
        expect(document.title.endsWith(' - 👍kanban')).toBe(true);
      });
      observedTitles.push(document.title);
      unmount();
    }

    expect(new Set(observedTitles).size).toBe(3);
    expect(observedTitles).toEqual([
      'Diagnostics - 👍kanban',
      'Link Auditor - 👍kanban',
      'Security Lemmas - 👍kanban',
    ]);
  });
});
