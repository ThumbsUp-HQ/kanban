/**
 * Shared Project & Workspace Switcher Autocomplete Fetch Helpers (KAN-575).
 * Consumes KAN-574 endpoints (`GET /api/v1/projects/autocomplete` &
 * `GET /api/v1/workspaces`) with graceful fallback to `/api/v1/projects`.
 */

import type {
  ProjectEffectiveFeatures,
  WorkspaceFeatures,
} from '../../features/feature-toggles/featureToggles';
import type { EntityIconType } from './EntityAvatar';

export interface SwitcherProjectRecord {
  id?: string | undefined;
  workspace_id?: string | undefined;
  identifier: string;
  key: string;
  name: string;
  icon_type?: EntityIconType | null | undefined;
  icon_emoji?: string | null | undefined;
  icon_url?: string | null | undefined;
  modules_enabled?: boolean | undefined;
  feature_overrides?: Record<string, boolean> | null | undefined;
  effective_features?: Partial<ProjectEffectiveFeatures> | null | undefined;
  is_project_admin?: boolean | undefined;
  capabilities?: string[] | undefined;
}

export interface SwitcherProjectsResult {
  items: SwitcherProjectRecord[];
  hasMore: boolean;
  totalCount: number;
}

export interface SwitcherWorkspaceRecord {
  id: string;
  name: string;
  slug: string;
  is_current?: boolean | undefined;
  role?: string | null | undefined;
  icon_type?: EntityIconType | null | undefined;
  icon_emoji?: string | null | undefined;
  icon_url?: string | null | undefined;
  features?: Partial<WorkspaceFeatures> | null | undefined;
}

interface RawProjectRecord {
  id?: string;
  workspace_id?: string;
  identifier?: string;
  key?: string;
  name?: string;
  icon_type?: EntityIconType | null;
  icon_emoji?: string | null;
  icon_url?: string | null;
  modules_enabled?: boolean;
  feature_overrides?: Record<string, boolean> | null;
  effective_features?: Partial<ProjectEffectiveFeatures> | null;
  is_project_admin?: boolean;
  capabilities?: string[];
}

function normalizeProjectItems(rawItems: readonly RawProjectRecord[]): SwitcherProjectRecord[] {
  const parsed: SwitcherProjectRecord[] = [];
  for (const item of rawItems) {
    const slug = item.identifier ?? item.key;
    if (typeof slug === 'string' && slug.length > 0 && typeof item.name === 'string') {
      parsed.push({
        id: typeof item.id === 'string' ? item.id : undefined,
        workspace_id: typeof item.workspace_id === 'string' ? item.workspace_id : undefined,
        identifier: slug,
        key: slug,
        name: item.name,
        icon_type: item.icon_type,
        icon_emoji: item.icon_emoji,
        icon_url: item.icon_url,
        modules_enabled: item.modules_enabled ?? true,
        feature_overrides: item.feature_overrides,
        effective_features: item.effective_features,
        is_project_admin: item.is_project_admin,
        capabilities: item.capabilities,
      });
    }
  }
  return parsed;
}

export async function fetchProjectsForSwitcher(options?: {
  q?: string | undefined;
  limit?: number | undefined;
  signal?: AbortSignal | undefined;
}): Promise<SwitcherProjectsResult> {
  const limit = options?.limit ?? 500;
  const trimmedQ = options?.q?.trim() ?? '';
  const params = new URLSearchParams();
  if (trimmedQ.length > 0) {
    params.set('q', trimmedQ);
  }
  params.set('limit', String(limit));
  const autocompleteUrl = `/api/v1/projects/autocomplete?${params.toString()}`;

  const init: RequestInit = {
    method: 'GET',
    headers: { Accept: 'application/json' },
    credentials: 'same-origin',
    ...(options?.signal ? { signal: options.signal } : {}),
  };

  try {
    const autoRes = await fetch(autocompleteUrl, init);
    if (autoRes.ok) {
      const data = (await autoRes.json()) as
        | { items?: RawProjectRecord[]; has_more?: boolean; total_count?: number }
        | RawProjectRecord[]
        | null;
      if (Array.isArray(data)) {
        const items = normalizeProjectItems(data);
        return { items, hasMore: false, totalCount: items.length };
      }
      if (data && typeof data === 'object' && Array.isArray(data.items)) {
        const items = normalizeProjectItems(data.items);
        return {
          items,
          hasMore: Boolean(data.has_more),
          totalCount: typeof data.total_count === 'number' ? data.total_count : items.length,
        };
      }
    }
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw err;
    }
  }

  if (trimmedQ.length > 0) {
    return { items: [], hasMore: false, totalCount: 0 };
  }

  try {
    const res = await fetch('/api/v1/projects', init);
    if (!res.ok) {
      return { items: [], hasMore: false, totalCount: 0 };
    }
    const data = (await res.json()) as
      | { items?: RawProjectRecord[] }
      | RawProjectRecord[];
    const rawItems = Array.isArray(data) ? data : (data.items ?? []);
    const items = normalizeProjectItems(rawItems);
    return { items, hasMore: false, totalCount: items.length };
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw err;
    }
    return { items: [], hasMore: false, totalCount: 0 };
  }
}

export async function fetchWorkspacesForSwitcher(options?: {
  q?: string | undefined;
  limit?: number | undefined;
  signal?: AbortSignal | undefined;
}): Promise<SwitcherWorkspaceRecord[]> {
  const trimmedQ = options?.q?.trim() ?? '';
  const url =
    trimmedQ.length > 0
      ? `/api/v1/workspaces?q=${encodeURIComponent(trimmedQ)}&limit=${String(options?.limit ?? 200)}`
      : '/api/v1/workspaces';

  try {
    const res = await fetch(url, {
      method: 'GET',
      headers: { Accept: 'application/json' },
      credentials: 'same-origin',
      ...(options?.signal ? { signal: options.signal } : {}),
    });
    if (!res.ok) {
      return [];
    }
    const data = (await res.json()) as
      | SwitcherWorkspaceRecord[]
      | { items?: SwitcherWorkspaceRecord[] };
    if (Array.isArray(data)) {
      return data;
    }
    if (Array.isArray(data.items)) {
      return data.items;
    }
    return [];
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw err;
    }
    return [];
  }
}
