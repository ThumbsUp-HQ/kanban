/**
 * Docs Workspace 3-Pane View (KB-P3-50, S8.1, S6.1).
 * Responsive shell hosting DocsTreeNav, PageEditorPane, and OutlineAndVersionsRail.
 */

import React, {
  useState,
  useEffect,
  useMemo,
  useRef,
  type JSX,
} from 'react';
import { useParams, useNavigate } from 'react-router';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { qk } from '../../api/queryKeys';
import {
  ensureDocsCsrfToken,
  fetchDocsTree,
  fetchPage,
  fetchWorkspaceDocsTree,
  type PageTreeNode,
} from './docsApi';
import { apiFetch } from '../../api/client';
import { DocsTreeNav } from './DocsTreeNav';
import { PageEditorPane } from './PageEditorPane';
import { OutlineAndVersionsRail } from './OutlineAndVersionsRail';
import { SelectionToIssueToolbar } from './SelectionToIssueToolbar';
import { useProjectRouteContext } from '../../app/ProjectRouteContext';
import { useFocusTrap } from '../drawer/useFocusTrap';
import {
  isTopLevelOverlayOpen,
  useBackdropDismiss,
} from '../../hooks/useBackdropDismiss';
import './DocsWorkspaceView.css';

export interface DocsWorkspaceViewProps {
  /** 'workspace' renders the workspace-level wiki (project_id IS NULL); default 'project'. */
  scope?: 'project' | 'workspace' | undefined;
}

export interface DerivedDocsCapabilities {
  readonly canEdit: boolean;
  readonly canDelete: boolean;
}

export function deriveDocsCapabilities(opts: {
  scope: 'project' | 'workspace';
  activePageId: string | undefined;
  pageCapabilities: readonly string[] | undefined;
  canCreateInWorkspace: boolean;
  projectCapabilities: readonly string[];
  isProjectAdmin: boolean;
}): DerivedDocsCapabilities {
  if (opts.scope === 'workspace') {
    if (opts.pageCapabilities) {
      return {
        canEdit:
          opts.pageCapabilities.includes('EDIT') || opts.pageCapabilities.includes('ADMIN'),
        canDelete:
          opts.pageCapabilities.includes('DELETE') || opts.pageCapabilities.includes('ADMIN'),
      };
    }
    return {
      canEdit: !opts.activePageId && opts.canCreateInWorkspace,
      canDelete: false,
    };
  }
  return {
    canEdit:
      opts.projectCapabilities.includes('EDIT') ||
      opts.projectCapabilities.includes('ADMIN') ||
      opts.isProjectAdmin,
    canDelete:
      opts.projectCapabilities.includes('DELETE') ||
      opts.projectCapabilities.includes('ADMIN') ||
      opts.isProjectAdmin,
  };
}

interface WikiMe {
  is_server_admin?: boolean;
  is_workspace_admin?: boolean;
  workspace_role?: string;
}

const WORKSPACE_WRITE_ROLES: ReadonlySet<string> = new Set([
  'SERVER_ADMIN',
  'WORKSPACE_ADMIN',
  'WORKSPACE_MEMBER',
]);

