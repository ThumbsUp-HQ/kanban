// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.
/**
 * Unit tests for KAN-623 Workspace Home drag-handle project reordering,
 * keyboard/touch accessibility, optimistic persistence & rollback, and live Sidebar sync.
 */

import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { WorkspaceHomeView } from '../routes';
import { Sidebar } from '../Sidebar';
import { RealtimeStatus } from '../../api/RealtimeStatus';
import {
  applyProjectOrder,
  areKeyOrdersEqual,
  dispatchProjectOrderSaved,
  dispatchProjectsReordered,
  moveProjectKey,
  persistProjectOrder,
  PROJECTS_REORDERED_EVENT,
  reorderProjectKeys,
} from '../workspaceProjectOrder';
import {
  computeProjectCardDropEdge,
  WorkspaceProjectCard,
  WORKSPACE_PROJECT_CARD_DND_TYPE,
} from '../WorkspaceProjectCard';
import { setCsrfToken } from '../../api/client';
import { DEFAULT_PROJECT_EFFECTIVE_FEATURES } from '../../features/feature-toggles/featureToggles';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function LocationProbe() {
  const loc = useLocation();
  return <div data-testid="location-probe">{loc.pathname + loc.search}</div>;
}

const PROJECT_GATELAB = {
  id: 'p-gate',
  identifier: 'GATELAB',
  name: 'Gate Lab',
  description_markdown: 'Gate validation project',
  is_project_admin: true,
  capabilities: ['VIEW', 'EDIT', 'ADMIN'],
  modules_enabled: true,
};

const PROJECT_KAN = {
  id: 'p-kan',
  identifier: 'KAN',
  name: 'Kanban Platform',
  description_markdown: 'Main Kanban board',
  is_project_admin: true,
  capabilities: ['VIEW', 'EDIT', 'ADMIN'],
  modules_enabled: true,
};

const PROJECT_OPS = {
  id: 'p-ops',
  identifier: 'OPS',
  name: 'Operations',
  description_markdown: 'Infra and ops',
  is_project_admin: false,
  capabilities: ['VIEW', 'EDIT'],
  modules_enabled: false,
};

const SAMPLE_PROJECTS = [PROJECT_GATELAB, PROJECT_KAN, PROJECT_OPS];

