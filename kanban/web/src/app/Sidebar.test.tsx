import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, act, waitFor } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  Sidebar,
  sanitizeSidebarState,
  extractProjectKeyFromPath,
  SIDEBAR_STORAGE_KEY,
  canUserCreateWorkspace,
  canUserManageWorkspaceSettings,
  dedupeWorkspaces,
} from './Sidebar';
import { ShellPanelsProvider } from './shellPanels';

describe('Sidebar', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it('sanitizes hostile localStorage sidebar state to open', () => {
    expect(SIDEBAR_STORAGE_KEY).toBe('kb.sidebar');
    expect(sanitizeSidebarState('open')).toBe('open');
    expect(sanitizeSidebarState('collapsed')).toBe('collapsed');
    expect(sanitizeSidebarState('evil')).toBe('open');
    expect(sanitizeSidebarState(null)).toBe('open');
    expect(sanitizeSidebarState('<script>alert(1)</script>')).toBe('open');
  });

  it('renders sidebar navigation items with WorkspaceBadge and workspace brand', () => {
    render(
      <MemoryRouter initialEntries={['/projects/KAN/issues']}>
        <Sidebar projectKey="KAN" projectName="kanban" modulesEnabled={true} />
      </MemoryRouter>,
    );

    // Workspace branding with EntityAvatar inside collapse button and sibling workspace home link
    expect(screen.getByTestId('sidebar-workspace-avatar')).toBeDefined();
    expect(screen.getByTestId('sidebar-workspace-home-link')).toBeDefined();
    expect(screen.queryByText('[👍]')).toBeNull();
    expect(screen.getByRole('button', { name: 'Collapse navigation sidebar' })).toBeDefined();
    expect(screen.queryByTestId('sidebar-new-item-btn')).toBeNull();
    expect(screen.queryByTestId('sidebar-action-bar')).toBeNull();
    expect(screen.queryByTestId('sidebar-workspace-settings-gear')).toBeNull();

    // Section headings (KAN-938: WORKSPACE always above PROJECTS even with activeProject)
    const workspaceHeading = screen.getByText('Workspace');
    const projectsHeading = screen.getByText('Projects');
    expect(workspaceHeading).toBeDefined();
    expect(projectsHeading).toBeDefined();
    expect(
      workspaceHeading.compareDocumentPosition(projectsHeading) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    // Workspace items
    expect(screen.getByRole('link', { name: /Home/ })).toBeDefined();
    expect(screen.getByRole('link', { name: /Drafts/ })).toBeDefined();
    expect(screen.getByRole('link', { name: /Your work/ })).toBeDefined();
    expect(screen.getByRole('link', { name: /Stickies/ })).toBeDefined();

    // Project items
    const workItemsLink = screen.getByRole('link', { name: /Work Items/ });
    expect(workItemsLink).toBeDefined();
    expect(workItemsLink.getAttribute('aria-current')).toBe('page');

    expect(screen.getByRole('link', { name: /Cycles/ })).toBeDefined();
    expect(screen.getByRole('link', { name: /Modules/ })).toBeDefined();
    expect(screen.queryByRole('link', { name: /Views/ })).toBeNull();
    expect(screen.getAllByRole('link', { name: /Docs/ }).length).toBeGreaterThan(0);
    expect(screen.queryByRole('link', { name: /Workflows/ })).toBeNull();
    expect(screen.queryByRole('link', { name: /Custom Fields/ })).toBeNull();
    expect(screen.getByRole('link', { name: /Project Settings/ })).toBeDefined();
  });

  it('unmounts 🧩 Modules completely from the DOM when modulesEnabled is false', () => {
    render(
      <MemoryRouter>
        <Sidebar projectKey="KAN" projectName="kanban" modulesEnabled={false} />
      </MemoryRouter>,
    );

    expect(screen.queryByRole('link', { name: /Modules/ })).toBeNull();
  });

  it('toggles collapse state via button next to workspace switcher, persisting to localStorage', () => {
    const onToggle = vi.fn();
    render(
      <MemoryRouter>
        <Sidebar onToggleCollapse={onToggle} />
      </MemoryRouter>,
    );

    const collapseBtn = screen.getByRole('button', { name: 'Collapse navigation sidebar' });
    act(() => {
      collapseBtn.click();
    });

    expect(onToggle).toHaveBeenCalledTimes(1);
  });

  it('handles mobile overlay dialog, focus trapping, and Escape closing', async () => {
    const triggerBtn = document.createElement('button');
    triggerBtn.textContent = 'Hamburger';
    document.body.appendChild(triggerBtn);

    const triggerRef = { current: triggerBtn };
    const onClose = vi.fn();

    // Mock mobile window width
    vi.stubGlobal('innerWidth', 1024);

    render(
      <MemoryRouter>
        <Sidebar
          isOpen={true}
          onClose={onClose}
          triggerButtonRef={triggerRef}
        />
      </MemoryRouter>,
    );

    // Wait for setTimeout to execute firstItemRef focus
    await new Promise((r) => setTimeout(r, 20));

    const dialog = screen.getByRole('dialog', { name: 'Sidebar navigation' });
    expect(dialog).toBeDefined();

    // Click scrim to close
    const scrim = document.querySelector('.kb-sidebar-scrim');
    expect(scrim).not.toBeNull();
    if (scrim) {
      act(() => {
        fireEvent.click(scrim);
      });
    }
    expect(onClose).toHaveBeenCalled();

    // Press Escape
    fireEvent.keyDown(dialog, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(2);
    expect(document.activeElement).toBe(triggerBtn);

    document.body.removeChild(triggerBtn);
    vi.unstubAllGlobals();
  });

  it('collapses and expands project subitems section', () => {
    render(
      <MemoryRouter>
        <Sidebar projectKey="KAN" projectName="kanban" />
      </MemoryRouter>,
    );

    const projectRow = screen.getByRole('button', { name: 'Project: kanban' });
    expect(projectRow.getAttribute('aria-expanded')).toBe('true');
    expect(screen.getByRole('link', { name: /Work Items/ })).toBeDefined();

    act(() => {
      projectRow.click();
    });

    expect(projectRow.getAttribute('aria-expanded')).toBe('false');
    expect(screen.queryByRole('link', { name: /Work Items/ })).toBeNull();
  });

  it('traps Tab and Shift+Tab key navigation in mobile dialog', () => {
    vi.stubGlobal('innerWidth', 1024);

    render(
      <MemoryRouter>
        <Sidebar isOpen={true} />
      </MemoryRouter>,
    );

    const dialog = screen.getByRole('dialog', { name: 'Sidebar navigation' });
    const focusables = dialog.querySelectorAll<HTMLElement>(
      'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])',
    );
    const first = focusables[0];
    const last = focusables[focusables.length - 1];

    if (first && last) {
      first.focus();
      fireEvent.keyDown(dialog, { key: 'Tab', shiftKey: true });
      expect(document.activeElement).toBe(last);

      last.focus();
      fireEvent.keyDown(dialog, { key: 'Tab', shiftKey: false });
      expect(document.activeElement).toBe(first);
    }

    // Tab and Shift+Tab when focus is on a middle element
    if (focusables.length > 2 && focusables[1]) {
      focusables[1].focus();
      fireEvent.keyDown(dialog, { key: 'Tab', shiftKey: false });
      fireEvent.keyDown(dialog, { key: 'Tab', shiftKey: true });
    }

    vi.unstubAllGlobals();
  });

  it('handles localStorage errors gracefully falling back to open', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('QuotaExceeded');
    });

    render(
      <MemoryRouter>
        <Sidebar />
      </MemoryRouter>,
    );

    expect(screen.getByText('Projects')).toBeDefined();
  });

  it('KAN-601: omits workspace gear & mid-tree links, and renders <Workspace Name> Settings in footer & dropdown for admins only', () => {
    const { unmount: uServerAdmin } = render(
      <MemoryRouter initialEntries={['/settings/workspace']}>
        <Sidebar
          user={{ is_workspace_admin: false, is_server_admin: true }}
        />
      </MemoryRouter>,
    );

    expect(screen.queryByTestId('sidebar-workspace-settings-gear')).toBeNull();
    expect(screen.queryByTestId('sidebar-workspace-access')).toBeNull();
    const footer = screen.getByTestId('sidebar-footer');
    expect(footer).toBeDefined();
    const wsSettingsLink = screen.getByTestId('sidebar-workspace-settings-link');
    expect(wsSettingsLink.getAttribute('href')).toBe('/settings/workspace');
    expect(wsSettingsLink.getAttribute('aria-current')).toBe('page');
    expect(wsSettingsLink.textContent).toContain('Settings');
    fireEvent.click(screen.getByTestId('sidebar-workspace-switcher-btn'));
    expect(screen.getByTestId('sidebar-workspace-dropdown').textContent).toContain('Workspace Settings');
    uServerAdmin();

    const { unmount: uCapAdmin } = render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar
          user={{ is_workspace_admin: false, is_server_admin: false, workspace_capabilities: ['ADMIN'] }}
        />
      </MemoryRouter>,
    );
    expect(screen.getByTestId('sidebar-footer')).toBeDefined();
    expect(screen.getByTestId('sidebar-workspace-settings-link')).toBeDefined();
    uCapAdmin();

    // Legacy /workspaces/settings/ai also marks Workspace Settings active in footer
    const { unmount: uSubRoute } = render(
      <MemoryRouter initialEntries={['/workspaces/settings/ai']}>
        <Sidebar user={{ is_workspace_admin: true }} />
      </MemoryRouter>,
    );
    expect(screen.getByTestId('sidebar-workspace-settings-link').getAttribute('aria-current')).toBe('page');
    uSubRoute();

    // Non-admin member: .kb-sidebar-footer is completely omitted from DOM (null)
    const { container } = render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar
          user={{ is_workspace_admin: false, is_server_admin: false, workspace_role: 'MEMBER' }}
        />
      </MemoryRouter>,
    );
    expect(screen.queryByTestId('sidebar-footer')).toBeNull();
    expect(container.querySelector('.kb-sidebar-footer')).toBeNull();
    expect(screen.queryByTestId('sidebar-workspace-settings-link')).toBeNull();
    fireEvent.click(screen.getByTestId('sidebar-workspace-switcher-btn'));
    expect(screen.getByTestId('sidebar-workspace-dropdown').textContent).not.toContain('Workspace Settings');
  });

  it('sets aria-current on active workspace and project subitem links', () => {
    const routesToTest = [
      { path: '/drafts', name: 'Drafts' },
      { path: '/your-work', name: 'Your work' },
      { path: '/stickies', name: 'Stickies' },
      { path: '/wiki', name: 'Wiki' },
      { path: '/wiki/page-1', name: 'Wiki' },
      { path: '/projects/KAN/cycles', name: 'Cycles' },
      { path: '/projects/KAN/modules', name: 'Modules' },
      { path: '/projects/KAN/docs', name: 'Docs' },
      { path: '/projects/KAN/settings/workflows', name: 'Project Settings' },
      { path: '/projects/KAN/settings', name: 'Project Settings' },
    ];

    for (const { path, name } of routesToTest) {
      const { unmount } = render(
        <MemoryRouter initialEntries={[path]}>
          <Sidebar projectKey="KAN" projectName="kanban" modulesEnabled={true} />
        </MemoryRouter>,
      );

      const links = screen.getAllByRole('link', { name });
      expect(links.some((l) => l.getAttribute('aria-current') === 'page')).toBe(true);
      unmount();
    }
  });

  it('fetches dynamic projects from /api/v1/projects and opens CreateProjectModal via + Project button or custom event', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/projects')) {
        if (init?.method === 'POST') {
          return Promise.resolve(
            new Response(
              JSON.stringify({ identifier: 'NEW', name: 'New Project', modules_enabled: true }),
              { status: 201, headers: { 'Content-Type': 'application/json' } },
            ),
          );
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                { identifier: 'KAN', name: 'kanban', modules_enabled: true },
                { identifier: 'SEC', name: 'Security', modules_enabled: true },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar projectKey="KAN" projectName="kanban" modulesEnabled={true} />
      </MemoryRouter>,
    );

    expect(await screen.findByRole('button', { name: 'Project: Security' })).toBeDefined();

    const createBtn = screen.getByRole('button', { name: 'Create project' });
    act(() => {
      createBtn.click();
    });
    expect(screen.getByTestId('create-project-modal')).toBeDefined();

    act(() => {
      fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    });
    expect(screen.queryByTestId('create-project-modal')).toBeNull();

    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-create-project'));
    });
    expect(screen.getByTestId('create-project-modal')).toBeDefined();

    document.cookie = 'csrf_token=test-csrf-token';
    const nameInput = screen.getByLabelText(/Project Name/i);
    const idInput = screen.getByLabelText('Project Key', { selector: 'input' });
    act(() => {
      fireEvent.change(nameInput, { target: { value: 'New Project' } });
      fireEvent.change(idInput, { target: { value: 'NEW' } });
    });
    const form = screen.getByTestId('create-project-submit').closest('form');
    expect(form).not.toBeNull();
    if (form) {
      act(() => {
        fireEvent.submit(form);
      });
    }

    await waitFor(() => {
      expect(screen.queryByTestId('create-project-modal')).toBeNull();
    });

    act(() => {
      window.dispatchEvent(new CustomEvent('kb:project-created'));
    });
    await waitFor(() => {
      expect(screen.getByText('Security')).toBeDefined();
    });
  });

  it('covers CreateProjectModal onCreated callback duplicate and modules_enabled branches', async () => {
    let postCallCount = 0;
    const fetchSpy = vi.spyOn(window, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/projects')) {
        if (init?.method === 'POST') {
          postCallCount++;
          if (postCallCount === 1) {
            return Promise.resolve(
              new Response(
                JSON.stringify({ identifier: 'ALPHA', name: 'Alpha Project' }),
                { status: 201, headers: { 'Content-Type': 'application/json' } },
              ),
            );
          }
          return Promise.resolve(
            new Response(
              JSON.stringify({ identifier: 'ALPHA', name: 'Alpha Project', modules_enabled: true }),
              { status: 201, headers: { 'Content-Type': 'application/json' } },
            ),
          );
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [{ identifier: 'KAN', name: 'kanban', modules_enabled: true }],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    const { unmount } = render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar projectKey="KAN" projectName="kanban" modulesEnabled={true} />
      </MemoryRouter>,
    );

    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-create-project'));
    });
    expect(screen.getByTestId('create-project-modal')).toBeDefined();

    document.cookie = 'csrf_token=test-csrf-token';
    const nameInput = screen.getByLabelText(/Project Name/i);
    const idInput = screen.getByLabelText('Project Key', { selector: 'input' });
    act(() => {
      fireEvent.change(nameInput, { target: { value: 'Alpha Project' } });
      fireEvent.change(idInput, { target: { value: 'ALPHA' } });
    });
    const form = screen.getByTestId('create-project-submit').closest('form');
    expect(form).not.toBeNull();
    if (form) {
      act(() => {
        fireEvent.submit(form);
      });
    }
    await waitFor(() => {
      expect(screen.queryByTestId('create-project-modal')).toBeNull();
    });

    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-create-project'));
    });
    expect(screen.getByTestId('create-project-modal')).toBeDefined();
    const dupNameInput = screen.getByLabelText(/Project Name/i);
    const dupIdInput = screen.getByLabelText('Project Key', { selector: 'input' });
    act(() => {
      fireEvent.change(dupNameInput, { target: { value: 'Alpha Project' } });
      fireEvent.change(dupIdInput, { target: { value: 'ALPHA' } });
    });
    const dupForm = screen.getByTestId('create-project-submit').closest('form');
    if (dupForm) {
      act(() => {
        fireEvent.submit(dupForm);
      });
    }
    await waitFor(() => {
      expect(screen.queryByTestId('create-project-modal')).toBeNull();
    });

    unmount();
    fetchSpy.mockRestore();
  });

  it('fetches workspaces, toggles dropdown menu, switches workspace, and opens CreateWorkspaceModal', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/workspaces') && init?.method === 'POST') {
        return Promise.resolve(
          new Response(
            JSON.stringify({ status: 'switched', workspace_id: 'ws-2' }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.includes('/api/v1/workspaces')) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              { id: 'ws-1', name: 'Primary Engineering WS', slug: 'eng', is_current: true },
              { id: 'ws-2', name: 'Design Systems WS', slug: 'design', is_current: false },
            ]),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response('[]', { status: 200 }));
    });

    render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar user={{ is_server_admin: true }} projectKey="KAN" projectName="kanban" modulesEnabled={true} />
      </MemoryRouter>,
    );

    // Initial load updates workspace brand name
    expect(await screen.findByText('Primary Engineering WS')).toBeDefined();

    const switcherBtn = screen.getByRole('button', { name: /Workspace switcher:/ });
    expect(switcherBtn.getAttribute('aria-expanded')).toBe('false');

    // Click to open dropdown
    act(() => {
      fireEvent.click(switcherBtn);
    });
    expect(switcherBtn.getAttribute('aria-expanded')).toBe('true');
    expect(screen.getByRole('listbox')).toBeDefined();
    expect(screen.getByText('Design Systems WS')).toBeDefined();

    // Click "+ Create New Workspace" in dropdown
    const createWsBtn = screen.getByRole('option', { name: /Create New Workspace/ });
    act(() => {
      fireEvent.click(createWsBtn);
    });

    // Dropdown closes and CreateWorkspaceModal opens
    expect(screen.queryByRole('listbox')).toBeNull();
    expect(screen.getByRole('dialog', { name: 'Create New Workspace' })).toBeDefined();

    // Close modal
    const cancelBtn = screen.getByRole('button', { name: 'Cancel' });
    act(() => {
      fireEvent.click(cancelBtn);
    });
    expect(screen.queryByRole('dialog', { name: 'Create New Workspace' })).toBeNull();

    // Open dropdown again and click workspace to switch
    act(() => {
      fireEvent.click(switcherBtn);
    });
    const targetWsBtn = screen.getByRole('option', { name: /Design Systems WS/ });
    act(() => {
      fireEvent.click(targetWsBtn);
    });
    await waitFor(() => {
      expect(screen.queryByRole('listbox')).toBeNull();
    });
  });

  it('independently toggles expand/collapse for multiple projects (KANBA-192 Positive Case 3)', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                { identifier: 'KANBA', name: 'kanban', modules_enabled: true },
                { identifier: 'PIKVM', name: 'PiKVM Controller', modules_enabled: true },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response('[]', { status: 200 }));
    });

    render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar projectKey="KANBA" projectName="kanban" modulesEnabled={true} />
      </MemoryRouter>,
    );

    const kanbaRow = await screen.findByRole('button', { name: 'Project: kanban' });
    const pikvmRow = await screen.findByRole('button', { name: 'Project: PiKVM Controller' });

    expect(kanbaRow.getAttribute('aria-expanded')).toBe('true');
    expect(pikvmRow.getAttribute('aria-expanded')).toBe('true');

    // Click PIKVM to collapse it
    act(() => {
      pikvmRow.click();
    });

    expect(pikvmRow.getAttribute('aria-expanded')).toBe('false');
    // KANBA should remain expanded!
    expect(kanbaRow.getAttribute('aria-expanded')).toBe('true');

    // Click PIKVM again to expand it back
    act(() => {
      pikvmRow.click();
    });

    expect(pikvmRow.getAttribute('aria-expanded')).toBe('true');
    expect(kanbaRow.getAttribute('aria-expanded')).toBe('true');
  });

  it('renders project layout view links (List, Board, Table, Calendar, Timeline) with SVG icons (KANBA-174)', () => {
    render(
      <MemoryRouter initialEntries={['/projects/KAN/issues?layout=list']}>
        <Sidebar projectKey="KAN" projectName="kanban" modulesEnabled={true} />
      </MemoryRouter>,
    );

    expect(screen.getByRole('link', { name: /Issues view/i })).toBeDefined();
    expect(screen.getByRole('link', { name: /Board view/i })).toBeDefined();
    expect(screen.getByRole('link', { name: /Table view/i })).toBeDefined();
    expect(screen.getByRole('link', { name: /Calendar view/i })).toBeDefined();
    expect(screen.getByRole('link', { name: /Timeline view/i })).toBeDefined();

    const listViewLink = screen.getByRole('link', { name: /Issues view/i });
    expect(listViewLink.getAttribute('href')).toBe('/projects/KAN/issues?layout=list');
  });

  it('toggles sidebar collapse via header button next to workspace switcher', () => {
    const onToggle = vi.fn();
    render(
      <MemoryRouter>
        <Sidebar onToggleCollapse={onToggle} />
      </MemoryRouter>,
    );

    const collapseBtn = screen.getByRole('button', { name: 'Collapse navigation sidebar' });
    expect(collapseBtn).toBeDefined();

    act(() => {
      collapseBtn.click();
    });

    expect(onToggle).toHaveBeenCalledTimes(1);
  });

  it('highlights table, calendar, timeline subnav items and custom fields page', () => {
    // 1. Table layout
    const { unmount: u1 } = render(
      <MemoryRouter initialEntries={['/projects/KAN/issues?layout=table']}>
        <Sidebar projectKey="KAN" activePath="/projects/KAN/issues" />
      </MemoryRouter>,
    );
    expect(screen.getByRole('link', { name: 'Table view' }).className).toContain('kb-subnav-active');
    u1();

    // 2. Calendar layout
    const { unmount: u2 } = render(
      <MemoryRouter initialEntries={['/projects/KAN/issues?layout=calendar']}>
        <Sidebar projectKey="KAN" activePath="/projects/KAN/issues" />
      </MemoryRouter>,
    );
    expect(screen.getByRole('link', { name: 'Calendar view' }).className).toContain('kb-subnav-active');
    u2();

    // 3. Timeline layout
    const { unmount: u3 } = render(
      <MemoryRouter initialEntries={['/projects/KAN/issues?layout=timeline']}>
        <Sidebar projectKey="KAN" activePath="/projects/KAN/issues" />
      </MemoryRouter>,
    );
    expect(screen.getByRole('link', { name: 'Timeline view' }).className).toContain('kb-subnav-active');
    u3();

    // 4. Project settings sub-path highlights Project Settings (Workflows & Custom Fields removed from tree)
    const { unmount: u4 } = render(
      <MemoryRouter initialEntries={['/projects/KAN/settings/custom-fields']}>
        <Sidebar projectKey="KAN" activePath="/projects/KAN/settings/custom-fields" />
      </MemoryRouter>,
    );
    const projectSettingsLink = screen.getByRole('link', { name: 'Project Settings' });
    expect(projectSettingsLink.getAttribute('aria-current')).toBe('page');
    expect(screen.queryByRole('link', { name: 'Custom Fields' })).toBeNull();
    u4();
  });

  it('renders Workspace Settings in workspace dropdown for admin and reacts to kb:project-created event', async () => {
    const adminUser = {
      is_server_admin: true,
      is_workspace_admin: true,
    };

    render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar user={adminUser} />
      </MemoryRouter>,
    );

    // Open workspace switcher dropdown
    const switcherBtn = screen.getByRole('button', { name: /Workspace switcher:/i });
    fireEvent.click(switcherBtn);

    const wsSettingsLink = screen.getByRole('option', { name: /Workspace Settings/i });
    expect(wsSettingsLink).toBeDefined();

    // Clicking Workspace Settings closes dropdown
    fireEvent.click(wsSettingsLink);
    expect(screen.queryByRole('option', { name: /Workspace Settings/i })).toBeNull();

    // Dispatch kb:project-created custom event
    act(() => {
      window.dispatchEvent(
        new CustomEvent('kb:project-created', {
          detail: {
            identifier: 'ALPHA',
            name: 'Alpha Project',
            modules_enabled: false,
          },
        }),
      );
    });

    await waitFor(() => {
      expect(screen.getByText('Alpha Project')).toBeDefined();
    });
  });

  it('covers kb:project-created edge cases: key fallback, duplicate prevention, and null detail', async () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar />
      </MemoryRouter>,
    );

    // 1. Project with key instead of identifier
    act(() => {
      window.dispatchEvent(
        new CustomEvent('kb:project-created', {
          detail: {
            key: 'BETA',
            name: 'Beta Project',
            modules_enabled: true,
          },
        }),
      );
    });

    await waitFor(() => {
      expect(screen.getByText('Beta Project')).toBeDefined();
    });

    // 2. Duplicate project does not duplicate
    act(() => {
      window.dispatchEvent(
        new CustomEvent('kb:project-created', {
          detail: {
            key: 'BETA',
            name: 'Beta Project',
          },
        }),
      );
    });

    // 3. Null or invalid detail does nothing
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:project-created', { detail: null }));
      window.dispatchEvent(new CustomEvent('kb:project-created', { detail: { name: 123 } }));
    });
  });

  it('handles workspace switch to workspace without projects and sets CSRF token', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL) => {
      const urlStr = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (urlStr.includes('/switch')) {
        return Promise.resolve(new Response(JSON.stringify({ csrf_token: 'new-csrf-token-abc' }), { status: 200 }));
      }
      if (urlStr.includes('/workspaces')) {
        return Promise.resolve(new Response(
          JSON.stringify([
            { id: 'ws-1', name: 'Primary', slug: 'primary', is_current: false },
            { id: 'ws-empty', name: 'Empty Workspace', slug: 'empty', is_current: true },
          ]),
          { status: 200 },
        ));
      }
      if (urlStr.includes('/projects')) {
        return Promise.resolve(new Response(JSON.stringify([]), { status: 200 }));
      }
      return Promise.resolve(new Response('{}', { status: 200 }));
    });

    render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar user={{ is_server_admin: true }} />
      </MemoryRouter>,
    );

    // Open switcher
    const switcherBtn = screen.getByRole('button', { name: /Workspace switcher:/i });
    fireEvent.click(switcherBtn);

    // Click workspace item if available
    const items = screen.getAllByRole('option');
    const firstItem = items[0];
    if (firstItem) {
      act(() => {
        fireEvent.click(firstItem);
      });
      await waitFor(() => {
        expect(screen.queryByRole('listbox')).toBeNull();
      });
    }
  });

  it('handles project expand toggle and custom create project events', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL) => {
      const urlStr = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (urlStr.includes('/projects')) {
        return Promise.resolve(new Response(
          JSON.stringify([
            { key: 'PRJ1', name: 'Project One', modules_enabled: false },
          ]),
          { status: 200 },
        ));
      }
      return Promise.resolve(new Response(JSON.stringify([]), { status: 200 }));
    });

    render(
      <MemoryRouter initialEntries={['/projects/PRJ1/issues']}>
        <Sidebar
          projectKey="PRJ1"
          projectName="Project One"
          modulesEnabled={false}
        />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Project: Project One' })).toBeDefined();
    });

    const expandBtn = screen.getByRole('button', { name: 'Project: Project One' });
    expect(expandBtn.getAttribute('aria-expanded')).toBe('true');
    fireEvent.click(expandBtn);
    expect(expandBtn.getAttribute('aria-expanded')).toBe('false');
    fireEvent.click(expandBtn);
    expect(expandBtn.getAttribute('aria-expanded')).toBe('true');

    // Trigger kb:open-create-project event
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-create-project'));
    });
    expect(screen.getByRole('dialog', { name: 'Create project' })).toBeDefined();

    // Close create project modal
    const cancelBtn = screen.getByRole('button', { name: 'Cancel' });
    fireEvent.click(cancelBtn);

    // Trigger + Project button
    const addProjectBtn = screen.getByRole('button', { name: 'Create project' });
    fireEvent.click(addProjectBtn);
    expect(screen.getByRole('dialog', { name: 'Create project' })).toBeDefined();
  });

  it('handles workspace switch without csrf_token in response and routes to first project', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL) => {
      const urlStr = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (urlStr.includes('/switch')) {
        // Return without csrf_token
        return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
      }
      if (urlStr.includes('/workspaces')) {
        return Promise.resolve(new Response(
          JSON.stringify([
            { id: 'ws-1', name: 'Workspace A', slug: 'ws-a', is_current: false },
            { id: 'ws-2', name: 'Workspace B', slug: 'ws-b', is_current: true },
          ]),
          { status: 200 },
        ));
      }
      if (urlStr.includes('/projects')) {
        return Promise.resolve(new Response(
          JSON.stringify([
            { identifier: 'PRJ2', name: 'Project Two', modules_enabled: true },
          ]),
          { status: 200 },
        ));
      }
      return Promise.resolve(new Response('{}', { status: 200 }));
    });

    render(
      <MemoryRouter initialEntries={['/projects/PRJ1/issues']}>
        <Sidebar
          user={{ is_server_admin: true }}
          projectKey="PRJ1"
          projectName="Project One"
          modulesEnabled={true}
        />
      </MemoryRouter>,
    );

    const switcherBtn = screen.getByRole('button', { name: /Workspace switcher:/i });
    fireEvent.click(switcherBtn);

    const items = screen.getAllByRole('option');
    const firstItem = items[0];
    if (firstItem) {
      act(() => {
        fireEvent.click(firstItem);
      });
      await waitFor(() => {
        expect(screen.queryByRole('listbox')).toBeNull();
      });
    }

    await waitFor(() => {
      expect(screen.getByText('Project Two')).toBeDefined();
    });
  });

  it('covers workspace dedup branches, items envelope, and switch csrf token', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/v1/workspaces') && !url.includes('/switch')) {
        return Promise.resolve(new Response(JSON.stringify([
          { id: 'w1', name: 'Default Workspace' },
          { id: 'w1', name: 'Default Workspace' }, // duplicate id
          { id: 'w2', name: 'Default Workspace' }, // duplicate default workspace name
          { id: '', name: '' },
          { id: 'w3', name: 'Other', slug: 'other' },
        ]), { status: 200 }));
      }
      if (url.includes('/switch')) {
        return Promise.resolve(new Response(JSON.stringify({ csrf_token: 'new-csrf-123' }), { status: 200 }));
      }
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(new Response(JSON.stringify({
          items: [
            { identifier: 'ENV1', name: 'Envelope Project' }, // tests identifier & modules_enabled fallback
          ],
        }), { status: 200 }));
      }
      return Promise.resolve(new Response('{}', { status: 200 }));
    });

    render(
      <MemoryRouter initialEntries={['/projects/ENV1/issues']}>
        <Sidebar projectKey="ENV1" projectName="Envelope Project" modulesEnabled={true} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getAllByText('Envelope Project').length).toBeGreaterThan(0);
    });

    const switcherBtn = screen.getByRole('button', { name: /Workspace switcher:/i });
    fireEvent.click(switcherBtn);
    const items = screen.getAllByRole('option');
    const firstMenuItem = items[0];
    if (firstMenuItem) {
      act(() => {
        fireEvent.click(firstMenuItem);
      });
    }

    await waitFor(() => {
      expect(screen.getAllByText('Envelope Project').length).toBeGreaterThan(0);
    });
  });

  it('covers deduplicatedWorkspaces edge fallbacks, null workspace current, and empty project list', async () => {
    const mockWorkspaces = [
      { id: '', name: '', slug: '', is_current: false },
      { id: 'ws-dup-name', name: 'default workspace', slug: 'default-1', is_current: false },
      { id: 'ws-dup-name-2', name: 'default workspace', slug: 'default-2', is_current: false },
    ];

    global.fetch = vi.fn().mockImplementation((req: RequestInfo | URL) => {
      const url = typeof req === 'string' ? req : 'url' in req ? req.url : String(req);
      if (url.includes('/api/v1/workspaces')) {
        return Promise.resolve(new Response(JSON.stringify(mockWorkspaces), { status: 200 }));
      }
      if (url.includes('/switch')) {
        return Promise.resolve(new Response(JSON.stringify({ csrf_token: 'csrf' }), { status: 200 }));
      }
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(new Response(JSON.stringify([]), { status: 200 }));
      }
      return Promise.resolve(new Response('{}', { status: 200 }));
    });

    render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar projectKey="KAN" projectName="Kanban" modulesEnabled={false} user={undefined} />
      </MemoryRouter>,
    );

    // Default workspace fallback when none has is_current
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Workspace switcher:/i })).toBeDefined();
    });

    const switcherBtn = screen.getByRole('button', { name: /Workspace switcher:/i });
    fireEvent.click(switcherBtn);
    const items = screen.getAllByRole('option');
    const firstItem = items[0];
    if (firstItem) {
      act(() => {
        fireEvent.click(firstItem);
      });
      await waitFor(() => {
        expect(screen.queryByRole('listbox')).toBeNull();
      });
    }
  });

  it('covers no-projects empty state, custom events, and project expand toggle', async () => {
    let mockProjects: { identifier: string; name: string; modules_enabled?: boolean }[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes('/api/v1/workspaces') && !url.includes('/switch')) {
        return Promise.resolve(new Response(JSON.stringify([{ id: 'ws-out', name: 'Outside WS' }]), { status: 200 }));
      }
      if (url.includes('/switch')) {
        return Promise.resolve(new Response(JSON.stringify({ csrf_token: 'csrf-outside' }), { status: 200 }));
      }
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(new Response(JSON.stringify(mockProjects), { status: 200 }));
      }
      return Promise.resolve(new Response('{}', { status: 200 }));
    });

    const { unmount } = render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar projectKey="" projectName="" modulesEnabled={false} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('sidebar-no-projects')).toBeDefined();
    });

    // Test workspace switch
    const switcherBtn = screen.getByRole('button', { name: /Workspace switcher:/i });
    fireEvent.click(switcherBtn);
    const menuItems = screen.getAllByRole('option');
    const firstWs = menuItems[0];
    if (firstWs) {
      act(() => {
        fireEvent.click(firstWs);
      });
      await waitFor(() => {
        expect(screen.queryByRole('listbox')).toBeNull();
      });
    }

    // 2. Dispatch custom events
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-create-project'));
    });
    expect(screen.getByTestId('create-project-modal')).toBeDefined();

    mockProjects = [{ identifier: 'EVT-PRJ', name: 'Event Project', modules_enabled: false }];
    act(() => {
      window.dispatchEvent(
        new CustomEvent('kb:project-created', {
          detail: { identifier: 'EVT-PRJ', name: 'Event Project', modules_enabled: false },
        }),
      );
    });

    await waitFor(() => {
      expect(screen.getByText('Event Project')).toBeDefined();
    });

    // 3. Toggle expand / collapse project
    const expandBtn = await screen.findByRole('button', { name: 'Project: Event Project' });
    expect(expandBtn.getAttribute('aria-expanded')).toBe('true');
    fireEvent.click(expandBtn);
    expect(expandBtn.getAttribute('aria-expanded')).toBe('false');

    // 4. Dispatch kb:workspace-created event
    act(() => {
      window.dispatchEvent(
        new CustomEvent('kb:workspace-created', {
          detail: { id: 'ws-new-created', name: 'New Created Workspace' },
        }),
      );
    });

    unmount();
  });

  it('covers remaining branches: outside click, escape key, mobile tab cycle, fetch fallbacks, and local collapse', () => {
    // 1. fetchWorkspaces with non-array response & fetchProjects with error res
    const fetchSpy = vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const u = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (u.includes('/workspaces/current')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve({ notAnArray: true }) } as unknown as Response);
      }
      if (u.includes('/projects')) {
        return Promise.resolve({ ok: false, status: 500 } as unknown as Response);
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) } as unknown as Response);
    });

    // 2. Local collapse without onToggleCollapse prop
    localStorage.removeItem('kb.sidebar');
    const { unmount } = render(
      <MemoryRouter>
        <Sidebar />
      </MemoryRouter>,
    );

    const collapseBtn = screen.getByRole('button', { name: 'Collapse navigation sidebar' });
    act(() => {
      collapseBtn.click();
    });
    expect(localStorage.getItem('kb.sidebar')).toBe('collapsed');
    act(() => {
      collapseBtn.click();
    });
    expect(localStorage.getItem('kb.sidebar')).toBe('open');

    // 3. Workspace dropdown escape key and outside click
    const switcherBtn = screen.getByRole('button', { name: /Workspace switcher:/i });
    act(() => {
      switcherBtn.click();
    });
    expect(screen.getByRole('listbox')).toBeDefined();

    // Escape key
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('listbox')).toBeNull();

    // Outside click
    act(() => {
      switcherBtn.click();
    });
    expect(screen.getByRole('listbox')).toBeDefined();
    fireEvent.mouseDown(document.body);
    expect(screen.getByRole('listbox')).toBeDefined();
    fireEvent.mouseUp(document.body);
    expect(screen.queryByRole('listbox')).toBeNull();

    unmount();
    fetchSpy.mockRestore();
  });

  it('extractProjectKeyFromPath extracts project keys from project and workspace routes', () => {
    expect(extractProjectKeyFromPath('/projects/KAN/issues')).toBe('KAN');
    expect(extractProjectKeyFromPath('/projects/SEC')).toBe('SEC');
    expect(extractProjectKeyFromPath('/projects/PRJ-123/settings/workflows?foo=bar')).toBe('PRJ-123');
    expect(extractProjectKeyFromPath('/w/engineering/p/SEC/cycles')).toBe('SEC');
    expect(extractProjectKeyFromPath('/w/my-ws/p/OPS')).toBe('OPS');
    expect(extractProjectKeyFromPath('/w/default/projects/CORE/settings#hash')).toBe('CORE');
    expect(extractProjectKeyFromPath('/')).toBeNull();
    expect(extractProjectKeyFromPath('/drafts')).toBeNull();
    expect(extractProjectKeyFromPath('/your-work')).toBeNull();
    expect(extractProjectKeyFromPath('/stickies')).toBeNull();
    expect(extractProjectKeyFromPath('/docs')).toBeNull();
    expect(extractProjectKeyFromPath('/about')).toBeNull();
    expect(extractProjectKeyFromPath('')).toBeNull();
    expect(extractProjectKeyFromPath(null)).toBeNull();
    expect(extractProjectKeyFromPath(undefined)).toBeNull();
  });

  it('auto-collapses non-focused projects on route navigation or sub-route clicks while preserving manual toggles (KAN-53)', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                { identifier: 'KAN', name: 'kanban', modules_enabled: true },
                { identifier: 'SEC', name: 'Security', modules_enabled: true },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response('[]', { status: 200 }));
    });

    // 1. Initial render on /projects/KAN/issues: KAN should be expanded, SEC collapsed
    const { unmount } = render(
      <MemoryRouter initialEntries={['/projects/KAN/issues']}>
        <Sidebar projectKey="KAN" projectName="kanban" modulesEnabled={true} />
      </MemoryRouter>,
    );

    const kanRow = await screen.findByRole('button', { name: 'Project: kanban' });
    const secRow = await screen.findByRole('button', { name: 'Project: Security' });

    expect(kanRow.getAttribute('aria-expanded')).toBe('true');
    expect(secRow.getAttribute('aria-expanded')).toBe('false');

    // KAN subitems present, SEC subitems absent
    expect(screen.getByRole('link', { name: /Issues view/i })).toBeDefined();

    // 2. Manual expand SEC via arrow button: preserves manual toggle independently
    act(() => {
      secRow.click();
    });
    expect(secRow.getAttribute('aria-expanded')).toBe('true');
    expect(kanRow.getAttribute('aria-expanded')).toBe('true');

    // 3. Manual collapse KAN via arrow button: KAN collapsed, SEC still expanded
    act(() => {
      kanRow.click();
    });
    expect(kanRow.getAttribute('aria-expanded')).toBe('false');
    expect(secRow.getAttribute('aria-expanded')).toBe('true');

    // Re-expand KAN manually
    act(() => {
      kanRow.click();
    });
    expect(kanRow.getAttribute('aria-expanded')).toBe('true');
    expect(secRow.getAttribute('aria-expanded')).toBe('true');

    // 4. Click sub-route under SEC (e.g., Work Items or Cycles or subitems container):
    // Auto-collapses non-focused project (KAN) to false and keeps SEC true!
    const secSubitems = document.querySelectorAll('.kb-project-subitems');
    expect(secSubitems.length).toBe(2);
    const secLinks = screen.getAllByRole('link', { name: /Cycles/i });
    expect(secLinks.length).toBe(2);
    act(() => {
      secLinks[1]?.click();
    });
    expect(secRow.getAttribute('aria-expanded')).toBe('true');
    expect(kanRow.getAttribute('aria-expanded')).toBe('false');

    unmount();
  });

  it('preserves manual expand/collapse state when on non-project route / and updates on navigation (KAN-53)', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                { identifier: 'KAN', name: 'kanban', modules_enabled: true },
                { identifier: 'SEC', name: 'Security', modules_enabled: true },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response('[]', { status: 200 }));
    });

    // Render on / (non-project route): both projects default to expanded
    const { rerender } = render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar activePath="/" />
      </MemoryRouter>,
    );

    const kanRow = await screen.findByRole('button', { name: 'Project: kanban' });
    const secRow = await screen.findByRole('button', { name: 'Project: Security' });

    expect(kanRow.getAttribute('aria-expanded')).toBe('true');
    expect(secRow.getAttribute('aria-expanded')).toBe('true');

    // Manually collapse KAN on /
    act(() => {
      kanRow.click();
    });
    expect(kanRow.getAttribute('aria-expanded')).toBe('false');
    expect(secRow.getAttribute('aria-expanded')).toBe('true');

    // Navigate to /stickies (another non-project route): manual state preserved!
    rerender(
      <MemoryRouter initialEntries={['/stickies']}>
        <Sidebar activePath="/stickies" />
      </MemoryRouter>,
    );
    expect(kanRow.getAttribute('aria-expanded')).toBe('false');
    expect(secRow.getAttribute('aria-expanded')).toBe('true');

    // Navigate to /w/default/p/SEC/issues: focuses SEC, auto-collapses non-focused KAN
    rerender(
      <MemoryRouter initialEntries={['/w/default/p/SEC/issues']}>
        <Sidebar activePath="/w/default/p/SEC/issues" />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(secRow.getAttribute('aria-expanded')).toBe('true');
      expect(kanRow.getAttribute('aria-expanded')).toBe('false');
    });

    // Navigate to /projects/KAN/issues: focuses KAN, auto-collapses SEC
    rerender(
      <MemoryRouter initialEntries={['/projects/KAN/issues']}>
        <Sidebar activePath="/projects/KAN/issues" />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(kanRow.getAttribute('aria-expanded')).toBe('true');
      expect(secRow.getAttribute('aria-expanded')).toBe('false');
    });
  });

  it('handles workspace created callback from CreateWorkspaceModal and switches workspace', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/workspaces') && init?.method === 'POST') {
        return Promise.resolve(
          new Response(
            JSON.stringify({ id: 'created-ws', name: 'Created WS', slug: 'created-ws' }),
            { status: 201, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.includes('/switch')) {
        return Promise.resolve(new Response(JSON.stringify({ csrf_token: 'ws-csrf' }), { status: 200 }));
      }
      return Promise.resolve(new Response('[]', { status: 200 }));
    });

    render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar user={{ is_server_admin: true }} projectKey="KAN" projectName="kanban" />
      </MemoryRouter>,
    );

    // Open workspace dropdown
    const switcherBtn = screen.getByRole('button', { name: /Workspace switcher:/i });
    act(() => {
      switcherBtn.click();
    });

    // Click "+ Create New Workspace"
    const createWsBtn = screen.getByRole('option', { name: /Create New Workspace/i });
    act(() => {
      createWsBtn.click();
    });

    const modal = screen.getByRole('dialog', { name: 'Create New Workspace' });
    expect(modal).toBeDefined();

    const nameInput = screen.getByLabelText(/Workspace Name/i);
    act(() => {
      fireEvent.change(nameInput, { target: { value: 'New Test WS' } });
    });

    const submitBtn = screen.getByRole('button', { name: 'Create Workspace' });
    act(() => {
      fireEvent.click(submitBtn);
    });

    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: 'Create New Workspace' })).toBeNull();
    });
  });

  it('covers remaining branch variations for coverage threshold (KAN-53)', async () => {
    // 1. isOpen = false
    const { unmount: uClosed } = render(
      <MemoryRouter>
        <Sidebar isOpen={false} />
      </MemoryRouter>,
    );
    expect(document.querySelector('.kb-sidebar-scrim-active')).toBeNull();
    uClosed();

    // 2. /settings/workspace marks footer link active when canManageWorkspaceSettings is true
    const { unmount: uHelp } = render(
      <MemoryRouter initialEntries={['/settings/workspace']}>
        <Sidebar activePath="/settings/workspace" canManageWorkspaceSettings={true} />
      </MemoryRouter>,
    );
    expect(screen.getByTestId('sidebar-workspace-settings-link').getAttribute('aria-current')).toBe('page');
    uHelp();

    // 3. Layout board active subnav
    const { unmount: uBoard } = render(
      <MemoryRouter initialEntries={['/projects/KAN/issues?layout=board']}>
        <Sidebar projectKey="KAN" activePath="/projects/KAN/issues" />
      </MemoryRouter>,
    );
    expect(screen.getByRole('link', { name: 'Board view' }).className).toContain('kb-subnav-active');
    uBoard();

    // 4. User permissions branches: is_server_admin true, is_workspace_admin false
    const { unmount: uAdmin1 } = render(
      <MemoryRouter>
        <Sidebar user={{ is_server_admin: true, is_workspace_admin: false }} />
      </MemoryRouter>,
    );
    expect(screen.getByRole('button', { name: 'Create project' })).toBeDefined();
    uAdmin1();

    // 5. User permissions: viewer role (canCreateProject false, no sidebar-new-item-btn)
    const { unmount: uViewer } = render(
      <MemoryRouter>
        <Sidebar user={{ is_server_admin: false, is_workspace_admin: false, workspace_role: 'VIEWER' }} />
      </MemoryRouter>,
    );
    expect(screen.queryByRole('button', { name: 'Create project' })).toBeNull();
    expect(screen.queryByTestId('sidebar-new-item-btn')).toBeNull();
    expect(screen.queryByTestId('sidebar-workspace-settings-link')).toBeNull();
    uViewer();

    // 6. fetchProjects array payload & invalid item handling
    const fetchSpy = vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL) => {
      const u = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (u.includes('/api/v1/projects')) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              { key: 'DIR1', name: 'Direct Array Project' },
              { key: '', name: 'Invalid' },
              { key: 'INV2', name: 123 },
            ]),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response('[]', { status: 200 }));
    });

    const { unmount: uArray } = render(
      <MemoryRouter>
        <Sidebar />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByText('Direct Array Project')).toBeDefined();
    });
    uArray();
    fetchSpy.mockRestore();

    // 7. Sidebar omits action bar on project issues route (moved to Topbar in KAN-573)
    const { unmount: uOnIssues } = render(
      <MemoryRouter initialEntries={['/projects/KAN/issues']}>
        <Sidebar projectKey="KAN" activePath="/projects/KAN/issues" />
      </MemoryRouter>,
    );
    expect(screen.queryByTestId('sidebar-action-bar')).toBeNull();
    expect(screen.queryByTestId('sidebar-new-item-btn')).toBeNull();
    uOnIssues();

    // 8. projectList merge with undefined projectName and non-array workspaces
    const fetchSpy2 = vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL) => {
      const u = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (u.includes('/api/v1/workspaces')) {
        return Promise.resolve(new Response(JSON.stringify({ notAnArray: true }), { status: 200 }));
      }
      if (u.includes('/api/v1/projects')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                { identifier: 'KAN', name: 'Existing Kanban', modules_enabled: true },
                { identifier: 'NO_MODS', name: 'No Mod Project' },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response('{}', { status: 200 }));
    });

    const { unmount: uMerge } = render(
      <MemoryRouter>
        <Sidebar projectKey="KAN" />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getAllByText('Existing Kanban').length).toBeGreaterThan(0);
    });
    uMerge();
    fetchSpy2.mockRestore();

    // 9. Mobile key down non-escape, non-tab key
    const triggerRef = { current: document.createElement('button') };
    const { unmount: uKey } = render(
      <MemoryRouter>
        <Sidebar isOpen={true} triggerButtonRef={triggerRef} />
      </MemoryRouter>,
    );
    const dialog = screen.getByRole('dialog', { name: 'Sidebar navigation' });
    fireEvent.keyDown(dialog, { key: 'ArrowDown' });
    uKey();

    // 10. User with workspace_admin=true, server_admin=false; user with undefined admin flags
    const { unmount: uWsAdmin } = render(
      <MemoryRouter>
        <Sidebar user={{ is_workspace_admin: true, is_server_admin: false }} />
      </MemoryRouter>,
    );
    expect(screen.getByRole('button', { name: 'Create project' })).toBeDefined();
    uWsAdmin();

    const { unmount: uUndefAdmin } = render(
      <MemoryRouter>
        <Sidebar user={{ workspace_role: 'MEMBER' }} />
      </MemoryRouter>,
    );
    expect(screen.queryByRole('button', { name: 'Create project' })).toBeNull();
    uUndefAdmin();

    // 11. fetchProjects with empty object (data.items ?? [] fallback)
    const fetchSpyEmpty = vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL) => {
      const u = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (u.includes('/api/v1/projects')) {
        return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
      }
      return Promise.resolve(new Response('[]', { status: 200 }));
    });
    const { unmount: uEmptyItems } = render(
      <MemoryRouter>
        <Sidebar />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('sidebar-no-projects')).toBeDefined();
    });
    uEmptyItems();
    fetchSpyEmpty.mockRestore();
  });

  it('KAN-58: Mobile Sidebar Dismiss & Navigation Auto-Close', () => {
    const onCloseSpy = vi.fn();
    const onToggleSpy = vi.fn();

    render(
      <MemoryRouter initialEntries={['/projects/KAN']}>
        <Sidebar
          isOpen={true}
          onClose={onCloseSpy}
          onToggleCollapse={onToggleSpy}
          projectKey="KAN"
          projectName="kanban"
        />
      </MemoryRouter>,
    );

    // 1. Close button in mobile overlay calls onClose, NOT desktop handleToggleCollapse
    const closeBtn = screen.getByRole('button', { name: 'Collapse navigation sidebar' });
    act(() => {
      closeBtn.click();
    });
    expect(onCloseSpy).toHaveBeenCalledTimes(1);
    expect(onToggleSpy).not.toHaveBeenCalled();

    // 2. Clicking any nav link in mobile overlay automatically closes the sidebar
    const homeLink = screen.getByRole('link', { name: /Home/i });
    act(() => {
      homeLink.click();
    });
    expect(onCloseSpy).toHaveBeenCalledTimes(2);
  });

  it('KAN-569: renders pinned 52px workspace & project bars, action bar after project bar, scroll region, and pinned footer with zero nested interactives or lightning emoji', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/workspaces')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'ws-eng',
                  name: 'Engineering Core',
                  slug: 'eng-core',
                  is_current: true,
                  icon_type: 'emoji',
                  icon_emoji: '🚀',
                },
                {
                  id: 'ws-ops',
                  name: 'Operations',
                  slug: 'ops',
                  is_current: false,
                  icon_type: 'letters',
                },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.includes('/api/v1/projects/KAN')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              identifier: 'KAN',
              name: 'Kanban Platform',
              icon_type: 'emoji',
              icon_emoji: '🧩',
              workspace_id: 'ws-eng',
              workspace_name: 'Engineering Core',
              workspace_slug: 'eng-core',
              workspace_icon_type: 'emoji',
              workspace_icon_emoji: '🚀',
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  identifier: 'KAN',
                  name: 'Kanban Platform',
                  icon_type: 'emoji',
                  icon_emoji: '🧩',
                  modules_enabled: true,
                },
                {
                  identifier: 'SEC',
                  name: 'Security Vault',
                  icon_type: 'image',
                  icon_url: '/api/v1/projects/SEC/icon',
                  modules_enabled: true,
                },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response('{}', { status: 200 }));
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { container } = render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/projects/KAN/issues?layout=board']}>
          <Sidebar
            projectKey="KAN"
            projectName="Kanban Platform"
            modulesEnabled={true}
            user={{ is_workspace_admin: true }}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('sidebar-workspace-home-link').textContent).toContain('Engineering Core');
    });

    const aside = container.querySelector('aside.kb-sidebar');
    expect(aside).not.toBeNull();
    const children = Array.from(aside?.children ?? []);
    expect(children[0]?.getAttribute('data-testid')).toBe('sidebar-workspace-bar');
    expect(children[1]?.getAttribute('data-testid')).toBe('sidebar-project-bar');
    expect(children[2]?.getAttribute('data-testid')).toBe('sidebar-scroll-region');
    expect(children[3]?.getAttribute('data-testid')).toBe('sidebar-footer');
    expect(screen.getByTestId('sidebar-workspace-settings-link').textContent).toContain('Engineering Core Settings');
    expect(screen.queryByTestId('sidebar-action-bar')).toBeNull();

    // Zero nested interactives, zero inline styles, zero hardcoded lightning emoji
    expect(aside?.querySelectorAll('a button, button a').length).toBe(0);
    expect(aside?.querySelectorAll('[style]').length).toBe(0);
    expect(aside?.textContent.includes('⚡')).toBe(false);

    // Workspace bar controls
    const collapseBtn = screen.getByTestId('sidebar-collapse-btn');
    expect(collapseBtn.getAttribute('aria-expanded')).toBe('true');
    expect(collapseBtn.querySelector('[data-testid="sidebar-workspace-avatar"]')?.textContent).toContain('🚀');
    expect(screen.getByTestId('sidebar-workspace-home-link').getAttribute('href')).toBe('/');

    // Project bar controls
    const projectLink = screen.getByTestId('sidebar-project-link');
    expect(projectLink.getAttribute('href')).toBe('/projects/KAN/issues?layout=board');
    expect(projectLink.textContent).toContain('Kanban Platform');
    expect(screen.getByTestId('sidebar-project-avatar').textContent).toContain('🧩');

    // Open project switcher dropdown, test keyboard nav, outside click, and project switch
    const projSwitcherBtn = screen.getByTestId('sidebar-project-switcher-btn');
    fireEvent.click(projSwitcherBtn);
    const projCombo = screen.getByTestId('sidebar-project-combobox-input');
    const projMenu = screen.getByTestId('sidebar-project-dropdown');
    expect(projMenu.getAttribute('role')).toBe('listbox');
    expect(screen.getByTestId('sidebar-project-dropdown-item-KAN').textContent).toContain('✓');
    expect(screen.getByTestId('sidebar-project-dropdown-item-SEC').textContent).toContain('Security Vault');

    const menuItems = Array.from(projMenu.querySelectorAll<HTMLElement>('[role="option"]'));
    expect(projCombo.getAttribute('aria-activedescendant')).toBe(menuItems[0]?.id);
    fireEvent.keyDown(projCombo, { key: 'ArrowDown' });
    expect(projCombo.getAttribute('aria-activedescendant')).toBe(menuItems[1]?.id);
    fireEvent.keyDown(projCombo, { key: 'ArrowUp' });
    expect(projCombo.getAttribute('aria-activedescendant')).toBe(menuItems[0]?.id);
    fireEvent.keyDown(projCombo, { key: 'ArrowUp' });
    expect(projCombo.getAttribute('aria-activedescendant')).toBe(menuItems[menuItems.length - 1]?.id);
    fireEvent.keyDown(projCombo, { key: 'Escape' });
    expect(screen.queryByTestId('sidebar-project-dropdown')).toBeNull();

    // Outside click dismisses project dropdown
    fireEvent.click(projSwitcherBtn);
    expect(screen.getByTestId('sidebar-project-dropdown')).toBeDefined();
    fireEvent.mouseDown(document.body);
    fireEvent.mouseUp(document.body);
    expect(screen.queryByTestId('sidebar-project-dropdown')).toBeNull();

    // Click Create Project from project dropdown
    fireEvent.click(projSwitcherBtn);
    fireEvent.click(screen.getByTestId('sidebar-project-dropdown-create-btn'));
    expect(screen.getByTestId('create-project-modal')).toBeDefined();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

    // Select SEC from project dropdown
    fireEvent.click(projSwitcherBtn);
    fireEvent.click(screen.getByTestId('sidebar-project-dropdown-item-SEC'));
    expect(screen.queryByTestId('sidebar-project-dropdown')).toBeNull();

    // Global Escape closes project dropdown too
    fireEvent.click(projSwitcherBtn);
    expect(screen.getByTestId('sidebar-project-dropdown')).toBeDefined();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByTestId('sidebar-project-dropdown')).toBeNull();

    // Workspace & project update events trigger refresh cleanly
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:workspace-updated'));
      window.dispatchEvent(new CustomEvent('kb:project-updated'));
    });
  });

  it('KAN-573: omits sidebar-project-bar completely when no active project is selected on Workspace Home', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/workspaces')) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              {
                id: 'ws-1',
                name: 'Unknown Icon WS',
                slug: 'unknown-icon',
                is_current: true,
                icon_type: 'unknown-type',
              },
            ]),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(new Response(JSON.stringify({ items: [] }), { status: 200 }));
      }
      return Promise.resolve(new Response('{}', { status: 200 }));
    });

    const { unmount } = render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar activePath="/" />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('sidebar-workspace-home-link').textContent).toContain('Unknown Icon WS');
    });

    expect(screen.queryByTestId('sidebar-project-bar')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Select a project' })).toBeNull();
    expect(screen.queryByTestId('sidebar-project-link')).toBeNull();
    expect(screen.getByTestId('sidebar-no-projects').textContent).toContain('No accessible projects');
    expect(screen.getByRole('button', { name: 'Create project' })).toBeDefined();
    unmount();

    // Viewer with 0 projects -> omits sidebar-project-bar and Create project button
    render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar
          activePath="/"
          user={{ is_workspace_admin: false, is_server_admin: false, workspace_role: 'VIEWER' }}
        />
      </MemoryRouter>,
    );
    expect(screen.queryByTestId('sidebar-project-bar')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Create project' })).toBeNull();
    expect(screen.getByTestId('sidebar-no-projects').textContent).toContain('No accessible projects');
  });

  it('KAN-569: covers workspace dropdown keyboard navigation, matchMedia/resize viewport listeners, and direct project icon props', () => {
    let mqlListener: ((e: MediaQueryListEvent) => void) | null = null;
    const origMatchMediaDescriptor = Object.getOwnPropertyDescriptor(window, 'matchMedia');
    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      writable: true,
      value: vi.fn().mockImplementation((query: string) => {
        const mql = {
          matches: query.includes('1279px'),
          media: query,
          onchange: null,
          addListener: vi.fn(),
          removeListener: vi.fn(),
          addEventListener: (_ev: string, cb: (e: MediaQueryListEvent) => void) => {
            mqlListener = cb;
          },
          removeEventListener: vi.fn(),
          dispatchEvent: vi.fn(),
        };
        return mql;
      }),
    });

    const { unmount } = render(
      <MemoryRouter initialEntries={['/projects/CUSTOM/issues']}>
        <Sidebar
          isOpen={true}
          projectKey="CUSTOM"
          projectName="Custom Icon Project"
          projectIconType="emoji"
          projectIconEmoji="🎯"
          user={{ is_workspace_admin: true, is_server_admin: false }}
        />
      </MemoryRouter>,
    );

    expect(screen.getByTestId('sidebar-project-avatar').textContent).toContain('🎯');

    // Trigger matchMedia change & window resize
    act(() => {
      mqlListener?.({ matches: false } as MediaQueryListEvent);
      window.dispatchEvent(new Event('resize'));
    });

    // Open workspace dropdown and exercise keyboard navigation + non-escape global key
    const wsSwitcherBtn = screen.getByTestId('sidebar-workspace-switcher-btn');
    fireEvent.click(wsSwitcherBtn);
    const wsCombo = screen.getByTestId('sidebar-workspace-combobox-input');
    expect(screen.getByTestId('sidebar-workspace-dropdown').getAttribute('role')).toBe('listbox');
    fireEvent.keyDown(window, { key: 'a' });
    fireEvent.keyDown(wsCombo, { key: 'a' });
    fireEvent.keyDown(wsCombo, { key: 'ArrowDown' });
    fireEvent.keyDown(wsCombo, { key: 'ArrowUp' });
    fireEvent.keyDown(wsCombo, { key: 'Escape' });
    expect(screen.queryByTestId('sidebar-workspace-dropdown')).toBeNull();

    unmount();
    if (origMatchMediaDescriptor) {
      Object.defineProperty(window, 'matchMedia', origMatchMediaDescriptor);
    } else {
      delete (window as { matchMedia?: unknown }).matchMedia;
    }
  });

  it('KAN-569: covers image/letters workspace icon types, empty menu keyboard guard, and project icon merging', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/workspaces')) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              {
                id: 'ws-img',
                name: 'Image WS',
                slug: 'img-ws',
                is_current: true,
                icon_type: 'image',
                icon_url: '/api/v1/workspaces/ws-img/icon',
              },
            ]),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  identifier: 'KAN',
                  name: 'Kanban Platform',
                  icon_type: 'letters',
                  modules_enabled: true,
                },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response('{}', { status: 200 }));
    });

    const { unmount } = render(
      <MemoryRouter initialEntries={['/projects/KAN/issues']}>
        <Sidebar
          projectKey="KAN"
          projectName="Kanban Platform"
          projectIconType="image"
          projectIconEmoji={null}
          projectIconUrl="/api/v1/projects/KAN/icon"
        />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('sidebar-workspace-home-link').textContent).toContain('Image WS');
    });
    expect(screen.getByTestId('sidebar-workspace-avatar').getAttribute('data-icon-mode')).toBe('image');
    expect(screen.getByTestId('sidebar-project-avatar').getAttribute('data-icon-mode')).toBe('image');
    unmount();

    // No active project on / -> sidebar-project-bar is absent even for viewer
    vi.restoreAllMocks();
    vi.spyOn(window, 'fetch').mockImplementation(() =>
      Promise.resolve(new Response('[]', { status: 200 })),
    );
    render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar
          activePath="/"
          user={{ is_workspace_admin: false, is_server_admin: false, workspace_role: 'VIEWER' }}
        />
      </MemoryRouter>,
    );
    expect(screen.queryByTestId('sidebar-project-bar')).toBeNull();
  });

  it('KAN-601: declutters Workspace nav (omits Access & mid-tree Workspace Settings) and renders footer ONLY when canManageWorkspaceSettings === true', async () => {
    expect(canUserManageWorkspaceSettings(null)).toBe(false);
    expect(canUserManageWorkspaceSettings(undefined)).toBe(false);
    expect(canUserManageWorkspaceSettings({ workspace_role: 'WORKSPACE_ADMIN' })).toBe(true);
    expect(canUserManageWorkspaceSettings({ workspace_role: 'SERVER_ADMIN' })).toBe(true);
    expect(canUserManageWorkspaceSettings({ workspace_permissions: ['workspace:admin'] })).toBe(true);

    // 1. Viewer / standard member: zero Access button, zero mid-tree Workspace Settings, zero .kb-sidebar-footer in DOM
    const onCloseMobile = vi.fn();
    const { container: c1, unmount: u1 } = render(
      <ShellPanelsProvider>
        <MemoryRouter initialEntries={['/projects/KAN/issues']}>
          <Sidebar
            isOpen={true}
            onClose={onCloseMobile}
            projectKey="KAN"
            projectName="Platform Core"
            user={{ workspace_role: 'VIEWER', is_workspace_admin: false, is_server_admin: false }}
          />
        </MemoryRouter>
      </ShellPanelsProvider>,
    );

    expect(screen.queryByTestId('sidebar-workspace-access')).toBeNull();
    expect(screen.queryByTestId('sidebar-footer')).toBeNull();
    expect(c1.querySelector('.kb-sidebar-footer')).toBeNull();
    u1();

    // 2. Workspace admin navigating to /settings/workspace from footer link
    const { Routes: RouterRoutes, Route: RouterRoute } = await import('react-router');
    render(
      <ShellPanelsProvider>
        <MemoryRouter initialEntries={['/w/acme/p/KAN/settings/workflows']}>
          <RouterRoutes>
            <RouterRoute
              path="/w/:workspaceSlug/p/:projectKey/settings/workflows"
              element={<Sidebar projectKey="KAN" user={{ is_workspace_admin: true }} />}
            />
            <RouterRoute
              path="/settings/workspace"
              element={<div data-testid="ws-settings-dest">WS Settings</div>}
            />
          </RouterRoutes>
        </MemoryRouter>
      </ShellPanelsProvider>,
    );

    expect(screen.getByTestId('sidebar-project-settings-KAN').getAttribute('aria-current')).toBe('page');
    fireEvent.click(screen.getByTestId('sidebar-workspace-settings-link'));
    expect(screen.getByTestId('ws-settings-dest')).toBeDefined();
  });

  it('KAN-575: Shift+W expands collapsed sidebar and re-collapses on Escape; Shift+P opens transient project switcher on Workspace Home /', async () => {
    vi.stubGlobal('innerWidth', 1440);
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/workspaces')) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              { id: 'ws-1', name: 'Default Workspace', slug: 'default', is_current: true },
              { id: 'ws-2', name: 'General', slug: 'general', is_current: false },
            ]),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                { identifier: 'S101DL', name: 'Site 101' },
                { identifier: 'A543BL', name: 'Branch 543' },
              ],
              has_more: false,
              total_count: 2,
            }),
            { status: 200 },
          ),
        );
      }
      return Promise.resolve(new Response('{}', { status: 200 }));
    });

    const onExpand = vi.fn();
    const onCollapse = vi.fn();

    render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar
          activePath="/"
          isCollapsed={true}
          onExpandSidebar={onExpand}
          onCollapseSidebar={onCollapse}
        />
      </MemoryRouter>,
    );

    // Wait for initial projects preload
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Project: Site 101' })).toBeDefined();
    });

    // 1. Trigger kb:open-workspace-switcher while collapsed -> expands and focuses combobox
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-workspace-switcher'));
    });
    expect(onExpand).toHaveBeenCalledTimes(1);
    const wsCombo = screen.getByTestId<HTMLInputElement>('sidebar-workspace-combobox-input');
    expect(screen.getByTestId('sidebar-workspace-dropdown')).toBeDefined();

    // Pressing Escape without switching calls onCollapse
    fireEvent.keyDown(wsCombo, { key: 'Escape' });
    expect(onCollapse).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId('sidebar-workspace-dropdown')).toBeNull();

    // 2. Trigger kb:open-project-switcher on Workspace Home / -> mounts transient project combobox
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-project-switcher'));
    });
    const projCombo = screen.getByTestId<HTMLInputElement>('sidebar-project-combobox-input');
    expect(projCombo.value).toBe('');
    expect(screen.getByTestId('sidebar-project-dropdown-item-S101DL')).toBeDefined();
    expect(screen.getByTestId('sidebar-project-dropdown-item-A543BL')).toBeDefined();

    // Type 'S10' -> filters to S101DL, press Enter -> navigates & closes transient bar
    fireEvent.change(projCombo, { target: { value: 'S10' } });
    expect(screen.queryByTestId('sidebar-project-dropdown-item-A543BL')).toBeNull();
    fireEvent.keyDown(projCombo, { key: 'Enter' });
    expect(screen.queryByTestId('sidebar-project-dropdown')).toBeNull();
    vi.unstubAllGlobals();
  });

  it('KAN-575: covers Sidebar mobile hotkey open/escape, toggle close, blur, and remote workspace/project autocomplete', async () => {
    vi.useFakeTimers();
    const manyWorkspaces = Array.from({ length: 205 }, (_, i) => ({
      id: `ws-${String(i)}`,
      name: `Workspace ${String(i)}`,
      slug: `ws-${String(i)}`,
      is_current: i === 0,
    }));
    const fetchSpy = vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/workspaces?q=')) {
        return Promise.resolve(
          new Response(JSON.stringify([{ id: 'ws-204', name: 'Workspace 204', slug: 'ws-204' }]), { status: 200 }),
        );
      }
      if (url.includes('/api/v1/workspaces')) {
        return Promise.resolve(new Response(JSON.stringify(manyWorkspaces), { status: 200 }));
      }
      if (url.includes('/api/v1/projects/autocomplete?q=')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ items: [{ identifier: 'REM1', name: 'Remote Project 1' }], has_more: false, total_count: 1 }),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ items: [{ identifier: 'KAN', name: 'Kanban Platform' }], has_more: true, total_count: 600 }),
            { status: 200 },
          ),
        );
      }
      return Promise.resolve(new Response('{}', { status: 200 }));
    });

    vi.stubGlobal('innerWidth', 390);
    const onRequestMobileOpen = vi.fn();
    const onClose = vi.fn();

    render(
      <MemoryRouter initialEntries={['/projects/KAN/issues']}>
        <div>
          <Sidebar
            isOpen={false}
            onClose={onClose}
            onRequestMobileOpen={onRequestMobileOpen}
            projectKey="KAN"
            projectName="Kanban Platform"
          />
          <button type="button" data-testid="outside-btn-sidebar">
            Outside
          </button>
        </div>
      </MemoryRouter>,
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });

    // Mobile Shift+W calls onRequestMobileOpen & Escape closes mobile overlay
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-workspace-switcher'));
    });
    expect(onRequestMobileOpen).toHaveBeenCalledTimes(1);
    const wsCombo = screen.getByTestId('sidebar-workspace-combobox-input');
    fireEvent.change(wsCombo, { target: { value: '204' } });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(150);
    });
    expect(fetchSpy).toHaveBeenCalledWith(expect.stringContaining('/api/v1/workspaces?q=204'), expect.anything());
    fireEvent.keyDown(wsCombo, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);

    // Mobile Shift+P opens sidebar project combobox and blurs on outside button
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-project-switcher'));
    });
    const projCombo = screen.getByTestId('sidebar-project-combobox-input');
    fireEvent.change(projCombo, { target: { value: 'REM' } });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(150);
    });
    expect(fetchSpy).toHaveBeenCalledWith(expect.stringContaining('/api/v1/projects/autocomplete?q=REM'), expect.anything());
    fireEvent.blur(projCombo, { relatedTarget: screen.getByTestId('outside-btn-sidebar') });
    expect(screen.queryByTestId('sidebar-project-dropdown')).toBeNull();

    // Toggle close via switcher buttons
    const wsBtn = screen.getByTestId('sidebar-workspace-switcher-btn');
    fireEvent.click(wsBtn);
    expect(screen.getByTestId('sidebar-workspace-dropdown')).toBeDefined();
    fireEvent.mouseDown(wsBtn);
    fireEvent.click(wsBtn);
    expect(screen.queryByTestId('sidebar-workspace-dropdown')).toBeNull();

    const projBtn = screen.getByTestId('sidebar-project-switcher-btn');
    fireEvent.click(projBtn);
    expect(screen.getByTestId('sidebar-project-dropdown')).toBeDefined();
    fireEvent.mouseDown(projBtn);
    fireEvent.click(projBtn);
    expect(screen.queryByTestId('sidebar-project-dropdown')).toBeNull();

    // Switching open workspace <-> project via switcher buttons closes the other
    fireEvent.click(wsBtn);
    expect(screen.getByTestId('sidebar-workspace-dropdown')).toBeDefined();
    fireEvent.click(projBtn);
    expect(screen.queryByTestId('sidebar-workspace-dropdown')).toBeNull();
    expect(screen.getByTestId('sidebar-project-dropdown')).toBeDefined();
    fireEvent.click(wsBtn);
    expect(screen.queryByTestId('sidebar-project-dropdown')).toBeNull();
    expect(screen.getByTestId('sidebar-workspace-dropdown')).toBeDefined();

    // Hotkey cross-close on mobile
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-project-switcher'));
    });
    expect(screen.queryByTestId('sidebar-workspace-dropdown')).toBeNull();
    expect(screen.getByTestId('sidebar-project-dropdown')).toBeDefined();
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-workspace-switcher'));
    });
    expect(screen.queryByTestId('sidebar-project-dropdown')).toBeNull();
    expect(screen.getByTestId('sidebar-workspace-dropdown')).toBeDefined();

    // Desktop Shift+P is skipped when visible topbar-project-switcher-btn exists
    vi.stubGlobal('innerWidth', 1440);
    const fakeTopbarBtn = document.createElement('button');
    fakeTopbarBtn.setAttribute('data-testid', 'topbar-project-switcher-btn');
    document.body.appendChild(fakeTopbarBtn);
    fireEvent.keyDown(window, { key: 'Escape' });
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-project-switcher'));
    });
    expect(screen.queryByTestId('sidebar-project-dropdown')).toBeNull();
    document.body.removeChild(fakeTopbarBtn);

    vi.useRealTimers();
    vi.unstubAllGlobals();
    fetchSpy.mockRestore();
  });

  it('KAN-575: uncontrolled collapsed sidebar auto-expands on Shift+W and re-collapses on Escape; mobile open Sidebar closes on Workspace Settings option', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('innerWidth', 1440);
    localStorage.setItem('kb.sidebar', 'collapsed');
    const { unmount } = render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar activePath="/" />
      </MemoryRouter>,
    );
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-workspace-switcher'));
    });
    expect(localStorage.getItem('kb.sidebar')).toBe('open');
    const wsExpandInput = screen.getByTestId<HTMLInputElement>('sidebar-workspace-combobox-input');
    const sidebarEl = screen.getByLabelText('Sidebar navigation');
    // Cover transitionend (non-width no-op + width refocus after focus lost) & timer fallback
    wsExpandInput.blur();
    act(() => {
      const paddingEv = new Event('transitionend', { bubbles: false });
      Object.defineProperty(paddingEv, 'propertyName', { value: 'padding' });
      sidebarEl.dispatchEvent(paddingEv);
      const widthEv = new Event('transitionend', { bubbles: false });
      Object.defineProperty(widthEv, 'propertyName', { value: 'width' });
      sidebarEl.dispatchEvent(widthEv);
      vi.advanceTimersByTime(200);
    });
    expect(document.activeElement).toBe(wsExpandInput);
    fireEvent.keyDown(wsExpandInput, { key: 'Escape' });
    expect(localStorage.getItem('kb.sidebar')).toBe('collapsed');

    // Also cover project combobox refocus inside expanded sidebar when unfocused
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-project-switcher'));
    });
    const projExpandInput = screen.getByTestId<HTMLInputElement>('sidebar-project-combobox-input');
    projExpandInput.blur();
    act(() => {
      vi.advanceTimersByTime(200);
    });
    expect(document.activeElement).toBe(projExpandInput);
    fireEvent.keyDown(projExpandInput, { key: 'Escape' });
    localStorage.removeItem('kb.sidebar');
    unmount();
    vi.useRealTimers();

    const onClose = vi.fn();
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/workspaces')) {
        return Promise.resolve(
          new Response(JSON.stringify([{ id: 'ws-a', name: 'Workspace A', slug: 'ws-a', is_current: true }]), { status: 200 }),
        );
      }
      if (url.includes('/switch')) {
        return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
      }
      return Promise.resolve(new Response('[]', { status: 200 }));
    });
    render(
      <MemoryRouter initialEntries={['/projects/KAN/issues']}>
        <Sidebar
          isOpen={true}
          onClose={onClose}
          projectKey="KAN"
          projectName="Kanban"
          user={{ is_workspace_admin: true }}
        />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('sidebar-workspace-switcher-btn')).toBeDefined();
    });
    fireEvent.mouseDown(screen.getByTestId('sidebar-workspace-switcher-btn'));
    fireEvent.click(screen.getByTestId('sidebar-workspace-switcher-btn'));
    fireEvent.blur(screen.getByTestId('sidebar-workspace-combobox-input'), {
      relatedTarget: document.body,
    });
    expect(screen.queryByTestId('sidebar-workspace-dropdown')).toBeNull();

    fireEvent.click(screen.getByTestId('sidebar-workspace-switcher-btn'));
    fireEvent.click(screen.getByTestId('sidebar-workspace-settings-option'));
    expect(onClose).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByTestId('sidebar-workspace-switcher-btn'));
    const wsItem = screen.queryByTestId('sidebar-workspace-dropdown-item-ws-a');
    if (wsItem) {
      fireEvent.click(wsItem);
      expect(onClose).toHaveBeenCalledTimes(2);
    }

    fireEvent.mouseDown(screen.getByTestId('sidebar-project-switcher-btn'));
    fireEvent.click(screen.getByTestId('sidebar-project-switcher-btn'));
    fireEvent.click(screen.getByTestId('sidebar-project-dropdown-create-btn'));
    expect(screen.getByTestId('create-project-modal')).toBeDefined();
    vi.unstubAllGlobals();
  });
});

