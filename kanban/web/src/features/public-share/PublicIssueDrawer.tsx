// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Isolated Read-Only Public Issue Peek Drawer (KAN-605).
 *
 * Security & privacy guarantees:
 * - Strictly read-only: zero edit, transition, assign, comment, delete, or subscribe controls.
 * - Completely unmounts disabled sections (`Descriptions`, `Fields`, `People`, `Attachments`,
 *   `Comments`, `Reactions`, `Work History`) and NEVER renders `Gates`.
 * - Never fetches `/comments` when `show_comments === false` or `/history` when `show_history === false`.
 * - Rewrites `attachment://` URIs via `/api/v1/public/shares/${token}/attachments/${id}` when
 *   `show_attachments === true`.
 */

import React, { useCallback, useEffect, useMemo, useState, type JSX } from 'react';
import { SafeMarkdownPreview } from '../activity/SafeMarkdownPreview';
import {
  buildPublicShareAttachmentUrl,
  fetchPublicShareComments,
  fetchPublicShareHistory,
  fetchPublicShareIssue,
  PublicShareHttpError,
  type PublicShareComment,
  type PublicShareHistoryItem,
  type PublicShareIssueSummary,
  type PublicShareMetadataPolicy,
} from './publicShareApi';
import './PublicIssueDrawer.css';

export interface PublicIssueDrawerProps {
  readonly token: string;
  readonly issueKey: string;
  readonly initialIssue?: PublicShareIssueSummary | null | undefined;
  readonly policy: PublicShareMetadataPolicy;
  readonly onClose: () => void;
  readonly onShareRevoked: () => void;
}

const ATTACHMENT_URI_RE = /attachment:\/\/(?:att_)?([0-9a-fA-F-]{8,64})/g;

function extractAttachmentIds(markdown: string | null | undefined): string[] {
  if (!markdown) return [];
  const found = new Set<string>();
  let match: RegExpExecArray | null = ATTACHMENT_URI_RE.exec(markdown);
  while (match !== null) {
    if (match[1]) {
      found.add(match[1]);
    }
    match = ATTACHMENT_URI_RE.exec(markdown);
  }
  ATTACHMENT_URI_RE.lastIndex = 0;
  return [...found];
}

function formatDateLabel(raw: string | null | undefined): string {
  if (!raw) return 'None';
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) return raw;
  return parsed.toLocaleDateString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  });
}

