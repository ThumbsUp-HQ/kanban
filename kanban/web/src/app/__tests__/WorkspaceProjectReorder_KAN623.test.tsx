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
  EMPTY_PROJECT_DESCRIPTION,
  renderInlineBackticks,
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

    // Top-right layout: drag handle lives in .kb-project-card-reorder-controls, NOT inside .kb-project-card-identity
    const identity = card.querySelector('.kb-project-card-identity');
    const controls = screen.getByTestId('project-card-reorder-controls-KAN');
    expect(identity?.querySelector('[data-testid="project-card-drag-handle-KAN"]')).toBeNull();
    expect(controls.querySelector('[data-testid="project-card-drag-handle-KAN"]')).not.toBeNull();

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

    // Compact up/down reorder buttons must use aria-labels and NOT navigate
    const upBtn = screen.getByLabelText('Move Kanban Platform up');
    const downBtn = screen.getByLabelText('Move Kanban Platform down');
    fireEvent.click(upBtn);
    fireEvent.click(downBtn);
    expect(onMoveAction).toHaveBeenNthCalledWith(7, 'KAN', 'earlier');
    expect(onMoveAction).toHaveBeenNthCalledWith(8, 'KAN', 'later');
    // Tapping pill wrapper padding never bubbles/navigates
    fireEvent.pointerDown(controls);
    fireEvent.keyDown(controls, { key: 'Enter' });
    fireEvent.click(controls);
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
    expect(screen.queryByTestId('project-card-reorder-controls-GATELAB')).toBeNull();
    expect(screen.queryByText('Settings')).toBeNull();
    expect(screen.getByText('No description added yet.')).toBeDefined();
    expect(screen.queryByText('Project workspace for issues, cycles, and docs.')).toBeNull();
  });

  it('renders inline backticks as code elements, keeps HTML inert, and handles edge cases (KAN-950)', () => {
    const desc =
      'Uses `api/v1/projects`, `` pnpm `test` ``, and `<script>alert(1)</script>` plus <img src=x onerror=alert(2)>';
    render(
      <MemoryRouter initialEntries={['/']}>
        <WorkspaceProjectCard
          proj={{ ...PROJECT_GATELAB, description_markdown: desc }}
          index={0}
          total={1}
          projEffective={DEFAULT_PROJECT_EFFECTIVE_FEATURES}
          defaultRoute="/projects/GATELAB/board"
          canSeeSettings={false}
          isDragging={false}
          dropEdge={null}
          onDropEdgeChange={vi.fn()}
          onMoveAction={vi.fn()}
          registerHandleRef={vi.fn()}
          draggableFactory={vi.fn(() => vi.fn()) as never}
          dropTargetFactory={vi.fn(() => vi.fn()) as never}
        />
      </MemoryRouter>,
    );

    const card = screen.getByTestId('project-card-GATELAB');
    const descEl = card.querySelector('.kb-project-card-desc');
    expect(descEl).not.toBeNull();

    const codeEls = Array.from(card.querySelectorAll('code.kb-project-card-code'));
    expect(codeEls.map((el) => el.textContent)).toEqual([
      'api/v1/projects',
      'pnpm `test`',
      '<script>alert(1)</script>',
    ]);

    // No raw HTML script or img elements injected
    expect(card.querySelector('script')).toBeNull();
    expect(card.querySelector('img[src="x"]')).toBeNull();
    expect(descEl?.textContent).toContain('<script>alert(1)</script>');
    expect(descEl?.textContent).toContain('<img src=x onerror=alert(2)>');

    // No literal backticks surrounding parsed single-tick code spans
    expect(descEl?.textContent).not.toContain('`api/v1/projects`');
    expect(descEl?.textContent).not.toContain('`<script>alert(1)</script>`');
  });

  it('replaces whitespace-only description with empty fallback and handles unmatched/longer backticks (KAN-950)', () => {
    expect(EMPTY_PROJECT_DESCRIPTION).toBe('No description added yet.');
    expect(renderInlineBackticks('plain text')).toEqual(['plain text']);
    expect(renderInlineBackticks('unmatched `tick here')).toEqual(['unmatched `', 'tick here']);
    expect(renderInlineBackticks('skip ``longer`` `ok`')).toHaveLength(4);
    expect(renderInlineBackticks('single `has `` inside` end')).toHaveLength(3);
    expect(renderInlineBackticks('empty `` ticks')).toEqual(['empty ``', ' ticks']);
    expect(renderInlineBackticks('` `')).toHaveLength(1);
    expect(renderInlineBackticks('` padded `')).toHaveLength(1);
    expect(renderInlineBackticks('`start` middle')).toHaveLength(2);

    render(
      <MemoryRouter initialEntries={['/']}>
        <WorkspaceProjectCard
          proj={{ ...PROJECT_GATELAB, name: 'DegenerativePixels', description_markdown: '   \n  ' }}
          index={0}
          total={1}
          projEffective={DEFAULT_PROJECT_EFFECTIVE_FEATURES}
          defaultRoute="/projects/GATELAB/board"
          canSeeSettings={false}
          isDragging={false}
          dropEdge={null}
          onDropEdgeChange={vi.fn()}
          onMoveAction={vi.fn()}
          registerHandleRef={vi.fn()}
          draggableFactory={vi.fn(() => vi.fn()) as never}
          dropTargetFactory={vi.fn(() => vi.fn()) as never}
        />
      </MemoryRouter>,
    );

    expect(screen.getByText('No description added yet.')).toBeDefined();
    expect(screen.getByText('DegenerativePixels')).toBeDefined();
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

    fireEvent.click(screen.getByTestId('project-card-move-up-KAN'));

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

describe('Mobile top-right reorder controls and pointer touch-drag (KAN-633)', () => {
  beforeEach(() => {
    setCsrfToken('csrf-token-kan633');
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    setCsrfToken(null);
  });

  it('enforces boundary disabled states and prevents padding taps from navigating', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <WorkspaceProjectCard
          proj={PROJECT_GATELAB}
          index={0}
          total={3}
          projEffective={DEFAULT_PROJECT_EFFECTIVE_FEATURES}
          defaultRoute="/projects/GATELAB/board"
          canSeeSettings={false}
          isDragging={false}
          dropEdge={null}
          onDropEdgeChange={vi.fn()}
          onMoveAction={vi.fn()}
          registerHandleRef={vi.fn()}
          draggableFactory={vi.fn(() => vi.fn()) as never}
          dropTargetFactory={vi.fn(() => vi.fn()) as never}
        />
        <WorkspaceProjectCard
          proj={PROJECT_OPS}
          index={2}
          total={3}
          projEffective={DEFAULT_PROJECT_EFFECTIVE_FEATURES}
          defaultRoute="/projects/OPS/board"
          canSeeSettings={false}
          isDragging={false}
          dropEdge={null}
          onDropEdgeChange={vi.fn()}
          onMoveAction={vi.fn()}
          registerHandleRef={vi.fn()}
          draggableFactory={vi.fn(() => vi.fn()) as never}
          dropTargetFactory={vi.fn(() => vi.fn()) as never}
        />
        <LocationProbe />
      </MemoryRouter>,
    );

    const gatelabUp = screen.getByLabelText<HTMLButtonElement>('Move Gate Lab up');
    const gatelabDown = screen.getByLabelText<HTMLButtonElement>('Move Gate Lab down');
    expect(gatelabUp.disabled).toBe(true);
    expect(gatelabDown.disabled).toBe(false);

    const opsUp = screen.getByLabelText<HTMLButtonElement>('Move Operations up');
    const opsDown = screen.getByLabelText<HTMLButtonElement>('Move Operations down');
    expect(opsUp.disabled).toBe(false);
    expect(opsDown.disabled).toBe(true);

    // Tapping disabled button or pill padding stops propagation and never navigates
    fireEvent.pointerDown(screen.getByTestId('project-card-reorder-controls-GATELAB'));
    fireEvent.click(screen.getByTestId('project-card-reorder-controls-GATELAB'));
    fireEvent.click(gatelabUp);
    expect(screen.getByTestId('location-probe').textContent).toBe('/');
  });

  it('supports touch/pen pointer drag threshold, drop targets, auto-scroll, and cancellation', () => {
    const onDropEdgeChange = vi.fn();
    const onDragStateChange = vi.fn();
    const onReorderDrop = vi.fn();

    render(
      <MemoryRouter initialEntries={['/']}>
        <div className="kb-main-canvas" data-testid="test-main-canvas">
          <WorkspaceProjectCard
            proj={PROJECT_GATELAB}
            index={0}
            total={3}
            projEffective={DEFAULT_PROJECT_EFFECTIVE_FEATURES}
            defaultRoute="/projects/GATELAB/board"
            canSeeSettings={false}
            isDragging={false}
            dropEdge={null}
            onDropEdgeChange={onDropEdgeChange}
            onMoveAction={vi.fn()}
            onDragStateChange={onDragStateChange}
            onReorderDrop={onReorderDrop}
            registerHandleRef={vi.fn()}
            draggableFactory={vi.fn(() => vi.fn()) as never}
            dropTargetFactory={vi.fn(() => vi.fn()) as never}
          />
          <WorkspaceProjectCard
            proj={PROJECT_KAN}
            index={1}
            total={3}
            projEffective={DEFAULT_PROJECT_EFFECTIVE_FEATURES}
            defaultRoute="/projects/KAN/board"
            canSeeSettings={false}
            isDragging={false}
            dropEdge={null}
            onDropEdgeChange={onDropEdgeChange}
            onMoveAction={vi.fn()}
            onDragStateChange={onDragStateChange}
            onReorderDrop={onReorderDrop}
            registerHandleRef={vi.fn()}
            draggableFactory={vi.fn(() => vi.fn()) as never}
            dropTargetFactory={vi.fn(() => vi.fn()) as never}
          />
          <WorkspaceProjectCard
            proj={PROJECT_OPS}
            index={2}
            total={3}
            projEffective={DEFAULT_PROJECT_EFFECTIVE_FEATURES}
            defaultRoute="/projects/OPS/board"
            canSeeSettings={false}
            isDragging={false}
            dropEdge={null}
            onDropEdgeChange={onDropEdgeChange}
            onMoveAction={vi.fn()}
            onDragStateChange={onDragStateChange}
            onReorderDrop={onReorderDrop}
            registerHandleRef={vi.fn()}
            draggableFactory={vi.fn(() => vi.fn()) as never}
            dropTargetFactory={vi.fn(() => vi.fn()) as never}
          />
        </div>
      </MemoryRouter>,
    );

    const canvas = screen.getByTestId('test-main-canvas');
    Object.defineProperty(canvas, 'scrollHeight', { value: 1200, configurable: true });
    Object.defineProperty(canvas, 'clientHeight', { value: 500, configurable: true });
    canvas.scrollTop = 100;
    vi.spyOn(canvas, 'getBoundingClientRect').mockReturnValue({
      left: 0,
      right: 390,
      top: 50,
      bottom: 550,
      width: 390,
      height: 500,
      x: 0,
      y: 50,
      toJSON: () => ({}),
    });

    const gateCard = screen.getByTestId('project-card-GATELAB');
    const kanCard = screen.getByTestId('project-card-KAN');
    const opsCard = screen.getByTestId('project-card-OPS');
    vi.spyOn(gateCard, 'getBoundingClientRect').mockReturnValue({
      left: 12,
      right: 378,
      top: 60,
      bottom: 200,
      width: 366,
      height: 140,
      x: 12,
      y: 60,
      toJSON: () => ({}),
    });
    vi.spyOn(kanCard, 'getBoundingClientRect').mockReturnValue({
      left: 12,
      right: 378,
      top: 220,
      bottom: 360,
      width: 366,
      height: 140,
      x: 12,
      y: 220,
      toJSON: () => ({}),
    });
    vi.spyOn(opsCard, 'getBoundingClientRect').mockReturnValue({
      left: 12,
      right: 378,
      top: 380,
      bottom: 520,
      width: 366,
      height: 140,
      x: 12,
      y: 380,
      toJSON: () => ({}),
    });

    // Narrow single-column viewport so computeProjectCardDropEdge uses Y axis
    const origWidth = window.innerWidth;
    Object.defineProperty(window, 'innerWidth', { value: 390, writable: true, configurable: true });

    const origElementFromPointDesc = Object.getOwnPropertyDescriptor(
      document,
      'elementFromPoint',
    );
    document.elementFromPoint = vi.fn(() => null);

    try {
      const gateHandle = screen.getByTestId('project-card-drag-handle-GATELAB');
      const setPointerCapture = vi.fn();
      const hasPointerCapture = vi.fn(() => true);
      const releasePointerCapture = vi.fn();
      gateHandle.setPointerCapture = setPointerCapture;
      gateHandle.hasPointerCapture = hasPointerCapture;
      gateHandle.releasePointerCapture = releasePointerCapture;

      // Mouse pointerDown does not start a touch session
      fireEvent.pointerDown(gateHandle, { pointerType: 'mouse', pointerId: 1, clientX: 330, clientY: 90, isPrimary: true });
      fireEvent.pointerMove(gateHandle, { pointerType: 'mouse', pointerId: 1, clientX: 330, clientY: 300, isPrimary: true });
      expect(onDragStateChange).not.toHaveBeenCalled();

      // Below threshold (< 6px) touch movement does not activate drag or commit reorder
      fireEvent.pointerDown(gateHandle, { pointerType: 'touch', pointerId: 2, clientX: 330, clientY: 90, isPrimary: true });
      expect(setPointerCapture).toHaveBeenCalledWith(2);
      fireEvent.pointerMove(gateHandle, { pointerType: 'touch', pointerId: 2, clientX: 332, clientY: 93, isPrimary: true });
      expect(onDragStateChange).not.toHaveBeenCalled();
      fireEvent.pointerUp(gateHandle, { pointerType: 'touch', pointerId: 2, clientX: 332, clientY: 93, isPrimary: true });
      expect(onReorderDrop).not.toHaveBeenCalled();

      // Full touch drag past threshold across KAN -> OPS -> empty gap -> OPS (after), plus auto-scroll near bottom/top edges
      document.elementFromPoint = vi.fn((_x: number, y: number) => (y >= 220 && y <= 360 ? kanCard : null));
      fireEvent.pointerDown(gateHandle, { pointerType: 'touch', pointerId: 3, clientX: 330, clientY: 90, isPrimary: true });
      fireEvent.pointerMove(gateHandle, { pointerType: 'touch', pointerId: 3, clientX: 200, clientY: 250, isPrimary: true });
      expect(onDragStateChange).toHaveBeenCalledWith('GATELAB', true);
      expect(gateCard.className).toContain('kb-project-card--dragging');
      expect(onDropEdgeChange).toHaveBeenCalledWith('KAN', 'before');

      // Move out to grid gap (clears active target)
      fireEvent.pointerMove(gateHandle, { pointerType: 'touch', pointerId: 3, clientX: 200, clientY: 210, isPrimary: true });
      expect(onDropEdgeChange).toHaveBeenCalledWith('KAN', null);

      // Re-enter KAN, then move directly to OPS without passing through empty gap
      fireEvent.pointerMove(gateHandle, { pointerType: 'touch', pointerId: 3, clientX: 200, clientY: 250, isPrimary: true });
      expect(onDropEdgeChange).toHaveBeenCalledWith('KAN', 'before');
      fireEvent.pointerMove(gateHandle, { pointerType: 'touch', pointerId: 3, clientX: 200, clientY: 450, isPrimary: true });
      expect(onDropEdgeChange).toHaveBeenCalledWith('KAN', null);

      // Mismatched pointerId is ignored during active drag
      fireEvent.pointerUp(gateHandle, { pointerType: 'touch', pointerId: 99, clientX: 200, clientY: 450, isPrimary: true });

      // Move near bottom edge over OPS (bounding-box fallback + auto-scroll down)
      const prevScroll = canvas.scrollTop;
      fireEvent.pointerMove(gateHandle, { pointerType: 'touch', pointerId: 3, clientX: 200, clientY: 515, isPrimary: true });
      expect(canvas.scrollTop).toBeGreaterThan(prevScroll);
      expect(onDropEdgeChange).toHaveBeenCalledWith('OPS', 'after');

      // Move near top edge triggers scroll up
      canvas.scrollTop = 100;
      fireEvent.pointerMove(gateHandle, { pointerType: 'touch', pointerId: 3, clientX: 200, clientY: 60, isPrimary: true });
      expect(canvas.scrollTop).toBeLessThan(100);

      // Re-enter OPS after-half and release
      fireEvent.pointerMove(gateHandle, { pointerType: 'touch', pointerId: 3, clientX: 200, clientY: 510, isPrimary: true });
      fireEvent.pointerUp(gateHandle, { pointerType: 'touch', pointerId: 3, clientX: 200, clientY: 510, isPrimary: true });

      expect(releasePointerCapture).toHaveBeenCalledWith(3);
      expect(onDropEdgeChange).toHaveBeenLastCalledWith('OPS', null);
      expect(onDragStateChange).toHaveBeenLastCalledWith('GATELAB', false);
      expect(onReorderDrop).toHaveBeenCalledWith('GATELAB', 'OPS', 'after');

      // Pen drag cancelled via pointercancel resets cleanly without committing reorder
      onReorderDrop.mockClear();
      fireEvent.pointerDown(gateHandle, { pointerType: 'pen', pointerId: 4, clientX: 330, clientY: 90, isPrimary: true });
      fireEvent.pointerMove(gateHandle, { pointerType: 'pen', pointerId: 4, clientX: 200, clientY: 250, isPrimary: true });
      fireEvent.pointerCancel(gateHandle, { pointerType: 'pen', pointerId: 4, clientX: 200, clientY: 250, isPrimary: true });
      expect(onDragStateChange).toHaveBeenLastCalledWith('GATELAB', false);
      expect(onReorderDrop).not.toHaveBeenCalled();

      // Active touch drag cleared on unmount (resets target drop edge and drag state)
      fireEvent.pointerDown(gateHandle, { pointerType: 'touch', pointerId: 5, clientX: 330, clientY: 90, isPrimary: true });
      fireEvent.pointerMove(gateHandle, { pointerType: 'touch', pointerId: 5, clientX: 200, clientY: 250, isPrimary: true });
      cleanup();
      expect(onDropEdgeChange).toHaveBeenLastCalledWith('KAN', null);
      expect(onDragStateChange).toHaveBeenLastCalledWith('GATELAB', false);
    } finally {
      if (origElementFromPointDesc) {
        Object.defineProperty(document, 'elementFromPoint', origElementFromPointDesc);
      } else {
        Reflect.deleteProperty(document, 'elementFromPoint');
      }
      Object.defineProperty(window, 'innerWidth', { value: origWidth, writable: true, configurable: true });
    }
  });

  it('commits touch pointer-drag reorder through WorkspaceHomeView and persists PUT /api/v1/users/me/project-order', async () => {
    const putCalls: string[][] = [];
    vi.spyOn(window, 'fetch').mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/auth/me')) {
        return Promise.resolve(jsonResponse({ id: 'u-1', workspace_role: 'WORKSPACE_MEMBER' }));
      }
      if (url.includes('/api/v1/auth/session')) {
        return Promise.resolve(jsonResponse({ authenticated: true, csrf_token: 'csrf-token-kan633' }));
      }
      if (url.includes('/api/v1/users/me/project-order') && init?.method === 'PUT') {
        const rawBody = typeof init.body === 'string' ? init.body : '{}';
        const body = JSON.parse(rawBody) as { project_keys: string[] };
        putCalls.push(body.project_keys);
        return Promise.resolve(jsonResponse({ project_keys: body.project_keys }));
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

    const origWidth = window.innerWidth;
    Object.defineProperty(window, 'innerWidth', { value: 390, writable: true, configurable: true });
    const origElementFromPointDesc = Object.getOwnPropertyDescriptor(
      document,
      'elementFromPoint',
    );

    try {
      const gateCard = screen.getByTestId('project-card-GATELAB');
      const kanHandle = screen.getByTestId('project-card-drag-handle-KAN');
      vi.spyOn(gateCard, 'getBoundingClientRect').mockReturnValue({
        left: 12,
        right: 378,
        top: 60,
        bottom: 200,
        width: 366,
        height: 140,
        x: 12,
        y: 60,
        toJSON: () => ({}),
      });
      document.elementFromPoint = vi.fn(() => gateCard);

      fireEvent.pointerDown(kanHandle, { pointerType: 'touch', pointerId: 9, clientX: 330, clientY: 250, isPrimary: true });
      fireEvent.pointerMove(kanHandle, { pointerType: 'touch', pointerId: 9, clientX: 200, clientY: 90, isPrimary: true });

      await waitFor(() => {
        expect(gateCard.className).toContain('kb-project-card--drop-before');
      });

      fireEvent.pointerUp(kanHandle, { pointerType: 'touch', pointerId: 9, clientX: 200, clientY: 90, isPrimary: true });

      await waitFor(() => {
        const grid = screen.getByTestId('workspace-projects-grid');
        const updatedCards = Array.from(grid.querySelectorAll('article')).map((el) =>
          el.getAttribute('data-project-key'),
        );
        expect(updatedCards).toEqual(['KAN', 'GATELAB', 'OPS']);
      });

      await waitFor(() => {
        expect(putCalls).toEqual([['KAN', 'GATELAB', 'OPS']]);
      });
    } finally {
      if (origElementFromPointDesc) {
        Object.defineProperty(document, 'elementFromPoint', origElementFromPointDesc);
      } else {
        Reflect.deleteProperty(document, 'elementFromPoint');
      }
      Object.defineProperty(window, 'innerWidth', { value: origWidth, writable: true, configurable: true });
    }
  });
});
