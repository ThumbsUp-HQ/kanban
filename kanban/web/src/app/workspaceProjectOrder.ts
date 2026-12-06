// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.
/**
 * Per-user Workspace Home project ordering helpers and cross-surface event sync (KAN-623).
 */

import { ensureSessionCsrfToken } from '../features/auth/useSessionGuard';

export type ProjectDropEdge = 'before' | 'after';
export type ProjectMoveAction = 'earlier' | 'later' | 'top' | 'bottom';

export const PROJECTS_REORDERED_EVENT = 'kb:projects-reordered';
export const PROJECT_UPDATED_EVENT = 'kb:project-updated';

/**
 * Reorder a list of project keys by moving `sourceKey` before or after `targetKey`.
 * Returns a new array (or a shallow copy of `keys` if the move is a no-op or invalid).
 */
export function reorderProjectKeys(
  keys: readonly string[],
  sourceKey: string,
  targetKey: string,
  edge: ProjectDropEdge,
): string[] {
  if (sourceKey === targetKey) {
    return [...keys];
  }
  const sourceIdx = keys.indexOf(sourceKey);
  const targetIdx = keys.indexOf(targetKey);
  if (sourceIdx === -1 || targetIdx === -1) {
    return [...keys];
  }
  const withoutSource = keys.filter((k) => k !== sourceKey);
  const adjustedTargetIdx = withoutSource.indexOf(targetKey);
  const insertAt = edge === 'before' ? adjustedTargetIdx : adjustedTargetIdx + 1;
  return [
    ...withoutSource.slice(0, insertAt),
    sourceKey,
    ...withoutSource.slice(insertAt),
  ];
}

/**
 * Compute a new ordered project key list after a keyboard or 1-tap touch move action.
 */
export function moveProjectKey(
  keys: readonly string[],
  projectKey: string,
  action: ProjectMoveAction,
): string[] {
  const idx = keys.indexOf(projectKey);
  if (idx === -1 || keys.length <= 1) {
    return [...keys];
  }
  let targetIdx = idx;
  if (action === 'earlier') {
    targetIdx = Math.max(0, idx - 1);
  } else if (action === 'later') {
    targetIdx = Math.min(keys.length - 1, idx + 1);
  } else if (action === 'top') {
    targetIdx = 0;
  } else {
    targetIdx = keys.length - 1;
  }
  if (targetIdx === idx) {
    return [...keys];
  }
  const next = [...keys];
  next.splice(idx, 1);
  next.splice(targetIdx, 0, projectKey);
  return next;
}

/**
 * Order a list of project records according to `orderKeys`, keeping any unranked items
 * at the end in their existing relative order.
 */
export function applyProjectOrder<T extends { identifier?: string | undefined; key?: string | undefined }>(
  items: readonly T[],
  orderKeys: readonly string[],
): T[] {
  if (items.length <= 1 || orderKeys.length === 0) {
    return [...items];
  }
  const rankByKey = new Map<string, number>();
  orderKeys.forEach((k, i) => {
    if (!rankByKey.has(k)) {
      rankByKey.set(k, i);
    }
  });
  return [...items]
    .map((item, originalIndex) => {
      const k = item.identifier ?? item.key ?? '';
      const rank = rankByKey.get(k);
      return {
        item,
        originalIndex,
        rank: rank ?? Number.MAX_SAFE_INTEGER,
      };
    })
    .sort((a, b) => {
      if (a.rank !== b.rank) {
        return a.rank - b.rank;
      }
      return a.originalIndex - b.originalIndex;
    })
    .map((entry) => entry.item);
}

/**
 * Check whether two key arrays have identical elements in the same order.
 */
export function areKeyOrdersEqual(a: readonly string[], b: readonly string[]): boolean {
  if (a.length !== b.length) {
    return false;
  }
  for (let i = 0; i < a.length; i += 1) {
    if (a[i] !== b[i]) {
      return false;
    }
  }
  return true;
}

/**
 * Persist the authenticated user's custom project order via PUT /api/v1/users/me/project-order.
 */
export async function persistProjectOrder(
  projectKeys: readonly string[],
  signal?: AbortSignal,
): Promise<string[]> {
  const csrfToken = await ensureSessionCsrfToken();
  const headers: Record<string, string> = {
    Accept: 'application/json',
    'Content-Type': 'application/json',
  };
  if (csrfToken) {
    headers['X-CSRF-Token'] = csrfToken;
  }
  const res = await fetch('/api/v1/users/me/project-order', {
    method: 'PUT',
    headers,
    credentials: 'same-origin',
    body: JSON.stringify({ project_keys: [...projectKeys] }),
    ...(signal ? { signal } : {}),
  });
  if (!res.ok) {
    throw new Error(`Failed to persist project order (HTTP ${String(res.status)})`);
  }
  const data = (await res.json()) as { project_keys?: unknown };
  if (Array.isArray(data.project_keys)) {
    return data.project_keys.filter((k): k is string => typeof k === 'string');
  }
  return [...projectKeys];
}

/**
 * Notify Sidebar, Topbar switcher, and other surfaces of an immediate project order change.
 */
export function dispatchProjectsReordered(projectKeys: readonly string[]): void {
  /* v8 ignore start */
  if (typeof window === 'undefined') {
    return;
  }
  /* v8 ignore stop */
  window.dispatchEvent(
    new CustomEvent(PROJECTS_REORDERED_EVENT, {
      detail: { project_keys: [...projectKeys] },
    }),
  );
}

/**
 * Notify all project-listening surfaces that server state has been updated.
 */
export function dispatchProjectOrderSaved(projectKeys: readonly string[]): void {
  /* v8 ignore start */
  if (typeof window === 'undefined') {
    return;
  }
  /* v8 ignore stop */
  window.dispatchEvent(
    new CustomEvent(PROJECT_UPDATED_EVENT, {
      detail: { project_keys: [...projectKeys] },
    }),
  );
}