describe('workspaceProjectOrder helpers (KAN-623)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    setCsrfToken(null);
  });

  it('reorders keys before and after target and ignores invalid moves', () => {
    expect(reorderProjectKeys(['A', 'B', 'C'], 'C', 'A', 'before')).toEqual(['C', 'A', 'B']);
    expect(reorderProjectKeys(['A', 'B', 'C'], 'A', 'B', 'after')).toEqual(['B', 'A', 'C']);
    expect(reorderProjectKeys(['A', 'B', 'C'], 'A', 'A', 'before')).toEqual(['A', 'B', 'C']);
    expect(reorderProjectKeys(['A', 'B', 'C'], 'MISSING', 'A', 'before')).toEqual(['A', 'B', 'C']);
  });

  it('moves keys earlier, later, top, and bottom cleanly', () => {
    expect(moveProjectKey(['A', 'B', 'C'], 'B', 'earlier')).toEqual(['B', 'A', 'C']);
    expect(moveProjectKey(['A', 'B', 'C'], 'A', 'earlier')).toEqual(['A', 'B', 'C']);
    expect(moveProjectKey(['A', 'B', 'C'], 'B', 'later')).toEqual(['A', 'C', 'B']);
    expect(moveProjectKey(['A', 'B', 'C'], 'C', 'later')).toEqual(['A', 'B', 'C']);
    expect(moveProjectKey(['A', 'B', 'C'], 'C', 'top')).toEqual(['C', 'A', 'B']);
    expect(moveProjectKey(['A', 'B', 'C'], 'A', 'bottom')).toEqual(['B', 'C', 'A']);
    expect(moveProjectKey(['A'], 'A', 'top')).toEqual(['A']);
    expect(moveProjectKey(['A', 'B'], 'NOPE', 'top')).toEqual(['A', 'B']);
  });

  it('applies custom order with unranked items trailing in relative order', () => {
    const items = [
      { identifier: 'A', name: 'Alpha' },
      { identifier: 'B', name: 'Beta' },
      { identifier: 'C', name: 'Gamma' },
      { key: 'D', name: 'Delta' },
    ];
    const ordered = applyProjectOrder(items, ['C', 'C', 'A']);
    expect(ordered.map((x) => x.identifier ?? x.key)).toEqual(['C', 'A', 'B', 'D']);
    expect(applyProjectOrder(items, [])).toEqual(items);
    expect(applyProjectOrder([{ identifier: 'ONLY' }], ['ONLY'])).toEqual([{ identifier: 'ONLY' }]);
  });

  it('compares key orders accurately', () => {
    expect(areKeyOrdersEqual(['A', 'B'], ['A', 'B'])).toBe(true);
    expect(areKeyOrdersEqual(['A', 'B'], ['B', 'A'])).toBe(false);
    expect(areKeyOrdersEqual(['A'], ['A', 'B'])).toBe(false);
  });

  it('persists project order with CSRF header, optional signal, and throws on HTTP error', async () => {
    setCsrfToken('test-csrf-123');
    const controller = new AbortController();
    const fetchSpy = vi.spyOn(window, 'fetch').mockResolvedValueOnce(
      jsonResponse({ project_keys: ['KAN', 'GATELAB'] }),
    );
    const saved = await persistProjectOrder(['KAN', 'GATELAB'], controller.signal);
    expect(saved).toEqual(['KAN', 'GATELAB']);
    expect(fetchSpy).toHaveBeenCalledWith(
      '/api/v1/users/me/project-order',
      expect.objectContaining({
        method: 'PUT',
        credentials: 'same-origin',
        signal: controller.signal,
        body: JSON.stringify({ project_keys: ['KAN', 'GATELAB'] }),
      }),
    );

    // Works without CSRF token and falls back when response lacks project_keys array
    setCsrfToken(null);
    fetchSpy.mockResolvedValueOnce(jsonResponse({ authenticated: true }));
    fetchSpy.mockResolvedValueOnce(jsonResponse({}));
    expect(await persistProjectOrder(['OPS'])).toEqual(['OPS']);

    // HTTP failure throws
    setCsrfToken('test-csrf-123');
    fetchSpy.mockResolvedValueOnce(jsonResponse({ detail: 'boom' }, 500));
    await expect(persistProjectOrder(['KAN'])).rejects.toThrow('HTTP 500');
  });

  it('dispatches kb:projects-reordered and kb:project-updated events', () => {
    const reorderedSpy = vi.fn();
    const updatedSpy = vi.fn();
    window.addEventListener(PROJECTS_REORDERED_EVENT, reorderedSpy);
    window.addEventListener('kb:project-updated', updatedSpy);

    dispatchProjectsReordered(['KAN', 'GATELAB']);
    dispatchProjectOrderSaved(['KAN', 'GATELAB']);

    expect(reorderedSpy).toHaveBeenCalledTimes(1);
    expect(updatedSpy).toHaveBeenCalledTimes(1);

    window.removeEventListener(PROJECTS_REORDERED_EVENT, reorderedSpy);
    window.removeEventListener('kb:project-updated', updatedSpy);
  });
});

