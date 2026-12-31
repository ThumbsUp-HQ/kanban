/**
 * Application Routes & Router Table (KB-P3-34, S6.3, KB-P3-41, KANBA-170, KANBA-166, KANBA-167).
 * react-router v7 data router with layout parameter normalization, regex key validation, S3.4 uniform error view,
 * zero-remount ticket drawer & full-screen surface routing, WorkspaceHomeView, and StandaloneStatusPanel route.
 */

import React, {
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type JSX,
} from 'react';
import {
  useQuery,
  useMutation,
  useQueryClient,
  QueryClientContext,
  keepPreviousData,
} from '@tanstack/react-query';
import { monitorForElements } from '@atlaskit/pragmatic-drag-and-drop/element/adapter';
import { qk } from '../api/queryKeys';
import { announce } from '../api/RealtimeStatus';
import { isStoryEnabled } from '../config/storyMode';
import {
  WorkspaceProjectCard,
  WORKSPACE_PROJECT_CARD_DND_TYPE,
  type WorkspaceHomeProject,
} from './WorkspaceProjectCard';
import {
  applyProjectOrder,
  areKeyOrdersEqual,
  dispatchProjectOrderSaved,
  dispatchProjectsReordered,
  moveProjectKey,
  persistProjectOrder,
  reorderProjectKeys,
  type ProjectDropEdge,
  type ProjectMoveAction,
} from './workspaceProjectOrder';
import {
  IssuesWorkspaceRoute,
  type IssuesWorkspaceRouteProps,
  type ViewLayout,
} from '../features/views/viewRegistry.tsx';
import {
  createBrowserRouter,
  createMemoryRouter,
  Link,
  Navigate,
  Outlet,
  useInRouterContext,
  useLocation,
  useNavigate,
  useParams,
  useSearchParams,
  type RouteObject,
} from 'react-router';
import { AppShell } from './AppShell';
import { RealtimeProvider } from '../realtime';
import {
  formatDocumentTitle,
  stripLeadingThumb,
  useDocumentTitle,
} from './documentTitle';
import type { AccessManifestData } from './HeaderPills';
import { TokenStory } from '../dev/TokenStory';
import { EmojiStory } from '../dev/EmojiStory';
import { EditorStory } from '../dev/EditorStory';
import { MediaStory } from '../dev/MediaStory';
import { RealtimeStory } from '../dev/RealtimeStory';
import { DrawerStory } from '../dev/DrawerStory';
import { RailStory } from '../dev/RailStory';
import { DrawerActionsStory } from '../dev/DrawerActionsStory';
import { DocsWorkspaceView } from '../features/docs/DocsWorkspaceView';
import { StickiesStory } from '../dev/StickiesStory';
import { IconStory } from '../dev/IconStory';
import { EntityStory } from '../dev/EntityStory';
import { type EntityIconType } from '../components/entity/EntityAvatar';
import { ProjectOverviewView } from '../features/stickies/ProjectOverviewView';
import { WorkspaceStickiesView } from '../features/stickies/WorkspaceStickiesView';
import { apiClient, apiFetch } from '../api/client';
import { RouteErrorBoundary } from '../components/error/AppErrorModal';
import type { IssueDetail } from '../features/drawer/slots';
import { toPeekPath } from '../features/drawer/useIssueSurfaceRoute';
import { ProjectSettingsPage } from '../features/settings/ProjectSettingsPage';
import { WorkspaceSettingsPage } from '../features/settings/WorkspaceSettingsPage';
import { LoginPage } from '../features/auth/LoginPage';
import { SetupClaimPage } from '../features/auth/SetupClaimPage';
import { AuthStudioPage } from '../features/admin-auth/AuthStudioPage';
import { AiStudioPage } from '../features/admin-ai/AiStudioPage';
import { AgentStudioPage } from '../features/admin-agents/AgentStudioPage';
import { RunnerStudioPage } from '../features/admin-runners/RunnerStudioPage';
import { AdminDiagnosticsStudio } from '../features/admin/AdminDiagnosticsStudio';
import { DeviceActivatePage } from '../features/oauth/DeviceActivatePage';
import { McpAccessStudio } from '../features/settings/McpAccessStudio';
import { OAuthClientGovernanceStudio } from '../features/oauth/OAuthClientGovernanceStudio';
import { PlaneImportStudio } from '../features/admin-imports/PlaneImportStudio';
import { PersonalSettingsPage } from '../features/settings/PersonalSettingsPage';
import {
  fetchUserPreferences,
  type AgentOnboardingPrefs,
} from '../features/settings/personalSettingsApi';
import {
  ONBOARDING_LEVEL_META,
  countLevelOverrides,
  resolveEffectiveCastConfig,
} from '../features/settings/agentOnboardingPrompt';
import { AboutPage } from '../features/about/AboutPage';
import { DefaultWorkflowHooksStudio } from '../features/workflows/DefaultWorkflowHooksStudio';
import { StandaloneStatusPanel } from '../features/standalone/StandaloneStatusPanel';
import { DocsCenterPage } from '../features/docs-center/DocsCenterPage';
import { PublicShareShellRoute } from '../features/public-share/PublicShareShellRoute';
import { CreateProjectModal } from '../features/projects/CreateProjectModal';
import { ProjectSavedViewsView } from '../features/views/ProjectSavedViewsView';
import { useSessionGuard } from '../features/auth/useSessionGuard';
import { useDrafts, deleteDraft, type IssueDraft } from '../features/drafts/draftsStore';
import { FieldHelpHint } from '../components/help/FieldHelpHint';
import { StudioDocLink } from '../components/help/StudioDocLink';
import { fetchProjectStates } from '../features/views/viewsApi';
import { fetchProjectModules } from '../features/drawer-rail/railApi';
import { FlowAnalyticsPage } from '../features/analytics/FlowAnalyticsPage';
import { CycleBurndownChart, type BurndownResponse } from '../features/analytics/charts/CycleBurndownChart';
import {
  PROJECT_VIEW_DISABLED_NOTICE,
  WORKSPACE_VIEW_DISABLED_NOTICE,
  computeEffectiveProjectFeatures,
  getDefaultProjectRoute,
  normalizeProjectOverrides,
  useCurrentWorkspaceFeatures,
  type ProjectEffectiveFeatures,
  type ProjectFeatureKey,
  type ProjectLayoutFeatureKey,
  type WorkspaceScopedFeatureKey,
} from '../features/feature-toggles/featureToggles';

export { IssuesWorkspaceRoute, type IssuesWorkspaceRouteProps };

export const PROJECT_KEY_REGEX = /^[A-Z][A-Z0-9]{1,9}$/;
export const ISSUE_KEY_REGEX = /^[A-Z][A-Z0-9_-]{1,24}-[0-9]{1,18}$/;

export const VALID_LAYOUTS = new Set([
  'list',
  'board',
  'table',
  'calendar',
  'timeline',
]);

import {
  type ProjectRouteContextValue,
  ProjectRouteContext,
  useProjectRouteContext,
} from './ProjectRouteContext';

export {
  type ProjectRouteContextValue,
  ProjectRouteContext,
  useProjectRouteContext,
};

interface NotFoundViewContentProps {
  pathname: string;
  onReturn: () => void;
}

function NotFoundViewContent({
  pathname,
  onReturn,
}: NotFoundViewContentProps): JSX.Element {
  useDocumentTitle(formatDocumentTitle(['404 - Page Not Found']));
  return (
    <section data-testid="not-found-view" className="kb-not-found-view">
      <div className="kb-not-found-card">
        <div className="kb-not-found-badge" aria-hidden="true">
          404
        </div>
        <h1 className="kb-not-found-title">404 - Page Not Found</h1>
        <h2 className="kb-not-found-subtitle">Not found or no access</h2>
        <p className="kb-not-found-message">
          The requested resource{' '}
          <code className="kb-not-found-path" data-testid="not-found-path">
            {pathname || 'unknown'}
          </code>{' '}
          does not exist or you do not have permission to view it.
        </p>
        <button
          type="button"
          className="kb-btn kb-btn-primary kb-not-found-btn"
          data-testid="return-workspace-btn"
          onClick={onReturn}
        >
          Return to Workspace
        </button>
      </div>
    </section>
  );
}

function NotFoundViewRouted(): JSX.Element {
  const location = useLocation();
  const navigate = useNavigate();
  return (
    <NotFoundViewContent
      pathname={location.pathname}
      onReturn={() => void navigate('/')}
    />
  );
}

function NotFoundViewStatic(): JSX.Element {
  return (
    <NotFoundViewContent
      pathname={typeof window !== 'undefined' ? window.location.pathname : ''}
      onReturn={() => {
        if (typeof window !== 'undefined') {
          window.location.href = '/';
        }
      }}
    />
  );
}

/**
 * Uniform 403 / 404 view preventing principal & object enumeration (S3.4, KANBA-213).
 * Branded SPA 404 with path inspection and Return to Workspace action.
 */
export function NotFoundView(): JSX.Element {
  const inRouter = useInRouterContext();
  if (inRouter) {
    return <NotFoundViewRouted />;
  }
  return <NotFoundViewStatic />;
}

export function RoutePlaceholder({ route }: { route: string }): JSX.Element {
  return (
    <section data-testid="route-placeholder" data-route={route}>
      <h1>Route: {route}</h1>
    </section>
  );
}

/**
 * Validated Project Issues route with layout search parameter normalization
 * and persistent background rendering when `?peek=` drawer is open (KANBA-170, KANBA-164).
 */
export function ProjectIssuesRoute({
  forcedLayout,
}: {
  forcedLayout?: ViewLayout | undefined;
} = {}): JSX.Element {
  const { projectKey: paramKey, workspaceSlug } = useParams<{
    projectKey: string;
    workspaceSlug?: string;
  }>();
  const ctx = useContext(ProjectRouteContext);
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();

  const handleOpenPeek = useCallback(
    (issueKey: string | null) => {
      if (issueKey === null) {
        void navigate(toPeekPath(location, null), { state: { suppressAutoPeek: true } });
        return;
      }
      const next = new URLSearchParams(searchParams);
      next.set('peek', issueKey);
      setSearchParams(next);
    },
    [location, navigate, searchParams, setSearchParams],
  );

  const resolvedProjectKey = paramKey ?? ctx.projectKey;
  const rawLayout = searchParams.get('layout');
  const createTrigger = searchParams.get('create');

  useEffect(() => {
    if (rawLayout && !VALID_LAYOUTS.has(rawLayout.toLowerCase())) {
      const next = new URLSearchParams(searchParams);
      next.set('layout', 'list');
      void navigate(`?${next.toString()}`, { replace: true });
    }
  }, [rawLayout, searchParams, navigate]);

  useEffect(() => {
    if (createTrigger === '1') {
      const next = new URLSearchParams(searchParams);
      next.delete('create');
      const qs = next.toString();
      void navigate(qs ? `?${qs}` : '.', { replace: true });
      const timer = setTimeout(() => {
        window.dispatchEvent(new KeyboardEvent('keydown', { key: 'c', bubbles: true }));
      }, 0);
      return () => {
        clearTimeout(timer);
      };
    }
  }, [createTrigger, searchParams, navigate]);

  useEffect(() => {
    const handleCreateIssueEvent = (): void => {
      setTimeout(() => {
        window.dispatchEvent(new KeyboardEvent('keydown', { key: 'c', bubbles: true }));
      }, 0);
    };
    window.addEventListener('kb:create-issue', handleCreateIssueEvent);
    return () => {
      window.removeEventListener('kb:create-issue', handleCreateIssueEvent);
    };
  }, []);

  const handleLayoutChange = useCallback(
    (nextLayout: ViewLayout) => {
      const next = new URLSearchParams(searchParams);
      next.set('layout', nextLayout);
      setSearchParams(next);
    },
    [searchParams, setSearchParams],
  );

  const normalizedLayout: ViewLayout = (
    rawLayout && VALID_LAYOUTS.has(rawLayout.toLowerCase())
      ? rawLayout.toLowerCase()
      : (forcedLayout ?? 'list')
  ) as ViewLayout;

  if (
    (normalizedLayout === 'board' ||
      normalizedLayout === 'table' ||
      normalizedLayout === 'calendar' ||
      normalizedLayout === 'timeline') &&
    ctx.effectiveFeatures?.[normalizedLayout] === false
  ) {
    const next = new URLSearchParams(searchParams);
    next.delete('layout');
    const baseIssuesPath = workspaceSlug
      ? `/w/${encodeURIComponent(workspaceSlug)}/p/${encodeURIComponent(resolvedProjectKey)}/issues`
      : `/projects/${encodeURIComponent(resolvedProjectKey)}/issues`;
    const qs = next.toString();
    return (
      <Navigate
        to={qs ? `${baseIssuesPath}?${qs}` : baseIssuesPath}
        replace
        state={{ featureDisabledNotice: PROJECT_VIEW_DISABLED_NOTICE }}
      />
    );
  }

  const isNoModules = searchParams.get('nomodules') === '1';
  const modulesEnabled = isNoModules ? false : ctx.modulesEnabled;

  return (
    <div data-testid="route-placeholder" data-route="/projects/:projectKey/issues">
      <IssuesWorkspaceRoute
        key={resolvedProjectKey}
        projectKey={resolvedProjectKey}
        modulesEnabled={modulesEnabled}
        initialLayout={normalizedLayout}
        onLayoutChange={handleLayoutChange}
        queryClient={queryClient}
        onOpenPeek={handleOpenPeek}
        capabilities={ctx.projectKey ? ctx.capabilities : undefined}
        isProjectAdmin={ctx.projectKey ? ctx.isProjectAdmin : true}
      />
    </div>
  );
}

