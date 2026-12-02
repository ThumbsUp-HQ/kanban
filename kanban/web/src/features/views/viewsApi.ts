/**
 * Typed views API interfaces and fetch helpers (KB-P3-38, KB-P3-11, S6.4).
 */

export interface StateSummary {
  id: string;
  name: string;
  group: string;
  emoji?: string | null;
  sort_order?: number;
  color_hex?: string | null;
  is_default?: boolean;
}

export interface PrioritySummary {
  slug: string;
  label: string;
  emoji?: string | null;
  sort_order?: number;
}

export interface LabelSummary {
  id: string;
  name: string;
  color_hex: string;
}

export interface PrincipalSummary {
  id: string;
  handle: string;
  display_name: string;
  type: string;
  avatar_url?: string | null | undefined;
}

export interface PrincipalAssignee {
  id: string;
  kind: 'principal';
  principal: PrincipalSummary;
}

export interface FreeTextAssignee {
  id: string;
  kind: 'free_text';
  free_text: string;
  notify: boolean;
  hint: string;
}

export type AssigneeItem = PrincipalAssignee | FreeTextAssignee;

export interface NormalParentSummary {
  key: string;
  summary: string;
}

export interface RestrictedParentSummary {
  restricted: true;
  label: string;
}

export interface CycleSummary {
  id: string;
  name: string;
}

export interface ModuleSummary {
  id: string;
  name: string;
}

export interface IssueItem {
  id: string;
  key: string;
  summary: string;
  description_markdown?: string;
  description_sha256?: string;
  state: StateSummary;
  priority: PrioritySummary;
  start_date?: string | null;
  due_date?: string | null;
  cycle_id?: string | null;
  cycle?: CycleSummary | null;
  parent?: NormalParentSummary | RestrictedParentSummary | null;
  labels?: LabelSummary[];
  module_ids?: string[] | null;
  modules?: ModuleSummary[];
  assignees?: AssigneeItem[];
  board_rank?: string;
  created_at?: string;
  updated_at?: string;
  created_by_id?: string;
  created_by_handle?: string;
  has_explicit_acl?: boolean;
  gate_status?: 'pending' | 'vetoed' | 'approved' | null;
  capabilities?: string[];
  editable_fields?: string[];
  issue_permissions?: string[];
  custom_fields?: Record<string, unknown> | null;
  archived_at?: string | null;
  outbound_blocks?: {
    target_key?: string;
    link_state?: string;
    restricted?: boolean;
  }[];
  links?: {
    id?: string | undefined;
    source_key?: string | undefined;
    target_key?: string | null | undefined;
    link_type?: string | undefined;
    link_state?: string | undefined;
    restricted?: boolean | undefined;
    label?: string | undefined;
  }[];
}

export interface ProjectMetadata {
  id?: string;
  key: string;
  name: string;
  modules_enabled: boolean;
}

export type ViewLayout = 'board' | 'list' | 'table' | 'calendar' | 'timeline';
export type GroupAxis = 'none' | 'state' | 'priority' | 'assignee' | 'cycle' | 'module' | 'label';
export type SortDirection = 'asc' | 'desc' | 'none';

export interface SavedViewFilters {
  state_ids?: string[];
  state_groups?: string[];
  search_query?: string | null;
}

export interface SavedView {
  id: string;
  project_id?: string | null;
  name: string;
  description_markdown?: string;
  layout: ViewLayout;
  group_by: GroupAxis;
  sub_group_by: GroupAxis;
  filters?: SavedViewFilters;
  display_json?: {
    table_columns?: string[];
  };
}

export interface SavedViewsEnvelope {
  items?: SavedView[];
  views?: SavedView[];
}

export function extractSavedViews(
  data: SavedViewsEnvelope | SavedView[] | null | undefined,
): SavedView[] {
  if (!data) return [];
  if (Array.isArray(data)) return data;
  return data.items ?? data.views ?? [];
}

export interface IssueQueryParams {
  tab?: string;
  layout?: ViewLayout;
  group_by?: GroupAxis;
  sort_by?: string;
  sort_dir?: SortDirection;
  cursor?: string | null;
  limit?: number;
  lod?: 'summary' | 'standard' | 'full';
  signal?: AbortSignal | undefined;
}

export interface FetchAllProjectIssuesOptions {
  pageSize?: number | undefined;
  maxPages?: number | undefined;
  sort_by?: string | undefined;
  sort_dir?: SortDirection | undefined;
  lod?: 'summary' | 'standard' | 'full' | undefined;
  signal?: AbortSignal | undefined;
}

