// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Compositional Security Lemma & Proof Receipt contracts (KB-LEMMA-SEC-06, S3.4, S14.4).
 * Aligned 1:1 with OpenAPI LemmaReportOut, LemmaNodeOut, LemmaProofReceiptOut,
 * and LemmaReceiptsResponseOut schemas in src/api/schema.gen.ts.
 */

export type LemmaTier = 'sources' | 'reuse' | 'invariant' | 'theorem';

export type LemmaVerdict =
  | 'PROVEN'
  | 'COUNTEREXAMPLE'
  | 'STALE_DEPENDENCY'
  | 'VACUOUS_ASSUMPTIONS'
  | 'COMPLEXITY_BUDGET_EXCEEDED'
  | 'UNVERIFIED';

export type RlsOverallVerdict = 'PROVEN' | 'LEAK' | 'POSSIBLE' | 'UNKNOWN';

export interface LemmaProofReceipt {
  schema_version: string;
  receipt_id: string;
  receipt_sha256: string;
  request_id?: string | null | undefined;
  theorem_id: string;
  discharged_lemmas: string[];
  failed_lemma?: string | null | undefined;
  spec_tree_sha256: string;
  principal_id?: string | null | undefined;
  agent_principal_id?: string | null | undefined;
  workspace_id?: string | null | undefined;
  object_id?: string | null | undefined;
  capability_mask: number;
  capabilities: string[];
  fencing_token?: number | null | undefined;
  delegation_depth: number;
  credential_fingerprint_12?: string | null | undefined;
  verdict: string;
  duration_us: number;
  receipt_hmac_sha256?: string | null | undefined;
  receipt_key_id?: string | null | undefined;
  complete_sharing_verified?: boolean | null | undefined;
  public_share_active?: boolean | null | undefined;
}

export interface LemmaComplexityInfo {
  max_bdd_nodes?: number | undefined;
  min_bdd_nodes?: number | undefined;
  mean_bdd_nodes?: number | undefined;
  node_count_cv?: number | undefined;
  permutations_checked?: number | undefined;
  solve_time_ms?: number | undefined;
  [key: string]: unknown;
}

export interface LemmaDrtMismatchInfo {
  seed?: number | undefined;
  sample_index?: number | undefined;
  symbolic_allowed?: boolean | undefined;
  concrete_allowed?: boolean | undefined;
  shrunk_assignments?: Record<string, unknown> | undefined;
  [key: string]: unknown;
}

export interface LemmaDrtInfo {
  executed?: boolean | undefined;
  samples_checked?: number | undefined;
  mismatches_count?: number | undefined;
  duration_ms?: number | undefined;
  mismatch?: LemmaDrtMismatchInfo | null | undefined;
  [key: string]: unknown;
}

export interface LemmaCounterexampleInfo {
  decoded_summary?: string | undefined;
  assignments?: Record<string, unknown> | undefined;
  [key: string]: unknown;
}

export interface LemmaNode {
  lemma_id: string;
  tier: string;
  domain: string;
  title: string;
  description: string;
  predicate_summary: string;
  depends_on?: string[] | undefined;
  depended_on_by?: string[] | undefined;
  entrypoints?: string[] | undefined;
  assets?: string[] | undefined;
  verdict: string;
  spec_sha256: string;
  merkle_sha256: string;
  stale_reasons?: string[] | undefined;
  canaries_killed: number;
  canaries_total: number;
  complexity?: LemmaComplexityInfo | undefined;
  drt?: LemmaDrtInfo | null | undefined;
  counterexample?: LemmaCounterexampleInfo | null | undefined;
  counterexample_redacted: boolean;
}

export interface RlsEquivalenceSummary {
  executed: boolean;
  all_proven: boolean;
  overall_verdict: RlsOverallVerdict;
  redacted: boolean;
  counts?: Record<string, number> | undefined;
  table_violation_count?: number | undefined;
  table_violations?: string[] | undefined;
  role_violation_count: number;
  role_violations?: string[] | undefined;
  exposed_view_violation_count: number;
  exposed_view_violations?: string[] | undefined;
  equivalence_probes_executed: boolean;
  equivalence_probes_passed: number;
  equivalence_probes_total: number;
}

export interface LemmaReportSummary {
  total_lemmas: number;
  proven_count: number;
  counterexample_count: number;
  stale_dependency_count: number;
  vacuous_assumptions_count: number;
  complexity_exceeded_count: number;
  canaries_killed: number;
  canaries_total: number;
  drt_executed: boolean;
  drt_oracles_checked: number;
  drt_samples_total: number;
  drt_mismatches_count: number;
  by_tier: Record<string, number>;
  by_domain: Record<string, number>;
}

