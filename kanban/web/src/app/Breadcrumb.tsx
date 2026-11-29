/**
 * Topbar Breadcrumb Navigation (KB-P3-34, S6.3, KAN-568).
 * Semantic accessible breadcrumb with workspace identity/expand toggle,
 * split project link + project switcher dropdown, section label,
 * count badge, and mobile back button. Zero inline styles.
 */

import React, {
  useEffect,
  useMemo,
  useRef,
  useState,
  type JSX,
  type KeyboardEvent,
} from 'react';
import { Link, useNavigate } from 'react-router';
import { EntityAvatar, type EntityIconType } from '../components/entity/EntityAvatar';
import { isTopLevelOverlayOpen } from '../hooks/useBackdropDismiss';
import { useOutsideClickDismiss } from '../hooks/useOutsideClickDismiss';
import './Breadcrumb.css';

export interface BreadcrumbProjectItem {
  identifier: string;
  name: string;
  icon_type?: EntityIconType | null | undefined;
  icon_emoji?: string | null | undefined;
  icon_url?: string | null | undefined;
}

export interface BreadcrumbProps {
  workspaceName?: string | undefined;
  workspaceIconType?: EntityIconType | null | undefined;
  workspaceIconEmoji?: string | null | undefined;
  workspaceIconUrl?: string | null | undefined;
  isSidebarCollapsed?: boolean | undefined;
  onExpandSidebar?: (() => void) | undefined;
  projectKey?: string | undefined;
  projectName?: string | undefined;
  projectIconType?: EntityIconType | null | undefined;
  projectIconEmoji?: string | null | undefined;
  projectIconUrl?: string | null | undefined;
  projects?: readonly BreadcrumbProjectItem[] | undefined;
  canCreateProject?: boolean | undefined;
  onCreateProject?: (() => void) | undefined;
  currentSection?: string | undefined;
  hideCurrentSection?: boolean | undefined;
  issueCount?: number | null | undefined;
  onBack?: (() => void) | undefined;
  className?: string | undefined;
}