export interface FetchStagedProjectIssuesOptions extends FetchAllProjectIssuesOptions {
  onPhase1?: ((items: IssueItem[], hasMore: boolean) => void) | undefined;
}

export interface FetchAllProjectIssuesResult {
  items: IssueItem[];
  pagesFetched: number;
  truncated: boolean;
}

export const DEFAULT_ISSUES_PAGE_SIZE = 100;
export const DEFAULT_MAX_ISSUE_PAGES = 100;

const UUID_REGEX = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function isUuidString(value: string | null | undefined): boolean {
  return Boolean(value && UUID_REGEX.test(value));
}

/**
 * Normalize a workflow state name or slug for comparison ("To Do" === "Todo" -> "todo").
 */
export function normalizeStateKey(value: string): string {
  return value.trim().toLowerCase().replace(/[\s_-]+/g, '');
}

export function extractCsrfFromCookieString(cookieStr: string): string | null {
  if (!cookieStr) return null;
  const parts = cookieStr.split(';');
  for (const raw of parts) {
    const trimmed = raw.trim();
    if (trimmed.startsWith('__Host-kb_csrf=')) {
      return decodeURIComponent(trimmed.slice('__Host-kb_csrf='.length));
    }
    if (trimmed.startsWith('kb_csrf=')) {
      return decodeURIComponent(trimmed.slice('kb_csrf='.length));
    }
  }
  return null;
}

/**
 * Read CSRF token from document.cookie or bootstrap via GET /api/v1/auth/session.
 */
export async function ensureCsrfToken(): Promise<string | null> {
  const initialCookie = typeof document !== 'undefined' ? document.cookie : '';
  const fromCookie = extractCsrfFromCookieString(initialCookie);
  if (fromCookie) {
    return fromCookie;
  }
  try {
    const resp = await fetch('/api/v1/auth/session', {
      headers: { Accept: 'application/json' },
      credentials: 'same-origin',
    });
    if (resp.ok) {
      const body = (await resp.json()) as { csrf_token?: string };
      if (body.csrf_token) {
        return body.csrf_token;
      }
    }
  } catch {
    // Ignore bootstrap errors in offline/unit test environments
  }
  const updatedCookie = typeof document !== 'undefined' ? document.cookie : '';
  return extractCsrfFromCookieString(updatedCookie);
}

/**
 * Normalize backend IssueResponse payload into the frontend IssueItem contract.
 */
export function normalizeIssueItem(raw: Partial<IssueItem> & Record<string, unknown>): IssueItem {
  const rawState = raw.state ?? { id: 'state-todo', name: 'Todo', group: 'unstarted' };
  const normalizedStateName =
    normalizeStateKey(rawState.name) === 'todo' ? 'Todo' : rawState.name;

  const rawPriority = raw.priority ?? {
    slug: 'medium',
    label: 'Medium',
    emoji: '🔹',
  };

  const provenance = raw.provenance as
    | { created_by?: { id?: string; handle?: string } }
    | undefined;
  const accessManifest = raw.access_manifest as
    | { explicit_grant_count?: number }
    | undefined;

  const createdByHandle =
    raw.created_by_handle ?? provenance?.created_by?.handle;
  const createdById =
    raw.created_by_id ?? provenance?.created_by?.id;
  const hasExplicitAcl =
    raw.has_explicit_acl ??
    (typeof accessManifest?.explicit_grant_count === 'number'
      ? accessManifest.explicit_grant_count > 0
      : undefined);

  const item: IssueItem = {
    ...raw,
    id: raw.id ?? '',
    key: raw.key ?? '',
    summary: raw.summary ?? '',
    state: {
      ...rawState,
      name: normalizedStateName,
    },
    priority: rawPriority,
  };

  if (createdByHandle !== undefined) {
    item.created_by_handle = createdByHandle;
  }
  if (createdById !== undefined) {
    item.created_by_id = createdById;
  }
  if (hasExplicitAcl !== undefined) {
    item.has_explicit_acl = hasExplicitAcl;
  }

  return item;
}

/**
 * Fetch issues list for a project using standard REST query parameters.
 */