/**
 * Workspace Root Home View (`/` - KANBA-170, KANBA-166, KAN-623).
 * Verifies initialization/authentication via `useSessionGuard`, loads projects from
 * `GET /api/v1/projects`, supports drag-handle / keyboard / touch per-user reordering,
 * and provides 1-click project & work item creation.
 */
function WorkspaceHomeInner({
  currentUser,
  onboardingPrefs = null,
  monitorFactory = monitorForElements,
}: {
  currentUser: {
    workspace_role?: string;
    is_server_admin?: boolean;
    is_workspace_admin?: boolean;
  } | null;
  onboardingPrefs?: Partial<AgentOnboardingPrefs> | null | undefined;
  monitorFactory?: typeof monitorForElements | undefined;
}): JSX.Element {
  useSessionGuard();
  const navigate = useNavigate();
  const queryClient = useContext(QueryClientContext);
  const { features: wsFeatures } = useCurrentWorkspaceFeatures();
  const [projects, setProjects] = useState<WorkspaceHomeProject[]>([]);
  const [createOpen, setCreateOpen] = useState(false);
  const [onboardingStripDismissed, setOnboardingStripDismissed] = useState<boolean>(() => {
    try {
      return (
        typeof window !== 'undefined' &&
        window.localStorage.getItem('kb_workspace_onboarding_strip_dismissed') === '1'
      );
    } catch {
      return false;
    }
  });
  const [draggingKey, setDraggingKey] = useState<string | null>(null);
  const [dropTarget, setDropTarget] = useState<{
    projectKey: string;
    edge: ProjectDropEdge;
  } | null>(null);
  const [reorderError, setReorderError] = useState<string | null>(null);

  const projectsRef = useRef<WorkspaceHomeProject[]>(projects);
  useEffect(() => {
    projectsRef.current = projects;
  }, [projects]);
  const handleRefs = useRef<Map<string, HTMLButtonElement | null>>(new Map());
  const reorderSeqRef = useRef(0);

  const registerHandleRef = useCallback(
    (projectKey: string, el: HTMLButtonElement | null): void => {
      if (el) {
        handleRefs.current.set(projectKey, el);
      } else {
        handleRefs.current.delete(projectKey);
      }
    },
    [],
  );

  const handleDropEdgeChange = useCallback(
    (projectKey: string, edge: ProjectDropEdge | null): void => {
      setDropTarget((prev) => {
        if (edge === null) {
          return prev?.projectKey === projectKey ? null : prev;
        }
        if (prev?.projectKey === projectKey && prev.edge === edge) {
          return prev;
        }
        return { projectKey, edge };
      });
    },
    [],
  );

  const commitReorder = useCallback(
    (nextKeys: readonly string[], movedKey: string, restoreFocus: boolean): void => {
      const prevProjects = projectsRef.current;
      const prevKeys = prevProjects.map((p) => p.identifier);
      if (areKeyOrdersEqual(prevKeys, nextKeys)) {
        return;
      }

      const nextProjects = applyProjectOrder(prevProjects, nextKeys);
      const nextIndex = nextProjects.findIndex((p) => p.identifier === movedKey);
      const movedProj = nextIndex >= 0 ? nextProjects[nextIndex] : undefined;

      setReorderError(null);
      setProjects(nextProjects);
      dispatchProjectsReordered(nextKeys);

      if (movedProj) {
        announce(
          `${movedProj.name} moved to position ${String(nextIndex + 1)} of ${String(nextProjects.length)}`,
        );
      }

      if (restoreFocus) {
        const focusHandle = (): void => {
          handleRefs.current.get(movedKey)?.focus();
        };
        if (typeof requestAnimationFrame === 'function') {
          requestAnimationFrame(focusHandle);
        } else {
          focusHandle();
        }
      }

      const seq = reorderSeqRef.current + 1;
      reorderSeqRef.current = seq;

      void persistProjectOrder(nextKeys)
        .then((savedKeys) => {
          if (seq !== reorderSeqRef.current) {
            return;
          }
          if (queryClient) {
            void queryClient.invalidateQueries({ queryKey: qk.projects() });
          }
          dispatchProjectOrderSaved(savedKeys);
        })
        .catch(() => {
          if (seq !== reorderSeqRef.current) {
            return;
          }
          setProjects(prevProjects);
          dispatchProjectsReordered(prevKeys);
          if (queryClient) {
            void queryClient.invalidateQueries({ queryKey: qk.projects() });
          }
          const msg = 'Could not save project order. Restored previous order.';
          setReorderError(msg);
          announce(msg);
        });
    },
    [queryClient],
  );

  const handleMoveAction = useCallback(
    (projectKey: string, action: ProjectMoveAction): void => {
      const currentKeys = projectsRef.current.map((p) => p.identifier);
      const nextKeys = moveProjectKey(currentKeys, projectKey, action);
      commitReorder(nextKeys, projectKey, true);
    },
    [commitReorder],
  );

  const handleDragStateChange = useCallback(
    (projectKey: string, dragging: boolean): void => {
      setDraggingKey((prev) => {
        if (dragging) {
          return projectKey;
        }
        return prev === projectKey ? null : prev;
      });
      if (!dragging) {
        setDropTarget(null);
      }
    },
    [],
  );

  const handleReorderDrop = useCallback(
    (sourceKey: string, targetKey: string, edge: ProjectDropEdge): void => {
      setDraggingKey(null);
      setDropTarget(null);
      if (!sourceKey || !targetKey || sourceKey === targetKey) {
        return;
      }
      const currentKeys = projectsRef.current.map((p) => p.identifier);
      const nextKeys = reorderProjectKeys(currentKeys, sourceKey, targetKey, edge);
      commitReorder(nextKeys, sourceKey, false);
    },
    [commitReorder],
  );

  useEffect(() => {
    return monitorFactory({
      canMonitor: ({ source }) => source.data.type === WORKSPACE_PROJECT_CARD_DND_TYPE,
      onDragStart: ({ source }) => {
        const key = typeof source.data.projectKey === 'string' ? source.data.projectKey : null;
        setDraggingKey(key);
      },
      onDrop: ({ source, location }) => {
        setDraggingKey(null);
        setDropTarget(null);
        const target = location.current.dropTargets[0];
        if (!target) {
          return;
        }
        const sourceKey =
          typeof source.data.projectKey === 'string' ? source.data.projectKey : null;
        const targetKey =
          typeof target.data.projectKey === 'string' ? target.data.projectKey : null;
        if (!sourceKey || !targetKey || sourceKey === targetKey) {
          return;
        }
        const edge: ProjectDropEdge = target.data.edge === 'after' ? 'after' : 'before';
        handleReorderDrop(sourceKey, targetKey, edge);
      },
    });
  }, [monitorFactory, handleReorderDrop]);

  useEffect(() => {
    let active = true;

    async function loadProjects(): Promise<void> {
      try {
        const res = await fetch('/api/v1/projects', {
          method: 'GET',
          headers: { Accept: 'application/json' },
          credentials: 'same-origin',
        });
        if (!res.ok || !active) {
          return;
        }
        const data = (await res.json()) as
          | { items?: WorkspaceHomeProject[] }
          | WorkspaceHomeProject[];
        const items = Array.isArray(data) ? data : (data.items ?? []);
        setProjects(items);
      } catch {
        // Offline or unmocked test environment
      }
    }

    void loadProjects();
    const handleReload = (): void => {
      void loadProjects();
    };
    window.addEventListener('kb:project-created', handleReload);
    window.addEventListener('kb:project-updated', handleReload);
    window.addEventListener('kb:workspace-switched', handleReload);
    window.addEventListener('kb:workspace-updated', handleReload);
    return () => {
      active = false;
      window.removeEventListener('kb:project-created', handleReload);
      window.removeEventListener('kb:project-updated', handleReload);
      window.removeEventListener('kb:workspace-switched', handleReload);
      window.removeEventListener('kb:workspace-updated', handleReload);
    };
  }, []);

  const isViewer = currentUser?.workspace_role === 'VIEWER' || currentUser?.workspace_role === 'WORKSPACE_GUEST';
  const isExplicitNonAdmin =
    isViewer ||
    currentUser?.workspace_role === 'WORKSPACE_MEMBER' ||
    currentUser?.workspace_role === 'MEMBER' ||
    (currentUser?.workspace_role != null && !currentUser.is_workspace_admin && !currentUser.is_server_admin);
  const canCreateProject = currentUser
    ? ((currentUser.is_workspace_admin ?? false) || (currentUser.is_server_admin ?? false) || !isExplicitNonAdmin)
    : true;
  const displayProjects: readonly WorkspaceHomeProject[] = projects;
  const canCreateWorkItem =
    !isViewer &&
    displayProjects.length > 0 &&
    displayProjects.some(
      (p) =>
        p.capabilities === undefined ||
        p.capabilities.includes('EDIT') ||
        p.capabilities.includes('ADMIN') ||
        p.is_project_admin,
    );
  const hasProjectAdmin = displayProjects.some(
    (p) =>
      p.is_project_admin === true ||
      p.capabilities?.includes('ADMIN') === true ||
      p.capabilities?.includes('PROJECT_ADMIN') === true,
  );
  const canConfigureAutomation = !isViewer && (canCreateProject || hasProjectAdmin);
  const primaryKey = displayProjects[0]?.identifier ?? '';
  const effectiveCast = resolveEffectiveCastConfig(onboardingPrefs);
  const activeLevelMeta =
    ONBOARDING_LEVEL_META.find((item) => item.level === effectiveCast.level) ??
    ONBOARDING_LEVEL_META[3];
  const overrideCount = countLevelOverrides(effectiveCast);
  const configureOnboardingTo = primaryKey
    ? `/projects/${encodeURIComponent(primaryKey)}/settings?tab=ai-agents`
    : '/settings/profile';

  const handleDismissOnboardingStrip = (): void => {
    setOnboardingStripDismissed(true);
    try {
      if (typeof window !== 'undefined') {
        window.localStorage.setItem('kb_workspace_onboarding_strip_dismissed', '1');
      }
    } catch {
      // Ignore storage errors in restricted environments
    }
  };

  return (
    <section
      data-testid="route-placeholder"
      data-route="/"
      className="kb-workspace-home"
    >
      <div className="kb-workspace-home-header">
        <div>
          <h1 className="kb-workspace-home-title">
            Workspace Home
          </h1>
          <p className="kb-workspace-home-subtitle">
            Select a project to manage work items, stickies, and documentation, or create a new project.
          </p>
        </div>

        <div className="kb-workspace-home-actions">
          {canCreateProject && (
            <button
              type="button"
              data-testid="home-create-project-btn"
              className="kb-home-secondary-btn"
              onClick={() => {
                setCreateOpen(true);
              }}
            >
              + Create Project
            </button>
          )}
          {canCreateWorkItem && (
            <button
              type="button"
              data-testid="home-create-issue-btn"
              className="kb-home-primary-btn"
              onClick={() => {
                if (primaryKey) {
                  void navigate(`/projects/${primaryKey}/issues?create=1`);
                }
              }}
            >
              + New Work Item
            </button>
          )}
        </div>
      </div>

      {!onboardingStripDismissed && (
        <div
          role="region"
          aria-label="Agent Automation Level"
          data-testid="workspace-home-onboarding-strip"
          className="kb-workspace-onboarding-strip"
        >
          <div className="kb-workspace-onboarding-strip__info">
            <span
              className="kb-workspace-onboarding-strip__pill"
              data-testid="workspace-home-onboarding-level-pill"
            >
              {activeLevelMeta?.shortName ?? 'Level 4'}: {activeLevelMeta?.label ?? 'Full Software Factory'}
              {overrideCount > 0 ? ` (${String(overrideCount)} custom)` : ''}
            </span>
            <span className="kb-workspace-onboarding-strip__hint">
              Tell your agent &quot;point me at /llms.txt at any time to reconfigure&quot;.
            </span>
          </div>
          <div className="kb-workspace-onboarding-strip__actions">
            {canConfigureAutomation && (
              <Link
                to={configureOnboardingTo}
                className="kb-workspace-onboarding-strip__link"
                data-testid="workspace-home-configure-onboarding-link"
              >
                Configure Automation Level -&gt;
              </Link>
            )}
            <button
              type="button"
              className="kb-workspace-onboarding-strip__dismiss"
              data-testid="dismiss-workspace-onboarding-strip-btn"
              onClick={handleDismissOnboardingStrip}
              aria-label="Dismiss agent automation level banner"
            >
              Dismiss
            </button>
          </div>
        </div>
      )}

      {reorderError && (
        <div
          role="alert"
          data-testid="workspace-project-reorder-error"
          className="kb-workspace-reorder-error"
        >
          {reorderError}
        </div>
      )}

      {displayProjects.length === 0 ? (
        <div data-testid="no-accessible-projects" className="kb-workspace-no-projects">
          No accessible projects
        </div>
      ) : (
        <div
          data-testid="workspace-projects-grid"
          className="kb-workspace-projects-grid"
        >
          {displayProjects.map((proj, index) => {
            const projEffective = computeEffectiveProjectFeatures({
              workspaceFeatures: wsFeatures,
              featureOverrides: proj.feature_overrides,
              effectiveFeatures: proj.effective_features,
              modulesEnabled: proj.modules_enabled,
            });
            const defaultRoute = getDefaultProjectRoute(proj.identifier, projEffective);
            const canSeeSettings =
              proj.is_project_admin === true ||
              proj.capabilities?.includes('ADMIN') === true ||
              proj.capabilities?.includes('PROJECT_ADMIN') === true ||
              (proj.is_project_admin === undefined &&
                (currentUser?.is_workspace_admin === true ||
                  currentUser?.is_server_admin === true));
            return (
              <WorkspaceProjectCard
                key={proj.identifier}
                proj={proj}
                index={index}
                total={displayProjects.length}
                projEffective={projEffective}
                defaultRoute={defaultRoute}
                canSeeSettings={canSeeSettings}
                isDragging={draggingKey === proj.identifier}
                dropEdge={dropTarget?.projectKey === proj.identifier ? dropTarget.edge : null}
                onDropEdgeChange={handleDropEdgeChange}
                onMoveAction={handleMoveAction}
                onDragStateChange={handleDragStateChange}
                onReorderDrop={handleReorderDrop}
                registerHandleRef={registerHandleRef}
              />
            );
          })}
        </div>
      )}

      <CreateProjectModal
        isOpen={createOpen}
        onClose={() => {
          setCreateOpen(false);
        }}
        onCreated={(created) => {
          setProjects((prev) => [...prev, created]);
        }}
      />
    </section>
  );
}

