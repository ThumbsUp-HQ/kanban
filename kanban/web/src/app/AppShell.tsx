/**
 * Breathable Application Shell (KB-P3-34, S6.3).
 * Breathable grid layout hosting collapsible sidebar rail, calm topbar, command palette, and surface anchors.
 */

import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type JSX,
  type ReactNode,
} from 'react';
import { Outlet, useLocation, useNavigate } from 'react-router';
import { Sidebar, SIDEBAR_STORAGE_KEY, sanitizeSidebarState } from './Sidebar';
import { Topbar } from './Topbar';
import type { BreadcrumbProjectItem } from './Breadcrumb';
import type { EntityIconType } from '../components/entity/EntityAvatar';
import {
  useActiveWorkspace,
  type ActiveProjectWorkspaceMeta,
} from './useActiveWorkspace';
import { CommandPalette, type CachedIssue } from './CommandPalette';
import { ShortcutsCheatSheetModal } from './ShortcutsCheatSheetModal';
import { GlobalErrorAlertEnhancer } from '../components/help/ErrorHelpHint';
import { WebSudoModalHost } from '../components/help/WebSudoModalHost';
import { AchievementToastHost } from '../features/achievements/AchievementToastHost';
import { registerShellPanel, ShellPanelsProvider } from './shellPanels';
import { registerShortcut } from './shortcuts';
import { RealtimeStatus } from '../api/RealtimeStatus';
import { useRealtimeSubscription, useRealtimeClient } from '../realtime';
import * as gates from '../features/gates';
import { type AccessManifestData } from './HeaderPills';
import { type SystemStatus } from './useSystemStatus';
import { IssueSurface } from '../features/drawer/IssueSurface';
import { IssueSurfaceSlotsContext } from '../features/drawer/slots';
import { issueSurfaceSlots } from '../features/drawer/slotRegistry';
import { AccessInspectorHost } from '../features/access/useAccessInspector';
import { StandaloneStatusPanel } from '../features/standalone/StandaloneStatusPanel';
import { HelpDrawer } from '../features/docs-center/HelpDrawer';
import { useSessionGuard } from '../features/auth/useSessionGuard';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { qk } from '../api/queryKeys';
import { apiFetch } from '../api/client';
import { fetchProjectsForSwitcher } from '../components/entity/switcherApi';
import { applyProjectOrder, PROJECTS_REORDERED_EVENT } from './workspaceProjectOrder';
import { isTopLevelOverlayOpen } from '../hooks/useBackdropDismiss';
import {
  BRAND_TITLE,
  formatDocumentTitle,
  useDocumentTitle,
} from './documentTitle';
import type { TopbarUser } from './Topbar';
import { useProjectRouteContext } from './ProjectRouteContext';
import { FeatureDisabledBanner } from '../features/feature-toggles/FeatureDisabledBanner';
import type { ProjectEffectiveFeatures } from '../features/feature-toggles/featureToggles';
import './AppShell.css';

registerShellPanel('standalone', StandaloneStatusPanel);
registerShellPanel('help', HelpDrawer);

export interface AppShellProps {
  children?: ReactNode;
  projectKey?: string | undefined;
  projectId?: string | undefined;
  projectName?: string | undefined;
  projectIconType?: EntityIconType | null | undefined;
  projectIconEmoji?: string | null | undefined;
  projectIconUrl?: string | null | undefined;
  activeProjectWorkspace?: ActiveProjectWorkspaceMeta | null | undefined;
  modulesEnabled?: boolean | undefined;
  effectiveFeatures?: Partial<ProjectEffectiveFeatures> | null | undefined;
  showLayoutSwitcher?: boolean | undefined;
  canCreateIssue?: boolean | undefined;
  issueCount?: number | null | undefined;
  currentSection?: string | undefined;
  accessManifest?: AccessManifestData | null | undefined;
  systemStatus?: SystemStatus | null | undefined;
  cachedIssues?: readonly CachedIssue[] | undefined;
}

