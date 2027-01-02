/**
 * Activity & Comment Section with 4-tab filtering, threaded comments, and hash chain inspect (KB-P3-44, S7.1, S7.2 8j/8k).
 */

import React, {
  useCallback,
  useMemo,
  useState,
  useEffect,
  useRef,
  type JSX,
  type KeyboardEvent,
} from 'react';
import { useLocation, useNavigate } from 'react-router';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { IssueDetail } from '../drawer/slots';
import { hasIssuePermission } from '../drawer/permissions';
import { qk } from '../../api/queryKeys';
import {
  type ActivityItem,
  type ActivityOrder,
  type ActivityTab,
  type ActivityResponse,
  type BoundedCommentList,
  type CommentResponse,
  fetchActivity,
  fetchAllCommentsBounded,
} from './activityApi';
import { ActivityEventRow } from './ActivityEventRow';
import { GateActivityRow } from '../gates/GateActivityRow';
import { GateTranscriptModal } from '../gates/GateTranscriptModal';
import type { GateActivityItem } from '../gates/types';
import { CommentCard } from './CommentCard';
import { CommentComposer } from './CommentComposer';
import { StudioDocLink } from '../../components/help/StudioDocLink';
import { countWords, useReadCompletionObserver } from '../achievements/useReadCompletionObserver';
import './activity.css';

export interface ActivitySectionProps {
  readonly issue: IssueDetail;
  readonly currentUserId?: string | undefined;
}

const TABS: readonly {
  readonly id: ActivityTab;
  readonly label: string;
  readonly getBadgeCount?: (counts: ActivityResponse['counts']) => number;
  readonly isGate?: boolean;
}[] = [
  { id: 'all', label: 'All' },
  { id: 'comments', label: 'Comments', getBadgeCount: (c) => c.comments },
  { id: 'history', label: 'History' },
  { id: 'gates', label: 'Gates', getBadgeCount: (c) => c.gates, isGate: true },
];

interface SortableTimelineMeta {
  readonly timestampMs: number;
  readonly chainSeq: number | undefined;
  readonly originalIndex: number;
}

type UnifiedTimelineEntry =
  | (SortableTimelineMeta & {
      readonly kind: 'activity';
      readonly key: string;
      readonly item: ActivityItem;
    })
  | (SortableTimelineMeta & {
      readonly kind: 'comment';
      readonly key: string;
      readonly comment: CommentResponse;
    });

function parseTimestampMs(ts: string | undefined): number {
  if (!ts) {
    return Number.MAX_SAFE_INTEGER;
  }
  const parsed = Date.parse(ts);
  return Number.isNaN(parsed) ? Number.MAX_SAFE_INTEGER : parsed;
}

function compareTimelineAsc(a: SortableTimelineMeta, b: SortableTimelineMeta): number {
  if (a.timestampMs !== b.timestampMs) {
    return a.timestampMs - b.timestampMs;
  }
  if (a.chainSeq !== undefined && b.chainSeq !== undefined && a.chainSeq !== b.chainSeq) {
    return a.chainSeq - b.chainSeq;
  }
  if (a.chainSeq !== undefined && b.chainSeq === undefined) {
    return -1;
  }
  if (a.chainSeq === undefined && b.chainSeq !== undefined) {
    return 1;
  }
  return a.originalIndex - b.originalIndex;
}

function extractActivityCommentId(item: ActivityItem): string | undefined {
  if (item.comment?.id) {
    return item.comment.id;
  }
  const payload = item.payload as { comment_id?: unknown } | undefined;
  return typeof payload?.comment_id === 'string' && payload.comment_id.length > 0
    ? payload.comment_id
    : undefined;
}

