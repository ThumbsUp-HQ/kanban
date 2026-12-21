// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Project Settings -> Security -> Public Share Studio Panel (KAN-605).
 *
 * Role-based governance:
 * - Workspace Admin / Server Admin: Create, Edit, Rotate (AAL2 via WebSudoModalHost), Copy, Revoke, Revoke All.
 * - Project Admin (non-Workspace Admin): View active/revoked presets, Copy active URLs, 1-click Revoke & Revoke All,
 *   plus info Callout explaining Workspace Admin creation boundary.
 */

import React, { useCallback, useEffect, useMemo, useState, type JSX } from 'react';
import { getActiveAal2StepUpHandler, isAal2StepUpCancelled } from '../../api/client';
import { Callout } from '../../components/ui/Callout';
import { ExampleSnippet } from '../../components/ui/ExampleSnippet';
import { StudioDocLink } from '../../components/help/StudioDocLink';
import { FieldHelpHint } from '../../components/help/FieldHelpHint';
import type { ProjectEffectiveFeatures } from '../feature-toggles/featureToggles';
import {
  emitPublicSharesChanged,
  getPublicViewShortLabel,
  listProjectPublicShares,
  revokeAllProjectPublicShares,
  revokeProjectPublicShare,
  rotateProjectPublicShare,
  type PublicShareAdminItem,
  type PublicShareAdminListResponse,
  type PublicShareMetadataPolicy,
} from '../public-share/publicShareApi';
import { CreatePublicShareModal } from './CreatePublicShareModal';
import './ProjectPublicSharePanel.css';

export interface ProjectPublicSharePanelProps {
  readonly projectKey: string;
  readonly isWorkspaceAdmin: boolean;
  readonly effectiveFeatures?: Partial<ProjectEffectiveFeatures> | null | undefined;
  readonly onActiveCountChange?: ((count: number) => void) | undefined;
}

const PUBLIC_SHARING_DOC_HREF =
  '/docs/zero-trust-security-and-access-visibility#public-project-sharing';

