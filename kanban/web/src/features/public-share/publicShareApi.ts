// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

/**
 * Multi-Link Public Project Share API Client & Catalog (KAN-605 / KAN-604).
 *
 * - Authenticated governance routes use `apiFetch` so CSRF tokens and `WebSudoModalHost`
 *   AAL2 step-up replay work transparently.
 * - Unauthenticated `/api/v1/public/shares/{token}/*` routes use `fetch` with
 *   `credentials: 'omit'` so anonymous share viewers never read or transmit cookies
 *   and never touch `/api/v1/auth/session`, `/api/v1/auth/me`, `/api/v1/workspaces`, or `/ws`.
 */

import { apiFetch } from '../../api/client';
import type { ProjectEffectiveFeatures, ProjectFeatureKey } from '../feature-toggles/featureToggles';
import type { EntityIconType } from '../../components/entity/EntityAvatar';
import type { components } from '../../api/schema.gen';

export type PublicShareViewKey =
  | 'list'
  | 'board'
  | 'table'
  | 'calendar'
  | 'timeline'
  | 'cycles'
  | 'modules'
  | 'project_docs'
  | 'project_stickies'
  | 'analytics'
  | 'saved_views';

export interface PublicShareViewOption {
  readonly key: PublicShareViewKey;
  readonly label: string;
  readonly shortLabel: string;
  readonly featureKey: ProjectFeatureKey | null;
  readonly group: 'layouts' | 'planning';
  readonly description: string;
  readonly issueBearing: boolean;
}

export const PUBLIC_SHARE_VIEW_CATALOG: readonly PublicShareViewOption[] = [
  {
    key: 'list',
    label: 'Issues List',
    shortLabel: 'Issues',
    featureKey: null,
    group: 'layouts',
    description: 'Breathable read-only work item list with client-side search and state filter.',
    issueBearing: true,
  },
  {
    key: 'board',
    label: 'Board',
    shortLabel: 'Board',
    featureKey: 'board',
    group: 'layouts',
    description: 'Read-only Kanban columns organized by workflow state.',
    issueBearing: true,
  },
  {
    key: 'table',
    label: 'Table',
    shortLabel: 'Table',
    featureKey: 'table',
    group: 'layouts',
    description: 'Structured tabular view of shared work items.',
    issueBearing: true,
  },
  {
    key: 'calendar',
    label: 'Calendar',
    shortLabel: 'Calendar',
    featureKey: 'calendar',
    group: 'layouts',
    description: 'Monthly schedule calendar plotted by start and due dates.',
    issueBearing: true,
  },
  {
    key: 'timeline',
    label: 'Timeline',
    shortLabel: 'Timeline',
    featureKey: 'timeline',
    group: 'layouts',
    description: 'Date-range roadmap schedule for planned work items.',
    issueBearing: true,
  },
  {
    key: 'cycles',
    label: 'Cycles',
    shortLabel: 'Cycles',
    featureKey: 'cycles',
    group: 'planning',
    description: 'Read-only sprint iterations with completion counts.',
    issueBearing: true,
  },
  {
    key: 'modules',
    label: 'Modules',
    shortLabel: 'Modules',
    featureKey: 'modules',
    group: 'planning',
    description: 'Feature milestones and component groupings.',
    issueBearing: true,
  },
  {
    key: 'project_docs',
    label: 'Project Docs',
    shortLabel: 'Docs',
    featureKey: 'project_docs',
    group: 'planning',
    description: 'Read-only project Markdown documentation hierarchy.',
    issueBearing: false,
  },
  {
    key: 'project_stickies',
    label: 'Project Stickies',
    shortLabel: 'Stickies',
    featureKey: 'project_stickies',
    group: 'planning',
    description: 'Read-only project sticky notes wall.',
    issueBearing: false,
  },
  {
    key: 'analytics',
    label: 'Flow Analytics',
    shortLabel: 'Analytics',
    featureKey: 'analytics',
    group: 'planning',
    description: 'Cumulative flow, cycle time percentiles, aging WIP, and Monte Carlo forecast.',
    issueBearing: false,
  },
  {
    key: 'saved_views',
    label: 'Saved Views',
    shortLabel: 'Views',
    featureKey: 'saved_views',
    group: 'planning',
    description: 'Non-private saved filter and layout presets.',
    issueBearing: true,
  },
] as const;

export const PUBLIC_SHARE_VIEW_MAP: Readonly<Record<PublicShareViewKey, PublicShareViewOption>> =
  Object.freeze(
    Object.fromEntries(PUBLIC_SHARE_VIEW_CATALOG.map((item) => [item.key, item])) as Record<
      PublicShareViewKey,
      PublicShareViewOption
    >,
  );