describe('Sidebar workspace wiki link (KAN-578)', () => {
  it('renders the Wiki link directly after Stickies pointing to /wiki', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar projectKey="KAN" projectName="kanban" modulesEnabled={true} />
      </MemoryRouter>,
    );
    const wiki = screen.getByTestId('sidebar-workspace-wiki');
    expect(wiki.getAttribute('href')).toBe('/wiki');
    expect(wiki.textContent).toContain('Wiki');
    expect(wiki.textContent).toContain('📚');
    const stickies = screen.getByRole('link', { name: /Stickies/ });
    expect(stickies.closest('li')?.nextElementSibling?.contains(wiki)).toBe(true);
    expect(wiki.getAttribute('aria-current')).toBeNull();
  });
});

describe('KAN-576 workspace creation gating and dedupe', () => {
  it('canUserCreateWorkspace fails closed and never grants on workspace admin alone', () => {
    expect(canUserCreateWorkspace(null)).toBe(false);
    expect(canUserCreateWorkspace(undefined)).toBe(false);
    expect(canUserCreateWorkspace({})).toBe(false);
    expect(canUserCreateWorkspace({ workspace_capabilities: ['CREATE_PROJECT'] })).toBe(false);
    expect(canUserCreateWorkspace({ is_server_admin: false, workspace_permissions: [] })).toBe(false);
    expect(canUserCreateWorkspace({ workspace_permissions: ['workspace:create'] })).toBe(true);
    expect(canUserCreateWorkspace({ workspace_capabilities: ['CREATE_WORKSPACE'] })).toBe(true);
    expect(canUserCreateWorkspace({ is_server_admin: true })).toBe(true);
  });

  it('dedupeWorkspaces merges strictly by id and slug keeping is_current and rich icon metadata', () => {
    const out = dedupeWorkspaces([
      { id: 'a', name: 'Alpha', slug: 'alpha', icon_type: 'letters', role: 'VIEWER' },
      { id: 'a', name: 'Alpha', slug: 'alpha', is_current: true, icon_type: 'emoji', icon_emoji: '🚀' },
      { id: 'b', name: 'Beta', slug: 'beta', icon_type: 'image', icon_url: '/x.png' },
      { id: 'b2', name: 'Beta', slug: 'BETA', icon_type: 'letters', is_current: true },
      { id: 'c', name: 'Gamma', slug: 'gamma' },
      { id: 'c', name: 'Gamma', slug: 'gamma', role: 'WORKSPACE_ADMIN' },
      { id: 'd1', name: 'Default Workspace', slug: 'default' },
      { id: 'd2', name: 'Default Workspace', slug: 'default-2', is_current: true },
      { id: '', name: 'NoId', slug: '' },
    ]);
    // Distinct id and slug are NOT collapsed even when sharing the name "Default Workspace"
    expect(out.map((w) => w.slug)).toEqual(['alpha', 'beta', 'gamma', 'default', 'default-2', '']);
    expect(out[0]).toMatchObject({ is_current: true, icon_type: 'emoji', icon_emoji: '🚀', role: 'VIEWER' });
    expect(out[1]).toMatchObject({ is_current: true, icon_type: 'image', icon_url: '/x.png' });
    expect(out[2]).toMatchObject({ role: 'WORKSPACE_ADMIN' });
    expect(out[3]).toMatchObject({ id: 'd1', name: 'Default Workspace', slug: 'default' });
    expect(out[4]).toMatchObject({ id: 'd2', name: 'Default Workspace', slug: 'default-2', is_current: true });
  });

  it('hides Create New Workspace for workspace admin but keeps Workspace Settings; shows for server admin', () => {
    vi.spyOn(window, 'fetch').mockImplementation(() =>
      Promise.resolve(new Response('[]', { status: 200 })),
    );
    const { unmount } = render(
      <MemoryRouter>
        <Sidebar user={{ is_workspace_admin: true, is_server_admin: false }} />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByTestId('sidebar-workspace-switcher-btn'));
    expect(screen.getByTestId('sidebar-workspace-settings-option')).toBeDefined();
    expect(screen.queryByTestId('sidebar-workspace-create-option')).toBeNull();
    unmount();

    render(
      <MemoryRouter>
        <Sidebar
          user={{
            is_workspace_admin: true,
            is_server_admin: false,
            workspace_permissions: ['workspace:create'],
          }}
        />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByTestId('sidebar-workspace-switcher-btn'));
    expect(screen.getByTestId('sidebar-workspace-create-option')).toBeDefined();
  });

  it('covers mobile project/workspace selection auto-close, access inspector lookup, and hotkey focus fallbacks', async () => {
    const validUuid = '018f1234-5678-7abc-8def-0123456789ab';
    vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/workspaces') && !url.includes('/switch')) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              { id: 'ws-1', name: 'Alpha', slug: 'alpha', is_current: true },
              { id: 'ws-2', name: 'Beta', slug: 'beta', is_current: false },
            ]),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [{ id: validUuid, identifier: 'KAN', name: 'Kanban', modules_enabled: true }],
              has_more: false,
            }),
            { status: 200 },
          ),
        );
      }
      return Promise.resolve(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    });

    const onClose = vi.fn();
    const { unmount } = render(
      <MemoryRouter initialEntries={['/projects/KAN/issues']}>
        <Sidebar
          isOpen={true}
          onClose={onClose}
          projectKey="KAN"
          projectName="Kanban"
          user={{ is_workspace_admin: true }}
        />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('sidebar-workspace-switcher-btn')).toBeDefined();
    });

    // Select workspace item while mobile isOpen=true -> calls onClose (via click and Enter)
    fireEvent.click(screen.getByTestId('sidebar-workspace-switcher-btn'));
    const wsInput = screen.getByTestId('sidebar-workspace-combobox-input');
    fireEvent.keyDown(wsInput, { key: 'ArrowDown' });
    fireEvent.keyDown(wsInput, { key: 'Enter' });
    expect(onClose).toHaveBeenCalled();

    onClose.mockClear();
    fireEvent.click(screen.getByTestId('sidebar-workspace-switcher-btn'));
    const betaOpt = await screen.findByRole('option', { name: /Beta/i });
    fireEvent.click(betaOpt);
    expect(onClose).toHaveBeenCalled();

    // Select project item while mobile isOpen=true -> calls onClose
    onClose.mockClear();
    fireEvent.click(screen.getByTestId('sidebar-project-switcher-btn'));
    const kanOpt = await screen.findByRole('option', { name: /Kanban/i });
    fireEvent.click(kanOpt);
    expect(onClose).toHaveBeenCalled();

    // Hotkey when document.activeElement is null/non-HTMLElement fallback & switching between open comboboxes
    window.dispatchEvent(new CustomEvent('kb:open-workspace-switcher'));
    window.dispatchEvent(new CustomEvent('kb:open-project-switcher'));
    window.dispatchEvent(new CustomEvent('kb:open-workspace-switcher'));

    unmount();

    // Cover desktop workspace select (isOpen=false), CreateProjectModal duplicate key branch,
    // current workspace with empty slug fallback ('default'), analytics active path, and mobile hotkey open
    vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/projects') && init?.method === 'POST') {
        return Promise.resolve(
          new Response(
            JSON.stringify({ identifier: 'KAN', name: 'Kanban Dup' }),
            { status: 201 },
          ),
        );
      }
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ items: [{ identifier: 'KAN', name: 'Kanban' }], has_more: false }),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/api/v1/workspaces') && !url.includes('/switch')) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              { id: 'ws-cur', name: 'Slugless WS', slug: '', is_current: true },
              { id: 'ws-2', name: 'Other WS', slug: 'other', is_current: false },
            ]),
            { status: 200 },
          ),
        );
      }
      return Promise.resolve(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    });

    const { unmount: u2 } = render(
      <MemoryRouter initialEntries={['/projects/KAN/analytics']}>
        <Sidebar projectKey="KAN" projectName="Kanban" user={{ is_workspace_admin: true }} />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByTestId('sidebar-workspace-switcher-btn')).toBeDefined();
      expect(screen.getByTestId('sidebar-analytics-KAN').getAttribute('aria-current')).toBe('page');
    });
    // Select workspace item when isOpen is undefined/false (click + Enter)
    fireEvent.click(screen.getByTestId('sidebar-workspace-switcher-btn'));
    const wsInput2 = screen.getByTestId('sidebar-workspace-combobox-input');
    fireEvent.keyDown(wsInput2, { key: 'ArrowDown' });
    fireEvent.keyDown(wsInput2, { key: 'Enter' });

    fireEvent.click(screen.getByTestId('sidebar-workspace-switcher-btn'));
    const otherOpt = await screen.findByRole('option', { name: /Other WS/i });
    fireEvent.mouseDown(otherOpt);
    fireEvent.click(otherOpt);

    // Create project with duplicate identifier 'KAN' (hits exists===true)
    fireEvent.click(screen.getByRole('button', { name: 'Create project' }));
    fireEvent.change(screen.getByLabelText(/Project Name/i), { target: { value: 'KAN' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create Project' }));
    await waitFor(() => {
      expect(screen.queryByTestId('create-project-modal')).toBeNull();
    });

    // Also create a new project with omitted modules_enabled to cover `created.modules_enabled ?? true`
    vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/projects') && init?.method === 'POST') {
        return Promise.resolve(
          new Response(JSON.stringify({ identifier: 'NEWP', name: 'New Proj' }), { status: 201 }),
        );
      }
      return Promise.resolve(new Response(JSON.stringify({ items: [], has_more: false }), { status: 200 }));
    });
    fireEvent.click(screen.getByRole('button', { name: 'Create project' }));
    fireEvent.change(screen.getByLabelText(/Project Name/i), { target: { value: 'New Proj' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create Project' }));
    await waitFor(() => {
      expect(screen.queryByTestId('create-project-modal')).toBeNull();
    });

    u2();

    // Cover '/', transient project switcher toggle, and mobile suppressNextMobileAutoFocusRef
    const origWidth = window.innerWidth;
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390 });
    const MobileWrapper = (): React.ReactElement => {
      const [open, setOpen] = React.useState(false);
      return (
        <MemoryRouter initialEntries={['/']}>
          <Sidebar
            isOpen={open}
            onRequestMobileOpen={() => {
              setOpen(true);
            }}
            onClose={() => {
              setOpen(false);
            }}
            user={{ is_workspace_admin: true }}
          />
        </MemoryRouter>
      );
    };
    const { unmount: u3 } = render(<MobileWrapper />);
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-workspace-switcher'));
    });
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-project-switcher'));
    });
    const projBtn = screen.queryByTestId('sidebar-project-switcher-btn');
    if (projBtn) {
      fireEvent.click(projBtn);
      fireEvent.click(projBtn);
    }
    u3();
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: origWidth });
  });
});