export function Breadcrumb({
  workspaceName,
  workspaceIconType,
  workspaceIconEmoji,
  workspaceIconUrl,
  isSidebarCollapsed = false,
  onExpandSidebar,
  projectKey,
  projectName,
  projectIconType,
  projectIconEmoji,
  projectIconUrl,
  projects,
  canCreateProject = false,
  onCreateProject,
  currentSection = 'Work Items',
  hideCurrentSection = false,
  issueCount,
  onBack,
  className,
}: BreadcrumbProps): JSX.Element {
  const navigate = useNavigate();
  const [switcherOpen, setSwitcherOpen] = useState(false);
  const switcherWrapperRef = useRef<HTMLLIElement>(null);
  const switcherBtnRef = useRef<HTMLButtonElement>(null);
  const switcherMenuRef = useRef<HTMLDivElement>(null);

  const isWorkspaceOmitted = workspaceName === undefined;
  const resolvedWorkspaceName = isWorkspaceOmitted ? 'General' : workspaceName;
  const resolvedWorkspaceIconType: EntityIconType =
    workspaceIconType ?? (isWorkspaceOmitted ? 'emoji' : 'letters');
  const resolvedWorkspaceIconEmoji =
    workspaceIconEmoji !== undefined
      ? workspaceIconEmoji
      : isWorkspaceOmitted && resolvedWorkspaceIconType === 'emoji'
        ? '👍'
        : null;

  const resolvedProjectName = projectName ?? projectKey ?? '';

  const menuProjects = useMemo<readonly BreadcrumbProjectItem[]>(() => {
    if (projects && projects.length > 0) {
      return projects;
    }
    if (projectKey) {
      return [
        {
          identifier: projectKey,
          name: resolvedProjectName,
          icon_type: projectIconType ?? 'letters',
          icon_emoji: projectIconEmoji,
          icon_url: projectIconUrl,
        },
      ];
    }
    return [];
  }, [projects, projectKey, resolvedProjectName, projectIconType, projectIconEmoji, projectIconUrl]);

  const showCreateProject = Boolean(onCreateProject) || canCreateProject;

  useOutsideClickDismiss({
    isOpen: switcherOpen,
    refs: [switcherWrapperRef],
    onDismiss: () => {
      setSwitcherOpen(false);
    },
    shouldIgnoreTarget: () => isTopLevelOverlayOpen(),
  });

  useEffect(() => {
    if (!switcherOpen) return;

    const firstItem = switcherMenuRef.current?.querySelector<HTMLElement>('[role="menuitem"]');
    firstItem?.focus();

    const handleGlobalKeyDown = (e: globalThis.KeyboardEvent): void => {
      if (e.key === 'Escape') {
        e.preventDefault();
        setSwitcherOpen(false);
        switcherBtnRef.current?.focus();
      }
    };
    window.addEventListener('keydown', handleGlobalKeyDown);
    return () => {
      window.removeEventListener('keydown', handleGlobalKeyDown);
    };
  }, [switcherOpen]);

  const handleMenuKeyDown = (e: KeyboardEvent<HTMLDivElement>): void => {
    if (e.key === 'Escape') {
      e.preventDefault();
      setSwitcherOpen(false);
      switcherBtnRef.current?.focus();
      return;
    }

    if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Home' || e.key === 'End') {
      e.preventDefault();
      if (!switcherMenuRef.current) return;
      const items = Array.from(
        switcherMenuRef.current.querySelectorAll<HTMLElement>('[role="menuitem"]'),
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

      const currentIdx = items.indexOf(document.activeElement as HTMLElement);
      const nextIdx =
        e.key === 'ArrowDown'
          ? currentIdx >= 0 && currentIdx < items.length - 1
            ? currentIdx + 1
            : 0
          : currentIdx > 0
            ? currentIdx - 1
            : items.length - 1;
      items[nextIdx]?.focus();
    }
  };

  const handleSelectProject = (identifier: string): void => {
    setSwitcherOpen(false);
    void navigate(`/projects/${identifier}/issues?layout=board`);
  };

  const handleCreateProjectClick = (): void => {
    setSwitcherOpen(false);
    if (onCreateProject) {
      onCreateProject();
    } else if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('kb:open-create-project', { bubbles: true }));
    }
  };

  const handleBack = (): void => {
    if (onBack) {
      onBack();
    } else {
      void navigate(-1);
    }
  };

  return (
    <nav
      aria-label="Breadcrumb"
      className={`kb-breadcrumb ${className ?? ''}`}
    >
      {/* Desktop & Tablet Full Breadcrumb */}
      <ol className="kb-breadcrumb-desktop">
        {Boolean(resolvedWorkspaceName) && (
          <>
            <li
              className="kb-breadcrumb-item kb-breadcrumb-workspace"
              data-testid="breadcrumb-workspace"
            >
              {isSidebarCollapsed ? (
                <button
                  type="button"
                  className="kb-breadcrumb-expand-btn"
                  data-testid="topbar-expand-sidebar-btn"
                  aria-expanded="false"
                  aria-label="Expand navigation sidebar"
                  title="Expand sidebar ([)"
                  onClick={onExpandSidebar}
                >
                  <EntityAvatar
                    name={resolvedWorkspaceName}
                    iconType={resolvedWorkspaceIconType}
                    iconEmoji={resolvedWorkspaceIconEmoji}
                    iconUrl={workspaceIconUrl}
                    size="sm"
                    testId="breadcrumb-workspace-avatar"
                  />
                </button>
              ) : (
                <Link
                  to="/"
                  className="kb-breadcrumb-workspace-link"
                  data-testid="breadcrumb-workspace-link"
                >
                  <EntityAvatar
                    name={resolvedWorkspaceName}
                    iconType={resolvedWorkspaceIconType}
                    iconEmoji={resolvedWorkspaceIconEmoji}
                    iconUrl={workspaceIconUrl}
                    size="sm"
                    testId="breadcrumb-workspace-avatar"
                  />
                  <span className="kb-breadcrumb-workspace-name">
                    {resolvedWorkspaceName}
                  </span>
                </Link>
              )}
            </li>
            <li aria-hidden="true" className="kb-breadcrumb-separator">
              /
            </li>
          </>
        )}

        {Boolean(projectKey) && projectKey && (
          <>
            <li
              ref={switcherWrapperRef}
              className="kb-breadcrumb-item kb-breadcrumb-project-wrapper"
            >
              <div className="kb-breadcrumb-project-split">
                <Link
                  to={`/projects/${projectKey}/issues?layout=board`}
                  className="kb-breadcrumb-link kb-breadcrumb-project-link"
                  data-testid="breadcrumb-project-link"
                >
                  <EntityAvatar
                    name={resolvedProjectName}
                    identifier={projectKey}
                    iconType={projectIconType ?? 'letters'}
                    iconEmoji={projectIconEmoji}
                    iconUrl={projectIconUrl}
                    size="sm"
                    testId="breadcrumb-project-avatar"
                  />
                  <span>{resolvedProjectName}</span>
                </Link>
                <button
                  ref={switcherBtnRef}
                  type="button"
                  className="kb-breadcrumb-project-switcher-btn"
                  data-testid="topbar-project-switcher-btn"
                  aria-haspopup="menu"
                  aria-expanded={switcherOpen}
                  aria-label="Switch project"
                  onClick={() => {
                    setSwitcherOpen((prev) => !prev);
                  }}
                >
                  <span aria-hidden="true">▾</span>
                </button>
              </div>

              {switcherOpen && (
                <div
                  ref={switcherMenuRef}
                  className="kb-breadcrumb-project-menu"
                  role="menu"
                  aria-label="Switch project"
                  data-testid="topbar-project-switcher-menu"
                  onKeyDown={handleMenuKeyDown}
                >
                  {menuProjects.map((proj) => {
                    const isActive = proj.identifier === projectKey;
                    return (
                      <button
                        key={proj.identifier}
                        type="button"
                        role="menuitem"
                        data-testid={`topbar-project-switcher-item-${proj.identifier}`}
                        className={`kb-breadcrumb-project-menu-item ${
                          isActive ? 'kb-breadcrumb-project-menu-item--active' : ''
                        }`}
                        onClick={() => {
                          handleSelectProject(proj.identifier);
                        }}
                      >
                        <span className="kb-breadcrumb-project-menu-label">
                          <EntityAvatar
                            name={proj.name}
                            identifier={proj.identifier}
                            iconType={proj.icon_type ?? 'letters'}
                            iconEmoji={proj.icon_emoji}
                            iconUrl={proj.icon_url}
                            size="sm"
                          />
                          <span className="kb-breadcrumb-project-menu-name">
                            {proj.name}
                          </span>
                        </span>
                        {isActive && (
                          <span
                            className="kb-breadcrumb-project-menu-check"
                            aria-hidden="true"
                          >
                            ✓
                          </span>
                        )}
                      </button>
                    );
                  })}

                  {showCreateProject && (
                    <>
                      {menuProjects.length > 0 && (
                        <div className="kb-breadcrumb-project-menu-divider" />
                      )}
                      <button
                        type="button"
                        role="menuitem"
                        data-testid="topbar-project-switcher-create-btn"
                        className="kb-breadcrumb-project-menu-item kb-breadcrumb-project-menu-create"
                        onClick={handleCreateProjectClick}
                      >
                        <span aria-hidden="true">+</span>
                        <span>Create Project</span>
                      </button>
                    </>
                  )}
                </div>
              )}
            </li>

            <li aria-hidden="true" className="kb-breadcrumb-separator">
              /
            </li>
          </>
        )}

        {!hideCurrentSection && (
          <li aria-current="page" className="kb-breadcrumb-current">
            <span data-testid="breadcrumb-current-section">{currentSection}</span>
            {issueCount !== undefined && issueCount !== null && (
              <span className="kb-breadcrumb-count">
                {`(${String(issueCount)})`}
              </span>
            )}
          </li>
        )}
      </ol>

      {/* Mobile Compact Breadcrumb with Back Button (<= 767px) */}
      <div className="kb-breadcrumb-mobile">
        <button
          type="button"
          aria-label="Back"
          onClick={handleBack}
          className="kb-breadcrumb-back-btn"
        >
          ‹
        </button>
        {!hideCurrentSection && (
          <span className="kb-breadcrumb-current">
            {currentSection}
            {issueCount !== undefined && issueCount !== null && ` (${String(issueCount)})`}
          </span>
        )}
      </div>
    </nav>
  );
}