const VIEW_PATH_ALIASES: Readonly<Record<string, PublicShareViewKey>> = Object.freeze({
  list: 'list',
  issues: 'list',
  board: 'board',
  table: 'table',
  calendar: 'calendar',
  timeline: 'timeline',
  cycles: 'cycles',
  modules: 'modules',
  project_docs: 'project_docs',
  docs: 'project_docs',
  project_stickies: 'project_stickies',
  stickies: 'project_stickies',
  analytics: 'analytics',
  saved_views: 'saved_views',
  views: 'saved_views',
});

export function resolvePublicViewKeyFromSegment(segment?: string | null): PublicShareViewKey | null {
  if (!segment) return null;
  const clean = segment.trim().toLowerCase();
  return VIEW_PATH_ALIASES[clean] ?? null;
}

export function isViewAvailableInProjectFeatures(
  viewKey: PublicShareViewKey,
  effectiveFeatures?: Partial<ProjectEffectiveFeatures> | null,
): boolean {
  const meta = PUBLIC_SHARE_VIEW_MAP[viewKey];
  if (!meta.featureKey) {
    return true;
  }
  if (!effectiveFeatures) {
    return true;
  }
  return effectiveFeatures[meta.featureKey] !== false;
}

export function getPublicViewLabel(viewKey: PublicShareViewKey): string {
  return PUBLIC_SHARE_VIEW_MAP[viewKey].label;
}

export function getPublicViewShortLabel(viewKey: PublicShareViewKey): string {
  return PUBLIC_SHARE_VIEW_MAP[viewKey].shortLabel;
}

export interface PublicShareMetadataPolicy {
  show_descriptions: boolean;
  show_fields: boolean;
  show_assignees: boolean;
  show_comments: boolean;
  show_reactions: boolean;
  show_history: boolean;
  show_attachments: boolean;
}

export const DEFAULT_PUBLIC_SHARE_METADATA_POLICY: Readonly<PublicShareMetadataPolicy> =
  Object.freeze({
    show_descriptions: true,
    show_fields: true,
    show_assignees: false,
    show_comments: false,
    show_reactions: false,
    show_history: false,
    show_attachments: false,
  });

export interface PublicShareCreateRequest {
  name: string;
  description?: string | null;
  shared_views: PublicShareViewKey[];
  default_view: PublicShareViewKey;
  metadata_policy: PublicShareMetadataPolicy;
  acknowledged_public_exposure: true;
}

export interface PublicShareUpdateRequest {
  name?: string;
  description?: string | null;
  shared_views?: PublicShareViewKey[];
  default_view?: PublicShareViewKey;
  metadata_policy?: Partial<PublicShareMetadataPolicy>;
}

export interface PublicShareAdminItem {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  shared_views: PublicShareViewKey[];
  default_view: PublicShareViewKey;
  metadata_policy: PublicShareMetadataPolicy;
  share_url: string | null;
  share_path: string | null;
  is_revoked: boolean;
  created_by_id: string;
  acknowledged_at: string;
  acknowledged_by_id: string;
  created_at: string;
  updated_at: string;
  revoked_at: string | null;
  revoked_by_id: string | null;
}

export interface PublicShareAdminListResponse {
  items: PublicShareAdminItem[];
  active_count: number;
  max_active_shares: number;
}

export interface PublicShareRevokeAllResponse {
  revoked_count: number;
}

// ---------------------------------------------------------------------------
// Unauthenticated Public Share Wire DTOs (KAN-604 strict allowlist)
// ---------------------------------------------------------------------------

export interface PublicShareWorkflowState {
  id: string;
  name: string;
  state_group: string;
  emoji: string | null;
  color_hex: string;
  sort_order: number;
  is_default: boolean;
}

export interface PublicSharePriority {
  id: string;
  slug: string;
  label: string;
  emoji: string | null;
  color_hex: string;
  sort_order: number;
  is_default: boolean;
}

export interface PublicShareLabel {
  id: string;
  name: string;
  color_hex: string;
  exclusive_group: string | null;
}

export interface PublicShareProjectMeta {
  identifier: string;
  name: string;
  description_markdown: string | null;
  icon_type: EntityIconType;
  icon_emoji: string | null;
  icon_url: string | null;
  workflow_states: PublicShareWorkflowState[];
  priorities: PublicSharePriority[];
  labels: PublicShareLabel[];
}