export function DocsWorkspaceView({ scope = 'project' }: DocsWorkspaceViewProps): JSX.Element {
  const isWorkspace = scope === 'workspace';
  const params = useParams<{ projectKey: string; pageId?: string }>();
  const projectKey = isWorkspace ? '' : (params.projectKey ?? 'KAN');
  const pageId = params.pageId;
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const ctx = useProjectRouteContext();
  const basePath = isWorkspace ? '/wiki' : `/projects/${projectKey}/docs`;

  // Workspace wiki is tenant-scoped: drop cached trees and pages when the workspace changes.
  useEffect(() => {
    if (!isWorkspace) return undefined;
    const handleSwitched = (): void => {
      void queryClient.invalidateQueries({ queryKey: qk.workspaceDocsTree() });
      void queryClient.invalidateQueries({ queryKey: ['docs', 'page'] });
      void queryClient.invalidateQueries({ queryKey: qk.me() });
    };
    window.addEventListener('kb:workspace-switched', handleSwitched);
    return () => {
      window.removeEventListener('kb:workspace-switched', handleSwitched);
    };
  }, [isWorkspace, queryClient]);

  // Fail-closed: write access is derived only from server-returned capabilities.
  const { data: me } = useQuery<WikiMe | null>({
    queryKey: qk.me(),
    queryFn: async () => {
      try {
        return (await apiFetch('GET', '/api/v1/auth/me'));
      } catch {
        return null;
      }
    },
    enabled: isWorkspace,
  });
  const canCreateInWorkspace =
    me?.is_server_admin === true ||
    me?.is_workspace_admin === true ||
    WORKSPACE_WRITE_ROLES.has(me?.workspace_role ?? '');

  const [currentMarkdown, setCurrentMarkdown] = useState<string | undefined>(undefined);
  const [isTreeSheetOpen, setIsTreeSheetOpen] = useState(false);
  const [isRailSheetOpen, setIsRailSheetOpen] = useState(
    () => !(typeof window !== 'undefined' && window.innerWidth <= 1024)
  );
  const [railTab, setRailTab] = useState<'outline' | 'history'>('outline');
  const [announcement, setAnnouncement] = useState<string | null>(null);

  const [isMobile, setIsMobile] = useState(
    () => typeof window !== 'undefined' && window.innerWidth <= 1024
  );

  const toggleTreeBtnRef = useRef<HTMLButtonElement | null>(null);
  const toggleRailBtnRef = useRef<HTMLButtonElement | null>(null);
  const treePaneRef = useRef<HTMLDivElement | null>(null);
  const railPaneRef = useRef<HTMLDivElement | null>(null);
  const wasTreeSheetOpenRef = useRef<boolean>(false);
  const wasRailSheetOpenRef = useRef<boolean>(false);

  useEffect(() => {
    if (wasTreeSheetOpenRef.current && !isTreeSheetOpen) {
      toggleTreeBtnRef.current?.focus();
    }
    wasTreeSheetOpenRef.current = isTreeSheetOpen;
  }, [isTreeSheetOpen]);

  useEffect(() => {
    if (wasRailSheetOpenRef.current && !isRailSheetOpen) {
      toggleRailBtnRef.current?.focus();
    }
    wasRailSheetOpenRef.current = isRailSheetOpen;
  }, [isRailSheetOpen]);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') {
        if (isTreeSheetOpen) {
          setIsTreeSheetOpen(false);
        } else if (isRailSheetOpen) {
          setIsRailSheetOpen(false);
        }
      }
    };
    window.addEventListener('keydown', handleKeyDown);

    return () => {
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [isTreeSheetOpen, isRailSheetOpen]);

  useFocusTrap(isMobile && isTreeSheetOpen, treePaneRef, {
    autoFocus: true,
    restoreFocus: true,
    onEscape: () => {
      setIsTreeSheetOpen(false);
    },
  });
  useFocusTrap(isMobile && isRailSheetOpen, railPaneRef, {
    autoFocus: true,
    restoreFocus: true,
    onEscape: () => {
      setIsRailSheetOpen(false);
    },
  });

  useEffect(() => {
    function handleResize() {
      setIsMobile(window.innerWidth <= 1024);
    }
    window.addEventListener('resize', handleResize);

    return () => {
      window.removeEventListener('resize', handleResize);
    };
  }, []);

  const handleOpenHistory = () => {
    setIsRailSheetOpen(true);
    setRailTab('history');
  };

  useEffect(() => {
    void ensureDocsCsrfToken();
  }, []);

  // Load tree to find default initial page if pageId is not in URL
  const { data: treeData = [] } = useQuery({
    queryKey: isWorkspace ? qk.workspaceDocsTree() : qk.docsTree(projectKey),
    queryFn: () => (isWorkspace ? fetchWorkspaceDocsTree() : fetchDocsTree(projectKey)),
  });

  const firstAvailablePageId = useMemo(() => {
    function findFirst(nodes: PageTreeNode[]): string | null {
      for (const n of nodes) {
        if (!n.restricted && n.id) return n.id;
        if (n.children && n.children.length > 0) {
          const found = findFirst(n.children);
          if (found) return found;
        }
      }
      return null;
    }
    return findFirst(treeData);
  }, [treeData]);

  // If no pageId in URL and tree has pages, navigate to first page
  useEffect(() => {
    if (!pageId && firstAvailablePageId) {
      void navigate(`${basePath}/${firstAvailablePageId}`, { replace: true });
    }
  }, [pageId, firstAvailablePageId, basePath, navigate]);

  const activePageId = pageId ?? firstAvailablePageId ?? undefined;
  const resolvedPageId = activePageId ?? '';

  // Page query for right rail & toolbar
  const { data: pageData } = useQuery({
    queryKey: qk.page(resolvedPageId),
    queryFn: () => fetchPage(resolvedPageId),
    enabled: Boolean(activePageId),
  });

  const { canEdit, canDelete } = deriveDocsCapabilities({
    scope,
    activePageId,
    pageCapabilities: pageData?.capabilities,
    canCreateInWorkspace,
    projectCapabilities: ctx.capabilities,
    isProjectAdmin: ctx.isProjectAdmin,
  });

  const handleSelectPage = (nextId: string) => {
    setIsTreeSheetOpen(false);
    void navigate(`${basePath}/${nextId}`);
  };

  const handleAnnounce = (msg: string) => {
    setAnnouncement(msg);
    setTimeout(() => {
      setAnnouncement(null);
    }, 4000);
  };

  const sheetBackdropProps = useBackdropDismiss(
    () => {
      setIsTreeSheetOpen(false);
      setIsRailSheetOpen(false);
    },
    {
      enabled: isMobile && (isTreeSheetOpen || isRailSheetOpen),
      shouldDismiss: () => !isTopLevelOverlayOpen(),
    },
  );

  return (
    <div
      className="docs-workspace-view"
      data-testid="docs-workspace-view"
      data-can-edit={canEdit ? 'true' : 'false'}
      data-can-delete={canDelete ? 'true' : 'false'}
    >
      <h1 className="sr-only">{isWorkspace ? 'Wiki' : 'Documentation'} - {pageData?.title ?? 'Workspace Docs'}</h1>
      {/* Mobile Topbar */}
      <div className="docs-mobile-bar" data-testid="docs-mobile-bar">
        <button
          ref={toggleTreeBtnRef}
          type="button"
          className="docs-mobile-btn"
          onClick={() => {
            setIsTreeSheetOpen((prev) => !prev);
            setIsRailSheetOpen(false);
          }}
          aria-label="Toggle document tree"
          aria-expanded={isTreeSheetOpen}
          data-testid="toggle-tree-sheet-btn"
        >
          📂 Pages Tree
        </button>
        <button
          ref={toggleRailBtnRef}
          type="button"
          className="docs-mobile-btn"
          onClick={() => {
            setIsRailSheetOpen((prev) => !prev);
            setIsTreeSheetOpen(false);
          }}
          aria-label="Toggle outline and history"
          aria-expanded={isRailSheetOpen}
          data-testid="toggle-rail-sheet-btn"
        >
          📑 Outline & History
        </button>
      </div>

      {/* Screen reader live region */}
      <div className="sr-only" aria-live="polite" aria-atomic="true">
        {announcement}
      </div>

      {/* 3-Pane Body */}
      <div className="docs-workspace-body">
        {/* Backdrop for mobile sheets */}
        {isMobile && (isTreeSheetOpen || isRailSheetOpen) && (
          <div
            className="docs-sheet-backdrop"
            data-testid="docs-sheet-backdrop"
            {...sheetBackdropProps}
          />
        )}

        {/* Left Pane (Tree) */}
        <div
          ref={treePaneRef}
          role={isMobile && isTreeSheetOpen ? 'dialog' : undefined}
          aria-modal={isMobile && isTreeSheetOpen ? 'true' : undefined}
          aria-label="Document pages tree"
          className={`docs-tree-wrapper ${isTreeSheetOpen ? 'docs-tree-pane--open' : ''}`}
          data-testid="docs-tree-wrapper"
        >
          <DocsTreeNav
            projectKey={projectKey}
            scope={scope}
            activePageId={activePageId}
            readOnly={!canEdit}
            onSelectPage={handleSelectPage}
            onAnnounce={handleAnnounce}
          />
        </div>

        {/* Center Pane (Editor) */}
        {activePageId ? (
          <>
            <PageEditorPane
              pageId={activePageId}
              projectKey={projectKey}
              scope={scope}
              readOnly={!canEdit}
              onToggleRail={() => {
                setIsRailSheetOpen((prev) => !prev);
              }}
              onOpenHistory={handleOpenHistory}
              isRailOpen={isRailSheetOpen}
              onAnnounce={handleAnnounce}
              onMarkdownChange={setCurrentMarkdown}
            />
            {canEdit && !isWorkspace && (
              <SelectionToIssueToolbar
                pageId={activePageId}
                projectKey={projectKey}
                pageTitle={pageData?.title ?? 'Document'}
                onAnnounce={handleAnnounce}
              />
            )}
          </>
        ) : (
          <section className="docs-center-pane" aria-label="Page Editor">
            <div className="docs-center-pane__empty" data-testid="docs-empty-state">
              Select a document from the tree or create a new one to begin editing.
            </div>
          </section>
        )}

        {/* Right Pane (Outline & History) */}
        {activePageId && (
          <div
            ref={railPaneRef}
            role={isMobile && isRailSheetOpen ? 'dialog' : undefined}
            aria-modal={isMobile && isRailSheetOpen ? 'true' : undefined}
            aria-label="Document outline and version history"
            className={`docs-rail-wrapper ${isRailSheetOpen ? 'docs-rail-pane--open' : ''}`}
            data-testid="docs-rail-wrapper"
          >
            <OutlineAndVersionsRail
              pageId={activePageId}
              projectKey={projectKey}
              scope={scope}
              readOnly={!canEdit}
              page={pageData}
              markdownContent={currentMarkdown}
              onAnnounce={handleAnnounce}
              activeTab={railTab}
              onTabChange={setRailTab}
            />
          </div>
        )}
      </div>
    </div>
  );
}
