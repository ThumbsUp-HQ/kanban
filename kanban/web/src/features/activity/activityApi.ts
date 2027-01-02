/**
 * Typed API client wrappers and domain models for Activity & Comments (KB-P3-44, S7.1, S7.2 8j/8k).
 */

import { ApiProblem } from '../../api/problem';

export type ActivityTab = 'all' | 'comments' | 'history' | 'gates';
export type ActivityOrder = 'asc' | 'desc';

export const FROZEN_REACTION_EMOJIS = ['👍', '👎', '😄', '🎉', '😕', '❤️', '🚀', '👀'] as const;
export type ReactionEmoji = (typeof FROZEN_REACTION_EMOJIS)[number];

export interface ActorSummary {
  readonly id?: string;
  readonly type?: 'USER' | 'AGENT';
  readonly slug?: string;
  readonly display_name?: string;
  readonly handle?: string;
  readonly avatar_url?: string | null | undefined;
  readonly redacted?: boolean;
  readonly label?: string;
}

export interface GatePayload {
  readonly hook_name?: string;
  readonly hook_kind?: string;
  readonly harness?: string;
  readonly harness_label?: string;
  readonly harness_kind?: string;
  readonly provider_kind?: string;
  readonly model_id?: string;
  readonly agent_slug?: string;
  readonly repo_mount_ro?: boolean;
  readonly from_state?: string;
  readonly to_state?: string;
  readonly execution_latency_ms?: number;
  readonly latency_ms?: number;
  readonly verdict_sha256?: string;
  readonly reason?: string;
  readonly reason_preview?: string;
  readonly audit_comment_id?: string;
  readonly grade?: string;
  readonly warning_code?: string;
  readonly error?: string;
  readonly execution_id?: string;
  readonly transition_execution_id?: string;
  readonly tool_call_count?: number;
  readonly has_transcript?: boolean;
  readonly transcript_url?: string;
}

export interface CreatorOverridePayload {
  readonly old_created_by?: string;
  readonly new_created_by?: string;
  readonly reason?: string;
  readonly row_hash?: string;
}

export interface ActivityItem {
  readonly id: string;
  readonly chain_seq?: number | undefined;
  readonly category?: 'COMMENT' | 'HISTORY' | 'AGENT_GATE' | undefined;
  readonly event_type: string;
  readonly actor: ActorSummary;
  readonly created_at: string;
  readonly payload?: Record<string, unknown> | GatePayload | CreatorOverridePayload | undefined;
  readonly row_hash?: string | undefined;
  readonly prev_hash?: string | undefined;
  readonly comment?: CommentResponse | undefined;
}

export interface ActivityResponse {
  readonly tab?: ActivityTab | undefined;
  readonly counts: {
    readonly all: number;
    readonly comments: number;
    readonly history: number;
    readonly gates: number;
  };
  readonly items: readonly ActivityItem[];
  readonly next_cursor: string | null;
}

export interface CommentAuthor {
  readonly id: string;
  readonly handle?: string | undefined;
  readonly display_name?: string | undefined;
  readonly avatar_url?: string | null | undefined;
  readonly redacted?: boolean | undefined;
  readonly label?: string | undefined;
}

export interface ReactionSummary {
  readonly emoji: string;
  readonly count: number;
  readonly reacted_by_me: boolean;
}

export interface MentionSummary {
  readonly handle: string;
  readonly principal_id: string;
  readonly has_access: boolean;
}

export interface CommentResponse {
  readonly id: string;
  readonly issue_id: string;
  readonly parent_comment_id?: string | null | undefined;
  readonly author_id?: string | undefined;
  readonly author: CommentAuthor;
  readonly body_markdown?: string | null | undefined;
  readonly body_sha256?: string | null | undefined;
  readonly permalink?: string | undefined;
  readonly created_at: string;
  readonly edited_at?: string | null | undefined;
  readonly deleted: boolean;
  readonly etag?: string | undefined;
  readonly reactions: readonly ReactionSummary[];
  readonly replies?: readonly CommentResponse[] | undefined;
  readonly replies_next_cursor?: string | null | undefined;
  readonly mentions?: readonly MentionSummary[] | undefined;
  readonly unnotified_mentions?: readonly MentionSummary[] | undefined;
}