export async function fetchProjectIssues(
  projectKey: string,
  params: IssueQueryParams = {}
): Promise<{ items: IssueItem[]; next_cursor: string | null; total?: number }> {
  const searchParams = new URLSearchParams();
  if (params.cursor) searchParams.set('cursor', params.cursor);
  if (params.limit) searchParams.set('limit', String(params.limit));
  if (params.sort_by) searchParams.set('sort_by', params.sort_by);
  if (params.sort_dir && params.sort_dir !== 'none') searchParams.set('sort_dir', params.sort_dir);
  if (params.lod) searchParams.set('lod', params.lod);

  const queryStr = searchParams.toString();
  const url = `/api/v1/projects/${encodeURIComponent(projectKey)}/issues${queryStr ? `?${queryStr}` : ''}`;

  const response = await fetch(url, {
    headers: {
      Accept: 'application/json',
    },
    ...(params.signal ? { signal: params.signal } : {}),
  });

  if (!response.ok) {
    throw new Error(`Failed to fetch project issues: ${String(response.status)} ${response.statusText}`);
  }

  const rawData = (await response.json()) as unknown;
  const rawItems = Array.isArray(rawData)
    ? rawData
    : (rawData && typeof rawData === 'object' && Array.isArray((rawData as { items?: unknown[] }).items))
    ? (rawData as { items: unknown[] }).items
    : [];
  const rawNextCursor =
    rawData && typeof rawData === 'object' && 'next_cursor' in rawData
      ? (rawData as { next_cursor?: unknown }).next_cursor
      : null;
  const nextCursor =
    typeof rawNextCursor === 'string' && rawNextCursor.length > 0 ? rawNextCursor : null;
  const total = (rawData && typeof rawData === 'object' && 'total' in rawData)
    ? (rawData as { total?: number }).total
    : undefined;

  return {
    items: rawItems.map((item) => normalizeIssueItem(item as Partial<IssueItem> & Record<string, unknown>)),
    next_cursor: nextCursor,
    ...(total !== undefined ? { total } : {}),
  };
}

/**
 * Traverse keyset cursor pagination to load all issues for a project without 50-item truncation.
 */
export async function fetchAllProjectIssues(
  projectKey: string,
  options: FetchAllProjectIssuesOptions = {},
): Promise<FetchAllProjectIssuesResult> {
  if (!projectKey || projectKey === 'undefined') {
    return { items: [], pagesFetched: 0, truncated: false };
  }

  const maxPages = Math.max(options.maxPages ?? DEFAULT_MAX_ISSUE_PAGES, 1);
  const limit = Math.min(Math.max(options.pageSize ?? DEFAULT_ISSUES_PAGE_SIZE, 1), 100);
  const items: IssueItem[] = [];
  const seenKeys = new Set<string>();
  const seenCursors = new Set<string>();
  let cursor: string | null = null;
  let pagesFetched = 0;
  const lod = options.lod ?? 'summary';

  for (let pageIndex = 0; pageIndex < maxPages; pageIndex += 1) {
    if (options.signal?.aborted) {
      const reason: unknown = options.signal.reason;
      if (reason instanceof Error || reason instanceof DOMException) {
        throw reason;
      }
      throw new DOMException('Aborted', 'AbortError');
    }

    const page = await fetchProjectIssues(projectKey, {
      limit,
      lod,
      ...(cursor ? { cursor } : {}),
      ...(options.sort_by ? { sort_by: options.sort_by } : {}),
      ...(options.sort_dir ? { sort_dir: options.sort_dir } : {}),
      ...(options.signal ? { signal: options.signal } : {}),
    });

    for (const item of page.items) {
      const dedupKey = item.key || item.id;
      if (dedupKey) {
        if (seenKeys.has(dedupKey)) {
          continue;
        }
        seenKeys.add(dedupKey);
      }
      items.push(item);
    }

    pagesFetched += 1;

    if (!page.next_cursor || page.items.length === 0) {
      return { items, pagesFetched, truncated: false };
    }

    if (seenCursors.has(page.next_cursor)) {
      return { items, pagesFetched, truncated: true };
    }

    seenCursors.add(page.next_cursor);
    cursor = page.next_cursor;
  }

  return { items, pagesFetched, truncated: cursor !== null };
}

/**
 * Single-flight two-phase staged loading for project issues (KB-ISSUES-TTFD-01).
 * Phase 1 fetches page 1 with lod=summary and renders immediately via onPhase1 callback.
 * Phase 2 traverses any remaining pages in the background with signal cancellation.
 */