describe('KAN-861 switcher avatar parity and icon metadata preservation', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it('matches closed sidebar workspace avatar initials (DS) and tone 1:1 for Daybreak Security Test with long slug', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/workspaces') && init?.method === 'POST') {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              id: 'ws-created-emoji',
              name: 'Rocket Space',
              slug: 'rocket-space',
              icon_type: 'emoji',
              icon_emoji: '🚀',
            }),
            { status: 201, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.includes('/api/v1/workspaces')) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              {
                id: 'ws-daybreak',
                name: 'Daybreak Security Test',
                slug: 'daybreak-security-test-20261217',
                is_current: true,
                icon_type: 'letters',
              },
              {
                id: 'ws-default',
                name: 'Default Workspace',
                slug: 'default',
                is_current: false,
                icon_type: 'emoji',
                icon_emoji: '👍',
              },
            ]),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response(JSON.stringify({ items: [], has_more: false }), { status: 200 }));
    });

    render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar user={{ is_server_admin: true }} />
      </MemoryRouter>,
    );

    const triggerAvatar = await screen.findByTestId('sidebar-workspace-avatar');
    await waitFor(() => {
      expect(triggerAvatar.textContent).toBe('DS');
    });
    const triggerTone = triggerAvatar.getAttribute('data-tone');
    expect(triggerTone).not.toBeNull();

    fireEvent.click(screen.getByTestId('sidebar-workspace-switcher-btn'));
    const daybreakOption = screen.getByTestId(
      'sidebar-workspace-dropdown-item-daybreak-security-test-20261217',
    );
    const dropdownAvatar = daybreakOption.querySelector('[data-testid="entity-avatar"]');
    expect(dropdownAvatar).not.toBeNull();
    expect(dropdownAvatar?.textContent).toBe('DS');
    expect(dropdownAvatar?.getAttribute('data-tone')).toBe(triggerTone);
    expect(daybreakOption.querySelector('.kb-switcher-option-name')?.getAttribute('title')).toBe(
      'Daybreak Security Test',
    );
    expect(daybreakOption.querySelector('.kb-switcher-option-key')?.getAttribute('title')).toBe(
      'daybreak-security-test-20261217',
    );

    // Create workspace via modal and verify handleWorkspaceCreated preserves icon_type / icon_emoji
    fireEvent.click(screen.getByTestId('sidebar-workspace-create-option'));
    document.cookie = 'csrf_token=test-csrf-token';
    fireEvent.change(screen.getByLabelText(/Workspace Name/i), { target: { value: 'Rocket Space' } });
    const createForm = screen.getByTestId('create-workspace-submit').closest('form');
    expect(createForm).not.toBeNull();
    if (createForm) {
      fireEvent.submit(createForm);
    }
    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: 'Create New Workspace' })).toBeNull();
    });
  });

  it('preserves Project KAN -> KA parity and icon_type/icon_emoji/icon_url across onCreated and kb:project-created merge', async () => {
    const serverProjects: {
      id?: string;
      identifier: string;
      name: string;
      icon_type?: 'letters' | 'emoji' | 'image';
      icon_emoji?: string | null;
      icon_url?: string | null;
      modules_enabled?: boolean;
    }[] = [
      {
        identifier: 'KAN',
        name: 'ThumbsUp Kanban',
        icon_type: 'letters',
        modules_enabled: true,
      },
    ];

    vi.spyOn(window, 'fetch').mockImplementation((input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/projects') && init?.method === 'POST') {
        const created = {
          id: 'proj-img',
          identifier: 'IMG',
          name: 'Image Project',
          icon_type: 'image' as const,
          icon_url: '/api/v1/projects/IMG/icon',
          modules_enabled: true,
        };
        serverProjects.push(created);
        return Promise.resolve(
          new Response(JSON.stringify(created), {
            status: 201,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: serverProjects,
              has_more: false,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response('[]', { status: 200 }));
    });

    render(
      <MemoryRouter initialEntries={['/projects/KAN/issues']}>
        <Sidebar
          projectKey="KAN"
          projectName="ThumbsUp Kanban"
          modulesEnabled={true}
          user={{ is_workspace_admin: true }}
        />
      </MemoryRouter>,
    );

    const closedProjectAvatar = await screen.findByTestId('sidebar-project-avatar');
    expect(closedProjectAvatar.textContent).toBe('KA');
    const closedTone = closedProjectAvatar.getAttribute('data-tone');

    fireEvent.click(screen.getByTestId('sidebar-project-switcher-btn'));
    const kanOption = screen.getByTestId('sidebar-project-dropdown-item-KAN');
    const kanOptionAvatar = kanOption.querySelector('[data-testid="entity-avatar"]');
    expect(kanOptionAvatar?.textContent).toBe('KA');
    expect(kanOptionAvatar?.getAttribute('data-tone')).toBe(closedTone);

    // Close dropdown then verify kb:project-created emoji -> image merge parity
    fireEvent.keyDown(screen.getByTestId('sidebar-project-combobox-input'), { key: 'Escape' });

    act(() => {
      window.dispatchEvent(
        new CustomEvent('kb:project-created', {
          detail: {
            identifier: 'EMO',
            name: 'Emoji Board',
            icon_type: 'emoji',
            icon_emoji: '🚀',
            modules_enabled: true,
          },
        }),
      );
    });
    const emoTreeAvatar = await screen.findByTestId('sidebar-project-tree-avatar-EMO');
    expect(emoTreeAvatar.textContent).toBe('🚀');

    act(() => {
      window.dispatchEvent(
        new CustomEvent('kb:project-created', {
          detail: {
            identifier: 'EMO',
            name: 'Emoji Board',
            icon_type: 'image',
            icon_url: '/api/v1/projects/EMO/icon',
            icon_emoji: null,
          },
        }),
      );
    });
    await waitFor(() => {
      expect(
        screen.getByTestId('sidebar-project-tree-avatar-EMO').querySelector('img')?.getAttribute('src'),
      ).toBe('/api/v1/projects/EMO/icon');
    });

    // Verify CreateProjectModal.onCreated preserves icon_type / icon_url
    fireEvent.click(screen.getByRole('button', { name: 'Create project' }));
    document.cookie = 'csrf_token=test-csrf-token';
    fireEvent.change(screen.getByLabelText(/Project Name/i), { target: { value: 'Image Project' } });
    fireEvent.change(screen.getByLabelText('Project Key', { selector: 'input' }), {
      target: { value: 'IMG' },
    });
    const form = screen.getByTestId('create-project-submit').closest('form');
    expect(form).not.toBeNull();
    if (form) {
      fireEvent.submit(form);
    }
    await waitFor(() => {
      expect(screen.queryByTestId('create-project-modal')).toBeNull();
    });
    expect(
      screen.getByTestId('sidebar-project-tree-avatar-IMG').querySelector('img')?.getAttribute('src'),
    ).toBe('/api/v1/projects/IMG/icon');
  });

  it('KAN-954: shares qk.projects() cache with QueryClient, reacts to invalidation, creation, and reorder events without duplicate fetches', async () => {
    const qc = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    let autocompleteCalls = 0;
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/projects/autocomplete?limit=500')) {
        autocompleteCalls += 1;
        const name = autocompleteCalls === 1 ? 'First Name' : 'Updated Name';
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                { id: 'p-1', identifier: 'ONE', key: 'ONE', name, modules_enabled: true },
                { id: 'p-2', identifier: 'TWO', key: 'TWO', name: 'Second Project', modules_enabled: true },
              ],
              has_more: false,
              total_count: 2,
            }),
            { status: 200 },
          ),
        );
      }
      if (url.includes('/api/v1/workspaces')) {
        return Promise.resolve(
          new Response(JSON.stringify([{ id: 'ws-1', name: 'Main', slug: 'main', is_current: true }]), { status: 200 }),
        );
      }
      return Promise.resolve(new Response('{}', { status: 200 }));
    });

    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/projects/ONE/issues']}>
          <Sidebar projectKey="ONE" modulesEnabled={true} />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('sidebar-project-link').textContent).toContain('First Name');
    });
    expect(autocompleteCalls).toBe(1);

    // Invalidating shared ['projects'] query refreshes Sidebar
    await act(async () => {
      await qc.invalidateQueries({ queryKey: ['projects'] });
    });
    await waitFor(() => {
      expect(screen.getByTestId('sidebar-project-link').textContent).toContain('Updated Name');
    });
    expect(autocompleteCalls).toBe(2);

    // Reorder updates shared QueryClient cache directly
    act(() => {
      window.dispatchEvent(
        new CustomEvent('kb:projects-reordered', { detail: { project_keys: ['TWO', 'ONE'] } }),
      );
    });
    const reordered = qc.getQueryData<{ identifier: string }[]>(['projects']);
    expect(reordered?.[0]?.identifier).toBe('TWO');

    fetchSpy.mockRestore();
  });

  it('covers KAN-938 branch guards: reorder validation, mergeProjectNavData fallbacks, disabled board link, and project tree keyboard navigation', () => {
    const qc = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    const { unmount } = render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/projects/KAN/issues']}>
          <Sidebar
            projectKey="KAN"
            effectiveFeatures={{
              board: false,
              table: true,
              calendar: false,
              timeline: false,
              cycles: true,
              modules: false,
            }}
            canManageWorkspaceSettings={true}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    // Board disabled -> active project link routes to /projects/KAN/issues (no ?layout=board)
    expect(screen.getByTestId('sidebar-project-link').getAttribute('href')).toBe(
      '/projects/KAN/issues',
    );
    // Workspace settings link renders cleanly for admins
    expect(screen.getByTestId('sidebar-workspace-settings-link').textContent).toContain('Settings');

    // Project tree keyboard activation (Enter, Space, and ignored key)
    const tree = screen.getByTestId('sidebar-project-tree-KAN');
    fireEvent.keyDown(tree, { key: 'Enter' });
    fireEvent.keyDown(tree, { key: ' ' });
    fireEvent.keyDown(tree, { key: 'Escape' });

    // Reorder edge cases: non-array payload, non-string array, and missing QueryClient cache
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:projects-reordered', { detail: {} }));
      window.dispatchEvent(
        new CustomEvent('kb:projects-reordered', { detail: { project_keys: [123, null] } }),
      );
      window.dispatchEvent(
        new CustomEvent('kb:projects-reordered', { detail: { project_keys: ['SEC', 'KAN'] } }),
      );
    });
    expect(qc.getQueryData(['projects'])).toBeUndefined();

    // Seed cache and dispatch kb:project-created to exercise mergeProjectNavData fallbacks
    qc.setQueryData(
      ['projects'],
      [
        {
          key: 'KAN',
          identifier: 'KAN',
          name: 'Kanban Platform',
          icon_type: 'letters',
          modules_enabled: true,
        },
      ],
    );
    act(() => {
      window.dispatchEvent(
        new CustomEvent('kb:project-created', {
          detail: {
            identifier: 'KAN',
            name: '',
            icon_emoji: '🚀',
            icon_url: null,
            is_project_admin: true,
            capabilities: ['ADMIN'],
          },
        }),
      );
    });
    const merged = qc.getQueryData<{ key: string; name: string; icon_emoji?: string | null }[]>([
      'projects',
    ]);
    expect(merged?.[0]?.name).toBe('Kanban Platform');
    expect(merged?.[0]?.icon_emoji).toBe('🚀');

    unmount();

    // Hotkey switcher fallbacks when document.activeElement is null and no activeProject
    const activeElSpy = vi.spyOn(document, 'activeElement', 'get').mockReturnValue(null);
    const { unmount: unmountEmpty } = render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/']}>
          <Sidebar canManageWorkspaceSettings={true} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-workspace-switcher'));
      window.dispatchEvent(new CustomEvent('kb:open-project-switcher'));
    });
    activeElSpy.mockRestore();
    const projectSwitcherBtn = screen.queryByTestId('sidebar-project-switcher-btn');
    if (projectSwitcherBtn) {
      fireEvent.click(projectSwitcherBtn);
      fireEvent.click(projectSwitcherBtn);
    }
    unmountEmpty();
  });
});
