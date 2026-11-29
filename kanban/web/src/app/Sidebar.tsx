/**
 * Sidebar Navigation Rail (KB-P3-34, S6.3, KANBA-166, KANBA-167, KAN-569).
 * 256px collapsible navigation rail with pinned 52px Workspace & Project headings,
 * pinned New Work Item action bar, isolated scrollable nav region, and pinned footer.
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
import { QueryClientContext } from '@tanstack/react-query';
import { useSystemStatus } from './useSystemStatus';
import { EntityAvatar, type EntityIconType } from '../components/entity/EntityAvatar';
import {
  useActiveWorkspace,
  type ActiveProjectWorkspaceMeta,
  type ActiveWorkspaceInfo,
} from './useActiveWorkspace';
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
import { useOptionalShellPanels } from './shellPanels';
import { UUID_REGEX } from '../features/access/useAccessInspector';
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
}

export interface ProjectNavData {
  id?: string | undefined;
  key: string;
  name: string;
  icon_type?: EntityIconType | null | undefined;
  icon_emoji?: string | null | undefined;
  icon_url?: string | null | undefined;
  modules_enabled?: boolean | undefined;
  is_project_admin?: boolean | undefined;
  capabilities?: string[] | undefined;
}

export interface SidebarProps {
  isOpen?: boolean | undefined;
  onClose?: (() => void) | undefined;
  isCollapsed?: boolean | undefined;
  onToggleCollapse?: (() => void) | undefined;
  projectKey?: string | undefined;
  projectId?: string | undefined;
  projectName?: string | undefined;
  projectIconType?: EntityIconType | null | undefined;
  projectIconEmoji?: string | null | undefined;
  projectIconUrl?: string | null | undefined;
  activeProjectWorkspace?: ActiveProjectWorkspaceMeta | null | undefined;
  modulesEnabled?: boolean | undefined;
  activePath?: string | undefined;
  triggerButtonRef?: React.RefObject<HTMLButtonElement | null> | undefined;
  user?: {
    is_server_admin?: boolean | undefined;
    is_workspace_admin?: boolean | undefined;
    workspace_role?: string | null | undefined;
    workspace_capabilities?: string[] | null | undefined;
  } | null | undefined;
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

async function fetchWorkspaces(): Promise<WorkspaceNavData[]> {
  try {
    const res = await fetch('/api/v1/workspaces', {
      method: 'GET',
      headers: { Accept: 'application/json' },
      credentials: 'same-origin',
    });
    if (res.ok) {
      const data = (await res.json()) as
        | WorkspaceNavData[]
        | { items?: WorkspaceNavData[] };
      if (Array.isArray(data)) {
        return data;
      }
      if (Array.isArray(data.items)) {
        return data.items;
      }
    }
  } catch {
    // Offline / unit test fallback
  }
  return [];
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
  is_project_admin?: boolean;
  capabilities?: string[];
}

async function fetchProjects(): Promise<ProjectNavData[]> {
  try {
    const res = await fetch('/api/v1/projects', {
      method: 'GET',
      headers: { Accept: 'application/json' },
      credentials: 'same-origin',
    });
    if (!res.ok) {
      return [];
    }
    const data = (await res.json()) as
      | { items?: RawProjectItem[] }
      | RawProjectItem[];
    const rawItems = Array.isArray(data) ? data : (data.items ?? []);
    const parsed: ProjectNavData[] = [];
    for (const item of rawItems) {
      const key = item.identifier ?? item.key;
      if (typeof key === 'string' && key.length > 0 && typeof item.name === 'string') {
        parsed.push({
          id: typeof item.id === 'string' ? item.id : undefined,
          key,
          name: item.name,
          icon_type: item.icon_type,
          icon_emoji: item.icon_emoji,
          icon_url: item.icon_url,
          modules_enabled: item.modules_enabled ?? true,
          is_project_admin: item.is_project_admin,
          capabilities: item.capabilities,
        });
      }
    }
    return parsed;
  } catch {
    // Offline or unmocked unit test environment
    return [];
  }
}

function handleMenuKeyboardNavigation(
  e: React.KeyboardEvent,
  onCloseMenu: () => void,
  returnFocusTo?: HTMLButtonElement | null,
): void {
  if (e.key === 'Escape') {
    e.preventDefault();
    onCloseMenu();
    returnFocusTo?.focus();
    return;
  }
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Home' || e.key === 'End') {
    e.preventDefault();
    const dropdown = e.currentTarget as HTMLElement;
    const items = Array.from(
      dropdown.querySelectorAll<HTMLElement>('[role="menuitem"]:not([disabled])'),
    );
    if (items.length === 0) return;
    if (e.key === 'Home') {
      items[0]?.focus();
      return;
    }
    if (e.key === 'End') {
      items[items.length - 1]?.focus();
      return;
    }
    const currentIndex = items.indexOf(document.activeElement as HTMLElement);
    let nextIndex = 0;
    if (e.key === 'ArrowDown') {
      nextIndex = currentIndex >= 0 && currentIndex < items.length - 1 ? currentIndex + 1 : 0;
    } else {
      nextIndex = currentIndex > 0 ? currentIndex - 1 : items.length - 1;
    }
    items[nextIndex]?.focus();
  }
}

export function Sidebar({
  isOpen = true,
  onClose,
  isCollapsed: isCollapsedProp,
  onToggleCollapse,
  projectKey,
  projectId,
  projectName,
  projectIconType,
  projectIconEmoji,
  projectIconUrl,
  activeProjectWorkspace,
  modulesEnabled = true,
  activePath: activePathProp,
  triggerButtonRef,
  user,
}: SidebarProps): JSX.Element {
  const shellPanels = useOptionalShellPanels();
  const { data: systemStatus } = useSystemStatus();
  const systemVersion = systemStatus?.version ?? systemStatus?.openapi_version ?? '0.2.0';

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
  const focusedProjectKey = useMemo(() => extractProjectKeyFromPath(currentPath), [currentPath]);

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
  const [createProjectOpen, setCreateProjectOpen] = useState(false);
  const [workspaces, setWorkspaces] = useState<WorkspaceNavData[]>([]);
  const [workspaceDropdownOpen, setWorkspaceDropdownOpen] = useState(false);
  const [projectDropdownOpen, setProjectDropdownOpen] = useState(false);
  const [createWorkspaceOpen, setCreateWorkspaceOpen] = useState(false);

  const queryClient = useContext(QueryClientContext);
  const sidebarRef = useRef<HTMLElement>(null);
  const firstItemRef = useRef<HTMLButtonElement>(null);
  const workspaceSwitcherRef = useRef<HTMLDivElement>(null);
  const workspaceSwitcherBtnRef = useRef<HTMLButtonElement>(null);
  const projectSwitcherRef = useRef<HTMLDivElement>(null);
  const projectSwitcherBtnRef = useRef<HTMLButtonElement>(null);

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
      void fetchWorkspaces().then((data) => {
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

  useOutsideClickDismiss({
    isOpen: workspaceDropdownOpen,
    refs: [workspaceSwitcherRef],
    onDismiss: () => {
      setWorkspaceDropdownOpen(false);
    },
    shouldIgnoreTarget: () => isTopLevelOverlayOpen(),
  });

  useOutsideClickDismiss({
    isOpen: projectDropdownOpen,
    refs: [projectSwitcherRef],
    onDismiss: () => {
      setProjectDropdownOpen(false);
    },
    shouldIgnoreTarget: () => isTopLevelOverlayOpen(),
  });

  useEffect(() => {
    if (!workspaceDropdownOpen && !projectDropdownOpen) return;
    const handleKeyDown = (e: globalThis.KeyboardEvent): void => {
      if (e.key === 'Escape') {
        if (workspaceDropdownOpen) {
          setWorkspaceDropdownOpen(false);
          workspaceSwitcherBtnRef.current?.focus();
        }
        if (projectDropdownOpen) {
          setProjectDropdownOpen(false);
          projectSwitcherBtnRef.current?.focus();
        }
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [workspaceDropdownOpen, projectDropdownOpen]);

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

  const handleSwitchWorkspace = async (targetId: string): Promise<void> => {
    setWorkspaceDropdownOpen(false);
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
        const data = (await res.json().catch(() => ({}))) as { csrf_token?: string };
        if (data.csrf_token) {
          setCsrfToken(data.csrf_token);
        }
        queryClient?.clear();

        // Update local workspace current flag immediately
        setWorkspaces((prev) =>
          prev.map((w) => ({
            ...w,
            is_current: w.id === targetId,
          })),
        );

        // Re-fetch workspaces and projects in new workspace
        const updatedWorkspaces = await fetchWorkspaces();
        if (updatedWorkspaces.length > 0) {
          setWorkspaces(updatedWorkspaces);
        }
        const updatedProjects = await fetchProjects();
        setFetchedProjects(updatedProjects);

        if (typeof window !== 'undefined') {
          window.dispatchEvent(
            new CustomEvent('kb:workspace-switched', { detail: { workspaceId: targetId } }),
          );
        }

        const firstProj = updatedProjects[0];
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
  };

  const handleWorkspaceCreated = (created: CreatedWorkspace): void => {
    setWorkspaces((prev) => [
      ...prev,
      {
        id: created.id,
        name: created.name,
        slug: created.slug,
        is_current: false,
      },
    ]);
    void handleSwitchWorkspace(created.id);
  };

  const deduplicatedWorkspaces = useMemo<WorkspaceNavData[]>(() => {
    const seen = new Set<string>();
    const result: WorkspaceNavData[] = [];
    for (const ws of workspaces) {
      const slugKey = ws.slug ? ws.slug.toLowerCase() : '';
      const nameKey = ws.name ? ws.name.toLowerCase() : '';
      if (
        (ws.id && seen.has(`id:${ws.id}`)) ||
        (slugKey && seen.has(`slug:${slugKey}`)) ||
        (nameKey === 'default workspace' && seen.has('name:default workspace'))
      ) {
        continue;
      }
      if (ws.id) seen.add(`id:${ws.id}`);
      if (slugKey) seen.add(`slug:${slugKey}`);
      if (nameKey) seen.add(`name:${nameKey}`);
      result.push(ws);
    }
    return result;
  }, [workspaces]);

  const activeWorkspace = useMemo<ActiveWorkspaceInfo>(() => {
    if (!queryClient) {
      const localCurrent = deduplicatedWorkspaces.find((w) => w.is_current);
      if (localCurrent && localCurrent.name.trim().length > 0) {
        return {
          id: localCurrent.id,
          name: localCurrent.name,
          slug: localCurrent.slug || 'default',
          iconType: normalizeIconType(localCurrent.icon_type),
          iconEmoji: localCurrent.icon_emoji ?? null,
          iconUrl: localCurrent.icon_url ?? null,
        };
      }
    }
    return hookWorkspace;
  }, [queryClient, deduplicatedWorkspaces, hookWorkspace]);

  useEffect(() => {
    let active = true;
    const refresh = (): void => {
      void fetchProjects().then((items) => {
        if (active && items.length > 0) {
          setFetchedProjects(items);
        }
      });
    };
    refresh();

    const handleProjectCreated = (e: Event): void => {
      const customEvent = e as CustomEvent<RawProjectItem | null | undefined>;
      const detail = customEvent.detail;
      if (detail && typeof detail.name === 'string') {
        const key = detail.identifier ?? detail.key;
        const projName = detail.name;
        if (typeof key === 'string' && key.length > 0) {
          setFetchedProjects((prev) => {
            if (prev.some((p) => p.key === key)) return prev;
            return [
              ...prev,
              {
                key,
                name: projName,
                icon_type: detail.icon_type,
                icon_emoji: detail.icon_emoji,
                icon_url: detail.icon_url,
                modules_enabled: detail.modules_enabled ?? true,
              },
            ];
          });
        }
      }
      refresh();
    };
    const handleProjectUpdated = (): void => {
      refresh();
    };
    const handleOpenCreateProject = (): void => {
      setCreateProjectOpen(true);
    };

    window.addEventListener('kb:project-created', handleProjectCreated);
    window.addEventListener('kb:project-updated', handleProjectUpdated);
    window.addEventListener('kb:open-create-project', handleOpenCreateProject);
    return () => {
      active = false;
      window.removeEventListener('kb:project-created', handleProjectCreated);
      window.removeEventListener('kb:project-updated', handleProjectUpdated);
      window.removeEventListener('kb:open-create-project', handleOpenCreateProject);
    };
  }, []);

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
          }
        : null;

    if (fetchedProjects.length === 0) {
      return primary ? [primary] : [];
    }
    if (primary) {
      const idx = fetchedProjects.findIndex((p) => p.key === primary.key);
      if (idx >= 0) {
        const existing = fetchedProjects[idx];
        if (existing) {
          const copy = [...fetchedProjects];
          copy[idx] = {
            ...existing,
            key: existing.key,
            modules_enabled: modulesEnabled,
            name: projectName ?? existing.name,
            icon_type: projectIconType ?? existing.icon_type,
            icon_emoji: projectIconEmoji !== undefined ? projectIconEmoji : existing.icon_emoji,
            icon_url: projectIconUrl !== undefined ? projectIconUrl : existing.icon_url,
          };
          return copy;
        }
      }
      return [primary, ...fetchedProjects];
    }
    return fetchedProjects;
  }, [
    fetchedProjects,
    projectKey,
    projectName,
    projectIconType,
    projectIconEmoji,
    projectIconUrl,
    modulesEnabled,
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
  const canCreateProject = user ? ((user.is_workspace_admin ?? false) || (user.is_server_admin ?? false)) : true;
  const canCreateWorkspace = user ? ((user.is_workspace_admin ?? false) || (user.is_server_admin ?? false)) : true;
  const canCreateWorkItem = !isViewer;
  const canViewDrafts = !isViewer && user?.workspace_role !== 'WORKSPACE_GUEST';

  const activeProjectKey = activeProject?.key ?? projectList[0]?.key ?? projectKey;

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

  const handleCreateIssue = (): void => {
    if (typeof window !== 'undefined') {
      window.dispatchEvent(
        new CustomEvent('kb:create-issue', { bubbles: true }),
      );
    }
    if (navigateFn && activeProjectKey && !currentPath.startsWith(`/projects/${activeProjectKey}/issues`)) {
      navigateFn(`/projects/${activeProjectKey}/issues?create=1`);
    }
  };

  const handleSelectProjectFromSwitcher = (targetKey: string): void => {
    setProjectDropdownOpen(false);
    focusProject(targetKey);
    const targetRoute = `/projects/${targetKey}/issues?layout=board`;
    if (navigateFn) {
      navigateFn(targetRoute);
    /* v8 ignore start */
    } else if (typeof window !== 'undefined') {
      window.location.assign(targetRoute);
    }
    /* v8 ignore stop */
  };

  const handleOpenWorkspaceAccess = (): void => {
    const activeTargetKey = focusedProjectKey ?? projectKey;
    const matchedProj = activeTargetKey
      ? fetchedProjects.find((p) => p.key === activeTargetKey && p.id && UUID_REGEX.test(p.id))
      : undefined;
    const firstProjWithUuid = fetchedProjects.find((p) => p.id && UUID_REGEX.test(p.id));
    const targetObjectId =
      (projectId && UUID_REGEX.test(projectId) ? projectId : undefined) ??
      matchedProj?.id ??
      firstProjWithUuid?.id;

    if (isOpen && onClose) {
      onClose();
    }

    if (targetObjectId) {
      if (shellPanels) {
        shellPanels.openPanel('access', targetObjectId);
      } else if (typeof window !== 'undefined') {
        window.dispatchEvent(
          new CustomEvent('kb:open-access-inspector', {
            detail: { objectId: targetObjectId },
          }),
        );
      }
      return;
    }

    if (navigateFn) {
      navigateFn('/workspaces/settings');
    } else if (typeof window !== 'undefined') {
      window.location.assign('/workspaces/settings');
    }
  };

  const workspaceSection = (
    <div className="kb-sidebar-section" key="workspace-section">
      <div className="kb-sidebar-heading">Workspace</div>
      <nav aria-label="Workspace navigation">
        <ul className="kb-sidebar-nav-list">
          <li>
            <NavLink
              to="/"
              className="kb-sidebar-nav-item"
              aria-current={currentPath === '/' ? 'page' : undefined}
            >
              <span className="kb-sidebar-icon" aria-hidden="true">
                🏠
              </span>
              <span>Home</span>
            </NavLink>
          </li>
          {canViewDrafts && (
            <li>
              <NavLink
                to="/drafts"
                className="kb-sidebar-nav-item"
                aria-current={currentPath === '/drafts' ? 'page' : undefined}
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
              aria-current={currentPath === '/your-work' ? 'page' : undefined}
            >
              <span className="kb-sidebar-icon" aria-hidden="true">
                👤
              </span>
              <span>Your work</span>
            </NavLink>
          </li>
          <li>
            <NavLink
              to="/stickies"
              className="kb-sidebar-nav-item"
              aria-current={currentPath === '/stickies' ? 'page' : undefined}
            >
              <span className="kb-sidebar-icon" aria-hidden="true">
                🟨
              </span>
              <span>Stickies</span>
            </NavLink>
          </li>
          <li>
            <button
              type="button"
              className="kb-sidebar-nav-item kb-sidebar-access-btn"
              data-testid="sidebar-workspace-access"
              aria-label="Access"
              onClick={handleOpenWorkspaceAccess}
            >
              <span className="kb-sidebar-icon" aria-hidden="true">
                🛡️
              </span>
              <span>Access</span>
            </button>
          </li>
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
            const projModulesEnabled = proj.modules_enabled ?? modulesEnabled;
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

                      {/* Project Layout Views (KANBA-174) */}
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
                        <li>
                          <NavLink
                            to={`/projects/${proj.key}/issues?layout=board`}
                            className={`kb-sidebar-nav-item kb-sidebar-subnav-item ${
                              currentPath.startsWith(`/projects/${proj.key}/issues`) &&
                              currentLayout === 'board'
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
                        <li>
                          <NavLink
                            to={`/projects/${proj.key}/issues?layout=table`}
                            className={`kb-sidebar-nav-item kb-sidebar-subnav-item ${
                              currentPath.startsWith(`/projects/${proj.key}/issues`) &&
                              currentLayout === 'table'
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
                        <li>
                          <NavLink
                            to={`/projects/${proj.key}/issues?layout=calendar`}
                            className={`kb-sidebar-nav-item kb-sidebar-subnav-item ${
                              currentPath.startsWith(`/projects/${proj.key}/issues`) &&
                              currentLayout === 'calendar'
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
                        <li>
                          <NavLink
                            to={`/projects/${proj.key}/issues?layout=timeline`}
                            className={`kb-sidebar-nav-item kb-sidebar-subnav-item ${
                              currentPath.startsWith(`/projects/${proj.key}/issues`) &&
                              currentLayout === 'timeline'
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
                      </ul>
                    </li>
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
                    {(proj.is_project_admin ??
                      proj.capabilities?.includes('ADMIN') ??
                      proj.capabilities?.includes('PROJECT_ADMIN') ??
                      user?.is_server_admin ??
                      user?.is_workspace_admin ??
                      (proj.capabilities ?? proj.is_project_admin) === undefined) && (
                      <>
                        <li>
                          <NavLink
                            to={`/projects/${proj.key}/settings/workflows`}
                            className="kb-sidebar-nav-item"
                            aria-current={
                              currentPath.startsWith(
                                `/projects/${proj.key}/settings/workflows`,
                              )
                                ? 'page'
                                : undefined
                            }
                          >
                            <span className="kb-sidebar-icon" aria-hidden="true">
                              🔀
                            </span>
                            <span>Workflows</span>
                          </NavLink>
                        </li>
                        <li>
                          <NavLink
                            to={`/projects/${proj.key}/settings/custom-fields`}
                            className="kb-sidebar-nav-item"
                            aria-current={
                              currentPath.startsWith(
                                `/projects/${proj.key}/settings/custom-fields`,
                              )
                                ? 'page'
                                : undefined
                            }
                          >
                            <span className="kb-sidebar-icon" aria-hidden="true">
                              ⚙️
                            </span>
                            <span>Custom Fields</span>
                          </NavLink>
                        </li>
                        <li>
                          <NavLink
                            to={`/projects/${proj.key}/settings`}
                            className="kb-sidebar-nav-item"
                            data-testid={`sidebar-project-settings-${proj.key}`}
                            aria-current={
                              currentPath === `/projects/${proj.key}/settings`
                                ? 'page'
                                : undefined
                            }
                          >
                            <span className="kb-sidebar-icon" aria-hidden="true">
                              ⚙️
                            </span>
                            <span>Project Settings</span>
                          </NavLink>
                        </li>
                      </>
                    )}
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

          <Link
            to="/"
            className="kb-sidebar-workspace-home-link"
            data-testid="sidebar-workspace-home-link"
            title={activeWorkspace.name}
          >
            <span className="kb-sidebar-workspace-name">{activeWorkspace.name}</span>
          </Link>

          {Boolean(user?.is_workspace_admin ?? user?.is_server_admin) && (
            <Link
              to="/workspaces/settings"
              className="kb-sidebar-workspace-settings-gear"
              data-testid="sidebar-workspace-settings-gear"
              aria-label="Workspace Settings"
              title="Workspace Settings"
            >
              <span aria-hidden="true">⚙️</span>
            </Link>
          )}

          <button
            ref={workspaceSwitcherBtnRef}
            type="button"
            className="kb-sidebar-workspace-switcher-btn kb-workspace-switcher"
            data-testid="sidebar-workspace-switcher-btn"
            aria-haspopup="menu"
            aria-expanded={workspaceDropdownOpen}
            aria-label={`Workspace switcher: ${activeWorkspace.name}`}
            title={`Workspace switcher: ${activeWorkspace.name}`}
            onClick={() => {
              setProjectDropdownOpen(false);
              setWorkspaceDropdownOpen((prev) => !prev);
            }}
          >
            <span aria-hidden="true">▾</span>
          </button>

          {workspaceDropdownOpen && (
            <div
              className="kb-workspace-dropdown"
              data-testid="sidebar-workspace-dropdown"
              role="menu"
              aria-label="Switch workspace"
              onKeyDown={(e) => {
                handleMenuKeyboardNavigation(
                  e,
                  () => {
                    setWorkspaceDropdownOpen(false);
                  },
                  workspaceSwitcherBtnRef.current,
                );
              }}
            >
              {deduplicatedWorkspaces.map((ws) => (
                <button
                  key={ws.id || ws.slug || ws.name}
                  type="button"
                  role="menuitem"
                  className={`kb-workspace-dropdown-item ${
                    ws.is_current ? 'kb-workspace-dropdown-item-active' : ''
                  }`}
                  onClick={() => void handleSwitchWorkspace(ws.id)}
                >
                  <span className="kb-workspace-dropdown-name">
                    <EntityAvatar
                      name={ws.name}
                      iconType={ws.icon_type ?? 'letters'}
                      iconEmoji={ws.icon_emoji}
                      iconUrl={ws.icon_url}
                      size="sm"
                      testId={`sidebar-workspace-dropdown-avatar-${ws.id || ws.slug}`}
                    />
                    <span>{ws.name}</span>
                  </span>
                  {ws.is_current && (
                    <span className="kb-workspace-dropdown-check" aria-hidden="true">
                      ✓
                    </span>
                  )}
                </button>
              ))}
              {deduplicatedWorkspaces.length > 0 && (
                <div className="kb-workspace-dropdown-divider" />
              )}
              {Boolean(user?.is_workspace_admin ?? user?.is_server_admin) && (
                <NavLink
                  to="/workspaces/settings"
                  role="menuitem"
                  className="kb-workspace-dropdown-item"
                  onClick={() => {
                    setWorkspaceDropdownOpen(false);
                  }}
                >
                  <span className="kb-workspace-dropdown-name">
                    <span className="kb-sidebar-icon" aria-hidden="true">
                      ⚙️
                    </span>
                    <span>Workspace Settings</span>
                  </span>
                </NavLink>
              )}
              {canCreateWorkspace && (
                <button
                  type="button"
                  role="menuitem"
                  className="kb-workspace-dropdown-create-btn"
                  onClick={() => {
                    setWorkspaceDropdownOpen(false);
                    setCreateWorkspaceOpen(true);
                  }}
                >
                  <span aria-hidden="true">+</span>
                  <span>Create New Workspace</span>
                </button>
              )}
            </div>
          )}
        </div>

        {/* Row 2: Pinned 52px Project Heading */}
        <div
          className="kb-sidebar-project-bar"
          data-testid="sidebar-project-bar"
          ref={projectSwitcherRef}
        >
          {activeProject ? (
            <>
              <Link
                to={`/projects/${activeProject.key}/issues?layout=board`}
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
              <button
                ref={projectSwitcherBtnRef}
                type="button"
                className="kb-sidebar-project-switcher-btn"
                data-testid="sidebar-project-switcher-btn"
                aria-haspopup="menu"
                aria-expanded={projectDropdownOpen}
                aria-label="Switch project"
                title="Switch project"
                onClick={() => {
                  setWorkspaceDropdownOpen(false);
                  setProjectDropdownOpen((prev) => !prev);
                }}
              >
                <span aria-hidden="true">▾</span>
              </button>
            </>
          ) : (
            <button
              ref={projectSwitcherBtnRef}
              type="button"
              className="kb-sidebar-project-select-btn"
              data-testid="sidebar-project-switcher-btn"
              aria-haspopup="menu"
              aria-expanded={projectDropdownOpen}
              aria-label="Select a project"
              onClick={() => {
                setWorkspaceDropdownOpen(false);
                setProjectDropdownOpen((prev) => !prev);
              }}
            >
              <span className="kb-sidebar-project-select-label">Select a project</span>
              <span aria-hidden="true">▾</span>
            </button>
          )}

          {projectDropdownOpen && (
            <div
              className="kb-project-dropdown"
              data-testid="sidebar-project-dropdown"
              role="menu"
              aria-label="Switch project"
              onKeyDown={(e) => {
                handleMenuKeyboardNavigation(
                  e,
                  () => {
                    setProjectDropdownOpen(false);
                  },
                  projectSwitcherBtnRef.current,
                );
              }}
            >
              {projectList.map((proj) => {
                const isSelected = activeProject?.key === proj.key;
                return (
                  <button
                    key={proj.key}
                    type="button"
                    role="menuitem"
                    className={`kb-project-dropdown-item ${
                      isSelected ? 'kb-project-dropdown-item-active' : ''
                    }`}
                    data-testid={`sidebar-project-dropdown-item-${proj.key}`}
                    onClick={() => {
                      handleSelectProjectFromSwitcher(proj.key);
                    }}
                  >
                    <span className="kb-project-dropdown-name">
                      <EntityAvatar
                        name={proj.name}
                        identifier={proj.key}
                        iconType={proj.icon_type ?? 'letters'}
                        iconEmoji={proj.icon_emoji}
                        iconUrl={proj.icon_url}
                        size="sm"
                        testId={`sidebar-project-dropdown-avatar-${proj.key}`}
                      />
                      <span>{proj.name}</span>
                    </span>
                    {isSelected && (
                      <span className="kb-project-dropdown-check" aria-hidden="true">
                        ✓
                      </span>
                    )}
                  </button>
                );
              })}
              {projectList.length === 0 && !canCreateProject && (
                <div className="kb-project-dropdown-empty">No accessible projects</div>
              )}
              {projectList.length > 0 && canCreateProject && (
                <div className="kb-workspace-dropdown-divider" />
              )}
              {canCreateProject && (
                <button
                  type="button"
                  role="menuitem"
                  className="kb-project-dropdown-create-btn"
                  data-testid="sidebar-project-dropdown-create-btn"
                  onClick={() => {
                    setProjectDropdownOpen(false);
                    setCreateProjectOpen(true);
                  }}
                >
                  <span aria-hidden="true">+</span>
                  <span>Create Project</span>
                </button>
              )}
            </div>
          )}
        </div>

        {/* Row 3: Pinned New Work Item Action Bar */}
        {canCreateWorkItem && (
          <div className="kb-sidebar-action-bar" data-testid="sidebar-action-bar">
            <button
              type="button"
              className="kb-new-item-btn"
              data-testid="sidebar-new-item-btn"
              onClick={handleCreateIssue}
            >
              <span aria-hidden="true">+</span>
              <span>New work item</span>
            </button>
          </div>
        )}

        {/* Row 4: Isolated Scrollable Navigation Region */}
        <div className="kb-sidebar-scroll-region" data-testid="sidebar-scroll-region">
          {activeProject ? (
            <>
              {projectsSection}
              {workspaceSection}
            </>
          ) : (
            <>
              {workspaceSection}
              {projectsSection}
            </>
          )}
        </div>

        {/* Pinned Bottom Footer */}
        <div className="kb-sidebar-footer" data-testid="sidebar-footer">
          <NavLink
            to="/docs"
            className="kb-sidebar-about-link"
            data-testid="sidebar-docs-link"
            title="Documentation Center"
            aria-current={
              currentPath === '/docs' ||
              currentPath.startsWith('/docs/') ||
              currentPath.startsWith('/help')
                ? 'page'
                : undefined
            }
          >
            <span className="kb-sidebar-icon" aria-hidden="true">
              📖
            </span>
            <span>Docs</span>
          </NavLink>
          <Link
            to="/about"
            className="kb-sidebar-about-link"
            data-testid="sidebar-about-link"
            title="About 👍kanban"
          >
            <span className="kb-sidebar-icon" aria-hidden="true">
              ℹ️
            </span>
            <span className="kb-sidebar-about-version">v{systemVersion}</span>
          </Link>
        </div>
      </aside>

      <CreateProjectModal
        isOpen={createProjectOpen}
        onClose={() => {
          setCreateProjectOpen(false);
        }}
        onCreated={(created) => {
          setFetchedProjects((prev) => {
            const exists = prev.some((p) => p.key === created.identifier);
            if (exists) {
              return prev;
            }
            return [
              ...prev,
              {
                key: created.identifier,
                name: created.name,
                modules_enabled: created.modules_enabled ?? true,
              },
            ];
          });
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