function WorkspaceHomeWithQuery({
  monitorFactory,
}: {
  monitorFactory?: typeof monitorForElements | undefined;
}): JSX.Element {
  const { data: currentUser } = useQuery<{
    workspace_role?: string;
    is_server_admin?: boolean;
    is_workspace_admin?: boolean;
  } | null>({
    queryKey: qk.me(),
    queryFn: async () => {
      try {
        return (await apiFetch('GET', '/api/v1/auth/me'));
      } catch {
        return null;
      }
    },
    staleTime: 60000,
  });

  const { data: userPrefsData } = useQuery({
    queryKey: ['userPreferences'],
    queryFn: async () => {
      try {
        return await fetchUserPreferences();
      } catch {
        return null;
      }
    },
    staleTime: 60000,
  });

  return (
    <WorkspaceHomeInner
      currentUser={currentUser ?? null}
      onboardingPrefs={userPrefsData?.agent_onboarding_prefs ?? null}
      monitorFactory={monitorFactory}
    />
  );
}

export function WorkspaceHomeView({
  monitorFactory,
}: {
  monitorFactory?: typeof monitorForElements | undefined;
} = {}): JSX.Element {
  const client = useContext(QueryClientContext);
  if (!client) {
    return (
      <WorkspaceHomeInner
        currentUser={null}
        onboardingPrefs={null}
        monitorFactory={monitorFactory}
      />
    );
  }
  return <WorkspaceHomeWithQuery monitorFactory={monitorFactory} />;
}