export interface CommentList {
  readonly items: readonly CommentResponse[];
  readonly next_cursor: string | null;
}

export interface BoundedCommentList extends CommentList {
  readonly truncated: boolean;
}

export interface MentionAccessWarning {
  readonly code: 'MENTION_ACCESS_WARNING';
  readonly unauthorized_mentions: readonly {
    readonly handle: string;
    readonly principal_id: string;
  }[];
}

export interface AssigneeSuggestion {
  readonly id: string;
  readonly handle: string;
  readonly display_name: string;
  readonly is_agent?: boolean;
}

export interface AssigneeSuggestionsResponse {
  readonly items: readonly AssigneeSuggestion[];
}

const CSRF_COOKIE_RE = /(?:^|;\s*)(?:__Host-kb_csrf|kb_csrf)=([^;]+)/;
let cachedCsrfToken: string | null = null;

export function getActivityCsrfToken(): string | null {
  const cookieStr = typeof document !== 'undefined' ? document.cookie : '';
  const raw = CSRF_COOKIE_RE.exec(cookieStr)?.[1];
  if (raw) {
    return decodeURIComponent(raw);
  }
  return cachedCsrfToken;
}

export function resetActivityCsrfCache(): void {
  cachedCsrfToken = null;
}

interface MutateInit extends Omit<RequestInit, 'headers'> {
  headers?: Record<string, string>;
}

async function refreshCsrfTokenFromSession(): Promise<{
  token: string | null;
  preflightOk: boolean;
  preflightStatus: number;
  preflightBody: unknown;
  preflightBodyError: Error | undefined;
}> {
  let token: string | null = null;
  let preflightOk = false;
  let preflightStatus = 500;
  let preflightBody: unknown;
  let preflightBodyError: Error | undefined;
  try {
    const preflightResponse = await fetch('/api/v1/auth/session', {
      method: 'GET',
      headers: { Accept: 'application/json' },
      credentials: 'same-origin',
    });
    preflightOk = preflightResponse.ok;
    preflightStatus = preflightResponse.status;
    try {
      preflightBody = await preflightResponse.json();
    } catch (err) {
      preflightBodyError = err as Error;
    }
    const fetchedToken = (preflightBody as { csrf_token?: string } | undefined)?.csrf_token;
    if (fetchedToken) {
      token = fetchedToken;
      cachedCsrfToken = fetchedToken;
      if (typeof document !== 'undefined') {
        const isHttps = typeof window !== 'undefined' && window.location.protocol === 'https:';
        if (!isHttps) {
          document.cookie = `kb_csrf=${encodeURIComponent(fetchedToken)}; Path=/; SameSite=Strict`;
        }
      }
    } else {
      token = getActivityCsrfToken();
    }
  } catch {
    // Ignore preflight network failure and proceed with mutation
  }
  return { token, preflightOk, preflightStatus, preflightBody, preflightBodyError };
}

async function isCsrfRejectedResponse(res: Response): Promise<boolean> {
  if (res.status !== 403 || typeof res.clone !== 'function') {
    return false;
  }
  try {
    const body = (await res.clone().json()) as {
      code?: unknown;
      error?: unknown;
      detail?: unknown;
      title?: unknown;
    } | null;
    if (!body || typeof body !== 'object') {
      return false;
    }
    return (
      body.code === 'CSRF_REJECTED' ||
      body.error === 'CSRF_REJECTED' ||
      (typeof body.detail === 'string' && body.detail.toLowerCase().includes('csrf')) ||
      (typeof body.title === 'string' && body.title.includes('CSRF'))
    );
  } catch {
    return false;
  }
}

