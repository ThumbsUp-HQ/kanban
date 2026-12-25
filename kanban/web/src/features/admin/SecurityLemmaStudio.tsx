// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Compositional Security Lemma & PostgreSQL RLS Equivalence Studio
 * (KB-LEMMA-SEC-06, S3.4, S4.3, S5.3, S6.1, S6.2, S14.4).
 *
 * Strict-CSP compliant: zero inline `style={{}}` attributes and zero Unicode dashes.
 */

import React, { useMemo, useRef, useState, type JSX } from 'react';
import { useLocation } from 'react-router';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  apiFetch,
  getActiveAal2StepUpHandler,
  isAal2StepUpCancelled,
} from '../../api/client';
import { qk } from '../../api/queryKeys';
import { Callout, type CalloutVariant } from '../../components/ui/Callout';
import { ErrorHelpHint } from '../../components/help/ErrorHelpHint';
import { FieldHelpHint } from '../../components/help/FieldHelpHint';
import { StudioDocLink } from '../../components/help/StudioDocLink';
import { WebSudoModalHost } from '../../components/help/WebSudoModalHost';
import { MermaidBlockView } from '../../editor/mermaid/MermaidBlockView';
import { buildLemmaMermaidDiagram } from '../security-lemmas/buildLemmaMermaidSource';
import {
  LEMMA_TIER_ORDER,
  RLS_CATALOG_EQUIVALENCE_SENTINEL,
  extractSafeProofReceipt,
  getLemmaVerdictBadgeClass,
  type LemmaNode,
  type LemmaReceiptsResponse,
  type LemmaReport,
  type LemmaTier,
} from '../security-lemmas/types';
import './SecurityLemmaStudio.css';

export interface SecurityLemmaStudioProps {
  isServerAdmin?: boolean | undefined;
}

type TierFilter = 'all' | LemmaTier;
type DagViewMode = 'matrix' | 'mermaid';
type LineageState = 'selected' | 'upstream' | 'downstream' | 'unrelated';

const fetchAdmin = apiFetch as unknown as (
  method: 'GET' | 'POST',
  path: string,
  options?: unknown,
) => Promise<unknown>;

function computeTransitiveLineage(
  lemmas: readonly LemmaNode[],
  selectedId: string | null,
): Map<string, LineageState> {
  const result = new Map<string, LineageState>();
  if (!selectedId) {
    return result;
  }

  const byId = new Map<string, LemmaNode>();
  const childrenById = new Map<string, Set<string>>();
  for (const node of lemmas) {
    byId.set(node.lemma_id, node);
  }
  const selected = byId.get(selectedId);
  if (!selected) {
    return result;
  }

  for (const n of lemmas) {
    for (const child of n.depended_on_by ?? []) {
      if (byId.has(child)) {
        const set = childrenById.get(n.lemma_id) ?? new Set<string>();
        set.add(child);
        childrenById.set(n.lemma_id, set);
      }
    }
    for (const dep of n.depends_on ?? []) {
      if (byId.has(dep)) {
        const set = childrenById.get(dep) ?? new Set<string>();
        set.add(n.lemma_id);
        childrenById.set(dep, set);
      }
    }
  }

  const upstream = new Set<string>();
  const upQueue: string[] = (selected.depends_on ?? []).filter(
    (id) => id !== selectedId && byId.has(id),
  );
  for (const curr of upQueue) {
    if (upstream.has(curr)) {
      continue;
    }
    upstream.add(curr);
    for (const parent of byId.get(curr)?.depends_on ?? []) {
      if (parent !== selectedId && byId.has(parent) && !upstream.has(parent)) {
        upQueue.push(parent);
      }
    }
  }

  const downstream = new Set<string>();
  const downQueue: string[] = Array.from(childrenById.get(selectedId) ?? []).filter(
    (id) => id !== selectedId,
  );
  for (const curr of downQueue) {
    if (downstream.has(curr)) {
      continue;
    }
    downstream.add(curr);
    for (const nextChild of childrenById.get(curr) ?? []) {
      if (nextChild !== selectedId && !downstream.has(nextChild)) {
        downQueue.push(nextChild);
      }
    }
  }

  for (const node of lemmas) {
    if (node.lemma_id === selectedId) {
      result.set(node.lemma_id, 'selected');
    } else if (upstream.has(node.lemma_id)) {
      result.set(node.lemma_id, 'upstream');
    } else if (downstream.has(node.lemma_id)) {
      result.set(node.lemma_id, 'downstream');
    } else {
      result.set(node.lemma_id, 'unrelated');
    }
  }

  return result;
}

