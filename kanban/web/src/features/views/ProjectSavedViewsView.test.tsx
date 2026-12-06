import React from 'react';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ProjectSavedViewsView, ProjectSavedViewsViewInner } from './ProjectSavedViewsView';
import { ShellPanelsProvider, registerShellPanel, useShellPanels } from '../../app/shellPanels';
import * as clientModule from '../../api/client';

vi.mock('../../api/client', () => ({
  apiFetch: vi.fn(),
}));

describe('ProjectSavedViewsView (KANBA-221)', () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    queryClient = new QueryClient({
      defaultOptions: {
        queries: { retry: false },
        mutations: { retry: false },
      },
    });
    vi.clearAllMocks();
  });

  it('renders fallback links row when rendered without QueryClient', () => {
    render(
      <MemoryRouter initialEntries={['/projects/KAN/views']}>
        <ProjectSavedViewsView />
      </MemoryRouter>,
    );

    expect(screen.getByTestId('project-views-view')).toBeDefined();
    expect(screen.getByRole('link', { name: 'List View' })).toBeDefined();
    expect(screen.getByRole('link', { name: 'Board View' })).toBeDefined();
    expect(screen.getByRole('link', { name: 'Table View' })).toBeDefined();
    expect(screen.getByRole('link', { name: 'Calendar View' })).toBeDefined();
    expect(screen.getByRole('link', { name: 'Timeline View' })).toBeDefined();
  });

  it('displays empty state when project has no custom saved views', async () => {
    const apiFetchMock = vi.mocked(clientModule.apiFetch);
    apiFetchMock.mockResolvedValueOnce({ views: [] });

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/projects/KAN/views']}>
          <Routes>
            <Route path="/projects/:projectKey/views" element={<ProjectSavedViewsView />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByTestId('no-saved-views')).toBeDefined();
    expect(screen.getByText(/No custom saved views found for KAN/i)).toBeDefined();
  });

  it('renders list of saved views with metadata and badges', async () => {
    const apiFetchMock = vi.mocked(clientModule.apiFetch);
    apiFetchMock.mockResolvedValueOnce([
      {
        id: 'view-1',
        name: 'Sprint Backlog Board',
        description_markdown: 'Current active sprint items',
        layout: 'board',
        group_by: 'state',
        sub_group_by: 'priority',
        is_shared: true,
        filters: { search_query: 'auth' },
      },
      {
        id: 'view-2',
        name: 'My Private Table',
        description_markdown: null,
        layout: 'table',
        group_by: null,
        sub_group_by: null,
        is_shared: false,
        filters: null,
      },
    ]);

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <ProjectSavedViewsViewInner projectKey="KAN" />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText('Sprint Backlog Board')).toBeDefined();
    expect(screen.getByText('Current active sprint items')).toBeDefined();
    expect(screen.getByText('Shared')).toBeDefined();
    expect(screen.getByText('Private')).toBeDefined();
    expect(screen.getByText('Group: state')).toBeDefined();
    expect(screen.getByText('Sub-group: priority')).toBeDefined();
    expect(screen.getByText(/Search: "auth"/)).toBeDefined();

    const openLink = screen.getByTestId('open-view-view-1');
    expect(openLink.getAttribute('href')).toBe('/projects/KAN/issues?layout=board&view=view-1');
  });

  it('deletes a saved view when clicking delete', async () => {
    const apiFetchMock = vi.mocked(clientModule.apiFetch);
    apiFetchMock
      .mockResolvedValueOnce([
        {
          id: 'view-del',
          name: 'Deletable View',
          layout: 'list',
          is_shared: false,
        },
      ])
      .mockResolvedValueOnce({}) // for DELETE
      .mockResolvedValueOnce([]); // for subsequent refetch query

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <ProjectSavedViewsViewInner projectKey="KAN" />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const deleteBtn = await screen.findByTestId('delete-view-view-del');
    fireEvent.click(deleteBtn);

    await waitFor(() => {
      expect(apiFetchMock).toHaveBeenCalledWith('DELETE', '/api/v1/views/view-del');
    });
  });

  it('renders error message when fetching saved views fails', async () => {
    const apiFetchMock = vi.mocked(clientModule.apiFetch);
    apiFetchMock.mockRejectedValueOnce(new Error('Network error loading views'));

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <ProjectSavedViewsViewInner projectKey="KAN" />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByTestId('error-views')).toBeDefined();
    expect(screen.getByTestId('error-views').textContent).toContain('Network error loading views');
  });

  it('displays empty state when project has no custom saved views (items envelope)', async () => {
    const apiFetchMock = vi.mocked(clientModule.apiFetch);
    apiFetchMock.mockResolvedValueOnce({ items: [] });

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/projects/KAN/views']}>
          <Routes>
            <Route path="/projects/:projectKey/views" element={<ProjectSavedViewsView />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByTestId('no-saved-views')).toBeDefined();
    expect(screen.getByText(/No custom saved views found for KAN/i)).toBeDefined();
  });

  it('renders list of saved views from items array envelope', async () => {
    const apiFetchMock = vi.mocked(clientModule.apiFetch);
    apiFetchMock.mockResolvedValueOnce({
      items: [
        {
          id: 'view-items-1',
          name: 'Items Envelope View',
          layout: 'list',
          is_shared: true,
        },
      ],
    });

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <ProjectSavedViewsViewInner projectKey="KAN" />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText('Items Envelope View')).toBeDefined();
    expect(screen.getByTestId('saved-view-card-view-items-1')).toBeDefined();
  });

  it('renders list of saved views from views array envelope', async () => {
    const apiFetchMock = vi.mocked(clientModule.apiFetch);
    apiFetchMock.mockResolvedValueOnce({
      views: [
        {
          id: 'view-views-1',
          name: 'Views Envelope View',
          layout: 'table',
          is_shared: false,
        },
      ],
    });

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <ProjectSavedViewsViewInner projectKey="KAN" />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText('Views Envelope View')).toBeDefined();
    expect(screen.getByTestId('saved-view-card-view-views-1')).toBeDefined();
  });

  it('renders default error message when rejection is not an Error instance', async () => {
    const apiFetchMock = vi.mocked(clientModule.apiFetch);
    apiFetchMock.mockRejectedValueOnce('raw string rejection');

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <ProjectSavedViewsViewInner projectKey="KAN" />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByTestId('error-views')).toBeDefined();
    expect(screen.getByTestId('error-views').textContent).toContain('Failed to load saved views');
  });

  it('renders StudioDocLink in kb-views-header pointing to views guide (KAN-472)', async () => {
    const apiFetchMock = vi.mocked(clientModule.apiFetch);
    apiFetchMock.mockResolvedValueOnce({ views: [] });

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/projects/KAN/views']}>
          <Routes>
            <Route path="/projects/:projectKey/views" element={<ProjectSavedViewsView />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const docLink = await screen.findByTestId('saved-views-doc-link');
    expect(docLink).toBeDefined();
    expect(docLink.getAttribute('href')).toBe('/docs/enterprise-whitespace-and-kanban-board#saved-views-and-custom-presets');
    expect(docLink.textContent).toContain('Views Guide ->');
    expect(docLink.className).toContain('kb-studio-doc-link');
  });

  it('renders StudioDocLink in fallback mode without QueryClient (KAN-472)', () => {
    render(
      <MemoryRouter initialEntries={['/projects/KAN/views']}>
        <ProjectSavedViewsView />
      </MemoryRouter>,
    );

    const docLink = screen.getByTestId('saved-views-doc-link');
    expect(docLink).toBeDefined();
    expect(docLink.getAttribute('href')).toBe('/docs/enterprise-whitespace-and-kanban-board#saved-views-and-custom-presets');
    expect(docLink.textContent).toContain('Views Guide ->');
  });

  it('opens HelpDrawer when StudioDocLink is clicked inside ShellPanelsProvider (KAN-472)', async () => {
    const unregister = registerShellPanel('help', () => <div data-testid="mock-help-drawer" />);
    const apiFetchMock = vi.mocked(clientModule.apiFetch);
    apiFetchMock.mockResolvedValueOnce({ views: [] });

    function PanelStateWatcher() {
      const { activePanel } = useShellPanels();
      return (
        <div>
          <div data-testid="help-panel-id">{activePanel?.id ?? 'none'}</div>
          <div data-testid="help-panel-arg">{JSON.stringify(activePanel?.arg ?? {})}</div>
        </div>
      );
    }

    try {
      render(
        <QueryClientProvider client={queryClient}>
          <ShellPanelsProvider>
            <MemoryRouter initialEntries={['/projects/KAN/views']}>
              <ProjectSavedViewsViewInner projectKey="KAN" />
              <PanelStateWatcher />
            </MemoryRouter>
          </ShellPanelsProvider>
        </QueryClientProvider>,
      );

      const docLink = await screen.findByTestId('saved-views-doc-link');
      const idElem = screen.getByTestId('help-panel-id');
      expect(idElem.textContent).toBe('none');

      act(() => {
        fireEvent.click(docLink);
      });

      expect(idElem.textContent).toBe('help');
      const argElem = screen.getByTestId('help-panel-arg');
      expect(JSON.parse(argElem.textContent || '{}')).toEqual({
        href: '/docs/enterprise-whitespace-and-kanban-board#saved-views-and-custom-presets',
        title: 'Views Guide ->',
      });
    } finally {
      unregister();
    }
  });

  it('enforces zero inline style={{}} props and zero FieldHelpHint nested in label (KAN-472)', () => {
    const tsxPath = path.resolve(__dirname, 'ProjectSavedViewsView.tsx');
    const content = fs.readFileSync(tsxPath, 'utf8');

    // Zero inline style={{...}}
    expect(content).not.toMatch(/style=\{\{/);

    // Zero FieldHelpHint nested inside label
    expect(content).not.toMatch(/<label[^>]*>[^<]*<FieldHelpHint/i);
  });

  it('verifies ProjectSavedViewsView.css enforces canonical tokens and mobile 44px tap target (KAN-472)', () => {
    const cssPath = path.resolve(__dirname, 'ProjectSavedViewsView.css');
    const cssContent = fs.readFileSync(cssPath, 'utf8');

    expect(cssContent).toContain('.kb-views-header-actions');
    expect(cssContent).toContain('@media (max-width: 767px)');
    expect(cssContent).toContain('min-height: var(--tap-min, 44px)');
    expect(cssContent).toContain('.kb-views-header-actions .kb-studio-doc-link');
  });
});