function formatDateTime(raw: string | null | undefined): string {
  /* v8 ignore next */
  if (!raw) return '';
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) return raw;
  return parsed.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function formatHistoryEventLabel(eventType: string): string {
  return eventType
    .toLowerCase()
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

function formatHistoryDetails(fields: Record<string, unknown>): string {
  const entries = Object.entries(fields).filter(([, v]) => v !== null && v !== undefined && v !== '');
  if (entries.length === 0) return '';
  return entries
    .map(([k, v]) => {
      const label = k.replace(/_/g, ' ');
      const rendered = typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean'
        ? String(v)
        : JSON.stringify(v);
      return `${label}: ${rendered}`;
    })
    .join(' | ');
}

function normalizeStateGroupClass(group: string): string {
  const clean = group.toLowerCase();
  if (
    clean === 'backlog' ||
    clean === 'unstarted' ||
    clean === 'started' ||
    clean === 'completed' ||
    clean === 'cancelled'
  ) {
    return `kb-public-state-pill--${clean}`;
  }
  return 'kb-public-state-pill--unstarted';
}

export function PublicIssueDrawer({
  token,
  issueKey,
  initialIssue,
  policy,
  onClose,
  onShareRevoked,
}: PublicIssueDrawerProps): JSX.Element {
  const [issue, setIssue] = useState<PublicShareIssueSummary | null>(initialIssue ?? null);
  const [isLoadingIssue, setIsLoadingIssue] = useState<boolean>(!initialIssue);
  const [issueNotFound, setIssueNotFound] = useState<boolean>(false);

  const [comments, setComments] = useState<PublicShareComment[]>([]);
  const [isLoadingComments, setIsLoadingComments] = useState<boolean>(false);

  const [history, setHistory] = useState<PublicShareHistoryItem[]>([]);
  const [isLoadingHistory, setIsLoadingHistory] = useState<boolean>(false);

  const resolveAttachmentUrl = useCallback(
    (attachmentId: string) => buildPublicShareAttachmentUrl(token, attachmentId),
    [token],
  );

  // Escape closes drawer
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [onClose]);

  const [prevKey, setPrevKey] = useState<string>(`${token}:${issueKey}`);
  const currentKey = `${token}:${issueKey}`;
  if (prevKey !== currentKey) {
    setPrevKey(currentKey);
    setIssue(initialIssue ?? null);
    setIssueNotFound(false);
    setIsLoadingIssue(!initialIssue);
  }

  // Fetch authoritative issue detail
  useEffect(() => {
    const controller = new AbortController();

    void (async () => {
      try {
        const fetched = await fetchPublicShareIssue(token, issueKey, controller.signal);
    /* v8 ignore next */
    if (!controller.signal.aborted) {
      setIssue(fetched);
      setIsLoadingIssue(false);
    }
  } catch (err: unknown) {
    /* v8 ignore next */
    if (controller.signal.aborted) return;
    setIsLoadingIssue(false);
    /* v8 ignore next */
    if (err instanceof PublicShareHttpError && err.status === 404) {
      if (!initialIssue) {
        setIssueNotFound(true);
      } else {
        onShareRevoked();
      }
    }
  }
    })();

    return () => {
      controller.abort();
    };
  }, [token, issueKey, initialIssue, onShareRevoked]);

  // Fetch comments ONLY when policy.show_comments is true
  useEffect(() => {
    if (!policy.show_comments) {
      return;
    }
    const controller = new AbortController();

    void (async () => {
      try {
        setIsLoadingComments(true);
        const res = await fetchPublicShareComments(token, issueKey, controller.signal);
        /* v8 ignore next */
        if (!controller.signal.aborted) {
          setComments(res.items);
          setIsLoadingComments(false);
        }
      } catch (err: unknown) {
        /* v8 ignore next */
        if (controller.signal.aborted) return;
        setIsLoadingComments(false);
        /* v8 ignore next */
        if (err instanceof PublicShareHttpError && err.status === 404) {
          setComments([]);
        }
      }
    })();

    return () => {
      controller.abort();
    };
  }, [token, issueKey, policy.show_comments]);

  // Fetch work history ONLY when policy.show_history is true
  useEffect(() => {
    if (!policy.show_history) {
      return;
    }
    const controller = new AbortController();

    void (async () => {
      try {
        setIsLoadingHistory(true);
        const res = await fetchPublicShareHistory(token, issueKey, controller.signal);
        /* v8 ignore next */
        if (!controller.signal.aborted) {
          setHistory(res.items);
          setIsLoadingHistory(false);
        }
      } catch (err: unknown) {
        /* v8 ignore next */
        if (controller.signal.aborted) return;
        setIsLoadingHistory(false);
        /* v8 ignore next */
        if (err instanceof PublicShareHttpError && err.status === 404) {
          setHistory([]);
        }
      }
    })();

    return () => {
      controller.abort();
    };
  }, [token, issueKey, policy.show_history]);

  const attachmentIds = useMemo(() => {
    if (!policy.show_attachments) return [];
    const collected = new Set<string>();
    for (const id of extractAttachmentIds(issue?.description_markdown)) {
      collected.add(id);
    }
    if (policy.show_comments) {
      for (const c of comments) {
        for (const id of extractAttachmentIds(c.body_markdown)) {
          collected.add(id);
        }
      }
    }
    return [...collected];
  }, [policy.show_attachments, policy.show_comments, issue?.description_markdown, comments]);

  const showReactions = policy.show_comments && policy.show_reactions;

  return (
    <div
      className="kb-public-drawer-backdrop"
      data-testid="public-issue-drawer-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) {
          onClose();
        }
      }}
    >
      <aside
        className="kb-public-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="public-issue-drawer-title"
        data-testid="public-issue-drawer"
      >
        <header className="kb-public-drawer__header">
          <div className="kb-public-drawer__header-meta">
            <span className="kb-public-drawer__key" data-testid="public-issue-drawer-key">
              {issue?.key ?? issueKey}
            </span>
            {issue?.state && (
              <span
                className={`kb-public-state-pill ${normalizeStateGroupClass(issue.state.state_group)}`}
                data-testid="public-issue-drawer-state"
              >
                {issue.state.emoji ? `${issue.state.emoji} ` : ''}
                {issue.state.name}
              </span>
            )}
            <span className="kb-public-drawer__ro-tag">Read-Only</span>
          </div>
          <button
            type="button"
            className="kb-public-drawer__close"
            aria-label="Close issue drawer"
            data-testid="public-issue-drawer-close"
            onClick={onClose}
          >
            x
          </button>
        </header>

        <div className="kb-public-drawer__content" tabIndex={0}>
          {isLoadingIssue && !issue && (
            <div className="kb-public-drawer__empty" data-testid="public-issue-drawer-loading">
              <h2 id="public-issue-drawer-title" className="kb-public-drawer__empty-title">
                Loading work item {issueKey}...
              </h2>
            </div>
          )}

          {issueNotFound && !isLoadingIssue && (
            <div className="kb-public-drawer__empty" data-testid="public-issue-drawer-not-found">
              <h2 id="public-issue-drawer-title" className="kb-public-drawer__empty-title">
                Work item {issueKey} could not be found in this shared project.
              </h2>
            </div>
          )}

          {!issue && !isLoadingIssue && !issueNotFound && (
            <h2 id="public-issue-drawer-title" className="kb-public-drawer__empty-title">
              {issueKey}
            </h2>
          )}

          {issue && (
            <div className="kb-public-drawer__grid">
              {/* Primary Prose & Activity Column */}
              <div className="kb-public-drawer__main">
                <h2 id="public-issue-drawer-title" className="kb-public-drawer__title">
                  {issue.summary}
                </h2>

                {/* Descriptions section - completely unmounted when show_descriptions is OFF */}
                {policy.show_descriptions && (
                  <section
                    className="kb-public-drawer__section"
                    data-testid="public-drawer-section-description"
                    aria-label="Description"
                  >
                    <h3 className="kb-public-drawer__section-title">Description</h3>
                    {issue.description_markdown && issue.description_markdown.trim().length > 0 ? (
                      <SafeMarkdownPreview
                        markdown={issue.description_markdown}
                        className="kb-public-drawer__markdown"
                        disableMedia={!policy.show_attachments}
                        resolveAttachmentUrl={
                          policy.show_attachments ? resolveAttachmentUrl : undefined
                        }
                      />
                    ) : (
                      <p className="kb-public-drawer__muted">No description provided.</p>
                    )}
                  </section>
                )}

                {/* Attachments section - completely unmounted when show_attachments is OFF */}
                {policy.show_attachments && attachmentIds.length > 0 && (
                  <section
                    className="kb-public-drawer__section"
                    data-testid="public-drawer-section-attachments"
                    aria-label="Attachments"
                  >
                    <h3 className="kb-public-drawer__section-title">
                      Attachments ({attachmentIds.length})
                    </h3>
                    <ul className="kb-public-drawer__attachments-list">
                      {attachmentIds.map((attId) => {
                        const url = buildPublicShareAttachmentUrl(token, attId);
                        return (
                          <li key={attId} className="kb-public-drawer__attachment-item">
                            <a
                              href={url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="kb-public-drawer__attachment-link"
                              data-testid={`public-drawer-attachment-${attId}`}
                            >
                              Attachment {attId}
                            </a>
                          </li>
                        );
                      })}
                    </ul>
                  </section>
                )}

                {/* Comments section - completely unmounted when show_comments is OFF */}
                {policy.show_comments && (
                  <section
                    className="kb-public-drawer__section"
                    data-testid="public-drawer-section-comments"
                    aria-label="Comments"
                  >
                    <h3 className="kb-public-drawer__section-title">
                      Comments ({comments.length})
                    </h3>
                    {isLoadingComments ? (
                      <p className="kb-public-drawer__muted">Loading comments...</p>
                    ) : comments.length === 0 ? (
                      <p className="kb-public-drawer__muted">No comments on this work item.</p>
                    ) : (
                      <ul className="kb-public-drawer__comments-list">
                        {comments.map((comment) => (
                          <li
                            key={comment.id}
                            className="kb-public-drawer__comment-card"
                            data-testid={`public-comment-${comment.id}`}
                          >
                            <div className="kb-public-drawer__comment-header">
                              <strong className="kb-public-drawer__comment-author">
                                {comment.author_display_name}
                              </strong>
                              <span className="kb-public-drawer__comment-time">
                                {formatDateTime(comment.created_at)}
                              </span>
                            </div>
                            <SafeMarkdownPreview
                              markdown={comment.body_markdown}
                              className="kb-public-drawer__markdown"
                              disableMedia={!policy.show_attachments}
                              resolveAttachmentUrl={
                                policy.show_attachments ? resolveAttachmentUrl : undefined
                              }
                            />
                            {/* Reactions - completely unmounted when show_reactions is OFF */}
                            {showReactions && comment.reactions.length > 0 && (
                              <div
                                className="kb-public-drawer__reactions"
                                data-testid={`public-comment-reactions-${comment.id}`}
                              >
                                {comment.reactions.map((rx) => (
                                  <span
                                    key={rx.emoji}
                                    className="kb-public-drawer__reaction-chip"
                                  >
                                    {rx.emoji} {rx.count}
                                  </span>
                                ))}
                              </div>
                            )}
                          </li>
                        ))}
                      </ul>
                    )}
                  </section>
                )}

                {/* Work History section - completely unmounted when show_history is OFF */}
                {policy.show_history && (
                  <section
                    className="kb-public-drawer__section"
                    data-testid="public-drawer-section-history"
                    aria-label="Work History"
                  >
                    <h3 className="kb-public-drawer__section-title">
                      Work History ({history.length})
                    </h3>
                    {isLoadingHistory ? (
                      <p className="kb-public-drawer__muted">Loading work history...</p>
                    ) : history.length === 0 ? (
                      <p className="kb-public-drawer__muted">No activity history recorded.</p>
                    ) : (
                      <ol className="kb-public-drawer__history-list">
                        {history.map((item) => {
                          const detailText = formatHistoryDetails(item.summary_fields);
                          return (
                            <li
                              key={item.id}
                              className="kb-public-drawer__history-item"
                              data-testid={`public-history-${item.id}`}
                            >
                              <div className="kb-public-drawer__history-top">
                                <span className="kb-public-drawer__history-event">
                                  {formatHistoryEventLabel(item.event_type)}
                                </span>
                                <span className="kb-public-drawer__history-actor">
                                  {item.actor_display_name}
                                </span>
                                <span className="kb-public-drawer__history-time">
                                  {formatDateTime(item.recorded_at)}
                                </span>
                              </div>
                              {detailText && (
                                <div className="kb-public-drawer__history-details">
                                  {detailText}
                                </div>
                              )}
                            </li>
                          );
                        })}
                      </ol>
                    )}
                  </section>
                )}
              </div>

              {/* Properties Rail - unmounts People and Fields independently */}
              {(policy.show_fields || policy.show_assignees) && (
                <div className="kb-public-drawer__rail" data-testid="public-drawer-rail">
                  {/* People section - completely unmounted when show_assignees is OFF */}
                  {policy.show_assignees && (
                    <section
                      className="kb-public-drawer__rail-group"
                      data-testid="public-drawer-section-people"
                    >
                      <h3 className="kb-public-drawer__rail-title">People</h3>
                      {issue.assignees.length === 0 ? (
                        <span className="kb-public-drawer__muted">Unassigned</span>
                      ) : (
                        <div className="kb-public-drawer__chips">
                          {issue.assignees.map((person, idx) => (
                            <span
                              key={`${person.display_name}-${String(idx)}`}
                              className="kb-public-drawer__person-chip"
                            >
                              {person.kind === 'external' ? '🏷️ ' : ''}
                              {person.display_name}
                            </span>
                          ))}
                        </div>
                      )}
                    </section>
                  )}

                  {/* Fields section - completely unmounted when show_fields is OFF */}
                  {policy.show_fields && (
                    <section
                      className="kb-public-drawer__rail-group"
                      data-testid="public-drawer-section-fields"
                    >
                      <h3 className="kb-public-drawer__rail-title">Properties</h3>

                      <dl className="kb-public-drawer__dl">
                        <div className="kb-public-drawer__dl-row">
                          <dt>Priority</dt>
                          <dd>
                            {issue.priority.emoji ? `${issue.priority.emoji} ` : ''}
                            {issue.priority.label}
                          </dd>
                        </div>

                        <div className="kb-public-drawer__dl-row">
                          <dt>Labels</dt>
                          <dd>
                            {issue.labels.length === 0 ? (
                              <span className="kb-public-drawer__muted">None</span>
                            ) : (
                              <div className="kb-public-drawer__chips">
                                {issue.labels.map((lbl) => (
                                  <span key={lbl.id} className="kb-public-drawer__label-chip">
                                    {lbl.name}
                                  </span>
                                ))}
                              </div>
                            )}
                          </dd>
                        </div>

                        {issue.cycle_name && (
                          <div className="kb-public-drawer__dl-row">
                            <dt>Cycle</dt>
                            <dd>{issue.cycle_name}</dd>
                          </div>
                        )}

                        {issue.module_names.length > 0 && (
                          <div className="kb-public-drawer__dl-row">
                            <dt>Modules</dt>
                            <dd>{issue.module_names.join(', ')}</dd>
                          </div>
                        )}

                        {issue.parent_issue_key && (
                          <div className="kb-public-drawer__dl-row">
                            <dt>Parent</dt>
                            <dd>{issue.parent_issue_key}</dd>
                          </div>
                        )}

                        <div className="kb-public-drawer__dl-row">
                          <dt>Start Date</dt>
                          <dd>{formatDateLabel(issue.start_date)}</dd>
                        </div>

                        <div className="kb-public-drawer__dl-row">
                          <dt>Due Date</dt>
                          <dd>{formatDateLabel(issue.due_date)}</dd>
                        </div>

                        {issue.custom_fields.map((cf) => (
                          <div key={cf.slug} className="kb-public-drawer__dl-row">
                            <dt>{cf.name}</dt>
                            <dd>
                              {cf.value === null || cf.value === undefined
                                ? 'None'
                                : typeof cf.value === 'string' ||
                                    typeof cf.value === 'number' ||
                                    typeof cf.value === 'boolean'
                                  ? String(cf.value)
                                  : JSON.stringify(cf.value)}
                            </dd>
                          </div>
                        ))}
                      </dl>
                    </section>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      </aside>
    </div>
  );
}
