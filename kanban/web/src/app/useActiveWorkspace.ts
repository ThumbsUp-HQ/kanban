/**
 * Single Authoritative Active Workspace Resolution Hook (KAN-568).
 *
 * Resolves the active workspace identity cleanly from:
 * 1. The owning workspace fields of the active `ProjectResponse` (`workspace_id`,
 *    `workspace_name`, `workspace_slug`, `workspace_icon_type`, `workspace_icon_emoji`,
 *    `workspace_icon_url`) when inside a project route.
 * 2. Otherwise, `workspaces.find((w) => w.is_current) ?? workspaces[0]` from `GET /api/v1/workspaces`.
 * 3. Safe fallback `{ id: '', name: 'General', slug: 'default', iconType: 'emoji', iconEmoji: '👍', iconUrl: null }`
 *    when the workspace list is empty or unseeded.
 *
 * Synchronizes live via TanStack Query invalidation on `kb:workspace-switched`,
 * `kb:workspace-updated`, and `kb:project-updated`.
 */

import { useContext, useEffect, useMemo } from 'react';
import {
  QueryClient,
  QueryClientContext,
  useQuery,
} from '@tanstack/react-query';
import { qk } from '../api/queryKeys';
import type { EntityIconType } from '../components/entity/EntityAvatar';
import {
  DEFAULT_WORKSPACE_FEATURES,
  normalizeWorkspaceFeatures,
  type WorkspaceFeatures,
} from '../features/feature-toggles/featureToggles';

let fallbackClient: QueryClient | null = null;
function getFallbackQueryClient(): QueryClient {
  fallbackClient ??= new QueryClient();
  return fallbackClient;
}

export interface WorkspaceListItem {
  id: string;
  name: string;
  slug: string;
  is_current?: boolean | undefined;
  role?: string | null | undefined;
  icon_type?: EntityIconType | null | undefined;
  icon_emoji?: string | null | undefined;
  icon_url?: string | null | undefined;
  features?: Partial<Record<string, unknown>> | null | undefined;
}

export interface ActiveProjectWorkspaceMeta {
  workspace_id?: string | null | undefined;
  workspace_name?: string | null | undefined;
  workspace_slug?: string | null | undefined;
  workspace_icon_type?: EntityIconType | null | undefined;
  workspace_icon_emoji?: string | null | undefined;
  workspace_icon_url?: string | null | undefined;
}

export interface ActiveWorkspaceInfo {
  id: string;
  name: string;
  slug: string;
  iconType: EntityIconType;
  iconEmoji: string | null;
  iconUrl: string | null;
  features?: WorkspaceFeatures | undefined;
}

export interface UseActiveWorkspaceOptions {
  projectKey?: string | undefined;
  activeProject?: ActiveProjectWorkspaceMeta | null | undefined;
  enabled?: boolean | undefined;
}

export const DEFAULT_WORKSPACE_FALLBACK: ActiveWorkspaceInfo = {
  id: '',
  name: 'General',
  slug: 'default',
  iconType: 'emoji',
  iconEmoji: '👍',
  iconUrl: null,
  features: DEFAULT_WORKSPACE_FEATURES,
};

async function fetchWorkspaceList(signal?: AbortSignal): Promise<WorkspaceListItem[]> {
  try {
    const res = await fetch('/api/v1/workspaces', {
      method: 'GET',
      headers: { Accept: 'application/json' },
      credentials: 'same-origin',
      signal: signal ?? null,
    });
    if (!res.ok) {
      return [];
    }
    const data = (await res.json()) as
      | WorkspaceListItem[]
      | { items?: WorkspaceListItem[] };
    if (Array.isArray(data)) {
      return data;
    }
    return Array.isArray(data.items) ? data.items : [];
  } catch {
    return [];
  }
}

async function fetchProjectMeta(
  projectKey: string,
  signal?: AbortSignal,
): Promise<ActiveProjectWorkspaceMeta | null> {
  try {
    const res = await fetch(`/api/v1/projects/${encodeURIComponent(projectKey)}`, {
      method: 'GET',
      headers: { Accept: 'application/json' },
      credentials: 'same-origin',
      signal: signal ?? null,
    });
    if (!res.ok) {
      return null;
    }
    return (await res.json()) as ActiveProjectWorkspaceMeta;
  } catch {
    return null;
  }
}

function normalizeIconType(raw: string | null | undefined): EntityIconType {
  if (raw === 'emoji' || raw === 'image' || raw === 'letters') {
    return raw;
  }
  return 'letters';
}

function firstNonEmpty(...candidates: (string | null | undefined)[]): string | null {
  for (const candidate of candidates) {
    const trimmed = candidate?.trim();
    if (trimmed) {
      return trimmed;
    }
  }
  return null;
}

