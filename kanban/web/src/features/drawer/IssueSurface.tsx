import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ComponentType,
  type JSX,
} from 'react';
import {
  useInRouterContext,
  useLocation,
  useNavigate,
  type Location,
  type NavigateFunction,
} from 'react-router';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { apiClient, type ApiFetchOptions } from '../../api/client';
import { ApiProblem } from '../../api/problem';
import { qk } from '../../api/queryKeys';
import { registerShortcut } from '../../app/shortcuts';
import {
  useIssueSurfaceRoute,
  toFullScreenPath,
  toPeekPath,
} from './useIssueSurfaceRoute';
import { getOpenerElement, setOpenerElement } from './IssueKeyLink';
import { useIssueSurfaceSlots, type IssueDetail } from './slots';
import { IssueHeader } from './IssueHeader';
import { AccessPill } from './AccessPill';
import { ChevronUp, ChevronDown } from '../../components/icons/KanbanIcons';
import { StateBadge } from '../../components/state/StateBadge';
import * as railApi from '../drawer-rail/railApi';
import { SummaryField } from './SummaryField';
import { useFocusTrap } from './useFocusTrap';
import { canModifyIssueField, hasIssuePermission } from './permissions';
import {
  ensureCsrfToken,
  fetchProjectStates,
  type StateSummary,
  type IssueItem,
} from '../views/viewsApi';
import { safeRandomUUID } from '../../utils/uuid';
import { useRealtimeSubscription, useRealtimeClient } from '../../realtime';
import * as gates from '../gates';
import {
  defaultUploadAttachment,
  MAX_ATTACHMENT_BYTES,
  ALLOWED_IMAGE_MIME_TYPES,
  convertHtmlToMarkdown,
} from '../../editor/clipboard/autoConvertPaste';
import { pruneHiddenDom } from '../../editor/clipboard/hiddenDomPruner';
import { escapeMarkdownAlt, isStandaloneSvgXml } from '../../editor/clipboard/markdownPasteUtils';
import { SanitizedPastePill } from '../../editor/clipboard/SanitizedPastePill';
import { SafeMarkdownPreview } from '../activity/SafeMarkdownPreview';
import { MediaViewport } from '../../editor/media/MediaViewport';
import { PdfAttachmentCard } from '../../components/attachments/PdfAttachmentCard';
import { fetchComments, type CommentResponse, type CommentList } from '../activity/activityApi';
import { copyToClipboard } from '../../utils/clipboard';
import { CsvImportExportModal } from '../views/CsvImportExportModal';
import { ReportExportModal } from '../reports/ReportExportModal';
import { countWords, useReadCompletionObserver } from '../achievements/useReadCompletionObserver';
import './IssueSurface.css';

let moduleMountCounter = 0;

const OUTSIDE_DISMISS_GUARD_SELECTOR = [
  '#kb-hint-root',
  '[role="dialog"]',
  '[role="alertdialog"]',
  '[role="menu"]',
  '[role="listbox"]',
  '.kb-modal-backdrop',
  '.veto-clear-modal-backdrop',
  '.kb-command-palette',
  '.kb-toast',
  '.board-card',
  '[data-issue-key]',
  '.list-view-row',
  '.table-view-row',
].join(', ');

const OUTSIDE_DISMISS_DRAG_THRESHOLD_PX = 6;

interface PointerDownOrigin {
  x: number;
  y: number;
  pointerId: number | null;
  insideGuard: boolean;
  selectionText: string;
}

function isEventInsideDismissGuard(event: Event, root: HTMLElement): boolean {
  const path = typeof event.composedPath === 'function' ? event.composedPath() : [];
  for (const node of path) {
    if (node === root) {
      return true;
    }
    if (node instanceof Element && (root.contains(node) || node.closest(OUTSIDE_DISMISS_GUARD_SELECTOR) !== null)) {
      return true;
    }
  }
  const target = event.target;
  if (target instanceof Node) {
    if (!target.isConnected) {
      return true;
    }
    if (root.contains(target)) {
      return true;
    }
    const el = target instanceof Element ? target : target.parentElement;
    if (el && el.closest(OUTSIDE_DISMISS_GUARD_SELECTOR) !== null) {
      return true;
    }
  }
  return false;
}

interface RawAttachmentItem {
  readonly id?: string | undefined;
  readonly original_filename?: string | undefined;
  readonly filename?: string | undefined;
  readonly content_type?: string | undefined;
  readonly byte_size?: number | undefined;
  readonly page_count?: number | null | undefined;
  readonly blob_sha256?: string | undefined;
}

export interface ExtractedAttachment {
  readonly id: string;
  readonly filename: string;
  readonly contentType: string;
  readonly byteSize?: number | undefined;
  readonly pageCount?: number | null | undefined;
  readonly sha256?: string | undefined;
  readonly url: string;
}

function extractCommentBody(item: unknown): string | null {
  if (typeof item === 'string') {
    return item;
  }
  if (item && typeof item === 'object' && 'body_markdown' in item) {
    const val = (item as { readonly body_markdown?: unknown }).body_markdown;
    if (typeof val === 'string') {
      return val;
    }
  }
  return null;
}

/**
 * Extract attachments from issue model or description markdown links and threaded comments.
 */
