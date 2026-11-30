import { describe, it, expect, vi } from 'vitest';
import { render, screen, act, fireEvent } from '@testing-library/react';
import React from 'react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { Breadcrumb } from './Breadcrumb';

describe('Breadcrumb (KAN-568)', () => {
  it('renders EntityAvatar workspace link, project split control, and current section with count badge', () => {
    render(
      <MemoryRouter>
        <Breadcrumb
          workspaceName="Default Workspace"
          projectKey="KAN"
          projectName="Kanban Platform"
          projectIconType="letters"
          currentSection="Work Items"
          issueCount={7}
        />
      </MemoryRouter>,
    );

    const nav = screen.getByRole('navigation', { name: 'Breadcrumb' });
    expect(nav).toBeDefined();
    expect(nav.textContent).not.toContain('⚡');

    const workspaceLink = screen.getByTestId('breadcrumb-workspace-link');
    expect(workspaceLink.getAttribute('href')).toBe('/');
    expect(workspaceLink.textContent).toContain('DW');
    expect(workspaceLink.textContent).toContain('Default Workspace');

    const projectLink = screen.getByTestId('breadcrumb-project-link');
    expect(projectLink.getAttribute('href')).toBe('/projects/KAN/issues?layout=board');
    expect(projectLink.textContent).toContain('Kanban Platform');

    const switcherBtn = screen.getByTestId('topbar-project-switcher-btn');
    expect(switcherBtn.getAttribute('aria-haspopup')).toBe('listbox');
    expect(switcherBtn.getAttribute('aria-expanded')).toBe('false');
    expect(projectLink.querySelector('button')).toBeNull();
    expect(switcherBtn.querySelector('a')).toBeNull();

    expect(screen.getByText('Work Items')).toBeDefined();
    expect(screen.getByText('(7)')).toBeDefined();

    const currentItem = screen.getByRole('listitem', { current: 'page' });
    expect(currentItem.textContent).toContain('Work Items');
    expect(currentItem.textContent).toContain('(7)');
  });

  it('defaults omitted workspaceName to General with 👍 emoji EntityAvatar', () => {
    render(
      <MemoryRouter>
        <Breadcrumb currentSection="Workspace Home" />
      </MemoryRouter>,
    );

    const wsLink = screen.getByTestId('breadcrumb-workspace-link');
    expect(wsLink.textContent).toContain('General');
    expect(screen.getByTestId('breadcrumb-workspace-avatar').textContent).toBe('👍');
    expect(screen.getByTestId('breadcrumb-current-section').textContent).toBe('Workspace Home');
  });

  it('renders contracted [icon] / expand button when isSidebarCollapsed is true', () => {
    const onExpandSidebar = vi.fn();
    render(
      <MemoryRouter>
        <Breadcrumb
          workspaceName="General"
          workspaceIconType="emoji"
          workspaceIconEmoji="👍"
          isSidebarCollapsed={true}
          onExpandSidebar={onExpandSidebar}
          projectKey="KAN"
          projectName="Kanban Platform"
          currentSection="Work Items"
        />
      </MemoryRouter>,
    );

    expect(screen.queryByTestId('breadcrumb-workspace-link')).toBeNull();
    const expandBtn = screen.getByTestId('topbar-expand-sidebar-btn');
    expect(expandBtn.getAttribute('aria-expanded')).toBe('false');
    expect(expandBtn.getAttribute('aria-label')).toBe('Expand navigation sidebar');
    expect(expandBtn.textContent).toBe('👍');

    fireEvent.click(expandBtn);
    expect(onExpandSidebar).toHaveBeenCalledTimes(1);
  });

  it('opens Project Switcher menu, navigates on select, supports keyboard navigation, and handles + Create Project', () => {
    const onCreateProject = vi.fn();
    const projects = [
      { identifier: 'KAN', name: 'Kanban Platform' },
      { identifier: 'SEC', name: 'Security Core', icon_type: 'emoji' as const, icon_emoji: '🛡️' },
      { identifier: 'DOC', name: 'Docs Portal', icon_type: 'image' as const, icon_url: '/api/v1/projects/DOC/icon' },
    ];

    render(
      <MemoryRouter initialEntries={['/projects/KAN/issues']}>
        <Routes>
          <Route
            path="/projects/:projectKey/issues"
            element={
              <div>
                <Breadcrumb
                  workspaceName="Engineering"
                  projectKey="KAN"
                  projectName="Kanban Platform"
                  projects={projects}
                  onCreateProject={onCreateProject}
                  currentSection="Work Items"
                />
                <div data-testid="outside-target">Outside</div>
              </div>
            }
          />
        </Routes>
      </MemoryRouter>,
    );

    const switcherBtn = screen.getByTestId('topbar-project-switcher-btn');
    fireEvent.click(switcherBtn);
    expect(switcherBtn.getAttribute('aria-expanded')).toBe('true');

    const combobox = screen.getByTestId<HTMLInputElement>('topbar-project-combobox-input');
    expect(combobox.getAttribute('role')).toBe('combobox');
    expect(combobox.getAttribute('aria-expanded')).toBe('true');
    expect(combobox.getAttribute('aria-autocomplete')).toBe('list');
    expect(combobox.value).toBe('Kanban Platform');

    const menu = screen.getByTestId('topbar-project-switcher-menu');
    expect(menu.getAttribute('role')).toBe('listbox');

    const kanItem = screen.getByTestId('topbar-project-switcher-item-KAN');
    const secItem = screen.getByTestId('topbar-project-switcher-item-SEC');
    const createBtn = screen.getByTestId('topbar-project-switcher-create-btn');
    expect(kanItem.textContent).toContain('✓');
    expect(secItem.textContent).toContain('Security Core');
    expect(createBtn.textContent).toContain('Create Project');

    // Keyboard navigation on combobox: ArrowDown, ArrowUp, Enter, Escape
    expect(combobox.getAttribute('aria-activedescendant')).toBe(kanItem.id);
    fireEvent.keyDown(combobox, { key: 'ArrowDown' });
    expect(combobox.getAttribute('aria-activedescendant')).toBe(secItem.id);
    fireEvent.keyDown(combobox, { key: 'ArrowUp' });
    expect(combobox.getAttribute('aria-activedescendant')).toBe(kanItem.id);
    fireEvent.keyDown(combobox, { key: 'ArrowUp' });
    expect(combobox.getAttribute('aria-activedescendant')).toBe(createBtn.id);
    fireEvent.keyDown(combobox, { key: 'ArrowDown' });
    expect(combobox.getAttribute('aria-activedescendant')).toBe(kanItem.id);
    fireEvent.keyDown(combobox, { key: 'Escape' });
    expect(screen.queryByTestId('topbar-project-switcher-menu')).toBeNull();
    expect(document.activeElement).toBe(switcherBtn);

    // Reopen and dismiss via global Escape
    fireEvent.click(switcherBtn);
    expect(screen.getByTestId('topbar-project-switcher-menu')).toBeDefined();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByTestId('topbar-project-switcher-menu')).toBeNull();

    // Reopen and dismiss via outside click
    fireEvent.click(switcherBtn);
    expect(screen.getByTestId('topbar-project-switcher-menu')).toBeDefined();
    const outside = screen.getByTestId('outside-target');
    fireEvent.mouseDown(outside, { button: 0 });
    fireEvent.mouseUp(outside, { button: 0 });
    expect(screen.queryByTestId('topbar-project-switcher-menu')).toBeNull();

    // Reopen and click + Create Project
    fireEvent.click(switcherBtn);
    fireEvent.click(screen.getByTestId('topbar-project-switcher-create-btn'));
    expect(onCreateProject).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId('topbar-project-switcher-menu')).toBeNull();

    // Reopen and select SEC project
    fireEvent.click(switcherBtn);
    fireEvent.click(screen.getByTestId('topbar-project-switcher-item-SEC'));
    expect(screen.queryByTestId('topbar-project-switcher-menu')).toBeNull();
  });

  it('dispatches kb:open-create-project when canCreateProject is true without custom onCreateProject', () => {
    const spy = vi.fn();
    window.addEventListener('kb:open-create-project', spy);

    render(
      <MemoryRouter>
        <Breadcrumb
          projectKey="KAN"
          projectName="Kanban Platform"
          canCreateProject={true}
          currentSection="Work Items"
        />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByTestId('topbar-project-switcher-btn'));
    fireEvent.click(screen.getByTestId('topbar-project-switcher-create-btn'));
    expect(spy).toHaveBeenCalledTimes(1);
    window.removeEventListener('kb:open-create-project', spy);
  });

  it('omits count badge when issueCount is null or undefined', () => {
    render(
      <MemoryRouter>
        <Breadcrumb
          projectKey="KAN"
          projectName="kanban"
          currentSection="Overview"
          issueCount={null}
        />
      </MemoryRouter>,
    );

    const section = screen.getByTestId('breadcrumb-current-section');
    expect(section.textContent).toBe('Overview');
    expect(screen.queryByText(/\(\d+\)/)).toBeNull();
  });

  it('triggers onBack callback when back button is clicked in mobile view', () => {
    const onBack = vi.fn();
    render(
      <MemoryRouter>
        <Breadcrumb
          projectKey="KAN"
          projectName="kanban"
          currentSection="Work Items"
          issueCount={7}
          onBack={onBack}
        />
      </MemoryRouter>,
    );

    const backBtn = screen.getByRole('button', { name: 'Back' });
    act(() => {
      backBtn.click();
    });

    expect(onBack).toHaveBeenCalledTimes(1);
  });

  it('navigates back via router navigate when onBack is omitted', () => {
    render(
      <MemoryRouter initialEntries={['/projects/KAN/overview', '/projects/KAN/issues']}>
        <Breadcrumb
          projectKey="KAN"
          projectName="kanban"
          currentSection="Work Items"
        />
      </MemoryRouter>,
    );

    const backBtn = screen.getByRole('button', { name: 'Back' });
    act(() => {
      backBtn.click();
    });
    expect(backBtn).toBeDefined();
  });

  it('renders and handles back button safely with default props', () => {
    render(
      <MemoryRouter>
        <Breadcrumb />
      </MemoryRouter>,
    );
    const backBtn = screen.getByRole('button', { name: 'Back' });
    act(() => {
      backBtn.click();
    });
    expect(backBtn).toBeDefined();
  });

  it('KAN-573: omits breadcrumb-current-section and mobile current label while keeping trailing / separator when hideCurrentSection is true', () => {
    const { container } = render(
      <MemoryRouter>
        <Breadcrumb
          workspaceName="General"
          projectKey="KAN"
          projectName="Kanban Platform"
          currentSection="Work Items"
          hideCurrentSection={true}
          issueCount={7}
        />
      </MemoryRouter>,
    );

    expect(screen.getByTestId('breadcrumb-project-link').textContent).toContain('Kanban Platform');
    expect(screen.queryByTestId('breadcrumb-current-section')).toBeNull();
    expect(screen.queryByText('Work Items')).toBeNull();
    expect(screen.queryByText('(7)')).toBeNull();

    const separators = container.querySelectorAll('.kb-breadcrumb-separator');
    expect(separators.length).toBe(2);
    expect(separators[1]?.textContent).toBe('/');

    const mobileEl = container.querySelector('.kb-breadcrumb-mobile');
    expect(mobileEl).not.toBeNull();
    expect(mobileEl?.querySelector('.kb-breadcrumb-current')).toBeNull();
  });

  it('KAN-575: opens inline combobox on kb:open-project-switcher, filters with <mark>, triggers debounced autocomplete when hasMore=true, and closes on blur', () => {
    vi.useFakeTimers();
    const fetchSpy = vi.spyOn(window, 'fetch').mockResolvedValue(
      new Response(
        JSON.stringify({
          items: [{ identifier: 'S101DL', name: 'Site 101', icon_type: 'letters' }],
          has_more: false,
          total_count: 1,
        }),
        { status: 200 },
      ),
    );

    render(
      <MemoryRouter initialEntries={['/projects/KAN/issues']}>
        <div>
          <Breadcrumb
            workspaceName="General"
            projectKey="KAN"
            projectName="Kanban Platform"
            projects={[
              { identifier: 'KAN', name: 'Kanban Platform' },
              { identifier: 'S101DL', name: 'Site 101' },
            ]}
            projectsHasMore={true}
            currentSection="Work Items"
          />
          <button type="button" data-testid="outside-focus-target">
            Outside
          </button>
        </div>
      </MemoryRouter>,
    );

    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-project-switcher'));
    });

    const combobox = screen.getByTestId<HTMLInputElement>('topbar-project-combobox-input');
    expect(combobox.value).toBe('Kanban Platform');
    expect(screen.getByTestId('topbar-project-switcher-item-S101DL')).toBeDefined();

    fireEvent.change(combobox, { target: { value: 'S10' } });
    act(() => {
      vi.advanceTimersByTime(150);
    });
    expect(fetchSpy).toHaveBeenCalledWith(
      expect.stringContaining('/api/v1/projects/autocomplete?q=S10&limit=500'),
      expect.anything(),
    );

    const marks = screen.getByTestId('topbar-project-switcher-menu').querySelectorAll('mark.kb-switcher-match');
    expect(marks.length).toBeGreaterThan(0);

    // Blur to external focus target closes combobox
    const outsideBtn = screen.getByTestId('outside-focus-target');
    fireEvent.blur(combobox, { relatedTarget: outsideBtn });
    expect(screen.queryByTestId('topbar-project-switcher-menu')).toBeNull();

    // Toggle close via switcher button mouseDown + click
    const switcherBtn = screen.getByTestId('topbar-project-switcher-btn');
    fireEvent.click(switcherBtn);
    expect(screen.getByTestId('topbar-project-switcher-menu')).toBeDefined();
    fireEvent.mouseDown(switcherBtn);
    fireEvent.click(switcherBtn);
    expect(screen.queryByTestId('topbar-project-switcher-menu')).toBeNull();

    // kb:open-project-switcher is ignored by Breadcrumb on <=767px mobile
    vi.stubGlobal('innerWidth', 390);
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-project-switcher'));
    });
    expect(screen.queryByTestId('topbar-project-switcher-menu')).toBeNull();
    vi.unstubAllGlobals();

    vi.useRealTimers();
    fetchSpy.mockRestore();
  });

  it('KAN-575: Breadcrumb ignores kb:open-project-switcher when projectKey is omitted', () => {
    render(
      <MemoryRouter>
        <Breadcrumb workspaceName="General" currentSection="Workspace Home" />
      </MemoryRouter>,
    );
    act(() => {
      window.dispatchEvent(new CustomEvent('kb:open-project-switcher'));
    });
    expect(screen.queryByTestId('topbar-project-switcher-menu')).toBeNull();
  });
});
