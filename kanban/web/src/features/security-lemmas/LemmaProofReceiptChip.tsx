// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Non-intrusive Progressive-Disclosure Security Lemma Proof Receipt Chip
 * (KB-LEMMA-SEC-06, S3.4, S14.4).
 *
 * Docked inside AccessInspectorPopover (`surface="access-inspector"`) and
 * GateTranscriptModal (`surface="gate-transcript"`). Never rendered on board
 * cards, list rows, sticky cards, or topbar header pills.
 */

import React, { useContext, useState, type JSX } from 'react';
import { QueryClientContext, type QueryClient } from '@tanstack/react-query';
import { qk } from '../../api/queryKeys';
import { EmojiHint } from '../../components/emoji/EmojiHint';
import { Callout, type CalloutVariant } from '../../components/ui/Callout';
import {
  RLS_CATALOG_EQUIVALENCE_SENTINEL,
  extractSafeProofReceipt,
  formatLemmaDuration,
  getLemmaVerdictBadgeClass,
  type LemmaProofReceipt,
} from './types';
import './LemmaProofReceiptChip.css';

export type LemmaReceiptSurface = 'access-inspector' | 'gate-transcript';

export interface LemmaProofReceiptChipProps {
  receipt: LemmaProofReceipt | Record<string, unknown> | null | undefined;
  surface: LemmaReceiptSurface;
  isAdmin?: boolean | undefined;
  expanded?: boolean | undefined;
  onExpandedChange?: ((open: boolean) => void) | undefined;
  renderTriggerOnly?: boolean | undefined;
}

interface CachedPrincipalShape {
  is_server_admin?: boolean;
  is_workspace_admin?: boolean;
  workspace_role?: string;
}

function detectAdminViewer(
  explicitIsAdmin: boolean | undefined,
  queryClient: QueryClient | null,
): boolean {
  if (typeof explicitIsAdmin === 'boolean') {
    return explicitIsAdmin;
  }
  if (!queryClient) {
    return false;
  }
  const candidates: unknown[] = [
    queryClient.getQueryData(qk.me()),
    queryClient.getQueryData(['auth', 'current-user']),
  ];
  for (const raw of candidates) {
    if (raw && typeof raw === 'object') {
      const u = raw as CachedPrincipalShape;
      if (
        u.is_server_admin === true ||
        u.is_workspace_admin === true ||
        u.workspace_role === 'WORKSPACE_ADMIN'
      ) {
        return true;
      }
    }
  }
  return false;
}

function resolveReceiptCalloutVariant(verdict: string): CalloutVariant {
  if (verdict === 'PROVEN') {
    return 'tip';
  }
  if (verdict === 'STALE_DEPENDENCY' || verdict === 'UNVERIFIED') {
    return 'warning';
  }
  return 'danger';
}

export function buildAdminLemmaHref(receipt: LemmaProofReceipt): string {
  if (receipt.failed_lemma === RLS_CATALOG_EQUIVALENCE_SENTINEL) {
    return `/admin/lemmas?lemma=${RLS_CATALOG_EQUIVALENCE_SENTINEL}#lemma-rls-equivalence-card`;
  }
  const target = receipt.failed_lemma ?? receipt.theorem_id;
  if (!/^[A-Za-z0-9_]{2,96}$/.test(target)) {
    return '/admin/lemmas';
  }
  return `/admin/lemmas?lemma=${encodeURIComponent(target)}`;
}