export interface PublicShareManifestResponse {
  project: PublicShareProjectMeta;
  share_name: string;
  default_view: PublicShareViewKey;
  shared_views: PublicShareViewKey[];
  metadata_policy: PublicShareMetadataPolicy;
}

export interface PublicShareAssignee {
  display_name: string;
  kind: 'member' | 'external';
}

export interface PublicShareCustomFieldValue {
  slug: string;
  name: string;
  output_format: string;
  value: unknown;
}

export interface PublicShareIssueSummary {
  key: string;
  sequence_id: number;
  summary: string;
  description_markdown: string | null;
  state: PublicShareWorkflowState;
  priority: PublicSharePriority;
  labels: PublicShareLabel[];
  assignees: PublicShareAssignee[];
  cycle_id: string | null;
  cycle_name: string | null;
  module_ids: string[];
  module_names: string[];
  parent_issue_key: string | null;
  start_date: string | null;
  due_date: string | null;
  board_rank: string;
  custom_fields: PublicShareCustomFieldValue[];
  created_at: string;
  updated_at: string;
}

export type PublicShareSortKey = 'board_rank' | 'updated_desc' | 'sequence_desc' | 'priority';

export interface PublicShareIssueListResponse {
  items: PublicShareIssueSummary[];
  total: number;
  total_project?: number;
  state_counts?: Record<string, number>;
  filtered_state_counts?: Record<string, number>;
  has_more?: boolean;
  next_offset?: number | null;
}

export interface FetchPublicShareIssuesParams {
  stateId?: string | undefined;
  stateIds?: readonly string[] | undefined;
  stateGroups?: string | undefined;
  q?: string | undefined;
  sort?: PublicShareSortKey | undefined;
  perLaneLimit?: number | undefined;
  cycleId?: string | undefined;
  moduleId?: string | undefined;
  limit?: number | undefined;
  offset?: number | undefined;
}

export interface PublicShareReactionCount {
  emoji: string;
  count: number;
}

export interface PublicShareComment {
  id: string;
  parent_comment_id: string | null;
  author_display_name: string;
  body_markdown: string;
  reactions: PublicShareReactionCount[];
  created_at: string;
  edited_at: string | null;
}

export interface PublicShareCommentListResponse {
  items: PublicShareComment[];
}

export interface PublicShareHistoryItem {
  id: string;
  event_type: string;
  actor_display_name: string;
  summary_fields: Record<string, unknown>;
  recorded_at: string;
}

export interface PublicShareHistoryListResponse {
  items: PublicShareHistoryItem[];
}

export interface PublicShareCycle {
  id: string;
  name: string;
  status: string;
  start_date: string | null;
  end_date: string | null;
  issue_count: number;
  completed_count: number;
}

export interface PublicShareCycleListResponse {
  items: PublicShareCycle[];
}

export interface PublicShareModule {
  id: string;
  name: string;
  status: string;
  description_markdown: string | null;
  lead_display_name: string | null;
  start_date: string | null;
  target_date: string | null;
  issue_count: number;
  completed_count: number;
}

export interface PublicShareModuleListResponse {
  items: PublicShareModule[];
}

export interface PublicSharePage {
  id: string;
  parent_page_id: string | null;
  title: string;
  body_markdown: string;
  sort_rank: string;
  updated_at: string;
}

export interface PublicShareDoc {
  id: string;
  title: string;
  body_markdown: string;
  pages: PublicSharePage[];
  updated_at: string;
}

export interface PublicShareDocListResponse {
  items: PublicShareDoc[];
}

export interface PublicShareSticky {
  id: string;
  title: string;
  body_markdown: string;
  color_token: string;
  sort_rank: string;
  updated_at: string;
}

export interface PublicShareStickyListResponse {
  items: PublicShareSticky[];
}

export interface PublicShareSavedView {
  id: string;
  name: string;
  summary_markdown: string | null;
  layout: string;
  group_by: string | null;
  sub_group_by: string | null;
  filters: Record<string, unknown>;
  display_props: Record<string, unknown>;
  sort_rank: string;
}

export interface PublicShareSavedViewListResponse {
  items: PublicShareSavedView[];
}

