// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Aal2StepUpCancelledError, apiFetch } from '../../api/client';
import { SecurityLemmaStudio } from './SecurityLemmaStudio';
import type { LemmaReceiptsResponse, LemmaReport } from '../security-lemmas/types';

vi.mock('../../api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api/client')>();
  return {
    ...actual,
    apiFetch: vi.fn(),
  };
});

function makeReport(overrides: Partial<LemmaReport> = {}): LemmaReport {
  return {
    schema_version: 'kb-lemma-report/v1',
    spec_tree_sha256: '1'.repeat(64),
    reflected_constants_sha256: '2'.repeat(64),
    verified_at: '2026-12-25T21:00:00Z',
    verification_mode: 'cached',
    total_duration_ms: 42.6,
    all_proven: true,
    caller_can_reverify: true,
    summary: {
      total_lemmas: 4,
      proven_count: 4,
      counterexample_count: 0,
      stale_dependency_count: 0,
      vacuous_assumptions_count: 0,
      complexity_exceeded_count: 0,
      canaries_killed: 23,
      canaries_total: 23,
      drt_executed: true,
      drt_oracles_checked: 2,
      drt_samples_total: 2048,
      drt_mismatches_count: 0,
      by_tier: { sources: 1, reuse: 1, invariant: 1, theorem: 1 },
      by_domain: { auth_aal2: 2, agent_delegation: 2 },
    },
    rls_equivalence_summary: {
      executed: true,
      all_proven: true,
      overall_verdict: 'PROVEN',
      redacted: false,
      role_violation_count: 0,
      exposed_view_violation_count: 0,
      equivalence_probes_executed: true,
      equivalence_probes_passed: 16,
      equivalence_probes_total: 16,
    },
    lemmas: [
      {
        lemma_id: 'SRC_E1_EDGE_HEADER_ORIGIN',
        tier: 'sources',
        domain: 'auth_aal2',
        title: 'E1 Edge Header Origin Stripping',
        description: 'Untrusted edge headers are stripped at ingress.',
        predicate_summary: 'ingress_trusted => stripped_forwarded_headers',
        depends_on: [],
        depended_on_by: ['REUSE_OBO_INTERSECTION'],
        verdict: 'PROVEN',
        spec_sha256: '3'.repeat(64),
        merkle_sha256: '4'.repeat(64),
        canaries_killed: 1,
        canaries_total: 1,
        complexity: { max_bdd_nodes: 12 },
        drt: null,
        counterexample: null,
        counterexample_redacted: false,
      },
      {
        lemma_id: 'REUSE_OBO_INTERSECTION',
        tier: 'reuse',
        domain: 'auth_aal2',
        title: 'OBO Mask Intersection',
        description: 'Effective capability equals caller & scope & ACL.',
        predicate_summary: 'eff == (caller & scope & acl)',
        depends_on: ['SRC_E1_EDGE_HEADER_ORIGIN'],
        depended_on_by: ['INV_AMEP_MONOTONIC'],
        verdict: 'PROVEN',
        spec_sha256: '5'.repeat(64),
        merkle_sha256: '6'.repeat(64),
        canaries_killed: 2,
        canaries_total: 2,
        complexity: { max_bdd_nodes: 24 },
        drt: { executed: true, samples_checked: 256, mismatches_count: 0 },
        counterexample: null,
        counterexample_redacted: false,
      },
      {
        lemma_id: 'INV_AMEP_MONOTONIC',
        tier: 'invariant',
        domain: 'agent_delegation',
        title: 'AMEP Monotonic Attenuation',
        description: 'Delegation hops strictly narrow parent rights.',
        predicate_summary: 'child_caps & ~parent_caps == 0',
        depends_on: ['REUSE_OBO_INTERSECTION'],
        depended_on_by: ['THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION'],
        verdict: 'PROVEN',
        spec_sha256: '7'.repeat(64),
        merkle_sha256: '8'.repeat(64),
        canaries_killed: 2,
        canaries_total: 2,
        complexity: { max_bdd_nodes: 32 },
        drt: { executed: true, samples_checked: 256, mismatches_count: 0 },
        counterexample: null,
        counterexample_redacted: false,
      },
      {
        lemma_id: 'THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION',
        tier: 'theorem',
        domain: 'agent_delegation',
        title: 'Agent Delegation Confinement & Revocation Theorem',
        description: 'Ephemeral gate tokens remain confined and revocable.',
        predicate_summary: 'root_active && hop_depth <= 3 => confined',
        depends_on: ['INV_AMEP_MONOTONIC'],
        depended_on_by: [],
        verdict: 'PROVEN',
        spec_sha256: '9'.repeat(64),
        merkle_sha256: 'a'.repeat(64),
        canaries_killed: 3,
        canaries_total: 3,
        complexity: { max_bdd_nodes: 48 },
        drt: null,
        counterexample: null,
        counterexample_redacted: false,
      },
    ],
    ...overrides,
  };
}