describe('WorkspaceProjectCard drag handle, drop edges, keyboard & touch controls (KAN-623)', () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('computes before/after drop edge horizontally on desktop and vertically on single-column', () => {
    const parent = document.createElement('div');
    const child = document.createElement('article');
    parent.appendChild(child);

    vi.spyOn(parent, 'getBoundingClientRect').mockReturnValue({
      left: 0,
      top: 0,
      right: 900,
      bottom: 400,
      width: 900,
      height: 400,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    });
    vi.spyOn(child, 'getBoundingClientRect').mockReturnValue({
      left: 100,
      top: 100,
      right: 400,
      bottom: 260,
      width: 300,
      height: 160,
      x: 100,
      y: 100,
      toJSON: () => ({}),
    });

    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true });
    expect(computeProjectCardDropEdge(child, 150, 200)).toBe('before');
    expect(computeProjectCardDropEdge(child, 350, 120)).toBe('after');

    // Single column / narrow mobile uses vertical midpoint
    Object.defineProperty(window, 'innerWidth', { value: 390, configurable: true });
    expect(computeProjectCardDropEdge(child, 350, 120)).toBe('before');
    expect(computeProjectCardDropEdge(child, 120, 240)).toBe('after');
  });

  it('wires pragmatic drag handle without triggering navigation, applies drop classes, and omits Custom Fields', () => {
    const onMoveAction = vi.fn();
    const onDropEdgeChange = vi.fn();
    const registerHandleRef = vi.fn();

    type DragCfg = Parameters<
      NonNullable<React.ComponentProps<typeof WorkspaceProjectCard>['draggableFactory']>
    >[0];
    type DropCfg = Parameters<
      NonNullable<React.ComponentProps<typeof WorkspaceProjectCard>['dropTargetFactory']>
    >[0];
    const captured: { drag?: DragCfg; drop?: DropCfg } = {};

    const draggableFactory = vi.fn((cfg: DragCfg) => {
      captured.drag = cfg;
      return vi.fn();
    });
    const dropTargetFactory = vi.fn((cfg: DropCfg) => {
      captured.drop = cfg;
      return vi.fn();
    });

    render(
      <MemoryRouter initialEntries={['/']}>
        <Routes>
          <Route
            path="/"
            element={
              <>
                <LocationProbe />
                <WorkspaceProjectCard
                  proj={PROJECT_KAN}
                  index={1}
                  total={3}
                  projEffective={DEFAULT_PROJECT_EFFECTIVE_FEATURES}
                  defaultRoute="/projects/KAN/board"
                  canSeeSettings={true}
                  isDragging={true}
                  dropEdge="before"
                  onDropEdgeChange={onDropEdgeChange}
                  onMoveAction={onMoveAction}
                  registerHandleRef={registerHandleRef}
                  draggableFactory={draggableFactory as never}
                  dropTargetFactory={dropTargetFactory as never}
                />
              </>
            }
          />
          <Route path="/projects/:key/*" element={<LocationProbe />} />
        </Routes>
      </MemoryRouter>,
    );

    const card = screen.getByTestId('project-card-KAN');
    expect(card.className).toContain('kb-project-card--dragging');
    expect(card.className).toContain('kb-project-card--drop-before');
    expect(screen.queryByText('Custom Fields')).toBeNull();
    expect(screen.getByText('Settings')).toBeDefined();

    // Drag handle click/mousedown/pointerdown must NOT navigate
    const handle = screen.getByTestId('project-card-drag-handle-KAN');
    fireEvent.pointerDown(handle);
    fireEvent.mouseDown(handle);
    fireEvent.click(handle);
    expect(screen.getByTestId('location-probe').textContent).toBe('/');

    // Keyboard reorder actions
    fireEvent.keyDown(handle, { key: 'ArrowLeft' });
    fireEvent.keyDown(handle, { key: 'ArrowUp' });
    fireEvent.keyDown(handle, { key: 'ArrowRight' });
    fireEvent.keyDown(handle, { key: 'ArrowDown' });
    fireEvent.keyDown(handle, { key: 'Home' });
    fireEvent.keyDown(handle, { key: 'End' });
    expect(onMoveAction).toHaveBeenNthCalledWith(1, 'KAN', 'earlier');
    expect(onMoveAction).toHaveBeenNthCalledWith(2, 'KAN', 'earlier');
    expect(onMoveAction).toHaveBeenNthCalledWith(3, 'KAN', 'later');
    expect(onMoveAction).toHaveBeenNthCalledWith(4, 'KAN', 'later');
    expect(onMoveAction).toHaveBeenNthCalledWith(5, 'KAN', 'top');
    expect(onMoveAction).toHaveBeenNthCalledWith(6, 'KAN', 'bottom');

    // 1-tap touch reorder buttons must NOT navigate
    fireEvent.click(screen.getByTestId('project-card-move-top-KAN'));
    fireEvent.click(screen.getByTestId('project-card-move-earlier-KAN'));
    fireEvent.click(screen.getByTestId('project-card-move-later-KAN'));
    expect(onMoveAction).toHaveBeenNthCalledWith(7, 'KAN', 'top');
    expect(onMoveAction).toHaveBeenNthCalledWith(8, 'KAN', 'earlier');
    expect(onMoveAction).toHaveBeenNthCalledWith(9, 'KAN', 'later');
    expect(screen.getByTestId('location-probe').textContent).toBe('/');

    // Exercise pragmatic DnD callbacks
    expect(captured.drag?.getInitialData?.({} as never)).toEqual({
      type: WORKSPACE_PROJECT_CARD_DND_TYPE,
      projectKey: 'KAN',
      index: 1,
    });
    expect(
      captured.drop?.canDrop?.({
        source: { data: { type: WORKSPACE_PROJECT_CARD_DND_TYPE, projectKey: 'GATELAB' } },
      } as never),
    ).toBe(true);
    expect(
      captured.drop?.canDrop?.({
        source: { data: { type: WORKSPACE_PROJECT_CARD_DND_TYPE, projectKey: 'KAN' } },
      } as never),
    ).toBe(false);

    captured.drop?.onDragEnter?.({ self: { data: { edge: 'after' } } } as never);
    expect(onDropEdgeChange).toHaveBeenCalledWith('KAN', 'after');
    captured.drop?.onDragEnter?.({ self: { data: { edge: 'before' } } } as never);
    expect(onDropEdgeChange).toHaveBeenCalledWith('KAN', 'before');
    captured.drop?.onDrag?.({ self: { data: { edge: 'after' } } } as never);
    expect(onDropEdgeChange).toHaveBeenCalledWith('KAN', 'after');
    captured.drop?.onDrag?.({ self: { data: { edge: 'before' } } } as never);
    expect(onDropEdgeChange).toHaveBeenCalledWith('KAN', 'before');
    captured.drop?.onDragLeave?.({} as never);
    expect(onDropEdgeChange).toHaveBeenCalledWith('KAN', null);
    captured.drop?.onDrop?.({} as never);
    expect(onDropEdgeChange).toHaveBeenCalledWith('KAN', null);
    const dropData = captured.drop?.getData?.({
      input: { clientX: 50, clientY: 50 },
      element: card,
    } as never);
    expect(dropData).toMatchObject({
      type: WORKSPACE_PROJECT_CARD_DND_TYPE,
      projectKey: 'KAN',
    });
  });

  it('renders drop-after class and hides touch controls for single-project workspace', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <WorkspaceProjectCard
          proj={{ ...PROJECT_GATELAB, description_markdown: '' }}
          index={0}
          total={1}
          projEffective={DEFAULT_PROJECT_EFFECTIVE_FEATURES}
          defaultRoute="/projects/GATELAB/board"
          canSeeSettings={false}
          isDragging={false}
          dropEdge="after"
          onDropEdgeChange={vi.fn()}
          onMoveAction={vi.fn()}
          registerHandleRef={vi.fn()}
          draggableFactory={vi.fn(() => vi.fn()) as never}
          dropTargetFactory={vi.fn(() => vi.fn()) as never}
        />
      </MemoryRouter>,
    );
    const card = screen.getByTestId('project-card-GATELAB');
    expect(card.className).toContain('kb-project-card--drop-after');
    expect(screen.queryByTestId('project-card-touch-reorder-GATELAB')).toBeNull();
    expect(screen.queryByText('Settings')).toBeNull();
  });
});