export function computeCurrentSection(pathname: string, fallback = 'Work Items'): string {
  if (pathname === '/' || /^\/w\/[^/]+\/?$/.test(pathname)) {
    return 'Workspace Home';
  }
  if (pathname.includes('/admin/imports')) {
    return 'Migration Import Studio';
  }
  if (pathname.includes('/admin/auth')) {
    return 'Auth Cards';
  }
  if (pathname.includes('/admin/oauth')) {
    return 'OAuth Clients';
  }
  if (pathname.includes('/admin/agent-runners')) {
    return 'Agent Runners';
  }
  if (pathname.includes('/admin/ai')) {
    return 'AI Providers';
  }
  if (pathname.includes('/admin/agents')) {
    return 'Autonomous Agents';
  }
  if (pathname.includes('/admin/link-auditor')) {
    return 'Link Auditor';
  }
  if (pathname.includes('/admin/lemmas')) {
    return 'Security Lemmas';
  }
  if (pathname.includes('/admin/diagnostics')) {
    return 'Diagnostics';
  }
  if (pathname.includes('/workspaces/settings/ai') || pathname.includes('/settings/workspace/ai')) {
    return 'AI Providers';
  }
  if (pathname.includes('/workspaces/settings/agents') || pathname.includes('/settings/workspace/agents')) {
    return 'Autonomous Agents';
  }
  if (pathname.includes('/workspaces/settings') || pathname.includes('/settings/workspace')) {
    return 'Workspace Settings';
  }
  if (pathname.includes('/settings/profile')) {
    return 'Personal Settings';
  }
  if (pathname.includes('/settings/mcp')) {
    return 'MCP Keys & OAuth Apps';
  }
  if (pathname === '/drafts' || pathname.startsWith('/drafts/')) {
    return 'Drafts';
  }
  if (pathname === '/your-work' || pathname.startsWith('/your-work/')) {
    return 'Your Work';
  }
  if (pathname === '/about' || pathname.startsWith('/about') || pathname.includes('/about')) {
    return 'About';
  }
  if (pathname.includes('/settings/workflows') || pathname.endsWith('/workflows')) {
    return 'Workflows';
  }
  if (pathname.includes('/settings/custom-fields')) {
    return 'Custom Fields';
  }
  if (pathname.includes('/settings')) {
    return 'Settings';
  }
  if (pathname.includes('/cycles')) {
    return 'Cycles';
  }
  if (pathname.includes('/modules')) {
    return 'Modules';
  }
  if (pathname === '/wiki' || pathname.startsWith('/wiki/')) {
    return 'Wiki';
  }
  if (pathname.includes('/docs')) {
    return 'Docs';
  }
  if (pathname.includes('/stickies')) {
    return 'Stickies';
  }
  if (pathname.includes('/views')) {
    return 'Views';
  }
  if (pathname.includes('/activity')) {
    return 'Activity';
  }
  if (pathname.includes('/analytics')) {
    return 'Analytics';
  }
  if (pathname.includes('/overview')) {
    return 'Overview';
  }
  const issueDetailMatch = /\/issues\/([A-Z][A-Z0-9]*-\d+)\/?$/.exec(pathname);
  if (issueDetailMatch?.[1]) {
    return issueDetailMatch[1];
  }
  if (
    pathname.includes('/issues') ||
    /\/(?:board|table|calendar|timeline)\/?$/.test(pathname)
  ) {
    return 'Work Items';
  }
  return fallback;
}