function formatErrorMessage(err: unknown, fallback: string): string {
  const errObj = err as { detail?: string; message?: string } | null | undefined;
  return errObj?.detail ?? errObj?.message ?? fallback;
}
function formatTimestamp(iso: string | null | undefined): string {
  /* v8 ignore next */
  if (!iso) return 'Unknown';
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function buildOptionalContentChips(policy: PublicShareMetadataPolicy): string[] {
  const chips: string[] = [];
  if (policy.show_comments) chips.push('+ Comments');
  if (policy.show_history) chips.push('+ Work History');
  if (policy.show_reactions && policy.show_comments) chips.push('+ Reactions');
  if (policy.show_assignees) chips.push('+ People');
  if (policy.show_attachments) chips.push('+ Attachments');
  return chips;
}

function buildMetadataSummary(policy: PublicShareMetadataPolicy): string {
  const parts: string[] = [];
  parts.push(policy.show_descriptions ? 'Descriptions ON' : 'Descriptions OFF');
  parts.push(policy.show_fields ? 'Fields ON' : 'Fields OFF');
  return parts.join(' | ');
}

function resolveShareDisplayUrl(item: PublicShareAdminItem): string {
  if (item.share_url && item.share_url.trim().length > 0) {
    return item.share_url;
  }
  if (item.share_path && item.share_path.trim().length > 0) {
    /* v8 ignore next */
    return typeof window !== 'undefined' && window.location.origin
      ? `${window.location.origin}${item.share_path}`
      : item.share_path;
  }
  return '';
}

export function ProjectPublicSharePanel({
  projectKey,
  isWorkspaceAdmin,
  effectiveFeatures,
  onActiveCountChange,
}: ProjectPublicSharePanelProps): JSX.Element {
  const [items, setItems] = useState<PublicShareAdminItem[]>([]);
  const [maxActiveShares, setMaxActiveShares] = useState<number>(25);
  const [filterTab, setFilterTab] = useState<'active' | 'revoked'>('active');
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [busyShareId, setBusyShareId] = useState<string | null>(null);
  const [isRevokingAll, setIsRevokingAll] = useState<boolean>(false);
  const [isRevealing, setIsRevealing] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const [modalOpen, setModalOpen] = useState<boolean>(false);
  const [editingShare, setEditingShare] = useState<PublicShareAdminItem | null>(null);

  const syncActiveCount = useCallback(
    (nextItems: readonly PublicShareAdminItem[]) => {
      const count = nextItems.filter((s) => !s.is_revoked).length;
      onActiveCountChange?.(count);
      emitPublicSharesChanged(projectKey, count);
    },
    [onActiveCountChange, projectKey],
  );

  const applySharesResponse = useCallback(
    (res: PublicShareAdminListResponse): void => {
      setItems(res.items);
      setMaxActiveShares(res.max_active_shares);
      onActiveCountChange?.(res.active_count);
      emitPublicSharesChanged(projectKey, res.active_count);
      setErrorMsg(null);
    },
    [onActiveCountChange, projectKey],
  );

  useEffect(() => {
    const state = { cancelled: false };
    void (async () => {
      try {
        const res = await listProjectPublicShares(projectKey, true);
        /* v8 ignore next */
        if (state.cancelled) return;
        applySharesResponse(res);
      } catch (err: unknown) {
        /* v8 ignore next */
        if (state.cancelled || isAal2StepUpCancelled(err)) return;
        setErrorMsg(formatErrorMessage(err, 'Failed to load public share links.'));
      } finally {
        /* v8 ignore next */
        if (!state.cancelled) {
          setIsLoading(false);
        }
      }
    })();
    return () => {
      state.cancelled = true;
    };
  }, [applySharesResponse, projectKey]);

  useEffect(() => {
    const state = { cancelled: false };
    const handleStepUpSuccess = (): void => {
      void (async () => {
        try {
          const res = await listProjectPublicShares(projectKey, true);
          /* v8 ignore next */
          if (state.cancelled) return;
          applySharesResponse(res);
        } catch (err: unknown) {
          /* v8 ignore next */
          if (state.cancelled || isAal2StepUpCancelled(err)) return;
          setErrorMsg(formatErrorMessage(err, 'Failed to refresh public share links.'));
        }
      })();
    };
    window.addEventListener('kb:aal2-stepup-success', handleStepUpSuccess);
    return () => {
      state.cancelled = true;
      window.removeEventListener('kb:aal2-stepup-success', handleStepUpSuccess);
    };
  }, [applySharesResponse, projectKey]);

  const activeItems = useMemo(() => items.filter((s) => !s.is_revoked), [items]);
  const revokedItems = useMemo(() => items.filter((s) => s.is_revoked), [items]);
  const visibleItems = filterTab === 'active' ? activeItems : revokedItems;

  const handleRevealUrls = async (): Promise<void> => {
    const stepUpHandler = getActiveAal2StepUpHandler();
    if (!stepUpHandler) {
      setErrorMsg(
        'Fresh 2FA (AAL2) verification is required to reveal live share URLs. Please verify your second factor or configure 2FA in Personal Settings.',
      );
      return;
    }

    setIsRevealing(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const verified = await stepUpHandler({
        challengeId: 'aal2-stepup',
        methods: ['webauthn', 'totp'],
      });
      if (!verified) {
        return;
      }
      const res = await listProjectPublicShares(projectKey, true);
      applySharesResponse(res);
      const stillLocked = res.items.some(
        (s) => !s.is_revoked && resolveShareDisplayUrl(s).length === 0,
      );
      if (stillLocked) {
        setErrorMsg(
          'Live share URLs remain hidden because 2FA is not enrolled on this account. Enroll a Passkey or Authenticator App in Personal Settings to reveal share URLs.',
        );
      }
    } catch (err: unknown) {
      if (isAal2StepUpCancelled(err)) return;
      setErrorMsg(formatErrorMessage(err, 'Failed to verify 2FA and reveal share URLs.'));
    } finally {
      setIsRevealing(false);
    }
  };

  const handleOpenCreate = (): void => {
    setEditingShare(null);
    setModalOpen(true);
  };

  const handleOpenEdit = (share: PublicShareAdminItem): void => {
    setEditingShare(share);
    setModalOpen(true);
  };

  const handleModalSaved = (saved: PublicShareAdminItem): void => {
    setItems((prev) => {
      const exists = prev.some((s) => s.id === saved.id);
      const next = exists ? prev.map((s) => (s.id === saved.id ? saved : s)) : [saved, ...prev];
      syncActiveCount(next);
      return next;
    });
    setFilterTab('active');
    setStatusMsg(
      editingShare
        ? `Updated public share "${saved.name}".`
        : `Created public share "${saved.name}".`,
    );
  };

  const handleRotate = (share: PublicShareAdminItem): void => {
    void (async () => {
      setBusyShareId(share.id);
      setErrorMsg(null);
      setStatusMsg(null);
      try {
        const rotated = await rotateProjectPublicShare(projectKey, share.id);
        setItems((prev) => {
          const next = prev.map((s) => (s.id === rotated.id ? rotated : s));
          syncActiveCount(next);
          return next;
        });
        setStatusMsg(
          `Rotated URL token for "${rotated.name}". Previous link is permanently invalidated.`,
        );
      } catch (err: unknown) {
        if (isAal2StepUpCancelled(err)) return;
        setErrorMsg(formatErrorMessage(err, 'Failed to rotate share link.'));
      } finally {
        setBusyShareId(null);
      }
    })();
  };

  const handleRevoke = (share: PublicShareAdminItem): void => {
    void (async () => {
      setBusyShareId(share.id);
      setErrorMsg(null);
      setStatusMsg(null);
      try {
        const revoked = await revokeProjectPublicShare(projectKey, share.id);
        setItems((prev) => {
          const next = prev.map((s) => (s.id === revoked.id ? revoked : s));
          syncActiveCount(next);
          return next;
        });
        setStatusMsg(`Revoked public share "${revoked.name}". Anonymous access ended immediately.`);
      } catch (err: unknown) {
        if (isAal2StepUpCancelled(err)) return;
        setErrorMsg(formatErrorMessage(err, 'Failed to revoke share link.'));
      } finally {
        setBusyShareId(null);
      }
    })();
  };

  const handleRevokeAll = (): void => {
    /* v8 ignore next */
    if (activeItems.length === 0) return;
    void (async () => {
      setIsRevokingAll(true);
      setErrorMsg(null);
      setStatusMsg(null);
      try {
        const res = await revokeAllProjectPublicShares(projectKey);
        const nowIso = new Date().toISOString();
        setItems((prev) => {
          const next = prev.map((s) =>
            s.is_revoked
              ? s
              : {
                  ...s,
                  is_revoked: true,
                  share_url: null,
                  share_path: null,
                  revoked_at: nowIso,
                },
          );
          syncActiveCount(next);
          return next;
        });
        setStatusMsg(
          `Revoked ${String(res.revoked_count)} active public ${res.revoked_count === 1 ? 'link' : 'links'}.`,
        );
      } catch (err: unknown) {
        if (isAal2StepUpCancelled(err)) return;
        setErrorMsg(formatErrorMessage(err, 'Failed to revoke all public share links.'));
      } finally {
        setIsRevokingAll(false);
      }
    })();
  };

  const renderShareTable = (rows: readonly PublicShareAdminItem[], isRevokedList: boolean) => {
    if (rows.length === 0) {
      return (
        <div
          className="kb-public-share-empty"
          data-testid={isRevokedList ? 'public-share-revoked-empty' : 'public-share-active-empty'}
        >
          {isRevokedList
            ? 'No revoked public share links in this project.'
            : 'No active public share links. External anonymous access is currently disabled.'}
        </div>
      );
    }

    return (
      <div className="kb-public-share-table-wrap">
        <table
          className="kb-public-share-table"
          data-testid={isRevokedList ? 'public-share-revoked-table' : 'public-share-active-table'}
        >
          <thead>
            <tr>
              <th>Preset</th>
              <th>Public URL</th>
              <th>Default View</th>
              <th>Views &amp; Content</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((item) => {
              const displayUrl = resolveShareDisplayUrl(item);
              const optionalChips = buildOptionalContentChips(item.metadata_policy);
              const isBusy = busyShareId === item.id || isRevokingAll;

              return (
                <tr
                  key={item.id}
                  className={item.is_revoked ? 'kb-public-share-row--revoked' : ''}
                  data-testid={`public-share-row-${item.id}`}
                >
                  <td data-label="Preset">
                    <div className="kb-public-share-preset-cell">
                      <span className="kb-public-share-preset-name">{item.name}</span>
                      {item.description && (
                        <span className="kb-public-share-preset-desc">{item.description}</span>
                      )}
                      <span className="kb-public-share-preset-time">
                        Created {formatTimestamp(item.created_at)}
                        {item.is_revoked && item.revoked_at
                          ? ` | Revoked ${formatTimestamp(item.revoked_at)}`
                          : ''}
                      </span>
                    </div>
                  </td>

                  <td data-label="Public URL">
                    {item.is_revoked ? (
                      <span
                        className="kb-public-share-redacted"
                        data-testid={`public-share-redacted-${item.id}`}
                      >
                        Revoked - URL permanently redacted
                      </span>
                    ) : displayUrl.length === 0 ? (
                      <div className="kb-public-share-url-cell">
                        <span
                          className="kb-public-share-redacted"
                          data-testid={`public-share-locked-${item.id}`}
                        >
                          Hidden - 2FA required
                        </span>
                        <button
                          type="button"
                          className="kb-btn kb-btn-secondary kb-public-share-action-btn"
                          data-testid={`reveal-public-share-btn-${item.id}`}
                          disabled={isBusy || isRevealing}
                          onClick={() => {
                            void handleRevealUrls();
                          }}
                        >
                          Verify 2FA to Reveal
                        </button>
                      </div>
                    ) : (
                      <div className="kb-public-share-url-cell">
                        <ExampleSnippet
                          inline
                          copyable
                          value={displayUrl}
                          className="kb-public-share-snippet"
                          testId={`public-share-url-snippet-${item.id}`}
                        />
                        {item.share_path && (
                          <a
                            href={item.share_path}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="kb-public-share-open-link"
                            data-testid={`public-share-open-link-${item.id}`}
                          >
                            Open
                          </a>
                        )}
                      </div>
                    )}
                  </td>

                  <td data-label="Default View">
                    <span
                      className="kb-public-share-default-pill"
                      data-testid={`public-share-default-pill-${item.id}`}
                    >
                      Default: {getPublicViewShortLabel(item.default_view)}
                    </span>
                  </td>

                  <td data-label="Views & Content">
                    <div className="kb-public-share-chips-col">
                      <div className="kb-public-share-chips-row">
                        {item.shared_views.map((viewKey) => (
                          <span key={viewKey} className="kb-public-share-view-chip">
                            {getPublicViewShortLabel(viewKey)}
                          </span>
                        ))}
                        {optionalChips.map((chip) => (
                          <span key={chip} className="kb-public-share-content-chip">
                            {chip}
                          </span>
                        ))}
                      </div>
                      <span className="kb-public-share-meta-summary">
                        {buildMetadataSummary(item.metadata_policy)}
                      </span>
                    </div>
                  </td>

                  <td data-label="Actions">
                    {item.is_revoked ? (
                      <span className="kb-public-share-revoked-pill">Revoked</span>
                    ) : (
                      <div className="kb-public-share-row-actions">
                        {isWorkspaceAdmin && (
                          <>
                            <button
                              type="button"
                              className="kb-btn kb-btn-secondary kb-public-share-action-btn"
                              data-testid={`edit-public-share-btn-${item.id}`}
                              disabled={isBusy}
                              onClick={() => {
                                handleOpenEdit(item);
                              }}
                            >
                              Edit
                            </button>
                            <button
                              type="button"
                              className="kb-btn kb-btn-secondary kb-public-share-action-btn"
                              data-testid={`rotate-public-share-btn-${item.id}`}
                              disabled={isBusy}
                              onClick={() => {
                                handleRotate(item);
                              }}
                            >
                              Rotate
                            </button>
                          </>
                        )}
                        <button
                          type="button"
                          className="kb-btn kb-btn-danger kb-public-share-action-btn"
                          data-testid={`revoke-public-share-btn-${item.id}`}
                          disabled={isBusy}
                          onClick={() => {
                            handleRevoke(item);
                          }}
                        >
                          {busyShareId === item.id ? 'Revoking...' : 'Revoke'}
                        </button>
                      </div>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    );
  };

  return (
    <section className="kb-public-share-panel" data-testid="public-share-panel">
      <div className="kb-public-share-header">
        <div className="kb-public-share-header__info">
          <div className="kb-public-share-header__title-row">
            <h2 className="kb-public-share-header__title">Public Share Links</h2>
            <FieldHelpHint
              title="Public Share Links"
              summary="Publish hardened, unauthenticated read-only views using high-entropy bearer tokens bound to a dedicated VIEWER principal under PostgreSQL FORCE RLS."
              docHref={PUBLIC_SHARING_DOC_HREF}
              tabbable={true}
              testId="public-share-overview-help"
            />
            {activeItems.length > 0 && (
              <span
                className="kb-public-share-active-pill"
                data-testid="public-share-panel-active-badge"
              >
                🌐 {activeItems.length} Public {activeItems.length === 1 ? 'Link' : 'Links'} Active
              </span>
            )}
          </div>
          <p className="kb-public-share-header__subtitle">
            Publish hardened, read-only views of this project without requiring viewer sign-in. Up
            to {maxActiveShares} active presets per project.
          </p>
          <StudioDocLink
            href={PUBLIC_SHARING_DOC_HREF}
            label="Public Sharing Architecture ->"
            testId="public-share-panel-doc-link"
          />
        </div>

        <div className="kb-public-share-header__actions">
          {isWorkspaceAdmin && (
            <button
              type="button"
              className="kb-btn kb-btn-primary kb-public-share-primary-btn"
              data-testid="create-public-share-btn"
              disabled={activeItems.length >= maxActiveShares}
              onClick={handleOpenCreate}
            >
              + Create Share Link
            </button>
          )}
          {activeItems.length >= 1 && (
            <button
              type="button"
              className="kb-btn kb-btn-danger kb-public-share-revoke-all-btn"
              data-testid="revoke-all-public-shares-btn"
              disabled={isRevokingAll}
              onClick={handleRevokeAll}
            >
              {isRevokingAll ? 'Revoking All...' : 'Revoke All'}
            </button>
          )}
        </div>
      </div>

      {!isWorkspaceAdmin && (
        <Callout
          variant="info"
          title="Project Admin Permissions"
          testId="public-share-project-admin-callout"
        >
          Only Workspace Admins can create or expand public share URLs. You can inspect, copy, and
          revoke existing links for this project.
        </Callout>
      )}

      {errorMsg && (
        <div
          className="kb-settings-alert kb-settings-alert-error"
          role="alert"
          data-testid="public-share-error-banner"
        >
          {errorMsg}
        </div>
      )}

      {statusMsg && (
        <div
          className="kb-settings-alert kb-settings-alert-success"
          role="status"
          data-testid="public-share-status-banner"
        >
          {statusMsg}
        </div>
      )}

      {/* Filter Bar: Active (N) / Revoked (N) */}
      <div className="kb-public-share-toolbar" role="tablist" aria-label="Public share status filter">
        <button
          type="button"
          role="tab"
          aria-selected={filterTab === 'active'}
          data-testid="public-share-filter-active"
          className={`kb-public-share-filter-btn ${
            filterTab === 'active' ? 'kb-public-share-filter-btn--active' : ''
          }`}
          onClick={() => {
            setFilterTab('active');
          }}
        >
          Active ({activeItems.length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={filterTab === 'revoked'}
          data-testid="public-share-filter-revoked"
          className={`kb-public-share-filter-btn ${
            filterTab === 'revoked' ? 'kb-public-share-filter-btn--active' : ''
          }`}
          onClick={() => {
            setFilterTab('revoked');
          }}
        >
          Revoked ({revokedItems.length})
        </button>
      </div>

      {isLoading ? (
        <div className="kb-public-share-loading" data-testid="public-share-loading">
          Loading public share presets...
        </div>
      ) : (
        <div
          className={
            filterTab === 'revoked' ? 'kb-public-share-well-card' : 'kb-public-share-surface-card'
          }
          data-testid={
            filterTab === 'revoked' ? 'public-share-revoked-panel' : 'public-share-active-panel'
          }
        >
          {renderShareTable(visibleItems, filterTab === 'revoked')}
        </div>
      )}

      {!isLoading && filterTab === 'active' && revokedItems.length > 0 && (
        <details
          className="kb-public-share-revoked-disclosure"
          data-testid="public-share-revoked-disclosure"
        >
          <summary className="kb-public-share-revoked-summary">
            Revoked Share Audit History ({revokedItems.length})
          </summary>
          <div className="kb-public-share-revoked-disclosure-body">
            {renderShareTable(revokedItems, true)}
          </div>
        </details>
      )}

      <CreatePublicShareModal
        isOpen={modalOpen}
        projectKey={projectKey}
        effectiveFeatures={effectiveFeatures}
        editingShare={editingShare}
        onClose={() => {
          setModalOpen(false);
          setEditingShare(null);
        }}
        onSaved={handleModalSaved}
      />
    </section>
  );
}