export function DraftsWorkspaceView(): JSX.Element {
  const drafts = useDrafts();
  const navigate = useNavigate();
  const queryClient = useContext(QueryClientContext);
  const routeCtx = useContext(ProjectRouteContext);
  const [projects, setProjects] = useState<{ identifier?: string; key?: string }[]>(() => {
    if (queryClient) {
      const cached = queryClient.getQueryData<
        { identifier?: string; key?: string }[] | { items?: { identifier?: string; key?: string }[] }
      >(['projects']);
      if (cached) {
        return Array.isArray(cached) ? cached : (cached.items ?? []);
      }
    }
    return [];
  });

  useEffect(() => {
    let active = true;
    async function loadProjects(): Promise<void> {
      try {
        const res = await fetch('/api/v1/projects', {
          method: 'GET',
          headers: { Accept: 'application/json' },
          credentials: 'same-origin',
        });
        if (!res.ok || !active) return;
        const data = (await res.json()) as
          | { items?: { identifier?: string; key?: string }[] }
          | { identifier?: string; key?: string }[];
        const items = Array.isArray(data) ? data : (data.items ?? []);
        setProjects(items);
      } catch {
        // Fallback / offline / unmocked environment
      }
    }
    void loadProjects();
    return () => {
      active = false;
    };
  }, []);

  const activeOrFirstKey =
    (routeCtx.projectKey && routeCtx.projectKey.trim().length > 0 ? routeCtx.projectKey : undefined) ??
    projects[0]?.identifier ??
    projects[0]?.key;
  const emptyStateCtaLink = activeOrFirstKey
    ? `/projects/${encodeURIComponent(activeOrFirstKey)}/issues?create=1`
    : '/';

  const handlePublishOrResume = async (draft: IssueDraft): Promise<void> => {
    try {
      const payload: Record<string, unknown> = {
        summary: draft.summary,
      };
      if (draft.description) {
        payload.description_markdown = draft.description;
      }
      if (draft.prioritySlug) {
        payload.priority = draft.prioritySlug;
      }

      // Resolve live project states to find matching state_id
      try {
        const liveStates = await fetchProjectStates(draft.projectKey);
        if (draft.stateId) {
          const matched = liveStates.find(
            (s) =>
              s.id === draft.stateId ||
              s.name.toLowerCase() === draft.stateId.toLowerCase().replace(/^state-/, ''),
          );
          if (matched?.id && !matched.id.startsWith('state-')) {
            payload.state_id = matched.id;
          }
        }
      } catch {
        // Ignore fallback
      }

      // Resolve live project modules
      try {
        const liveModules = await fetchProjectModules(draft.projectKey);
        if (draft.moduleIds && draft.moduleIds.length > 0) {
          const validIds = liveModules
            .filter((m) => draft.moduleIds?.includes(m.id))
            .map((m) => m.id);
          if (validIds.length > 0) {
            payload.module_ids = validIds;
          }
        }
      } catch {
        // Ignore fallback
      }

      await apiFetch('POST', '/api/v1/projects/{project_ref}/issues' as never, {
        params: { project_ref: draft.projectKey },
        body: payload,
      });

      deleteDraft(draft.id);
      void navigate(`/projects/${draft.projectKey}/issues`);
      return;
    } catch {
      // Fallback on network error
    }

    deleteDraft(draft.id);
    void navigate(`/projects/${draft.projectKey}/issues?create=1`);
  };

  const handleDelete = (id: string): void => {
    deleteDraft(id);
  };

  return (
    <section data-testid="drafts-view" className="kb-workspace-section">
      <div className="kb-workspace-section-header">
        <div className="kb-drafts-header-title-row">
          <h1>Drafts</h1>
          <FieldHelpHint
            title="Local Browser Drafts"
            summary="Work item drafts are stored locally in your browser so you can safely recover in-progress items across sessions or offline before publishing."
            defaultValue="Saved locally"
            docHref="/docs/ticket-screen-and-work-item-features#quick-create-work-item-modal-c"
            testId="drafts-help-hint"
          />
        </div>
        <p>Work item drafts saved before publishing to a project.</p>
      </div>

      {drafts.length === 0 ? (
        <div data-testid="drafts-empty" className="drafts-empty-notice">
          <p>No work item drafts found.</p>
          <p className="kb-drafts-empty-guidance" data-testid="drafts-empty-guidance">
            Drafts automatically save your in-progress work items in this browser so you can safely recover them across sessions or offline without publishing unfinished items.
          </p>
          <Link to={emptyStateCtaLink}>Create a new work item →</Link>
        </div>
      ) : (
        <div className="drafts-grid" data-testid="drafts-list">
          {drafts.map((draft) => (
            <div key={draft.id} className="draft-card" data-testid="draft-card">
              <div className="draft-card-header">
                <span className="mono draft-project-badge">{draft.projectKey}</span>
                <span className="draft-timestamp">
                  {new Date(draft.createdAt).toLocaleDateString()}
                </span>
              </div>
              <h2 className="draft-card-title">{draft.summary}</h2>
              {draft.description && (
                <p className="draft-card-desc">{draft.description}</p>
              )}
              <div className="draft-card-meta">
                {draft.prioritySlug && (
                  <span className="draft-meta-pill">
                    Priority: {draft.prioritySlug}
                  </span>
                )}
                {draft.stateId && (
                  <span className="draft-meta-pill">State: {draft.stateId}</span>
                )}
              </div>
              <div className="draft-card-actions">
                <button
                  type="button"
                  className="quick-create-btn-submit draft-resume-btn"
                  data-testid="draft-resume-btn"
                  onClick={() => {
                    void handlePublishOrResume(draft);
                  }}
                >
                  Resume / Publish to Board
                </button>
                <button
                  type="button"
                  className="quick-create-btn-cancel draft-delete-btn"
                  data-testid="draft-delete-btn"
                  onClick={() => {
                    handleDelete(draft.id);
                  }}
                >
                  Delete
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

import { YourWorkView } from '../features/your-work/YourWorkView';
export { YourWorkView };

export interface ProjectCycleItem {
  id: string;
  name: string;
  status?: string;
  start_date?: string | null;
  end_date?: string | null;
}

function formatStatusLabel(rawStatus?: string): string {
  if (!rawStatus) return 'Upcoming';
  const s = rawStatus.toLowerCase().replace(/_/g, ' ');
  if (s === 'in progress') return 'In Progress';
  if (s === 'upcoming') return 'Upcoming';
  if (s === 'planned') return 'Planned';
  if (s === 'completed') return 'Completed';
  if (s === 'backlog') return 'Backlog';
  if (s === 'paused') return 'Paused';
  if (s === 'cancelled') return 'Cancelled';
  return s.charAt(0).toUpperCase() + s.slice(1);
}

function formatDateOrderError(msg: string): string {
  const lower = msg.toLowerCase();
  if (lower.includes('end_date') || lower.includes('end date')) {
    return 'End date cannot be earlier than start date.';
  }
  if (lower.includes('target_date') || lower.includes('target date')) {
    return 'Target date cannot be earlier than start date.';
  }
  return msg;
}

function ProjectCyclesViewInner({
  projectKey,
  capabilities: propCapabilities,
}: {
  projectKey: string;
  capabilities?: string[] | undefined;
}): JSX.Element {
  const key = projectKey;
  const queryClient = useQueryClient();
  const routeCtx = useContext(ProjectRouteContext);

  const [newName, setNewName] = useState('');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Edit cycle state
  const [editingCycle, setEditingCycle] = useState<ProjectCycleItem | null>(null);
  const [editName, setEditName] = useState('');
  const [editStartDate, setEditStartDate] = useState('');
  const [editEndDate, setEditEndDate] = useState('');
  const [editErrorMsg, setEditErrorMsg] = useState<string | null>(null);

  // Complete cycle state (with rollover target selector)
  const [completingCycle, setCompletingCycle] = useState<ProjectCycleItem | null>(null);
  const [rolloverTargetId, setRolloverTargetId] = useState('');
  const [completeErrorMsg, setCompleteErrorMsg] = useState<string | null>(null);

  // Active burndown cycle toggle
  const [activeBurndownCycleId, setActiveBurndownCycleId] = useState<string | null>(null);

  const { data: cycleBurndownData, isLoading: isCycleBurndownLoading } = useQuery<BurndownResponse>({
    queryKey: ['cycles', activeBurndownCycleId, 'burndown'],
    queryFn: async () => {
      const res = await apiFetch('GET', '/api/v1/cycles/{cycle_id}/burndown' as never, {
        params: { cycle_id: activeBurndownCycleId ?? '' },
      });
      return res as BurndownResponse;
    },
    enabled: Boolean(activeBurndownCycleId),
  });

  const { data: projectData } = useQuery<{ capabilities?: string[] }>({
    queryKey: ['projects', key, 'detail'],
    queryFn: async () => {
      try {
        const res = await apiFetch('GET', '/api/v1/projects/{project_ref}' as never, {
          params: { project_ref: key },
        });
        if (
          res &&
          typeof res === 'object' &&
          'capabilities' in res &&
          Array.isArray(res.capabilities)
        ) {
          return res as { capabilities: string[] };
        }
      } catch {
        // fallback
      }
      return { capabilities: [] };
    },
    enabled: propCapabilities === undefined,
  });

  const capabilities = propCapabilities ?? projectData?.capabilities ?? [];
  const canCreate = capabilities.includes('EDIT') || capabilities.includes('ADMIN') || capabilities.includes('PROJECT_ADMIN');
  const canDelete = capabilities.includes('ADMIN') || capabilities.includes('PROJECT_ADMIN');

  const { data: cycles = [], isLoading } = useQuery<ProjectCycleItem[]>({
    queryKey: ['projects', key, 'cycles'],
    enabled:
      Boolean(key) &&
      routeCtx.projectLoaded !== false &&
      routeCtx.effectiveFeatures?.cycles !== false,
    queryFn: async () => {
      const res = await apiFetch('GET', '/api/v1/projects/{project_ref}/cycles' as never, {
        params: { project_ref: key },
      });
      const data = res as { items?: ProjectCycleItem[] } | ProjectCycleItem[];
      return Array.isArray(data) ? data : data.items ?? [];
    },
  });

  const createMutation = useMutation({
    mutationFn: async () => {
      setErrorMsg(null);
      if (startDate && endDate && endDate < startDate) {
        throw new Error('End date cannot be earlier than start date.');
      }
      return await apiFetch('POST', '/api/v1/projects/{project_ref}/cycles' as never, {
        params: { project_ref: key },
        body: {
          name: newName.trim(),
          ...(startDate ? { start_date: startDate } : {}),
          ...(endDate ? { end_date: endDate } : {}),
        },
      });
    },
    onSuccess: (newCycle: unknown) => {
      setNewName('');
      setStartDate('');
      setEndDate('');
      if (newCycle && typeof newCycle === 'object' && 'id' in newCycle) {
        queryClient.setQueryData<ProjectCycleItem[]>(['projects', key, 'cycles'], (old = []) => [
          ...old,
          newCycle as ProjectCycleItem,
        ]);
      }
      void queryClient.invalidateQueries({ queryKey: ['projects', key, 'cycles'] });
    },
    onError: (err: unknown) => {
      setErrorMsg(formatDateOrderError(err instanceof Error ? err.message : 'Failed to create cycle'));
    },
  });

  const patchMutation = useMutation({
    mutationFn: async () => {
      if (!editingCycle) return null;
      setEditErrorMsg(null);
      if (editStartDate && editEndDate && editEndDate < editStartDate) {
        throw new Error('End date cannot be earlier than start date.');
      }
      return await apiFetch('PATCH', '/api/v1/cycles/{cycle_id}' as never, {
        params: { cycle_id: editingCycle.id },
        body: {
          name: editName.trim(),
          start_date: editStartDate || null,
          end_date: editEndDate || null,
        },
      });
    },
    onSuccess: (updated: unknown) => {
      if (updated && typeof updated === 'object' && 'id' in updated) {
        queryClient.setQueryData<ProjectCycleItem[]>(['projects', key, 'cycles'], (old = []) =>
          old.map((c) => (c.id === (updated as ProjectCycleItem).id ? (updated as ProjectCycleItem) : c))
        );
      }
      void queryClient.invalidateQueries({ queryKey: ['projects', key, 'cycles'] });
      setEditingCycle(null);
    },
    onError: (err: unknown) => {
      setEditErrorMsg(formatDateOrderError(err instanceof Error ? err.message : 'Failed to update cycle'));
    },
  });

  const completeMutation = useMutation({
    mutationFn: async () => {
      if (!completingCycle) return null;
      setCompleteErrorMsg(null);
      return await apiFetch('POST', '/api/v1/cycles/{cycle_id}/complete' as never, {
        params: { cycle_id: completingCycle.id },
        body: {
          rollover_to_cycle_id: rolloverTargetId ? rolloverTargetId : null,
        },
      });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['projects', key, 'cycles'] });
      setCompletingCycle(null);
    },
    onError: (err: unknown) => {
      setCompleteErrorMsg(err instanceof Error ? err.message : 'Failed to complete cycle');
    },
  });

  const deleteMutation = useMutation({
    mutationFn: async (cycleId: string) => {
      return await apiFetch('DELETE', '/api/v1/cycles/{cycle_id}' as never, {
        params: { cycle_id: cycleId },
      });
    },
    onSuccess: (_data, cycleId) => {
      queryClient.setQueryData<ProjectCycleItem[]>(['projects', key, 'cycles'], (old = []) =>
        old.filter((c) => c.id !== cycleId)
      );
      void queryClient.invalidateQueries({ queryKey: ['projects', key, 'cycles'] });
    },
    onError: (err: unknown) => {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to delete cycle');
    },
  });

  const handleSubmit = (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (!newName.trim()) return;
    createMutation.mutate();
  };

  const handleEditSubmit = (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (!editName.trim()) return;
    patchMutation.mutate();
  };

  const handleCompleteSubmit = (e: React.SyntheticEvent) => {
    e.preventDefault();
    completeMutation.mutate();
  };

  const openEditModal = (cyc: ProjectCycleItem) => {
    setEditingCycle(cyc);
    setEditName(cyc.name);
    setEditStartDate(cyc.start_date ?? '');
    setEditEndDate(cyc.end_date ?? '');
    setEditErrorMsg(null);
  };

  const openCompleteModal = (cyc: ProjectCycleItem) => {
    setCompletingCycle(cyc);
    setRolloverTargetId('');
    setCompleteErrorMsg(null);
  };

  return (
    <section data-testid="project-cycles-view" className="kb-workspace-section">
      <div className="kb-workspace-section-header">
        <h1>Cycles ({key})</h1>
        <p>Time-boxed sprint cycles for grouping and tracking project velocity.</p>
        <div className="kb-chart-actions">
          <Link
            to={`/projects/${key}/analytics`}
            className="kb-btn-secondary"
            data-testid="cycles-flow-analytics-link"
          >
            📊 View Flow Analytics Studio &rarr;
          </Link>
          <StudioDocLink
            href="/docs/cycles-sprints-and-modules#cycles-vs-modules-in-30-seconds"
            label="Cycles & Workflows Guide ->"
            testId="cycles-doc-link"
          />
        </div>
      </div>

      {canCreate && (
        <form onSubmit={handleSubmit} className="kb-cycles-create-form" data-testid="create-cycle-form">
          <h2>Create New Cycle</h2>
          {errorMsg && (
            <div className="kb-cycles-error" role="alert" data-testid="cycle-error-banner">
              {errorMsg}
            </div>
          )}
          <div className="kb-form-row">
            <div className="kb-form-field">
              <label htmlFor="new-cycle-name-input" className="kb-form-label">Cycle Name</label>
              <input
                id="new-cycle-name-input"
                type="text"
                className="kb-form-input"
                data-testid="new-cycle-name-input"
                placeholder="Sprint / Cycle name..."
                value={newName}
                onChange={(e) => { setNewName(e.target.value); }}
                required
              />
            </div>
            <div className="kb-form-field">
              <div className="kb-form-label-row">
                <label htmlFor="new-cycle-start-input" className="kb-form-label">Start Date</label>
                <FieldHelpHint
                  title="Cycle Dates"
                  summary="Optional start date for the sprint cycle. Format: YYYY-MM-DD."
                  defaultValue="Optional"
                  example="YYYY-MM-DD"
                  docHref="/docs/cycles-sprints-and-modules#cycles-vs-modules-in-30-seconds"
                  testId="cycle-start-date-help-hint"
                />
              </div>
              <input
                id="new-cycle-start-input"
                type="date"
                className="kb-form-input"
                data-testid="new-cycle-start-input"
                value={startDate}
                onChange={(e) => { setStartDate(e.target.value); }}
                title="Start date"
              />
            </div>
            <div className="kb-form-field">
              <div className="kb-form-label-row">
                <label htmlFor="new-cycle-end-input" className="kb-form-label">End Date</label>
                <FieldHelpHint
                  title="Cycle Dates"
                  summary="Optional end date for the sprint cycle. Format: YYYY-MM-DD."
                  defaultValue="Optional"
                  example="YYYY-MM-DD"
                  docHref="/docs/cycles-sprints-and-modules#cycles-vs-modules-in-30-seconds"
                  testId="cycle-end-date-help-hint"
                />
              </div>
              <input
                id="new-cycle-end-input"
                type="date"
                className="kb-form-input"
                data-testid="new-cycle-end-input"
                value={endDate}
                onChange={(e) => { setEndDate(e.target.value); }}
                title="End date"
              />
            </div>
            <button
              type="submit"
              className="kb-btn-primary"
              data-testid="create-cycle-btn"
              disabled={createMutation.isPending || !newName.trim()}
            >
              {createMutation.isPending ? 'Creating...' : '+ Create Cycle'}
            </button>
          </div>
        </form>
      )}

      {/* Edit Cycle Modal */}
      {editingCycle && (
        <div className="kb-modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="edit-cycle-modal-title">
          <div className="kb-modal" data-testid="edit-cycle-modal">
            <h2 id="edit-cycle-modal-title">Edit Cycle</h2>
            {editErrorMsg && (
              <div className="kb-cycles-error" role="alert" data-testid="edit-cycle-error">
                {editErrorMsg}
              </div>
            )}
            <form onSubmit={handleEditSubmit}>
              <div className="kb-form-field kb-modal-field">
                <span className="kb-form-label">Cycle Name</span>
                <input
                  type="text"
                  className="kb-form-input"
                  data-testid="edit-cycle-name-input"
                  value={editName}
                  onChange={(e) => { setEditName(e.target.value); }}
                  required
                />
              </div>
              <div className="kb-form-field kb-modal-field">
                <span className="kb-form-label">Start Date</span>
                <input
                  type="date"
                  className="kb-form-input"
                  data-testid="edit-cycle-start-input"
                  value={editStartDate}
                  onChange={(e) => { setEditStartDate(e.target.value); }}
                />
              </div>
              <div className="kb-form-field kb-modal-field--last">
                <span className="kb-form-label">End Date</span>
                <input
                  type="date"
                  className="kb-form-input"
                  data-testid="edit-cycle-end-input"
                  value={editEndDate}
                  onChange={(e) => { setEditEndDate(e.target.value); }}
                />
              </div>
              <div className="kb-modal-footer">
                <button
                  type="button"
                  className="kb-btn-secondary"
                  data-testid="cancel-edit-cycle-btn"
                  onClick={() => { setEditingCycle(null); }}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="kb-btn-primary"
                  data-testid="save-edit-cycle-btn"
                  disabled={patchMutation.isPending || !editName.trim()}
                >
                  {patchMutation.isPending ? 'Saving...' : 'Save Changes'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Complete Cycle Modal */}
      {completingCycle && (
        <div className="kb-modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="complete-cycle-modal-title">
          <div className="kb-modal" data-testid="complete-cycle-modal">
            <h2 id="complete-cycle-modal-title">Complete Cycle ({completingCycle.name})</h2>
            <p className="kb-modal-desc">
              Select a target cycle to roll over any unfinished issues, or send them to the backlog.
            </p>
            {completeErrorMsg && (
              <div className="kb-cycles-error" role="alert" data-testid="complete-cycle-error">
                {completeErrorMsg}
              </div>
            )}
            <form onSubmit={handleCompleteSubmit}>
              <div className="kb-form-field kb-modal-field--last">
                <span className="kb-form-label">Rollover Unfinished Issues To</span>
                <select
                  className="kb-form-input"
                  data-testid="rollover-target-select"
                  value={rolloverTargetId}
                  onChange={(e) => { setRolloverTargetId(e.target.value); }}
                >
                  <option value="">No rollover (Send to Backlog)</option>
                  {cycles
                    .filter((c) => c.id !== completingCycle.id && c.status?.toLowerCase() !== 'completed')
                    .map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name} ({formatStatusLabel(c.status)})
                      </option>
                    ))}
                </select>
              </div>
              <div className="kb-modal-footer">
                <button
                  type="button"
                  className="kb-btn-secondary"
                  data-testid="cancel-complete-cycle-btn"
                  onClick={() => { setCompletingCycle(null); }}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="kb-btn-primary"
                  data-testid="confirm-complete-cycle-btn"
                  disabled={completeMutation.isPending}
                >
                  {completeMutation.isPending ? 'Completing...' : 'Complete Cycle'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      <div className="kb-cycles-list-wrapper">
        {isLoading && <p>Loading cycles...</p>}
        {!isLoading && cycles.length === 0 && (
          <p className="kb-empty-text">No cycles defined yet. Create your first sprint cycle above.</p>
        )}
        <ul className="kb-cycles-list" data-testid="cycles-list">
          {cycles.map((cyc) => {
            const statusKey = cyc.status?.toLowerCase().replace(/_/g, '-') ?? 'upcoming';
            const isCompleted = statusKey === 'completed';
            return (
              <li key={cyc.id} className="kb-cycle-item" data-testid={`cycle-item-${cyc.id}`}>
                <div className="kb-cycle-info">
                  <strong>{cyc.name}</strong>
                  <span
                    className={`kb-status-pill kb-status-pill--${statusKey}`}
                    data-testid={`cycle-status-${cyc.id}`}
                  >
                    {formatStatusLabel(cyc.status)}
                  </span>
                  <span
                    className="kb-cycle-dates"
                    data-testid={`cycle-dates-${cyc.id}`}
                    aria-label={`Start: ${cyc.start_date ?? 'TBD'}, End: ${cyc.end_date ?? 'TBD'}`}
                  >
                    {cyc.start_date ?? 'TBD'} → {cyc.end_date ?? 'TBD'}
                  </span>
                </div>
                <div className="kb-cycle-actions">
                  <Link to={`/projects/${key}/issues?cycle=${cyc.id}`} className="kb-inline-action-link">
                    Filter work items &rarr;
                  </Link>
                  <button
                    type="button"
                    className="kb-btn-secondary"
                    data-testid={`view-burndown-btn-${cyc.id}`}
                    onClick={() => {
                      setActiveBurndownCycleId((prev) => (prev === cyc.id ? null : cyc.id));
                    }}
                  >
                    {activeBurndownCycleId === cyc.id ? 'Hide Burndown' : 'Burndown'}
                  </button>
                  {canCreate && (
                    <button
                      type="button"
                      className="kb-btn-secondary"
                      data-testid={`edit-cycle-btn-${cyc.id}`}
                      onClick={() => { openEditModal(cyc); }}
                    >
                      Edit
                    </button>
                  )}
                  {canCreate && !isCompleted && (
                    <button
                      type="button"
                      className="kb-btn-secondary"
                      data-testid={`complete-cycle-btn-${cyc.id}`}
                      onClick={() => { openCompleteModal(cyc); }}
                    >
                      Complete
                    </button>
                  )}
                  {canDelete && (
                    <button
                      type="button"
                      className="kb-btn-danger"
                      data-testid={`delete-cycle-btn-${cyc.id}`}
                      onClick={() => { deleteMutation.mutate(cyc.id); }}
                      disabled={deleteMutation.isPending}
                    >
                      Delete
                    </button>
                  )}
                </div>
                {activeBurndownCycleId === cyc.id && (
                  <div
                    className="kb-cycle-burndown-container"
                    data-testid={`cycle-burndown-container-${cyc.id}`}
                  >
                    {isCycleBurndownLoading ? (
                      <p className="kb-flow-empty">Loading cycle burndown...</p>
                    ) : (
                      <CycleBurndownChart burndown={cycleBurndownData} cycleName={cyc.name} />
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      </div>
    </section>
  );
}

export function ProjectCyclesView({
  capabilities,
}: {
  capabilities?: string[] | undefined;
} = {}): JSX.Element {
  const { projectKey } = useParams<{ projectKey: string }>();
  const ctx = useContext(ProjectRouteContext);
  const key = projectKey ?? (ctx.projectKey || 'KAN');
  const client = useContext(QueryClientContext);
  if (!client) {
    return (
      <section data-testid="project-cycles-view" className="kb-workspace-section">
        <h1>Cycles ({key})</h1>
        <p>Time-boxed sprint cycles for grouping and tracking project velocity.</p>
        <Link to={`/projects/${key}/issues`}>Filter work items by cycle →</Link>
      </section>
    );
  }
  return (
    <ProjectCyclesViewInner
      projectKey={key}
      capabilities={capabilities ?? (ctx.projectKey ? ctx.capabilities : undefined)}
    />
  );
}

export interface ProjectModuleItem {
  id: string;
  name: string;
  status?: string;
  start_date?: string | null;
  target_date?: string | null;
  description_markdown?: string | null;
}

function ProjectModulesViewInner({
  projectKey,
  capabilities: propCapabilities,
  modulesEnabled: propModulesEnabled,
}: {
  projectKey: string;
  capabilities?: string[] | undefined;
  modulesEnabled?: boolean | undefined;
}): JSX.Element {
  const key = projectKey;
  const queryClient = useQueryClient();

  const [newName, setNewName] = useState('');
  const [status, setStatus] = useState('planned');
  const [startDate, setStartDate] = useState('');
  const [targetDate, setTargetDate] = useState('');
  const [description, setDescription] = useState('');
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Edit module state
  const [editingModule, setEditingModule] = useState<ProjectModuleItem | null>(null);
  const [editName, setEditName] = useState('');
  const [editStatus, setEditStatus] = useState('planned');
  const [editStartDate, setEditStartDate] = useState('');
  const [editTargetDate, setEditTargetDate] = useState('');
  const [editDesc, setEditDesc] = useState('');
  const [editErrorMsg, setEditErrorMsg] = useState<string | null>(null);

  const { data: projectData } = useQuery<{ capabilities?: string[]; modules_enabled?: boolean }>({
    queryKey: ['projects', key, 'detail'],
    queryFn: async () => {
      try {
        const res = await apiFetch('GET', '/api/v1/projects/{project_ref}' as never, {
          params: { project_ref: key },
        });
        if (
          res &&
          typeof res === 'object' &&
          'capabilities' in res &&
          Array.isArray(res.capabilities)
        ) {
          return res as { capabilities: string[]; modules_enabled?: boolean };
        }
      } catch {
        // fallback
      }
      return { capabilities: [] };
    },
    enabled: propCapabilities === undefined,
  });

  const capabilities = propCapabilities ?? projectData?.capabilities ?? [];
  const modulesEnabled =
    propModulesEnabled ??
    (propCapabilities !== undefined ? true : Boolean(projectData && projectData.modules_enabled !== false));
  const canCreate = capabilities.includes('EDIT') || capabilities.includes('ADMIN') || capabilities.includes('PROJECT_ADMIN');
  const canDelete = capabilities.includes('ADMIN') || capabilities.includes('PROJECT_ADMIN');

  const { data: modules = [], isLoading } = useQuery<ProjectModuleItem[]>({
    queryKey: ['projects', key, 'modules'],
    enabled: modulesEnabled,
    queryFn: async () => {
      const res = await apiFetch('GET', '/api/v1/projects/{project_ref}/modules' as never, {
        params: { project_ref: key },
      });
      const data = res as { items?: ProjectModuleItem[] } | ProjectModuleItem[];
      return Array.isArray(data) ? data : data.items ?? [];
    },
  });

  const createMutation = useMutation({
    mutationFn: async () => {
      setErrorMsg(null);
      if (startDate && targetDate && targetDate < startDate) {
        throw new Error('Target date cannot be earlier than start date.');
      }
      return await apiFetch('POST', '/api/v1/projects/{project_ref}/modules' as never, {
        params: { project_ref: key },
        body: {
          name: newName.trim(),
          status,
          ...(startDate ? { start_date: startDate } : {}),
          ...(targetDate ? { target_date: targetDate } : {}),
          ...(description.trim() ? { description_markdown: description.trim() } : {}),
        },
      });
    },
    onSuccess: (newMod: unknown) => {
      setNewName('');
      setStatus('planned');
      setStartDate('');
      setTargetDate('');
      setDescription('');
      if (newMod && typeof newMod === 'object' && 'id' in newMod) {
        queryClient.setQueryData<ProjectModuleItem[]>(['projects', key, 'modules'], (old = []) => [
          ...old,
          newMod as ProjectModuleItem,
        ]);
      }
      void queryClient.invalidateQueries({ queryKey: ['projects', key, 'modules'] });
    },
    onError: (err: unknown) => {
      setErrorMsg(formatDateOrderError(err instanceof Error ? err.message : 'Failed to create module'));
    },
  });

  const patchMutation = useMutation({
    mutationFn: async () => {
      if (!editingModule) return null;
      setEditErrorMsg(null);
      if (editStartDate && editTargetDate && editTargetDate < editStartDate) {
        throw new Error('Target date cannot be earlier than start date.');
      }
      return await apiFetch('PATCH', '/api/v1/modules/{module_id}' as never, {
        params: { module_id: editingModule.id },
        body: {
          name: editName.trim(),
          status: editStatus,
          start_date: editStartDate || null,
          target_date: editTargetDate || null,
          description_markdown: editDesc.trim() || null,
        },
      });
    },
    onSuccess: (updated: unknown) => {
      if (updated && typeof updated === 'object' && 'id' in updated) {
        queryClient.setQueryData<ProjectModuleItem[]>(['projects', key, 'modules'], (old = []) =>
          old.map((m) => (m.id === (updated as ProjectModuleItem).id ? (updated as ProjectModuleItem) : m))
        );
      }
      void queryClient.invalidateQueries({ queryKey: ['projects', key, 'modules'] });
      setEditingModule(null);
    },
    onError: (err: unknown) => {
      setEditErrorMsg(formatDateOrderError(err instanceof Error ? err.message : 'Failed to update module'));
    },
  });

  const deleteMutation = useMutation({
    mutationFn: async (moduleId: string) => {
      return await apiFetch('DELETE', '/api/v1/modules/{module_id}' as never, {
        params: { module_id: moduleId },
      });
    },
    onSuccess: (_data, moduleId) => {
      queryClient.setQueryData<ProjectModuleItem[]>(['projects', key, 'modules'], (old = []) =>
        old.filter((m) => m.id !== moduleId)
      );
      void queryClient.invalidateQueries({ queryKey: ['projects', key, 'modules'] });
    },
    onError: (err: unknown) => {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to delete module');
    },
  });

  const handleSubmit = (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (!newName.trim()) return;
    createMutation.mutate();
  };

  const handleEditSubmit = (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (!editName.trim()) return;
    patchMutation.mutate();
  };

  const openEditModal = (mod: ProjectModuleItem) => {
    setEditingModule(mod);
    setEditName(mod.name);
    setEditStatus(mod.status ?? 'planned');
    setEditStartDate(mod.start_date ?? '');
    setEditTargetDate(mod.target_date ?? '');
    setEditDesc(mod.description_markdown ?? '');
    setEditErrorMsg(null);
  };

  return (
    <section data-testid="project-modules-view" className="kb-workspace-section">
      <div className="kb-workspace-section-header">
        <h1>Modules ({key})</h1>
        <p>Feature modules and sub-project groupings for {key}.</p>
      </div>

      {canCreate && (
        <form onSubmit={handleSubmit} className="kb-modules-create-form" data-testid="create-module-form">
          <h2>Create New Module</h2>
          {errorMsg && (
            <div className="kb-modules-error" role="alert" data-testid="module-error-banner">
              {errorMsg}
            </div>
          )}
          <div className="kb-form-row">
            <div className="kb-form-field">
              <label htmlFor="new-module-name-input" className="kb-form-label">Module Name</label>
              <input
                id="new-module-name-input"
                type="text"
                className="kb-form-input"
                data-testid="new-module-name-input"
                placeholder="Module name..."
                value={newName}
                onChange={(e) => { setNewName(e.target.value); }}
                required
              />
            </div>
            <div className="kb-form-field">
              <label htmlFor="new-module-status-select" className="kb-form-label">Status</label>
              <select
                id="new-module-status-select"
                className="kb-form-input"
                data-testid="new-module-status-select"
                value={status}
                onChange={(e) => { setStatus(e.target.value); }}
              >
                <option value="planned">Planned (Default)</option>
                <option value="backlog">Backlog</option>
                <option value="in_progress">In Progress</option>
                <option value="paused">Paused</option>
                <option value="completed">Completed</option>
                <option value="cancelled">Cancelled</option>
              </select>
            </div>
            <details className="kb-modules-advanced-fields">
              <summary>+ Add dates &amp; description (optional)</summary>
              <div className="kb-form-row kb-modules-advanced-row">
                <div className="kb-form-field">
                  <label htmlFor="new-module-start-input" className="kb-form-label">Start Date</label>
                  <input
                    id="new-module-start-input"
                    type="date"
                    className="kb-form-input"
                    data-testid="new-module-start-input"
                    value={startDate}
                    onChange={(e) => { setStartDate(e.target.value); }}
                    title="Start date"
                  />
                </div>
                <div className="kb-form-field">
                  <label htmlFor="new-module-target-input" className="kb-form-label">Target Date</label>
                  <input
                    id="new-module-target-input"
                    type="date"
                    className="kb-form-input"
                    data-testid="new-module-target-input"
                    value={targetDate}
                    onChange={(e) => { setTargetDate(e.target.value); }}
                    title="Target date"
                  />
                </div>
                <div className="kb-form-field">
                  <label htmlFor="new-module-desc-input" className="kb-form-label">Description</label>
                  <input
                    id="new-module-desc-input"
                    type="text"
                    className="kb-form-input"
                    data-testid="new-module-desc-input"
                    placeholder="Description (optional)..."
                    value={description}
                    onChange={(e) => { setDescription(e.target.value); }}
                  />
                </div>
              </div>
            </details>
            <button
              type="submit"
              className="kb-btn-primary"
              data-testid="create-module-btn"
              disabled={createMutation.isPending || !newName.trim()}
            >
              {createMutation.isPending ? 'Creating...' : '+ Create Module'}
            </button>
          </div>
        </form>
      )}

      {/* Edit Module Modal */}
      {editingModule && (
        <div className="kb-modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="edit-module-modal-title">
          <div className="kb-modal" data-testid="edit-module-modal">
            <h2 id="edit-module-modal-title">Edit Module</h2>
            {editErrorMsg && (
              <div className="kb-modules-error" role="alert" data-testid="edit-module-error">
                {editErrorMsg}
              </div>
            )}
            <form onSubmit={handleEditSubmit}>
              <div className="kb-form-field kb-modal-field">
                <span className="kb-form-label">Module Name</span>
                <input
                  type="text"
                  className="kb-form-input"
                  data-testid="edit-module-name-input"
                  value={editName}
                  onChange={(e) => { setEditName(e.target.value); }}
                  required
                />
              </div>
              <div className="kb-form-field kb-modal-field">
                <span className="kb-form-label">Status</span>
                <select
                  className="kb-form-input"
                  data-testid="edit-module-status-select"
                  value={editStatus}
                  onChange={(e) => { setEditStatus(e.target.value); }}
                >
                  <option value="planned">Planned</option>
                  <option value="backlog">Backlog</option>
                  <option value="in_progress">In Progress</option>
                  <option value="paused">Paused</option>
                  <option value="completed">Completed</option>
                  <option value="cancelled">Cancelled</option>
                </select>
              </div>
              <div className="kb-form-field kb-modal-field">
                <span className="kb-form-label">Start Date</span>
                <input
                  type="date"
                  className="kb-form-input"
                  data-testid="edit-module-start-input"
                  value={editStartDate}
                  onChange={(e) => { setEditStartDate(e.target.value); }}
                />
              </div>
              <div className="kb-form-field kb-modal-field">
                <span className="kb-form-label">Target Date</span>
                <input
                  type="date"
                  className="kb-form-input"
                  data-testid="edit-module-target-input"
                  value={editTargetDate}
                  onChange={(e) => { setEditTargetDate(e.target.value); }}
                />
              </div>
              <div className="kb-form-field kb-modal-field--last">
                <span className="kb-form-label">Description</span>
                <input
                  type="text"
                  className="kb-form-input"
                  data-testid="edit-module-desc-input"
                  value={editDesc}
                  onChange={(e) => { setEditDesc(e.target.value); }}
                />
              </div>
              <div className="kb-modal-footer">
                <button
                  type="button"
                  className="kb-btn-secondary"
                  data-testid="cancel-edit-module-btn"
                  onClick={() => { setEditingModule(null); }}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="kb-btn-primary"
                  data-testid="save-edit-module-btn"
                  disabled={patchMutation.isPending || !editName.trim()}
                >
                  {patchMutation.isPending ? 'Saving...' : 'Save Changes'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      <div className="kb-modules-list-wrapper">
        {isLoading && <p>Loading modules...</p>}
        {!isLoading && modules.length === 0 && (
          <p className="kb-empty-text">No modules defined yet. Create your first module above.</p>
        )}
        <ul className="kb-modules-list" data-testid="modules-list">
          {modules.map((mod) => {
            const statusKey = mod.status?.toLowerCase().replace(/_/g, '-') ?? 'planned';
            return (
              <li key={mod.id} className="kb-module-item" data-testid={`module-item-${mod.id}`}>
                <div className="kb-module-info">
                  <strong>{mod.name}</strong>
                  <span
                    className={`kb-status-pill kb-status-pill--${statusKey}`}
                    data-testid={`module-status-${mod.id}`}
                  >
                    {formatStatusLabel(mod.status)}
                  </span>
                  <span
                    className="kb-module-dates"
                    data-testid={`module-dates-${mod.id}`}
                    aria-label={`Start: ${mod.start_date ?? 'TBD'}, Target: ${mod.target_date ?? 'TBD'}`}
                  >
                    {mod.start_date ?? 'TBD'} → {mod.target_date ?? 'TBD'}
                  </span>
                  {mod.description_markdown && (
                    <p className="kb-module-desc">{mod.description_markdown}</p>
                  )}
                </div>
                <div className="kb-module-actions">
                  <Link to={`/projects/${key}/issues?module=${mod.id}`} className="kb-inline-action-link">
                    View module work items &rarr;
                  </Link>
                  {canCreate && (
                    <button
                      type="button"
                      className="kb-btn-secondary"
                      data-testid={`edit-module-btn-${mod.id}`}
                      onClick={() => { openEditModal(mod); }}
                    >
                      Edit
                    </button>
                  )}
                  {canDelete && (
                    <button
                      type="button"
                      className="kb-btn-danger"
                      data-testid={`delete-module-btn-${mod.id}`}
                      onClick={() => { deleteMutation.mutate(mod.id); }}
                      disabled={deleteMutation.isPending}
                    >
                      Delete
                    </button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      </div>
    </section>
  );
}

export function ProjectModulesView({
  capabilities,
}: {
  capabilities?: string[] | undefined;
} = {}): JSX.Element {
  const { projectKey } = useParams<{ projectKey: string }>();
  const ctx = useContext(ProjectRouteContext);
  const key = projectKey ?? (ctx.projectKey || 'KAN');
  const client = useContext(QueryClientContext);
  if (!client) {
    return (
      <section data-testid="project-modules-view" className="kb-workspace-section">
        <h1>Modules ({key})</h1>
        <p>Feature modules and sub-project groupings for {key}.</p>
        <Link to={`/projects/${key}/issues`}>View module work items →</Link>
      </section>
    );
  }
  return (
    <ProjectModulesViewInner
      projectKey={key}
      capabilities={capabilities ?? (ctx.projectKey ? ctx.capabilities : undefined)}
      modulesEnabled={
        ctx.projectKey ? (ctx.projectLoaded !== false ? ctx.modulesEnabled : false) : undefined
      }
    />
  );
}

export function ProjectViewsRedirect(): JSX.Element {
  const { projectKey } = useParams<{ projectKey: string }>();
  const key = projectKey ?? 'KAN';
  return <Navigate to={`/projects/${key}/issues`} replace />;
}

export function IssueKeyRedirectRoute(): JSX.Element {
  const { issueKey } = useParams<{ issueKey: string }>();
  const navigate = useNavigate();

  const resolveQuery = useQuery({
    queryKey: ['resolve', 'issue', issueKey ?? ''],
    queryFn: async ({ signal }) => {
      const res = await fetch(
        `/api/v1/resolve?kind=issue&ref=${encodeURIComponent(issueKey ?? '')}`,
        {
          headers: { Accept: 'application/json' },
          credentials: 'same-origin',
          signal,
        },
      );
      if (!res.ok) {
        return { isNotFound: true };
      }
      return (await res.json()) as { canonical_key?: string; key?: string; isNotFound?: boolean };
    },
    enabled: Boolean(issueKey),
  });

  useEffect(() => {
    if (resolveQuery.data && !resolveQuery.data.isNotFound) {
      const canonicalKey = resolveQuery.data.canonical_key ?? resolveQuery.data.key;
      if (canonicalKey) {
        const projKey = canonicalKey.includes('-')
          ? canonicalKey.slice(0, canonicalKey.lastIndexOf('-'))
          : canonicalKey;
        void navigate(`/projects/${projKey}/issues/${canonicalKey}`, { replace: true });
      }
    }
  }, [resolveQuery.data, navigate]);

  if (!issueKey || resolveQuery.isError || resolveQuery.data?.isNotFound) {
    return <NotFoundView />;
  }

  return (
    <div data-testid="issue-key-resolving" className="kb-loading-state">
      Resolving issue {issueKey}...
    </div>
  );
}

export { ProjectSavedViewsView };

export function StandaloneStatusRoute(): JSX.Element {
  const navigate = useNavigate();
  return (
    <div data-testid="standalone-status-route">
      <StandaloneStatusPanel
        onClose={() => {
          void navigate('/');
        }}
      />
    </div>
  );
}

export function FullScreenIssueRoute(): JSX.Element {
  const { issueKey } = useParams<{ issueKey: string }>();
  const { data: issue } = useQuery<IssueDetail>({
    queryKey: qk.issue(issueKey ?? ''),
    queryFn: async () => {
      return (await apiClient.get(
        '/api/v1/issues/{issue_key}',
        { params: { issue_key: issueKey ?? '' } },
      )) as unknown as IssueDetail;
    },
    enabled: Boolean(issueKey),
  });

  useEffect(() => {
    if (issueKey) {
      const prevTitle = document.title;
      const cleanSummary = issue?.summary ? stripLeadingThumb(issue.summary) : '';
      document.title = formatDocumentTitle(cleanSummary ? [issueKey, cleanSummary] : [issueKey]);
      return () => {
        document.title = prevTitle;
      };
    }
  }, [issueKey, issue?.summary]);

  return <div data-testid="full-screen-route-anchor" />;
}

export function ProjectIssueDetailRoute(): JSX.Element {
  return <FullScreenIssueRoute />;
}

export function ProjectOverviewRoute(): JSX.Element {
  return <ProjectOverviewView />;
}

export function ProjectDocsRoute(): JSX.Element {
  return <DocsWorkspaceView />;
}

export function WorkspaceWikiRoute(): JSX.Element {
  return <DocsWorkspaceView scope="workspace" />;
}

export function WorkspaceDocPageRedirect(): JSX.Element {
  const { pageId = '' } = useParams<{ pageId: string }>();
  return <Navigate to={`/wiki/${encodeURIComponent(pageId)}`} replace />;
}

export function ProjectDocPageRoute(): JSX.Element {
  return <DocsWorkspaceView />;
}

export function DevStoryRoute(): JSX.Element {
  const loc = useLocation();
  if (!isStoryEnabled(import.meta.env.DEV, import.meta.env.VITE_ENABLE_STORY)) {
    return <NotFoundView />;
  }
  if (loc.pathname === '/__dev/tokens') return <TokenStory />;
  if (loc.pathname === '/__dev/emoji') return <EmojiStory />;
  if (loc.pathname === '/__dev/editor') return <EditorStory />;
  if (loc.pathname === '/__dev/media') return <MediaStory />;
  if (loc.pathname === '/__dev/realtime') return <RealtimeStory />;
  if (loc.pathname === '/__dev/drawer') return <DrawerStory />;
  if (loc.pathname === '/__dev/drawer-rail' || loc.pathname === '/__dev/rail') return <RailStory />;
  if (loc.pathname === '/__dev/drawer-actions') return <DrawerActionsStory />;
  if (loc.pathname === '/__dev/stickies') return <StickiesStory />;
  if (loc.pathname === '/__dev/icons') return <IconStory />;
  if (loc.pathname === '/__dev/entity') return <EntityStory />;
  return <NotFoundView />;
}

/**
 * Guards project route validation before mounting shell or issuing fetch calls.
 */
export function ProjectRouteContainer(): JSX.Element {
  const { projectKey, issueKey } = useParams<{
    projectKey?: string;
    issueKey?: string;
  }>();
  const queryClient = useQueryClient();

  const isValidProject = Boolean(projectKey && PROJECT_KEY_REGEX.test(projectKey));
  const isValidIssue = issueKey === undefined || ISSUE_KEY_REGEX.test(issueKey);

  interface ProjectRouteRecord {
    id?: string;
    identifier?: string;
    name?: string;
    icon_type?: EntityIconType;
    icon_emoji?: string | null;
    icon_url?: string | null;
    workspace_id?: string;
    workspace_name?: string;
    workspace_slug?: string;
    workspace_icon_type?: EntityIconType;
    workspace_icon_emoji?: string | null;
    workspace_icon_url?: string | null;
    modules_enabled?: boolean;
    feature_overrides?: Record<string, boolean> | null;
    effective_features?: Partial<ProjectEffectiveFeatures> | null;
    access_manifest?: AccessManifestData;
    capabilities?: string[];
    is_project_admin?: boolean;
    isNotFound?: boolean;
  }

  const projectQuery = useQuery<ProjectRouteRecord | null>({
    queryKey: qk.project(projectKey ?? ''),
    queryFn: async ({ signal }) => {
      const res = await fetch(`/api/v1/projects/${projectKey ?? ''}`, {
        headers: { Accept: 'application/json' },
        credentials: 'same-origin',
        signal,
      });
      if (!res.ok) {
        if (res.status === 404 || res.status === 403) {
          return { isNotFound: true };
        }
        return null;
      }
      return (await res.json()) as ProjectRouteRecord;
    },
    initialData: () => {
      if (!projectKey) return undefined;
      const cachedList = queryClient.getQueryData<
        ProjectRouteRecord[] | { items?: ProjectRouteRecord[] }
      >(qk.projects());
      const items = Array.isArray(cachedList) ? cachedList : cachedList?.items;
      return items?.find((p) => p.identifier === projectKey);
    },
    initialDataUpdatedAt: 0,
    placeholderData: keepPreviousData,
    enabled: isValidProject && isValidIssue,
    staleTime: 60000,
  });

  if (!isValidProject || !isValidIssue) {
    return <NotFoundView />;
  }

  const projectData = projectQuery.data;

  if (projectData?.isNotFound) {
    return <NotFoundView />;
  }

  const cachedWorkspaces = queryClient.getQueryData<
    { id?: string; is_current?: boolean; features?: Partial<Record<string, unknown>> | null }[]
  >(qk.workspaces());
  const matchedCachedWs = Array.isArray(cachedWorkspaces)
    ? ((projectData?.workspace_id
        ? cachedWorkspaces.find((w) => w.id === projectData.workspace_id)
        : undefined) ??
      cachedWorkspaces.find((w) => w.is_current) ??
      cachedWorkspaces[0])
    : undefined;

  const featureOverrides = normalizeProjectOverrides(projectData?.feature_overrides);
  const effectiveFeatures = computeEffectiveProjectFeatures({
    workspaceFeatures: matchedCachedWs?.features,
    featureOverrides,
    effectiveFeatures: projectData?.effective_features,
    modulesEnabled: projectData?.modules_enabled,
  });
  const modulesEnabled = effectiveFeatures.modules;
  const isMatchingProjectData = Boolean(
    projectData &&
      !projectData.isNotFound &&
      (!projectData.identifier || projectData.identifier === projectKey),
  );
  const projectName = (isMatchingProjectData ? projectData?.name : undefined) ?? 'kanban';
  const resolvedKey = (isMatchingProjectData ? projectData?.identifier : undefined) ?? projectKey ?? '';
  const capabilities = projectData?.capabilities ?? (projectData === null || projectData === undefined ? ['EDIT', 'ADMIN'] : []);
  const isProjectAdmin =
    projectData?.is_project_admin === true ||
    capabilities.includes('ADMIN') ||
    capabilities.includes('PROJECT_ADMIN');
  const projectLoaded =
    projectQuery.isFetched || Boolean(projectData && !projectData.isNotFound);

  return (
    <ProjectRouteContext.Provider
      value={{
        projectKey: resolvedKey,
        projectName,
        modulesEnabled,
        effectiveFeatures,
        featureOverrides,
        projectLoaded,
        capabilities,
        isProjectAdmin,
      }}
    >
      <RealtimeProvider>
        <AppShell
          projectKey={resolvedKey}
          projectId={projectData?.id}
          projectName={projectName}
          projectIconType={projectData?.icon_type}
          projectIconEmoji={projectData?.icon_emoji}
          projectIconUrl={projectData?.icon_url}
          activeProjectWorkspace={
            projectData && !projectData.isNotFound
              ? {
                  workspace_id: projectData.workspace_id,
                  workspace_name: projectData.workspace_name,
                  workspace_slug: projectData.workspace_slug,
                  workspace_icon_type: projectData.workspace_icon_type,
                  workspace_icon_emoji: projectData.workspace_icon_emoji,
                  workspace_icon_url: projectData.workspace_icon_url,
                }
              : null
          }
          modulesEnabled={modulesEnabled}
          effectiveFeatures={effectiveFeatures}
          accessManifest={projectData?.access_manifest}
        />
      </RealtimeProvider>
    </ProjectRouteContext.Provider>
  );
}

export function ProjectDefaultLandingRoute(): JSX.Element {
  const { projectKey, workspaceSlug } = useParams<{
    projectKey?: string;
    workspaceSlug?: string;
  }>();
  const ctx = useContext(ProjectRouteContext);
  if (ctx.projectLoaded === false) {
    return <div data-testid="project-landing-loading" className="kb-loading-state" />;
  }
  const resolvedKey =
    (ctx.projectKey.length > 0 ? ctx.projectKey : undefined) ?? projectKey ?? 'KAN';
  const target = getDefaultProjectRoute(resolvedKey, ctx.effectiveFeatures, workspaceSlug);
  return <Navigate to={target} replace />;
}

export function ProjectFeatureRouteGuard({
  feature,
  pendingTestId,
  children,
}: {
  feature: ProjectFeatureKey;
  pendingTestId?: string | undefined;
  children: React.ReactNode;
}): JSX.Element {
  const { projectKey, workspaceSlug } = useParams<{
    projectKey?: string;
    workspaceSlug?: string;
  }>();
  const ctx = useContext(ProjectRouteContext);
  if (pendingTestId && ctx.projectLoaded === false) {
    return <div data-testid={pendingTestId} className="kb-loading-state" />;
  }
  const isDisabled =
    ctx.effectiveFeatures?.[feature] === false ||
    (feature === 'modules' && !ctx.modulesEnabled);

  if (isDisabled) {
    const rawKey =
      (ctx.projectKey.length > 0 ? ctx.projectKey : undefined) ?? projectKey ?? 'KAN';
    const resolvedKey = encodeURIComponent(rawKey);
    const fallback = workspaceSlug
      ? `/w/${encodeURIComponent(workspaceSlug)}/p/${resolvedKey}/issues`
      : `/projects/${resolvedKey}/issues`;
    return (
      <Navigate
        to={fallback}
        replace
        state={{ featureDisabledNotice: PROJECT_VIEW_DISABLED_NOTICE }}
      />
    );
  }
  return <>{children}</>;
}

export function ProjectLayoutFeatureRoute({
  layout,
}: {
  layout: ProjectLayoutFeatureKey;
}): JSX.Element {
  return (
    <ProjectFeatureRouteGuard feature={layout} pendingTestId="route-placeholder">
      <ProjectIssuesRoute forcedLayout={layout} />
    </ProjectFeatureRouteGuard>
  );
}

export function WorkspaceFeatureRouteGuard({
  feature,
  pendingTestId,
  children,
}: {
  feature: WorkspaceScopedFeatureKey;
  pendingTestId?: string | undefined;
  children: React.ReactNode;
}): JSX.Element {
  const { features, isLoaded } = useCurrentWorkspaceFeatures();
  if (pendingTestId && !isLoaded) {
    return <div data-testid={pendingTestId} className="kb-loading-state" />;
  }
  if (!features[feature]) {
    return (
      <Navigate
        to="/"
        replace
        state={{ featureDisabledNotice: WORKSPACE_VIEW_DISABLED_NOTICE }}
      />
    );
  }
  return <>{children}</>;
}

export function AdminRouteGuard({ children }: { children?: React.ReactNode } = {}): JSX.Element {
  const { data: user, isLoading } = useQuery<{
    is_server_admin?: boolean;
    is_workspace_admin?: boolean;
    workspace_role?: string;
    aal_level?: number | string;
    auth_aal?: string;
  } | null>({
    queryKey: qk.me(),
    queryFn: async () => {
      try {
        return (await apiFetch('GET', '/api/v1/auth/me'));
      } catch {
        return null;
      }
    },
    staleTime: 60000,
  });

  if (isLoading) {
    return <div data-testid="admin-guard-loading" className="kb-loading-state" />;
  }

  const isServerAdmin = Boolean(user?.is_server_admin);
  const isWorkspaceAdmin =
    Boolean(user?.is_workspace_admin) || user?.workspace_role === 'WORKSPACE_ADMIN';

  if (!isServerAdmin && !isWorkspaceAdmin) {
    return <NotFoundView />;
  }

  return <>{children ?? <Outlet />}</>;
}

export function DraftsWorkspaceRouteGuard(): JSX.Element {
  const { data: user, isLoading } = useQuery<{
    workspace_role?: string;
  } | null>({
    queryKey: qk.me(),
    queryFn: async () => {
      try {
        return (await apiFetch('GET', '/api/v1/auth/me'));
      } catch {
        return null;
      }
    },
    staleTime: 60000,
  });

  if (isLoading) {
    return <div data-testid="drafts-guard-loading" className="kb-loading-state" />;
  }

  const isViewer = user?.workspace_role === 'VIEWER' || user?.workspace_role === 'WORKSPACE_GUEST';
  if (isViewer) {
    return <NotFoundView />;
  }

  return <DraftsWorkspaceView />;
}

/**
 * Enforces active session verification before rendering RFC 8628 device activation UI.
 */
export function DeviceActivationRouteGuard({
  children,
}: { children?: React.ReactNode } = {}): JSX.Element {
  const sessionGuard = useSessionGuard({ enabled: true, requireSession: true });
  const isAuthorized =
    sessionGuard.status === 'authenticated' &&
    sessionGuard.authenticated !== false &&
    !sessionGuard.mfaPending &&
    sessionGuard.initialized !== false;

  if (!isAuthorized) {
    return (
      <main
        id="main"
        tabIndex={-1}
        className="kb-device-activate-layout"
        data-testid="device-activate-session-guard"
      >
        <div className="kb-device-activate-card">
          <p className="kb-device-activate-subtitle">Verifying your authenticated session...</p>
        </div>
      </main>
    );
  }

  return <>{children ?? <Outlet />}</>;
}

export function RootShellLayout(): JSX.Element {
  return (
    <RealtimeProvider>
      <AppShell projectKey={undefined} projectId={undefined} />
    </RealtimeProvider>
  );
}

export function ProjectSettingsTabRedirect({ tab }: { tab: string }): JSX.Element {
  const { projectKey, workspaceSlug } = useParams<{
    projectKey?: string;
    workspaceSlug?: string;
  }>();
  const [searchParams] = useSearchParams();
  const nextParams = new URLSearchParams(searchParams);
  nextParams.set('tab', tab);
  const resolvedKey = encodeURIComponent(projectKey ?? 'KAN');
  const basePath = workspaceSlug
    ? `/w/${encodeURIComponent(workspaceSlug)}/p/${resolvedKey}/settings`
    : `/projects/${resolvedKey}/settings`;
  return <Navigate to={`${basePath}?${nextParams.toString()}`} replace />;
}

export function ProjectMcpRedirect(): JSX.Element {
  return <ProjectSettingsTabRedirect tab="mcp" />;
}

export function WorkspaceMcpRedirect(): JSX.Element {
  const [searchParams] = useSearchParams();
  const nextParams = new URLSearchParams(searchParams);
  if (!nextParams.has('scope')) {
    nextParams.set('scope', 'workspace');
  }
  return <Navigate to={`/settings/mcp?${nextParams.toString()}`} replace />;
}

export function AdminMcpRedirect(): JSX.Element {
  const [searchParams] = useSearchParams();
  const nextParams = new URLSearchParams(searchParams);
  const qs = nextParams.toString();
  return <Navigate to={`/admin/mcp${qs ? `?${qs}` : ''}`} replace />;
}

export function AdminAiRedirect(): JSX.Element {
  const [searchParams] = useSearchParams();
  const nextParams = new URLSearchParams(searchParams);
  const qs = nextParams.toString();
  return <Navigate to={`/workspaces/settings/ai${qs ? `?${qs}` : ''}`} replace />;
}

export function AdminAgentsRedirect(): JSX.Element {
  const [searchParams] = useSearchParams();
  const nextParams = new URLSearchParams(searchParams);
  const qs = nextParams.toString();
  return <Navigate to={`/workspaces/settings/agents${qs ? `?${qs}` : ''}`} replace />;
}

export function WorkspaceAiRedirect(): JSX.Element {
  const [searchParams] = useSearchParams();
  const nextParams = new URLSearchParams(searchParams);
  const qs = nextParams.toString();
  return <Navigate to={`/workspaces/settings/ai${qs ? `?${qs}` : ''}`} replace />;
}

const projectRouteChildren: RouteObject[] = [
  {
    index: true,
    element: <ProjectDefaultLandingRoute />,
  },
  {
    path: 'issues',
    element: <ProjectIssuesRoute />,
  },
  {
    path: 'issues/:issueKey',
    element: <ProjectIssueDetailRoute />,
  },
  {
    path: 'board',
    element: <ProjectLayoutFeatureRoute layout="board" />,
  },
  {
    path: 'table',
    element: <ProjectLayoutFeatureRoute layout="table" />,
  },
  {
    path: 'calendar',
    element: <ProjectLayoutFeatureRoute layout="calendar" />,
  },
  {
    path: 'timeline',
    element: <ProjectLayoutFeatureRoute layout="timeline" />,
  },
  {
    path: 'cycles',
    element: (
      <ProjectFeatureRouteGuard feature="cycles">
        <ProjectCyclesView />
      </ProjectFeatureRouteGuard>
    ),
  },
  {
    path: 'analytics',
    element: (
      <ProjectFeatureRouteGuard feature="analytics" pendingTestId="flow-analytics-page">
        <FlowAnalyticsPage />
      </ProjectFeatureRouteGuard>
    ),
  },
  {
    path: 'modules',
    element: (
      <ProjectFeatureRouteGuard feature="modules">
        <ProjectModulesView />
      </ProjectFeatureRouteGuard>
    ),
  },
  {
    path: 'views',
    element: (
      <ProjectFeatureRouteGuard feature="saved_views" pendingTestId="project-views-view">
        <ProjectSavedViewsView />
      </ProjectFeatureRouteGuard>
    ),
  },
  {
    path: 'overview',
    element: (
      <ProjectFeatureRouteGuard feature="project_stickies" pendingTestId="project-overview-page">
        <ProjectOverviewRoute />
      </ProjectFeatureRouteGuard>
    ),
  },
  {
    path: 'stickies',
    element: (
      <ProjectFeatureRouteGuard feature="project_stickies" pendingTestId="project-overview-page">
        <ProjectOverviewRoute />
      </ProjectFeatureRouteGuard>
    ),
  },
  {
    path: 'docs',
    element: (
      <ProjectFeatureRouteGuard feature="project_docs" pendingTestId="docs-workspace-view">
        <ProjectDocsRoute />
      </ProjectFeatureRouteGuard>
    ),
  },
  {
    path: 'docs/:pageId',
    element: (
      <ProjectFeatureRouteGuard feature="project_docs" pendingTestId="docs-workspace-view">
        <ProjectDocPageRoute />
      </ProjectFeatureRouteGuard>
    ),
  },
  {
    path: 'settings/mcp',
    element: <ProjectMcpRedirect />,
  },
  {
    path: 'settings/custom-fields',
    element: <ProjectSettingsTabRedirect tab="custom-fields" />,
  },
  {
    path: 'settings/workflows',
    element: <ProjectSettingsTabRedirect tab="workflows" />,
  },
  {
    path: 'settings',
    element: <ProjectSettingsPage />,
  },
];

/**
 * Builds the application route table, gating `__dev/*` story routes strictly to dev/story builds.
 */
export function buildAppRoutes(
  storyEnabled: boolean = isStoryEnabled(
    import.meta.env.DEV,
    import.meta.env.VITE_ENABLE_STORY,
  ),
): RouteObject[] {
  return [
    {
      path: '/',
      errorElement: <RouteErrorBoundary />,
      children: [
      {
        path: 'projects/:projectKey',
        element: <ProjectRouteContainer />,
        children: projectRouteChildren,
      },
      {
        path: 'w/:workspaceSlug/p/:projectKey',
        element: <ProjectRouteContainer />,
        children: projectRouteChildren,
      },
      {
        path: 'issues/:issueKey',
        element: <IssueKeyRedirectRoute />,
      },
      {
        path: 'activate',
        element: (
          <DeviceActivationRouteGuard>
            <DeviceActivatePage />
          </DeviceActivationRouteGuard>
        ),
      },
      {
        path: 'oauth/device',
        element: (
          <DeviceActivationRouteGuard>
            <DeviceActivatePage />
          </DeviceActivationRouteGuard>
        ),
      },
      {
        path: 'login',
        element: <LoginPage />,
      },
      {
        path: 'setup',
        element: <SetupClaimPage />,
      },
      {
        path: 'docs',
        element: <DocsCenterPage />,
      },
      {
        path: 'docs/:slug',
        element: <DocsCenterPage />,
      },
      {
        path: 'help',
        element: <DocsCenterPage />,
      },
      {
        path: 'help/:slug',
        element: <DocsCenterPage />,
      },
      {
        path: 'share/:token',
        element: <PublicShareShellRoute />,
      },
      {
        path: 'share/:token/*',
        element: <PublicShareShellRoute />,
      },
      ...(storyEnabled
        ? [
            {
              path: '__dev/*',
              element: <DevStoryRoute />,
            },
          ]
        : []),
      {
        element: <RootShellLayout />,
        children: [
          {
            index: true,
            element: <WorkspaceHomeView />,
          },
          {
            path: 'drafts',
            element: (
              <WorkspaceFeatureRouteGuard feature="drafts">
                <DraftsWorkspaceRouteGuard />
              </WorkspaceFeatureRouteGuard>
            ),
          },
          {
            path: 'your-work',
            element: <YourWorkView />,
          },
          {
            path: 'stickies',
            element: (
              <WorkspaceFeatureRouteGuard
                feature="workspace_stickies"
                pendingTestId="workspace-stickies-page"
              >
                <WorkspaceStickiesView />
              </WorkspaceFeatureRouteGuard>
            ),
          },
          {
            path: 'wiki',
            element: (
              <WorkspaceFeatureRouteGuard
                feature="workspace_wiki"
                pendingTestId="docs-workspace-view"
              >
                <WorkspaceWikiRoute />
              </WorkspaceFeatureRouteGuard>
            ),
          },
          {
            path: 'wiki/:pageId',
            element: (
              <WorkspaceFeatureRouteGuard
                feature="workspace_wiki"
                pendingTestId="docs-workspace-view"
              >
                <WorkspaceWikiRoute />
              </WorkspaceFeatureRouteGuard>
            ),
          },
          {
            path: 'workspace/docs',
            element: <Navigate to="/wiki" replace />,
          },
          {
            path: 'workspace/docs/:pageId',
            element: <WorkspaceDocPageRedirect />,
          },
          {
            path: 'settings/profile',
            element: <PersonalSettingsPage />,
          },
          {
            path: 'about',
            element: <AboutPage />,
          },
          {
            path: 'settings/about',
            element: <Navigate to="/about" replace />,
          },
          {
            path: 'settings/mcp',
            element: <McpAccessStudio />,
          },
          {
            path: 'settings/mcp-keys',
            element: <Navigate to="/settings/mcp" replace />,
          },
          {
            path: 'settings/workspace',
            element: <WorkspaceSettingsPage />,
          },
          {
            path: 'settings/workspace/mcp',
            element: <WorkspaceMcpRedirect />,
          },
          {
            path: 'settings/workspace/ai',
            element: (
              <AdminRouteGuard>
                <AiStudioPage showSubnav={false} />
              </AdminRouteGuard>
            ),
          },
          {
            path: 'settings/workspace/agents',
            element: (
              <AdminRouteGuard>
                <AgentStudioPage />
              </AdminRouteGuard>
            ),
          },
          {
            path: 'workspaces/settings',
            element: <WorkspaceSettingsPage />,
          },
          {
            path: 'workspaces/settings/mcp',
            element: <WorkspaceMcpRedirect />,
          },
          {
            path: 'workspaces/settings/ai',
            element: (
              <AdminRouteGuard>
                <AiStudioPage showSubnav={false} />
              </AdminRouteGuard>
            ),
          },
          {
            path: 'workspaces/settings/agents',
            element: (
              <AdminRouteGuard>
                <AgentStudioPage />
              </AdminRouteGuard>
            ),
          },
          {
            path: 'admin',
            element: <AdminRouteGuard />,
            children: [
              {
                path: 'link-auditor',
                element: <AdminDiagnosticsStudio defaultTab="links" />,
              },
              {
                path: 'diagnostics',
                element: <AdminDiagnosticsStudio defaultTab="health" />,
              },
              {
                path: 'lemmas',
                element: <AdminDiagnosticsStudio defaultTab="lemmas" />,
              },
              {
                path: 'mcp',
                element: <McpAccessStudio tier="global" />,
              },
              {
                path: 'mcp-keys',
                element: <Navigate to="/admin/mcp" replace />,
              },
              {
                path: 'oauth',
                element: <OAuthClientGovernanceStudio />,
              },
              {
                path: 'oauth-clients',
                element: <Navigate to="/admin/oauth" replace />,
              },
              {
                path: 'imports',
                element: <PlaneImportStudio />,
              },
              {
                path: 'auth',
                element: <AuthStudioPage />,
              },
              {
                path: 'ai',
                element: <AdminAiRedirect />,
              },
              {
                path: 'agents',
                element: <AdminAgentsRedirect />,
              },
              {
                path: 'workflows',
                element: <DefaultWorkflowHooksStudio scopeKind="system" />,
              },
              {
                path: 'agent-runners',
                element: <RunnerStudioPage />,
              },
              {
                path: 'standalone',
                element: <StandaloneStatusRoute />,
              },
              {
                path: '*',
                element: <NotFoundView />,
              },
            ],
          },
          {
            path: '*',
            element: <NotFoundView />,
          },
        ],
      },
    ],
  },
  ];
}

export const appRoutes: RouteObject[] = buildAppRoutes();

export function createAppRouter(
  initialEntries?: string[],
  storyEnabled: boolean = isStoryEnabled(
    import.meta.env.DEV,
    import.meta.env.VITE_ENABLE_STORY,
  ),
): ReturnType<typeof createBrowserRouter | typeof createMemoryRouter> {
  const routes = buildAppRoutes(storyEnabled);
  if (initialEntries && initialEntries.length > 0) {
    return createMemoryRouter(routes, { initialEntries });
  }
  return createBrowserRouter(routes);
}

/**
 * Legacy helper kept for API surface compatibility; `/projects/:projectKey/issues`
 * now routes directly through `AppShell` -> `ProjectIssuesRoute`.
 */
export function AppRoutes(): JSX.Element | null {
  return null;
}