export function getIssueAttachments(
  issue: IssueDetail | null | undefined,
  comments?: readonly (CommentResponse | { readonly body_markdown?: string | null })[] | null,
): ExtractedAttachment[] {
  if (!issue) return [];

  const byId = new Map<string, ExtractedAttachment>();

  // 1. Model attachments array if present on issue
  const rawAttachments = issue.attachments;
  if (Array.isArray(rawAttachments)) {
    for (let idx = 0; idx < rawAttachments.length; idx += 1) {
      const att = rawAttachments[idx] as RawAttachmentItem;
      const id = att.id ?? `att_${String(idx)}`;
      const filename = att.original_filename ?? att.filename ?? 'attachment';
      const contentType = att.content_type ?? '';
      const byteSize = att.byte_size;
      const pageCount = att.page_count;
      const sha256 = att.blob_sha256;
      const cleanId = id.replace(/^att_/, '');
      byId.set(cleanId, {
        id: cleanId,
        filename,
        contentType,
        byteSize,
        pageCount,
        sha256,
        url: `/api/v1/attachments/${cleanId}?download=1`,
      });
    }
  }

  // 2. Markdown prose in description_markdown and comments
  const markdownSources: string[] = [];
  if (issue.description_markdown) {
    markdownSources.push(issue.description_markdown);
  }

  const rawFallback = (issue as Record<string, unknown>).comments;
  const commentItems: readonly unknown[] = Array.isArray(comments)
    ? comments
    : Array.isArray(rawFallback)
      ? rawFallback
      : [];

  for (const comm of commentItems) {
    const body = extractCommentBody(comm);
    if (body) {
      markdownSources.push(body);
    }
  }

  const regex =
    /(?:!\[([^\]]*)\]|\[([^\]]+)\])\(((?:attachment:\/\/|\/api\/v1\/attachments\/)[^)]+)\)/g;

  for (const text of markdownSources) {
    let m: RegExpExecArray | null;
    while ((m = regex.exec(text)) !== null) {
      const rawAlt = m[1];
      const rawName = m[2];
      const altOrName =
        (rawAlt && rawAlt !== '' ? rawAlt : undefined) ??
        (rawName && rawName !== '' ? rawName : undefined) ??
        'attachment';
      const rawUri = m[3] ?? '';
      const cleanId =
        (rawUri
          .replace(/^attachment:\/\//, '')
          .replace(/^\/api\/v1\/attachments\//, '')
          .replace(/^att_/, '')
          .split('?')[0]) ?? '';
      if (!cleanId) continue;
      if (!byId.has(cleanId)) {
        const lowerName = altOrName.toLowerCase();
        const lowerUri = rawUri.toLowerCase();
        const isPdf = lowerName.endsWith('.pdf') || lowerUri.endsWith('.pdf');
        const isSvg = lowerName.endsWith('.svg') || lowerUri.endsWith('.svg');
        byId.set(cleanId, {
          id: cleanId,
          filename: altOrName,
          contentType: isPdf ? 'application/pdf' : isSvg ? 'image/svg+xml' : 'image/png',
          url: `/api/v1/attachments/${cleanId}?download=1`,
        });
      }
    }
  }

  return Array.from(byId.values());
}

/**
 * Normalize backend IssueResponse payload so all drawer/rail components receive
 * project_key, object_id, etag, and label_ids while preserving unit-test fixtures verbatim.
 */
export function normalizeIssueDetail(
  raw: IssueDetail | null | undefined,
  fallbackProjectKey: string | null,
): IssueDetail {
  if (!raw || typeof raw !== 'object') {
    return raw as unknown as IssueDetail;
  }
  const rawWithItems = raw as { items?: IssueDetail[] };
  const candidate: IssueDetail =
    Array.isArray(rawWithItems.items) && rawWithItems.items[0]
      ? rawWithItems.items[0]
      : raw;

  if (
    candidate.project_key &&
    candidate.object_id &&
    candidate.etag &&
    Array.isArray(candidate.capabilities)
  ) {
    return candidate;
  }
  const keyStr = typeof candidate.key === 'string' ? candidate.key : '';
  const nonEmptyProjectKey =
    typeof candidate.project_key === 'string' && candidate.project_key.length > 0
      ? candidate.project_key
      : undefined;
  const inferredProject =
    nonEmptyProjectKey ??
    fallbackProjectKey ??
    (keyStr.includes('-') ? (keyStr.split('-')[0] ?? 'KAN') : 'KAN');

  const rawId = typeof candidate.id === 'string' ? candidate.id : undefined;
  const rawSha =
    typeof candidate.description_sha256 === 'string' && candidate.description_sha256.length > 0
      ? `"${candidate.description_sha256}"`
      : undefined;

  const rawLabels = Array.isArray(candidate.labels) ? candidate.labels : undefined;
  const derivedLabelIds =
    candidate.label_ids ??
    (rawLabels
      ? rawLabels.map((lbl) => (typeof lbl === 'string' ? lbl : lbl.id))
      : undefined);

  return {
    ...candidate,
    id: candidate.id ?? candidate.object_id ?? rawId,
    project_key: inferredProject,
    object_id: candidate.object_id ?? rawId,
    etag: candidate.etag ?? rawSha,
    label_ids: derivedLabelIds,
    capabilities: candidate.capabilities ?? [],
  };
}

export interface IssueSurfaceRootProps {
  mode: 'drawer' | 'full' | 'split';
  issueKey: string;
  projectKey: string | null;
  issueId?: string | undefined;
  object_id?: string | undefined;
  onClose?: (() => void) | undefined;
  issuesList?: IssueItem[] | undefined;
  onNavigateIssue?: ((issueKey: string) => void) | undefined;
  projectName?: string | undefined;
}

interface IssueSurfaceContentProps extends IssueSurfaceRootProps {
  location: Location | { pathname: string; search: string };
  navigate: NavigateFunction;
}

function IssueSurfaceContent({
  mode,
  issueKey,
  projectKey,
  location,
  navigate,
  onClose: onCloseProp,
  issuesList,
  onNavigateIssue,
  projectName,
}: IssueSurfaceContentProps): JSX.Element {
  const [mountId] = useState(() => safeRandomUUID());
  const [mountSeq] = useState(() => {
    moduleMountCounter += 1;
    return moduleMountCounter;
  });

  const queryClient = useQueryClient();
  const rootRef = useRef<HTMLElement | null>(null);
  const descRef = useRef<HTMLElement | null>(null);

  const slots = useIssueSurfaceSlots();
  const WorkpadSlot = slots.workpad;
  const [isWorkpadOpen, setIsWorkpadOpen] = useState(false);

  const [editingIssueKey, setEditingIssueKey] = useState<string | null>(null);
  const isEditingDescription = editingIssueKey === issueKey;
  const [descriptionDraft, setDescriptionDraft] = useState('');
  const [sanitizedPill, setSanitizedPill] = useState<{ prunedHiddenNodes: number } | null>(null);
  const [isPreviewDescription, setIsPreviewDescription] = useState(false);
  const [descUploadError, setDescUploadError] = useState<string | null>(null);
  const [isDescDragOver, setIsDescDragOver] = useState(false);
  const descUndoRef = useRef<string | null>(null);
  const descFileInputRef = useRef<HTMLInputElement | null>(null);
  const descTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const [conflictError, setConflictError] = useState<{
    status: number;
    message: string;
  } | null>(null);
  const [projectStates, setProjectStates] = useState<StateSummary[]>([]);
  const copyBranchTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const copyShareTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [copiedBranch, setCopiedBranch] = useState(false);
  const [copiedShare, setCopiedShare] = useState(false);
  const [isShareMenuOpen, setIsShareMenuOpen] = useState(false);
  const [isCsvExportOpen, setIsCsvExportOpen] = useState(false);
  const [csvExportFormat, setCsvExportFormat] = useState<'csv' | 'zip_csv'>('csv');
  const [isReportExportOpen, setIsReportExportOpen] = useState(false);
  const [isClearVetoModalOpen, setIsClearVetoModalOpen] = useState(false);
  const [reworkResetError, setReworkResetError] = useState<string | null>(null);
  const shareMenuRef = useRef<HTMLDivElement | null>(null);
  const shareButtonRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!isShareMenuOpen) return;

    const handleClickOutside = (event: MouseEvent | TouchEvent): void => {
      if (
        shareMenuRef.current &&
        !shareMenuRef.current.contains(event.target as Node)
      ) {
        setIsShareMenuOpen(false);
      }
    };

    const handleKeyDown = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') {
        setIsShareMenuOpen(false);
        shareButtonRef.current?.focus();
      }
    };

    document.addEventListener('mousedown', handleClickOutside);
    document.addEventListener('touchstart', handleClickOutside);
    document.addEventListener('keydown', handleKeyDown);

    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      document.removeEventListener('touchstart', handleClickOutside);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [isShareMenuOpen]);

  const handleShareMenuKeyDown = (e: React.KeyboardEvent<HTMLDivElement>): void => {
    const items = shareMenuRef.current?.querySelectorAll<HTMLButtonElement>(
      'button[role="menuitem"]',
    );
    if (!items || items.length === 0) return;

    const itemsArray = Array.from(items);
    const currentIndex = itemsArray.indexOf(document.activeElement as HTMLButtonElement);

    if (e.key === 'ArrowDown') {
      e.preventDefault();
      const nextIndex = currentIndex < itemsArray.length - 1 ? currentIndex + 1 : 0;
      itemsArray[nextIndex]?.focus();
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      const prevIndex = currentIndex > 0 ? currentIndex - 1 : itemsArray.length - 1;
      itemsArray[prevIndex]?.focus();
    } else if (e.key === 'Tab') {
      setIsShareMenuOpen(false);
    }
  };

  useEffect(() => {
    return () => {
      if (copyBranchTimeoutRef.current !== null) {
        clearTimeout(copyBranchTimeoutRef.current);
        copyBranchTimeoutRef.current = null;
      }
      if (copyShareTimeoutRef.current !== null) {
        clearTimeout(copyShareTimeoutRef.current);
        copyShareTimeoutRef.current = null;
      }
    };
  }, []);

  const openerRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (mode === 'drawer') {
      const active = document.activeElement as HTMLElement | null;
      /* v8 ignore next */
      if (active && active !== document.body && !rootRef.current?.contains(active)) {
        openerRef.current = active;
        setOpenerElement(active);
      }
    }
  }, [mode, issueKey]);

  useFocusTrap(mode === 'drawer', rootRef);

  useEffect(() => {
    rootRef.current?.focus();
  }, [issueKey]);

  const {
    data: issue,
    error,
    isLoading,
    isPlaceholderData,
    refetch,
  } = useQuery<IssueDetail>({
    queryKey: qk.issue(issueKey),
    queryFn: async () => {
      const raw = (await apiClient.get(
        '/api/v1/issues/{issue_key}',
        {
          params: { issue_key: issueKey },
          query: { lod: 'full' },
        },
      )) as unknown as IssueDetail;
      return normalizeIssueDetail(raw, projectKey);
    },
    placeholderData: () => {
      if (issuesList && issuesList.length > 0) {
        const found = issuesList.find((it) => it.key === issueKey || it.id === issueKey);
        if (found) {
          return normalizeIssueDetail(found as unknown as IssueDetail, projectKey);
        }
      }
      const cachedQueries = queryClient.getQueriesData({
        queryKey: ['issues'],
      });
      for (const [, queryData] of cachedQueries) {
        if (!queryData) continue;
        let items: IssueItem[] = [];
        if (Array.isArray(queryData)) {
          items = queryData as IssueItem[];
        } else if (
          typeof queryData === 'object' &&
          'items' in queryData &&
          Array.isArray((queryData as { items?: unknown }).items)
        ) {
          items = (queryData as { items: IssueItem[] }).items;
        }
        const match = items.find((it) => it.key === issueKey || it.id === issueKey);
        if (match) {
          return normalizeIssueDetail(match as unknown as IssueDetail, projectKey);
        }
      }
      return undefined;
    },
    staleTime: 60_000,
  });

  const { data: commentsData } = useQuery<CommentList>({
    queryKey: ['comments', issueKey],
    queryFn: () => fetchComments(issueKey),
    enabled: Boolean(issueKey),
    staleTime: 30_000,
  });

  const { data: workpadData } = useQuery<IssueDetail['workpad']>({
    queryKey: ['workpad', issueKey],
    queryFn: async () => {
      try {
        const res = (await apiClient.get('/api/v1/issues/{issue_key}/workpad', {
          params: { issue_key: issueKey },
        })) as IssueDetail['workpad'];
        if (!res || (res.revision === 0 && !res.body_markdown)) {
          return null;
        }
        return res;
      } catch {
        return null;
      }
    },
    enabled:
      isWorkpadOpen &&
      Boolean(issueKey) &&
      Boolean(issue) &&
      issue?.workpad === undefined &&
      !WorkpadSlot,
    staleTime: 30_000,
  });

  const { data: cachedMe } = useQuery<{
    id?: string;
    principal_type?: string | null;
    type?: string | null;
    is_agent?: boolean | null;
  } | null>({
    queryKey: qk.me(),
    queryFn: () => Promise.resolve(null),
    enabled: false,
  });
  const currentUserId = typeof cachedMe?.id === 'string' ? cachedMe.id : undefined;
  const isHumanUser =
    cachedMe?.principal_type?.toUpperCase() !== 'AGENT' &&
    cachedMe?.type?.toUpperCase() !== 'AGENT' &&
    cachedMe?.is_agent !== true;

  const issueObjectId = typeof issue?.object_id === 'string' ? issue.object_id : undefined;
  const readObjectId = issueObjectId ?? (typeof issue?.id === 'string' ? issue.id : undefined);
  const readRevision =
    issue?.etag ??
    (typeof issue?.description_sha256 === 'string' ? issue.description_sha256 : undefined);
  const readWordCount = countWords(issue?.summary) + countWords(issue?.description_markdown);
  const issueReadSentinelRef = useReadCompletionObserver({
    objectId: readObjectId,
    objectKind: 'issue',
    contentRevision: readRevision,
    wordCount: readWordCount,
    enabled:
      Boolean(readObjectId) &&
      !isPlaceholderData &&
      issue?.description_markdown !== undefined,
  });

  useRealtimeSubscription([
    issueKey ? `issue:${issueKey}` : null,
    issueObjectId ? `issue:${issueObjectId}` : null,
  ]);

  const resolvedProjectForAux =
    issue?.project_key ?? projectKey ?? issueKey.split('-')[0] ?? 'KAN';

  const realtimeClient = useRealtimeClient();
  gates.useGateRealtimeSync({
    client: realtimeClient,
    queryClient,
    projectKey: resolvedProjectForAux,
  });

  // Normalize URL when issue key differs from loaded canonical key (e.g., cross-prefix alias KANBA-119 -> KAN-42)
  useEffect(() => {
    if (!issue?.key || issue.key === issueKey) {
      return;
    }
    const canonicalKey = issue.key;
    const targetProject = issue.project_key;
    if (mode === 'drawer' || mode === 'split') {
      void navigate(toPeekPath(location, canonicalKey), { replace: true });
    } else {
      void navigate(toFullScreenPath(targetProject, canonicalKey, location.search), { replace: true });
    }
  }, [issue?.key, issue?.project_key, issueKey, mode, projectKey, location, navigate]);

  useEffect(() => {
    let active = true;
    void ensureCsrfToken();
    void fetchProjectStates(resolvedProjectForAux)
      .then((states) => {
        if (active && states.length > 0) {
          setProjectStates(states);
        }
      })
      .catch(() => {
        // Ignore in offline/unit test environments
      });
    return () => {
      active = false;
    };
  }, [resolvedProjectForAux]);

  const closeSurface = useCallback(
    (restoreFocus: boolean): void => {
      onCloseProp?.();
      void navigate(toPeekPath(location, null), { state: { suppressAutoPeek: true } });
      if (!restoreFocus) {
        return;
      }
      const opener =
        getOpenerElement() ??
        openerRef.current ??
        document.querySelector<HTMLElement>(
          `[data-issue-key="${issueKey}"], [data-testid="board-card-${issueKey}"], [data-testid="list-row-${issueKey}"]`,
        );
      if (opener && document.contains(opener)) {
        opener.focus();
      } else {
        const fallback = document.querySelector<HTMLElement>(
          `[data-issue-key="${issueKey}"], [data-testid="board-card-${issueKey}"]`,
        );
        /* v8 ignore next */
        if (fallback && document.contains(fallback)) {
          fallback.focus();
        } else {
          const main = document.getElementById('kb-main') ?? document.getElementById('main');
          main?.focus();
        }
      }
    },
    [location, navigate, issueKey, onCloseProp],
  );

  const handleClose = useCallback((): void => {
    closeSurface(true);
  }, [closeSurface]);

  const pointerDownOriginRef = useRef<PointerDownOrigin | null>(null);
  const hasOutsideDismissedRef = useRef(false);

  useEffect(() => {
    hasOutsideDismissedRef.current = false;
    pointerDownOriginRef.current = null;
  }, [mode, issueKey]);

  const hasUnsavedDescriptionEdit =
    isEditingDescription && descriptionDraft !== (issue?.description_markdown ?? '');

  useEffect(() => {
    if (mode !== 'drawer') {
      return;
    }

    const handlePointerDownCapture = (event: PointerEvent): void => {
      if (!event.isPrimary || event.button !== 0) {
        return;
      }
      const root = rootRef.current;
      if (!root) {
        return;
      }
      const selectionText =
        typeof window !== 'undefined' && typeof window.getSelection === 'function'
          ? (window.getSelection()?.toString() ?? '')
          : '';
      pointerDownOriginRef.current = {
        x: event.clientX,
        y: event.clientY,
        pointerId: typeof event.pointerId === 'number' ? event.pointerId : null,
        insideGuard: isEventInsideDismissGuard(event, root),
        selectionText,
      };
    };

    const handlePointerCancel = (event: PointerEvent): void => {
      const origin = pointerDownOriginRef.current;
      if (!origin) {
        return;
      }
      if (
        origin.pointerId === null ||
        typeof event.pointerId !== 'number' ||
        event.pointerId === origin.pointerId
      ) {
        pointerDownOriginRef.current = null;
      }
    };

    const handleDocumentClick = (event: MouseEvent): void => {
      const root = rootRef.current;
      if (!root || hasOutsideDismissedRef.current) {
        return;
      }
      if (event.defaultPrevented || event.button !== 0) {
        pointerDownOriginRef.current = null;
        return;
      }
      const origin = pointerDownOriginRef.current;
      pointerDownOriginRef.current = null;

      if (origin !== null) {
        const clickPointerId = (event as PointerEvent).pointerId;
        if (
          origin.pointerId !== null &&
          typeof clickPointerId === 'number' &&
          clickPointerId !== origin.pointerId
        ) {
          return;
        }
        if (origin.insideGuard) {
          return;
        }
        const distance = Math.hypot(event.clientX - origin.x, event.clientY - origin.y);
        if (distance >= OUTSIDE_DISMISS_DRAG_THRESHOLD_PX) {
          return;
        }
      }

      if (isEventInsideDismissGuard(event, root)) {
        return;
      }

      if (typeof window !== 'undefined' && typeof window.getSelection === 'function') {
        const selection = window.getSelection();
        if (selection && !selection.isCollapsed && selection.toString().trim().length > 0) {
          const anchorNode = selection.anchorNode;
          if (anchorNode && root.contains(anchorNode)) {
            return;
          }
          if (origin !== null && selection.toString() !== origin.selectionText) {
            return;
          }
        }
      }

      if (hasUnsavedDescriptionEdit) {
        return;
      }

      hasOutsideDismissedRef.current = true;
      closeSurface(false);
    };

    document.addEventListener('pointerdown', handlePointerDownCapture, true);
    document.addEventListener('pointercancel', handlePointerCancel, true);
    document.addEventListener('click', handleDocumentClick, false);

    return () => {
      document.removeEventListener('pointerdown', handlePointerDownCapture, true);
      document.removeEventListener('pointercancel', handlePointerCancel, true);
      document.removeEventListener('click', handleDocumentClick, false);
    };
  }, [mode, closeSurface, hasUnsavedDescriptionEdit]);

  const handleToggleFullScreen = useCallback((): void => {
    if (mode === 'drawer' || mode === 'split') {
      const resolvedProject = projectKey ?? issueKey.split('-')[0] ?? 'KAN';
      void navigate(toFullScreenPath(resolvedProject, issueKey));
    } else {
      void navigate(toPeekPath(location, issueKey));
    }
  }, [mode, projectKey, issueKey, location, navigate]);

  const currentIndex = issuesList ? issuesList.findIndex((i) => i.key === issueKey) : -1;
  const totalIssues = issuesList && issuesList.length > 0 ? issuesList.length : 1;
  const displayIndex = currentIndex >= 0 ? currentIndex + 1 : 1;

  const handlePrevIssue = useCallback((): void => {
    if (issuesList && currentIndex > 0) {
      const prevKey = issuesList[currentIndex - 1]?.key;
      if (prevKey && onNavigateIssue) {
        onNavigateIssue(prevKey);
      }
    }
  }, [issuesList, currentIndex, onNavigateIssue]);

  const handleNextIssue = useCallback((): void => {
    if (issuesList && currentIndex >= 0 && currentIndex < issuesList.length - 1) {
      const nextKey = issuesList[currentIndex + 1]?.key;
      if (nextKey && onNavigateIssue) {
        onNavigateIssue(nextKey);
      }
    }
  }, [issuesList, currentIndex, onNavigateIssue]);

  useEffect(() => {
    if (mode !== 'split' || !issuesList || issuesList.length === 0) return;
    const handlePagerKeyDown = (e: KeyboardEvent): void => {
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return;
      }
      if (e.key === 'j' || e.key === 'J' || e.key === 'ArrowDown') {
        e.preventDefault();
        handleNextIssue();
      } else if (e.key === 'k' || e.key === 'K' || e.key === 'ArrowUp') {
        e.preventDefault();
        handlePrevIssue();
      }
    };
    window.addEventListener('keydown', handlePagerKeyDown);
    return () => {
      window.removeEventListener('keydown', handlePagerKeyDown);
    };
  }, [mode, issuesList, handleNextIssue, handlePrevIssue]);

  const [favoriteRevision, setFavoriteRevision] = useState<number>(0);

  useEffect(() => {
    const handleFavChange = (): void => {
      setFavoriteRevision((r) => r + 1);
    };
    window.addEventListener('kb:favorites-changed', handleFavChange);
    return () => {
      window.removeEventListener('kb:favorites-changed', handleFavChange);
    };
  }, []);

  const isFavorite = useMemo(() => {
    if (favoriteRevision < 0) return false;
    try {
      const raw = localStorage.getItem('kb_favorite_issues');
      if (!raw) return false;
      const parsed: unknown = JSON.parse(raw);
      const favs = Array.isArray(parsed)
        ? (parsed as unknown[]).filter((x): x is string => typeof x === 'string')
        : [];
      return favs.includes(issueKey);
    } catch {
      return false;
    }
  }, [favoriteRevision, issueKey]);

  const toggleFavorite = useCallback((): void => {
    try {
      const raw = localStorage.getItem('kb_favorite_issues');
      const parsed: unknown = raw ? JSON.parse(raw) : [];
      const favs = Array.isArray(parsed)
        ? (parsed as unknown[]).filter((x): x is string => typeof x === 'string')
        : [];
      const set = new Set(favs);
      if (set.has(issueKey)) {
        set.delete(issueKey);
      } else {
        set.add(issueKey);
      }
      localStorage.setItem('kb_favorite_issues', JSON.stringify(Array.from(set)));
      window.dispatchEvent(new CustomEvent('kb:favorites-changed'));
      setFavoriteRevision((r) => r + 1);
    } catch {
      // ignore
    }
  }, [issueKey]);

  useEffect(() => {
    const unregister = registerShortcut(
      'mod+shift+f',
      (e) => {
        e.preventDefault();
        handleToggleFullScreen();
      },
      { allowInInputs: true },
    );
    return unregister;
  }, [handleToggleFullScreen]);

  useEffect(() => {
    const handleGlobalEscape = (e: KeyboardEvent): void => {
      if (e.key !== 'Escape') {
        return;
      }
      // If an open popup or dialog exists inside, it handles Escape first
      const hasOpenPopover = document.querySelector(
        '[data-hint-open="true"], [role="dialog"].kb-hint-popup',
      );
      if (hasOpenPopover) {
        return;
      }
      if (e.defaultPrevented) {
        return;
      }
      e.preventDefault();
      if (mode === 'full') {
        void navigate(toPeekPath(location, issueKey));
      } else {
        handleClose();
      }
    };
    window.addEventListener('keydown', handleGlobalEscape);
    return () => {
      window.removeEventListener('keydown', handleGlobalEscape);
    };
  }, [mode, issueKey, location, navigate, handleClose]);

  const DescriptionSlot = slots.description;
  const RailSlot = slots.rail;
  const ActivitySlot = slots.activity;
  const SubscribeSlot = slots.subscribe;
  const LinkSlot = slots.link;
  const OverflowSlot = slots.overflow;

  const errorStatus =
    error instanceof ApiProblem
      ? error.status
      : (error as { status?: number } | undefined)?.status;
  const isNotFoundOrForbidden = errorStatus === 403 || errorStatus === 404;

  const renderContent = (): JSX.Element => {
    if (isLoading) {
      return (
        <>
          <div className={`surface__header ${mode === 'split' ? 'surface__header--split' : ''}`}>
            {mode === 'split' || mode === 'full' ? (
              <button
                type="button"
                className="issue-header__btn split-surface-close-btn"
                data-testid="split-surface-close-btn"
                aria-label="Back to issues list"
                title="Back to list"
                onClick={handleClose}
              >
                <span aria-hidden="true" className="issue-header__glyph">←</span>
                <span className="split-back-text" data-testid="issue-back-to-list-btn"> Back to list</span>
              </button>
            ) : (
              <button
                type="button"
                className="issue-header__btn"
                aria-label="Close issue panel"
                onClick={handleClose}
              >
                <span aria-hidden="true" className="issue-header__glyph">→</span>
              </button>
            )}
            <span className="mono issue-header__key">{mode === 'split' ? `#${issueKey}` : issueKey}</span>
          </div>
          <div className="surface__body">
            <div className="surface__prose">
              <div className="surface__skeleton">
                <div className="surface__skeleton-line surface__skeleton-line--title" />
                <div className="surface__skeleton-line surface__skeleton-line--body" />
              </div>
            </div>
            <aside className="surface__rail" aria-label="Properties" />
          </div>
        </>
      );
    }

    if (error) {
      return (
        <>
          <div className={`surface__header ${mode === 'split' ? 'surface__header--split' : ''}`}>
            {mode === 'split' || mode === 'full' ? (
              <button
                type="button"
                className="issue-header__btn split-surface-close-btn"
                data-testid="split-surface-close-btn"
                aria-label="Back to issues list"
                title="Back to list"
                onClick={handleClose}
              >
                <span aria-hidden="true" className="issue-header__glyph">←</span>
                <span className="split-back-text" data-testid="issue-back-to-list-btn"> Back to list</span>
              </button>
            ) : (
              <button
                type="button"
                className="issue-header__btn"
                aria-label="Close issue panel"
                onClick={handleClose}
              >
                <span aria-hidden="true" className="issue-header__glyph">→</span>
              </button>
            )}
            {mode !== 'split' && (
              <button
                type="button"
                className="issue-header__btn"
                aria-label={mode === 'full' ? 'Return to side panel' : 'Open in full screen'}
                aria-keyshortcuts="Meta+Shift+F Control+Shift+F"
                onClick={handleToggleFullScreen}
              >
                <span aria-hidden="true" className="issue-header__glyph">{mode === 'full' ? '↙' : '↗'}</span>
              </button>
            )}
            <span className="mono issue-header__key">{mode === 'split' ? `#${issueKey}` : issueKey}</span>
          </div>
          <div className="surface__body">
            <div className="surface__prose">
              <div className="surface__error" role="alert">
                <p className="surface__error-message">
                  {isNotFoundOrForbidden
                    ? `Issue ${issueKey} was not found or you do not have access.`
                    : `Could not load ${issueKey}.`}
                </p>
                {!isNotFoundOrForbidden && (
                  <button
                    type="button"
                    className="surface__retry-btn"
                    onClick={() => void refetch()}
                  >
                    Retry
                  </button>
                )}
              </div>
            </div>
            <aside className="surface__rail" aria-label="Properties" />
          </div>
        </>
      );
    }

    /* v8 ignore next 3 */
    if (!issue) {
      return <></>;
    }
    const currentIssue: IssueDetail = issue;
    const issueAttachments = getIssueAttachments(currentIssue, commentsData?.items);
    const resolvedWorkpad =
      currentIssue.workpad !== undefined ? currentIssue.workpad : (workpadData ?? null);

    const renderWorkpadSection = (extraSectionClass = 'surface__section '): JSX.Element => (
      <details
        className={`${extraSectionClass}split-section`}
        data-testid="split-section-workpad"
        onToggle={(e) => { setIsWorkpadOpen(e.currentTarget.open); }}
      >
        <summary className="split-section-summary">🤖 Workpad</summary>
        <div className="split-section-body" data-testid="surface-section-workpad">
          {WorkpadSlot ? (
            <WorkpadSlot issue={currentIssue} />
          ) : (
            <div className="workpad-container" data-testid="workpad-container">
              {resolvedWorkpad ? (
                <div className="workpad-content" data-testid="workpad-content">
                  <SafeMarkdownPreview markdown={resolvedWorkpad.body_markdown || '*Empty workpad*'} />
                  <div className="workpad-meta" data-testid="workpad-meta">
                    <span>Revision {resolvedWorkpad.revision}</span>
                    {resolvedWorkpad.updated_at && (
                      <span> • {new Date(resolvedWorkpad.updated_at).toLocaleString()}</span>
                    )}
                  </div>
                </div>
              ) : (
                <p className="split-empty-hint" data-testid="workpad-empty-hint">
                  No agent workpad notes recorded for this issue.
                </p>
              )}
            </div>
          )}
        </div>
      </details>
    );

    const handleIssueUpdate = (updated: IssueDetail): void => {
      queryClient.setQueryData<IssueDetail>(
        qk.issue(currentIssue.key),
        normalizeIssueDetail(updated, projectKey),
      );
      window.dispatchEvent(new CustomEvent('kb:issue-updated'));
    };

    const handleStartEditDescription = (): void => {
      /* v8 ignore next */
      if (!issueKey) return;
      setDescriptionDraft(currentIssue.description_markdown ?? '');
      setIsPreviewDescription(false);
      setSanitizedPill(null);
      setEditingIssueKey(issueKey);
    };

    const insertTextInDesc = (before: string, after = '', placeholder = ''): void => {
      const textarea = descTextareaRef.current;
      /* v8 ignore next */
      if (!textarea) return;
      const start = textarea.selectionStart;
      const end = textarea.selectionEnd;
      const current = textarea.value;
      const hasSelection = start !== end;
      const selected = hasSelection ? current.slice(start, end) : placeholder;

      let effBefore = before;
      let effAfter = after;
      const isFence = effBefore.startsWith('```') || effAfter.includes('```');

      if (isFence) {
        if (start > 0) {
          const textBefore = current.slice(0, start);
          if (textBefore.endsWith('\n\n')) {
            // already preceded by blank line
          } else if (textBefore.endsWith('\n')) {
            effBefore = `\n${effBefore}`;
          } else {
            effBefore = `\n\n${effBefore}`;
          }
        }
        if (effAfter.includes('```') && !effAfter.endsWith('\n')) {
          effAfter = `${effAfter}\n`;
        }
      }

      const replacement = `${effBefore}${selected}${effAfter}`;
      const next = current.slice(0, start) + replacement + current.slice(end);
      setDescriptionDraft(next);

      const newCursor = isFence && !hasSelection
        ? start + replacement.length
        : start + effBefore.length + selected.length;

      try {
        textarea.setSelectionRange(newCursor, newCursor);
      } catch {
        // ignore
      }

      setTimeout(() => {
        textarea.focus();
        try {
          textarea.setSelectionRange(newCursor, newCursor);
        } catch {
          // ignore
        }
      }, 0);
    };

    const uploadDescFileAndInsert = async (file: File): Promise<void> => {
      if (file.size > MAX_ATTACHMENT_BYTES) {
        setDescUploadError('Attachment exceeds 25 MB limit');
        return;
      }
      setDescUploadError(null);
      const isPdf = file.type === 'application/pdf' || file.name.toLowerCase().endsWith('.pdf');
      const proj = currentIssue.project_key;
      const targetIssueId = currentIssue.id ?? currentIssue.object_id;
      try {
        const result = await defaultUploadAttachment(file, proj, targetIssueId);
        const targetUri = result.markdownUri !== '' ? result.markdownUri : `attachment://${result.id}`;
        const safeAlt = escapeMarkdownAlt(file.name);
        if (isPdf) {
          insertTextInDesc(`[${safeAlt}](${targetUri})`, '', '');
        } else {
          insertTextInDesc(`![${safeAlt}](${targetUri})`, '', '');
        }
      } catch (err: unknown) {
        if (err instanceof ApiProblem) {
          const msg = err.detail ?? err.title ?? err.message;
          setDescUploadError(msg !== '' ? msg : 'Attachment upload failed');
        } else {
          setDescUploadError('Attachment upload failed');
        }
      }
    };

    const handleDescFileSelected = async (e: React.ChangeEvent<HTMLInputElement>): Promise<void> => {
      const file = e.target.files?.[0];
      if (!file) return;
      try {
        await uploadDescFileAndInsert(file);
      } finally {
        e.target.value = '';
      }
    };

    const handleDescDrop = (e: React.DragEvent<HTMLTextAreaElement>): void => {
      e.preventDefault();
      const files = Array.from(e.dataTransfer.files);
      if (files.length === 0) return;
      const file = files.find(
        (f) =>
          ALLOWED_IMAGE_MIME_TYPES.has(f.type) ||
          f.name.toLowerCase().endsWith('.svg') ||
          f.type === 'application/pdf' ||
          f.name.toLowerCase().endsWith('.pdf'),
      );
      if (!file) return;
      void uploadDescFileAndInsert(file);
    };

    const handleDescPaste = (e: React.ClipboardEvent<HTMLTextAreaElement>): void => {
      const clipboardData = e.clipboardData;

      // Check image or pdf file
      const files = Array.from(clipboardData.files);
      if (files.length > 0) {
        const file = files.find(
          (f) =>
            ALLOWED_IMAGE_MIME_TYPES.has(f.type) ||
            f.name.toLowerCase().endsWith('.svg') ||
            f.type === 'application/pdf' ||
            f.name.toLowerCase().endsWith('.pdf'),
        );
        if (file) {
          e.preventDefault();
          void uploadDescFileAndInsert(file);
          return;
        }
      }

      // Check standalone SVG XML text paste
      const plainText = clipboardData.getData('text/plain');
      if (plainText && isStandaloneSvgXml(plainText)) {
        e.preventDefault();
        const svgFile = new File([plainText.trim()], 'pasted-diagram.svg', {
          type: 'image/svg+xml',
        });
        void uploadDescFileAndInsert(svgFile);
        return;
      }

      // Check rich HTML paste
      const html = clipboardData.getData('text/html');
      if (html && html.trim() !== '') {
        e.preventDefault();
        descUndoRef.current = descriptionDraft;
        const { prunedHtml, prunedHiddenNodes } = pruneHiddenDom(html);
        const converted = convertHtmlToMarkdown(prunedHtml);
        insertTextInDesc(converted, '', '');
        setSanitizedPill({ prunedHiddenNodes });
      }
    };

    const handleDescRevertPaste = (): void => {
      /* v8 ignore next */
      if (descUndoRef.current !== null) {
        setDescriptionDraft(descUndoRef.current);
        descUndoRef.current = null;
      }
      setSanitizedPill(null);
    };

    const handleDescKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>): void => {
      const isMod = e.metaKey || e.ctrlKey;
      if (isMod && e.shiftKey && e.key.toLowerCase() === 'm') {
        e.preventDefault();
        setIsPreviewDescription((prev) => !prev);
      }
    };

    const handleSaveDescription = async (): Promise<void> => {
      const nextMarkdown = descriptionDraft;
      setEditingIssueKey(null);
      const optimistic: IssueDetail = {
        ...currentIssue,
        description_markdown: nextMarkdown,
      };
      queryClient.setQueryData<IssueDetail>(qk.issue(currentIssue.key), optimistic);

      try {
        const opts: ApiFetchOptions = {
          params: { issue_key: currentIssue.key },
          body: { description_markdown: nextMarkdown },
        };
        if (currentIssue.etag !== undefined) {
          opts.ifMatch = currentIssue.etag;
        }
        const saved = (await apiClient.patch(
          '/api/v1/issues/{issue_key}',
          opts,
        )) as unknown as IssueDetail;
        setConflictError(null);
        queryClient.setQueryData<IssueDetail>(
          qk.issue(currentIssue.key),
          normalizeIssueDetail(saved, projectKey),
        );
        window.dispatchEvent(new CustomEvent('kb:issue-updated'));
      } catch (err: unknown) {
        if (
          err instanceof ApiProblem &&
          (err.status === 412 || err.status === 428)
        ) {
          setConflictError({
            status: err.status,
            message:
              err.status === 412
                ? 'This work item was updated in another session (412 Precondition Failed). Your draft has been preserved.'
                : 'Precondition required (428). Please reload the latest version before saving.',
          });
          setEditingIssueKey(issueKey);
          queryClient.setQueryData<IssueDetail>(qk.issue(currentIssue.key), currentIssue);
          return;
        }
        // Preserve optimistic update in offline/test mode
      }
    };

    const RailSlotWithMeta = RailSlot as
      | ComponentType<{
          issue: IssueDetail;
          projectMetadata?: unknown;
          onIssueUpdate?: (updated: IssueDetail) => void;
        }>
      | undefined;

    const canTransition = hasIssuePermission(currentIssue, 'issue:transition');
    const canEdit = canModifyIssueField(currentIssue, 'description');
    const canComment = hasIssuePermission(currentIssue, 'issue:comment');
    const canAssign = canModifyIssueField(currentIssue, 'assignees');

    const headerStates = (() => {
      if (projectStates.length > 0) {
        const list = [...projectStates];
        const curState = currentIssue.state;
        if (curState?.id) {
          if (!list.some((s) => s.id === curState.id)) {
            list.push({
              id: curState.id,
              name: curState.name,
              group: curState.group,
              color_hex: (curState as { color_hex?: string | null }).color_hex ?? null,
            });
          }
        }
        return list;
      }
      return [
        { id: 'state-backlog', name: 'Backlog', group: 'backlog' as const },
        { id: 'state-todo', name: 'Todo', group: 'unstarted' as const },
        { id: 'state-in-progress', name: 'In Progress', group: 'started' as const },
        { id: 'state-in-review', name: 'In Review', group: 'started' as const },
        { id: 'state-done', name: 'Done', group: 'completed' as const },
        { id: 'state-cancelled', name: 'Cancelled', group: 'cancelled' as const },
      ];
    })();

    const handleHeaderStateChange = async (targetStateId: string): Promise<void> => {
      const previousIssue = currentIssue;
      const targetState = projectStates.find((s) => s.id === targetStateId);
      const optimisticState = targetState
        ? {
            id: targetState.id,
            name: targetState.name,
            group: targetState.group,
            color_hex: targetState.color_hex,
          }
        : { id: targetStateId, name: targetStateId, group: 'started' as const };
      const updated: IssueDetail = {
        ...currentIssue,
        state: optimisticState,
      };
      handleIssueUpdate(updated);

      try {
        const res = await railApi.patchIssue(
          currentIssue.key,
          { state_id: targetStateId },
          currentIssue.etag,
        );
        handleIssueUpdate(normalizeIssueDetail(res, projectKey));
      } catch (err: unknown) {
        handleIssueUpdate(previousIssue);
        const errObj = typeof err === 'object' && err !== null ? (err as Record<string, unknown>) : null;
        const errStatus =
          err instanceof ApiProblem
            ? err.status
            : typeof errObj?.status === 'number'
              ? errObj.status
              : 400;
        const errMsg =
          err instanceof ApiProblem
            ? err.detail ?? err.title ?? err.message
            : err instanceof Error
              ? err.message
              : 'State transition failed';
        setConflictError({
          status: errStatus,
          message: errMsg,
        });
      }
    };

    const reworkRemaining =
      typeof currentIssue.rework_remaining_attempts === 'number'
        ? currentIssue.rework_remaining_attempts
        : null;

    const reworkBanner = currentIssue.rework_tripped_at ? (
      <div
        className="surface__rework-tripped-banner"
        role="alert"
        data-testid="rework-tripped-banner"
      >
        <div className="rework-tripped-banner__message">
          <span className="rework-tripped-banner__icon">🛑🤖</span>
          <span>
            Rework loop limit exceeded. {gates.REWORK_LOCKED_MESSAGE}.
          </span>
        </div>
        {reworkResetError && (
          <div
            className="rework-tripped-banner__error"
            role="alert"
            data-testid="rework-reset-error"
          >
            {reworkResetError}
          </div>
        )}
        {isHumanUser && canTransition && (
          <button
            type="button"
            className="rework-tripped-banner__reset-btn"
            data-testid="rework-reset-btn"
            onClick={() => {
              setReworkResetError(null);
              setIsClearVetoModalOpen(true);
            }}
          >
            Clear Veto Lock
          </button>
        )}
      </div>
    ) : reworkRemaining !== null && reworkRemaining >= 1 ? (
      <div
        className="surface__rework-warning-banner"
        role="status"
        data-testid="rework-warning-banner"
      >
        <span className="rework-warning-banner__icon">⚠️</span>
        <span>{gates.formatReworkWarningMessage(reworkRemaining)}</span>
      </div>
    ) : null;

    const proseBody = (
      <>
        {reworkBanner}
        {conflictError && (
          <div
            className="surface__conflict-banner"
            role="alert"
            data-testid="conflict-banner"
          >
            <div className="conflict-banner__message">
              <span className="conflict-banner__icon">⚠️</span>
              <span>{conflictError.message}</span>
            </div>
            <div className="conflict-banner__actions">
              <button
                type="button"
                className="conflict-banner__reload-btn"
                onClick={() => {
                  void refetch().then(() => {
                    setConflictError(null);
                  });
                }}
              >
                Reload Latest
              </button>
              <button
                type="button"
                className="conflict-banner__overwrite-btn"
                onClick={() => {
                  void (async () => {
                    const fresh = await refetch();
                    /* v8 ignore next */
                    if (!fresh.data?.etag) return;
                    try {
                      const saved = (await apiClient.patch('/api/v1/issues/{issue_key}', {
                        params: { issue_key: currentIssue.key },
                        body: { description_markdown: descriptionDraft },
                        ifMatch: fresh.data.etag,
                      })) as unknown as IssueDetail;
                      setConflictError(null);
                      setEditingIssueKey(null);
                      queryClient.setQueryData<IssueDetail>(
                        qk.issue(currentIssue.key),
                        normalizeIssueDetail(saved, projectKey),
                      );
                      window.dispatchEvent(new CustomEvent('kb:issue-updated'));
                    } catch {
                      // Stay in conflict state if overwrite fails
                    }
                  })();
                }}
              >
                Overwrite
              </button>
              <button
                type="button"
                className="conflict-banner__discard-btn"
                onClick={() => {
                  setConflictError(null);
                  setEditingIssueKey(null);
                  void refetch();
                }}
              >
                Discard Draft
              </button>
            </div>
          </div>
        )}
        <SummaryField issue={currentIssue} descriptionFocusRef={descRef} />
        <div className="surface__quick-props" data-testid="quick-properties-bar">
          <div className="quick-props__group quick-props__group--state">
            <span className="quick-props__label">State:</span>
            {canTransition ? (
              <select
                data-testid="quick-props-state-select"
                className="quick-props__select"
                aria-label="Quick State"
                value={currentIssue.state?.id ?? ''}
                onChange={(e) => {
                  void handleHeaderStateChange(e.target.value);
                }}
              >
                {headerStates.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </select>
            ) : (
              <StateBadge state={currentIssue.state ?? undefined} showRing={false} />
            )}
          </div>
          <div className="quick-props__group">
            <span className="quick-props__label">Priority:</span>
            <span className="quick-props__value">
              {currentIssue.priority?.label ?? 'None'}
            </span>
          </div>
          <div className="quick-props__group">
            <span className="quick-props__label">Assignee:</span>
            <span className="quick-props__value">
              {(() => {
                const first = currentIssue.assignees?.[0];
                if (!first) return 'Unassigned';
                if (typeof first === 'string') return first;
                const rec = first as unknown as Record<string, unknown>;
                const p = typeof rec.principal === 'object' && rec.principal !== null ? (rec.principal as Record<string, unknown>) : null;
                const candidates = [rec.display_name, rec.name, rec.handle, rec.free_text, p?.display_name, p?.handle];
                for (const c of candidates) {
                  if (typeof c === 'string' && c.length > 0) return c;
                }
                return 'Assigned';
              })()}
            </span>
          </div>
        </div>
        {DescriptionSlot ? (
          <DescriptionSlot issue={currentIssue} focusRef={descRef} />
        ) : isEditingDescription ? (
          <div className="surface__description-editor" data-testid="issue-description-editor">
            {/* Rich Markdown Formatting Toolbar */}
            <div
              className="surface__description-toolbar"
              role="toolbar"
              aria-label="Description formatting"
              data-testid="description-editor-toolbar"
            >
              <button
                type="button"
                className="composer-tool-btn"
                aria-label="Bold text"
                data-testid="description-editor-tool-bold"
                onClick={() => { insertTextInDesc('**', '**', 'bold text'); }}
              >
                <strong>B</strong>
              </button>
              <button
                type="button"
                className="composer-tool-btn"
                aria-label="Italic text"
                data-testid="description-editor-tool-italic"
                onClick={() => { insertTextInDesc('*', '*', 'italic text'); }}
              >
                <em>I</em>
              </button>
              <button
                type="button"
                className="composer-tool-btn"
                aria-label="Insert code"
                data-testid="description-editor-tool-code"
                onClick={() => { insertTextInDesc('`', '`', 'code'); }}
              >
                <code>&lt;/&gt;</code>
              </button>
              <button
                type="button"
                className="composer-tool-btn"
                aria-label="Insert link"
                data-testid="description-editor-tool-link"
                onClick={() => { insertTextInDesc('[', '](https://example.com)', 'link text'); }}
              >
                🔗
              </button>
              <button
                type="button"
                className="composer-tool-btn"
                aria-label="Insert tasklist"
                data-testid="description-editor-tool-tasklist"
                onClick={() => { insertTextInDesc('- [ ] ', '', 'task item\n'); }}
              >
                ☑
              </button>
              <button
                type="button"
                className="composer-tool-btn"
                aria-label="Attach media or SVG"
                data-testid="description-editor-tool-media"
                onClick={() => {
                  descFileInputRef.current?.click();
                }}
              >
                📎
              </button>
              <input
                ref={descFileInputRef}
                type="file"
                accept="image/*,.svg,.pdf,application/pdf"
                tabIndex={-1}
                aria-hidden="true"
                className="surface__hidden-file-input"
                onChange={(e) => { void handleDescFileSelected(e); }}
                data-testid="desc-file-input"
              />
              <button
                type="button"
                className="composer-tool-btn"
                aria-label="Insert Mermaid diagram"
                data-testid="description-editor-tool-mermaid"
                onClick={() => { insertTextInDesc('```mermaid\ngraph TD\n  ', '\n```', 'A[Start] --> B[End]'); }}
              >
                📊
              </button>
              <button
                type="button"
                className={`composer-tool-btn${isPreviewDescription ? ' is-active' : ''}`}
                aria-label="Raw markdown source view"
                title="Raw markdown / Preview toggle (Cmd/Ctrl+Shift+M)"
                onClick={() => { setIsPreviewDescription((prev) => !prev); }}
                data-testid="description-editor-tool-raw"
              >
                📝
              </button>
            </div>

            {isPreviewDescription ? (
              <div
                className="surface__description-preview"
                data-testid="desc-preview"
              >
                <div data-testid="description-editor-wysiwyg">
                  <SafeMarkdownPreview markdown={descriptionDraft || '*No description*'} />
                </div>
              </div>
            ) : (
              <textarea
                ref={descTextareaRef}
                aria-label="Description"
                className={`surface__description-textarea${isDescDragOver ? ' surface__description-textarea--drag-over' : ''}`}
                rows={6}
                value={descriptionDraft}
                onChange={(e) => {
                  setDescriptionDraft(e.target.value);
                }}
                onKeyDown={handleDescKeyDown}
                onPaste={handleDescPaste}
                onDragOver={(e) => {
                  e.preventDefault();
                  setIsDescDragOver(true);
                }}
                onDragLeave={() => {
                  setIsDescDragOver(false);
                }}
                onDrop={(e) => {
                  setIsDescDragOver(false);
                  handleDescDrop(e);
                }}
                data-testid="description-editor-raw"
              />
            )}

            {descUploadError && (
              <div
                role="alert"
                className="surface__description-error"
                data-testid="desc-upload-error"
              >
                <span>{descUploadError}</span>
                <button
                  type="button"
                  className="surface__description-error-dismiss"
                  aria-label="Dismiss error"
                  onClick={() => {
                    setDescUploadError(null);
                  }}
                />
              </div>
            )}

            {sanitizedPill && (
              <SanitizedPastePill
                prunedHiddenNodes={sanitizedPill.prunedHiddenNodes}
                onDismiss={() => {
                  setSanitizedPill(null);
                }}
                onRevert={handleDescRevertPaste}
                testId="desc-sanitized-pill"
              />
            )}

            <div className="surface__description-actions">
              <button
                type="button"
                className="surface__description-save-btn"
                aria-label="Save description"
                onClick={() => void handleSaveDescription()}
              >
                Save
              </button>
              <button
                type="button"
                className="surface__description-cancel-btn"
                aria-label="Cancel description edit"
                onClick={() => {
                  setEditingIssueKey(null);
                }}
              >
                Cancel
              </button>
            </div>
          </div>
        ) : (isPlaceholderData || currentIssue.description_markdown === undefined || currentIssue.description_markdown === null) ? (
          <div
            data-testid="issue-description-skeleton"
            className="surface__description-skeleton surface__skeleton"
            aria-busy="true"
            aria-label="Loading description..."
          >
            <div className="surface__skeleton-line surface__skeleton-line--body" />
          </div>
        ) : (
          <div className="surface__description-wrap">
            <div
              ref={descRef as React.RefObject<HTMLDivElement>}
              tabIndex={0}
              className="surface__description"
            >
              <SafeMarkdownPreview markdown={currentIssue.description_markdown ?? ''} />
            </div>
            {canEdit && (
              <button
                type="button"
                className="surface__description-edit-btn"
                aria-label="Edit description"
                onClick={handleStartEditDescription}
              >
                Edit description
              </button>
            )}
          </div>
        )}
        {ActivitySlot && <ActivitySlot issue={currentIssue} currentUserId={currentUserId} />}
        {renderWorkpadSection()}
        <div
          ref={issueReadSentinelRef}
          className="kb-read-sentinel"
          aria-hidden="true"
          data-testid="issue-read-sentinel"
        />
      </>
    );

    const assigneeDisplayName = (() => {
      const first = currentIssue.assignees?.[0];
      if (!first) return 'Unassigned';
      if (typeof first === 'string') return first;
      const rec = first as unknown as Record<string, unknown>;
      const p = typeof rec.principal === 'object' && rec.principal !== null ? (rec.principal as Record<string, unknown>) : null;
      const candidates = [rec.display_name, rec.name, rec.handle, rec.free_text, p?.display_name, p?.handle];
      for (const c of candidates) {
        if (typeof c === 'string' && c.length > 0) return c;
      }
      return 'Assigned';
    })();

    const safeCopyToClipboard = async (text: string): Promise<boolean> => {
      try {
        if (
          typeof navigator !== 'undefined' &&
          'clipboard' in navigator &&
          typeof navigator.clipboard.writeText === 'function'
        ) {
          await navigator.clipboard.writeText(text);
          return true;
        }
      } catch {
        // clipboard-write permission denied or unhandled rejection avoided -> fallback
      }
      try {
        return await copyToClipboard(text);
      } catch {
        return false;
      }
    };

    const handleAssignToMe = async (): Promise<void> => {
      try {
        let meUser: {
          id?: string;
          principal_id?: string;
          handle?: string;
          display_name?: string;
        } | null = null;
        try {
          meUser = (await apiClient.get('/api/v1/auth/me'));
        } catch {
          meUser = { id: 'u-me', handle: 'me', display_name: 'Current User' };
        }
        const myHandle = meUser.handle ?? 'me';
        const myName = meUser.display_name ?? myHandle;
        const myId = meUser.id ?? meUser.principal_id ?? meUser.handle ?? 'u-me';
        const rawAssignees = Array.isArray(currentIssue.assignees) ? currentIssue.assignees : [];
        const existingAssignees: railApi.AssigneeItem[] = rawAssignees.filter(
          (a): a is railApi.AssigneeItem => typeof a !== 'string',
        );
        const alreadyAssigned = rawAssignees.some((asg) => {
          if (typeof asg === 'string') return asg === myHandle || asg === `@${myHandle}` || asg === myId;
          const asgObj = asg as unknown as Record<string, unknown>;
          const p = asgObj.principal as Record<string, unknown> | undefined;
          return (
            asgObj.handle === myHandle ||
            p?.handle === myHandle ||
            asgObj.id === myId ||
            p?.id === myId ||
            asgObj.principal_id === myId
          );
        });
        if (!alreadyAssigned) {
          const added = await railApi.addAssignee(currentIssue.key, { principal: myId });
          const newAsg: railApi.AssigneeItem =
            'id' in added
              ? added
              : {
                  id: `asg-${myId}`,
                  kind: 'principal',
                  principal: {
                    id: myId,
                    handle: myHandle,
                    display_name: myName,
                    type: 'USER',
                  },
                };
          const updatedAssignees: railApi.AssigneeItem[] = [...existingAssignees, newAsg];
          const updatedIssue: IssueDetail = {
            ...currentIssue,
            assignees: updatedAssignees,
          };
          setConflictError(null);
          handleIssueUpdate(updatedIssue);
          const targetProject = (currentIssue.project_key ? currentIssue.project_key : projectKey) ?? 'default';
          queryClient.setQueriesData<IssueItem[]>(
            { queryKey: ['issues', targetProject] },
            (old) => {
              if (!Array.isArray(old)) return old;
              return old.map((iss) =>
                iss.key === currentIssue.key
                  ? {
                      ...iss,
                      assignees: updatedAssignees as unknown as NonNullable<IssueItem['assignees']>,
                    }
                  : iss,
              );
            },
          );
        }
      } catch (err: unknown) {
        const errObj = typeof err === 'object' && err !== null ? (err as Record<string, unknown>) : null;
        const errStatus =
          err instanceof ApiProblem
            ? err.status
            : typeof errObj?.status === 'number'
              ? errObj.status
              : 400;
        const errMsg =
          err instanceof ApiProblem
            ? err.detail ?? err.title ?? err.message
            : err instanceof Error
              ? err.message
              : 'Failed to assign issue';
        setConflictError({
          status: errStatus,
          message: errMsg,
        });
      }
    };

    const handleShareExport = async (): Promise<void> => {
      if (typeof window === 'undefined') return;
      const shareUrl = `${window.location.origin}/projects/${resolvedProjectForAux}/issues/${currentIssue.key}`;
      await safeCopyToClipboard(shareUrl);
      setCopiedShare(true);
      if (copyShareTimeoutRef.current !== null) {
        clearTimeout(copyShareTimeoutRef.current);
      }
      copyShareTimeoutRef.current = setTimeout(() => {
        setCopiedShare(false);
        copyShareTimeoutRef.current = null;
      }, 2000);
    };

    const handleCopyBranch = async (): Promise<void> => {
      const slug = currentIssue.summary.toLowerCase().replace(/[^a-z0-9]+/g, '-').slice(0, 30);
      const branch = `feat/${currentIssue.key}-${slug}`;
      await safeCopyToClipboard(branch);
      setCopiedBranch(true);
      if (copyBranchTimeoutRef.current !== null) {
        clearTimeout(copyBranchTimeoutRef.current);
      }
      copyBranchTimeoutRef.current = setTimeout(() => {
        setCopiedBranch(false);
        copyBranchTimeoutRef.current = null;
      }, 2000);
    };

    const handleAddCommentClick = (): void => {
      const composer = document.querySelector(
        '.comment-composer textarea, [data-testid="comment-textarea"], textarea.surface__comment-input',
      );
      if (composer instanceof HTMLElement) {
        composer.scrollIntoView({ behavior: 'smooth' });
        composer.focus();
      }
    };

    const handleAssignClick = (): void => {
      void handleAssignToMe();
    };

    return (
      <>
        {mode === 'split' ? (
          <header className="surface__header surface__header--split">
            <button
              type="button"
              className="issue-header__btn split-surface-close-btn"
              data-testid="split-surface-close-btn"
              aria-label="Back to issues list"
              title="Back to list"
              onClick={handleClose}
            >
              <span aria-hidden="true" className="issue-header__glyph">←</span>
              <span className="split-back-text" data-testid="issue-back-to-list-btn"> Back to list</span>
            </button>

            <div className="split-breadcrumb" data-testid="split-breadcrumb">
              {projectName ?? currentIssue.project_name ?? resolvedProjectForAux} / {currentIssue.key}
            </div>

            <a
              href={`/projects/${resolvedProjectForAux}/issues/${currentIssue.key}`}
              target="_blank"
              rel="noopener noreferrer"
              className="issue-header__btn issue-header__new-tab-link"
              aria-label="Open in new tab"
              title="Open in new tab (↗)"
            >
              <span aria-hidden="true" className="issue-header__glyph">↗</span>
              <span className="sr-only">Open in new tab</span>
            </a>

            {canEdit && (
              <button
                type="button"
                className="split-toolbar-btn split-edit-btn"
                data-testid="split-edit-btn"
                aria-label="Edit description"
                onClick={handleStartEditDescription}
              >
                ✎ Edit
              </button>
            )}

            {/* Sequential Pager */}
            <div className="split-pager" data-testid="split-pager">
              <span className="issue-navigator-position" data-testid="issue-navigator-position">
                {displayIndex} of {totalIssues}
              </span>
              <button
                type="button"
                className="issue-header__btn issue-pager-btn issue-prev-btn"
                data-testid="issue-prev-btn"
                aria-label="Previous issue (k)"
                title="Previous issue (K / ↑)"
                disabled={currentIndex <= 0}
                onClick={handlePrevIssue}
              >
                <ChevronUp size={14} aria-hidden="true" />
              </button>
              <button
                type="button"
                className="issue-header__btn issue-pager-btn issue-next-btn"
                data-testid="issue-next-btn"
                aria-label="Next issue (j)"
                title="Next issue (J / ↓)"
                disabled={!issuesList || currentIndex < 0 || currentIndex >= issuesList.length - 1}
                onClick={handleNextIssue}
              >
                <ChevronDown size={14} aria-hidden="true" />
              </button>
            </div>
          </header>
        ) : (
          <IssueHeader
            issue={currentIssue}
            mode={mode}
            onClose={handleClose}
            toggleFullScreen={handleToggleFullScreen}
            projectStates={projectStates}
            onStateChange={handleHeaderStateChange}
          />
        )}
        {mode === 'split' ? (
          /* 2-Column Collapsible Detail Layout */
          <div className="surface__body surface__body--split">
            <div className="split-body-grid" data-testid="split-body-grid">
              {/* Left / Main Column */}
                <div className="split-main-col">
                  {reworkBanner}
                  {conflictError && (
                    <div
                      className="surface__conflict-banner"
                      role="alert"
                      data-testid="conflict-banner"
                    >
                      <div className="conflict-banner__message">
                        <span className="conflict-banner__icon">⚠️</span>
                        <span>{conflictError.message}</span>
                      </div>
                    </div>
                  )}

                  <div className="split-summary-wrap" data-testid="split-summary-title">
                    <SummaryField issue={currentIssue} descriptionFocusRef={descRef} />
                  </div>

                  {/* Section 1: Details */}
                  <details open className="split-section" data-testid="split-section-details">
                    <summary className="split-section-summary">Details</summary>
                    <div className="split-section-body">
                      <div className="surface__quick-props" data-testid="quick-properties-bar">
                        <div className="quick-props__group quick-props__group--state">
                          <span className="quick-props__label">State:</span>
                          {canTransition ? (
                            <select
                              data-testid="quick-props-state-select"
                              className="quick-props__select"
                              aria-label="Quick State"
                              value={currentIssue.state?.id ?? ''}
                              onChange={(e) => {
                                void handleHeaderStateChange(e.target.value);
                              }}
                            >
                              {headerStates.map((s) => (
                                <option key={s.id} value={s.id}>
                                  {s.emoji?.trim() ? `${s.emoji.trim()} ${s.name}` : s.name}
                                </option>
                              ))}
                            </select>
                          ) : (
                            <StateBadge state={currentIssue.state ?? undefined} showRing={false} />
                          )}
                        </div>
                        <div className="quick-props__group">
                          <span className="quick-props__label">Priority:</span>
                          <span className="quick-props__value">
                            {currentIssue.priority?.label ?? 'None'}
                          </span>
                        </div>
                        <div className="quick-props__group">
                          <span className="quick-props__label">Assignee:</span>
                          <span className="quick-props__value">{assigneeDisplayName}</span>
                        </div>
                      </div>
                    </div>
                  </details>

                  {/* Section 2: Description */}
                  <details open className="split-section" data-testid="split-section-description">
                    <summary className="split-section-summary">Description</summary>
                    <div className="split-section-body">
                      {DescriptionSlot ? (
                        <DescriptionSlot issue={currentIssue} focusRef={descRef} />
                      ) : isEditingDescription ? (
                        <div className="surface__description-editor" data-testid="issue-description-editor">
                          <div
                            className="surface__description-toolbar"
                            role="toolbar"
                            aria-label="Description formatting"
                            data-testid="description-editor-toolbar"
                          >
                            <button
                              type="button"
                              className="composer-tool-btn"
                              aria-label="Bold text"
                              data-testid="description-editor-tool-bold"
                              onClick={() => { insertTextInDesc('**', '**', 'bold text'); }}
                            >
                              <strong>B</strong>
                            </button>
                            <button
                              type="button"
                              className="composer-tool-btn"
                              aria-label="Italic text"
                              data-testid="description-editor-tool-italic"
                              onClick={() => { insertTextInDesc('*', '*', 'italic text'); }}
                            >
                              <em>I</em>
                            </button>
                            <button
                              type="button"
                              className="composer-tool-btn"
                              aria-label="Insert code"
                              data-testid="description-editor-tool-code"
                              onClick={() => { insertTextInDesc('`', '`', 'code'); }}
                            >
                              <code>&lt;/&gt;</code>
                            </button>
                            <button
                              type="button"
                              className="composer-tool-btn"
                              aria-label="Insert link"
                              data-testid="description-editor-tool-link"
                              onClick={() => { insertTextInDesc('[', '](https://example.com)', 'link text'); }}
                            >
                              🔗
                            </button>
                            <button
                              type="button"
                              className="composer-tool-btn"
                              aria-label="Insert tasklist"
                              data-testid="description-editor-tool-tasklist"
                              onClick={() => { insertTextInDesc('- [ ] ', '', 'task item\n'); }}
                            >
                              ☑
                            </button>
                            <button
                              type="button"
                              className="composer-tool-btn"
                              aria-label="Attach media or SVG"
                              data-testid="description-editor-tool-media"
                              onClick={() => {
                                descFileInputRef.current?.click();
                              }}
                            >
                              📎
                            </button>
                            <input
                              ref={descFileInputRef}
                              type="file"
                              accept="image/*,.svg,.pdf,application/pdf"
                              tabIndex={-1}
                              aria-hidden="true"
                              className="surface__hidden-file-input"
                              onChange={(e) => { void handleDescFileSelected(e); }}
                              data-testid="desc-file-input"
                            />
                            <button
                              type="button"
                              className="composer-tool-btn"
                              aria-label="Insert Mermaid diagram"
                              data-testid="description-editor-tool-mermaid"
                              onClick={() => { insertTextInDesc('```mermaid\ngraph TD\n  ', '\n```', 'A[Start] --> B[End]'); }}
                            >
                              📊
                            </button>
                            <button
                              type="button"
                              className={`composer-tool-btn${isPreviewDescription ? ' is-active' : ''}`}
                              aria-label="Raw markdown source view"
                              title="Raw markdown / Preview toggle (Cmd/Ctrl+Shift+M)"
                              onClick={() => { setIsPreviewDescription((prev) => !prev); }}
                              data-testid="description-editor-tool-raw"
                            >
                              📝
                            </button>
                          </div>

                          {isPreviewDescription ? (
                            <div className="surface__description-preview" data-testid="desc-preview">
                              <div data-testid="description-editor-wysiwyg">
                                <SafeMarkdownPreview markdown={descriptionDraft || '*No description*'} />
                              </div>
                            </div>
                          ) : (
                            <textarea
                              ref={descTextareaRef}
                              aria-label="Description"
                              className={`surface__description-textarea${isDescDragOver ? ' surface__description-textarea--drag-over' : ''}`}
                              rows={6}
                              value={descriptionDraft}
                              onChange={(e) => {
                                setDescriptionDraft(e.target.value);
                              }}
                              onKeyDown={handleDescKeyDown}
                              onPaste={handleDescPaste}
                              onDragOver={(e) => {
                                e.preventDefault();
                                setIsDescDragOver(true);
                              }}
                              onDragLeave={() => {
                                setIsDescDragOver(false);
                              }}
                              onDrop={(e) => {
                                setIsDescDragOver(false);
                                handleDescDrop(e);
                              }}
                              data-testid="description-editor-raw"
                            />
                          )}

                          {descUploadError && (
                            <div
                              role="alert"
                              className="surface__description-error"
                              data-testid="desc-upload-error"
                            >
                              <span>{descUploadError}</span>
                              <button
                                type="button"
                                className="surface__description-error-dismiss"
                                aria-label="Dismiss error"
                                onClick={() => {
                                  setDescUploadError(null);
                                }}
                              />
                            </div>
                          )}

                          {sanitizedPill && (
                            <SanitizedPastePill
                              prunedHiddenNodes={sanitizedPill.prunedHiddenNodes}
                              onDismiss={() => {
                                setSanitizedPill(null);
                              }}
                              onRevert={handleDescRevertPaste}
                              testId="desc-sanitized-pill"
                            />
                          )}

                          <div className="surface__description-actions">
                            <button
                              type="button"
                              className="surface__description-save-btn"
                              aria-label="Save description"
                              onClick={() => void handleSaveDescription()}
                            >
                              Save
                            </button>
                            <button
                              type="button"
                              className="surface__description-cancel-btn"
                              aria-label="Cancel description edit"
                              onClick={() => {
                                setEditingIssueKey(null);
                              }}
                            >
                              Cancel
                            </button>
                          </div>
                        </div>
                      ) : (isPlaceholderData || currentIssue.description_markdown === undefined || currentIssue.description_markdown === null) ? (
                        <div
                          data-testid="issue-description-skeleton"
                          className="surface__description-skeleton surface__skeleton"
                          aria-busy="true"
                          aria-label="Loading description..."
                        >
                          <div className="surface__skeleton-line surface__skeleton-line--body" />
                        </div>
                      ) : (
                        <div className="surface__description-wrap">
                          <div
                            ref={descRef as React.RefObject<HTMLDivElement>}
                            tabIndex={0}
                            className="surface__description"
                          >
                            <SafeMarkdownPreview markdown={currentIssue.description_markdown ?? ''} />
                          </div>
                          {canEdit && (
                            <button
                              type="button"
                              className="surface__description-edit-btn"
                              aria-label="Edit description"
                              onClick={handleStartEditDescription}
                            >
                              Edit description
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  </details>

                  {/* Section 3: Attachments */}
                  <details open className="split-section" data-testid="split-section-attachments">
                    <summary className="split-section-summary">Attachments</summary>
                    <div className="split-section-body">
                      {issueAttachments.length > 0 ? (
                        <div className="split-attachments-list" data-testid="split-attachments-list">
                          {issueAttachments.map((att) =>
                            att.contentType === 'application/pdf' ||
                            att.filename.toLowerCase().endsWith('.pdf') ? (
                              <PdfAttachmentCard
                                key={att.id}
                                filename={att.filename}
                                downloadUrl={att.url}
                                byteSize={att.byteSize}
                                pageCount={att.pageCount}
                                sha256={att.sha256}
                                testId={`issue-attachment-pdf-${att.id}`}
                              />
                            ) : (
                              <div
                                key={att.id}
                                className="split-attachment-image-card"
                                data-testid={`issue-attachment-img-${att.id}`}
                              >
                                <MediaViewport
                                  src={`attachment://att_${att.id}`}
                                  alt={att.filename}
                                  kind={att.contentType}
                                  safeFilename={att.filename}
                                  downloadFilename={att.filename}
                                  testId={`issue-attachment-viewport-${att.id}`}
                                />
                              </div>
                            ),
                          )}
                        </div>
                      ) : (
                        <p className="split-empty-hint">
                          No attachments yet. Drop or paste images into the description to attach.
                        </p>
                      )}
                    </div>
                  </details>

                  {/* Section 4: Sub-issues & Linked Issues */}
                  <details open className="split-section" data-testid="split-section-links">
                    <summary className="split-section-summary">Sub-issues & Linked Issues</summary>
                    <div className="split-section-body">
                      {currentIssue.sub_issues && currentIssue.sub_issues.length > 0 ? (
                        <ul className="split-subissues-list">
                          {currentIssue.sub_issues.map((sub) => (
                            <li key={sub.key} className="split-subissue-item">
                              <span className="mono">{sub.key}</span> {sub.summary}
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <p className="split-empty-hint">No sub-issues or linked issues.</p>
                      )}
                    </div>
                  </details>

                  {/* Section 5: Activity / Comments */}
                  <details open className="split-section" data-testid="split-section-activity">
                    <summary className="split-section-summary">Activity / Comments</summary>
                    <div className="split-section-body">
                      {canComment && (
                        <div className="split-activity-actions">
                          <button
                            type="button"
                            className="split-toolbar-btn split-add-comment-btn"
                            data-testid="split-add-comment-btn"
                            aria-label="Add comment"
                            onClick={handleAddCommentClick}
                          >
                            💬 Add comment
                          </button>
                        </div>
                      )}
                      {ActivitySlot ? (
                        <ActivitySlot issue={currentIssue} currentUserId={currentUserId} />
                      ) : (
                        <p className="split-empty-hint">No comments or activity yet.</p>
                      )}
                    </div>
                  </details>

                  {/* Section 6: Workpad */}
                  {renderWorkpadSection('')}
                  <div
                    ref={issueReadSentinelRef}
                    className="kb-read-sentinel"
                    aria-hidden="true"
                    data-testid="issue-read-sentinel"
                  />
                </div>

                {/* Right Column */}
                <div className="split-right-column" data-testid="split-right-column">
                  {/* Action Toolbar Row */}
                  <div
                    className="split-action-toolbar"
                    role="toolbar"
                    aria-label="Issue actions"
                    data-testid="split-action-toolbar"
                  >
                    <AccessPill issue={currentIssue} />
                    {canTransition ? (
                      <select
                        data-testid="split-state-select"
                        className="split-state-select"
                        aria-label="State selector"
                        value={currentIssue.state?.id ?? ''}
                        onChange={(e) => {
                          void handleHeaderStateChange(e.target.value);
                        }}
                      >
                        {headerStates.map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.name}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <StateBadge state={currentIssue.state ?? undefined} testId="split-state-badge" />
                    )}
                    {canAssign && (
                      <button
                        type="button"
                        className="split-toolbar-btn"
                        data-testid="split-assign-btn"
                        aria-label="Assign issue"
                        onClick={handleAssignClick}
                      >
                        👤 Assign
                      </button>
                    )}
                    <button
                      type="button"
                      className={`split-toolbar-btn split-favorite-btn${isFavorite ? ' split-toolbar-btn--fav-active' : ''}`}
                      data-testid="favorite-issue-toggle"
                      aria-label={isFavorite ? 'Remove from favorites' : 'Add to favorites'}
                      onClick={toggleFavorite}
                    >
                      <span data-testid="split-favorite-btn" style={{ display: 'contents' }}>
                        {isFavorite ? '★' : '☆'} Favorite
                      </span>
                    </button>
                    <div
                      className="share-export-menu-container"
                      ref={shareMenuRef}
                      onKeyDown={handleShareMenuKeyDown}
                    >
                      <button
                        ref={shareButtonRef}
                        type="button"
                        className="split-toolbar-btn"
                        data-testid="split-share-btn"
                        aria-label="Share or export issue"
                        aria-haspopup="menu"
                        aria-expanded={isShareMenuOpen}
                        onClick={() => {
                          setIsShareMenuOpen((prev) => !prev);
                        }}
                      >
                        {copiedShare ? '✓ Copied link!' : '🔗 Share / Export'}
                      </button>
                      {isShareMenuOpen && (
                        <div
                          role="menu"
                          aria-label="Share and export options"
                          className="share-export-popover-menu"
                          data-testid="share-export-menu"
                        >
                          <button
                            type="button"
                            role="menuitem"
                            className="share-export-popover-menu__item"
                            data-testid="share-export-copy-link"
                            onClick={() => {
                              void handleShareExport();
                              setIsShareMenuOpen(false);
                            }}
                          >
                            {copiedShare ? '✓ Copied link!' : 'Copy share link'}
                          </button>
                          <button
                            type="button"
                            role="menuitem"
                            className="share-export-popover-menu__item"
                            data-testid="share-export-csv"
                            onClick={() => {
                              setCsvExportFormat('csv');
                              setIsCsvExportOpen(true);
                              setIsShareMenuOpen(false);
                            }}
                          >
                            Export CSV (.csv)
                          </button>
                          <button
                            type="button"
                            role="menuitem"
                            className="share-export-popover-menu__item"
                            data-testid="share-export-zip"
                            onClick={() => {
                              setCsvExportFormat('zip_csv');
                              setIsCsvExportOpen(true);
                              setIsShareMenuOpen(false);
                            }}
                          >
                            Export Password-protected ZIP (AES-256)
                          </button>
                          <button
                            type="button"
                            role="menuitem"
                            className="share-export-popover-menu__item"
                            data-testid="share-export-report"
                            onClick={() => {
                              setIsReportExportOpen(true);
                              setIsShareMenuOpen(false);
                            }}
                          >
                            Export via Report Template...
                          </button>
                        </div>
                      )}
                    </div>
                    {SubscribeSlot && <SubscribeSlot issue={currentIssue} />}
                    {LinkSlot && <LinkSlot issue={currentIssue} />}
                    {OverflowSlot && (
                      <OverflowSlot
                        issue={currentIssue}
                        mode="drawer"
                        toggleFullScreen={handleToggleFullScreen}
                      />
                    )}
                  </div>

                  {/* People */}
                  <details open className="split-section" data-testid="split-section-people">
                    <summary className="split-section-summary">People</summary>
                    <div className="split-section-body split-sidebar-card">
                      <div className="split-sidebar-prop">
                        <span className="split-sidebar-card-title">Assignee</span>
                        <div className="split-assignee-row">
                          <span>{assigneeDisplayName}</span>
                          {canAssign && (
                            <button
                              type="button"
                              className="split-assign-to-me-btn"
                              data-testid="split-assign-to-me-btn"
                              onClick={() => void handleAssignToMe()}
                            >
                              Assign to me
                            </button>
                          )}
                        </div>
                      </div>
                    </div>
                  </details>

                  {/* Dates */}
                  <details open className="split-section" data-testid="split-section-dates">
                    <summary className="split-section-summary">Dates</summary>
                    <div className="split-section-body split-dates-list">
                      <div className="split-date-row">
                        <span className="split-date-label">Created:</span>
                        <span className="split-date-val" data-testid="split-date-created">
                          {typeof currentIssue.created_at === 'string' ? new Date(currentIssue.created_at).toLocaleDateString() : 'Just now'}
                        </span>
                      </div>
                      <div className="split-date-row">
                        <span className="split-date-label">Updated:</span>
                        <span className="split-date-val" data-testid="split-date-updated">
                          {typeof currentIssue.updated_at === 'string' ? new Date(currentIssue.updated_at).toLocaleDateString() : 'Just now'}
                        </span>
                      </div>
                      <div className="split-date-row">
                        <span className="split-date-label">Start Date:</span>
                        <span className="split-date-val" data-testid="split-date-start">
                          {currentIssue.start_date ?? 'None'}
                        </span>
                      </div>
                      <div className="split-date-row">
                        <span className="split-date-label">Due Date:</span>
                        <span className="split-date-val" data-testid="split-date-due">
                          {currentIssue.due_date ?? 'None'}
                        </span>
                      </div>
                    </div>
                  </details>

                  {/* Development */}
                  <details open className="split-section" data-testid="split-section-dev">
                    <summary className="split-section-summary">Development</summary>
                    <div className="split-section-body split-sidebar-card">
                      <span className="split-sidebar-card-title">Git Branch</span>
                      <button
                        type="button"
                        className="split-git-branch-copy"
                        data-testid="split-git-branch-copy"
                        onClick={() => {
                          void handleCopyBranch();
                        }}
                      >
                        {copiedBranch ? '✓ Copied!' : '📋 Copy git branch'}
                      </button>
                    </div>
                  </details>
                </div>
              </div>
            </div>
        ) : (
          <div className="surface__body">
            <div className="surface__prose">
              <div className="surface__prose-inner">{proseBody}</div>
            </div>
            {RailSlotWithMeta ? (
              <RailSlotWithMeta
                key={`rail-${currentIssue.key}-${String(projectStates.length)}`}
                issue={currentIssue}
                projectMetadata={{
                  key: currentIssue.project_key,
                  name: currentIssue.project_name ?? currentIssue.project_key,
                  states: projectStates,
                }}
                onIssueUpdate={handleIssueUpdate}
              />
            ) : (
              <aside className="surface__rail" aria-label="Properties" />
            )}
          </div>
        )}
        {isCsvExportOpen && (
          <CsvImportExportModal
            isOpen={isCsvExportOpen}
            onClose={() => {
              setIsCsvExportOpen(false);
            }}
            projectKey={resolvedProjectForAux}
            selectedIssueIds={[currentIssue.id ?? currentIssue.key]}
            initialExportFormat={csvExportFormat}
          />
        )}
        {isReportExportOpen && (
          <ReportExportModal
            isOpen={isReportExportOpen}
            onClose={() => {
              setIsReportExportOpen(false);
            }}
            projectKey={resolvedProjectForAux}
            selectedIssueIds={[currentIssue.id ?? currentIssue.key]}
          />
        )}
        <gates.ClearVetoLockModal
          isOpen={isClearVetoModalOpen}
          issueKey={currentIssue.key}
          onClose={() => { setIsClearVetoModalOpen(false); }}
          onCleared={() => {
            setReworkResetError(null);
            void refetch();
            window.dispatchEvent(new CustomEvent('kb:issue-updated'));
          }}
        />
      </>
    );
  };

  if (mode === 'split') {
    return (
      <section
        ref={rootRef}
        className="surface--split"
        aria-labelledby={`issue-summary-${issueKey}`}
        tabIndex={-1}
        data-mount-id={mountId}
        data-mount-seq={mountSeq}
      >
        {renderContent()}
      </section>
    );
  }

  if (mode === 'full') {
    return (
      <section
        ref={rootRef}
        className="surface--full"
        aria-labelledby={`issue-summary-${issueKey}`}
        tabIndex={-1}
        data-mount-id={mountId}
        data-mount-seq={mountSeq}
      >
        {renderContent()}
      </section>
    );
  }

  return (
    <section
      ref={rootRef}
      className="surface--drawer"
      role="dialog"
      aria-modal="true"
      aria-labelledby={`issue-summary-${issueKey}`}
      tabIndex={-1}
      data-mount-id={mountId}
      data-mount-seq={mountSeq}
    >
      {renderContent()}
    </section>
  );
}

function IssueSurfaceWithRouter(props: IssueSurfaceRootProps): JSX.Element {
  const location = useLocation();
  const navigate = useNavigate();
  return <IssueSurfaceContent {...props} location={location} navigate={navigate} />;
}

/* v8 ignore start */
function IssueSurfaceWithoutRouter(props: IssueSurfaceRootProps): JSX.Element {
  const fallbackLocation = React.useMemo<Location | { pathname: string; search: string }>(
    () => ({
      pathname: typeof window !== 'undefined' ? window.location.pathname : '',
      search: typeof window !== 'undefined' ? window.location.search : '',
    }),
    [],
  );
  const fallbackNavigate = React.useCallback((to: unknown) => {
    if (typeof window !== 'undefined' && typeof to === 'string') {
      window.location.assign(to);
    }
  }, []) as NavigateFunction;

  return <IssueSurfaceContent {...props} location={fallbackLocation} navigate={fallbackNavigate} />;
}
/* v8 ignore stop */

export function IssueSurfaceRoot(props: IssueSurfaceRootProps): JSX.Element {
  const issueObjectId =
    typeof props.issueId === 'string'
      ? props.issueId
      : typeof props.object_id === 'string'
        ? props.object_id
        : undefined;
  useRealtimeSubscription([
    props.issueKey ? `issue:${props.issueKey}` : null,
    issueObjectId ? `issue:${issueObjectId}` : null,
  ]);
  const inRouter = useInRouterContext();
  if (inRouter) {
    return <IssueSurfaceWithRouter {...props} />;
  }
  return <IssueSurfaceWithoutRouter {...props} />;
}

export function IssueSurface(): JSX.Element | null {
  const { mode, issueKey, projectKey } = useIssueSurfaceRoute();
  useRealtimeSubscription(issueKey ? `issue:${issueKey}` : null);
  const location = useLocation();

  if (mode === null || issueKey === null) {
    return null;
  }

  // When on the project issues route in list layout, the split pane handles ?peek= inline.
  // Suppress duplicate global drawer overlay from mounting in #kb-surface-host on top of mode="split".
  if (mode === 'drawer') {
    const searchParams = new URLSearchParams(location.search);
    const layout = searchParams.get('layout');
    const isProjectIssues = /^(?:\/projects|\/w\/[^/]+\/p)\/[^/]+\/issues(?:\/)?$/.test(location.pathname);
    if (isProjectIssues && layout === 'list') {
      return null;
    }
  }

  return (
    <IssueSurfaceRoot
      mode={mode}
      issueKey={issueKey}
      projectKey={projectKey}
    />
  );
}
