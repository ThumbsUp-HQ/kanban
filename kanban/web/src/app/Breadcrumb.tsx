/**
 * Topbar Breadcrumb Navigation (KB-P3-34, S6.3, KAN-568, KAN-575).
 * Semantic accessible breadcrumb with workspace identity/expand toggle,
 * split project link + in-place WAI-ARIA 1.2 combobox project switcher,
 * section label, count badge, and mobile back button. Zero inline styles.
 */

import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type JSX,
} from 'react';
import { Link, useNavigate } from 'react-router';
import { EntityAvatar, type EntityIconType } from '../components/entity/EntityAvatar';
import { InPlaceSwitcherDropdown } from '../components/entity/InPlaceSwitcherDropdown';
import {
  useInPlaceCombobox,
  type InPlaceComboboxAction,
  type InPlaceComboboxItem,
} from '../components/entity/useInPlaceCombobox';
import { fetchProjectsForSwitcher } from '../components/entity/switcherApi';
import type { ProjectEffectiveFeatures } from '../features/feature-toggles/featureToggles';
import { isTopLevelOverlayOpen } from '../hooks/useBackdropDismiss';
import { useOutsideClickDismiss } from '../hooks/useOutsideClickDismiss';
import './Breadcrumb.css';

export interface BreadcrumbProjectItem {
  identifier: string;
  name: string;
  icon_type?: EntityIconType | null | undefined;
  icon_emoji?: string | null | undefined;
  icon_url?: string | null | undefined;
  effective_features?: Partial<ProjectEffectiveFeatures> | null | undefined;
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
  projectBoardEnabled?: boolean | undefined;
  projects?: readonly BreadcrumbProjectItem[] | undefined;
  projectsHasMore?: boolean | undefined;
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
  projectBoardEnabled,
  projects,
  projectsHasMore = false,
  canCreateProject = false,
  onCreateProject,
  currentSection = 'Work Items',
  hideCurrentSection = false,
  issueCount,
  onBack,
  className,
}: BreadcrumbProps): JSX.Element {
  const navigate = useNavigate();
  const switcherWrapperRef = useRef<HTMLLIElement>(null);
  const switcherBtnRef = useRef<HTMLButtonElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const [remoteProjects, setRemoteProjects] = useState<readonly BreadcrumbProjectItem[] | null>(null);
  const [liveQuery, setLiveQuery] = useState<{ q: string; dirty: boolean }>({ q: '', dirty: false });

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

  const baseProjects = useMemo<readonly BreadcrumbProjectItem[]>(() => {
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

  const effectiveProjects = useMemo<readonly BreadcrumbProjectItem[]>(() => {
    if (projectsHasMore && liveQuery.dirty && liveQuery.q.length > 0 && remoteProjects !== null) {
      return remoteProjects;
    }
    return baseProjects;
  }, [projectsHasMore, liveQuery, remoteProjects, baseProjects]);

  const comboboxItems = useMemo<readonly InPlaceComboboxItem[]>(
    () =>
      effectiveProjects.map((proj) => ({
        id: proj.identifier,
        name: proj.name,
        secondaryKey: proj.identifier,
        avatarIdentifier: proj.identifier,
        isCurrent: proj.identifier === projectKey,
        iconType: proj.icon_type ?? 'letters',
        iconEmoji: proj.icon_emoji,
        iconUrl: proj.icon_url,
      })),
    [effectiveProjects, projectKey],
  );

  const showCreateProject = Boolean(onCreateProject) || canCreateProject;

  const handleSelectProject = useCallback(
    (item: InPlaceComboboxItem): void => {
      const targetProj = effectiveProjects.find((p) => p.identifier === item.secondaryKey);
      const boardEnabled = targetProj?.effective_features?.board !== false;
      void navigate(
        boardEnabled
          ? `/projects/${item.secondaryKey}/issues?layout=board`
          : `/projects/${item.secondaryKey}/issues`,
      );
    },
    [effectiveProjects, navigate],
  );

  const handleCreateProjectClick = useCallback((): void => {
    if (onCreateProject) {
      onCreateProject();
    } else if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('kb:open-create-project', { bubbles: true }));
    }
  }, [onCreateProject]);

  const footerActions = useMemo<readonly InPlaceComboboxAction[]>(() => {
    if (!showCreateProject) {
      return [];
    }
    return [
      {
        id: 'create-project',
        label: 'Create Project',
        icon: '+',
        testId: 'topbar-project-switcher-create-btn',
        kind: 'create',
        onSelect: handleCreateProjectClick,
      },
    ];
  }, [showCreateProject, handleCreateProjectClick]);

  const handleQueryChange = useCallback((q: string, dirty: boolean): void => {
    setLiveQuery({ q, dirty });
  }, []);

  const combobox = useInPlaceCombobox({
    items: comboboxItems,
    footerActions,
    anchorRef: switcherWrapperRef,
    listRef,
    inputRef,
    onSelectItem: handleSelectProject,
    onQueryChange: handleQueryChange,
    onCloseComplete: () => {
      setRemoteProjects(null);
      setLiveQuery({ q: '', dirty: false });
    },
  });

  useEffect(() => {
    if (!combobox.isOpen || !projectsHasMore || !liveQuery.dirty || liveQuery.q.length === 0) {
      return;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => {
      void fetchProjectsForSwitcher({
        q: liveQuery.q,
        limit: 500,
        signal: controller.signal,
      })
        .then((result) => {
          if (!controller.signal.aborted) {
            setRemoteProjects(
              result.items.map((p) => ({
                identifier: p.identifier,
                name: p.name,
                icon_type: p.icon_type,
                icon_emoji: p.icon_emoji,
                icon_url: p.icon_url,
              })),
            );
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
  }, [combobox.isOpen, projectsHasMore, liveQuery]);

  useOutsideClickDismiss({
    isOpen: combobox.isOpen,
    refs: [switcherWrapperRef],
    onDismiss: () => {
      combobox.close('outside', false);
    },
    shouldIgnoreTarget: () => isTopLevelOverlayOpen(),
  });

  useEffect(() => {
    if (!combobox.isOpen) return;
    const handleGlobalKeyDown = (e: globalThis.KeyboardEvent): void => {
      if (e.key === 'Escape') {
        e.preventDefault();
        combobox.close('escape', true);
      }
    };
    window.addEventListener('keydown', handleGlobalKeyDown);
    return () => {
      window.removeEventListener('keydown', handleGlobalKeyDown);
    };
  }, [combobox]);

  useEffect(() => {
    const handleOpenHotkey = (): void => {
      if (!projectKey) return;
      if (typeof window !== 'undefined' && window.innerWidth <= 767) {
        return;
      }
      const prevFocus =
        document.activeElement instanceof HTMLElement ? document.activeElement : null;
      combobox.open(resolvedProjectName, prevFocus ?? switcherBtnRef.current);
    };
    window.addEventListener('kb:open-project-switcher', handleOpenHotkey);
    return () => {
      window.removeEventListener('kb:open-project-switcher', handleOpenHotkey);
    };
  }, [projectKey, resolvedProjectName, combobox]);

  const handleBack = (): void => {
    if (onBack) {
      onBack();
    } else {
      void navigate(-1);
    }
  };

  const sizerDisplayValue =
    combobox.inputValue.length > 0 ? combobox.inputValue : resolvedProjectName;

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
                {combobox.isOpen ? (
                  <div
                    className="kb-breadcrumb-link kb-breadcrumb-project-link"
                    data-testid="breadcrumb-project-combobox-slot"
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
                    <span
                      className="kb-breadcrumb-combobox-sizer"
                      data-value={sizerDisplayValue}
                    >
                      <input
                        ref={inputRef}
                        type="text"
                        role="combobox"
                        className="kb-switcher-combobox-input"
                        data-testid="topbar-project-combobox-input"
                        aria-label="Switch project"
                        aria-expanded={combobox.isOpen}
                        aria-haspopup="listbox"
                        aria-autocomplete="list"
                        aria-controls={combobox.listboxId}
                        aria-activedescendant={combobox.activeOptionId}
                        value={combobox.inputValue}
                        placeholder={resolvedProjectName}
                        onChange={(e) => {
                          combobox.handleInputChange(e.target.value);
                        }}
                        onKeyDown={combobox.handleInputKeyDown}
                        onBlur={(e) => {
                          const next = e.relatedTarget;
                          if (
                            next instanceof Node &&
                            !switcherWrapperRef.current?.contains(next)
                          ) {
                            combobox.close('blur', false);
                          }
                        }}
                      />
                    </span>
                  </div>
                ) : (
                  <Link
                    to={
                      (projectBoardEnabled ??
                        effectiveProjects.find((p) => p.identifier === projectKey)
                          ?.effective_features?.board) !== false
                        ? `/projects/${projectKey}/issues?layout=board`
                        : `/projects/${projectKey}/issues`
                    }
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
                )}
                <button
                  ref={switcherBtnRef}
                  type="button"
                  className="kb-breadcrumb-project-switcher-btn"
                  data-testid="topbar-project-switcher-btn"
                  aria-haspopup="listbox"
                  aria-expanded={combobox.isOpen}
                  aria-label="Switch project"
                  onMouseDown={(e) => {
                    if (combobox.isOpen) {
                      e.preventDefault();
                    }
                  }}
                  onClick={() => {
                    if (combobox.isOpen) {
                      combobox.close('toggle', false);
                    } else {
                      combobox.open(resolvedProjectName, switcherBtnRef.current);
                    }
                  }}
                >
                  <span aria-hidden="true">▾</span>
                </button>
              </div>

              {combobox.isOpen && (
                <InPlaceSwitcherDropdown
                  listRef={listRef}
                  listboxId={combobox.listboxId}
                  ariaLabel="Switch project"
                  testId="topbar-project-switcher-menu"
                  showMoreTestId="topbar-project-switcher-show-more-option"
                  className="kb-breadcrumb-combobox-menu"
                  options={combobox.options}
                  activeIndex={combobox.activeIndex}
                  shouldScroll={combobox.shouldScroll}
                  query={combobox.inputValue}
                  isFilterDirty={combobox.isFilterDirty}
                  emptyMessage="No matching projects"
                  getItemTestId={(item) =>
                    `topbar-project-switcher-item-${item.secondaryKey}`
                  }
                  onHoverIndex={combobox.setActiveIndex}
                  onSelectItem={(item) => {
                    combobox.close('select', false);
                    handleSelectProject(item);
                  }}
                  onShowMore={combobox.expandAll}
                  onSelectAction={(action) => {
                    combobox.close('select', false);
                    action.onSelect();
                  }}
                />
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
