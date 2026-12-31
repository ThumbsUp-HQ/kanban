/**
 * Topbar Component (KB-P3-34, S6.3, KANBA-167, KANBA-186, KANBA-187, KANBA-188).
 * 52px calm header with breadcrumb, Cmd+K trigger, emoji pills, layout switcher,
 * and avatar menu with Theme selector, Settings/Admin navigation links, and Log out.
 * Enforces keyboard accessibility (Escape, ArrowDown/ArrowUp, focus return) and
 * gates admin navigation on `is_server_admin`.
 */

import React, {
  useEffect,
  useRef,
  useState,
  type JSX,
} from 'react';
import { Link, useLocation, useNavigate } from 'react-router';
import { useQueryClient } from '@tanstack/react-query';
import { qk } from '../api/queryKeys';
import { Breadcrumb, type BreadcrumbProjectItem } from './Breadcrumb';
import { HeaderPills, type AccessManifestData } from './HeaderPills';
import { LayoutSwitcher } from './LayoutSwitcher';
import { useProjectRouteContext } from './ProjectRouteContext';
import type { ProjectEffectiveFeatures } from '../features/feature-toggles/featureToggles';
import { NotificationsBell } from '../features/notifications/NotificationsBell';
import { useTheme, type Theme } from '../theme/ThemeProvider';
import { type SystemStatus } from './useSystemStatus';
import { apiFetch, setCsrfToken } from '../api/client';
import type { EntityIconType } from '../components/entity/EntityAvatar';
import { UserAvatar } from '../components/user/UserAvatar';
import { isTopLevelOverlayOpen } from '../hooks/useBackdropDismiss';
import { useOutsideClickDismiss } from '../hooks/useOutsideClickDismiss';
import { getModKeyLabel } from './shortcuts';
import { useSilentAchievementUnreadCount } from '../features/achievements/silentUnreadStore';
import './Topbar.css';

export interface TopbarUser {
  id?: string | null;
  display_name?: string | null;
  email?: string | null;
  avatar_url?: string | null;
  handle?: string | null;
  is_server_admin?: boolean;
  is_workspace_admin?: boolean;
  workspace_role?: string | null;
  workspace_capabilities?: string[] | null;
  workspace_permissions?: string[] | null | undefined;
}

export function resolveDisplayHandle(user?: TopbarUser | null): string {
  if (!user) return '';
  const rawHandle = user.handle?.trim();
  const isUuid = (val: string) =>
    /^[0-9a-f]{8}(-[0-9a-f]{4}){0,3}(-[0-9a-f]{4,12})?$/i.test(val.replace(/^@+/, ''));

  if (rawHandle && !isUuid(rawHandle)) {
    const clean = rawHandle.replace(/^@+/, '');
    return clean ? `@${clean}` : '@user';
  }

  // Derive from display_name or email, avoiding raw UUID leaks
  if (user.display_name && !isUuid(user.display_name)) {
    const slug = user.display_name
      .toLowerCase()
      .trim()
      .replace(/\s+/g, '.')
      .replace(/[^a-z0-9._-]/g, '');
    if (slug) return `@${slug}`;
  }

  if (user.email) {
    const parts = user.email.split('@');
    const emailPrefix = parts[0]?.trim();
    if (emailPrefix && !isUuid(emailPrefix)) return `@${emailPrefix}`;
  }

  if (user.id && !isUuid(user.id)) return `@${user.id}`;
  return '@user';
}

