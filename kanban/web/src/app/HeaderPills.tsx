/**
 * Topbar Semantic Header Emoji Pills (KB-P3-34, S6.2, KAN-570, KAN-605).
 * Renders conditional Warning, Air-Gap EmojiHints, and live Project Public Share
 * count badge (`🌐 N Public Links Active`), returning null when no alert is active.
 */

import React, { useEffect, useState, type JSX } from 'react';
import { Link, useInRouterContext } from 'react-router';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { EmojiHint } from '../components/emoji/EmojiHint';
import { useSystemStatus, type SystemStatus } from './useSystemStatus';
import { useShellPanels } from './shellPanels';
import { qk } from '../api/queryKeys';
import { PUBLIC_SHARES_CHANGED_EVENT } from '../features/public-share/publicShareApi';

export interface AccessManifestData {
  pill_label?: string;
  explicit_grant_count?: number;
  inherited_scope?: {
    kind?: string;
    scope_label?: string;
    workspace_name?: string;
    project_key?: string | null;
    project_name?: string | null;
    project_id?: string | null;
  };
  users?: unknown[];
  groups?: unknown[];
  agents?: unknown[];
  deny_overrides?: unknown[];
  redacted_count?: number;
}

export interface HeaderPillsProps {
  systemStatus?: SystemStatus | null | undefined;
  accessManifest?: AccessManifestData | null | undefined;
  projectId?: string | undefined;
  projectKey?: string | undefined;
  projectName?: string | undefined;
  isProjectAdmin?: boolean | undefined;
  activePublicShareCount?: number | null | undefined;
}

export const STANDALONE_DISMISS_KEY = 'kb_dismiss_standalone_warning';

function PublicShareHeaderLink({
  projectKey,
  count,
}: {
  projectKey?: string | undefined;
  count: number;
}): JSX.Element {
  const inRouter = useInRouterContext();
  const unitLabel = count === 1 ? 'Link' : 'Links';
  const ariaLabel = `${String(count)} public ${count === 1 ? 'link' : 'links'} active`;
  const href = projectKey
    ? `/projects/${encodeURIComponent(projectKey)}/settings?tab=public-share`
    : undefined;
  const content = (
    <>
      <span className="kb-header-public-share-pill-icon" aria-hidden="true">
        🌐
      </span>{' '}
      <span className="kb-header-public-share-pill-count">{String(count)}</span>
      <span className="kb-header-public-share-pill-label">
        {` Public ${unitLabel} Active`}
      </span>
    </>
  );

  if (href && inRouter) {
    return (
      <Link
        to={href}
        className="kb-header-public-share-pill"
        data-testid="header-public-share-pill"
        aria-label={ariaLabel}
        title={ariaLabel}
      >
        {content}
      </Link>
    );
  }

  if (href) {
    return (
      <a
        href={href}
        className="kb-header-public-share-pill"
        data-testid="header-public-share-pill"
        aria-label={ariaLabel}
        title={ariaLabel}
      >
        {content}
      </a>
    );
  }

  return (
    <span
      className="kb-header-public-share-pill"
      data-testid="header-public-share-pill"
      role="status"
      aria-label={ariaLabel}
      title={ariaLabel}
    >
      {content}
    </span>
  );
}