export interface LemmaReport {
  schema_version: 'kb-lemma-report/v1';
  spec_tree_sha256: string;
  reflected_constants_sha256: string;
  verified_at: string;
  verification_mode: 'cached' | 'live';
  total_duration_ms: number;
  all_proven: boolean;
  caller_can_reverify: boolean;
  summary: LemmaReportSummary;
  rls_equivalence_summary?: RlsEquivalenceSummary | null | undefined;
  lemmas: LemmaNode[];
  receipt?: LemmaProofReceipt | null | undefined;
  smt2_bundle?: Record<string, string> | null | undefined;
}

export interface LemmaReceiptItem {
  activity_id: string;
  workspace_id: string;
  created_at: string;
  event_type: string;
  actor_principal_id?: string | null | undefined;
  actor_display_name?: string | null | undefined;
  object_id?: string | null | undefined;
  object_type?: string | null | undefined;
  canonical_key?: string | null | undefined;
  integrity_verified: boolean;
  receipt: Record<string, unknown>;
}

export interface LemmaReceiptsResponse {
  schema_version: 'kb-lemma-receipts/v1';
  count: number;
  items: LemmaReceiptItem[];
}

export const LEMMA_TIER_ORDER: readonly LemmaTier[] = [
  'sources',
  'reuse',
  'invariant',
  'theorem',
] as const;

export const RLS_CATALOG_EQUIVALENCE_SENTINEL = 'RLS_CATALOG_EQUIVALENCE';

const SAFE_LEMMA_ID_RE = /^[A-Za-z0-9_.:-]{2,96}$/;
const SAFE_HEX64_RE = /^[0-9a-f]{64}$/i;
const SAFE_HEX12_RE = /^[0-9a-f]{12}$/i;
const RAW_SECRET_TOKEN_RE =
  /(?:\bkb_[a-z0-9_]+_[A-Za-z0-9_-]{8,}|(?<![A-Za-z0-9_-])shr_[A-Za-z0-9_-]{8,}|\beyJ[A-Za-z0-9_-]{6,}\.|Bearer\s+\S+)/i;

function sanitizeAsciiString(val: unknown, maxLen = 160): string | null {
  if (typeof val !== 'string') {
    return null;
  }
  const trimmed = val.trim();
  if (trimmed.length === 0 || trimmed.length > maxLen) {
    return null;
  }
  if (RAW_SECRET_TOKEN_RE.test(trimmed)) {
    return '[REDACTED]';
  }
  return trimmed.replace(/[\u2013\u2014]/g, '-');
}

/**
 * Validates and normalizes an untrusted proof_receipt object (from AccessManifest,
 * GateTranscriptData.harness_metadata, or LemmaReceiptItem.receipt) into a safe
 * 23-field LemmaProofReceipt structure with zero raw secret leakage.
 */