async function mutateWithCsrf(url: string, init: MutateInit): Promise<Response> {
  let csrfToken = getActivityCsrfToken();
  let preflightOk = false;
  let preflightStatus = 500;
  let preflightBody: unknown;
  let preflightBodyError: Error | undefined;

  if (!csrfToken) {
    const preflight = await refreshCsrfTokenFromSession();
    csrfToken = preflight.token;
    preflightOk = preflight.preflightOk;
    preflightStatus = preflight.preflightStatus;
    preflightBody = preflight.preflightBody;
    preflightBodyError = preflight.preflightBodyError;
  }

  const baseHeaders = init.headers ?? {};
  const headers: Record<string, string> = csrfToken
    ? { ...baseHeaders, 'X-CSRF-Token': csrfToken }
    : { ...baseHeaders };

  let res = (await fetch(url, {
    ...init,
    headers,
    credentials: 'same-origin',
  })) as Response | undefined;

  if (res !== undefined && (await isCsrfRejectedResponse(res))) {
    const refreshed = await refreshCsrfTokenFromSession();
    if (refreshed.token) {
      const retryHeaders: Record<string, string> = {
        ...baseHeaders,
        'X-CSRF-Token': refreshed.token,
      };
      const retryRes = (await fetch(url, {
        ...init,
        headers: retryHeaders,
        credentials: 'same-origin',
      })) as Response | undefined;
      if (retryRes !== undefined) {
        res = retryRes;
      }
    }
  }

  if (res !== undefined) {
    return res;
  }

  return {
    ok: preflightOk,
    status: preflightStatus,
    json: () =>
      preflightBodyError !== undefined
        ? Promise.reject(preflightBodyError)
        : Promise.resolve(preflightBody),
  } as Response;
}

async function parseErrorBody(res: Response): Promise<unknown> {
  try {
    return await res.json();
  } catch {
    return {};
  }
}

export async function fetchActivity(
  issueKey: string,
  tab: ActivityTab = 'all',
  cursor?: string | null,
  order: ActivityOrder = 'asc',
): Promise<ActivityResponse> {
  const query: Record<string, string> = { tab, order };
  if (cursor) {
    query.cursor = cursor;
  }
  const res = await fetch(`/api/v1/issues/${encodeURIComponent(issueKey)}/activity?${new URLSearchParams(query).toString()}`, {
    headers: { Accept: 'application/json' },
    credentials: 'same-origin',
  });
  if (!res.ok) {
    const errorBody = await parseErrorBody(res);
    throw new ApiProblem(res.status, errorBody);
  }
  return (await res.json()) as ActivityResponse;
}

export async function fetchComments(
  issueKey: string,
  cursor?: string | null,
  signal?: AbortSignal,
): Promise<CommentList> {
  const query: Record<string, string> = {};
  if (cursor) {
    query.cursor = cursor;
  }
  const qs = new URLSearchParams(query).toString();
  const url = `/api/v1/issues/${encodeURIComponent(issueKey)}/comments${qs ? `?${qs}` : ''}`;
  const res = await fetch(url, {
    headers: { Accept: 'application/json' },
    credentials: 'same-origin',
    ...(signal ? { signal } : {}),
  });
  if (!res.ok) {
    const errorBody = await parseErrorBody(res);
    throw new ApiProblem(res.status, errorBody);
  }
  return (await res.json()) as CommentList;
}