export function GateTranscriptLemmaCallout({
  receipt: rawReceipt,
  isAdmin: explicitIsAdmin,
}: {
  receipt: LemmaProofReceipt | Record<string, unknown> | null | undefined;
  isAdmin?: boolean | undefined;
}): JSX.Element | null {
  const [copiedSha, setCopiedSha] = useState(false);
  const queryClient = useContext(QueryClientContext) ?? null;

  const receipt = extractSafeProofReceipt(rawReceipt);
  if (!receipt) {
    return null;
  }

  const isAdmin = detectAdminViewer(explicitIsAdmin, queryClient);
  const duration = formatLemmaDuration(receipt.duration_us);
  const badgeClass = getLemmaVerdictBadgeClass(receipt.verdict);
  const variant = resolveReceiptCalloutVariant(receipt.verdict);

  const handleCopySha = async (): Promise<void> => {
    try {
      await navigator.clipboard.writeText(receipt.spec_tree_sha256);
      setCopiedSha(true);
    } catch {
      // Ignore clipboard permission denials in restricted browser contexts
    }
  };

  return (
    <div className="lemma-receipt-chip__callout-wrap">
      <Callout
        variant={variant}
        title="Gate Attenuation & Security Lemma Proof Receipt"
        testId="gate-transcript-lemma-callout"
      >
        <div className="lemma-receipt-chip__row">
          <span className="lemma-receipt-chip__label">Theorem:</span>
          <code className="lemma-receipt-chip__mono" data-testid="gate-lemma-theorem-id">
            {receipt.theorem_id}
          </code>
          <span className={`admin-diag-badge ${badgeClass}`}>{receipt.verdict}</span>
        </div>

        {receipt.failed_lemma && (
          <div className="lemma-receipt-chip__row">
            <span className="lemma-receipt-chip__label">Failed Check:</span>
            <code className="admin-diag-badge admin-diag-badge--danger">
              {receipt.failed_lemma}
            </code>
          </div>
        )}

        <div className="lemma-receipt-chip__row">
          <span className="lemma-receipt-chip__label">Delegation Depth:</span>
          <span data-testid="gate-lemma-delegation-depth">{String(receipt.delegation_depth)}</span>
          <span className="lemma-receipt-chip__label">Verification Latency:</span>
          <span>{duration.detailLabel}</span>
          {receipt.credential_fingerprint_12 && (
            <>
              <span className="lemma-receipt-chip__label">Credential Fingerprint:</span>
              <code className="lemma-receipt-chip__mono">
                {receipt.credential_fingerprint_12}
              </code>
            </>
          )}
        </div>

        <div className="lemma-receipt-chip__row">
          <span className="lemma-receipt-chip__label">Spec Tree SHA-256:</span>
          <code className="lemma-receipt-chip__mono" data-testid="gate-lemma-spec-sha">
            {receipt.spec_tree_sha256.slice(0, 12)}
          </code>
          <button
            type="button"
            className="lemma-receipt-chip__copy-btn"
            data-testid="gate-lemma-copy-sha-btn"
            onClick={() => {
              void handleCopySha();
            }}
          >
            {copiedSha ? 'Copied' : 'Copy SHA'}
          </button>
          <span className="lemma-receipt-chip__label">Receipt SHA-256:</span>
          <code className="lemma-receipt-chip__mono">{receipt.receipt_sha256.slice(0, 12)}</code>
        </div>

        {receipt.discharged_lemmas.length > 0 && (
          <div
            className="lemma-receipt-chip__lemmas-list"
            data-testid="gate-lemma-discharged-list"
          >
            {receipt.discharged_lemmas.map((id) => (
              <code key={id} className="lemma-receipt-chip__lemma-code">
                {id}
              </code>
            ))}
          </div>
        )}

        {isAdmin && (
          <a
            href={buildAdminLemmaHref(receipt)}
            className="lemma-receipt-chip__studio-link"
            data-testid="gate-lemma-studio-link"
          >
            Inspect in Security Lemma Studio -&gt;
          </a>
        )}
      </Callout>
    </div>
  );
}