export function extractSafeProofReceipt(raw: unknown): LemmaProofReceipt | null {
  if (raw === null || typeof raw !== 'object' || Array.isArray(raw)) {
    return null;
  }
  const obj = raw as Record<string, unknown>;
  const theoremId = sanitizeAsciiString(obj.theorem_id, 128);
  const verdict = sanitizeAsciiString(obj.verdict, 64);
  const receiptId = sanitizeAsciiString(obj.receipt_id, 128);
  const rawReceiptSha = typeof obj.receipt_sha256 === 'string' ? obj.receipt_sha256.trim() : '';
  const rawSpecSha = typeof obj.spec_tree_sha256 === 'string' ? obj.spec_tree_sha256.trim() : '';

  if (
    !theoremId ||
    !SAFE_LEMMA_ID_RE.test(theoremId) ||
    !verdict ||
    !receiptId ||
    !SAFE_HEX64_RE.test(rawReceiptSha) ||
    !SAFE_HEX64_RE.test(rawSpecSha)
  ) {
    return null;
  }

  const discharged: string[] = [];
  if (Array.isArray(obj.discharged_lemmas)) {
    for (const item of obj.discharged_lemmas) {
      const clean = sanitizeAsciiString(item, 96);
      if (clean && SAFE_LEMMA_ID_RE.test(clean)) {
        discharged.push(clean);
      }
    }
  }

  const capabilities: string[] = [];
  if (Array.isArray(obj.capabilities)) {
    for (const cap of obj.capabilities) {
      const clean = sanitizeAsciiString(cap, 48);
      if (clean) {
        capabilities.push(clean);
      }
    }
  }

  const failedLemmaRaw = sanitizeAsciiString(obj.failed_lemma, 96);
  const failedLemma =
    failedLemmaRaw && SAFE_LEMMA_ID_RE.test(failedLemmaRaw) ? failedLemmaRaw : null;

  const rawFp =
    typeof obj.credential_fingerprint_12 === 'string'
      ? obj.credential_fingerprint_12.trim()
      : '';
  const credentialFingerprint = SAFE_HEX12_RE.test(rawFp) ? rawFp.toLowerCase() : null;

  const rawHmac =
    typeof obj.receipt_hmac_sha256 === 'string' ? obj.receipt_hmac_sha256.trim() : '';
  const receiptHmac = SAFE_HEX64_RE.test(rawHmac) ? rawHmac.toLowerCase() : null;

  const durationUs =
    typeof obj.duration_us === 'number' && Number.isFinite(obj.duration_us) && obj.duration_us >= 0
      ? Math.round(obj.duration_us)
      : 0;
  const delegationDepth =
    typeof obj.delegation_depth === 'number' &&
    Number.isFinite(obj.delegation_depth) &&
    obj.delegation_depth >= 0
      ? Math.round(obj.delegation_depth)
      : 0;
  const capabilityMask =
    typeof obj.capability_mask === 'number' &&
    Number.isFinite(obj.capability_mask) &&
    obj.capability_mask >= 0
      ? Math.round(obj.capability_mask)
      : 0;

  return {
    schema_version: sanitizeAsciiString(obj.schema_version, 48) ?? 'kb-lemma-receipt/v1',
    receipt_id: receiptId,
    receipt_sha256: rawReceiptSha.toLowerCase(),
    request_id: sanitizeAsciiString(obj.request_id, 128),
    theorem_id: theoremId,
    discharged_lemmas: discharged,
    failed_lemma: failedLemma,
    spec_tree_sha256: rawSpecSha.toLowerCase(),
    principal_id: sanitizeAsciiString(obj.principal_id, 64),
    agent_principal_id: sanitizeAsciiString(obj.agent_principal_id, 64),
    workspace_id: sanitizeAsciiString(obj.workspace_id, 64),
    object_id: sanitizeAsciiString(obj.object_id, 64),
    capability_mask: capabilityMask,
    capabilities,
    fencing_token:
      typeof obj.fencing_token === 'number' && Number.isFinite(obj.fencing_token)
        ? Math.round(obj.fencing_token)
        : null,
    delegation_depth: delegationDepth,
    credential_fingerprint_12: credentialFingerprint,
    verdict,
    duration_us: durationUs,
    receipt_hmac_sha256: receiptHmac,
    receipt_key_id: sanitizeAsciiString(obj.receipt_key_id, 64),
    complete_sharing_verified:
      typeof obj.complete_sharing_verified === 'boolean' ? obj.complete_sharing_verified : null,
    public_share_active:
      typeof obj.public_share_active === 'boolean' ? obj.public_share_active : null,
  };
}

/**
 * Formats microsecond proof receipt duration cleanly across pre-verified catalog
 * digests (duration_us === 0) and live ROBDD / gate executions.
 */
export function formatLemmaDuration(durationUs: number): {
  shortLabel: string;
  detailLabel: string;
} {
  if (durationUs <= 0) {
    return {
      shortLabel: '<1 ms',
      detailLabel: 'Pre-verified catalog digest (<1 ms)',
    };
  }
  if (durationUs < 1000) {
    return {
      shortLabel: '<1 ms',
      detailLabel: `<1 ms (${String(durationUs)} us)`,
    };
  }
  const ms = (durationUs / 1000).toFixed(1);
  return {
    shortLabel: `${ms} ms`,
    detailLabel: `${ms} ms (${String(durationUs)} us)`,
  };
}

/**
 * Maps a lemma or RLS verdict to canonical Admin Diagnostics semantic badge modifiers.
 */
export function getLemmaVerdictBadgeClass(verdict: string): string {
  switch (verdict) {
    case 'PROVEN':
      return 'admin-diag-badge--ok';
    case 'STALE_DEPENDENCY':
    case 'UNVERIFIED':
    case 'POSSIBLE':
    case 'UNKNOWN':
      return 'admin-diag-badge--warn';
    case 'COUNTEREXAMPLE':
    case 'VACUOUS_ASSUMPTIONS':
    case 'COMPLEXITY_BUDGET_EXCEEDED':
    case 'LEAK':
    default:
      return 'admin-diag-badge--danger';
  }
}