function resolveSuiteStatus(report: LemmaReport): {
  label: string;
  badgeClass: string;
  calloutVariant: CalloutVariant;
  calloutTitle: string;
} {
  const rlsVerdict = report.rls_equivalence_summary?.overall_verdict ?? 'PROVEN';
  const hasCounterexample =
    report.summary.counterexample_count > 0 ||
    report.summary.vacuous_assumptions_count > 0 ||
    report.summary.complexity_exceeded_count > 0 ||
    report.summary.drt_mismatches_count > 0 ||
    rlsVerdict === 'LEAK' ||
    report.lemmas.some(
      (n) =>
        n.verdict === 'COUNTEREXAMPLE' ||
        n.verdict === 'VACUOUS_ASSUMPTIONS' ||
        n.verdict === 'COMPLEXITY_BUDGET_EXCEEDED',
    );

  if (hasCounterexample) {
    return {
      label: 'COUNTEREXAMPLE DETECTED',
      badgeClass: 'admin-diag-badge--danger',
      calloutVariant: 'danger',
      calloutTitle: 'Refutation Witness or RLS Policy Divergence Detected',
    };
  }

  const hasStaleOrWarn =
    !report.all_proven ||
    report.summary.stale_dependency_count > 0 ||
    rlsVerdict === 'POSSIBLE' ||
    rlsVerdict === 'UNKNOWN' ||
    report.lemmas.some((n) => n.verdict !== 'PROVEN');

  if (hasStaleOrWarn) {
    return {
      label: 'STALE DEPENDENCY',
      badgeClass: 'admin-diag-badge--warn',
      calloutVariant: 'warning',
      calloutTitle: 'Stale Dependency or Unverified Catalog Posture',
    };
  }

  return {
    label: 'ALL PROVEN',
    badgeClass: 'admin-diag-badge--ok',
    calloutVariant: 'info',
    calloutTitle: 'Formal Model Scope & Trusted Computing Base (TCB) Boundary',
  };
}