export function useActiveWorkspace(
  options: UseActiveWorkspaceOptions = {},
): ActiveWorkspaceInfo {
  const { projectKey, activeProject, enabled = true } = options;
  const contextClient = useContext(QueryClientContext);
  const queryClient = contextClient ?? getFallbackQueryClient();
  const isQueryEnabled = enabled && Boolean(contextClient);

  const workspacesQuery = useQuery<WorkspaceListItem[]>(
    {
      queryKey: qk.workspaces(),
      queryFn: ({ signal }) => fetchWorkspaceList(signal),
      enabled: isQueryEnabled,
      staleTime: 60000,
    },
    queryClient,
  );

  const hasManagedProjectMeta = activeProject !== undefined;
  const hasExplicitProjectMeta = Boolean(
    activeProject &&
      (firstNonEmpty(activeProject.workspace_name) !== null ||
        firstNonEmpty(activeProject.workspace_id) !== null),
  );

  const projectQuery = useQuery<ActiveProjectWorkspaceMeta | null>(
    {
      queryKey: ['active-workspace', 'project', projectKey ?? ''],
      queryFn: ({ signal }) => fetchProjectMeta(projectKey ?? '', signal),
      enabled: isQueryEnabled && Boolean(projectKey) && !hasManagedProjectMeta,
      staleTime: 60000,
    },
    queryClient,
  );

  useEffect(() => {
    if (!contextClient) return;
    const handleWorkspaceChange = (): void => {
      void queryClient.invalidateQueries({ queryKey: qk.workspaces() });
      void queryClient.invalidateQueries({ queryKey: qk.projects() });
      void queryClient.invalidateQueries({ queryKey: ['active-workspace', 'project'] });
      if (projectKey) {
        void queryClient.invalidateQueries({ queryKey: qk.project(projectKey) });
      } else {
        void queryClient.invalidateQueries({ queryKey: ['project'] });
      }
    };

    const handleProjectUpdate = (e: Event): void => {
      const detail = (e as CustomEvent<{ identifier?: string; key?: string } | null | undefined>).detail;
      const targetKey = detail?.identifier ?? detail?.key ?? projectKey;
      void queryClient.invalidateQueries({ queryKey: qk.projects() });
      void queryClient.invalidateQueries({ queryKey: ['active-workspace', 'project'] });
      if (targetKey) {
        void queryClient.invalidateQueries({ queryKey: qk.project(targetKey) });
      } else {
        void queryClient.invalidateQueries({ queryKey: ['project'] });
      }
    };

    window.addEventListener('kb:workspace-switched', handleWorkspaceChange);
    window.addEventListener('kb:workspace-updated', handleWorkspaceChange);
    window.addEventListener('kb:project-updated', handleProjectUpdate);

    return () => {
      window.removeEventListener('kb:workspace-switched', handleWorkspaceChange);
      window.removeEventListener('kb:workspace-updated', handleWorkspaceChange);
      window.removeEventListener('kb:project-updated', handleProjectUpdate);
    };
  }, [contextClient, queryClient, projectKey]);

  return useMemo<ActiveWorkspaceInfo>(() => {
    const workspaces = workspacesQuery.data ?? [];
    const resolvedProjectMeta = hasExplicitProjectMeta
      ? activeProject
      : projectQuery.data;

    if (
      projectKey &&
      resolvedProjectMeta &&
      (firstNonEmpty(resolvedProjectMeta.workspace_name) !== null ||
        firstNonEmpty(resolvedProjectMeta.workspace_id) !== null)
    ) {
      const matchedWorkspace = resolvedProjectMeta.workspace_id
        ? workspaces.find((w) => w.id === resolvedProjectMeta.workspace_id)
        : undefined;

      const resolvedName =
        firstNonEmpty(resolvedProjectMeta.workspace_name, matchedWorkspace?.name) ??
        DEFAULT_WORKSPACE_FALLBACK.name;
      const resolvedSlug =
        firstNonEmpty(resolvedProjectMeta.workspace_slug, matchedWorkspace?.slug) ??
        DEFAULT_WORKSPACE_FALLBACK.slug;

      const rawIconType =
        resolvedProjectMeta.workspace_icon_type ??
        matchedWorkspace?.icon_type;

      return {
        id:
          resolvedProjectMeta.workspace_id ??
          matchedWorkspace?.id ??
          '',
        name: resolvedName,
        slug: resolvedSlug,
        iconType: normalizeIconType(rawIconType),
        iconEmoji:
          resolvedProjectMeta.workspace_icon_emoji ??
          matchedWorkspace?.icon_emoji ??
          null,
        iconUrl:
          resolvedProjectMeta.workspace_icon_url ??
          matchedWorkspace?.icon_url ??
          null,
        features: normalizeWorkspaceFeatures(matchedWorkspace?.features),
      };
    }

    const currentWorkspace =
      workspaces.find((w) => w.is_current) ?? workspaces[0];

    if (currentWorkspace && currentWorkspace.name.trim().length > 0) {
      return {
        id: currentWorkspace.id,
        name: currentWorkspace.name,
        slug: currentWorkspace.slug || DEFAULT_WORKSPACE_FALLBACK.slug,
        iconType: normalizeIconType(currentWorkspace.icon_type),
        iconEmoji: currentWorkspace.icon_emoji ?? null,
        iconUrl: currentWorkspace.icon_url ?? null,
        features: normalizeWorkspaceFeatures(currentWorkspace.features),
      };
    }

    return DEFAULT_WORKSPACE_FALLBACK;
  }, [
    workspacesQuery.data,
    hasExplicitProjectMeta,
    activeProject,
    projectQuery.data,
    projectKey,
  ]);
}
