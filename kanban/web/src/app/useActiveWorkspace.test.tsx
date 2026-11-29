import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, act } from '@testing-library/react';
import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  useActiveWorkspace,
  DEFAULT_WORKSPACE_FALLBACK,
  type ActiveProjectWorkspaceMeta,
} from './useActiveWorkspace';
import { qk } from '../api/queryKeys';

function Probe({
  projectKey,
  activeProject,
  enabled,
}: {
  projectKey?: string;
  activeProject?: ActiveProjectWorkspaceMeta | null;
  enabled?: boolean;
}) {
  const ws = useActiveWorkspace({ projectKey, activeProject, enabled });
  return (
    <div
      data-testid="ws-probe"
      data-id={ws.id}
      data-name={ws.name}
      data-slug={ws.slug}
      data-icon-type={ws.iconType}
      data-icon-emoji={ws.iconEmoji ?? ''}
      data-icon-url={ws.iconUrl ?? ''}
    />
  );
}

describe('useActiveWorkspace (KAN-568)', () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    vi.restoreAllMocks();
  });

  it('resolves owning workspace from activeProject even when /api/v1/workspaces has another current workspace', () => {
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/workspaces')) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              {
                id: 'ws-other',
                name: 'Other Workspace',
                slug: 'other',
                is_current: true,
                icon_type: 'letters',
              },
            ]),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    render(
      <QueryClientProvider client={queryClient}>
        <Probe
          projectKey="KAN"
          activeProject={{
            workspace_id: 'ws-dw',
            workspace_name: 'Default Workspace',
            workspace_slug: 'default-workspace',
            workspace_icon_type: 'emoji',
            workspace_icon_emoji: '🚀',
            workspace_icon_url: null,
          }}
        />
      </QueryClientProvider>,
    );

    const probe = screen.getByTestId('ws-probe');
    expect(probe.dataset.id).toBe('ws-dw');
    expect(probe.dataset.name).toBe('Default Workspace');
    expect(probe.dataset.slug).toBe('default-workspace');
    expect(probe.dataset.iconType).toBe('emoji');
    expect(probe.dataset.iconEmoji).toBe('🚀');
  });

  it('fetches project metadata when activeProject is omitted and resolves owning workspace', async () => {
    vi.spyOn(window, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.includes('/api/v1/workspaces')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              items: [
                {
                  id: 'ws-1',
                  name: 'General',
                  slug: 'general',
                  is_current: true,
                  icon_type: 'emoji',
                  icon_emoji: '👍',
                },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      if (url.includes('/api/v1/projects/SEC')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              workspace_id: 'ws-sec',
              workspace_name: 'Security Org',
              workspace_slug: 'security-org',
              workspace_icon_type: 'image',
              workspace_icon_url: '/api/v1/workspaces/ws-sec/icon?v=1',
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          ),
        );
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });

    render(
      <QueryClientProvider client={queryClient}>
        <Probe projectKey="SEC" />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      const probe = screen.getByTestId('ws-probe');
      expect(probe.dataset.name).toBe('Security Org');
      expect(probe.dataset.slug).toBe('security-org');
      expect(probe.dataset.iconType).toBe('image');
      expect(probe.dataset.iconUrl).toBe('/api/v1/workspaces/ws-sec/icon?v=1');
    });
  });

  it('falls back to matched workspace list metadata when activeProject only specifies workspace_id', async () => {
    vi.spyOn(window, 'fetch').mockResolvedValue(
      new Response(
        JSON.stringify([
          {
            id: 'ws-alpha',
            name: 'Alpha Space',
            slug: '',
            is_current: false,
            icon_type: 'unknown' as never,
          },
        ]),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );

    render(
      <QueryClientProvider client={queryClient}>
        <Probe
          projectKey="ALP"
          activeProject={{
            workspace_id: 'ws-alpha',
          }}
        />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      const probe = screen.getByTestId('ws-probe');
      expect(probe.dataset.name).toBe('Alpha Space');
      expect(probe.dataset.slug).toBe('default');
      expect(probe.dataset.iconType).toBe('letters');
    });
  });

  it('falls back to workspaces.find(is_current) ?? workspaces[0] on non-project routes', async () => {
    vi.spyOn(window, 'fetch').mockResolvedValue(
      new Response(
        JSON.stringify([
          { id: 'ws-1', name: 'First Space', slug: 'first', is_current: false, icon_type: 'letters' },
          { id: 'ws-2', name: 'Current Space', slug: 'current', is_current: true, icon_type: 'emoji', icon_emoji: '🌟' },
        ]),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );

    render(
      <QueryClientProvider client={queryClient}>
        <Probe />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      const probe = screen.getByTestId('ws-probe');
      expect(probe.dataset.id).toBe('ws-2');
      expect(probe.dataset.name).toBe('Current Space');
      expect(probe.dataset.iconType).toBe('emoji');
      expect(probe.dataset.iconEmoji).toBe('🌟');
    });
  });

  it('falls back to DEFAULT_WORKSPACE_FALLBACK when workspaces list is empty or fetch fails', async () => {
    vi.spyOn(window, 'fetch').mockRejectedValue(new Error('Network down'));

    render(
      <QueryClientProvider client={queryClient}>
        <Probe projectKey="ERR" />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      const probe = screen.getByTestId('ws-probe');
      expect(probe.dataset.name).toBe(DEFAULT_WORKSPACE_FALLBACK.name);
      expect(probe.dataset.slug).toBe(DEFAULT_WORKSPACE_FALLBACK.slug);
      expect(probe.dataset.iconType).toBe('emoji');
      expect(probe.dataset.iconEmoji).toBe('👍');
    });
  });

  it('handles non-ok HTTP responses and non-array workspaces payloads safely', async () => {
    vi.spyOn(window, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({}), { status: 200, headers: { 'Content-Type': 'application/json' } }),
    );

    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <Probe />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('ws-probe').dataset.name).toBe('General');
    });
    unmount();

    vi.spyOn(window, 'fetch').mockResolvedValue(new Response(null, { status: 500 }));
    const freshQueryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={freshQueryClient}>
        <Probe projectKey="FAIL" />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('ws-probe').dataset.name).toBe('General');
    });
  });

  it('invalidates workspace and project queries on kb:workspace-switched, kb:workspace-updated, and kb:project-updated', () => {
    const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries');
    vi.spyOn(window, 'fetch').mockResolvedValue(
      new Response(JSON.stringify([]), { status: 200, headers: { 'Content-Type': 'application/json' } }),
    );

    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <Probe projectKey="KAN" />
      </QueryClientProvider>,
    );

    act(() => {
      window.dispatchEvent(new CustomEvent('kb:workspace-switched'));
      window.dispatchEvent(new CustomEvent('kb:workspace-updated'));
      window.dispatchEvent(new CustomEvent('kb:project-updated', { detail: { identifier: 'KAN' } }));
    });

    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.workspaces() });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.projects() });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.project('KAN') });
    unmount();

    invalidateSpy.mockClear();
    render(
      <QueryClientProvider client={queryClient}>
        <Probe enabled={false} />
      </QueryClientProvider>,
    );

    act(() => {
      window.dispatchEvent(new CustomEvent('kb:workspace-switched'));
      window.dispatchEvent(new CustomEvent('kb:project-updated'));
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['project'] });
  });

  it('handles activeProject with workspace_name only and workspaces[0] fallback without is_current', async () => {
    vi.spyOn(window, 'fetch').mockImplementation(() =>
      Promise.resolve(
        new Response(
          JSON.stringify([{ id: 'ws-first', name: 'First Only', slug: '' }]),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      ),
    );

    const { unmount } = render(
      <QueryClientProvider client={queryClient}>
        <Probe
          projectKey="NAMEONLY"
          activeProject={{
            workspace_name: 'Name Only Workspace',
          }}
        />
      </QueryClientProvider>,
    );

    const nameOnlyProbe = screen.getByTestId('ws-probe');
    expect(nameOnlyProbe.dataset.id).toBe('');
    expect(nameOnlyProbe.dataset.name).toBe('Name Only Workspace');
    expect(nameOnlyProbe.dataset.slug).toBe('default');
    expect(nameOnlyProbe.dataset.iconType).toBe('letters');
    unmount();

    const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc2}>
        <Probe />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      const firstProbe = screen.getByTestId('ws-probe');
      expect(firstProbe.dataset.id).toBe('ws-first');
      expect(firstProbe.dataset.name).toBe('First Only');
      expect(firstProbe.dataset.slug).toBe('default');
      expect(firstProbe.dataset.iconType).toBe('letters');
    });
  });
});