export interface PublicShareAnalyticsResponse {
  project_key: string;
  window_days: number;
  cfd: components['schemas']['CfdSeries'];
  cycle_lead_time: {
    points: {
      issue_key: string;
      title: string;
      completed_at: string;
      cycle_time_days: number;
      lead_time_days: number;
    }[];
    cycle_time_percentiles: components['schemas']['PercentileValues'];
    lead_time_percentiles: components['schemas']['PercentileValues'];
    total_completed_in_window: number;
  };
  aging_wip: {
    active_issues: {
      issue_key: string;
      title: string;
      state_name: string;
      state_color_hex: string;
      age_in_current_state_hours: number;
      total_wip_hours: number;
      state_entered_at: string;
      first_started_at: string;
    }[];
    column_thresholds: Record<string, components['schemas']['ColumnAgingThresholds']>;
    total_active_wip: number;
  };
  monte_carlo: components['schemas']['MonteCarloForecast'];
}

export const PUBLIC_SHARES_CHANGED_EVENT = 'kb:public-shares-changed';

export function emitPublicSharesChanged(projectKey: string, activeCount: number): void {
  /* v8 ignore next */
  if (typeof window === 'undefined') return;
  window.dispatchEvent(
    new CustomEvent(PUBLIC_SHARES_CHANGED_EVENT, {
      detail: { projectKey, activeCount },
    }),
  );
}

/**
 * Resolves a canonical `attachment://att_<uuid>` or bare `<uuid>` to the public share
 * attachment proxy URL when `show_attachments` is enabled.
 */
export function buildPublicShareAttachmentUrl(token: string, rawAttachmentId: string): string {
  const cleanId = rawAttachmentId
    .replace(/^attachment:\/\//i, '')
    .replace(/^att_/, '')
    .trim();
  return `/api/v1/public/shares/${encodeURIComponent(token)}/attachments/${encodeURIComponent(cleanId)}`;
}

// ---------------------------------------------------------------------------
// Authenticated Admin Governance Client Functions
// ---------------------------------------------------------------------------

export async function listProjectPublicShares(
  projectKey: string,
  includeRevoked = true,
): Promise<PublicShareAdminListResponse> {
  const qs = includeRevoked ? '?include_revoked=true' : '?include_revoked=false';
  return (await apiFetch(
    'GET',
    `/api/v1/projects/${encodeURIComponent(projectKey)}/public-shares${qs}` as never,
  )) as PublicShareAdminListResponse;
}

export async function createProjectPublicShare(
  projectKey: string,
  payload: PublicShareCreateRequest,
): Promise<PublicShareAdminItem> {
  return (await apiFetch(
    'POST',
    `/api/v1/projects/${encodeURIComponent(projectKey)}/public-shares` as never,
    { body: payload },
  )) as PublicShareAdminItem;
}

export async function updateProjectPublicShare(
  projectKey: string,
  shareId: string,
  payload: PublicShareUpdateRequest,
): Promise<PublicShareAdminItem> {
  return (await apiFetch(
    'PATCH',
    `/api/v1/projects/${encodeURIComponent(projectKey)}/public-shares/${encodeURIComponent(shareId)}` as never,
    { body: payload },
  )) as PublicShareAdminItem;
}

export async function rotateProjectPublicShare(
  projectKey: string,
  shareId: string,
): Promise<PublicShareAdminItem> {
  return (await apiFetch(
    'POST',
    `/api/v1/projects/${encodeURIComponent(projectKey)}/public-shares/${encodeURIComponent(shareId)}/rotate` as never,
  )) as PublicShareAdminItem;
}

export async function revokeProjectPublicShare(
  projectKey: string,
  shareId: string,
): Promise<PublicShareAdminItem> {
  return (await apiFetch(
    'POST',
    `/api/v1/projects/${encodeURIComponent(projectKey)}/public-shares/${encodeURIComponent(shareId)}/revoke` as never,
  )) as PublicShareAdminItem;
}

export async function revokeAllProjectPublicShares(
  projectKey: string,
): Promise<PublicShareRevokeAllResponse> {
  return (await apiFetch(
    'POST',
    `/api/v1/projects/${encodeURIComponent(projectKey)}/public-shares/revoke-all` as never,
  )) as PublicShareRevokeAllResponse;
}

// ---------------------------------------------------------------------------
// Unauthenticated Public Share Fetch Helpers (Zero Cookies / Zero Auth Calls)
// ---------------------------------------------------------------------------

export class PublicShareHttpError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = 'PublicShareHttpError';
    this.status = status;
    Object.setPrototypeOf(this, new.target.prototype);
  }
}

async function fetchPublicJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(url, {
    method: 'GET',
    headers: { Accept: 'application/json' },
    credentials: 'omit',
    signal: signal ?? null,
  });
  if (!res.ok) {
    throw new PublicShareHttpError(res.status, `Public share request failed (${String(res.status)})`);
  }
  return (await res.json()) as T;
}

