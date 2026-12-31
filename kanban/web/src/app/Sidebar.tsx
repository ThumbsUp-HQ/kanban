/**
 * Sidebar Navigation Rail (KB-P3-34, S6.3, KANBA-166, KANBA-167, KAN-569, KAN-573).
 * 256px collapsible navigation rail with pinned 52px Workspace & active Project headings,
 * isolated scrollable nav region, and pinned footer.
 */

import React, {
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type JSX,
  type KeyboardEvent,
} from 'react';
import { Link, NavLink, useLocation, useNavigate } from 'react-router';
import { CreateProjectModal } from '../features/projects/CreateProjectModal';
import { CreateWorkspaceModal, type CreatedWorkspace } from '../features/workspaces/CreateWorkspaceModal';
import { ensureSessionCsrfToken } from '../features/auth/useSessionGuard';
import { setCsrfToken } from '../api/client';
import { QueryClient, QueryClientContext, useQuery } from '@tanstack/react-query';
import { qk } from '../api/queryKeys';
import { EntityAvatar, type EntityIconType } from '../components/entity/EntityAvatar';
import { InPlaceSwitcherDropdown } from '../components/entity/InPlaceSwitcherDropdown';
import {
  useInPlaceCombobox,
  type InPlaceComboboxAction,
  type InPlaceComboboxItem,
} from '../components/entity/useInPlaceCombobox';
import {
  fetchProjectsForSwitcher,
  fetchWorkspacesForSwitcher,
  type SwitcherProjectRecord,
} from '../components/entity/switcherApi';
import {
  useActiveWorkspace,
  type ActiveProjectWorkspaceMeta,
  type ActiveWorkspaceInfo,
} from './useActiveWorkspace';
import {
  computeEffectiveProjectFeatures,
  normalizeWorkspaceFeatures,
  type ProjectEffectiveFeatures,
  type WorkspaceFeatures,
} from '../features/feature-toggles/featureToggles';
import {
  ListTodo,
  Kanban,
  Table2,
  CalendarDays,
  GanttChart,
} from '../components/icons/KanbanIcons';
import {
  isTopLevelOverlayOpen,
  useBackdropDismiss,
} from '../hooks/useBackdropDismiss';
import { useOutsideClickDismiss } from '../hooks/useOutsideClickDismiss';
import { applyProjectOrder, PROJECTS_REORDERED_EVENT } from './workspaceProjectOrder';
import './Sidebar.css';

export interface WorkspaceNavData {
  id: string;
  name: string;
  slug: string;
  is_current?: boolean | undefined;
  role?: string | null | undefined;
  icon_type?: EntityIconType | null | undefined;
  icon_emoji?: string | null | undefined;
  icon_url?: string | null | undefined;
  features?: Partial<WorkspaceFeatures> | null | undefined;
}

export interface ProjectNavData {
  id?: string | undefined;
  key: string;
  name: string;
  icon_type?: EntityIconType | null | undefined;
  icon_emoji?: string | null | undefined;
  icon_url?: string | null | undefined;
  modules_enabled?: boolean | undefined;
  feature_overrides?: Record<string, boolean> | null | undefined;
  effective_features?: Partial<ProjectEffectiveFeatures> | null | undefined;
  is_project_admin?: boolean | undefined;
  capabilities?: string[] | undefined;
}

export interface SidebarProps {
  isOpen?: boolean | undefined;
  onClose?: (() => void) | undefined;
  onRequestMobileOpen?: (() => void) | undefined;
  isCollapsed?: boolean | undefined;
  onToggleCollapse?: (() => void) | undefined;
  onExpandSidebar?: (() => void) | undefined;
  onCollapseSidebar?: (() => void) | undefined;
  projectKey?: string | undefined;
  projectId?: string | undefined;
  projectName?: string | undefined;
  projectIconType?: EntityIconType | null | undefined;
  projectIconEmoji?: string | null | undefined;
  projectIconUrl?: string | null | undefined;
  activeProjectWorkspace?: ActiveProjectWorkspaceMeta | null | undefined;
  modulesEnabled?: boolean | undefined;
  workspaceFeatures?: Partial<WorkspaceFeatures> | null | undefined;
  effectiveFeatures?: Partial<ProjectEffectiveFeatures> | null | undefined;
  projectIsAdmin?: boolean | undefined;
  projectCapabilities?: readonly string[] | undefined;
  projectsHasMore?: boolean | undefined;
  activePath?: string | undefined;
  triggerButtonRef?: React.RefObject<HTMLButtonElement | null> | undefined;
  canManageWorkspaceSettings?: boolean | undefined;
  user?: {
    is_server_admin?: boolean | undefined;
    is_workspace_admin?: boolean | undefined;
    workspace_role?: string | null | undefined;
    workspace_capabilities?: string[] | null | undefined;
    workspace_permissions?: string[] | null | undefined;
  } | null | undefined;
}

/** Fail-closed gate determining whether principal can manage Workspace Settings. */
export function canUserManageWorkspaceSettings(
  user: SidebarProps['user'],
): boolean {
  if (!user) {
    return false;
  }
  return (
    user.is_workspace_admin === true ||
    user.is_server_admin === true ||
    user.workspace_role === 'WORKSPACE_ADMIN' ||
    user.workspace_role === 'SERVER_ADMIN' ||
    Boolean(user.workspace_capabilities?.includes('ADMIN')) ||
    Boolean(user.workspace_permissions?.includes('workspace:admin'))
  );
}

/** Fail-closed gate mirroring backend `workspace:create`; `is_workspace_admin` alone never grants. */
export function canUserCreateWorkspace(
  user:
    | {
        is_server_admin?: boolean | undefined;
        workspace_capabilities?: string[] | null | undefined;
        workspace_permissions?: string[] | null | undefined;
      }
    | null
    | undefined,
): boolean {
  if (!user) {
    return false;
  }
  return (
    user.workspace_permissions?.includes('workspace:create') === true ||
    user.workspace_capabilities?.includes('CREATE_WORKSPACE') === true ||
    user.is_server_admin === true
  );
}

/** Merge duplicate workspaces strictly by canonical id and slug, preserving `is_current` and non-letters icon metadata. */
export function dedupeWorkspaces(items: readonly WorkspaceNavData[]): WorkspaceNavData[] {
  const result: WorkspaceNavData[] = [];
  const byKey = new Map<string, number>();
  for (const ws of items) {
    const slugKey = ws.slug ? `slug:${ws.slug.toLowerCase()}` : '';
    const idKey = ws.id ? `id:${ws.id}` : '';
    const hit =
      (idKey ? byKey.get(idKey) : undefined) ??
      (slugKey ? byKey.get(slugKey) : undefined);
    if (hit === undefined) {
      result.push(ws);
      const idx = result.length - 1;
      if (idKey) byKey.set(idKey, idx);
      if (slugKey) byKey.set(slugKey, idx);
      continue;
    }
    const prev = result[hit];
    /* v8 ignore next */
    if (!prev) continue;
    const prevRich = prev.icon_type !== undefined && prev.icon_type !== null && prev.icon_type !== 'letters';
    const nextRich = ws.icon_type !== undefined && ws.icon_type !== null && ws.icon_type !== 'letters';
    const base = !prevRich && nextRich ? ws : prev;
    const other = base === prev ? ws : prev;
    result[hit] = {
      ...other,
      ...base,
      is_current: prev.is_current === true || ws.is_current === true,
      role: base.role ?? other.role,
      features: base.features ?? other.features,
    };
    if (idKey) byKey.set(idKey, hit);
    if (slugKey) byKey.set(slugKey, hit);
  }
  return result;
}

export const SIDEBAR_STORAGE_KEY = 'kb.sidebar';

export function sanitizeSidebarState(value: string | null): 'open' | 'collapsed' {
  if (value === 'open' || value === 'collapsed') {
    return value;
  }
  return 'open';
}

