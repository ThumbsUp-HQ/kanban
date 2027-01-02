// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

export interface PendingGateInfo {
  execution_id: string;
  hook_name: string;
  agent_slug: string;
  harness_kind?: string | undefined;
  harness_label: string;
  started_at: string;
  deadline_at?: string | undefined;
  repo_mount_ro?: boolean | undefined;
  from_state?: string | undefined;
  to_state?: string | undefined;
  from_state_id?: string | undefined;
  to_state_id?: string | undefined;
  invoking_user_id?: string | undefined;
}

export interface LatestGateVerdict {
  decision: 'approve' | 'reject';
  hook_name: string;
  execution_id?: string | undefined;
  agent_slug?: string | undefined;
  completed_at?: string | undefined;
  latency_ms?: number | undefined;
  verdict_sha256?: string | undefined;
  reason_preview?: string | undefined;
  audit_comment_id?: string | undefined;
}

export interface GateTransition202Response {
  status: 'pending_agent_gate';
  execution_id: string;
  active_agent: string;
  hook_name: string;
  harness_kind: string;
  harness_label?: string | undefined;
  started_at?: string | undefined;
  repo_mount_ro?: boolean | undefined;
}

export type WorkflowGateEventType =
  | 'workflow.gate.pending'
  | 'workflow.gate.approved'
  | 'workflow.gate.rejected'
  | 'workflow.gate.timed_out'
  | 'workflow.gate.cancelled';

export interface WorkflowGateEventPayload {
  issue_id?: string | undefined;
  issue_key: string;
  execution_id: string;
  hook_name: string;
  agent_slug?: string | undefined;
  harness_kind?: string | undefined;
  harness_label?: string | undefined;
  from_state?: string | undefined;
  from_state_id?: string | undefined;
  to_state?: string | undefined;
  to_state_id?: string | undefined;
  started_at?: string | undefined;
  deadline_at?: string | undefined;
  repo_mount_ro?: boolean | undefined;
  completed_at?: string | undefined;
  latency_ms?: number | undefined;
  verdict_sha256?: string | undefined;
  reason_preview?: string | undefined;
  audit_comment_id?: string | undefined;
  reason?: string | undefined;
  invoking_user_id?: string | undefined;
  rework_rejection_streak?: number | null | undefined;
  rework_tripped_at?: string | null | undefined;
  rework_max_attempts?: number | null | undefined;
  rework_remaining_attempts?: number | null | undefined;
}

export interface GateActivityItem {
  id: string;
  category: 'AGENT_GATE';
  event_type:
    | 'GATE_APPROVED'
    | 'GATE_REJECTED'
    | 'GATE_VETOED'
    | 'GATE_ABORTED_STALE'
    | 'GATE_FAIL_OPEN_WARN'
    | 'GATE_PENDING'
    | 'GATE_TIMED_OUT'
    | 'GATE_CANCELLED'
    | 'SYNC_HOOK_APPROVED'
    | 'SYNC_HOOK_REJECTED'
    | 'HOOK_FAIL_OPEN_WARN';
  actor: {
    type?: string | undefined;
    slug?: string | undefined;
    display_name?: string | undefined;
    handle?: string | undefined;
    redacted?: boolean | undefined;
    label?: string | undefined;
  };
  created_at: string;
  row_hash?: string | undefined;
  payload: {
    hook_name?: string | undefined;
    hook_kind?: string | undefined;
    harness?: string | undefined;
    harness_label?: string | undefined;
    execution_latency_ms?: number | undefined;
    latency_ms?: number | undefined;
    verdict_sha256?: string | undefined;
    reason?: string | undefined;
    reason_preview?: string | undefined;
    audit_comment_id?: string | undefined;
    repo_mount_ro?: boolean | undefined;
    from_state?: string | undefined;
    to_state?: string | undefined;
    warning_code?: string | undefined;
    error?: string | undefined;
    execution_id?: string | undefined;
    transition_execution_id?: string | undefined;
    tool_call_count?: number | undefined;
    has_transcript?: boolean | undefined;
    transcript_url?: string | undefined;
  };
}