export interface TopbarProps {
  isSidebarOpen?: boolean | undefined;
  isSidebarCollapsed?: boolean | undefined;
  onToggleSidebar?: (() => void) | undefined;
  onToggleCollapse?: (() => void) | undefined;
  onOpenPalette?: (() => void) | undefined;
  workspaceName?: string | undefined;
  workspaceIconType?: EntityIconType | null | undefined;
  workspaceIconEmoji?: string | null | undefined;
  workspaceIconUrl?: string | null | undefined;
  projectKey?: string | undefined;
  projectId?: string | undefined;
  projectName?: string | undefined;
  projectIconType?: EntityIconType | null | undefined;
  projectIconEmoji?: string | null | undefined;
  projectIconUrl?: string | null | undefined;
  projects?: readonly BreadcrumbProjectItem[] | undefined;
  projectsHasMore?: boolean | undefined;
  onCreateProject?: (() => void) | undefined;
  currentSection?: string | undefined;
  issueCount?: number | null | undefined;
  showLayoutSwitcher?: boolean | undefined;
  effectiveFeatures?: Partial<ProjectEffectiveFeatures> | null | undefined;
  canCreateIssue?: boolean | undefined;
  onCreateIssue?: (() => void) | undefined;
  accessManifest?: AccessManifestData | null | undefined;
  systemStatus?: SystemStatus | null | undefined;
  user?: TopbarUser | null | undefined;
  hamburgerButtonRef?: React.RefObject<HTMLButtonElement | null> | undefined;
}

const PROJECT_KEY_REGEX = /^[A-Z][A-Z0-9]{1,9}$/;

const THEME_OPTIONS: readonly { id: Theme; label: string; icon: string }[] = [
  { id: 'light', label: 'Light', icon: '☀️' },
  { id: 'dark', label: 'Dark', icon: '🌙' },
  { id: 'system', label: 'System', icon: '💻' },
] as const;