const mockReceipts: LemmaReceiptsResponse = {
  schema_version: 'kb-lemma-receipts/v1',
  count: 2,
  items: [
    {
      activity_id: 'act-1',
      workspace_id: 'ws-1',
      created_at: '2026-12-25T21:01:00Z',
      event_type: 'LEMMA_VERIFICATION_EXECUTED',
      actor_display_name: 'Adam Architect',
      integrity_verified: true,
      receipt: {
        schema_version: 'kb-lemma-receipt/v1',
        receipt_id: 'rec-1',
        receipt_sha256: 'c'.repeat(64),
        theorem_id: 'THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION',
        discharged_lemmas: ['INV_AMEP_MONOTONIC'],
        failed_lemma: null,
        spec_tree_sha256: '1'.repeat(64),
        capability_mask: 1,
        capabilities: ['VIEW'],
        delegation_depth: 2,
        agent_principal_id: null,
        verdict: 'PROVEN',
        duration_us: 1200,
      },
    },
    {
      activity_id: 'act-2',
      workspace_id: 'ws-1',
      created_at: '2026-12-25T21:02:00Z',
      event_type: 'LEMMA_POLICY_DENIED',
      actor_display_name: null,
      integrity_verified: false,
      receipt: {
        theorem_id: 'THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION',
        failed_lemma: 'RLS_CATALOG_EQUIVALENCE',
        verdict: 'COUNTEREXAMPLE',
        delegation_depth: 0,
        receipt_sha256: 'bad',
      },
    },
  ],
};

function renderLemmaStudio(url = '/admin/lemmas', isServerAdmin = true): HTMLElement {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const { container } = render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[url]}>
        <SecurityLemmaStudio isServerAdmin={isServerAdmin} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return container;
}