export function fetchPublicShareManifest(
  token: string,
  signal?: AbortSignal,
): Promise<PublicShareManifestResponse> {
  return fetchPublicJson<PublicShareManifestResponse>(
    `/api/v1/public/shares/${encodeURIComponent(token)}`,
    signal,
  );
}

export function fetchPublicShareIssues(
  token: string,
  params?: FetchPublicShareIssuesParams,
  signal?: AbortSignal,
): Promise<PublicShareIssueListResponse> {
  const search = new URLSearchParams();
  if (params?.stateId) search.set('state_id', params.stateId);
  if (params?.stateIds && params.stateIds.length > 0) {
    search.set('state_ids', params.stateIds.join(','));
  }
  if (params?.stateGroups) search.set('state_groups', params.stateGroups);
  if (params?.q && params.q.trim().length > 0) search.set('q', params.q.trim());
  if (params?.sort) search.set('sort', params.sort);
  if (params?.perLaneLimit !== undefined) search.set('per_lane_limit', String(params.perLaneLimit));
  if (params?.cycleId) search.set('cycle_id', params.cycleId);
  if (params?.moduleId) search.set('module_id', params.moduleId);
  if (params?.limit !== undefined) search.set('limit', String(params.limit));
  if (params?.offset !== undefined) search.set('offset', String(params.offset));
  const qs = search.toString();
  const base = `/api/v1/public/shares/${encodeURIComponent(token)}/issues`;
  return fetchPublicJson<PublicShareIssueListResponse>(qs ? `${base}?${qs}` : base, signal);
}

export function fetchPublicShareIssue(
  token: string,
  issueKey: string,
  signal?: AbortSignal,
): Promise<PublicShareIssueSummary> {
  return fetchPublicJson<PublicShareIssueSummary>(
    `/api/v1/public/shares/${encodeURIComponent(token)}/issues/${encodeURIComponent(issueKey)}`,
    signal,
  );
}

export function fetchPublicShareComments(
  token: string,
  issueKey: string,
  signal?: AbortSignal,
): Promise<PublicShareCommentListResponse> {
  return fetchPublicJson<PublicShareCommentListResponse>(
    `/api/v1/public/shares/${encodeURIComponent(token)}/issues/${encodeURIComponent(issueKey)}/comments`,
    signal,
  );
}

export function fetchPublicShareHistory(
  token: string,
  issueKey: string,
  signal?: AbortSignal,
): Promise<PublicShareHistoryListResponse> {
  return fetchPublicJson<PublicShareHistoryListResponse>(
    `/api/v1/public/shares/${encodeURIComponent(token)}/issues/${encodeURIComponent(issueKey)}/history`,
    signal,
  );
}

export function fetchPublicShareCycles(
  token: string,
  signal?: AbortSignal,
): Promise<PublicShareCycleListResponse> {
  return fetchPublicJson<PublicShareCycleListResponse>(
    `/api/v1/public/shares/${encodeURIComponent(token)}/cycles`,
    signal,
  );
}

export function fetchPublicShareModules(
  token: string,
  signal?: AbortSignal,
): Promise<PublicShareModuleListResponse> {
  return fetchPublicJson<PublicShareModuleListResponse>(
    `/api/v1/public/shares/${encodeURIComponent(token)}/modules`,
    signal,
  );
}

export function fetchPublicShareDocs(
  token: string,
  signal?: AbortSignal,
): Promise<PublicShareDocListResponse> {
  return fetchPublicJson<PublicShareDocListResponse>(
    `/api/v1/public/shares/${encodeURIComponent(token)}/docs`,
    signal,
  );
}

export function fetchPublicShareStickies(
  token: string,
  signal?: AbortSignal,
): Promise<PublicShareStickyListResponse> {
  return fetchPublicJson<PublicShareStickyListResponse>(
    `/api/v1/public/shares/${encodeURIComponent(token)}/stickies`,
    signal,
  );
}

export function fetchPublicShareViews(
  token: string,
  signal?: AbortSignal,
): Promise<PublicShareSavedViewListResponse> {
  return fetchPublicJson<PublicShareSavedViewListResponse>(
    `/api/v1/public/shares/${encodeURIComponent(token)}/views`,
    signal,
  );
}

export function fetchPublicShareAnalytics(
  token: string,
  signal?: AbortSignal,
): Promise<PublicShareAnalyticsResponse> {
  return fetchPublicJson<PublicShareAnalyticsResponse>(
    `/api/v1/public/shares/${encodeURIComponent(token)}/analytics`,
    signal,
  );
}