export function LemmaProofReceiptChip({
  receipt: rawReceipt,
  surface,
  isAdmin: explicitIsAdmin,
  expanded: controlledExpanded,
  onExpandedChange,
  renderTriggerOnly = false,
}: LemmaProofReceiptChipProps): JSX.Element | null {
  const [uncontrolledOpen, setUncontrolledOpen] = useState(false);
  const [copiedSha, setCopiedSha] = useState(false);
  const queryClient = useContext(QueryClientContext) ?? null;

  const receipt = extractSafeProofReceipt(rawReceipt);
  if (!receipt) {
    return null;
  }

  const isOpen = controlledExpanded ?? uncontrolledOpen;
  const toggleOpen = (): void => {
    const next = !isOpen;
    if (onExpandedChange) {
      onExpandedChange(next);
    } else {
      setUncontrolledOpen(next);
    }
  };

  const isAdmin = detectAdminViewer(explicitIsAdmin, queryClient);
  const duration = formatLemmaDuration(receipt.duration_us);
  const badgeClass = getLemmaVerdictBadgeClass(receipt.verdict);
  const count = receipt.discharged_lemmas.length;
  const isProven = receipt.verdict === 'PROVEN';
  const summaryCopy = isProven
    ? `Verified by ${String(count)} Security Lemma${count === 1 ? '' : 's'}`
    : `Security Lemma Alert (${receipt.failed_lemma ?? receipt.verdict})`;

  const isAccessSurface = surface === 'access-inspector';
  const toggleTestId = isAccessSurface
    ? 'access-lemma-receipt-toggle'
    : 'gate-lemma-receipt-toggle';
  const emojiTestId = isAccessSurface ? 'access-lemma-emoji-hint' : 'gate-lemma-emoji-hint';
  const drawerId = isAccessSurface
    ? 'access-lemma-receipt-drawer'
    : 'gate-transcript-lemma-callout';

  const handleCopySha = async (): Promise<void> => {
    try {
      await navigator.clipboard.writeText(receipt.spec_tree_sha256);
      setCopiedSha(true);
    } catch {
      // Ignore clipboard permission denials in restricted browser contexts
    }
  };

  return (
    <div
      className={`lemma-receipt-chip lemma-receipt-chip--${surface}`}
      data-surface={surface}
      data-testid={`lemma-proof-receipt-chip-${surface}`}
    >
      <div className="lemma-receipt-chip__bar">
        <div className="lemma-receipt-chip__bar-left">
          <EmojiHint kind="securityLemma" testId={emojiTestId} />
          <button
            type="button"
            className="lemma-receipt-chip__toggle"
            data-testid={toggleTestId}
            aria-expanded={isOpen}
            aria-controls={drawerId}
            onClick={toggleOpen}
          >
            <span>{summaryCopy}</span>
            <span className={`admin-diag-badge ${badgeClass}`}>{receipt.verdict}</span>
            <span className="lemma-receipt-chip__latency" title={duration.detailLabel}>
              {duration.shortLabel}
            </span>
          </button>
        </div>
      </div>

      {!renderTriggerOnly && isOpen && isAccessSurface && (
        <div
          id={drawerId}
          className="lemma-receipt-chip__drawer"
          role="region"
          aria-label="Security Lemma Proof Receipt Details"
          data-testid="access-lemma-receipt-drawer"
        >
          <div className="lemma-receipt-chip__row">
            <span className="lemma-receipt-chip__label">Theorem:</span>
            <code className="lemma-receipt-chip__mono" data-testid="access-lemma-theorem-id">
              {receipt.theorem_id}
            </code>
          </div>

          {receipt.failed_lemma && (
            <div className="lemma-receipt-chip__row">
              <span className="lemma-receipt-chip__label">Failed Check:</span>
              <code className="admin-diag-badge admin-diag-badge--danger">
                {receipt.failed_lemma}
              </code>
            </div>
          )}

          <div className="lemma-receipt-chip__row">
            <span className="lemma-receipt-chip__label">Delegation Depth:</span>
            <span data-testid="access-lemma-delegation-depth">
              {String(receipt.delegation_depth)}
            </span>
            <span className="lemma-receipt-chip__label">Latency:</span>
            <span>{duration.detailLabel}</span>
          </div>

          <div className="lemma-receipt-chip__row">
            <span className="lemma-receipt-chip__label">Spec Tree SHA-256:</span>
            <code className="lemma-receipt-chip__mono" data-testid="access-lemma-spec-sha">
              {receipt.spec_tree_sha256.slice(0, 12)}
            </code>
            <button
              type="button"
              className="lemma-receipt-chip__copy-btn"
              data-testid="access-lemma-copy-sha-btn"
              onClick={() => {
                void handleCopySha();
              }}
            >
              {copiedSha ? 'Copied' : 'Copy SHA'}
            </button>
          </div>

          {receipt.discharged_lemmas.length > 0 && (
            <div
              className="lemma-receipt-chip__lemmas-list"
              data-testid="access-lemma-discharged-list"
            >
              {receipt.discharged_lemmas.map((id) => (
                <code key={id} className="lemma-receipt-chip__lemma-code">
                  {id}
                </code>
              ))}
            </div>
          )}

          {isAdmin && (
            <a
              href={buildAdminLemmaHref(receipt)}
              className="lemma-receipt-chip__studio-link"
              data-testid="access-lemma-studio-link"
            >
              Inspect in Security Lemma Studio -&gt;
            </a>
          )}
        </div>
      )}

      {!renderTriggerOnly && isOpen && !isAccessSurface && (
        <GateTranscriptLemmaCallout receipt={receipt} isAdmin={isAdmin} />
      )}
    </div>
  );
}