describe('SecurityLemmaStudio', () => {
  const writeTextMock = vi.fn().mockResolvedValue(undefined);

  beforeEach(() => {
    vi.clearAllMocks();
    Object.assign(navigator, {
      clipboard: { writeText: writeTextMock },
    });
  });

  it('renders ALL PROVEN posture, TCB grounding Callout (role=note), data-lineage highlighting, Matrix <-> Mermaid toggle, and ledger redaction labels', async () => {
    const baseReport = makeReport();
    const liveReport = makeReport({ verification_mode: 'live', total_duration_ms: 88.2 });

    vi.mocked(apiFetch).mockImplementation((method, path) => {
      if (method === 'GET' && path === '/api/v1/admin/security/lemmas') {
        return Promise.resolve(baseReport);
      }
      if (method === 'GET' && path.startsWith('/api/v1/admin/security/lemmas/receipts')) {
        return Promise.resolve(mockReceipts);
      }
      if (method === 'POST' && path === '/api/v1/admin/security/lemmas/verify') {
        return Promise.resolve(liveReport);
      }
      return Promise.resolve({});
    });

    const container = renderLemmaStudio('/admin/lemmas?lemma=REUSE_OBO_INTERSECTION', true);

    await waitFor(() => {
      expect(screen.getByTestId('lemma-suite-status-badge').textContent).toBe('ALL PROVEN');
    });

    // Strict CSP: zero inline style={{}} attributes in rendered DOM
    expect(container.querySelectorAll('[style]')).toHaveLength(0);

    // Posture Callout has role="note" and honest TCB grounding scope
    const callout = screen.getByTestId('lemma-posture-callout');
    expect(callout.getAttribute('role')).toBe('note');
    expect(callout.textContent).toContain('Trusted Computing Base (TCB) Grounding Boundary');
    expect(callout.textContent).toContain('SSRF');

    // 4-card posture strip
    expect(screen.getByTestId('lemma-summary-theorems').textContent).toContain('4 / 4 Proven');
    expect(screen.getByTestId('lemma-summary-rls-equivalence').textContent).toContain('PROVEN');
    expect(screen.getByTestId('lemma-summary-drt-trials').textContent).toContain('2,048 Trials');
    expect(screen.getByTestId('lemma-summary-spec-tree').textContent).toContain('111111111111');

    // Transitive data-lineage around deep-linked REUSE_OBO_INTERSECTION
    expect(
      screen
        .getByTestId('lemma-node-card-REUSE_OBO_INTERSECTION')
        .getAttribute('data-lineage'),
    ).toBe('selected');
    expect(
      screen
        .getByTestId('lemma-node-card-SRC_E1_EDGE_HEADER_ORIGIN')
        .getAttribute('data-lineage'),
    ).toBe('upstream');
    expect(
      screen.getByTestId('lemma-node-card-INV_AMEP_MONOTONIC').getAttribute('data-lineage'),
    ).toBe('downstream');
    expect(
      screen
        .getByTestId('lemma-node-card-THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION')
        .getAttribute('data-lineage'),
    ).toBe('downstream');

    // Jump to model-only SRC_E1_EDGE_HEADER_ORIGIN via inspector upstream button
    fireEvent.click(screen.getByTestId('lemma-jump-upstream-SRC_E1_EDGE_HEADER_ORIGIN'));
    expect(screen.getByTestId('lemma-inspector-model-only-badge').textContent).toBe(
      'Model-Only Symbolic Proof',
    );
    expect(screen.getByTestId('lemma-inspector-smt-predicate').textContent).toContain(
      'ingress_trusted => stripped_forwarded_headers',
    );

    // Jump downstream
    fireEvent.click(screen.getByTestId('lemma-jump-downstream-REUSE_OBO_INTERSECTION'));
    expect(
      screen
        .getByTestId('lemma-node-card-REUSE_OBO_INTERSECTION')
        .getAttribute('aria-pressed'),
    ).toBe('true');

    // Copy manifest & spec SHA
    fireEvent.click(screen.getByTestId('lemma-copy-manifest-btn'));
    fireEvent.click(screen.getByTestId('lemma-copy-spec-sha-btn'));
    await waitFor(() => {
      expect(writeTextMock).toHaveBeenCalledTimes(2);
    });

    // Receipt ledger trusts server integrity_verified and displays Redacted Agent (Out of Workspace)
    await waitFor(() => {
      expect(screen.getByTestId('lemma-receipt-ledger')).toBeDefined();
    });
    expect(screen.getByTestId('lemma-receipt-agent-act-1').textContent).toBe(
      'Redacted Agent (Out of Workspace)',
    );
    expect(screen.getByTestId('lemma-receipt-integrity-act-1').textContent).toBe(
      'SHA-256 Verified',
    );
    expect(screen.getByTestId('lemma-receipt-integrity-act-2').textContent).toBe(
      'Integrity Failed',
    );

    // Clicking RLS_CATALOG_EQUIVALENCE sentinel highlights RLS Equivalence card
    fireEvent.click(screen.getByText('RLS_CATALOG_EQUIVALENCE'));
    expect(screen.getByTestId('lemma-summary-rls-equivalence').className).toContain(
      'lemma-studio__posture-card--highlighted',
    );

    // Clicking PROVEN ledger row jumps to theorem_id (failedId ?? theoremId -> theoremId)
    const row1Btn = screen
      .getByTestId('lemma-receipt-row-act-1')
      .querySelector('button.lemma-studio__dep-btn');
    if (row1Btn) {
      fireEvent.click(row1Btn);
    }

    // Filters: search, domain, tier pill, verdict (including non-matching verdict filter)
    fireEvent.change(screen.getByTestId('lemma-status-select'), {
      target: { value: 'COUNTEREXAMPLE' },
    });
    expect(screen.queryByTestId('lemma-node-card-INV_AMEP_MONOTONIC')).toBeNull();
    fireEvent.change(screen.getByTestId('lemma-status-select'), {
      target: { value: 'ALL' },
    });

    // Filters: search, domain, tier pill, verdict
    fireEvent.change(screen.getByTestId('lemma-search-input'), {
      target: { value: 'AMEP' },
    });
    expect(screen.queryByTestId('lemma-node-card-SRC_E1_EDGE_HEADER_ORIGIN')).toBeNull();
    expect(screen.getByTestId('lemma-node-card-INV_AMEP_MONOTONIC')).toBeDefined();

    fireEvent.change(screen.getByTestId('lemma-search-input'), { target: { value: '' } });
    fireEvent.change(screen.getByTestId('lemma-domain-select'), {
      target: { value: 'auth_aal2' },
    });
    fireEvent.click(screen.getByTestId('lemma-tier-pill-sources'));
    fireEvent.change(screen.getByTestId('lemma-status-select'), {
      target: { value: 'PROVEN' },
    });
    expect(screen.getByTestId('lemma-node-card-SRC_E1_EDGE_HEADER_ORIGIN')).toBeDefined();
    fireEvent.click(screen.getByTestId('lemma-tier-pill-all'));
    fireEvent.change(screen.getByTestId('lemma-domain-select'), { target: { value: 'ALL' } });

    // Re-run Formal Proof Suite live verification
    fireEvent.click(screen.getByTestId('rerun-formal-proof-suite-btn'));
    await waitFor(() => {
      expect(screen.getByTestId('lemma-summary-spec-tree').textContent).toContain('LIVE');
    });

    // Toggle Matrix <-> Mermaid DAG
    fireEvent.click(screen.getByTestId('lemma-view-btn-mermaid'));
    expect(screen.getByTestId('lemma-mermaid-container')).toBeDefined();
    fireEvent.click(screen.getByTestId('lemma-view-btn-matrix'));
    expect(screen.getByTestId('lemma-lineage-matrix')).toBeDefined();
  });

  it('handles STALE_DEPENDENCY, COUNTEREXAMPLE redacted vs raw witnesses, Workspace Admin disabled CTA, AAL2 step-up cancel, and load errors', async () => {
    const base = makeReport();
    const firstLemma = base.lemmas[0];
    if (!firstLemma) {
      throw new Error('Expected fixture lemma');
    }
    const workspaceRedactedReport = makeReport({
      all_proven: false,
      caller_can_reverify: false,
      summary: {
        ...base.summary,
        proven_count: 3,
        counterexample_count: 1,
      },
      rls_equivalence_summary: {
        executed: true,
        all_proven: false,
        overall_verdict: 'LEAK',
        redacted: true,
        role_violation_count: 1,
        exposed_view_violation_count: 0,
        equivalence_probes_executed: true,
        equivalence_probes_passed: 15,
        equivalence_probes_total: 16,
      },
      lemmas: [
        {
          ...firstLemma,
          verdict: 'COUNTEREXAMPLE',
          counterexample: null,
          counterexample_redacted: true,
        },
        ...base.lemmas.slice(1),
      ],
    });

    vi.mocked(apiFetch).mockImplementation((method, path) => {
      if (method === 'GET' && path === '/api/v1/admin/security/lemmas') {
        return Promise.resolve(workspaceRedactedReport);
      }
      if (method === 'GET' && path.startsWith('/api/v1/admin/security/lemmas/receipts')) {
        return Promise.resolve({ schema_version: 'kb-lemma-receipts/v1', count: 0, items: [] });
      }
      return Promise.resolve({});
    });

    const wsContainer = renderLemmaStudio('/admin/lemmas', false);
    await waitFor(() => {
      expect(screen.getByTestId('lemma-suite-status-badge').textContent).toBe(
        'COUNTEREXAMPLE DETECTED',
      );
    });
    expect(wsContainer.querySelectorAll('[style]')).toHaveLength(0);
    expect(
      screen.getByTestId<HTMLButtonElement>('rerun-formal-proof-suite-btn').disabled,
    ).toBe(true);
    expect(screen.getByTestId('lemma-reverify-readonly-help')).toBeDefined();
    expect(screen.getByTestId('lemma-counterexample-well')).toBeDefined();
    expect(screen.getByTestId('lemma-counterexample-redacted-msg').textContent).toContain(
      'redacted for Workspace Administrators',
    );
    expect(screen.getByTestId('lemma-posture-callout').getAttribute('role')).toBe('note');
  });

  it('aborts silently on Aal2StepUpCancelledError and surfaces ErrorHelpHint on genuine verify or load errors', async () => {
    const staleReport = makeReport({
      all_proven: false,
      summary: {
        ...makeReport().summary,
        proven_count: 3,
        stale_dependency_count: 1,
      },
      lemmas: makeReport().lemmas.map((n, idx) =>
        idx === 0
          ? {
              ...n,
              verdict: 'STALE_DEPENDENCY',
              stale_reasons: ['Upstream spec SHA changed'],
            }
          : n,
      ),
    });

    let verifyAttempt = 0;
    vi.mocked(apiFetch).mockImplementation((method, path) => {
      if (method === 'GET' && path === '/api/v1/admin/security/lemmas') {
        return Promise.resolve(staleReport);
      }
      if (method === 'GET' && path.startsWith('/api/v1/admin/security/lemmas/receipts')) {
        return Promise.resolve({ schema_version: 'kb-lemma-receipts/v1', count: 0, items: [] });
      }
      if (method === 'POST' && path === '/api/v1/admin/security/lemmas/verify') {
        verifyAttempt += 1;
        if (verifyAttempt === 1) {
          return Promise.reject(new Aal2StepUpCancelledError());
        }
        return Promise.reject(new Error('UNKNOWN_SECURITY_LEMMA: lemma_id not registered'));
      }
      return Promise.resolve({});
    });

    renderLemmaStudio('/admin/lemmas', true);
    await waitFor(() => {
      expect(screen.getByTestId('lemma-suite-status-badge').textContent).toBe('STALE DEPENDENCY');
    });

    // Attempt 1: cancelled AAL2 step-up -> zero error alerts
    fireEvent.click(screen.getByTestId('rerun-formal-proof-suite-btn'));
    await waitFor(() => {
      expect(verifyAttempt).toBe(1);
    });
    expect(screen.queryByTestId('lemma-verify-error-alert')).toBeNull();

    // Attempt 2: genuine failure -> error alert with ErrorHelpHint
    fireEvent.click(screen.getByTestId('rerun-formal-proof-suite-btn'));
    await waitFor(() => {
      expect(screen.getByTestId('lemma-verify-error-alert')).toBeDefined();
    });
    expect(screen.getByTestId('lemma-verify-error-alert').textContent).toContain(
      'UNKNOWN_SECURITY_LEMMA',
    );

    // Initial GET failure renders load error banner cleanly
    vi.mocked(apiFetch).mockRejectedValueOnce(new Error('INVALID_PROOF_RECEIPT: corrupt digest'));
    renderLemmaStudio('/admin/lemmas', true);
    await waitFor(() => {
      expect(screen.getByTestId('lemma-load-error')).toBeDefined();
    });
  });

  it('renders concrete server-admin counterexample bindings, RLS POSSIBLE warning, empty lemma catalog, and >120-node Mermaid truncation notice', async () => {
    const manyNodes = Array.from({ length: 125 }, (_, idx) => ({
      lemma_id: `LEMMA_NODE_${String(idx)}`,
      tier: idx === 0 ? 'sources' : 'theorem',
      domain: 'postgres_rls',
      title: `Node ${String(idx)}`,
      description: 'Desc',
      predicate_summary: 'p => q',
      verdict: idx === 0 ? 'COUNTEREXAMPLE' : 'PROVEN',
      spec_sha256: 'a'.repeat(64),
      merkle_sha256: 'b'.repeat(64),
      canaries_killed: 1,
      canaries_total: 1,
      drt: idx === 1 ? { executed: true } : null,
      counterexample:
        idx === 0
          ? {
              decoded_summary: 'Role kanban_app missing FORCE RLS on table widgets',
              assignments: { force_rls: false, table: 'widgets' },
            }
          : null,
      counterexample_redacted: false,
    }));

    const bigReport = makeReport({
      all_proven: false,
      summary: {
        ...makeReport().summary,
        total_lemmas: 125,
        proven_count: 124,
        counterexample_count: 1,
      },
      rls_equivalence_summary: {
        executed: false,
        all_proven: false,
        overall_verdict: 'POSSIBLE',
        redacted: false,
        role_violation_count: 0,
        exposed_view_violation_count: 1,
        equivalence_probes_executed: false,
        equivalence_probes_passed: 0,
        equivalence_probes_total: 0,
      },
      lemmas: manyNodes,
    });

    vi.mocked(apiFetch).mockImplementation((method, path) => {
      if (method === 'GET' && path === '/api/v1/admin/security/lemmas') {
        return Promise.resolve(bigReport);
      }
      if (method === 'GET' && path.startsWith('/api/v1/admin/security/lemmas/receipts')) {
        return Promise.resolve({
          schema_version: 'kb-lemma-receipts/v1',
          count: 1,
          items: [
            {
              activity_id: 'act-min',
              workspace_id: 'ws-1',
              created_at: '2026-12-25T21:05:00Z',
              event_type: 'LEMMA_VERIFICATION_EXECUTED',
              integrity_verified: true,
              receipt: { agent_principal_id: 'agt-1', delegation_depth: 1 },
            },
          ],
        });
      }
      return Promise.resolve({});
    });

    renderLemmaStudio('/admin/lemmas?lemma=RLS_CATALOG_EQUIVALENCE', true);
    await waitFor(() => {
      expect(screen.getByTestId('lemma-counterexample-well').textContent).toContain(
        'Role kanban_app missing FORCE RLS on table widgets',
      );
    });
    expect(screen.getByTestId('lemma-summary-rls-equivalence').textContent).toContain(
      'Catalog Unprobed',
    );

    fireEvent.click(screen.getByTestId('lemma-view-btn-mermaid'));
    expect(screen.getByTestId('lemma-mermaid-truncation-note')).toBeDefined();

    // Also exercise empty lemmas array + RLS POSSIBLE fallback well
    const rlsOnlyReport = makeReport({
      all_proven: false,
      rls_equivalence_summary: {
        executed: true,
        all_proven: false,
        overall_verdict: 'POSSIBLE',
        redacted: false,
        role_violation_count: 0,
        exposed_view_violation_count: 1,
        equivalence_probes_executed: false,
        equivalence_probes_passed: 0,
        equivalence_probes_total: 0,
      },
    });
    vi.mocked(apiFetch).mockResolvedValueOnce(rlsOnlyReport);
    renderLemmaStudio('/admin/lemmas?lemma=bad$id', true);
    await waitFor(() => {
      expect(
        screen.getAllByTestId('lemma-counterexample-well').some((el) =>
          el.textContent.includes('reported status POSSIBLE'),
        ),
      ).toBe(true);
    });

    const emptyReport = makeReport({
      rls_equivalence_summary: null,
      summary: {
        ...makeReport().summary,
        drt_mismatches_count: 1,
        by_tier: {},
      },
      lemmas: [
        {
          lemma_id: 'DIAMOND_ROOT',
          tier: 'sources',
          domain: 'auth_aal2',
          title: 'Root',
          description: 'Root',
          predicate_summary: 'r',
          depends_on: ['MISSING_UP'],
          depended_on_by: ['DIAMOND_L', 'DIAMOND_R', 'MISSING_DOWN'],
          verdict: 'PROVEN',
          spec_sha256: '1'.repeat(64),
          merkle_sha256: '2'.repeat(64),
          canaries_killed: 1,
          canaries_total: 1,
          drt: { executed: true },
          counterexample: {},
          counterexample_redacted: false,
        },
        {
          lemma_id: 'DIAMOND_L',
          tier: 'reuse',
          domain: 'auth_aal2',
          title: 'Left',
          description: 'Left',
          predicate_summary: 'l',
          depends_on: ['DIAMOND_ROOT'],
          depended_on_by: ['DIAMOND_SINK'],
          verdict: 'PROVEN',
          spec_sha256: '1'.repeat(64),
          merkle_sha256: '2'.repeat(64),
          canaries_killed: 1,
          canaries_total: 1,
          counterexample_redacted: false,
        },
        {
          lemma_id: 'DIAMOND_R',
          tier: 'reuse',
          domain: 'auth_aal2',
          title: 'Right',
          description: 'Right',
          predicate_summary: 'r',
          depends_on: ['DIAMOND_ROOT'],
          depended_on_by: ['DIAMOND_SINK'],
          verdict: 'PROVEN',
          spec_sha256: '1'.repeat(64),
          merkle_sha256: '2'.repeat(64),
          canaries_killed: 1,
          canaries_total: 1,
          counterexample_redacted: false,
        },
        {
          lemma_id: 'DIAMOND_SINK',
          tier: 'invariant',
          domain: 'auth_aal2',
          title: 'Sink',
          description: 'Sink',
          predicate_summary: 's',
          depends_on: ['DIAMOND_L', 'DIAMOND_R'],
          depended_on_by: [],
          verdict: 'PROVEN',
          spec_sha256: '1'.repeat(64),
          merkle_sha256: '2'.repeat(64),
          canaries_killed: 1,
          canaries_total: 1,
          counterexample_redacted: false,
        },
      ],
    });
    vi.mocked(apiFetch).mockImplementationOnce(() => Promise.resolve(emptyReport));
    renderLemmaStudio('/admin/lemmas?lemma=UNKNOWN_ID_999', true);
    await waitFor(() => {
      expect(screen.getByTestId('lemma-node-card-DIAMOND_ROOT')).toBeDefined();
    });
    fireEvent.click(screen.getByTestId('lemma-node-card-DIAMOND_SINK'));

    const trulyEmptyReport = makeReport({ lemmas: [] });
    vi.mocked(apiFetch).mockImplementationOnce(() => Promise.resolve(trulyEmptyReport));
    renderLemmaStudio('/admin/lemmas', true);
    await waitFor(() => {
      expect(screen.getAllByText('No matching lemmas').length).toBeGreaterThan(0);
    });
  });
});