const PROJECT_ROUTE_PATTERN = /^\/projects\/([^/?#]+)/;
const WORKSPACE_P_ROUTE_PATTERN = /^\/w\/[^/?#]+\/p\/([^/?#]+)/;
const WORKSPACE_PROJECTS_ROUTE_PATTERN = /^\/w\/[^/?#]+\/projects\/([^/?#]+)/;

/**
 * Extracts the project key from a route path if present.
 * Matches /projects/:projectKey/..., /w/:workspaceSlug/p/:projectKey/...,
 * and /w/:workspaceSlug/projects/:projectKey/...
 */
export function extractProjectKeyFromPath(path: string | undefined | null): string | null {
  if (!path) return null;
  const match =
    PROJECT_ROUTE_PATTERN.exec(path) ??
    WORKSPACE_P_ROUTE_PATTERN.exec(path) ??
    WORKSPACE_PROJECTS_ROUTE_PATTERN.exec(path);
  return match?.[1] ?? null;
}

function normalizeIconType(raw: string | null | undefined): EntityIconType {
  if (raw === 'emoji' || raw === 'image' || raw === 'letters') {
    return raw;
  }
  return 'letters';
}

function mergeProjectNavData(
  prev: readonly ProjectNavData[],
  incoming: ProjectNavData,
): ProjectNavData[] {
  const idx = prev.findIndex((p) => p.key === incoming.key);
  if (idx === -1) {
    return [...prev, incoming];
  }
  const existing = prev[idx];
  /* v8 ignore next */
  if (!existing) return [...prev];
  const next = [...prev];
  next[idx] = {
    ...existing,
    name: incoming.name || existing.name,
    icon_type: incoming.icon_type !== undefined ? incoming.icon_type : existing.icon_type,
    icon_emoji: incoming.icon_emoji !== undefined ? incoming.icon_emoji : existing.icon_emoji,
    icon_url: incoming.icon_url !== undefined ? incoming.icon_url : existing.icon_url,
    modules_enabled: incoming.modules_enabled ?? existing.modules_enabled,
    is_project_admin: incoming.is_project_admin ?? existing.is_project_admin,
    capabilities: incoming.capabilities ?? existing.capabilities,
  };
  return next;
}

interface RawProjectItem {
  id?: string;
  identifier?: string;
  key?: string;
  name?: string;
  icon_type?: EntityIconType | null;
  icon_emoji?: string | null;
  icon_url?: string | null;
  modules_enabled?: boolean;
  feature_overrides?: Record<string, boolean> | null;
  effective_features?: Partial<ProjectEffectiveFeatures> | null;
  is_project_admin?: boolean;
  capabilities?: string[];
}

let fallbackQueryClient: QueryClient | null = null;
function getFallbackQueryClient(): QueryClient {
  fallbackQueryClient ??= new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return fallbackQueryClient;
}

export function Sidebar({
  isOpen = true,
  onClose,
  onRequestMobileOpen,
  isCollapsed: isCollapsedProp,
  onToggleCollapse,
  onExpandSidebar,
  onCollapseSidebar,
  projectKey,
  projectName,
  projectIconType,
  projectIconEmoji,
  projectIconUrl,
  activeProjectWorkspace,
  modulesEnabled = true,
  workspaceFeatures: workspaceFeaturesProp,
  effectiveFeatures: effectiveFeaturesProp,
  projectIsAdmin,
  projectCapabilities,
  projectsHasMore: projectsHasMoreProp,
  activePath: activePathProp,
  triggerButtonRef,
  canManageWorkspaceSettings: canManageWorkspaceSettingsProp,
  user,
}: SidebarProps): JSX.Element {
  let locationPathname = '';
  let locationSearch = '';
  try {
    const loc = useLocation();
    locationPathname = loc.pathname;
    locationSearch = loc.search;
  } catch {
    // Outside Router
  }

  const currentLayout = useMemo(() => {
    try {
      const search = locationSearch || (typeof window !== 'undefined' ? window.location.search : '');
      const params = new URLSearchParams(search);
      return params.get('layout') ?? 'list';
    /* v8 ignore start */
    } catch {
      return 'list';
    }
    /* v8 ignore stop */
  }, [locationSearch]);

  let navigateFn: ((to: string) => void) | null = null;
  try {
    const nav = useNavigate();
    navigateFn = (to: string) => {
      void nav(to);
    };
  } catch {
    // Outside Router
  }

  const currentPath = activePathProp ?? locationPathname;
  const cleanCurrentPath = useMemo(() => currentPath.split(/[?#]/)[0] ?? '', [currentPath]);
  const focusedProjectKey = useMemo(() => extractProjectKeyFromPath(currentPath), [currentPath]);
  const focusedProjectKeyRef = useRef<string | null>(focusedProjectKey);
  useEffect(() => {
    focusedProjectKeyRef.current = focusedProjectKey;
  }, [focusedProjectKey]);

  // Stored desktop collapse state (fallback when unmanaged)
  const [localCollapsed, setLocalCollapsed] = useState<'open' | 'collapsed'>(() => {
    try {
      const stored = localStorage.getItem(SIDEBAR_STORAGE_KEY);
      return sanitizeSidebarState(stored);
    } catch {
      return 'open';
    }
  });

  const isDesktopCollapsed = isCollapsedProp ?? localCollapsed === 'collapsed';

  const [expandedProjects, setExpandedProjects] = useState<Record<string, boolean>>({});
  const [fetchedProjects, setFetchedProjects] = useState<ProjectNavData[]>([]);
  const [localProjectsHasMore, setLocalProjectsHasMore] = useState(false);
  const projectsHasMore = projectsHasMoreProp ?? localProjectsHasMore;
  const [remoteProjects, setRemoteProjects] = useState<ProjectNavData[] | null>(null);
  const [projectLiveQuery, setProjectLiveQuery] = useState<{ q: string; dirty: boolean }>({
    q: '',
    dirty: false,
  });
  const [createProjectOpen, setCreateProjectOpen] = useState(false);
  const [workspaces, setWorkspaces] = useState<WorkspaceNavData[]>([]);
  const [remoteWorkspaces, setRemoteWorkspaces] = useState<WorkspaceNavData[] | null>(null);
  const [workspaceLiveQuery, setWorkspaceLiveQuery] = useState<{ q: string; dirty: boolean }>({
    q: '',
    dirty: false,
  });
  const [transientProjectSwitcherOpen, setTransientProjectSwitcherOpen] = useState(false);
  const [createWorkspaceOpen, setCreateWorkspaceOpen] = useState(false);
  const workspacesRef = useRef<WorkspaceNavData[]>(workspaces);
  useEffect(() => {
    workspacesRef.current = workspaces;
  }, [workspaces]);

  const queryClient = useContext(QueryClientContext);
  const activeQueryClient = queryClient ?? getFallbackQueryClient();
  const projectsQuery = useQuery<SwitcherProjectRecord[]>(
    {
      queryKey: qk.projects(),
      queryFn: async ({ signal }) => {
        const result = await fetchProjectsForSwitcher({ limit: 500, signal });
        setLocalProjectsHasMore(result.hasMore);
        return result.items;
      },
      enabled: Boolean(queryClient),
      staleTime: 60000,
    },
    activeQueryClient,
  );
  const effectiveFetchedProjects = useMemo<ProjectNavData[]>(
    () => (queryClient ? (projectsQuery.data ?? []) : fetchedProjects),
    [queryClient, projectsQuery.data, fetchedProjects],
  );
  const updateFetchedProjects = useCallback(
    (updater: (prev: ProjectNavData[]) => ProjectNavData[], skipIfMissing = false): void => {
      if (queryClient) {
        queryClient.setQueryData<SwitcherProjectRecord[]>(qk.projects(), (prev) => {
          if (skipIfMissing && !Array.isArray(prev)) {
            return prev;
          }
          return updater(Array.isArray(prev) ? prev : []).map((p) => {
            const existingIdentifier = (p as { identifier?: string | undefined }).identifier;
            const resolvedKey =
              typeof p.key === 'string' && p.key.length > 0
                ? p.key
                : (existingIdentifier ?? '');
            return {
              ...p,
              key: resolvedKey,
              identifier: existingIdentifier ?? resolvedKey,
            };
          });
        });
        return;
      }
      setFetchedProjects(updater);
    },
    [queryClient],
  );
  const sidebarRef = useRef<HTMLElement>(null);
  const firstItemRef = useRef<HTMLButtonElement>(null);
  const workspaceSwitcherRef = useRef<HTMLDivElement>(null);
  const workspaceSwitcherBtnRef = useRef<HTMLButtonElement>(null);
  const workspaceInputRef = useRef<HTMLInputElement>(null);
  const workspaceListRef = useRef<HTMLDivElement>(null);
  const projectSwitcherRef = useRef<HTMLDivElement>(null);
  const projectSwitcherBtnRef = useRef<HTMLButtonElement>(null);
  const projectInputRef = useRef<HTMLInputElement>(null);
  const projectListRef = useRef<HTMLDivElement>(null);

  const autoExpandedByHotkeyRef = useRef<'workspace' | 'project' | null>(null);
  const autoOpenedMobileByHotkeyRef = useRef<'workspace' | 'project' | null>(null);
  const suppressNextMobileAutoFocusRef = useRef(false);

  const resolvedProjectKeyForWorkspace =
    focusedProjectKey ?? (projectKey && projectKey.length > 0 ? projectKey : undefined);

  const hookWorkspace = useActiveWorkspace({
    projectKey: resolvedProjectKeyForWorkspace,
    activeProject: resolvedProjectKeyForWorkspace ? activeProjectWorkspace : undefined,
    enabled: Boolean(queryClient),
  });

  useEffect(() => {
    let active = true;
    const refreshWorkspaces = (): void => {
      void fetchWorkspacesForSwitcher().then((data) => {
        if (active && data.length > 0) {
          setWorkspaces(data);
        }
      });
    };
    refreshWorkspaces();
    window.addEventListener('kb:workspace-updated', refreshWorkspaces);
    return () => {
      active = false;
      window.removeEventListener('kb:workspace-updated', refreshWorkspaces);
    };
  }, []);

  const scrimBackdropProps = useBackdropDismiss(
    () => {
      onClose?.();
      triggerButtonRef?.current?.focus();
    },
    {
      enabled: isOpen,
      shouldDismiss: () =>
        !createProjectOpen && !createWorkspaceOpen && !isTopLevelOverlayOpen(),
    },
  );

  const handleSwitchWorkspace = useCallback(async (targetId: string): Promise<void> => {
    try {
      const csrfToken = await ensureSessionCsrfToken();
      const headers: Record<string, string> = {
        Accept: 'application/json',
      };
      if (csrfToken) {
        headers['X-CSRF-Token'] = csrfToken;
      }
      const res = await fetch(`/api/v1/workspaces/${targetId}/switch`, {
        method: 'POST',
        headers,
        credentials: 'same-origin',
      });
      if (res.ok) {
        const data = (await res.json().catch(() => ({}))) as {
          csrf_token?: string;
          workspace_id?: string;
          workspace_slug?: string;
        };
        if (data.csrf_token) {
          setCsrfToken(data.csrf_token);
        }
        queryClient?.clear();

        // Update local workspace current flag immediately
        setWorkspaces((prev) =>
          prev.map((w) => ({
            ...w,
            is_current: w.id === targetId || w.slug === targetId,
          })),
        );

        // Re-fetch workspaces and projects in new workspace
        const updatedWorkspaces = await fetchWorkspacesForSwitcher();
        if (updatedWorkspaces.length > 0) {
          setWorkspaces(updatedWorkspaces);
        }
        const updatedProjectsResult = await fetchProjectsForSwitcher({ limit: 500 });
        updateFetchedProjects(() => updatedProjectsResult.items);
        setLocalProjectsHasMore(updatedProjectsResult.hasMore);

        const switchedWs =
          updatedWorkspaces.find(
            (w) => w.id === (data.workspace_id ?? targetId) || w.slug === targetId,
          ) ??
          updatedWorkspaces.find((w) => w.is_current) ??
          workspacesRef.current.find(
            (w) => w.id === (data.workspace_id ?? targetId) || w.slug === targetId,
          );
        const resolvedWorkspaceId = data.workspace_id ?? switchedWs?.id ?? targetId;
        const resolvedWorkspaceSlug = data.workspace_slug ?? switchedWs?.slug;

        if (typeof window !== 'undefined') {
          window.dispatchEvent(
            new CustomEvent('kb:workspace-switched', {
              detail: {
                workspaceId: resolvedWorkspaceId,
                ...(resolvedWorkspaceSlug ? { workspaceSlug: resolvedWorkspaceSlug } : {}),
              },
            }),
          );
        }

        const firstProj = updatedProjectsResult.items[0];
        const targetRoute =
          firstProj !== undefined
            ? `/projects/${firstProj.key}/issues`
            : '/';
        if (navigateFn) {
          navigateFn(targetRoute);
        /* v8 ignore start */
        } else if (typeof window !== 'undefined') {
          window.location.assign(targetRoute);
        }
        /* v8 ignore stop */
      }
    } catch {
      // Ignore
    }
  }, [queryClient, navigateFn, updateFetchedProjects]);

  const handleWorkspaceCreated = (created: CreatedWorkspace): void => {
    setWorkspaces((prev) =>
      dedupeWorkspaces([
        ...prev,
        {
          id: created.id,
          name: created.name,
          slug: created.slug,
          is_current: false,
          icon_type: created.icon_type,
          icon_emoji: created.icon_emoji,
          icon_url: created.icon_url,
        },
      ]),
    );
    void handleSwitchWorkspace(created.id);
  };

  const deduplicatedWorkspaces = useMemo<WorkspaceNavData[]>(
    () => dedupeWorkspaces(workspaces),
    [workspaces],
  );

  const activeWorkspace = useMemo<ActiveWorkspaceInfo>(() => {
    const localCurrent = deduplicatedWorkspaces.find((w) => w.is_current) ?? deduplicatedWorkspaces[0];
    if (!queryClient) {
      if (localCurrent && localCurrent.name.trim().length > 0) {
        return {
          id: localCurrent.id,
          name: localCurrent.name,
          slug: localCurrent.slug || 'default',
          iconType: normalizeIconType(localCurrent.icon_type),
          iconEmoji: localCurrent.icon_emoji ?? null,
          iconUrl: localCurrent.icon_url ?? null,
          features: normalizeWorkspaceFeatures(localCurrent.features),
        };
      }
    }
    return hookWorkspace;
  }, [queryClient, deduplicatedWorkspaces, hookWorkspace]);

  const wsFeatures = useMemo<WorkspaceFeatures>(
    () => normalizeWorkspaceFeatures(workspaceFeaturesProp ?? activeWorkspace.features),
    [workspaceFeaturesProp, activeWorkspace.features],
  );

  useEffect(() => {
    let active = true;
    const refresh = (): void => {
      if (queryClient) {
        void queryClient.invalidateQueries({ queryKey: qk.projects() });
        return;
      }
      void fetchProjectsForSwitcher({ limit: 500 }).then((result) => {
        if (active) {
          setLocalProjectsHasMore(result.hasMore);
          if (result.items.length > 0) {
            setFetchedProjects(result.items);
          }
        }
      });
    };
    if (!queryClient) {
      refresh();
    }

    const handleProjectCreated = (e: Event): void => {
      const customEvent = e as CustomEvent<RawProjectItem | null | undefined>;
      const detail = customEvent.detail;
      if (detail && typeof detail.name === 'string') {
        const key = detail.identifier ?? detail.key;
        const projName = detail.name;
        if (typeof key === 'string' && key.length > 0) {
          updateFetchedProjects((prev) =>
            mergeProjectNavData(prev, {
              key,
              name: projName,
              icon_type: detail.icon_type,
              icon_emoji: detail.icon_emoji,
              icon_url: detail.icon_url,
              modules_enabled: detail.modules_enabled ?? true,
              is_project_admin:
                typeof detail.is_project_admin === 'boolean'
                  ? detail.is_project_admin
                  : undefined,
              capabilities: Array.isArray(detail.capabilities)
                ? detail.capabilities
                : undefined,
            }),
          );
        }
      }
      refresh();
    };
    const handleProjectUpdated = (): void => {
      refresh();
    };
    const handleProjectsReordered = (e: Event): void => {
      const detail = (
        e as CustomEvent<{ project_keys?: unknown } | null | undefined>
      ).detail;
      const rawKeys = detail?.project_keys;
      if (!Array.isArray(rawKeys)) {
        return;
      }
      const keys = rawKeys.filter((k): k is string => typeof k === 'string');
      if (keys.length === 0) {
        return;
      }
      updateFetchedProjects((prev) => applyProjectOrder(prev, keys), true);
      const topKey = keys[0];
      if (topKey && !focusedProjectKeyRef.current) {
        setExpandedProjects((prev) => ({
          ...prev,
          [topKey]: true,
        }));
      }
    };
    const handleOpenCreateProject = (): void => {
      setCreateProjectOpen(true);
    };

    window.addEventListener('kb:project-created', handleProjectCreated);
    window.addEventListener('kb:project-updated', handleProjectUpdated);
    window.addEventListener(PROJECTS_REORDERED_EVENT, handleProjectsReordered);
    window.addEventListener('kb:open-create-project', handleOpenCreateProject);
    return () => {
      active = false;
      window.removeEventListener('kb:project-created', handleProjectCreated);
      window.removeEventListener('kb:project-updated', handleProjectUpdated);
      window.removeEventListener(PROJECTS_REORDERED_EVENT, handleProjectsReordered);
      window.removeEventListener('kb:open-create-project', handleOpenCreateProject);
    };
  }, [queryClient, updateFetchedProjects]);

  const projectList = useMemo<ProjectNavData[]>(() => {
    const primary: ProjectNavData | null =
      projectKey && projectKey.length > 0
        ? {
            key: projectKey,
            name: projectName ?? projectKey,
            icon_type: projectIconType,
            icon_emoji: projectIconEmoji,
            icon_url: projectIconUrl,
            modules_enabled: modulesEnabled,
            is_project_admin: projectIsAdmin,
            capabilities: projectCapabilities ? [...projectCapabilities] : undefined,
          }
        : null;

    if (effectiveFetchedProjects.length === 0) {
      return primary ? [primary] : [];
    }
    if (primary) {
      const idx = effectiveFetchedProjects.findIndex((p) => p.key === primary.key);
      if (idx >= 0) {
        const existing = effectiveFetchedProjects[idx];
        if (existing) {
          const copy = [...effectiveFetchedProjects];
          copy[idx] = {
            ...existing,
            key: existing.key,
            modules_enabled: modulesEnabled,
            name: projectName ?? existing.name,
            icon_type: projectIconType ?? existing.icon_type,
            icon_emoji: projectIconEmoji !== undefined ? projectIconEmoji : existing.icon_emoji,
            icon_url: projectIconUrl !== undefined ? projectIconUrl : existing.icon_url,
            is_project_admin: projectIsAdmin ?? existing.is_project_admin,
            capabilities:
              projectCapabilities !== undefined ? [...projectCapabilities] : existing.capabilities,
          };
          return copy;
        }
      }
      return [primary, ...effectiveFetchedProjects];
    }
    return effectiveFetchedProjects;
  }, [
    effectiveFetchedProjects,
    projectKey,
    projectName,
    projectIconType,
    projectIconEmoji,
    projectIconUrl,
    modulesEnabled,
    projectIsAdmin,
    projectCapabilities,
  ]);

  const effectiveActiveProjectKey =
    focusedProjectKey ?? (projectKey && projectKey.length > 0 ? projectKey : null);

  const activeProject = useMemo<ProjectNavData | null>(() => {
    if (!effectiveActiveProjectKey) {
      return null;
    }
    const found = projectList.find((p) => p.key === effectiveActiveProjectKey);
    if (found) {
      return found;
    }
    return {
      key: effectiveActiveProjectKey,
      name: projectName ?? effectiveActiveProjectKey,
      icon_type: projectIconType,
      icon_emoji: projectIconEmoji,
      icon_url: projectIconUrl,
      modules_enabled: modulesEnabled,
    };
  }, [
    effectiveActiveProjectKey,
    projectList,
    projectName,
    projectIconType,
    projectIconEmoji,
    projectIconUrl,
    modulesEnabled,
  ]);

  // Focus project helper (auto-collapses non-focused projects in projectList)
  const focusProject = useCallback(
    (targetKey: string) => {
      setExpandedProjects(() => {
        const next: Record<string, boolean> = {};
        for (const proj of projectList) {
          next[proj.key] = proj.key === targetKey;
        }
        next[targetKey] = true;
        return next;
      });
    },
    [projectList, setExpandedProjects],
  );

  const prevFocusedKeyRef = useRef<string | null>(null);

  // Sync focused project when focusedProjectKey changes via route navigation
  useEffect(() => {
    if (focusedProjectKey && focusedProjectKey !== prevFocusedKeyRef.current) {
      focusProject(focusedProjectKey);
    }
    prevFocusedKeyRef.current = focusedProjectKey;
  }, [focusedProjectKey, focusProject]);

  const isViewer = user?.workspace_role === 'VIEWER' || user?.workspace_role === 'WORKSPACE_GUEST';
  const canManageWorkspaceSettings =
    canManageWorkspaceSettingsProp ?? canUserManageWorkspaceSettings(user);
  const canCreateProject = user ? ((user.is_workspace_admin ?? false) || (user.is_server_admin ?? false)) : true;
  const canCreateWorkspace = canUserCreateWorkspace(user);
  const canViewDrafts = !isViewer && user?.workspace_role !== 'WORKSPACE_GUEST';

  // Toggle desktop collapsed state
  const handleToggleCollapse = useCallback(() => {
    if (onToggleCollapse) {
      onToggleCollapse();
    } else {
      setLocalCollapsed((prev) => {
        const next = prev === 'open' ? 'collapsed' : 'open';
        try {
          localStorage.setItem(SIDEBAR_STORAGE_KEY, next);
          if (typeof window !== 'undefined') {
            window.dispatchEvent(
              new CustomEvent('kb:sidebar-changed', {
                detail: { collapsed: next },
              }),
            );
          }
        } catch {
          // Ignore storage errors
        }
        return next;
      });
    }
  }, [onToggleCollapse]);

  // Mobile overlay focus trap and Escape handler
  useEffect(() => {
    if (!isOpen) return;
    if (suppressNextMobileAutoFocusRef.current) {
      suppressNextMobileAutoFocusRef.current = false;
      return;
    }

    // Focus first focusable item on mobile open
    const timer = setTimeout(() => {
      firstItemRef.current?.focus();
    }, 0);

    return () => {
      clearTimeout(timer);
    };
  }, [isOpen]);

  const [isMobileViewport, setIsMobileViewport] = useState<boolean>(() => {
    if (typeof window === 'undefined') return false;
    const mqlMatches =
      typeof window.matchMedia === 'function'
        ? window.matchMedia('(max-width: 1279px)').matches
        : false;
    return mqlMatches || window.innerWidth < 1280;
  });

  useEffect(() => {
    if (typeof window === 'undefined') return;
    const mql =
      typeof window.matchMedia === 'function'
        ? window.matchMedia('(max-width: 1279px)')
        : null;
    const handler = (e: MediaQueryListEvent): void => {
      setIsMobileViewport(e.matches || window.innerWidth < 1280);
    };
    const resizeHandler = (): void => {
      setIsMobileViewport(Boolean(mql?.matches) || window.innerWidth < 1280);
    };
    mql?.addEventListener('change', handler);
    window.addEventListener('resize', resizeHandler);
    return () => {
      mql?.removeEventListener('change', handler);
      window.removeEventListener('resize', resizeHandler);
    };
  }, []);

  const handleMobileKeyDown = (e: KeyboardEvent<HTMLElement>): void => {
    if (e.key === 'Escape') {
      e.preventDefault();
      onClose?.();
      triggerButtonRef?.current?.focus();
      return;
    }

    if (e.key === 'Tab' && sidebarRef.current) {
      const focusables = sidebarRef.current.querySelectorAll<HTMLElement>(
        'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])',
      );
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (first && last) {
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    }
  };

  const handleSelectProjectFromSwitcher = useCallback(
    (targetKey: string): void => {
      setTransientProjectSwitcherOpen(false);
      focusProject(targetKey);
      if (isOpen && onClose) {
        onClose();
      }
      const targetProj = projectList.find((p) => p.key === targetKey);
      const targetEffective = computeEffectiveProjectFeatures({
        workspaceFeatures: wsFeatures,
        featureOverrides: targetProj?.feature_overrides,
        effectiveFeatures:
          targetKey === projectKey && effectiveFeaturesProp
            ? effectiveFeaturesProp
            : targetProj?.effective_features,
        modulesEnabled: targetProj?.modules_enabled,
      });
      const targetRoute = targetEffective.board
        ? `/projects/${targetKey}/issues?layout=board`
        : `/projects/${targetKey}/issues`;
      if (navigateFn) {
        navigateFn(targetRoute);
      /* v8 ignore start */
      } else if (typeof window !== 'undefined') {
        window.location.assign(targetRoute);
      }
      /* v8 ignore stop */
    },
    [
      focusProject,
      isOpen,
      onClose,
      projectList,
      wsFeatures,
      projectKey,
      effectiveFeaturesProp,
      navigateFn,
    ],
  );

  const effectiveWorkspacesForCombobox = useMemo<readonly WorkspaceNavData[]>(() => {
    if (
      deduplicatedWorkspaces.length >= 200 &&
      workspaceLiveQuery.dirty &&
      workspaceLiveQuery.q.length > 0 &&
      remoteWorkspaces !== null
    ) {
      return dedupeWorkspaces(remoteWorkspaces);
    }
    return deduplicatedWorkspaces;
  }, [deduplicatedWorkspaces, workspaceLiveQuery, remoteWorkspaces]);

  const workspaceComboboxItems = useMemo<readonly InPlaceComboboxItem[]>(
    () =>
      effectiveWorkspacesForCombobox.map((ws) => ({
        id: ws.id || ws.slug || ws.name,
        name: ws.name,
        secondaryKey: ws.slug || ws.id,
        avatarIdentifier: undefined,
        isCurrent: Boolean(ws.is_current),
        iconType: ws.icon_type ?? 'letters',
        iconEmoji: ws.icon_emoji,
        iconUrl: ws.icon_url,
      })),
    [effectiveWorkspacesForCombobox],
  );

  const workspaceFooterActions = useMemo<readonly InPlaceComboboxAction[]>(() => {
    const actions: InPlaceComboboxAction[] = [];
    if (canManageWorkspaceSettings) {
      actions.push({
        id: 'workspace-settings',
        label: 'Workspace Settings',
        icon: '⚙️',
        testId: 'sidebar-workspace-settings-option',
        onSelect: () => {
          if (isOpen && onClose) {
            onClose();
          }
          if (navigateFn) {
            navigateFn('/settings/workspace');
          /* v8 ignore start */
          } else if (typeof window !== 'undefined') {
            window.location.assign('/settings/workspace');
          }
          /* v8 ignore stop */
        },
      });
    }
    if (canCreateWorkspace) {
      actions.push({
        id: 'create-workspace',
        label: 'Create New Workspace',
        icon: '+',
        testId: 'sidebar-workspace-create-option',
        kind: 'create',
        onSelect: () => {
          setCreateWorkspaceOpen(true);
        },
      });
    }
    return actions;
  }, [canManageWorkspaceSettings, canCreateWorkspace, isOpen, onClose, navigateFn]);

  const handleWorkspaceQueryChange = useCallback((q: string, dirty: boolean): void => {
    setWorkspaceLiveQuery({ q, dirty });
  }, []);

  const restoreCollapsedIfNeeded = useCallback(
    (kind: 'workspace' | 'project', reason: string): void => {
      if (reason === 'escape') {
        if (autoExpandedByHotkeyRef.current === kind) {
          autoExpandedByHotkeyRef.current = null;
          if (onCollapseSidebar) {
            onCollapseSidebar();
          } else {
            setLocalCollapsed('collapsed');
            try {
              localStorage.setItem(SIDEBAR_STORAGE_KEY, 'collapsed');
            } catch {
              // Ignore storage errors
            }
          }
        }
        if (autoOpenedMobileByHotkeyRef.current === kind) {
          autoOpenedMobileByHotkeyRef.current = null;
          onClose?.();
        }
      } else {
        if (autoExpandedByHotkeyRef.current === kind) {
          autoExpandedByHotkeyRef.current = null;
        }
        if (autoOpenedMobileByHotkeyRef.current === kind) {
          autoOpenedMobileByHotkeyRef.current = null;
        }
      }
    },
    [onCollapseSidebar, onClose],
  );

  const workspaceCombobox = useInPlaceCombobox({
    items: workspaceComboboxItems,
    footerActions: workspaceFooterActions,
    anchorRef: workspaceSwitcherRef,
    listRef: workspaceListRef,
    inputRef: workspaceInputRef,
    onSelectItem: (item) => {
      if (isOpen && onClose) {
        onClose();
      }
      void handleSwitchWorkspace(item.id);
    },
    onQueryChange: handleWorkspaceQueryChange,
    onCloseComplete: (reason) => {
      setRemoteWorkspaces(null);
      setWorkspaceLiveQuery({ q: '', dirty: false });
      restoreCollapsedIfNeeded('workspace', reason);
    },
  });

  const effectiveProjectsForCombobox = useMemo<readonly ProjectNavData[]>(() => {
    if (
      projectsHasMore &&
      projectLiveQuery.dirty &&
      projectLiveQuery.q.length > 0 &&
      remoteProjects !== null
    ) {
      return remoteProjects;
    }
    return projectList;
  }, [projectsHasMore, projectLiveQuery, remoteProjects, projectList]);

  const projectComboboxItems = useMemo<readonly InPlaceComboboxItem[]>(
    () =>
      effectiveProjectsForCombobox.map((proj) => ({
        id: proj.key,
        name: proj.name,
        secondaryKey: proj.key,
        avatarIdentifier: proj.key,
        isCurrent: activeProject?.key === proj.key,
        iconType: proj.icon_type ?? 'letters',
        iconEmoji: proj.icon_emoji,
        iconUrl: proj.icon_url,
      })),
    [effectiveProjectsForCombobox, activeProject?.key],
  );

  const projectFooterActions = useMemo<readonly InPlaceComboboxAction[]>(() => {
    if (!canCreateProject) {
      return [];
    }
    return [
      {
        id: 'create-project',
        label: 'Create Project',
        icon: '+',
        testId: 'sidebar-project-dropdown-create-btn',
        kind: 'create',
        onSelect: () => {
          setCreateProjectOpen(true);
        },
      },
    ];
  }, [canCreateProject]);

  const handleProjectQueryChange = useCallback((q: string, dirty: boolean): void => {
    setProjectLiveQuery({ q, dirty });
  }, []);

  const projectCombobox = useInPlaceCombobox({
    items: projectComboboxItems,
    footerActions: projectFooterActions,
    anchorRef: projectSwitcherRef,
    listRef: projectListRef,
    inputRef: projectInputRef,
    onSelectItem: (item) => {
      handleSelectProjectFromSwitcher(item.secondaryKey);
    },
    onQueryChange: handleProjectQueryChange,
    onCloseComplete: (reason) => {
      setRemoteProjects(null);
      setProjectLiveQuery({ q: '', dirty: false });
      setTransientProjectSwitcherOpen(false);
      restoreCollapsedIfNeeded('project', reason);
    },
  });

  useEffect(() => {
    if (
      !workspaceCombobox.isOpen ||
      deduplicatedWorkspaces.length < 200 ||
      !workspaceLiveQuery.dirty ||
      workspaceLiveQuery.q.length === 0
    ) {
      return;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => {
      void fetchWorkspacesForSwitcher({
        q: workspaceLiveQuery.q,
        limit: 200,
        signal: controller.signal,
      })
        .then((items) => {
          if (!controller.signal.aborted) {
            setRemoteWorkspaces(dedupeWorkspaces(items));
          }
        })
        .catch(() => {
          // Ignore aborted / offline requests
        });
    }, 120);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [
    workspaceCombobox.isOpen,
    deduplicatedWorkspaces.length,
    workspaceLiveQuery,
  ]);

  useEffect(() => {
    if (
      !projectCombobox.isOpen ||
      !projectsHasMore ||
      !projectLiveQuery.dirty ||
      projectLiveQuery.q.length === 0
    ) {
      return;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => {
      void fetchProjectsForSwitcher({
        q: projectLiveQuery.q,
        limit: 500,
        signal: controller.signal,
      })
        .then((result) => {
          if (!controller.signal.aborted) {
            setRemoteProjects(result.items);
          }
        })
        .catch(() => {
          // Ignore aborted / offline requests
        });
    }, 120);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [projectCombobox.isOpen, projectsHasMore, projectLiveQuery]);

  useOutsideClickDismiss({
    isOpen: workspaceCombobox.isOpen,
    refs: [workspaceSwitcherRef],
    onDismiss: () => {
      workspaceCombobox.close('outside', false);
    },
    shouldIgnoreTarget: () => isTopLevelOverlayOpen(),
  });

  useOutsideClickDismiss({
    isOpen: projectCombobox.isOpen,
    refs: [projectSwitcherRef],
    onDismiss: () => {
      projectCombobox.close('outside', false);
    },
    shouldIgnoreTarget: () => isTopLevelOverlayOpen(),
  });

  useEffect(() => {
    if (!workspaceCombobox.isOpen && !projectCombobox.isOpen) return;
    const handleGlobalEscape = (e: globalThis.KeyboardEvent): void => {
      if (e.key === 'Escape') {
        if (workspaceCombobox.isOpen) {
          workspaceCombobox.close('escape', true);
        }
        if (projectCombobox.isOpen) {
          projectCombobox.close('escape', true);
        }
      }
    };
    window.addEventListener('keydown', handleGlobalEscape);
    return () => {
      window.removeEventListener('keydown', handleGlobalEscape);
    };
  }, [workspaceCombobox, projectCombobox]);

  useEffect(() => {
    const expandSidebarForHotkey = (kind: 'workspace' | 'project'): void => {
      if (isMobileViewport && !isOpen) {
        suppressNextMobileAutoFocusRef.current = true;
        autoOpenedMobileByHotkeyRef.current = kind;
        onRequestMobileOpen?.();
      } else if (!isMobileViewport && isDesktopCollapsed) {
        autoExpandedByHotkeyRef.current = kind;
        if (onExpandSidebar) {
          onExpandSidebar();
        } else {
          handleToggleCollapse();
        }
      }
    };

    const handleOpenWorkspaceHotkey = (): void => {
      const prevFocus =
        document.activeElement instanceof HTMLElement ? document.activeElement : null;
      if (projectCombobox.isOpen) {
        projectCombobox.close('toggle', false);
      }
      expandSidebarForHotkey('workspace');
      workspaceCombobox.open(
        activeWorkspace.name,
        prevFocus ?? workspaceSwitcherBtnRef.current,
      );
    };

    const handleOpenProjectHotkey = (): void => {
      const hasVisibleTopbarSwitcher =
        typeof window !== 'undefined' &&
        window.innerWidth > 767 &&
        document.querySelector('[data-testid="topbar-project-switcher-btn"]') !== null;
      if (hasVisibleTopbarSwitcher) {
        return;
      }
      const prevFocus =
        document.activeElement instanceof HTMLElement ? document.activeElement : null;
      if (workspaceCombobox.isOpen) {
        workspaceCombobox.close('toggle', false);
      }
      if (!activeProject) {
        setTransientProjectSwitcherOpen(true);
      }
      expandSidebarForHotkey('project');
      projectCombobox.open(
        activeProject ? activeProject.name : '',
        prevFocus ?? projectSwitcherBtnRef.current,
      );
    };

    window.addEventListener('kb:open-workspace-switcher', handleOpenWorkspaceHotkey);
    window.addEventListener('kb:open-project-switcher', handleOpenProjectHotkey);
    return () => {
      window.removeEventListener('kb:open-workspace-switcher', handleOpenWorkspaceHotkey);
      window.removeEventListener('kb:open-project-switcher', handleOpenProjectHotkey);
    };
  }, [
    workspaceCombobox,
    projectCombobox,
    isMobileViewport,
    isOpen,
    isDesktopCollapsed,
    onRequestMobileOpen,
    onExpandSidebar,
    handleToggleCollapse,
    activeWorkspace.name,
    activeProject,
  ]);

  useEffect(() => {
    if (isDesktopCollapsed || (isMobileViewport && !isOpen)) {
      return;
    }
    const focusVisibleInput = (): void => {
      const targetInput = workspaceCombobox.isOpen
        ? workspaceInputRef.current
        : projectCombobox.isOpen
          ? projectInputRef.current
          : null;
      if (targetInput && document.activeElement !== targetInput) {
        targetInput.focus();
        if (document.activeElement === targetInput) {
          targetInput.select();
          targetInput.scrollLeft = 0;
        }
      }
    };
    focusVisibleInput();
    const timerFast = setTimeout(focusVisibleInput, 20);
    const timerAfterTransition = setTimeout(focusVisibleInput, 180);
    const sidebarEl = sidebarRef.current;
    const handleTransitionEnd = (e: TransitionEvent): void => {
      if (e.target === sidebarEl && e.propertyName === 'width') {
        focusVisibleInput();
      }
    };
    sidebarEl?.addEventListener('transitionend', handleTransitionEnd);
    return () => {
      clearTimeout(timerFast);
      clearTimeout(timerAfterTransition);
      sidebarEl?.removeEventListener('transitionend', handleTransitionEnd);
    };
  }, [
    isDesktopCollapsed,
    isMobileViewport,
    isOpen,
    workspaceCombobox.isOpen,
    projectCombobox.isOpen,
  ]);

  const workspaceSection = (
    <div className="kb-sidebar-section" key="workspace-section">
      <div className="kb-sidebar-heading">Workspace</div>
      <nav aria-label="Workspace navigation">
        <ul className="kb-sidebar-nav-list">
          <li>
            <NavLink
              to="/"
              className="kb-sidebar-nav-item"
              aria-current={cleanCurrentPath === '/' ? 'page' : undefined}
            >
              <span className="kb-sidebar-icon" aria-hidden="true">
                🏠
              </span>
              <span>Home</span>
            </NavLink>
          </li>
          {canViewDrafts && wsFeatures.drafts && (
            <li>
              <NavLink
                to="/drafts"
                className="kb-sidebar-nav-item"
                aria-current={cleanCurrentPath === '/drafts' ? 'page' : undefined}
              >
                <span className="kb-sidebar-icon" aria-hidden="true">
                  📝
                </span>
                <span>Drafts</span>
              </NavLink>
            </li>
          )}
          <li>
            <NavLink
              to="/your-work"
              className="kb-sidebar-nav-item"
              aria-current={cleanCurrentPath === '/your-work' ? 'page' : undefined}
            >
              <span className="kb-sidebar-icon" aria-hidden="true">
                👤
              </span>
              <span>Your work</span>
            </NavLink>
          </li>
          {wsFeatures.workspace_stickies && (
            <li>
              <NavLink
                to="/stickies"
                className="kb-sidebar-nav-item"
                aria-current={cleanCurrentPath === '/stickies' ? 'page' : undefined}
              >
                <span className="kb-sidebar-icon" aria-hidden="true">
                  🟨
                </span>
                <span>Stickies</span>
              </NavLink>
            </li>
          )}
          {wsFeatures.workspace_wiki && (
            <li>
              <NavLink
                to="/wiki"
                className="kb-sidebar-nav-item"
                data-testid="sidebar-workspace-wiki"
                aria-current={
                  cleanCurrentPath === '/wiki' || cleanCurrentPath.startsWith('/wiki/')
                    ? 'page'
                    : undefined
                }
              >
                <span className="kb-sidebar-icon" aria-hidden="true">
                  📚
                </span>
                <span>Wiki</span>
              </NavLink>
            </li>
          )}
        </ul>
      </nav>
    </div>
  );

  const projectsSection = (
    <div className="kb-sidebar-section" key="projects-section">
      <div className="kb-sidebar-heading-row">
        <div className="kb-sidebar-heading">
          Projects
        </div>
        {canCreateProject && (
          <button
            type="button"
            className="kb-sidebar-add-project-btn"
            aria-label="Create project"
            title="Create project"
            onClick={() => {
              setCreateProjectOpen(true);
            }}
          >
            + Project
          </button>
        )}
      </div>
      <nav aria-label="Projects navigation">
        {projectList.length === 0 ? (
          <div className="kb-sidebar-no-projects" data-testid="sidebar-no-projects">
            No accessible projects
          </div>
        ) : (
          projectList.map((proj) => {
            const projEffective = computeEffectiveProjectFeatures({
              workspaceFeatures: wsFeatures,
              featureOverrides: proj.feature_overrides,
              effectiveFeatures:
                proj.key === projectKey && effectiveFeaturesProp
                  ? effectiveFeaturesProp
                  : proj.effective_features,
              modulesEnabled: proj.modules_enabled ?? modulesEnabled,
            });
            const projModulesEnabled = projEffective.modules;
            const isProjExpanded =
              expandedProjects[proj.key] ??
              (focusedProjectKey ? proj.key === focusedProjectKey : true);
            return (
              <div key={proj.key}>
                <button
                  type="button"
                  className="kb-project-expand-row"
                  aria-label={`Project: ${proj.name}`}
                  aria-expanded={isProjExpanded}
                  onClick={() => {
                    setExpandedProjects((prev) => ({
                      ...prev,
                      [proj.key]: !isProjExpanded,
                    }));
                  }}
                >
                  <span className="kb-project-expand-label">
                    <EntityAvatar
                      name={proj.name}
                      identifier={proj.key}
                      iconType={proj.icon_type ?? 'letters'}
                      iconEmoji={proj.icon_emoji}
                      iconUrl={proj.icon_url}
                      size="xs"
                      testId={`sidebar-project-tree-avatar-${proj.key}`}
                    />
                    <span className="kb-project-expand-name">{proj.name}</span>
                  </span>
                  <span aria-hidden="true">{isProjExpanded ? '▾' : '▸'}</span>
                </button>

                {isProjExpanded && (
                  <ul
                    className="kb-project-subitems"
                    data-testid={`sidebar-project-tree-${proj.key}`}
                    onClick={() => {
                      focusProject(proj.key);
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        focusProject(proj.key);
                      }
                    }}
                  >
                    <li>
                      <NavLink
                        to={`/projects/${proj.key}/issues`}
                        className="kb-sidebar-nav-item"
                        aria-current={
                          currentPath.startsWith(`/projects/${proj.key}/issues`)
                            ? 'page'
                            : undefined
                        }
                      >
                        <span className="kb-sidebar-icon" aria-hidden="true">
                          📋
                        </span>
                        <span>Work Items</span>
                      </NavLink>

                      {/* Project Layout Views (KANBA-174, KAN-602 pruned by effective features) */}
                      <ul className="kb-project-views-list" aria-label="Project views">
                        <li>
                          <NavLink
                            to={`/projects/${proj.key}/issues?layout=list`}
                            className={`kb-sidebar-nav-item kb-sidebar-subnav-item ${
                              currentPath.startsWith(`/projects/${proj.key}/issues`) &&
                              currentLayout === 'list'
                                ? 'kb-subnav-active'
                                : ''
                            }`}
                            aria-label="Issues view"
                          >
                            <span className="kb-sidebar-icon" aria-hidden="true">
                              <ListTodo size={14} />
                            </span>
                            <span>📋 Issues</span>
                          </NavLink>
                        </li>
                        {projEffective.board && (
                          <li>
                            <NavLink
                              to={`/projects/${proj.key}/issues?layout=board`}
                              className={`kb-sidebar-nav-item kb-sidebar-subnav-item ${
                                (currentPath.startsWith(`/projects/${proj.key}/issues`) &&
                                  currentLayout === 'board') ||
                                cleanCurrentPath === `/projects/${proj.key}/board`
                                  ? 'kb-subnav-active'
                                  : ''
                              }`}
                              aria-label="Board view"
                            >
                              <span className="kb-sidebar-icon" aria-hidden="true">
                                <Kanban size={14} />
                              </span>
                              <span>📊 Board</span>
                            </NavLink>
                          </li>
                        )}
                        {projEffective.table && (
                          <li>
                            <NavLink
                              to={`/projects/${proj.key}/issues?layout=table`}
                              className={`kb-sidebar-nav-item kb-sidebar-subnav-item ${
                                (currentPath.startsWith(`/projects/${proj.key}/issues`) &&
                                  currentLayout === 'table') ||
                                cleanCurrentPath === `/projects/${proj.key}/table`
                                  ? 'kb-subnav-active'
                                  : ''
                              }`}
                              aria-label="Table view"
                            >
                              <span className="kb-sidebar-icon" aria-hidden="true">
                                <Table2 size={14} />
                              </span>
                              <span>📑 Table</span>
                            </NavLink>
                          </li>
                        )}
                        {projEffective.calendar && (
                          <li>
                            <NavLink
                              to={`/projects/${proj.key}/issues?layout=calendar`}
                              className={`kb-sidebar-nav-item kb-sidebar-subnav-item ${
                                (currentPath.startsWith(`/projects/${proj.key}/issues`) &&
                                  currentLayout === 'calendar') ||
                                cleanCurrentPath === `/projects/${proj.key}/calendar`
                                  ? 'kb-subnav-active'
                                  : ''
                              }`}
                              aria-label="Calendar view"
                            >
                              <span className="kb-sidebar-icon" aria-hidden="true">
                                <CalendarDays size={14} />
                              </span>
                              <span>📅 Calendar</span>
                            </NavLink>
                          </li>
                        )}
                        {projEffective.timeline && (
                          <li>
                            <NavLink
                              to={`/projects/${proj.key}/issues?layout=timeline`}
                              className={`kb-sidebar-nav-item kb-sidebar-subnav-item ${
                                (currentPath.startsWith(`/projects/${proj.key}/issues`) &&
                                  currentLayout === 'timeline') ||
                                cleanCurrentPath === `/projects/${proj.key}/timeline`
                                  ? 'kb-subnav-active'
                                  : ''
                              }`}
                              aria-label="Timeline view"
                            >
                              <span className="kb-sidebar-icon" aria-hidden="true">
                                <GanttChart size={14} />
                              </span>
                              <span>📈 Timeline</span>
                            </NavLink>
                          </li>
                        )}
                      </ul>
                    </li>
                    {projEffective.cycles && (
                      <li>
                        <NavLink
                          to={`/projects/${proj.key}/cycles`}
                          className="kb-sidebar-nav-item"
                          aria-current={
                            currentPath.startsWith(`/projects/${proj.key}/cycles`)
                              ? 'page'
                              : undefined
                          }
                        >
                          <span className="kb-sidebar-icon" aria-hidden="true">
                            🔄
                          </span>
                          <span>Cycles</span>
                        </NavLink>
                      </li>
                    )}

                    {/* Modules: ABSENT from DOM when projModulesEnabled === false */}
                    {projModulesEnabled && (
                      <li>
                        <NavLink
                          to={`/projects/${proj.key}/modules`}
                          className="kb-sidebar-nav-item"
                          aria-current={
                            currentPath.startsWith(`/projects/${proj.key}/modules`)
                              ? 'page'
                              : undefined
                          }
                        >
                          <span className="kb-sidebar-icon" aria-hidden="true">
                            🧩
                          </span>
                          <span>Modules</span>
                        </NavLink>
                      </li>
                    )}

                    {projEffective.project_docs && (
                      <li>
                        <NavLink
                          to={`/projects/${proj.key}/docs`}
                          className="kb-sidebar-nav-item"
                          data-testid={`sidebar-project-docs-${proj.key}`}
                          title={`Project Docs: ${proj.name}`}
                          aria-current={
                            currentPath.startsWith(`/projects/${proj.key}/docs`)
                              ? 'page'
                              : undefined
                          }
                        >
                          <span className="kb-sidebar-icon" aria-hidden="true">
                            📄
                          </span>
                          <span>Docs</span>
                        </NavLink>
                      </li>
                    )}

                    {projEffective.analytics && (
                      <li>
                        <NavLink
                          to={`/projects/${proj.key}/analytics`}
                          className="kb-sidebar-nav-item"
                          data-testid={`sidebar-analytics-${proj.key}`}
                          aria-current={
                            currentPath.startsWith(`/projects/${proj.key}/analytics`)
                              ? 'page'
                              : undefined
                          }
                        >
                          <span className="kb-sidebar-icon" aria-hidden="true">
                            📊
                          </span>
                          <span>Analytics</span>
                        </NavLink>
                      </li>
                    )}
                    {(proj.is_project_admin === true ||
                      proj.capabilities?.includes('ADMIN') === true ||
                      proj.capabilities?.includes('PROJECT_ADMIN') === true ||
                      (proj.is_project_admin !== false &&
                        (user?.is_server_admin === true ||
                          user?.is_workspace_admin === true ||
                          user?.workspace_capabilities?.includes('ADMIN') === true)) ||
                      (!user &&
                        proj.capabilities === undefined &&
                        proj.is_project_admin === undefined)) && (() => {
                      const isProjectSettingsActive =
                        cleanCurrentPath === `/projects/${proj.key}/settings` ||
                        cleanCurrentPath.startsWith(`/projects/${proj.key}/settings/`) ||
                        (focusedProjectKey === proj.key &&
                          /^\/w\/[^/]+\/p\/[^/]+\/settings(?:\/|$)/.test(cleanCurrentPath));
                      return (
                        <li>
                          <Link
                            to={`/projects/${proj.key}/settings`}
                            className={`kb-sidebar-nav-item${isProjectSettingsActive ? ' active' : ''}`}
                            data-testid={`sidebar-project-settings-${proj.key}`}
                            aria-current={isProjectSettingsActive ? 'page' : undefined}
                          >
                            <span className="kb-sidebar-icon" aria-hidden="true">
                              ⚙️
                            </span>
                            <span>Project Settings</span>
                          </Link>
                        </li>
                      );
                    })()}
                  </ul>
                )}
              </div>
            );
          })
        )}
      </nav>
    </div>
  );

  return (
    <>
      {/* Mobile Backdrop Scrim */}
      <div
        className={`kb-sidebar-scrim ${isOpen ? 'kb-sidebar-scrim-active' : ''}`}
        {...scrimBackdropProps}
      />

      <aside
        ref={sidebarRef}
        role={isOpen && isMobileViewport ? 'dialog' : undefined}
        aria-modal={isOpen && isMobileViewport ? 'true' : undefined}
        aria-label="Sidebar navigation"
        className={`kb-sidebar ${isDesktopCollapsed ? 'kb-sidebar-collapsed kb-sidebar--collapsed' : ''} ${
          isOpen ? 'kb-sidebar-overlay' : ''
        }`}
        onKeyDown={handleMobileKeyDown}
        onClickCapture={(e) => {
          const target = e.target as HTMLElement | null;
          if (target?.closest('a') && isOpen && onClose) {
            onClose();
          }
        }}
      >
        {/* Row 1: Pinned 52px Workspace Heading (flush with Topbar at y=52px) */}
        <div
          className="kb-sidebar-workspace-bar"
          data-testid="sidebar-workspace-bar"
          ref={workspaceSwitcherRef}
        >
          <button
            ref={firstItemRef}
            type="button"
            className="kb-sidebar-collapse-btn"
            data-testid="sidebar-collapse-btn"
            aria-expanded={!isDesktopCollapsed}
            aria-label="Collapse navigation sidebar"
            title="Collapse sidebar ([)"
            onClick={() => {
              if (isOpen && onClose) {
                onClose();
              } else {
                handleToggleCollapse();
              }
            }}
          >
            <EntityAvatar
              name={activeWorkspace.name}
              iconType={activeWorkspace.iconType}
              iconEmoji={activeWorkspace.iconEmoji}
              iconUrl={activeWorkspace.iconUrl}
              size="md"
              testId="sidebar-workspace-avatar"
            />
          </button>

          {workspaceCombobox.isOpen ? (
            <div
              className="kb-sidebar-workspace-home-link"
              data-testid="sidebar-workspace-combobox-slot"
            >
              <input
                ref={workspaceInputRef}
                type="text"
                role="combobox"
                className="kb-switcher-combobox-input"
                data-testid="sidebar-workspace-combobox-input"
                aria-label={`Workspace switcher: ${activeWorkspace.name}`}
                aria-expanded={workspaceCombobox.isOpen}
                aria-haspopup="listbox"
                aria-autocomplete="list"
                aria-controls={workspaceCombobox.listboxId}
                aria-activedescendant={workspaceCombobox.activeOptionId}
                value={workspaceCombobox.inputValue}
                placeholder={activeWorkspace.name}
                onChange={(e) => {
                  workspaceCombobox.handleInputChange(e.target.value);
                }}
                onKeyDown={workspaceCombobox.handleInputKeyDown}
                onBlur={(e) => {
                  const next = e.relatedTarget;
                  if (
                    next instanceof Node &&
                    !workspaceSwitcherRef.current?.contains(next)
                  ) {
                    workspaceCombobox.close('blur', false);
                  }
                }}
              />
            </div>
          ) : (
            <Link
              to="/"
              className="kb-sidebar-workspace-home-link"
              data-testid="sidebar-workspace-home-link"
              title={activeWorkspace.name}
            >
              <span className="kb-sidebar-workspace-name">{activeWorkspace.name}</span>
            </Link>
          )}

          <button
            ref={workspaceSwitcherBtnRef}
            type="button"
            className="kb-sidebar-workspace-switcher-btn kb-workspace-switcher"
            data-testid="sidebar-workspace-switcher-btn"
            aria-haspopup="listbox"
            aria-expanded={workspaceCombobox.isOpen}
            aria-label={`Workspace switcher: ${activeWorkspace.name}`}
            title={`Workspace switcher: ${activeWorkspace.name}`}
            onMouseDown={(e) => {
              if (workspaceCombobox.isOpen) {
                e.preventDefault();
              }
            }}
            onClick={() => {
              if (projectCombobox.isOpen) {
                projectCombobox.close('toggle', false);
              }
              if (workspaceCombobox.isOpen) {
                workspaceCombobox.close('toggle', false);
              } else {
                workspaceCombobox.open(
                  activeWorkspace.name,
                  workspaceSwitcherBtnRef.current,
                );
              }
            }}
          >
            <span aria-hidden="true">▾</span>
          </button>

          {workspaceCombobox.isOpen && (
            <InPlaceSwitcherDropdown
              listRef={workspaceListRef}
              listboxId={workspaceCombobox.listboxId}
              ariaLabel="Switch workspace"
              testId="sidebar-workspace-dropdown"
              showMoreTestId="sidebar-workspace-dropdown-show-more-option"
              shortcutHint="Shift+W"
              options={workspaceCombobox.options}
              activeIndex={workspaceCombobox.activeIndex}
              shouldScroll={workspaceCombobox.shouldScroll}
              query={workspaceCombobox.inputValue}
              isFilterDirty={workspaceCombobox.isFilterDirty}
              emptyMessage="No matching workspaces"
              getItemTestId={(item) =>
                `sidebar-workspace-dropdown-item-${item.secondaryKey || item.id}`
              }
              onHoverIndex={workspaceCombobox.setActiveIndex}
              onSelectItem={(item) => {
                workspaceCombobox.close('select', false);
                if (isOpen && onClose) {
                  onClose();
                }
                void handleSwitchWorkspace(item.id);
              }}
              onShowMore={workspaceCombobox.expandAll}
              onSelectAction={(action) => {
                workspaceCombobox.close('select', false);
                action.onSelect();
              }}
            />
          )}
        </div>

        {/* Row 2: Pinned 52px Project Heading (when active project selected or transient Shift+P open) */}
        {(activeProject !== null || transientProjectSwitcherOpen) && (
          <div
            className="kb-sidebar-project-bar"
            data-testid="sidebar-project-bar"
            ref={projectSwitcherRef}
          >
            {projectCombobox.isOpen ? (
              <div
                className="kb-sidebar-project-link"
                data-testid="sidebar-project-combobox-slot"
              >
                <EntityAvatar
                  name={activeProject ? activeProject.name : 'Switch project'}
                  identifier={activeProject?.key}
                  iconType={activeProject ? (activeProject.icon_type ?? 'letters') : 'emoji'}
                  iconEmoji={activeProject ? activeProject.icon_emoji : '📁'}
                  iconUrl={activeProject?.icon_url}
                  size="md"
                  testId="sidebar-project-avatar"
                />
                <input
                  ref={projectInputRef}
                  type="text"
                  role="combobox"
                  className="kb-switcher-combobox-input"
                  data-testid="sidebar-project-combobox-input"
                  aria-label="Switch project"
                  aria-expanded={projectCombobox.isOpen}
                  aria-haspopup="listbox"
                  aria-autocomplete="list"
                  aria-controls={projectCombobox.listboxId}
                  aria-activedescendant={projectCombobox.activeOptionId}
                  value={projectCombobox.inputValue}
                  placeholder={activeProject ? activeProject.name : 'Switch to project...'}
                  onChange={(e) => {
                    projectCombobox.handleInputChange(e.target.value);
                  }}
                  onKeyDown={projectCombobox.handleInputKeyDown}
                  onBlur={(e) => {
                    const next = e.relatedTarget;
                    if (
                      next instanceof Node &&
                      !projectSwitcherRef.current?.contains(next)
                    ) {
                      projectCombobox.close('blur', false);
                    }
                  }}
                />
              </div>
            ) : activeProject ? (
              <Link
                to={
                  computeEffectiveProjectFeatures({
                    workspaceFeatures: wsFeatures,
                    featureOverrides: activeProject.feature_overrides,
                    effectiveFeatures:
                      activeProject.key === projectKey && effectiveFeaturesProp
                        ? effectiveFeaturesProp
                        : activeProject.effective_features,
                    modulesEnabled: activeProject.modules_enabled ?? modulesEnabled,
                  }).board
                    ? `/projects/${activeProject.key}/issues?layout=board`
                    : `/projects/${activeProject.key}/issues`
                }
                className="kb-sidebar-project-link"
                data-testid="sidebar-project-link"
                title={activeProject.name}
              >
                <EntityAvatar
                  name={activeProject.name}
                  identifier={activeProject.key}
                  iconType={activeProject.icon_type ?? 'letters'}
                  iconEmoji={activeProject.icon_emoji}
                  iconUrl={activeProject.icon_url}
                  size="md"
                  testId="sidebar-project-avatar"
                />
                <span className="kb-sidebar-project-name">{activeProject.name}</span>
              </Link>
            ) : null}
            <button
              ref={projectSwitcherBtnRef}
              type="button"
              className="kb-sidebar-project-switcher-btn"
              data-testid="sidebar-project-switcher-btn"
              aria-haspopup="listbox"
              aria-expanded={projectCombobox.isOpen}
              aria-label="Switch project"
              title="Switch project"
              onMouseDown={(e) => {
                if (projectCombobox.isOpen) {
                  e.preventDefault();
                }
              }}
              onClick={() => {
                if (workspaceCombobox.isOpen) {
                  workspaceCombobox.close('toggle', false);
                }
                if (projectCombobox.isOpen) {
                  projectCombobox.close('toggle', false);
                } else {
                  projectCombobox.open(
                    activeProject ? activeProject.name : '',
                    projectSwitcherBtnRef.current,
                  );
                }
              }}
            >
              <span aria-hidden="true">▾</span>
            </button>

            {projectCombobox.isOpen && (
              <InPlaceSwitcherDropdown
                listRef={projectListRef}
                listboxId={projectCombobox.listboxId}
                ariaLabel="Switch project"
                testId="sidebar-project-dropdown"
                showMoreTestId="sidebar-project-dropdown-show-more-option"
                shortcutHint="Shift+P"
                options={projectCombobox.options}
                activeIndex={projectCombobox.activeIndex}
                shouldScroll={projectCombobox.shouldScroll}
                query={projectCombobox.inputValue}
                isFilterDirty={projectCombobox.isFilterDirty}
                emptyMessage="No accessible projects"
                getItemTestId={(item) =>
                  `sidebar-project-dropdown-item-${item.secondaryKey}`
                }
                onHoverIndex={projectCombobox.setActiveIndex}
                onSelectItem={(item) => {
                  projectCombobox.close('select', false);
                  handleSelectProjectFromSwitcher(item.secondaryKey);
                }}
                onShowMore={projectCombobox.expandAll}
                onSelectAction={(action) => {
                  projectCombobox.close('select', false);
                  action.onSelect();
                }}
              />
            )}
          </div>
        )}

        {/* Row 3: Isolated Scrollable Navigation Region (WORKSPACE always above PROJECTS) */}
        <div className="kb-sidebar-scroll-region" data-testid="sidebar-scroll-region">
          {workspaceSection}
          {projectsSection}
        </div>

        {/* Pinned Bottom Footer (admin-only workspace settings shortcut) */}
        {canManageWorkspaceSettings
          ? (() => {
              const isWorkspaceSettingsActive =
                cleanCurrentPath === '/settings/workspace' ||
                cleanCurrentPath.startsWith('/settings/workspace/') ||
                cleanCurrentPath === '/workspaces/settings' ||
                cleanCurrentPath.startsWith('/workspaces/settings/');
              return (
                <div className="kb-sidebar-footer" data-testid="sidebar-footer">
                  <Link
                    to="/settings/workspace"
                    className={`kb-sidebar-nav-item kb-sidebar-footer-settings-link${
                      isWorkspaceSettingsActive ? ' active' : ''
                    }`}
                    data-testid="sidebar-workspace-settings-link"
                    aria-current={isWorkspaceSettingsActive ? 'page' : undefined}
                  >
                    <span className="kb-sidebar-icon" aria-hidden="true">
                      ⚙️
                    </span>
                    <span className="kb-sidebar-footer-settings-label">
                      {`${activeWorkspace.name || 'Workspace'} Settings`}
                    </span>
                  </Link>
                </div>
              );
            })()
          : null}
      </aside>

      <CreateProjectModal
        isOpen={createProjectOpen}
        onClose={() => {
          setCreateProjectOpen(false);
        }}
        onCreated={(created) => {
          updateFetchedProjects((prev) =>
            mergeProjectNavData(prev, {
              key: created.identifier,
              name: created.name,
              icon_type: created.icon_type,
              icon_emoji: created.icon_emoji,
              icon_url: created.icon_url,
              modules_enabled: created.modules_enabled ?? true,
              is_project_admin: created.is_project_admin,
              capabilities: created.capabilities ? [...created.capabilities] : undefined,
            }),
          );
        }}
      />

      <CreateWorkspaceModal
        isOpen={createWorkspaceOpen}
        onClose={() => {
          setCreateWorkspaceOpen(false);
        }}
        onCreated={handleWorkspaceCreated}
      />
    </>
  );
}