export function AppShell({
  children,
  projectKey,
  projectId,
  projectName,
  projectIconType,
  projectIconEmoji,
  projectIconUrl,
  activeProjectWorkspace,
  modulesEnabled = true,
  effectiveFeatures,
  showLayoutSwitcher,
  canCreateIssue: canCreateIssueProp,
  issueCount,
  currentSection = 'Work Items',
  accessManifest,
  systemStatus,
  cachedIssues,
}: AppShellProps): JSX.Element {
  const sessionGuard = useSessionGuard();
  const isAuthReady =
    sessionGuard.status === 'authenticated' &&
    !sessionGuard.mfaPending &&
    sessionGuard.authenticated === true;

  const location = useLocation();
  const navigate = useNavigate();
  const projectPathMatch =
    /\/projects\/([^/]+)/.exec(location.pathname) ??
    /\/w\/[^/]+\/p\/([^/]+)/.exec(location.pathname);
  const activeProjectKey = projectPathMatch?.[1] ?? projectKey;
  const subscriptionChannels = useMemo(
    () => [
      isAuthReady && activeProjectKey ? `project:${activeProjectKey}` : null,
      isAuthReady && projectId ? `project:${projectId}` : null,
      isAuthReady && sessionGuard.workspaceId ? `workspace:${sessionGuard.workspaceId}` : null,
    ],
    [isAuthReady, activeProjectKey, projectId, sessionGuard.workspaceId],
  );
  useRealtimeSubscription(subscriptionChannels);
  const realtimeClient = useRealtimeClient();
  const queryClient = useQueryClient();
  gates.useGateRealtimeSync({
    client: realtimeClient,
    queryClient,
    projectKey: activeProjectKey,
  });

  const isInsideProject =
    Boolean(projectPathMatch) ||
    (Boolean(activeProjectKey) &&
      (location.pathname.startsWith('/projects') ||
        /^\/w\/[^/]+\/p\//.test(location.pathname)));
  const computedSection =
    currentSection && currentSection !== 'Work Items'
      ? currentSection
      : computeCurrentSection(location.pathname, currentSection);

  const isProjectIssuesRoute = /^(?:\/projects|\/w\/[^/]+\/p)\/[^/]+\/issues(?:\/)?$/.test(location.pathname);
  const searchParams = new URLSearchParams(location.search);
  const rawLayout = searchParams.get('layout');
  const isListSplitHandled = isProjectIssuesRoute && (!rawLayout || rawLayout.toLowerCase() === 'list');

  const isPublicRoute =
    location.pathname.startsWith('/login') ||
    location.pathname.startsWith('/setup') ||
    location.pathname.startsWith('/activate') ||
    location.pathname.startsWith('/oauth/device');

  const shellTitle =
    location.pathname === '/'
      ? BRAND_TITLE
      : formatDocumentTitle(
          isInsideProject && projectName && projectName.toLowerCase() !== BRAND_TITLE.toLowerCase()
            ? [computedSection, projectName]
            : [computedSection],
        );
  useDocumentTitle(shellTitle, { priority: 'shell' });

  const meQuery = useQuery<TopbarUser | null>({
    queryKey: qk.me(),
    queryFn: async () => {
      try {
        return (await apiFetch('GET', '/api/v1/auth/me'));
      } catch {
        return null;
      }
    },
    enabled: !isPublicRoute && isAuthReady,
    staleTime: 60000,
  });

  const currentUser = meQuery.data ?? null;

  const activeWorkspace = useActiveWorkspace({
    projectKey: isInsideProject ? activeProjectKey : undefined,
    activeProject: isInsideProject ? activeProjectWorkspace : undefined,
    enabled: !isPublicRoute && isAuthReady,
  });

  const [projectsHasMore, setProjectsHasMore] = useState(false);

  const projectsQuery = useQuery<
    (BreadcrumbProjectItem & { id?: string | undefined; capabilities?: string[] | undefined })[]
  >({
    queryKey: qk.projects(),
    queryFn: async ({ signal }) => {
      try {
        const result = await fetchProjectsForSwitcher({ limit: 500, signal });
        setProjectsHasMore(result.hasMore);
        return result.items;
      } catch {
        return [];
      }
    },
    enabled: !isPublicRoute && isAuthReady,
    staleTime: 60000,
  });

  useEffect(() => {
    const handleProjectChanged = (): void => {
      void queryClient.invalidateQueries({ queryKey: qk.projects() });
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
      queryClient.setQueryData<
        (BreadcrumbProjectItem & { id?: string | undefined; capabilities?: string[] | undefined })[]
      >(qk.projects(), (prev) => (Array.isArray(prev) ? applyProjectOrder(prev, keys) : prev));
    };
    window.addEventListener('kb:project-created', handleProjectChanged);
    window.addEventListener('kb:project-updated', handleProjectChanged);
    window.addEventListener(PROJECTS_REORDERED_EVENT, handleProjectsReordered);
    return () => {
      window.removeEventListener('kb:project-created', handleProjectChanged);
      window.removeEventListener('kb:project-updated', handleProjectChanged);
      window.removeEventListener(PROJECTS_REORDERED_EVENT, handleProjectsReordered);
    };
  }, [queryClient]);

  const activeListedProject = isInsideProject
    ? projectsQuery.data?.find((p) => p.identifier === activeProjectKey)
    : undefined;
  const projectRouteCtx = useProjectRouteContext();
  const effectiveProjectCaps =
    isInsideProject && projectRouteCtx.projectKey && projectRouteCtx.capabilities.length > 0
      ? projectRouteCtx.capabilities
      : isInsideProject &&
          activeListedProject?.capabilities &&
          activeListedProject.capabilities.length > 0
        ? activeListedProject.capabilities
        : undefined;
  const projectAllowsCreate = effectiveProjectCaps
    ? effectiveProjectCaps.includes('EDIT') ||
      effectiveProjectCaps.includes('ADMIN') ||
      effectiveProjectCaps.includes('PROJECT_ADMIN')
    : true;
  const resolvedCanCreateIssue = canCreateIssueProp ?? projectAllowsCreate;
  const resolvedProjectIconType = projectIconType ?? activeListedProject?.icon_type;
  const resolvedProjectIconEmoji = projectIconEmoji ?? activeListedProject?.icon_emoji;
  const resolvedProjectIconUrl = projectIconUrl ?? activeListedProject?.icon_url;

  useEffect(() => {
    function handleManageAccess(e: Event): void {
      const customEv = e as CustomEvent<{ objectId?: string; projectKey?: string }>;
      const targetProjKey = customEv.detail.projectKey ?? activeProjectKey;
      if (targetProjKey) {
        void navigate(`/projects/${targetProjKey}/settings`);
      } else {
        void navigate('/workspaces/settings');
      }
    }
    window.addEventListener('kb:open-manage-access', handleManageAccess);
    return () => {
      window.removeEventListener('kb:open-manage-access', handleManageAccess);
    };
  }, [activeProjectKey, navigate]);

  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);

  // Auto-close mobile sidebar on navigation
  const currentLoc = location.pathname + location.search;
  const [prevLocation, setPrevLocation] = useState(currentLoc);
  if (prevLocation !== currentLoc) {
    setPrevLocation(currentLoc);
    setMobileSidebarOpen(false);
  }

  // Auto-close mobile sidebar when viewport expands past 1280px
  useEffect(() => {
    function handleResize(): void {
      if (window.innerWidth > 1279) {
        setMobileSidebarOpen(false);
      }
    }
    window.addEventListener('resize', handleResize);
    return () => {
      window.removeEventListener('resize', handleResize);
    };
  }, []);
  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState<boolean>(() => {
    try {
      const stored = localStorage.getItem(SIDEBAR_STORAGE_KEY);
      return sanitizeSidebarState(stored) === 'collapsed';
    /* v8 ignore start */
    } catch {
      return false;
    }
    /* v8 ignore stop */
  });

  const toggleSidebarCollapse = useCallback(() => {
    setIsSidebarCollapsed((prev) => !prev);
  }, []);

  useEffect(() => {
    try {
      const stateStr = isSidebarCollapsed ? 'collapsed' : 'open';
      localStorage.setItem(SIDEBAR_STORAGE_KEY, stateStr);
      if (typeof window !== 'undefined') {
        window.dispatchEvent(
          new CustomEvent('kb:sidebar-changed', {
            detail: { collapsed: stateStr },
          }),
        );
      }
    } catch {
      // Ignore storage errors
    }
  }, [isSidebarCollapsed]);

  const [paletteOpen, setPaletteOpen] = useState(false);
  const [shortcutsModalOpen, setShortcutsModalOpen] = useState(false);
  const hamburgerButtonRef = useRef<HTMLButtonElement | null>(null);

  const handleToggleSidebar = useCallback(() => {
    if (typeof window !== 'undefined' && window.innerWidth <= 1279) {
      setMobileSidebarOpen((prev) => !prev);
    } else {
      toggleSidebarCollapse();
    }
  }, [toggleSidebarCollapse]);

  // Register global shortcuts: Mod+K, [, C, ?
  useEffect(() => {
    const unregisterModK = registerShortcut(
      'Mod+K',
      (e) => {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      },
      { allowInInputs: true },
    );

    const unregisterSidebar = registerShortcut(
      '[',
      (e) => {
        e.preventDefault();
        toggleSidebarCollapse();
      },
      { allowInInputs: false },
    );

    const unregisterCreate = registerShortcut(
      'C',
      (e) => {
        e.preventDefault();
        window.dispatchEvent(
          new CustomEvent('kb:create-issue', { bubbles: true }),
        );
      },
      { allowInInputs: false },
    );

    const unregisterCheat = registerShortcut(
      '?',
      (e) => {
        e.preventDefault();
        setShortcutsModalOpen(true);
      },
      { allowInInputs: false },
    );

    const hasModalDialogOpen = (): boolean =>
      isTopLevelOverlayOpen() ||
      (typeof document !== 'undefined' &&
        document.querySelector('dialog[open], [role="dialog"]:not(.kb-sidebar-overlay)') !== null);

    const unregisterSwitchWorkspace = registerShortcut(
      'Shift+W',
      (e) => {
        if (hasModalDialogOpen()) return;
        e.preventDefault();
        window.dispatchEvent(
          new CustomEvent('kb:open-workspace-switcher', { bubbles: true }),
        );
      },
      { allowInInputs: false },
    );

    const unregisterSwitchProject = registerShortcut(
      'Shift+P',
      (e) => {
        if (hasModalDialogOpen()) return;
        e.preventDefault();
        window.dispatchEvent(
          new CustomEvent('kb:open-project-switcher', { bubbles: true }),
        );
      },
      { allowInInputs: false },
    );

    const handleOpenShortcuts = (): void => {
      setShortcutsModalOpen(true);
    };
    window.addEventListener('kb:open-shortcuts', handleOpenShortcuts);

    return () => {
      unregisterModK();
      unregisterSidebar();
      unregisterCreate();
      unregisterCheat();
      unregisterSwitchWorkspace();
      unregisterSwitchProject();
      window.removeEventListener('kb:open-shortcuts', handleOpenShortcuts);
    };
  }, [toggleSidebarCollapse]);

  const toggleMobileSidebar = useCallback(() => {
    setMobileSidebarOpen((prev) => !prev);
  }, []);

  const handleSkipClick = (e: React.MouseEvent<HTMLAnchorElement>): void => {
    e.preventDefault();
    const mainEl = document.getElementById('main') ?? document.getElementById('kb-main');
    if (mainEl) {
      mainEl.focus();
    }
  };

  if (!isAuthReady) {
    return (
      <div className="kb-app-shell" data-testid="app-shell-auth-loading">
        <main id="main" tabIndex={-1} className="kb-main-canvas" aria-label="Loading workspace" />
      </div>
    );
  }

  return (
    <ShellPanelsProvider>
      <div className={`kb-app-shell ${isSidebarCollapsed ? 'kb-app-shell--sidebar-collapsed' : ''}`}>
        {/* Skip to Content Link (A11y) */}
        <a
          href="#main"
          className="kb-skip-link"
          onClick={handleSkipClick}
        >
          Skip to content
        </a>

        {/* 256px Collapsible Sidebar Navigation Rail */}
        <Sidebar
          isOpen={mobileSidebarOpen}
          onClose={() => { setMobileSidebarOpen(false); }}
          onRequestMobileOpen={() => { setMobileSidebarOpen(true); }}
          isCollapsed={isSidebarCollapsed}
          onToggleCollapse={toggleSidebarCollapse}
          onExpandSidebar={() => { setIsSidebarCollapsed(false); }}
          onCollapseSidebar={() => { setIsSidebarCollapsed(true); }}
          projectKey={isInsideProject ? activeProjectKey : undefined}
          projectId={isInsideProject ? (projectId ?? activeListedProject?.id) : undefined}
          projectName={isInsideProject ? projectName : undefined}
          projectIconType={isInsideProject ? resolvedProjectIconType : undefined}
          projectIconEmoji={isInsideProject ? resolvedProjectIconEmoji : undefined}
          projectIconUrl={isInsideProject ? resolvedProjectIconUrl : undefined}
          activeProjectWorkspace={isInsideProject ? activeProjectWorkspace : undefined}
          modulesEnabled={modulesEnabled}
          workspaceFeatures={activeWorkspace.features}
          effectiveFeatures={
            isInsideProject
              ? (effectiveFeatures ??
                (projectRouteCtx.projectKey ? projectRouteCtx.effectiveFeatures : undefined) ??
                activeListedProject?.effective_features)
              : undefined
          }
          projectIsAdmin={
            isInsideProject && projectRouteCtx.projectKey
              ? projectRouteCtx.isProjectAdmin
              : undefined
          }
          projectCapabilities={effectiveProjectCaps}
          projectsHasMore={projectsHasMore}
          triggerButtonRef={hamburgerButtonRef}
          user={currentUser}
        />

        {/* 52px Uncluttered Topbar Header */}
        <Topbar
          isSidebarOpen={mobileSidebarOpen}
          isSidebarCollapsed={isSidebarCollapsed}
          onToggleSidebar={toggleMobileSidebar}
          onToggleCollapse={toggleSidebarCollapse}
          onOpenPalette={() => { setPaletteOpen(true); }}
          workspaceName={activeWorkspace.name}
          workspaceIconType={activeWorkspace.iconType}
          workspaceIconEmoji={activeWorkspace.iconEmoji}
          workspaceIconUrl={activeWorkspace.iconUrl}
          projectKey={isInsideProject ? activeProjectKey : undefined}
          projectId={isInsideProject ? (projectId ?? activeProjectKey) : undefined}
          projectName={isInsideProject ? projectName : undefined}
          projectIconType={isInsideProject ? resolvedProjectIconType : undefined}
          projectIconEmoji={isInsideProject ? resolvedProjectIconEmoji : undefined}
          projectIconUrl={isInsideProject ? resolvedProjectIconUrl : undefined}
          projects={projectsQuery.data}
          projectsHasMore={projectsHasMore}
          currentSection={computedSection}
          issueCount={issueCount}
          accessManifest={accessManifest}
          systemStatus={systemStatus}
          showLayoutSwitcher={showLayoutSwitcher}
          effectiveFeatures={
            isInsideProject
              ? (effectiveFeatures ??
                (projectRouteCtx.projectKey ? projectRouteCtx.effectiveFeatures : undefined) ??
                activeListedProject?.effective_features)
              : undefined
          }
          canCreateIssue={resolvedCanCreateIssue}
          user={currentUser}
          hamburgerButtonRef={hamburgerButtonRef}
        />

        {/* Main Canvas Region & Stable Surface Host Anchor for KB-P3-41 Drawer / Split / Full */}
        <IssueSurfaceSlotsContext.Provider value={issueSurfaceSlots}>
          <main
            id="main"
            tabIndex={-1}
            className="kb-main-canvas"
            inert={mobileSidebarOpen ? true : undefined}
            aria-hidden={mobileSidebarOpen ? 'true' : undefined}
          >
            <FeatureDisabledBanner />
            {children ?? <Outlet />}
          </main>

          <div id="kb-surface-host">
            <div id="kb-issue-surface-host">
              {!isListSplitHandled && <IssueSurface />}
            </div>
          </div>
        </IssueSurfaceSlotsContext.Provider>

        {/* Stable Semantic Emoji Hint Portal Anchor for KB-P3-31 */}
        <div id="kb-hint-root" />

        {/* Global Effective Access Inspector Popover Host (KB-P3-49) */}
        <AccessInspectorHost />

        {/* Non-blocking Realtime Network & SSE Status Chip */}
        <RealtimeStatus />

        {/* Accessible Fuzzy Command Palette Dialog */}
        <CommandPalette
          isOpen={paletteOpen}
          onClose={() => { setPaletteOpen(false); }}
          onToggleSidebar={handleToggleSidebar}
          projectKey={activeProjectKey}
          workspaceFeatures={activeWorkspace.features}
          effectiveFeatures={
            isInsideProject
              ? (effectiveFeatures ??
                (projectRouteCtx.projectKey ? projectRouteCtx.effectiveFeatures : undefined) ??
                activeListedProject?.effective_features)
              : undefined
          }
          cachedIssues={cachedIssues}
          user={currentUser}
        />

        {/* Global Keyboard Shortcuts Cheat Sheet Modal */}
        <ShortcutsCheatSheetModal
          isOpen={shortcutsModalOpen}
          onClose={() => { setShortcutsModalOpen(false); }}
        />

        {/* Global Error Alert Enhancer (KAN-393) */}
        <GlobalErrorAlertEnhancer />

        {/* Global WebSudo Modal Host & Request Replay Coordinator (KAN-404) */}
        <WebSudoModalHost />

        {/* Non-intrusive Meatloaf Achievement Micro-Toast Host (KAN-589) */}
        <AchievementToastHost />
      </div>
    </ShellPanelsProvider>
  );
}