export function Topbar({
  isSidebarOpen = true,
  isSidebarCollapsed = false,
  onToggleSidebar,
  onToggleCollapse,
  onOpenPalette,
  workspaceName,
  workspaceIconType,
  workspaceIconEmoji,
  workspaceIconUrl,
  projectKey,
  projectId,
  projectName,
  projectIconType,
  projectIconEmoji,
  projectIconUrl,
  projects,
  projectsHasMore,
  onCreateProject,
  currentSection = 'Work Items',
  issueCount,
  showLayoutSwitcher: showLayoutOverride,
  effectiveFeatures: effectiveFeaturesProp,
  canCreateIssue: canCreateIssueProp,
  onCreateIssue,
  accessManifest,
  systemStatus,
  user,
  hamburgerButtonRef,
}: TopbarProps): JSX.Element {
  const loc = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const projectCtx = useProjectRouteContext();
  const locationPathname = loc.pathname;
  const isHomeRoute = locationPathname === '/' || locationPathname === '';

  const isLayoutAliasRoute =
    /^(?:\/projects|\/w\/[^/]+\/p)\/[^/]+\/(?:board|table|calendar|timeline)\/?$/.test(
      locationPathname,
    );
  const isIssuesRoute =
    showLayoutOverride ??
    (isLayoutAliasRoute ||
      (locationPathname.includes('/issues') &&
        !/\/issues\/[A-Z0-9]+-[0-9]+/.exec(locationPathname)));
  const resolvedFeatures = effectiveFeaturesProp ?? projectCtx.effectiveFeatures;
  const hasOptionalLayoutsEnabled = resolvedFeatures
    ? resolvedFeatures.board !== false ||
      resolvedFeatures.table !== false ||
      resolvedFeatures.calendar !== false ||
      resolvedFeatures.timeline !== false
    : true;
  const modKeyLabel = getModKeyLabel();

  const [avatarMenuOpen, setAvatarMenuOpen] = useState(false);
  const [failedAvatarUrl, setFailedAvatarUrl] = useState<string | null>(null);
  const silentUnreadCount = useSilentAchievementUnreadCount();
  const isAvatarBroken = Boolean(user?.avatar_url && failedAvatarUrl === user.avatar_url);
  const avatarRef = useRef<HTMLDivElement>(null);
  const avatarButtonRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const themeContext = useTheme();

  useEffect(() => {
    const handleStatusChanged = (): void => {
      void queryClient.invalidateQueries({ queryKey: qk.systemStatus() });
      void queryClient.invalidateQueries({ queryKey: ['system', 'status'] });
    };
    window.addEventListener('kb:system-status-changed', handleStatusChanged);
    return () => {
      window.removeEventListener('kb:system-status-changed', handleStatusChanged);
    };
  }, [queryClient]);

  // Close avatar menu on outside click or Escape
  useOutsideClickDismiss({
    isOpen: avatarMenuOpen,
    refs: [avatarRef],
    onDismiss: () => {
      setAvatarMenuOpen(false);
    },
    shouldIgnoreTarget: () => isTopLevelOverlayOpen(),
  });

  useEffect(() => {
    if (!avatarMenuOpen) return;
    const handleGlobalKeyDown = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') {
        e.preventDefault();
        setAvatarMenuOpen(false);
        avatarButtonRef.current?.focus();
      }
    };
    window.addEventListener('keydown', handleGlobalKeyDown);
    return () => {
      window.removeEventListener('keydown', handleGlobalKeyDown);
    };
  }, [avatarMenuOpen]);

  // Handle keyboard navigation within the menu
  const handleMenuKeyDown = (e: React.KeyboardEvent): void => {
    if (e.key === 'Escape') {
      e.preventDefault();
      setAvatarMenuOpen(false);
      avatarButtonRef.current?.focus();
      return;
    }

    if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Home' || e.key === 'End') {
      e.preventDefault();
      if (!menuRef.current) return;
      const focusable = Array.from(
        menuRef.current.querySelectorAll<HTMLElement>(
          'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])',
        ),
      );
      if (focusable.length === 0) return;
      if (e.key === 'Home') {
        focusable[0]?.focus();
        return;
      }
      if (e.key === 'End') {
        focusable[focusable.length - 1]?.focus();
        return;
      }
      const currentIndex = focusable.indexOf(document.activeElement as HTMLElement);
      let nextIndex = 0;
      if (e.key === 'ArrowDown') {
        nextIndex = currentIndex >= 0 && currentIndex < focusable.length - 1 ? currentIndex + 1 : 0;
      } else {
        nextIndex = currentIndex > 0 ? currentIndex - 1 : focusable.length - 1;
      }
      focusable[nextIndex]?.focus();
    }
  };

  useEffect(() => {
    if (typeof window === 'undefined') {
      return undefined;
    }
    const handleAuthTeardown = (): void => {
      setCsrfToken(null);
      queryClient.clear();
    };
    window.addEventListener('kb:auth-logout', handleAuthTeardown);
    window.addEventListener('kb:auth-unauthorized', handleAuthTeardown);
    return () => {
      window.removeEventListener('kb:auth-logout', handleAuthTeardown);
      window.removeEventListener('kb:auth-unauthorized', handleAuthTeardown);
    };
  }, [queryClient]);

  const handleLogout = async (): Promise<void> => {
    try {
      await apiFetch('POST', '/api/v1/auth/logout');
    } catch {
      // Proceed to client teardown and login redirect even if network request fails
    } finally {
      setCsrfToken(null);
      queryClient.clear();
      setAvatarMenuOpen(false);
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('kb:auth-logout'));
        window.location.assign('/login?logged_out=1');
      }
    }
  };

  const activeTheme = themeContext.theme;

  const isServerAdmin = Boolean(user?.is_server_admin);
  const isWorkspaceAdmin = Boolean(
    user?.is_workspace_admin === true ||
      (user?.is_workspace_admin === undefined && user?.is_server_admin === true) ||
      user?.workspace_capabilities?.includes('ADMIN'),
  );
  const canCreateProject = Boolean(
    user?.is_workspace_admin === true ||
      user?.is_server_admin === true ||
      user?.workspace_capabilities?.includes('ADMIN'),
  );
  const isViewerOrGuest =
    user?.workspace_role === 'VIEWER' || user?.workspace_role === 'WORKSPACE_GUEST';
  const hasRestrictedWorkspaceCaps =
    Array.isArray(user?.workspace_capabilities) &&
    user.workspace_capabilities.length > 0 &&
    !user.workspace_capabilities.includes('EDIT') &&
    !user.workspace_capabilities.includes('ADMIN') &&
    !user.is_workspace_admin &&
    !user.is_server_admin;
  const canCreateIssue =
    canCreateIssueProp !== false && !isViewerOrGuest && !hasRestrictedWorkspaceCaps;

  const handleTopbarCreateIssue = (): void => {
    onCreateIssue?.();
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('kb:create-issue', { bubbles: true }));
    }
    const targetKey =
      projectKey && PROJECT_KEY_REGEX.test(projectKey)
        ? projectKey
        : projects?.find((p) => PROJECT_KEY_REGEX.test(p.identifier))?.identifier;
    if (!targetKey) {
      return;
    }
    const issuesPath = `/projects/${targetKey}/issues`;
    const isOnTargetIssuesRoute =
      locationPathname === issuesPath ||
      locationPathname === `${issuesPath}/` ||
      new RegExp(`^/w/[^/]+/p/${targetKey}/issues/?$`).test(locationPathname);
    if (!isOnTargetIssuesRoute) {
      void navigate(`/projects/${encodeURIComponent(targetKey)}/issues?create=1`);
    }
  };

  return (
    <header className="kb-topbar topbar">
      {/* Left: Hamburger (<=1279px) & Breadcrumb (with contracted [icon] / expand trigger) */}
      <div className="kb-topbar-left">
        <button
          ref={hamburgerButtonRef}
          type="button"
          className="kb-topbar-hamburger"
          aria-label="Open navigation"
          aria-expanded={isSidebarOpen}
          onClick={onToggleSidebar}
        >
          ☰
        </button>
        <Breadcrumb
          workspaceName={workspaceName}
          workspaceIconType={workspaceIconType}
          workspaceIconEmoji={workspaceIconEmoji}
          workspaceIconUrl={workspaceIconUrl}
          isSidebarCollapsed={isSidebarCollapsed}
          onExpandSidebar={onToggleCollapse}
          projectKey={projectKey}
          projectName={projectName}
          projectIconType={projectIconType}
          projectIconEmoji={projectIconEmoji}
          projectIconUrl={projectIconUrl}
          projectBoardEnabled={resolvedFeatures?.board !== false}
          projects={projects}
          projectsHasMore={projectsHasMore}
          canCreateProject={canCreateProject}
          onCreateProject={onCreateProject}
          currentSection={currentSection}
          hideCurrentSection={Boolean(isIssuesRoute && projectKey)}
          issueCount={issueCount}
        />
      </div>

      {/* Left-adjacent: Layout Switcher Views (hidden when only Issues remains enabled) */}
      {isIssuesRoute && hasOptionalLayoutsEnabled && (
        <div className="kb-topbar-views">
          <LayoutSwitcher effectiveFeatures={resolvedFeatures} />
        </div>
      )}

      {/* Primary Action: + New Work Item (hidden on / where Home already renders it) */}
      {canCreateIssue && !isHomeRoute && (
        <button
          type="button"
          className="kb-topbar-new-issue-btn"
          data-testid="topbar-new-issue-btn"
          aria-label="New Work Item"
          onClick={handleTopbarCreateIssue}
        >
          <span className="kb-topbar-new-issue-plus" aria-hidden="true">
            +
          </span>
          <span className="kb-topbar-new-issue-label">New Work Item</span>
        </button>
      )}

      {/* Flexible Spacer */}
      <div className="kb-topbar-spacer" aria-hidden="true" />

      {/* Right: Runtime Alerts, System Search, Notifications Bell & Me-Menu */}
      <div className="kb-topbar-right topbar__right">
        <HeaderPills
          projectId={projectId ?? projectKey}
          projectKey={projectKey}
          projectName={projectName}
          isProjectAdmin={projectCtx.isProjectAdmin || isWorkspaceAdmin || isServerAdmin}
          accessManifest={accessManifest}
          systemStatus={systemStatus}
        />

        <div className="kb-topbar-search topbar__search">
          <button
            type="button"
            className="kb-search-trigger"
            data-testid="topbar-system-search-trigger"
            aria-label={`System Search (${modKeyLabel})`}
            aria-keyshortcuts="Control+K Meta+K"
            onClick={onOpenPalette}
          >
            <span className="kb-search-trigger-content">
              <span aria-hidden="true">🔍</span>
              <span className="kb-search-trigger-text">System Search</span>
            </span>
            <kbd className="kb-search-kbd">{modKeyLabel}</kbd>
          </button>
        </div>

        <NotificationsBell />

        <div ref={avatarRef} className="kb-avatar-wrapper">
          <button
            ref={avatarButtonRef}
            type="button"
            className="kb-avatar-button"
            data-testid="topbar-avatar-button"
            aria-label="User profile and settings"
            aria-haspopup="menu"
            aria-expanded={avatarMenuOpen}
            onClick={() => {
              setAvatarMenuOpen(!avatarMenuOpen);
            }}
          >
            <UserAvatar
              size="lg"
              avatarUrl={user?.avatar_url}
              displayName={user?.display_name}
              handle={user?.handle}
              email={user?.email}
              principalId={user?.id}
              broken={isAvatarBroken}
              imgTestId="topbar-avatar-img"
              fallbackTestId="topbar-avatar-initial"
              onImageError={(url) => {
                setFailedAvatarUrl(url);
              }}
            />
          </button>
          {silentUnreadCount > 0 && (
            <span
              className="kb-avatar-silent-dot"
              data-testid="topbar-trophy-silent-dot"
              aria-label="New silent Meatloaf badges unlocked"
            />
          )}

          {avatarMenuOpen && (
            <div
              ref={menuRef}
              className="kb-avatar-menu"
              role="menu"
              aria-label="User settings"
              onKeyDown={handleMenuKeyDown}
            >
              <div className="kb-avatar-menu-body" data-testid="topbar-avatar-menu-body">
              {user && (
                <>
                  <div className="kb-avatar-user-card" data-testid="topbar-user-profile">
                    <div className="kb-avatar-user-card-avatar">
                      <UserAvatar
                        size="xl"
                        avatarUrl={user.avatar_url}
                        displayName={user.display_name}
                        handle={user.handle}
                        email={user.email}
                        principalId={user.id}
                        broken={isAvatarBroken}
                        onImageError={(url) => {
                          setFailedAvatarUrl(url);
                        }}
                      />
                    </div>
                    <div className="kb-avatar-user-card-info">
                      <div className="kb-avatar-user-card-name" data-testid="topbar-user-name">
                        {user.display_name ?? user.email ?? 'User'}
                      </div>
                      <div className="kb-avatar-user-card-handle" data-testid="topbar-user-handle">
                        {resolveDisplayHandle(user)}
                      </div>
                    </div>
                  </div>
                  <div className="kb-avatar-menu-divider" />
                </>
              )}
              <div className="kb-theme-menu-title">Theme</div>
              <div
                className="kb-theme-radiogroup kb-theme-segmented"
                role="group"
                aria-label="Theme preference"
              >
                {THEME_OPTIONS.map((opt) => {
                  const isChecked = activeTheme === opt.id;
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      role="menuitemradio"
                      aria-checked={isChecked}
                      className="kb-theme-radio kb-theme-segment"
                      onClick={() => {
                        themeContext.setTheme(opt.id);
                        setAvatarMenuOpen(false);
                        avatarButtonRef.current?.focus();
                      }}
                    >
                      <span aria-hidden="true" className="kb-theme-segment-icon">
                        {opt.icon}
                      </span>
                      <span className="kb-theme-segment-label">{opt.label}</span>
                    </button>
                  );
                })}
              </div>

              <div className="kb-menu-divider" />

              <div className="kb-theme-menu-title">Account</div>
              <div className="kb-avatar-menu-list">
                {/* Personal Settings Studio (KANBA-187) */}
                <Link
                  to="/settings/profile"
                  role="menuitem"
                  data-testid="topbar-personal-settings-link"
                  className="kb-theme-radio kb-avatar-menu-link kb-menu-item"
                  onClick={() => {
                    setAvatarMenuOpen(false);
                  }}
                >
                  <span>
                    <span aria-hidden="true" className="kb-avatar-menu-icon">
                      👤
                    </span>
                    Personal Settings
                    {silentUnreadCount > 0 && (
                      <span
                        className="kb-menu-silent-dot"
                        data-testid="topbar-settings-silent-dot"
                        aria-label="New silent Meatloaf badges unlocked"
                      />
                    )}
                  </span>
                </Link>

                <Link
                  to="/settings/mcp"
                  role="menuitem"
                  data-testid="topbar-mcp-studio-link"
                  className="kb-theme-radio kb-avatar-menu-link kb-menu-item"
                  onClick={() => {
                    setAvatarMenuOpen(false);
                  }}
                >
                  <span>
                    <span aria-hidden="true" className="kb-avatar-menu-icon">
                      🔑
                    </span>
                    MCP Keys & OAuth Apps
                  </span>
                </Link>
              </div>

              {(isWorkspaceAdmin || isServerAdmin) && (
                <>
                  <div className="kb-menu-divider" />
                  <div className="kb-theme-menu-title">Workspace</div>
                  <div className="kb-avatar-menu-list">
                    {isWorkspaceAdmin && (
                      <Link
                        to="/workspaces/settings"
                        role="menuitem"
                        data-testid="topbar-workspace-settings-link"
                        className="kb-theme-radio kb-avatar-menu-link kb-menu-item"
                        onClick={() => {
                          setAvatarMenuOpen(false);
                        }}
                      >
                        <span>
                          <span aria-hidden="true" className="kb-avatar-menu-icon">
                            🏢
                          </span>
                          Workspace Settings
                        </span>
                      </Link>
                    )}

                    <Link
                      to="/admin/diagnostics"
                      role="menuitem"
                      data-testid="topbar-link-auditor-link"
                      className="kb-theme-radio kb-avatar-menu-link kb-menu-item"
                      onClick={() => {
                        setAvatarMenuOpen(false);
                      }}
                    >
                      <span>
                        <span aria-hidden="true" className="kb-avatar-menu-icon">
                          🩺
                        </span>
                        Diagnostics & Link Inspector
                      </span>
                    </Link>

                    <Link
                      to="/workspaces/settings/ai"
                      role="menuitem"
                      data-testid="topbar-admin-ai-link"
                      className="kb-theme-radio kb-avatar-menu-link kb-menu-item"
                      onClick={() => {
                        setAvatarMenuOpen(false);
                      }}
                    >
                      <span>
                        <span aria-hidden="true" className="kb-avatar-menu-icon">
                          🧠
                        </span>
                        AI Providers & Token Caps
                      </span>
                    </Link>

                    <Link
                      to="/workspaces/settings/agents"
                      role="menuitem"
                      data-testid="topbar-admin-agents-link"
                      className="kb-theme-radio kb-avatar-menu-link kb-menu-item"
                      onClick={() => {
                        setAvatarMenuOpen(false);
                      }}
                    >
                      <span>
                        <span aria-hidden="true" className="kb-avatar-menu-icon">
                          🤖
                        </span>
                        Autonomous Agents
                      </span>
                    </Link>
                  </div>
                </>
              )}

              {isServerAdmin && (
                <>
                  <div className="kb-menu-divider" />
                  <div className="kb-theme-menu-title">Server Studios</div>
                  <div className="kb-avatar-menu-list kb-avatar-menu-grid">
                    <Link
                      to="/admin/auth"
                      role="menuitem"
                      data-testid="topbar-admin-auth-link"
                      className="kb-theme-radio kb-avatar-menu-link kb-menu-item"
                      onClick={() => {
                        setAvatarMenuOpen(false);
                      }}
                    >
                      <span>
                        <span aria-hidden="true" className="kb-avatar-menu-icon">
                          🛡️
                        </span>
                        Admin Auth Studio
                      </span>
                    </Link>

                    <Link
                      to="/admin/workflows"
                      role="menuitem"
                      data-testid="topbar-admin-workflows-link"
                      className="kb-theme-radio kb-avatar-menu-link kb-menu-item"
                      onClick={() => {
                        setAvatarMenuOpen(false);
                      }}
                    >
                      <span>
                        <span aria-hidden="true" className="kb-avatar-menu-icon">
                          ⚡
                        </span>
                        Default Workflows
                      </span>
                    </Link>

                    <Link
                      to="/admin/agent-runners"
                      role="menuitem"
                      data-testid="topbar-admin-runners-link"
                      className="kb-theme-radio kb-avatar-menu-link kb-menu-item"
                      onClick={() => {
                        setAvatarMenuOpen(false);
                      }}
                    >
                      <span>
                        <span aria-hidden="true" className="kb-avatar-menu-icon">
                          🚀
                        </span>
                        Remote mTLS Runners
                      </span>
                    </Link>

                    <Link
                      to="/admin/oauth"
                      role="menuitem"
                      data-testid="topbar-admin-oauth-link"
                      className="kb-theme-radio kb-avatar-menu-link kb-menu-item"
                      onClick={() => {
                        setAvatarMenuOpen(false);
                      }}
                    >
                      <span>
                        <span aria-hidden="true" className="kb-avatar-menu-icon">
                          🌐
                        </span>
                        OAuth 2.1 Clients
                      </span>
                    </Link>

                    <Link
                      to="/admin/imports"
                      role="menuitem"
                      data-testid="topbar-admin-imports-link"
                      className="kb-theme-radio kb-avatar-menu-link kb-menu-item"
                      onClick={() => {
                        setAvatarMenuOpen(false);
                      }}
                    >
                      <span>
                        <span aria-hidden="true" className="kb-avatar-menu-icon">
                          📥
                        </span>
                        Migration Import Studio
                      </span>
                    </Link>

                    {/* Preserving System Storage, Backups & Deployment from KANBA-188 */}
                    <Link
                      to="/admin/standalone"
                      role="menuitem"
                      data-testid="topbar-admin-standalone-link"
                      className="kb-theme-radio kb-avatar-menu-link kb-menu-item"
                      onClick={() => {
                        setAvatarMenuOpen(false);
                      }}
                    >
                      <span>
                        <span aria-hidden="true" className="kb-avatar-menu-icon">
                          💾
                        </span>
                        System Storage, Backups & Deployment
                      </span>
                    </Link>
                  </div>
                </>
              )}

              <div className="kb-menu-divider" />
              <div className="kb-theme-menu-title">Help & Docs</div>
              <div className="kb-avatar-menu-list">
                <Link
                  to="/docs"
                  role="menuitem"
                  data-testid="topbar-avatar-docs-link"
                  className="kb-theme-radio kb-avatar-menu-link kb-menu-item"
                  onClick={() => {
                    setAvatarMenuOpen(false);
                  }}
                >
                  <span>
                    <span aria-hidden="true" className="kb-avatar-menu-icon">
                      📖
                    </span>
                    Documentation Center
                  </span>
                </Link>

                <Link
                  to="/about"
                  role="menuitem"
                  data-testid="topbar-about-link"
                  className="kb-theme-radio kb-avatar-menu-link kb-menu-item"
                  onClick={() => {
                    setAvatarMenuOpen(false);
                  }}
                >
                  <span>
                    <span aria-hidden="true" className="kb-avatar-menu-icon">
                      ℹ️
                    </span>
                    About 👍kanban
                  </span>
                </Link>
              </div>

              </div>

              <div className="kb-avatar-menu-footer" data-testid="topbar-avatar-menu-footer">
                <button
                  type="button"
                  role="menuitem"
                  data-testid="logout-button"
                  className="kb-theme-radio kb-avatar-logout kb-menu-item"
                  onClick={() => {
                    void handleLogout();
                  }}
                >
                  <span>
                    <span aria-hidden="true" className="kb-avatar-menu-icon">
                      🚪
                    </span>
                    Log out
                  </span>
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