export async function fetchStagedProjectIssues(
  projectKey: string,
  options: FetchStagedProjectIssuesOptions = {},
): Promise<FetchAllProjectIssuesResult> {
  if (!projectKey || projectKey === 'undefined') {
    return { items: [], pagesFetched: 0, truncated: false };
  }

  const maxPages = Math.max(options.maxPages ?? DEFAULT_MAX_ISSUE_PAGES, 1);
  const limit = Math.min(Math.max(options.pageSize ?? DEFAULT_ISSUES_PAGE_SIZE, 1), 100);
  const items: IssueItem[] = [];
  const seenKeys = new Set<string>();
  const seenCursors = new Set<string>();
  let cursor: string | null = null;
  let pagesFetched = 0;
  const lod = options.lod ?? 'summary';

  // Phase 1: Fetch first page
  if (options.signal?.aborted) {
    const reason: unknown = options.signal.reason;
    if (reason instanceof Error || reason instanceof DOMException) {
      throw reason;
    }
    throw new DOMException('Aborted', 'AbortError');
  }

  const page1 = await fetchProjectIssues(projectKey, {
    limit,
    lod,
    ...(options.sort_by ? { sort_by: options.sort_by } : {}),
    ...(options.sort_dir ? { sort_dir: options.sort_dir } : {}),
    ...(options.signal ? { signal: options.signal } : {}),
  });

  for (const item of page1.items) {
    const dedupKey = item.key || item.id;
    if (dedupKey) {
      if (seenKeys.has(dedupKey)) continue;
      seenKeys.add(dedupKey);
    }
    items.push(item);
  }
  pagesFetched += 1;

  const hasMore = Boolean(page1.next_cursor && page1.items.length > 0 && maxPages > 1);
  if (options.onPhase1) {
    options.onPhase1([...items], hasMore);
  }

  if (!hasMore) {
    return { items, pagesFetched, truncated: false };
  }

  cursor = page1.next_cursor;
  if (cursor) {
    seenCursors.add(cursor);
  }

  // Phase 2: Traverse remaining pages in background
  for (let pageIndex = 1; pageIndex < maxPages; pageIndex += 1) {
    if (options.signal?.aborted) {
      const reason: unknown = options.signal.reason;
      if (reason instanceof Error || reason instanceof DOMException) {
        throw reason;
      }
      throw new DOMException('Aborted', 'AbortError');
    }

    const page = await fetchProjectIssues(projectKey, {
      limit,
      lod,
      cursor,
      ...(options.sort_by ? { sort_by: options.sort_by } : {}),
      ...(options.sort_dir ? { sort_dir: options.sort_dir } : {}),
      ...(options.signal ? { signal: options.signal } : {}),
    });

    for (const item of page.items) {
      const dedupKey = item.key || item.id;
      if (dedupKey) {
        if (seenKeys.has(dedupKey)) continue;
        seenKeys.add(dedupKey);
      }
      items.push(item);
    }
    pagesFetched += 1;

    if (!page.next_cursor || page.items.length === 0) {
      return { items, pagesFetched, truncated: false };
    }

    if (seenCursors.has(page.next_cursor)) {
      return { items, pagesFetched, truncated: true };
    }

    seenCursors.add(page.next_cursor);
    cursor = page.next_cursor;
  }

  return { items, pagesFetched, truncated: cursor !== null };
}

/**
 * Fetch workflow states for a project from GET /api/v1/projects/:projectKey/states.
 */
export async function fetchProjectStates(projectKey: string): Promise<StateSummary[]> {
  if (!projectKey || projectKey === 'undefined') {
    return [];
  }
  const url = `/api/v1/projects/${encodeURIComponent(projectKey)}/states`;
  const response = await fetch(url, {
    headers: {
      Accept: 'application/json',
    },
  });
  if (!response.ok) {
    throw new Error(`Failed to fetch project states: ${String(response.status)} ${response.statusText}`);
  }
  const data = (await response.json()) as { items?: StateSummary[] } | StateSummary[];
  if (Array.isArray(data)) {
    return data;
  }
  return data.items ?? [];
}

/**
 * Resolve a StateSummary (which may have a synthetic ID like 'state-todo') against real project states.
 */
export function resolveStateUuid(
  desiredState: StateSummary | undefined,
  projectStates: StateSummary[]
): string | undefined {
  if (!desiredState) return undefined;
  if (isUuidString(desiredState.id)) {
    return desiredState.id;
  }
  const desiredNorm = normalizeStateKey(desiredState.name);
  const byName = projectStates.find(
    (s) => normalizeStateKey(s.name) === desiredNorm && isUuidString(s.id)
  );
  if (byName) return byName.id;

  const byGroup = projectStates.find(
    (s) => s.group === desiredState.group && isUuidString(s.id)
  );
  return byGroup?.id;
}

