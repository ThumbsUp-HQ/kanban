// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { qk } from '../../api/queryKeys';
import {
  GateTranscriptLemmaCallout,
  LemmaProofReceiptChip,
  buildAdminLemmaHref,
} from './LemmaProofReceiptChip';
import {
  RLS_CATALOG_EQUIVALENCE_SENTINEL,
  extractSafeProofReceipt,
  formatLemmaDuration,
  getLemmaVerdictBadgeClass,
  type LemmaProofReceipt,
} from './types';
import { formatTranscriptMarkdown } from '../gates/GateTranscriptModal';
import type { GateTranscriptData } from '../gates/types';

function makeReceipt(overrides: Partial<LemmaProofReceipt> = {}): LemmaProofReceipt {
  return {
    schema_version: 'kb-lemma-receipt/v1',
    receipt_id: '01950000-0000-7000-8000-000000000001',
    receipt_sha256: 'a'.repeat(64),
    request_id: 'req-kan-859-1',
    theorem_id: 'THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK',
    discharged_lemmas: [
      'SRC_E1_EDGE_HEADER_ORIGIN',
      'REUSE_OBO_INTERSECTION',
      'INV_TENANT_CONFINEMENT',
    ],
    failed_lemma: null,
    spec_tree_sha256: 'b'.repeat(64),
    principal_id: 'usr-1',
    agent_principal_id: null,
    workspace_id: 'ws-1',
    object_id: 'obj-1',
    capability_mask: 1,
    capabilities: ['VIEW'],
    fencing_token: null,
    delegation_depth: 0,
    credential_fingerprint_12: '0123456789ab',
    verdict: 'PROVEN',
    duration_us: 0,
    receipt_hmac_sha256: 'c'.repeat(64),
    receipt_key_id: 'cryp01-v1',
    complete_sharing_verified: true,
    public_share_active: false,
    ...overrides,
  };
}