export function SecurityLemmaStudio({
  isServerAdmin = false,
}: SecurityLemmaStudioProps): JSX.Element {
  const location = useLocation();
  const queryClient = useQueryClient();
  const rlsCardRef = useRef<HTMLDivElement | null>(null);

  // Mount local WebSudoModalHost only in standalone contexts where AppShell has not registered one
  const [needsLocalWebSudoHost] = useState<boolean>(
    () => getActiveAal2StepUpHandler() === null,
  );

  const initialQueryLemma = useMemo(() => {
    const raw = new URLSearchParams(location.search).get('lemma');
    if (raw && /^[A-Za-z0-9_]{2,96}$/.test(raw)) {
      return raw;
    }
    return null;
  }, [location.search]);

  const [searchQuery, setSearchQuery] = useState('');
  const [domainFilter, setDomainFilter] = useState('ALL');
  const [tierFilter, setTierFilter] = useState<TierFilter>('all');
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [viewMode, setViewMode] = useState<DagViewMode>('matrix');
  const [explicitSelectedId, setExplicitSelectedId] = useState<string | null>(
    initialQueryLemma === RLS_CATALOG_EQUIVALENCE_SENTINEL ? null : initialQueryLemma,
  );
  const [rlsHighlighted, setRlsHighlighted] = useState<boolean>(
    initialQueryLemma === RLS_CATALOG_EQUIVALENCE_SENTINEL,
  );
  const [copiedManifest, setCopiedManifest] = useState(false);
  const [copiedSpecSha, setCopiedSpecSha] = useState(false);
  const [verifyError, setVerifyError] = useState<Error | null>(null);

  const {
    data: report,
    isLoading,
    error: loadError,
  } = useQuery<LemmaReport>({
    queryKey: qk.adminSecurityLemmas(),
    queryFn: async (): Promise<LemmaReport> => {
      return (await fetchAdmin('GET', '/api/v1/admin/security/lemmas')) as LemmaReport;
    },
  });

  const { data: receiptsData } = useQuery<LemmaReceiptsResponse>({
    queryKey: qk.adminSecurityLemmaReceipts(),
    queryFn: async (): Promise<LemmaReceiptsResponse> => {
      return (await fetchAdmin(
        'GET',
        '/api/v1/admin/security/lemmas/receipts?limit=20',
      )) as LemmaReceiptsResponse;
    },
    enabled: Boolean(report),
  });

  const verifyMutation = useMutation({
    mutationFn: async (): Promise<LemmaReport> => {
      return (await fetchAdmin('POST', '/api/v1/admin/security/lemmas/verify', {
        body: {
          drt_samples_per_lemma: 256,
          complexity_permutations: 8,
          include_rls: true,
          include_smt2: false,
        },
      })) as LemmaReport;
    },
    onSuccess: (freshReport) => {
      setVerifyError(null);
      queryClient.setQueryData(qk.adminSecurityLemmas(), freshReport);
      void queryClient.invalidateQueries({
        queryKey: ['admin', 'security-lemmas', 'receipts'],
      });
      void queryClient.invalidateQueries({
        queryKey: ['admin', 'diagnostics'],
      });
    },
    onError: (err: Error) => {
      if (isAal2StepUpCancelled(err)) {
        return;
      }
      setVerifyError(err);
    },
  });

  const domains = useMemo(() => {
    const set = new Set<string>();
    for (const n of report?.lemmas ?? []) {
      set.add(n.domain);
    }
    return Array.from(set).sort();
  }, [report]);

  const filteredLemmas = useMemo(() => {
    const list = report?.lemmas ?? [];
    const q = searchQuery.trim().toLowerCase();
    return list.filter((node) => {
      if (domainFilter !== 'ALL' && node.domain !== domainFilter) {
        return false;
      }
      if (tierFilter !== 'all' && node.tier !== tierFilter) {
        return false;
      }
      if (statusFilter !== 'ALL' && node.verdict !== statusFilter) {
        return false;
      }
      if (q.length > 0) {
        const haystack =
          `${node.lemma_id} ${node.title} ${node.domain} ${node.predicate_summary}`.toLowerCase();
        if (!haystack.includes(q)) {
          return false;
        }
      }
      return true;
    });
  }, [report, searchQuery, domainFilter, tierFilter, statusFilter]);

  const selectedNode: LemmaNode | null = useMemo(() => {
    const all = report?.lemmas ?? [];
    if (all.length === 0) {
      return null;
    }
    if (explicitSelectedId) {
      const exact = all.find((n) => n.lemma_id === explicitSelectedId);
      if (exact) {
        return exact;
      }
    }
    const failing = filteredLemmas.find((n) => n.verdict !== 'PROVEN');
    if (failing) {
      return failing;
    }
    const theorem = filteredLemmas.find((n) => n.tier === 'theorem');
    return theorem ?? filteredLemmas[0] ?? all[0] ?? null;
  }, [report, explicitSelectedId, filteredLemmas]);

  const selectedLemmaId = selectedNode?.lemma_id ?? null;

  const lineageMap = useMemo(
    () => computeTransitiveLineage(report?.lemmas ?? [], selectedLemmaId),
    [report, selectedLemmaId],
  );

  const mermaidDiagram = useMemo(
    () =>
      buildLemmaMermaidDiagram(filteredLemmas, {
        selectedLemmaId,
      }),
    [filteredLemmas, selectedLemmaId],
  );

  const handleSelectLemmaOrSentinel = (id: string): void => {
    if (id === RLS_CATALOG_EQUIVALENCE_SENTINEL) {
      setRlsHighlighted(true);
      const cardEl = rlsCardRef.current;
      if (cardEl) {
        if ('scrollIntoView' in cardEl && typeof cardEl.scrollIntoView === 'function') {
          cardEl.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        }
        cardEl.focus();
      }
      return;
    }
    setRlsHighlighted(false);
    setExplicitSelectedId(id);
  };

  const handleCopyManifest = async (): Promise<void> => {
    /* v8 ignore next 3 */
    if (!report) {
      return;
    }
    try {
      await navigator.clipboard.writeText(JSON.stringify(report, null, 2));
      setCopiedManifest(true);
    } catch {
      /* v8 ignore next */
    }
  };

  const handleCopySpecSha = async (): Promise<void> => {
    /* v8 ignore next 3 */
    if (!report) {
      return;
    }
    try {
      await navigator.clipboard.writeText(report.spec_tree_sha256);
      setCopiedSpecSha(true);
    } catch {
      /* v8 ignore next */
    }
  };

  if (isLoading) {
    return (
      <section className="admin-diag-panel lemma-studio" data-testid="panel-lemmas">
        <div className="admin-diag-loading">Loading formal security lemma catalog...</div>
      </section>
    );
  }

  if (loadError || !report) {
    const errObj =
      loadError instanceof Error
        ? loadError
        : new Error('Failed to load formal security lemma report.');
    return (
      <section className="admin-diag-panel lemma-studio" data-testid="panel-lemmas">
        <div role="alert" className="admin-diag-badge--danger" data-testid="lemma-load-error">
          <span>{errObj.message}</span>
          <ErrorHelpHint error={errObj} />
        </div>
      </section>
    );
  }

  const suiteStatus = resolveSuiteStatus(report);
  const canReverify = isServerAdmin && report.caller_can_reverify;
  const rls = report.rls_equivalence_summary;
  const rlsVerdict = rls?.overall_verdict ?? 'UNKNOWN';
  const rlsBadgeClass = getLemmaVerdictBadgeClass(rlsVerdict);
  const modelOnlyCount = Math.max(
    0,
    report.summary.total_lemmas - report.summary.drt_oracles_checked,
  );

  const showCounterexampleWell =
    selectedNode !== null &&
    (selectedNode.verdict !== 'PROVEN' ||
      (selectedNode.counterexample !== null && selectedNode.counterexample !== undefined) ||
      selectedNode.counterexample_redacted ||
      rlsVerdict === 'LEAK' ||
      rlsVerdict === 'POSSIBLE');

  const selectedUpstreamDeps = selectedNode?.depends_on ?? [];
  const selectedDownstreamDeps = selectedNode?.depended_on_by ?? [];
  const selectedStaleReasons = selectedNode?.stale_reasons ?? [];

  return (
    <section
      className="admin-diag-panel lemma-studio"
      data-testid="panel-lemmas"
      aria-labelledby="lemma-studio-heading"
    >
      {needsLocalWebSudoHost && <WebSudoModalHost />}

      {/* Studio Header */}
      <header className="lemma-studio__header">
        <div className="lemma-studio__title-group">
          <h2 id="lemma-studio-heading" className="admin-diag-panel-title">
            <span aria-hidden="true">📐</span>
            Compositional Security Lemma &amp; RLS Equivalence Studio
            <span
              className={`admin-diag-badge ${suiteStatus.badgeClass}`}
              data-testid="lemma-suite-status-badge"
            >
              {suiteStatus.label}
            </span>
          </h2>
          <p className="lemma-studio__subtitle">
            Machine-checked QF_BV ROBDD security proofs, Differential Random Testing (DRT)
            oracles, and PostgreSQL FORCE RLS catalog equivalence.
          </p>
        </div>

        <div className="lemma-studio__header-actions">
          <button
            type="button"
            className="admin-diag-btn lemma-studio__action-btn"
            data-testid="lemma-copy-manifest-btn"
            onClick={() => {
              void handleCopyManifest();
            }}
          >
            {copiedManifest ? 'Copied Manifest' : 'Copy Proof Manifest JSON'}
          </button>

          <button
            type="button"
            className="admin-diag-btn admin-diag-btn--primary lemma-studio__action-btn"
            data-testid="rerun-formal-proof-suite-btn"
            disabled={!canReverify || verifyMutation.isPending}
            onClick={() => {
              setVerifyError(null);
              verifyMutation.mutate();
            }}
          >
            {verifyMutation.isPending ? 'Verifying Proofs...' : 'Re-run Formal Proof Suite'}
          </button>

          {!canReverify && (
            <FieldHelpHint
              title="Server Admin Authority Required"
              summary="Workspace administrators can inspect cached formal proof status, redacted RLS posture, and workspace proof receipts. Live ROBDD + DRT re-verification requires SERVER_ADMIN authority with an active AAL2 step-up session."
              docHref="/docs/multi-card-authentication-studio#aal2-step-up"
              testId="lemma-reverify-readonly-help"
            />
          )}

          <StudioDocLink
            href="/docs/zero-trust-security-and-access-visibility#effective-resource-access-era-evaluation"
            title="Security Lemma Verification Architecture"
            testId="lemma-studio-doc-link"
          />
        </div>
      </header>

      {verifyError && (
        <div
          role="alert"
          className="admin-diag-panel admin-diag-badge--danger"
          data-testid="lemma-verify-error-alert"
        >
          <span>{verifyError.message || 'Formal proof re-verification failed.'}</span>
          <ErrorHelpHint error={verifyError} />
        </div>
      )}

      {/* Persistent Posture & TCB Grounding Boundary Callout (role="note", never role="alert") */}
      <Callout
        variant={suiteStatus.calloutVariant}
        title={suiteStatus.calloutTitle}
        testId="lemma-posture-callout"
      >
        <p>
          <strong>Trusted Computing Base (TCB) Grounding Boundary:</strong> These{' '}
          {String(report.summary.total_lemmas)} QF_BV ROBDD proofs, seeded Differential Random
          Testing (DRT) oracles, and PostgreSQL <code>pg_catalog</code> RLS audits mechanically
          verify finite-domain authorization, OBO intersection, AMEP I1..I6 delegation
          attenuation, lease fencing, and tenant-isolation policy models against reflected
          constants (<code>{report.reflected_constants_sha256.slice(0, 12)}</code>). They do not
          mechanically assert the absence of unmodeled host, parser, or dataflow bugs in the
          surrounding runtime (such as SSRF, filesystem path traversal, HTML/SVG XSS parser
          differentials, or regex ReDoS), which remain enforced by dedicated runtime guards and
          regression suites.
        </p>
      </Callout>

      {/* 4-Card Proof Posture Strip */}
      <div className="lemma-studio__posture-strip" aria-label="Formal Proof Posture Summary">
        <div className="lemma-studio__posture-card" data-testid="lemma-summary-theorems">
          <div className="lemma-studio__posture-top">
            <span className="lemma-studio__posture-label">Lemma &amp; Theorem Proofs</span>
            <span className={`admin-diag-badge ${suiteStatus.badgeClass}`}>
              {String(report.summary.proven_count)} / {String(report.summary.total_lemmas)} Proven
            </span>
          </div>
          <div className="lemma-studio__posture-value">
            {String(report.summary.by_tier.theorem ?? 0)} Top Theorems
          </div>
          <div className="lemma-studio__posture-footer">
            Canaries killed: {String(report.summary.canaries_killed)}/
            {String(report.summary.canaries_total)} | Stale:{' '}
            {String(report.summary.stale_dependency_count)}
          </div>
        </div>

        <div
          id="lemma-rls-equivalence-card"
          ref={rlsCardRef}
          tabIndex={-1}
          className={`lemma-studio__posture-card${
            rlsHighlighted ? ' lemma-studio__posture-card--highlighted' : ''
          }`}
          data-testid="lemma-summary-rls-equivalence"
        >
          <div className="lemma-studio__posture-top">
            <span className="lemma-studio__posture-label">PostgreSQL RLS Equivalence</span>
            <span className={`admin-diag-badge ${rlsBadgeClass}`}>{rlsVerdict}</span>
          </div>
          <div className="lemma-studio__posture-value">
            {rls?.executed ? `FORCE RLS ${rlsVerdict}` : 'Catalog Unprobed'}
          </div>
          <div className="lemma-studio__posture-footer">
            {rls?.redacted
              ? 'Detailed catalog findings redacted for Workspace Admin'
              : `Role violations: ${String(rls?.role_violation_count ?? 0)} | Exposed views: ${String(rls?.exposed_view_violation_count ?? 0)}`}
          </div>
        </div>

        <div className="lemma-studio__posture-card" data-testid="lemma-summary-drt-trials">
          <div className="lemma-studio__posture-top">
            <span className="lemma-studio__posture-label">Differential Random Testing</span>
            <span
              className={`admin-diag-badge ${
                report.summary.drt_mismatches_count === 0
                  ? 'admin-diag-badge--ok'
                  : 'admin-diag-badge--danger'
              }`}
            >
              {String(report.summary.drt_mismatches_count)} Mismatches
            </span>
          </div>
          <div className="lemma-studio__posture-value">
            {report.summary.drt_samples_total.toLocaleString()} Trials
          </div>
          <div className="lemma-studio__posture-footer">
            {String(report.summary.drt_oracles_checked)} runtime-grounded oracles /{' '}
            {String(modelOnlyCount)} model-only
          </div>
        </div>

        <div className="lemma-studio__posture-card" data-testid="lemma-summary-spec-tree">
          <div className="lemma-studio__posture-top">
            <span className="lemma-studio__posture-label">Spec Merkle Tree</span>
            <span className="admin-diag-badge">{report.verification_mode.toUpperCase()}</span>
          </div>
          <div className="lemma-studio__posture-value">
            <code className="lemma-studio__mono">{report.spec_tree_sha256.slice(0, 12)}</code>
            <button
              type="button"
              className="lemma-studio__copy-btn"
              data-testid="lemma-copy-spec-sha-btn"
              onClick={() => {
                void handleCopySpecSha();
              }}
            >
              {copiedSpecSha ? 'Copied' : 'Copy SHA'}
            </button>
          </div>
          <div className="lemma-studio__posture-footer">
            Duration: {report.total_duration_ms.toFixed(1)} ms | Verified:{' '}
            {report.verified_at.slice(0, 19).replace('T', ' ')}Z
          </div>
        </div>
      </div>

      {/* Filter & DAG View Toolbar */}
      <div className="lemma-studio__toolbar">
        <div className="lemma-studio__filter-controls">
          <input
            type="search"
            className="lemma-studio__search-input"
            data-testid="lemma-search-input"
            aria-label="Search security lemmas"
            placeholder="Search lemma ID, title, or predicate..."
            value={searchQuery}
            onChange={(e) => {
              setSearchQuery(e.target.value);
            }}
          />

          <select
            className="lemma-studio__select"
            data-testid="lemma-domain-select"
            aria-label="Filter by security domain"
            value={domainFilter}
            onChange={(e) => {
              setDomainFilter(e.target.value);
            }}
          >
            <option value="ALL">All Domains</option>
            {domains.map((dom) => (
              <option key={dom} value={dom}>
                {dom}
              </option>
            ))}
          </select>

          <div
            className="lemma-studio__tier-pills"
            role="group"
            aria-label="Filter by lemma tier"
            data-testid="lemma-tier-filter-group"
          >
            {(['all', ...LEMMA_TIER_ORDER] as const).map((tierKey) => {
              const active = tierFilter === tierKey;
              return (
                <button
                  key={tierKey}
                  type="button"
                  aria-pressed={active}
                  className={`lemma-studio__pill-btn${
                    active ? ' lemma-studio__pill-btn--active' : ''
                  }`}
                  data-testid={`lemma-tier-pill-${tierKey}`}
                  onClick={() => {
                    setTierFilter(tierKey);
                  }}
                >
                  {tierKey === 'all' ? 'All Tiers' : `[${tierKey}]`}
                </button>
              );
            })}
          </div>

          <select
            className="lemma-studio__select"
            data-testid="lemma-status-select"
            aria-label="Filter by proof verdict"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
            }}
          >
            <option value="ALL">All Verdicts</option>
            <option value="PROVEN">PROVEN</option>
            <option value="STALE_DEPENDENCY">STALE_DEPENDENCY</option>
            <option value="COUNTEREXAMPLE">COUNTEREXAMPLE</option>
            <option value="VACUOUS_ASSUMPTIONS">VACUOUS_ASSUMPTIONS</option>
            <option value="COMPLEXITY_BUDGET_EXCEEDED">COMPLEXITY_BUDGET_EXCEEDED</option>
            <option value="UNVERIFIED">UNVERIFIED</option>
          </select>
        </div>

        <div
          className="lemma-studio__view-toggle"
          role="group"
          aria-label="DAG visualization mode"
          data-testid="lemma-dag-view-toggle"
        >
          <button
            type="button"
            aria-pressed={viewMode === 'matrix'}
            className={`lemma-studio__pill-btn${
              viewMode === 'matrix' ? ' lemma-studio__pill-btn--active' : ''
            }`}
            data-testid="lemma-view-btn-matrix"
            onClick={() => {
              setViewMode('matrix');
            }}
          >
            Matrix View
          </button>
          <button
            type="button"
            aria-pressed={viewMode === 'mermaid'}
            className={`lemma-studio__pill-btn${
              viewMode === 'mermaid' ? ' lemma-studio__pill-btn--active' : ''
            }`}
            data-testid="lemma-view-btn-mermaid"
            onClick={() => {
              setViewMode('mermaid');
            }}
          >
            Mermaid DAG
          </button>
        </div>
      </div>

      {/* Dual DAG Explorer: 4-Column Accessible Matrix OR Safe Web-Worker Mermaid DAG */}
      {viewMode === 'matrix' ? (
        <div className="lemma-studio__matrix" data-testid="lemma-lineage-matrix">
          {LEMMA_TIER_ORDER.map((tier) => {
            const tierNodes = filteredLemmas.filter((n) => n.tier === tier);
            return (
              <div
                key={tier}
                className="lemma-studio__tier-col"
                data-testid={`lemma-tier-col-${tier}`}
                data-tier={tier}
              >
                <div className="lemma-studio__tier-header">
                  <span>[{tier}]</span>
                  <span>{String(tierNodes.length)}</span>
                </div>

                {tierNodes.length === 0 ? (
                  <div className="lemma-studio__empty-tier">No matching lemmas</div>
                ) : (
                  tierNodes.map((node) => {
                    const isSelected = node.lemma_id === selectedLemmaId;
                    const lineage = lineageMap.get(node.lemma_id);
                    const badgeClass = getLemmaVerdictBadgeClass(node.verdict);
                    const hasDrt = node.drt !== null && node.drt !== undefined;
                    const drtSamples =
                      hasDrt && typeof node.drt?.samples_checked === 'number'
                        ? node.drt.samples_checked
                        : null;

                    return (
                      <button
                        key={node.lemma_id}
                        type="button"
                        className="lemma-node-card"
                        data-testid={`lemma-node-card-${node.lemma_id}`}
                        data-verdict={node.verdict}
                        data-lineage={lineage}
                        aria-pressed={isSelected}
                        onClick={() => {
                          setRlsHighlighted(false);
                          setExplicitSelectedId(node.lemma_id);
                        }}
                      >
                        <span className="lemma-node-card__top">
                          <code className="lemma-node-card__id">{node.lemma_id}</code>
                          <span className={`admin-diag-badge ${badgeClass}`}>{node.verdict}</span>
                        </span>
                        <span className="lemma-node-card__title">{node.title}</span>
                        <span className="lemma-node-card__meta">
                          <span>{node.domain}</span>
                          {hasDrt ? (
                            <span className="lemma-studio__tag lemma-studio__tag--drt">
                              {drtSamples !== null ? `DRT ${String(drtSamples)}` : 'DRT Oracle'}
                            </span>
                          ) : (
                            <span className="lemma-studio__tag lemma-studio__tag--model-only">
                              Model-Only
                            </span>
                          )}
                        </span>
                      </button>
                    );
                  })
                )}
              </div>
            );
          })}
        </div>
      ) : (
        <div className="lemma-studio__mermaid-wrap" data-testid="lemma-mermaid-container">
          {mermaidDiagram.truncated && (
            <Callout
              variant="info"
              title="Bounded Mermaid DAG Projection"
              compact={true}
              testId="lemma-mermaid-truncation-note"
            >
              Showing {String(mermaidDiagram.renderedNodeCount)} of{' '}
              {String(mermaidDiagram.totalValidCount)} nodes centered on the selected lineage
              (capped at 120 nodes for worker rendering responsiveness).
            </Callout>
          )}
          <MermaidBlockView
            source={mermaidDiagram.source}
            readOnly={true}
            testId="lemma-mermaid-dag"
          />
        </div>
      )}

      {/* Forensic Node Inspector & Redacted Counterexample Well */}
      {selectedNode && (
        <section
          className="lemma-studio__inspector"
          data-testid="lemma-inspector-panel"
          aria-label="Selected Lemma Forensic Inspector"
        >
          <div className="lemma-studio__inspector-header">
            <div>
              <h3 className="lemma-studio__inspector-title">
                <code className="lemma-studio__mono">{selectedNode.lemma_id}</code> -{' '}
                {selectedNode.title}
              </h3>
              <p className="lemma-studio__inspector-desc">{selectedNode.description}</p>
            </div>
            <div className="lemma-studio__inspector-badges">
              <span className="admin-diag-badge">[{selectedNode.tier}]</span>
              <span className="admin-diag-badge">{selectedNode.domain}</span>
              <span
                className={`admin-diag-badge ${getLemmaVerdictBadgeClass(selectedNode.verdict)}`}
              >
                {selectedNode.verdict}
              </span>
            </div>
          </div>

          <div className="lemma-studio__grounding-row" data-testid="lemma-inspector-grounding">
            {selectedNode.drt !== null && selectedNode.drt !== undefined ? (
              <>
                <span className="lemma-studio__tag lemma-studio__tag--drt">
                  Runtime-Grounded DRT Oracle
                </span>
                <span>
                  Differential Random Testing verified{' '}
                  {String(selectedNode.drt.samples_checked ?? 0)} concrete oracle trials (
                  {String(selectedNode.canaries_killed)}/{String(selectedNode.canaries_total)}{' '}
                  mutation canaries killed).
                </span>
              </>
            ) : (
              <>
                <span
                  className="lemma-studio__tag lemma-studio__tag--model-only"
                  data-testid="lemma-inspector-model-only-badge"
                >
                  Model-Only Symbolic Proof
                </span>
                <span>
                  Proves logical QF_BV implication ({String(selectedNode.canaries_killed)}/
                  {String(selectedNode.canaries_total)} mutation canaries killed) without an
                  attached DRT oracle; concrete Tier 0 host enforcement (SSRF, O_NOFOLLOW path
                  guards, HTML/SVG sanitization, linear regex scrubbing) is verified by platform
                  integration tests.
                </span>
              </>
            )}
          </div>

          <div>
            <span className="lemma-studio__posture-label">QF_BV Symbolic Predicate Summary</span>
            <pre className="lemma-studio__well" data-testid="lemma-inspector-smt-predicate">
              <code>{selectedNode.predicate_summary}</code>
            </pre>
          </div>

          <div className="lemma-studio__inspector-grid">
            <div className="lemma-studio__dep-group">
              <span className="lemma-studio__posture-label">
                Upstream Dependencies ({String(selectedUpstreamDeps.length)})
              </span>
              <div className="lemma-studio__dep-chips">
                {selectedUpstreamDeps.length === 0 ? (
                  <span className="lemma-studio__posture-footer">Root source assumption</span>
                ) : (
                  selectedUpstreamDeps.map((depId) => (
                    <button
                      key={depId}
                      type="button"
                      className="lemma-studio__dep-btn"
                      data-testid={`lemma-jump-upstream-${depId}`}
                      onClick={() => {
                        handleSelectLemmaOrSentinel(depId);
                      }}
                    >
                      {depId}
                    </button>
                  ))
                )}
              </div>
            </div>

            <div className="lemma-studio__dep-group">
              <span className="lemma-studio__posture-label">
                Downstream Dependents ({String(selectedDownstreamDeps.length)})
              </span>
              <div className="lemma-studio__dep-chips">
                {selectedDownstreamDeps.length === 0 ? (
                  <span className="lemma-studio__posture-footer">Top-level theorem terminal</span>
                ) : (
                  selectedDownstreamDeps.map((childId) => (
                    <button
                      key={childId}
                      type="button"
                      className="lemma-studio__dep-btn"
                      data-testid={`lemma-jump-downstream-${childId}`}
                      onClick={() => {
                        handleSelectLemmaOrSentinel(childId);
                      }}
                    >
                      {childId}
                    </button>
                  ))
                )}
              </div>
            </div>

            <div className="lemma-studio__dep-group">
              <span className="lemma-studio__posture-label">ROBDD Complexity &amp; Digests</span>
              <div className="lemma-studio__posture-footer">
                Max BDD nodes: {String(selectedNode.complexity?.max_bdd_nodes ?? 0)} | Spec SHA:{' '}
                <code className="lemma-studio__mono">{selectedNode.spec_sha256.slice(0, 12)}</code>{' '}
                | Merkle:{' '}
                <code className="lemma-studio__mono">
                  {selectedNode.merkle_sha256.slice(0, 12)}
                </code>
              </div>
            </div>
          </div>

          {showCounterexampleWell && (
            <div
              className="lemma-studio__counterexample-well"
              data-testid="lemma-counterexample-well"
            >
              <strong>Forensic Refutation / Counterexample Witness</strong>
              {selectedNode.counterexample_redacted ? (
                <p
                  className="lemma-studio__counterexample-msg"
                  data-testid="lemma-counterexample-redacted-msg"
                >
                  Concrete counterexample witness bindings are redacted for Workspace
                  Administrators to prevent cross-tenant schema or principal disclosure. Escalate
                  to a Server Administrator to inspect raw refutation assignments.
                </p>
              ) : selectedNode.counterexample ? (
                <>
                  {selectedNode.counterexample.decoded_summary && (
                    <p className="lemma-studio__counterexample-msg">
                      {selectedNode.counterexample.decoded_summary}
                    </p>
                  )}
                  <pre className="lemma-studio__well">
                    <code>
                      {JSON.stringify(selectedNode.counterexample.assignments ?? {}, null, 2)}
                    </code>
                  </pre>
                </>
              ) : selectedStaleReasons.length > 0 ? (
                <pre className="lemma-studio__well">
                  <code>{selectedStaleReasons.join('\n')}</code>
                </pre>
              ) : (
                <p className="lemma-studio__counterexample-msg">
                  PostgreSQL RLS catalog equivalence reported status {rlsVerdict}. Review role and
                  exposed-view findings in the RLS Equivalence card above.
                </p>
              )}
            </div>
          )}
        </section>
      )}

      {/* Scrubbed Hash-Chained Proof Receipt Ledger */}
      {receiptsData && receiptsData.items.length > 0 && (
        <section
          className="lemma-studio__ledger"
          data-testid="lemma-receipt-ledger"
          aria-label="Recent Scrubbed Proof Receipts"
        >
          <span className="lemma-studio__posture-label">
            Recent Hash-Chained Proof Receipts ({String(receiptsData.items.length)})
          </span>
          <div className="lemma-studio__ledger-list">
            {receiptsData.items.map((item) => {
              const parsed = extractSafeProofReceipt(item.receipt);
              const rawRec = item.receipt;
              const verdict =
                parsed?.verdict ??
                (typeof rawRec.verdict === 'string' ? rawRec.verdict : 'UNVERIFIED');
              const theoremId =
                parsed?.theorem_id ??
                (typeof rawRec.theorem_id === 'string' ? rawRec.theorem_id : 'UNKNOWN');
              const failedId =
                parsed?.failed_lemma ??
                (typeof rawRec.failed_lemma === 'string' ? rawRec.failed_lemma : null);
              const depth =
                parsed?.delegation_depth ??
                (typeof rawRec.delegation_depth === 'number' ? rawRec.delegation_depth : 0);
              const agentId =
                parsed?.agent_principal_id ??
                (typeof rawRec.agent_principal_id === 'string'
                  ? rawRec.agent_principal_id
                  : null);
              const agentLabel =
                depth >= 1 && !agentId ? 'Redacted Agent (Out of Workspace)' : agentId;
              const shaShort =
                parsed?.receipt_sha256.slice(0, 12) ??
                (typeof rawRec.receipt_sha256 === 'string'
                  ? rawRec.receipt_sha256.slice(0, 12)
                  : 'redacted');

              return (
                <div
                  key={item.activity_id}
                  className="lemma-studio__ledger-row"
                  data-testid={`lemma-receipt-row-${item.activity_id}`}
                >
                  <div className="lemma-studio__ledger-meta">
                    <span className={`admin-diag-badge ${getLemmaVerdictBadgeClass(verdict)}`}>
                      {verdict}
                    </span>
                    <button
                      type="button"
                      className="lemma-studio__dep-btn"
                      onClick={() => {
                        handleSelectLemmaOrSentinel(failedId ?? theoremId);
                      }}
                    >
                      {failedId ?? theoremId}
                    </button>
                    <span>{item.actor_display_name ?? 'System Principal'}</span>
                    {agentLabel && (
                      <span
                        className="lemma-studio__tag"
                        data-testid={`lemma-receipt-agent-${item.activity_id}`}
                      >
                        {agentLabel}
                      </span>
                    )}
                  </div>

                  <div className="lemma-studio__ledger-meta">
                    <code className="lemma-studio__mono">{shaShort}</code>
                    <span
                      className={`admin-diag-badge ${
                        item.integrity_verified
                          ? 'admin-diag-badge--ok'
                          : 'admin-diag-badge--danger'
                      }`}
                      data-testid={`lemma-receipt-integrity-${item.activity_id}`}
                    >
                      {item.integrity_verified ? 'SHA-256 Verified' : 'Integrity Failed'}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      )}
    </section>
  );
}