export function HeaderPills({
  systemStatus: statusOverride,
  projectKey,
  isProjectAdmin,
  activePublicShareCount: countOverride,
}: HeaderPillsProps): JSX.Element | null {
  const { openPanel } = useShellPanels();
  const queryClient = useQueryClient();
  const queryStatus = useSystemStatus();
  const status = statusOverride !== undefined ? statusOverride : queryStatus.data;

  const [eventCount, setEventCount] = useState<{ key: string; count: number } | null>(null);

  const shouldQueryPublicShares =
    countOverride === undefined && Boolean(projectKey) && isProjectAdmin === true;

  const publicSharesQuery = useQuery<number>({
    queryKey: qk.publicShares(projectKey ?? ''),
    enabled: shouldQueryPublicShares,
    staleTime: 15000,
    retry: false,
    queryFn: async ({ signal }) => {
      try {
        const res = await fetch(
          `/api/v1/projects/${encodeURIComponent(projectKey ?? '')}/public-shares?include_revoked=false`,
          {
            method: 'GET',
            headers: { Accept: 'application/json' },
            credentials: 'same-origin',
            signal,
          },
        );
        if (!res.ok) return 0;
        const data = (await res.json()) as { active_count?: unknown };
        return typeof data.active_count === 'number' && data.active_count > 0
          ? data.active_count
          : 0;
      } catch {
        return 0;
      }
    },
  });

  useEffect(() => {
    if (!projectKey) return;
    const handleChanged = (e: Event): void => {
      const detail = (e as CustomEvent<{ projectKey?: string; activeCount?: number } | undefined>).detail;
      if (detail?.projectKey === projectKey && typeof detail.activeCount === 'number') {
        setEventCount({ key: projectKey, count: detail.activeCount });
        queryClient.setQueryData(qk.publicShares(projectKey), detail.activeCount);
      }
    };
    window.addEventListener(PUBLIC_SHARES_CHANGED_EVENT, handleChanged);
    return () => {
      window.removeEventListener(PUBLIC_SHARES_CHANGED_EVENT, handleChanged);
    };
  }, [projectKey, queryClient]);

  const [isDismissed, setIsDismissed] = useState<boolean>(() => {
    try {
      return (
        typeof sessionStorage !== 'undefined' &&
        sessionStorage.getItem(STANDALONE_DISMISS_KEY) === 'true'
      );
    } catch {
      return false;
    }
  });

  const handleDismissStandalone = (e: React.MouseEvent<HTMLButtonElement>): void => {
    e.stopPropagation();
    setIsDismissed(true);
    try {
      if (typeof sessionStorage !== 'undefined') {
        sessionStorage.setItem(STANDALONE_DISMISS_KEY, 'true');
      }
    } catch {
      // Ignore storage errors
    }
  };

  const isStandalone =
    status?.deployment_mode === 'standalone_embedded_pg' ||
    status?.deployment_mode === 'standalone';

  const showStorageWarning = isStandalone && !status.persistent_volume && !isDismissed;
  const isAirGap = status?.air_gap_mode === true;

  const resolvedPublicShareCount =
    countOverride ??
    (eventCount && eventCount.key === projectKey
      ? eventCount.count
      : shouldQueryPublicShares
        ? (publicSharesQuery.data ?? 0)
        : 0);
  const showPublicShareBadge = resolvedPublicShareCount > 0;

  if (!showStorageWarning && !isAirGap && !showPublicShareBadge) {
    return null;
  }

  return (
    <div className="kb-header-pills">
      {/* 0. Active Public Share Links Badge (KAN-605) */}
      {showPublicShareBadge && (
        <PublicShareHeaderLink projectKey={projectKey} count={resolvedPublicShareCount} />
      )}

      {/* 1. Standalone warning pill (ephemeral storage only) */}
      {showStorageWarning && (
        <span className="kb-standalone-pill-group">
          <EmojiHint
            kind="warning"
            variant="interactive"
            label="Standalone mode warning"
            activateLabel="Open standalone status"
            onAction={() => {
              openPanel('standalone');
            }}
            content={
              <div className="kb-pill-content">
                <div>
                  Standalone Single-Container Mode (Not Recommended for Production) - Click for
                  volume status, encrypted backup, &amp; 1-click docker-compose.yml export
                </div>
                <div>
                  Ephemeral Storage: Mount -v kanban_data:/var/lib/kanban/data to persist data
                  across container removal
                </div>
              </div>
            }
          />
          <button
            type="button"
            className="kb-pill-dismiss-btn"
            aria-label="Dismiss standalone warning"
            data-testid="standalone-dismiss-btn"
            onClick={handleDismissStandalone}
          >
            ✕
          </button>
        </span>
      )}

      {/* 2. Air-gap mode pill */}
      {isAirGap && (
        <EmojiHint
          kind="airGap"
          variant="tooltip"
          label="Air-gap local-only mode"
          content={
            <div className="kb-pill-content">
              <div>
                Air-Gap Local-Only Mode: external LLM and media egress are disabled at the socket
                level.
              </div>
              <div>
                Local model endpoint:{' '}
                {status.local_llm_endpoint_host ?? 'visible to server admins only'}
              </div>
            </div>
          }
        />
      )}
    </div>
  );
}