export function ActivitySection({
  issue,
  currentUserId,
}: ActivitySectionProps): JSX.Element {
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [activeTab, setActiveTab] = useState<ActivityTab>('all');
  const [pagination, setPagination] = useState<{
    readonly issueKey: string;
    readonly tab: ActivityTab;
    readonly cursor: string | null;
    readonly accumulated: readonly ActivityItem[];
  }>({
    issueKey: issue.key,
    tab: 'all',
    cursor: null,
    accumulated: [],
  });
  const openTranscriptId = new URLSearchParams(location.search).get('gateTranscript');
  const [pendingJumpCommentId, setPendingJumpCommentId] = useState<string | null>(null);
  const [jumpNotice, setJumpNotice] = useState<string | null>(null);
  const sectionRef = useRef<HTMLElement | null>(null);
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const jumpHighlightTimerRef = useRef<number | null>(null);
  const handledHashRef = useRef<string>('');

  const handleOpenTranscript = useCallback(
    (executionId: string): void => {
      const params = new URLSearchParams(location.search);
      params.set('gateTranscript', executionId);
      void navigate(`${location.pathname}?${params.toString()}${location.hash}`, { replace: true });
    },
    [location.hash, location.pathname, location.search, navigate]
  );

  const handleCloseTranscript = useCallback((): void => {
    const params = new URLSearchParams(location.search);
    if (params.has('gateTranscript')) {
      params.delete('gateTranscript');
      const search = params.toString();
      void navigate(`${location.pathname}${search ? `?${search}` : ''}${location.hash}`, {
        replace: true,
      });
    }
  }, [location.hash, location.pathname, location.search, navigate]);

  useEffect(() => {
    const onCustomOpen = (e: Event): void => {
      const custom = e as CustomEvent<{ executionId?: string } | undefined>;
      const execId = custom.detail?.executionId;
      if (execId) {
        handleOpenTranscript(execId);
      }
    };
    window.addEventListener('kb:open-gate-transcript', onCustomOpen);
    return () => {
      window.removeEventListener('kb:open-gate-transcript', onCustomOpen);
    };
  }, [handleOpenTranscript]);

  useEffect(() => {
    const el = sectionRef.current;
    if (!el) {
      return undefined;
    }
    const onSectionClick = (e: globalThis.MouseEvent): void => {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) {
        return;
      }
      const anchor = (e.target as HTMLElement | null)?.closest('a[href*="gateTranscript="]');
      if (!anchor) {
        return;
      }
      const href = anchor.getAttribute('href') ?? '';
      const qIdx = href.indexOf('?');
      if (qIdx === -1) {
        return;
      }
      const execId = new URLSearchParams(href.slice(qIdx)).get('gateTranscript');
      if (execId) {
        e.preventDefault();
        handleOpenTranscript(execId);
      }
    };
    el.addEventListener('click', onSectionClick);
    return () => {
      el.removeEventListener('click', onSectionClick);
    };
  }, [handleOpenTranscript]);

  const issueKey = issue.key;
  const projectKey = issue.project_key;
  const cursor =
    pagination.issueKey === issueKey && pagination.tab === activeTab ? pagination.cursor : null;
  const accumulatedItems = useMemo(
    () =>
      pagination.issueKey === issueKey && pagination.tab === activeTab
        ? pagination.accumulated
        : [],
    [activeTab, issueKey, pagination],
  );

  // Query Activity ledger records (strict oldest-first ASC)
  const order: ActivityOrder = 'asc';
  const {
    data: activityData,
    isLoading: isActivityLoading,
    refetch: refetchActivity,
  } = useQuery<ActivityResponse>({
    queryKey: [...qk.activity(issueKey, activeTab), cursor],
    queryFn: () => fetchActivity(issueKey, activeTab, cursor, order),
    staleTime: 30_000,
  });

  // Query Comments when on 'all' or 'comments' tab (bounded multi-page fetch)
  const shouldFetchComments = activeTab === 'all' || activeTab === 'comments';
  const {
    data: commentsData,
    isLoading: isCommentsLoading,
    refetch: refetchComments,
  } = useQuery<BoundedCommentList>({
    queryKey: ['comments', issueKey],
    queryFn: ({ signal }) => fetchAllCommentsBounded(issueKey, { signal }),
    enabled: shouldFetchComments,
    staleTime: 30_000,
  });

  const counts = {
    all: activityData?.counts.all ?? 0,
    comments: Math.max(
      activityData?.counts.comments ?? 0,
      commentsData?.items.length ?? 0,
    ),
    history: activityData?.counts.history ?? 0,
    gates: activityData?.counts.gates ?? 0,
  };

  // Sync #comment-<uuid> hash into pendingJumpCommentId state (once per distinct hash)
  useEffect(() => {
    if (!location.hash.startsWith('#comment-')) {
      handledHashRef.current = '';
      return undefined;
    }
    if (handledHashRef.current === location.hash) {
      return undefined;
    }
    handledHashRef.current = location.hash;
    const commentId = location.hash.slice('#comment-'.length);
    if (!commentId) {
      return undefined;
    }
    const timer = window.setTimeout(() => {
      setJumpNotice(null);
      setPendingJumpCommentId(commentId);
      if (activeTab === 'history' || activeTab === 'gates') {
        setActiveTab('all');
      }
    }, 0);
    return () => {
      window.clearTimeout(timer);
    };
  }, [location.hash, activeTab]);

  // Execute pending comment jump once the 'all'/'comments' tab and bounded comments query settle
  useEffect(() => {
    if (!pendingJumpCommentId) {
      return undefined;
    }
    if (activeTab === 'history' || activeTab === 'gates') {
      return undefined;
    }
    if (isCommentsLoading) {
      return undefined;
    }
    const timer = window.setTimeout(() => {
      const targetEl = document.getElementById(`comment-${pendingJumpCommentId}`);
      if (targetEl) {
        setJumpNotice(null);
        targetEl.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        targetEl.setAttribute('tabindex', '-1');
        targetEl.focus({ preventScroll: true });
        targetEl.classList.add('comment-card--targeted');
        if (jumpHighlightTimerRef.current !== null) {
          window.clearTimeout(jumpHighlightTimerRef.current);
        }
        jumpHighlightTimerRef.current = window.setTimeout(() => {
          targetEl.classList.remove('comment-card--targeted');
          jumpHighlightTimerRef.current = null;
        }, 2000);
      } else if (commentsData) {
        setJumpNotice(
          'The referenced gate review comment could not be found. It may have been deleted or lies beyond the loaded comment pages.',
        );
      }
      setPendingJumpCommentId(null);
    }, 0);
    return () => {
      window.clearTimeout(timer);
    };
  }, [pendingJumpCommentId, activeTab, isCommentsLoading, commentsData]);

  useEffect(() => () => {
    if (jumpHighlightTimerRef.current !== null) {
      window.clearTimeout(jumpHighlightTimerRef.current);
    }
  }, []);

  const handleJumpToComment = (commentId: string): void => {
    const hash = `#comment-${commentId}`;
    handledHashRef.current = hash;
    setJumpNotice(null);
    setPendingJumpCommentId(commentId);
    if (activeTab === 'history' || activeTab === 'gates') {
      setActiveTab('all');
    }
    void navigate(`${location.pathname}${location.search}${hash}`, { replace: true });
  };

  const handleTabKeyDown = (e: KeyboardEvent<HTMLButtonElement>, index: number): void => {
    let nextIndex = index;
    if (e.key === 'ArrowRight') {
      e.preventDefault();
      nextIndex = (index + 1) % TABS.length;
    } else if (e.key === 'ArrowLeft') {
      e.preventDefault();
      nextIndex = (index - 1 + TABS.length) % TABS.length;
    } else if (e.key === 'Home') {
      e.preventDefault();
      nextIndex = 0;
    } else if (e.key === 'End') {
      e.preventDefault();
      nextIndex = TABS.length - 1;
    }

    if (nextIndex !== index) {
      const target = TABS[nextIndex];
      if (target) {
        setActiveTab(target.id);
        setPagination({
          issueKey,
          tab: target.id,
          cursor: null,
          accumulated: [],
        });
        tabRefs.current[nextIndex]?.focus();
      }
    }
  };

  const handleRefresh = (): void => {
    setPagination({
      issueKey,
      tab: activeTab,
      cursor: null,
      accumulated: [],
    });
    void refetchActivity();
    if (shouldFetchComments) {
      void refetchComments();
    }
    void queryClient.invalidateQueries({ queryKey: qk.activity(issueKey, activeTab) });
  };

  // Merge accumulated cursor pages with current page (deduped by id)
  const activityItems = useMemo<readonly ActivityItem[]>(() => {
    const currentItems = activityData?.items ?? [];
    if (cursor === null || accumulatedItems.length === 0) {
      return currentItems;
    }
    const seen = new Set<string>();
    const merged: ActivityItem[] = [];
    for (const item of accumulatedItems) {
      if (!seen.has(item.id)) {
        seen.add(item.id);
        merged.push(item);
      }
    }
    for (const item of currentItems) {
      if (!seen.has(item.id)) {
        seen.add(item.id);
        merged.push(item);
      }
    }
    return merged;
  }, [accumulatedItems, activityData?.items, cursor]);

  const comments = useMemo(
    () => commentsData?.items ?? [],
    [commentsData?.items],
  );

  const commentCreatedMetaById = useMemo(() => {
    const map = new Map<string, { readonly chain_seq: number | undefined; readonly created_at: string }>();
    for (const item of activityItems) {
      if (item.event_type === 'COMMENT_CREATED') {
        const cid = extractActivityCommentId(item);
        if (cid && !map.has(cid)) {
          map.set(cid, { chain_seq: item.chain_seq, created_at: item.created_at });
        }
      }
    }
    return map;
  }, [activityItems]);

  const commentsById = useMemo(() => {
    const map = new Map<string, CommentResponse>();
    for (const c of comments) {
      map.set(c.id, c);
      if (c.replies) {
        for (const r of c.replies) {
          map.set(r.id, r);
        }
      }
    }
    return map;
  }, [comments]);

  const sortedComments = useMemo<readonly CommentResponse[]>(() => {
    return comments
      .map((comment, idx) => {
        const meta = commentCreatedMetaById.get(comment.id);
        const effectiveCreatedAt = meta?.created_at ?? comment.created_at;
        return {
          comment,
          timestampMs: parseTimestampMs(effectiveCreatedAt),
          chainSeq: meta?.chain_seq,
          originalIndex: idx,
        };
      })
      .sort(compareTimelineAsc)
      .map((entry) => entry.comment);
  }, [comments, commentCreatedMetaById]);

  const sortedHistoryItems = useMemo<readonly ActivityItem[]>(() => {
    return activityItems
      .filter((item) => item.category === 'HISTORY')
      .map((item, idx) => ({
        item,
        timestampMs: parseTimestampMs(item.created_at),
        chainSeq: item.chain_seq,
        originalIndex: idx,
      }))
      .sort(compareTimelineAsc)
      .map((entry) => entry.item);
  }, [activityItems]);

  const sortedGateItems = useMemo<readonly ActivityItem[]>(() => {
    return activityItems
      .filter((item) => item.category === 'AGENT_GATE')
      .map((item, idx) => ({
        item,
        timestampMs: parseTimestampMs(item.created_at),
        chainSeq: item.chain_seq,
        originalIndex: idx,
      }))
      .sort(compareTimelineAsc)
      .map((entry) => entry.item);
  }, [activityItems]);

  const sortedAllTimeline = useMemo<readonly UnifiedTimelineEntry[]>(() => {
    const entries: UnifiedTimelineEntry[] = [];
    let idx = 0;

    for (const item of activityItems) {
      if (item.event_type === 'COMMENT_CREATED') {
        const cid = extractActivityCommentId(item);
        const hydrated = cid ? commentsById.get(cid) : undefined;
        const isTombstoned = (hydrated?.deleted ?? false) || (item.comment?.deleted ?? false);
        if (hydrated && !isTombstoned) {
          continue;
        }
      }
      entries.push({
        kind: 'activity',
        key: `act:${item.id}`,
        timestampMs: parseTimestampMs(item.created_at),
        chainSeq: item.chain_seq,
        originalIndex: idx++,
        item,
      });
    }

    for (const comment of comments) {
      const meta = commentCreatedMetaById.get(comment.id);
      const effectiveCreatedAt = meta?.created_at ?? comment.created_at;
      entries.push({
        kind: 'comment',
        key: `comment:${comment.id}`,
        timestampMs: parseTimestampMs(effectiveCreatedAt),
        chainSeq: meta?.chain_seq,
        originalIndex: idx++,
        comment,
      });
    }

    return entries.sort(compareTimelineAsc);
  }, [activityItems, comments, commentsById, commentCreatedMetaById]);

  const threadWordCount = sortedComments.reduce(
    (sum, c) =>
      sum +
      countWords(c.body_markdown) +
      (c.replies?.reduce((rSum, r) => rSum + countWords(r.body_markdown), 0) ?? 0),
    0,
  );
  const latestComment = sortedComments[sortedComments.length - 1];
  const threadReadSentinelRef = useReadCompletionObserver({
    objectId: issue.id ?? issue.object_id,
    objectKind: 'comment',
    contentRevision: latestComment
      ? `${String(comments.length)}:${latestComment.id}:${latestComment.edited_at ?? latestComment.created_at}`
      : undefined,
    wordCount: threadWordCount,
    enabled:
      shouldFetchComments &&
      comments.length > 0 &&
      Boolean(issue.id ?? issue.object_id),
  });

  return (
    <section
      ref={sectionRef}
      className="activity-section"
      aria-labelledby="activity-heading"
    >
      {/* Header and 4-Tab Bar */}
      <div className="activity-section__header">
        <div className="activity-section__title-row">
          <h2 id="activity-heading" className="activity-section__title">
            Activity
          </h2>
          <StudioDocLink
            href="/docs/ticket-screen-and-work-item-features#4-tab-activity-feed-and-audit-history"
            label="Audit Ledger ->"
            testId="activity-section-doc-link"
          />
        </div>

        <div className="activity-tablist" role="tablist" aria-label="Activity filter tabs">
          {TABS.map((tab, idx) => {
            const isActive = activeTab === tab.id;
            const badgeCount = tab.getBadgeCount ? tab.getBadgeCount(counts) : undefined;
            const accessibleName = tab.isGate
              ? `Agent and workflow gates (${String(badgeCount ?? 0)})`
              : badgeCount !== undefined
                ? `${tab.label} (${String(badgeCount)})`
                : tab.label;

            return (
              <button
                key={tab.id}
                ref={(el) => { tabRefs.current[idx] = el; }}
                type="button"
                role="tab"
                id={`activity-tab-${tab.id}`}
                data-testid={`activity-tab-${tab.id}`}
                aria-selected={isActive}
                aria-controls={`activity-tabpanel-${tab.id}`}
                aria-label={accessibleName}
                tabIndex={isActive ? 0 : -1}
                className={`activity-tab${isActive ? ' activity-tab--active' : ''}`}
                onClick={() => {
                  setActiveTab(tab.id);
                  setPagination({
                    issueKey,
                    tab: tab.id,
                    cursor: null,
                    accumulated: [],
                  });
                }}
                onKeyDown={(e) => { handleTabKeyDown(e, idx); }}
              >
                {tab.isGate && <span aria-hidden="true">🤖 </span>}
                <span>{tab.label}</span>
                {badgeCount !== undefined && (
                  <span className="activity-tab__badge">({badgeCount})</span>
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* Tab Panel */}
      <div
        id={`activity-tabpanel-${activeTab}`}
        role="tabpanel"
        aria-labelledby={`activity-tab-${activeTab}`}
        className="activity-feed"
      >
        {isActivityLoading && activityItems.length === 0 ? (
          <div className="activity-feed__loading">Loading activity...</div>
        ) : null}

        {jumpNotice && (
          <div className="activity-feed__notice" role="status" data-testid="activity-jump-notice">
            {jumpNotice}
          </div>
        )}

        {shouldFetchComments && commentsData?.truncated && (
          <div
            className="activity-feed__notice"
            role="status"
            data-testid="activity-comments-truncated-notice"
          >
            Showing the first {commentsData.items.length} comments (additional pages are truncated).
          </div>
        )}

        {/* Tab: Comments only */}
        {activeTab === 'comments' && (
          <>
            {sortedComments.length === 0 && !isCommentsLoading && (
              <div className="activity-feed__empty">No comments yet.</div>
            )}
            {sortedComments.map((comment) => (
              <CommentCard
                key={comment.id}
                comment={comment}
                issueKey={issueKey}
                projectKey={projectKey}
                currentUserId={currentUserId}
                onCommentUpdated={handleRefresh}
                onCommentDeleted={handleRefresh}
              />
            ))}
          </>
        )}

        {/* Tab: History only */}
        {activeTab === 'history' && (
          <>
            {sortedHistoryItems.length === 0 && !isActivityLoading && (
              <div className="activity-feed__empty">No history recorded yet.</div>
            )}
            {sortedHistoryItems.map((item) => (
              <ActivityEventRow
                key={item.id}
                item={item}
                onJumpToComment={handleJumpToComment}
              />
            ))}
          </>
        )}

        {/* Tab: Gates only */}
        {activeTab === 'gates' && (
          <>
            {sortedGateItems.length === 0 && !isActivityLoading && (
              <div className="activity-feed__empty">No agent or workflow gates recorded yet.</div>
            )}
            {sortedGateItems.map((item) => (
              <GateActivityRow
                key={item.id}
                item={item as unknown as GateActivityItem}
                onJumpToComment={handleJumpToComment}
                onOpenTranscript={handleOpenTranscript}
              />
            ))}
          </>
        )}

        {/* Tab: All */}
        {activeTab === 'all' && (
          <>
            {sortedAllTimeline.length === 0 && !isActivityLoading && !isCommentsLoading && (
              <div className="activity-feed__empty">No activity yet.</div>
            )}
            {sortedAllTimeline.map((entry) =>
              entry.kind === 'comment' ? (
                <CommentCard
                  key={entry.key}
                  comment={entry.comment}
                  issueKey={issueKey}
                  projectKey={projectKey}
                  currentUserId={currentUserId}
                  onCommentUpdated={handleRefresh}
                  onCommentDeleted={handleRefresh}
                />
              ) : (
                <ActivityEventRow
                  key={entry.key}
                  item={entry.item}
                  onJumpToComment={handleJumpToComment}
                  onOpenTranscript={handleOpenTranscript}
                />
              ),
            )}
          </>
        )}

        {/* Cursor Pagination Button */}
        {activityData?.next_cursor && (
          <button
            type="button"
            className="activity-feed__load-older"
            onClick={() => {
              setPagination({
                issueKey,
                tab: activeTab,
                cursor: activityData.next_cursor,
                accumulated: activityItems,
              });
            }}
          >
            Load newer activity
          </button>
        )}
        {shouldFetchComments && comments.length > 0 && (
          <div
            ref={threadReadSentinelRef}
            className="kb-read-sentinel"
            aria-hidden="true"
            data-testid="activity-thread-read-sentinel"
          />
        )}
      </div>

      {/* Comment Composer or Read-Only Banner */}
      {!issue.archived_at && hasIssuePermission(issue, 'issue:comment') ? (
        <CommentComposer
          issueKey={issueKey}
          issueId={issue.id ?? issue.object_id}
          projectKey={projectKey}
          onSuccess={handleRefresh}
        />
      ) : (
        <div
          className="activity-section__readonly-banner"
          role="status"
          data-testid="activity-readonly-banner"
        >
          {issue.archived_at
            ? 'This work item is archived. Comments and attachments are read-only.'
            : 'You have read-only access and cannot post comments on this work item.'}
        </div>
      )}
      <GateTranscriptModal
        executionId={openTranscriptId}
        issueKey={issueKey}
        onClose={handleCloseTranscript}
      />
    </section>
  );
}