describe('LemmaProofReceiptChip and receipt helpers', () => {
  const writeTextMock = vi.fn().mockResolvedValue(undefined);

  beforeEach(() => {
    writeTextMock.mockClear();
    Object.assign(navigator, {
      clipboard: { writeText: writeTextMock },
    });
  });

  it('validates, scrubs secrets, formats durations, and maps verdict badge classes in types.ts', () => {
    expect(extractSafeProofReceipt(null)).toBeNull();
    expect(extractSafeProofReceipt([])).toBeNull();
    expect(extractSafeProofReceipt({ theorem_id: 'BAD ID WITH SPACES' })).toBeNull();

    const secretType = 'adm';
    const syntheticSecret = ['kb', secretType, 'secretTokenPayload123456'].join('_');
    const parsed = extractSafeProofReceipt({
      ...makeReceipt(),
      request_id: `Bearer ${syntheticSecret}`,
      credential_fingerprint_12: 'NOT_HEX_12',
      receipt_hmac_sha256: 'NOT_HEX_64',
      discharged_lemmas: ['SRC_E1_EDGE_HEADER_ORIGIN', 42, 'BAD SPACE'],
      capabilities: ['VIEW', 'EDIT', ''],
      fencing_token: 3,
    });
    expect(parsed).not.toBeNull();
    expect(parsed?.request_id).toBe('[REDACTED]');
    expect(parsed?.credential_fingerprint_12).toBeNull();
    expect(parsed?.receipt_hmac_sha256).toBeNull();
    expect(parsed?.discharged_lemmas).toEqual(['SRC_E1_EDGE_HEADER_ORIGIN']);
    expect(parsed?.fencing_token).toBe(3);

    const fallbackNumeric = extractSafeProofReceipt({
      receipt_id: 'rec-min',
      receipt_sha256: 'a'.repeat(64),
      spec_tree_sha256: 'b'.repeat(64),
      theorem_id: 'ns:THM_MIN',
      verdict: 'STALE_DEPENDENCY',
      schema_version: '',
      discharged_lemmas: 'not-an-array',
      capabilities: null,
      duration_us: -5,
      delegation_depth: 'bad',
      capability_mask: -1,
    });
    expect(fallbackNumeric?.schema_version).toBe('kb-lemma-receipt/v1');
    expect(fallbackNumeric?.duration_us).toBe(0);
    expect(fallbackNumeric?.delegation_depth).toBe(0);
    expect(fallbackNumeric?.capability_mask).toBe(0);
    expect(fallbackNumeric?.discharged_lemmas).toEqual([]);
    expect(fallbackNumeric?.capabilities).toEqual([]);
    if (fallbackNumeric) {
      expect(buildAdminLemmaHref(fallbackNumeric)).toBe('/admin/lemmas');
    }

    expect(formatLemmaDuration(0)).toEqual({
      shortLabel: '<1 ms',
      detailLabel: 'Pre-verified catalog digest (<1 ms)',
    });
    expect(formatLemmaDuration(420)).toEqual({
      shortLabel: '<1 ms',
      detailLabel: '<1 ms (420 us)',
    });
    expect(formatLemmaDuration(2450)).toEqual({
      shortLabel: '2.5 ms',
      detailLabel: '2.5 ms (2450 us)',
    });

    expect(getLemmaVerdictBadgeClass('PROVEN')).toBe('admin-diag-badge--ok');
    expect(getLemmaVerdictBadgeClass('STALE_DEPENDENCY')).toBe('admin-diag-badge--warn');
    expect(getLemmaVerdictBadgeClass('UNVERIFIED')).toBe('admin-diag-badge--warn');
    expect(getLemmaVerdictBadgeClass('POSSIBLE')).toBe('admin-diag-badge--warn');
    expect(getLemmaVerdictBadgeClass('UNKNOWN')).toBe('admin-diag-badge--warn');
    expect(getLemmaVerdictBadgeClass('COUNTEREXAMPLE')).toBe('admin-diag-badge--danger');
    expect(getLemmaVerdictBadgeClass('VACUOUS_ASSUMPTIONS')).toBe('admin-diag-badge--danger');
    expect(getLemmaVerdictBadgeClass('COMPLEXITY_BUDGET_EXCEEDED')).toBe(
      'admin-diag-badge--danger',
    );
    expect(getLemmaVerdictBadgeClass('LEAK')).toBe('admin-diag-badge--danger');
  });

  it('renders access-inspector chip with EmojiHint, expand/collapse drawer, copy SHA, and role-gated Studio link', async () => {
    const qc = new QueryClient();
    qc.setQueryData(qk.me(), { is_server_admin: false, is_workspace_admin: false });
    const receipt = makeReceipt();

    const { container, rerender } = render(
      <QueryClientProvider client={qc}>
        <LemmaProofReceiptChip receipt={receipt} surface="access-inspector" />
      </QueryClientProvider>,
    );

    // Zero inline style attributes
    expect(container.querySelectorAll('[style]')).toHaveLength(0);
    expect(screen.getByTestId('access-lemma-emoji-hint')).toBeDefined();

    const toggle = screen.getByTestId('access-lemma-receipt-toggle');
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(toggle.textContent).toContain('Verified by 3 Security Lemmas');
    expect(screen.queryByTestId('access-lemma-receipt-drawer')).toBeNull();

    fireEvent.click(toggle);
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(screen.getByTestId('access-lemma-receipt-drawer')).toBeDefined();
    expect(screen.getByTestId('access-lemma-theorem-id').textContent).toBe(
      'THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK',
    );
    expect(screen.getByTestId('access-lemma-spec-sha').textContent).toBe('bbbbbbbbbbbb');
    // Non-admin viewer does NOT see /admin/lemmas deep link
    expect(screen.queryByTestId('access-lemma-studio-link')).toBeNull();

    fireEvent.click(screen.getByTestId('access-lemma-copy-sha-btn'));
    await waitFor(() => {
      expect(writeTextMock).toHaveBeenCalledWith('b'.repeat(64));
    });

    // Upgrade cached principal to workspace admin -> deep link renders
    qc.setQueryData(qk.me(), { is_workspace_admin: true });
    rerender(
      <QueryClientProvider client={qc}>
        <LemmaProofReceiptChip receipt={receipt} surface="access-inspector" isAdmin={true} />
      </QueryClientProvider>,
    );
    const link = screen.getByTestId('access-lemma-studio-link');
    expect(link.getAttribute('href')).toBe(
      '/admin/lemmas?lemma=THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK',
    );
    expect(container.querySelectorAll('[style]')).toHaveLength(0);
  });

  it('renders gate-transcript chip, role=note Callout, RLS sentinel href, and formatTranscriptMarkdown export', async () => {
    const failedRlsReceipt = makeReceipt({
      theorem_id: 'THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION',
      verdict: 'COUNTEREXAMPLE',
      failed_lemma: RLS_CATALOG_EQUIVALENCE_SENTINEL,
      delegation_depth: 2,
      duration_us: 1850,
    });

    expect(buildAdminLemmaHref(failedRlsReceipt)).toBe(
      '/admin/lemmas?lemma=RLS_CATALOG_EQUIVALENCE#lemma-rls-equivalence-card',
    );

    const qc = new QueryClient();
    qc.setQueryData(['auth', 'current-user'], { workspace_role: 'WORKSPACE_ADMIN' });

    const { container } = render(
      <QueryClientProvider client={qc}>
        <LemmaProofReceiptChip receipt={failedRlsReceipt} surface="gate-transcript" />
      </QueryClientProvider>,
    );

    const toggle = screen.getByTestId('gate-lemma-receipt-toggle');
    expect(toggle.textContent).toContain('Security Lemma Alert (RLS_CATALOG_EQUIVALENCE)');
    fireEvent.click(toggle);

    const callout = screen.getByTestId('gate-transcript-lemma-callout');
    expect(callout.getAttribute('role')).toBe('note');
    expect(screen.getByTestId('gate-lemma-delegation-depth').textContent).toBe('2');
    expect(screen.getByTestId('gate-lemma-studio-link').getAttribute('href')).toBe(
      '/admin/lemmas?lemma=RLS_CATALOG_EQUIVALENCE#lemma-rls-equivalence-card',
    );

    fireEvent.click(screen.getByTestId('gate-lemma-copy-sha-btn'));
    await waitFor(() => {
      expect(writeTextMock).toHaveBeenCalledWith('b'.repeat(64));
    });
    expect(container.querySelectorAll('[style]')).toHaveLength(0);

    // Null receipt renders nothing
    const emptyRender = render(<GateTranscriptLemmaCallout receipt={null} />);
    expect(emptyRender.container.firstChild).toBeNull();

    // Verify formatTranscriptMarkdown() includes ## Security Lemma Proof Receipt with zero Unicode dashes
    const transcript: GateTranscriptData = {
      execution_id: 'exec-859',
      issue_id: 'iss-859',
      project_id: 'proj-kan',
      hook_name: 'agency-reality-checker-done-gate',
      hook_kind: 'agent_gate',
      harness_kind: 'in_app_sdk',
      harness_label: 'in_app_sdk',
      outcome_status: 'rejected',
      is_partial: false,
      error_code: 'DELEGATION_ATTENUATION_VIOLATION',
      turn_count: 0,
      tool_call_count: 0,
      duration_ms: 12,
      harness_metadata: {
        proof_receipt: failedRlsReceipt,
      },
      messages: [],
      tool_calls: [],
      started_at: '2026-12-25T21:00:00Z',
      created_at: '2026-12-25T21:00:00Z',
    };
    const md = formatTranscriptMarkdown(transcript);
    expect(md).toContain('## Security Lemma Proof Receipt');
    expect(md).toContain('`THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION`');
    expect(md).toContain('- **Failed Lemma:** `RLS_CATALOG_EQUIVALENCE`');
    expect(md).toContain('- **Delegation Depth:** 2');
    expect(md).toContain('`0123456789ab`');
    expect(md).not.toMatch(/[\u2013\u2014]/);

    // Controlled mode, singular lemma count, failed access-inspector drawer, standalone providerless render, and PROVEN/STALE callouts
    const onExpandedChange = vi.fn();
    const singleFailedAccess = makeReceipt({
      discharged_lemmas: ['SRC_ONLY_ONE'],
      verdict: 'STALE_DEPENDENCY',
      failed_lemma: 'SRC_ONLY_ONE',
    });
    const standalone = render(
      <LemmaProofReceiptChip
        receipt={singleFailedAccess}
        surface="access-inspector"
        expanded={true}
        onExpandedChange={onExpandedChange}
      />,
    );
    expect(standalone.container.textContent).toContain('SRC_ONLY_ONE');
    const firstAccessToggle = screen.getAllByTestId('access-lemma-receipt-toggle')[0];
    if (firstAccessToggle) {
      fireEvent.click(firstAccessToggle);
    }
    expect(onExpandedChange).toHaveBeenCalledWith(false);
    standalone.unmount();

    const provenSingle = render(
      <LemmaProofReceiptChip
        receipt={makeReceipt({ discharged_lemmas: ['SRC_ONLY_ONE'] })}
        surface="gate-transcript"
      />,
    );
    expect(provenSingle.container.textContent).toContain('Verified by 1 Security Lemma');
    const firstGateToggle = screen.getAllByTestId('gate-lemma-receipt-toggle')[0];
    if (firstGateToggle) {
      fireEvent.click(firstGateToggle);
    }
    provenSingle.unmount();

    const staleCallout = render(
      <GateTranscriptLemmaCallout
        receipt={makeReceipt({ verdict: 'STALE_DEPENDENCY' })}
        isAdmin={false}
      />,
    );
    expect(staleCallout.container.textContent).toContain('STALE_DEPENDENCY');
    staleCallout.unmount();

    const nullChip = render(<LemmaProofReceiptChip receipt={null} surface="access-inspector" />);
    expect(nullChip.container.firstChild).toBeNull();
  });
});