export async function fetchAllCommentsBounded(
  issueKey: string,
  options?: {
    readonly maxPages?: number;
    readonly signal?: AbortSignal;
  },
): Promise<BoundedCommentList> {
  const maxPages = options?.maxPages ?? 20;
  const signal = options?.signal;
  const seenIds = new Set<string>();
  const seenCursors = new Set<string>();
  const items: CommentResponse[] = [];
  let cursor: string | null = null;
  let truncated = false;

  for (let page = 0; page < maxPages; page += 1) {
    const data = await fetchComments(issueKey, cursor, signal);
    for (const item of data.items) {
      if (!seenIds.has(item.id)) {
        seenIds.add(item.id);
        items.push(item);
      }
    }
    const nextCursor = data.next_cursor;
    if (!nextCursor || seenCursors.has(nextCursor)) {
      return { items, next_cursor: nextCursor ?? null, truncated: false };
    }
    seenCursors.add(nextCursor);
    cursor = nextCursor;
    if (page === maxPages - 1) {
      truncated = true;
    }
  }

  return { items, next_cursor: cursor, truncated };
}

export async function createComment(
  issueKey: string,
  body: {
    body_markdown: string;
    parent_comment_id?: string | null | undefined;
    acknowledge_mentions?: readonly string[] | undefined;
  },
): Promise<CommentResponse> {
  const res = await mutateWithCsrf(`/api/v1/issues/${encodeURIComponent(issueKey)}/comments`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/json',
    },
    credentials: 'same-origin',
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const errorBody = await parseErrorBody(res);
    throw new ApiProblem(res.status, errorBody);
  }
  return (await res.json()) as CommentResponse;
}

export async function patchComment(
  commentId: string,
  body: {
    body_markdown: string;
    acknowledge_mentions?: readonly string[] | undefined;
  },
  etag?: string,
): Promise<CommentResponse> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Accept: 'application/json',
  };
  if (etag) {
    headers['If-Match'] = etag;
  }
  const res = await mutateWithCsrf(`/api/v1/comments/${encodeURIComponent(commentId)}`, {
    method: 'PATCH',
    headers,
    credentials: 'same-origin',
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const errorBody = await parseErrorBody(res);
    throw new ApiProblem(res.status, errorBody);
  }
  return (await res.json()) as CommentResponse;
}

export async function deleteComment(commentId: string): Promise<void> {
  const res = await mutateWithCsrf(`/api/v1/comments/${encodeURIComponent(commentId)}`, {
    method: 'DELETE',
    credentials: 'same-origin',
  });
  if (!res.ok && res.status !== 204) {
    const errorBody = await parseErrorBody(res);
    throw new ApiProblem(res.status, errorBody);
  }
}

export async function addReaction(
  commentId: string,
  emoji: string,
): Promise<ReactionSummary> {
  const res = await mutateWithCsrf(
    `/api/v1/comments/${encodeURIComponent(commentId)}/reactions/${encodeURIComponent(emoji)}`,
    {
      method: 'PUT',
      headers: { Accept: 'application/json' },
      credentials: 'same-origin',
    },
  );
  if (!res.ok) {
    const errorBody = await parseErrorBody(res);
    throw new ApiProblem(res.status, errorBody);
  }
  return (await res.json()) as ReactionSummary;
}

export async function removeReaction(
  commentId: string,
  emoji: string,
): Promise<void> {
  const res = await mutateWithCsrf(
    `/api/v1/comments/${encodeURIComponent(commentId)}/reactions/${encodeURIComponent(emoji)}`,
    {
      method: 'DELETE',
      credentials: 'same-origin',
    },
  );
  if (!res.ok && res.status !== 204) {
    const errorBody = await parseErrorBody(res);
    throw new ApiProblem(res.status, errorBody);
  }
}

export async function fetchAssigneeSuggestions(
  projectKey: string,
  query: string,
): Promise<AssigneeSuggestionsResponse> {
  const qs = new URLSearchParams({ q: query, limit: '10' }).toString();
  const res = await fetch(`/api/v1/projects/${encodeURIComponent(projectKey)}/assignee-suggestions?${qs}`, {
    headers: { Accept: 'application/json' },
    credentials: 'same-origin',
  });
  if (!res.ok) {
    const errorBody = await parseErrorBody(res);
    throw new ApiProblem(res.status, errorBody);
  }
  return (await res.json()) as AssigneeSuggestionsResponse;
}