export interface GateTranscriptToolCall {
  call_id: string;
  turn_index: number;
  tool_name: string;
  args_redacted: Record<string, unknown>;
  output_preview: string;
  output_bytes: number;
  duration_ms: number;
  status: string;
  delivered_bytes?: number | undefined;
  raw_output_bytes?: number | undefined;
  delivered_sha256?: string | undefined;
  raw_sha256?: string | undefined;
  truncated?: boolean | undefined;
  truncation_reason?: string | undefined;
  framing_verified?: boolean | undefined;
  image_sha256?: string | undefined;
  image_dims?: string | undefined;
  image_mime?: string | undefined;
  image_delivery_status?: string | undefined;
  compressed_in_later_turn?: boolean | undefined;
}

export interface GateTranscriptMessage {
  turn_index: number;
  role: string;
  content: string;
  recorded_at?: string | undefined;
  metadata?: Record<string, unknown> | undefined;
}

export interface GateContextBudgetMetadata {
  effective_num_ctx?: number | undefined;
  effective_ctx_tokens?: number | undefined;
  effective_max_output_tokens?: number | undefined;
  prompt_budget_tokens?: number | undefined;
  watermark_tokens?: number | undefined;
  watermark_ratio?: number | undefined;
  [key: string]: unknown;
}

export interface GateCompressionEvent {
  turn_index?: number | undefined;
  compressed_messages?: number | undefined;
  evicted_images?: number | undefined;
  bytes_before?: number | undefined;
  bytes_after?: number | undefined;
  [key: string]: unknown;
}

export interface GateVerdictSnapshot {
  decision?: string | undefined;
  grade?: string | undefined;
  reason_markdown?: string | undefined;
  cited_files?: string[] | undefined;
  [key: string]: unknown;
}

import type { LemmaProofReceipt } from '../security-lemmas/types';

export interface GateHarnessBudgetMetadata {
  llm_turn_count?: number | undefined;
  llm_turns?: number | undefined;
  context_budget?: GateContextBudgetMetadata | undefined;
  compression_events?: GateCompressionEvent[] | undefined;
  compression_passes?: number | undefined;
  pre_final_verdict?: GateVerdictSnapshot | undefined;
  final_verdict?: GateVerdictSnapshot | undefined;
  legacy_turn_cap_stripped?: boolean | undefined;
  proof_receipt?: LemmaProofReceipt | null | undefined;
  [key: string]: unknown;
}

export interface GateTranscriptData {
  execution_id: string;
  issue_id: string;
  issue_key?: string | null | undefined;
  project_id: string;
  hook_id?: string | null | undefined;
  hook_name: string;
  hook_kind: string;
  harness_kind: string;
  harness_label: string;
  provider_kind?: string | null | undefined;
  model_id?: string | null | undefined;
  outcome_status: string;
  is_partial: boolean;
  error_code?: string | null | undefined;
  prompt_tokens?: number | null | undefined;
  completion_tokens?: number | null | undefined;
  turn_count: number;
  tool_call_count: number;
  duration_ms?: number | null | undefined;
  harness_metadata: GateHarnessBudgetMetadata;
  messages: GateTranscriptMessage[];
  tool_calls: GateTranscriptToolCall[];
  transcript_sha256?: string | null | undefined;
  started_at: string;
  completed_at?: string | null | undefined;
  created_at: string;
  invoking_actor?: {
    display_name?: string | undefined;
    handle?: string | undefined;
    label?: string | undefined;
    redacted?: boolean | undefined;
  } | null | undefined;
}

export interface MePrincipalLike {
  principal_type?: string | null | undefined;
  type?: string | null | undefined;
  is_agent?: boolean | null | undefined;
}

/**
 * Fail-closed check verifying the cached `/api/v1/auth/me` principal is hydrated
 * and represents a human user (not an agent or unhydrated session).
 */
export function isHydratedHumanPrincipal(me: MePrincipalLike | null | undefined): boolean {
  if (me == null) {
    return false;
  }
  return (
    me.principal_type?.toUpperCase() !== 'AGENT' &&
    me.type?.toUpperCase() !== 'AGENT' &&
    me.is_agent !== true
  );
}

/**
 * Fail-closed RBAC check matching backend `require_capability(
 *   session, caller, issue.id, Capability.ADMIN | Capability.EDIT | Capability.TRANSITION
 * )` where Python IntFlag `|` is a required bitmask (`(caps & 76) === 76`).
 * Every one of ADMIN, EDIT, and TRANSITION must be present.
 */
export function canResetReworkBreaker(capabilities: readonly string[] | null | undefined): boolean {
  return (
    Array.isArray(capabilities) &&
    capabilities.includes('ADMIN') &&
    capabilities.includes('EDIT') &&
    capabilities.includes('TRANSITION')
  );
}