/**
 * Create a new issue via POST /api/v1/projects/:projectKey/issues with CSRF protection.
 */
export async function createProjectIssue(
  projectKey: string,
  payload: Partial<IssueItem>,
  projectStates: StateSummary[] = []
): Promise<IssueItem> {
  const csrfToken = await ensureCsrfToken();
  const headers: Record<string, string> = {
    Accept: 'application/json',
    'Content-Type': 'application/json',
  };
  if (csrfToken) {
    headers['X-CSRF-Token'] = csrfToken;
  }

  const body: Record<string, unknown> = {
    summary: payload.summary ?? 'Untitled work item',
    description_markdown: payload.description_markdown ?? '',
    priority: payload.priority?.slug ?? 'medium',
  };

  const resolvedStateId = resolveStateUuid(payload.state, projectStates);
  if (resolvedStateId) {
    body.state_id = resolvedStateId;
  }

  if (payload.module_ids && payload.module_ids.length > 0) {
    const validModuleUuids = payload.module_ids.filter((id) => isUuidString(id));
    if (validModuleUuids.length > 0) {
      body.module_ids = validModuleUuids;
    }
  }

  if (payload.due_date) {
    body.due_date = payload.due_date;
  }

  if (
    payload.parent &&
    'key' in payload.parent &&
    typeof payload.parent.key === 'string' &&
    payload.parent.key.trim().length > 0
  ) {
    body.parent = payload.parent.key.trim();
  }

  if (payload.custom_fields && Object.keys(payload.custom_fields).length > 0) {
    body.custom_fields = payload.custom_fields;
  }

  const url = `/api/v1/projects/${encodeURIComponent(projectKey)}/issues`;
  const response = await fetch(url, {
    method: 'POST',
    headers,
    credentials: 'same-origin',
    body: JSON.stringify(body),
  });

  if (!response.ok) {
    throw new Error(`Failed to create issue: ${String(response.status)} ${response.statusText}`);
  }

  const raw = (await response.json()) as Partial<IssueItem> & Record<string, unknown>;
  return normalizeIssueItem(raw);
}

/**
 * Update an issue via PATCH /api/v1/issues/:issueKey with CSRF protection.
 */
export async function patchProjectIssue(
  issueKey: string,
  patch: Record<string, unknown>,
  ifMatch?: string
): Promise<IssueItem> {
  const csrfToken = await ensureCsrfToken();
  const headers: Record<string, string> = {
    Accept: 'application/json',
    'Content-Type': 'application/json',
  };
  if (csrfToken) {
    headers['X-CSRF-Token'] = csrfToken;
  }
  if (ifMatch) {
    headers['If-Match'] = ifMatch;
  }

  const url = `/api/v1/issues/${encodeURIComponent(issueKey)}`;
  const response = await fetch(url, {
    method: 'PATCH',
    headers,
    credentials: 'same-origin',
    body: JSON.stringify(patch),
  });

  if (!response.ok) {
    throw new Error(`Failed to update issue: ${String(response.status)} ${response.statusText}`);
  }

  const raw = (await response.json()) as Partial<IssueItem> & Record<string, unknown>;
  return normalizeIssueItem(raw);
}

/**
 * Delete an issue via DELETE /api/v1/issues/:issueKey with CSRF protection.
 */
export async function deleteProjectIssue(issueKey: string): Promise<void> {
  const csrfToken = await ensureCsrfToken();
  const headers: Record<string, string> = {
    Accept: 'application/json',
  };
  if (csrfToken) {
    headers['X-CSRF-Token'] = csrfToken;
  }

  const url = `/api/v1/issues/${encodeURIComponent(issueKey)}`;
  const response = await fetch(url, {
    method: 'DELETE',
    headers,
    credentials: 'same-origin',
  });

  if (!response.ok) {
    throw new Error(`Failed to delete issue: ${String(response.status)} ${response.statusText}`);
  }
}

/**
 * Fetch saved views for a project, normalizing items and views envelopes.
 */
export async function fetchProjectSavedViews(projectKey: string): Promise<SavedView[]> {
  const url = `/api/v1/projects/${encodeURIComponent(projectKey)}/views`;
  const response = await fetch(url, {
    headers: {
      Accept: 'application/json',
    },
  });

  if (!response.ok) {
    throw new Error(`Failed to fetch project views: ${String(response.status)} ${response.statusText}`);
  }

  const data = (await response.json()) as SavedViewsEnvelope | SavedView[];
  return extractSavedViews(data);
}