describe('WorkspaceHomeView + Sidebar live reorder sync & rollback (KAN-623)', () => {
  beforeEach(() => {
    setCsrfToken('csrf-token-kan623');
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    setCsrfToken(null);
  });

  it('reorders via keyboard Home, announces, updates Sidebar PROJECTS + New Work Item, and persists', async () => {
    let serverOrder = ['GATELAB', 'KAN', 'OPS'];
    const putCalls: string[][] = [];

    vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/auth/me')) {
        return Promise.resolve(
          jsonResponse({
            id: 'u-1',
            is_workspace_admin: true,
            workspace_role: 'WORKSPACE_ADMIN',
          }),
        );
      }
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(jsonResponse({ authenticated: true, csrf_token: 'csrf-token-kan623' }));
      }
      if (url.includes('/api/v1/users/me/project-order') && init?.method === 'PUT') {
        const rawBody = typeof init.body === 'string' ? init.body : '{}';
        const parsed = JSON.parse(rawBody) as { project_keys: string[] };
        serverOrder = parsed.project_keys;
        putCalls.push(parsed.project_keys);
        return Promise.resolve(jsonResponse({ project_keys: serverOrder }));
      }
      if (url.includes('/api/v1/projects/autocomplete')) {
        const ordered = applyProjectOrder(SAMPLE_PROJECTS, serverOrder);
        return Promise.resolve(
          jsonResponse({ items: ordered, has_more: false, total_count: ordered.length }),
        );
      }
      if (url.includes('/api/v1/projects')) {
        const ordered = applyProjectOrder(SAMPLE_PROJECTS, serverOrder);
        return Promise.resolve(jsonResponse({ items: ordered }));
      }
      if (url.includes('/api/v1/workspaces')) {
        return Promise.resolve(jsonResponse([{ id: 'ws-1', name: 'General', slug: 'default', is_current: true }]));
      }
      return Promise.resolve(jsonResponse({}));
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/']}>
          <Routes>
            <Route
              path="/"
              element={
                <>
                  <RealtimeStatus state="open" />
                  <LocationProbe />
                  <Sidebar activePath="/" />
                  <WorkspaceHomeView />
                </>
              }
            />
            <Route path="/projects/:key/issues" element={<LocationProbe />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('project-card-GATELAB')).toBeDefined();
      expect(screen.getByTestId('sidebar-project-tree-GATELAB')).toBeDefined();
    });

    const grid = screen.getByTestId('workspace-projects-grid');
    const initialCards = Array.from(grid.querySelectorAll('article')).map((el) =>
      el.getAttribute('data-project-key'),
    );
    expect(initialCards).toEqual(['GATELAB', 'KAN', 'OPS']);

    // Press Home on Kanban Platform drag handle to move it to #1
    const kanHandle = screen.getByTestId('project-card-drag-handle-KAN');
    kanHandle.focus();
    fireEvent.keyDown(kanHandle, { key: 'Home' });

    // Workspace Home grid updates immediately
    await waitFor(() => {
      const updatedCards = Array.from(grid.querySelectorAll('article')).map((el) =>
        el.getAttribute('data-project-key'),
      );
      expect(updatedCards).toEqual(['KAN', 'GATELAB', 'OPS']);
    });

    // Live region announced the move
    expect(screen.getByRole('status').textContent).toContain(
      'Kanban Platform moved to position 1 of 3',
    );

    // Sidebar PROJECTS list immediately reordered with KAN #1 and expanded
    const sidebarNav = screen.getByRole('navigation', { name: 'Projects navigation' });
    const sidebarProjectNames = Array.from(
      sidebarNav.querySelectorAll('.kb-project-expand-name'),
    ).map((el) => el.textContent);
    expect(sidebarProjectNames).toEqual(['Kanban Platform', 'Gate Lab', 'Operations']);
    expect(
      screen.getByRole('button', { name: 'Project: Kanban Platform' }).getAttribute('aria-expanded'),
    ).toBe('true');

    // PUT /api/v1/users/me/project-order persisted the new order
    await waitFor(() => {
      expect(putCalls).toEqual([['KAN', 'GATELAB', 'OPS']]);
    });

    // Clicking + New Work Item targets the new #1 project (KAN)
    fireEvent.click(screen.getByTestId('home-create-issue-btn'));
    await waitFor(() => {
      expect(screen.getByTestId('location-probe').textContent).toBe('/projects/KAN/issues?create=1');
    });
  });

  it('rolls back Workspace Home and Sidebar order when PUT /api/v1/users/me/project-order fails', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/auth/me')) {
        return Promise.resolve(jsonResponse({ id: 'u-1', workspace_role: 'WORKSPACE_MEMBER' }));
      }
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(jsonResponse({ authenticated: true, csrf_token: 'csrf-token-kan623' }));
      }
      if (url.includes('/api/v1/users/me/project-order') && init?.method === 'PUT') {
        return Promise.resolve(jsonResponse({ code: 'INTERNAL_ERROR' }, 500));
      }
      if (url.includes('/api/v1/projects/autocomplete')) {
        return Promise.resolve(
          jsonResponse({ items: SAMPLE_PROJECTS, has_more: false, total_count: 3 }),
        );
      }
      if (url.includes('/api/v1/projects')) {
        return Promise.resolve(jsonResponse({ items: SAMPLE_PROJECTS }));
      }
      if (url.includes('/api/v1/workspaces')) {
        return Promise.resolve(jsonResponse([{ id: 'ws-1', name: 'General', slug: 'default', is_current: true }]));
      }
      return Promise.resolve(jsonResponse({}));
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={['/']}>
          <RealtimeStatus state="open" />
          <Sidebar activePath="/" />
          <WorkspaceHomeView />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('project-card-KAN')).toBeDefined();
    });

    fireEvent.click(screen.getByTestId('project-card-move-top-KAN'));

    // Error alert appears and order rolls back to GATELAB, KAN, OPS
    await waitFor(() => {
      expect(screen.getByTestId('workspace-project-reorder-error')).toBeDefined();
    });

    const grid = screen.getByTestId('workspace-projects-grid');
    const restoredCards = Array.from(grid.querySelectorAll('article')).map((el) =>
      el.getAttribute('data-project-key'),
    );
    expect(restoredCards).toEqual(['GATELAB', 'KAN', 'OPS']);

    const sidebarNav = screen.getByRole('navigation', { name: 'Projects navigation' });
    const sidebarProjectNames = Array.from(
      sidebarNav.querySelectorAll('.kb-project-expand-name'),
    ).map((el) => el.textContent);
    expect(sidebarProjectNames).toEqual(['Gate Lab', 'Kanban Platform', 'Operations']);
  });
});
