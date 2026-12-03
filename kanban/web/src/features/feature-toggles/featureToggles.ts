/**
 * Configurable Workspace & Project Feature Toggles Model & Hooks (KAN-602).
 *
 * Enforces the core invariant that Work Items (`issues`) is always enabled (`true`),
 * computes per-project effective features (`override ?? workspaceDefault`), and
 * provides grouped metadata and routing helpers for UI surfaces.
 */

import { useContext, useMemo } from 'react';
import { QueryClient, QueryClientContext, useQuery } from '@tanstack/react-query';
import { qk } from '../../api/queryKeys';

export type WorkspaceScopedFeatureKey =
  | 'drafts'
  | 'workspace_stickies'
  | 'workspace_wiki';

export type ProjectLayoutFeatureKey =
  | 'board'
  | 'table'
  | 'calendar'
  | 'timeline';

export type ProjectPlanningFeatureKey =
  | 'cycles'
  | 'modules'
  | 'project_stickies'
  | 'project_docs'
  | 'analytics'
  | 'saved_views';

export type ProjectFeatureKey =
  | ProjectLayoutFeatureKey
  | ProjectPlanningFeatureKey;

export type WorkspaceToggleableFeatureKey =
  | WorkspaceScopedFeatureKey
  | ProjectFeatureKey;

export interface WorkspaceFeatures {
  readonly issues: true;
  readonly drafts: boolean;
  readonly workspace_stickies: boolean;
  readonly workspace_wiki: boolean;
  readonly board: boolean;
  readonly table: boolean;
  readonly calendar: boolean;
  readonly timeline: boolean;
  readonly cycles: boolean;
  readonly modules: boolean;
  readonly project_stickies: boolean;
  readonly project_docs: boolean;
  readonly analytics: boolean;
  readonly saved_views: boolean;
}

export interface ProjectEffectiveFeatures {
  readonly issues: true;
  readonly board: boolean;
  readonly table: boolean;
  readonly calendar: boolean;
  readonly timeline: boolean;
  readonly cycles: boolean;
  readonly modules: boolean;
  readonly project_stickies: boolean;
  readonly project_docs: boolean;
  readonly analytics: boolean;
  readonly saved_views: boolean;
}

export type ProjectFeatureOverrides = Partial<Record<ProjectFeatureKey, boolean>>;
export type ProjectFeatureTriState = 'inherit' | 'enabled' | 'disabled';

export const WORKSPACE_SCOPED_FEATURE_KEYS: readonly WorkspaceScopedFeatureKey[] = [
  'drafts',
  'workspace_stickies',
  'workspace_wiki',
] as const;

export const PROJECT_LAYOUT_FEATURE_KEYS: readonly ProjectLayoutFeatureKey[] = [
  'board',
  'table',
  'calendar',
  'timeline',
] as const;

export const PROJECT_PLANNING_FEATURE_KEYS: readonly ProjectPlanningFeatureKey[] = [
  'cycles',
  'modules',
  'project_stickies',
  'project_docs',
  'analytics',
  'saved_views',
] as const;

export const PROJECT_FEATURE_KEYS: readonly ProjectFeatureKey[] = [
  ...PROJECT_LAYOUT_FEATURE_KEYS,
  ...PROJECT_PLANNING_FEATURE_KEYS,
] as const;

export const WORKSPACE_TOGGLEABLE_FEATURE_KEYS: readonly WorkspaceToggleableFeatureKey[] = [
  ...WORKSPACE_SCOPED_FEATURE_KEYS,
  ...PROJECT_FEATURE_KEYS,
] as const;

export const DEFAULT_WORKSPACE_FEATURES: WorkspaceFeatures = Object.freeze({
  issues: true,
  drafts: true,
  workspace_stickies: true,
  workspace_wiki: true,
  board: true,
  table: true,
  calendar: true,
  timeline: true,
  cycles: true,
  modules: true,
  project_stickies: true,
  project_docs: true,
  analytics: true,
  saved_views: true,
});

export const DEFAULT_PROJECT_EFFECTIVE_FEATURES: ProjectEffectiveFeatures = Object.freeze({
  issues: true,
  board: true,
  table: true,
  calendar: true,
  timeline: true,
  cycles: true,
  modules: true,
  project_stickies: true,
  project_docs: true,
  analytics: true,
  saved_views: true,
});

export const CORE_ISSUES_LOCKED_BADGE_TEXT =
  'Work Items (Issues) - Core feature (always enabled)';

export const NON_DESTRUCTIVE_TOGGLE_NOTE_TEXT =
  'Turning off a feature hides it from menus and views without deleting existing data.';

export const PROJECT_VIEW_DISABLED_NOTICE =
  'That view is disabled for this project';

export const WORKSPACE_VIEW_DISABLED_NOTICE =
  'That view is disabled for this workspace';

export interface FeatureCatalogItem<K extends string = WorkspaceToggleableFeatureKey> {
  readonly key: K;
  readonly label: string;
  readonly description: string;
}

export interface FeatureCatalogGroup<K extends string = WorkspaceToggleableFeatureKey> {
  readonly id: string;
  readonly title: string;
  readonly subtitle: string;
  readonly items: readonly FeatureCatalogItem<K>[];
}

export const WORKSPACE_FEATURE_GROUPS: readonly FeatureCatalogGroup[] = [
  {
    id: 'workspace-tools',
    title: 'Workspace Tools',
    subtitle: 'Organization-wide navigation tools shown in the Workspace section.',
    items: [
      {
        key: 'drafts',
        label: 'Drafts',
        description: 'Local browser drafts saved before publishing work items to a project.',
      },
      {
        key: 'workspace_stickies',
        label: 'Workspace Stickies',
        description: 'Shared workspace sticky notes canvas for rapid team ideation.',
      },
      {
        key: 'workspace_wiki',
        label: 'Workspace Wiki',
        description: 'Organization-wide documentation pages and shared knowledge base.',
      },
    ],
  },
  {
    id: 'project-layouts',
    title: 'Project Layouts',
    subtitle: 'Default work item layout views inherited by projects unless overridden.',
    items: [
      {
        key: 'board',
        label: 'Board',
        description: 'Kanban column and swimlane board layout for project work items.',
      },
      {
        key: 'table',
        label: 'Table',
        description: 'High-density spreadsheet table layout for triage and bulk review.',
      },
      {
        key: 'calendar',
        label: 'Calendar',
        description: 'Monthly schedule calendar layout organized by due dates.',
      },
      {
        key: 'timeline',
        label: 'Timeline',
        description: 'Gantt timeline layout visualizing start and due date schedules.',
      },
    ],
  },
  {
    id: 'project-planning-knowledge',
    title: 'Project Planning & Knowledge',
    subtitle: 'Default planning cadences, documentation, and analytics inherited by projects.',
    items: [
      {
        key: 'cycles',
        label: 'Cycles',
        description: 'Timeboxed sprint iterations, cycle progress, and burndown charts.',
      },
      {
        key: 'modules',
        label: 'Modules',
        description: 'Feature milestones and multi-issue component groupings.',
      },
      {
        key: 'project_stickies',
        label: 'Project Stickies',
        description: 'Project overview sticky notes canvas and smart document promotion.',
      },
      {
        key: 'project_docs',
        label: 'Project Docs',
        description: 'Project-scoped Markdown documentation hierarchy and version history.',
      },
      {
        key: 'analytics',
        label: 'Flow Analytics',
        description: 'Cycle time, lead time, throughput, and cumulative flow metrics.',
      },
      {
        key: 'saved_views',
        label: 'Saved Views',
        description: 'Reusable filter, layout, and grouping presets for project teams.',
      },
    ],
  },
] as const;

export const PROJECT_FEATURE_GROUPS: readonly FeatureCatalogGroup<ProjectFeatureKey>[] = [
  WORKSPACE_FEATURE_GROUPS[1] as FeatureCatalogGroup<ProjectFeatureKey>,
  WORKSPACE_FEATURE_GROUPS[2] as FeatureCatalogGroup<ProjectFeatureKey>,
] as const;

export type RawFeaturesInput =
  | Partial<WorkspaceFeatures>
  | Partial<ProjectEffectiveFeatures>
  | Record<string, unknown>
  | null
  | undefined;

export function normalizeWorkspaceFeatures(
  raw?: RawFeaturesInput,
): WorkspaceFeatures {
  if (!raw || typeof raw !== 'object') {
    return DEFAULT_WORKSPACE_FEATURES;
  }
  const rec = raw as Record<string, unknown>;
  const next: Record<string, boolean> = { issues: true };
  for (const key of WORKSPACE_TOGGLEABLE_FEATURE_KEYS) {
    next[key] = typeof rec[key] === 'boolean' ? rec[key] : true;
  }
  return next as unknown as WorkspaceFeatures;
}

export function normalizeProjectOverrides(
  raw?: RawFeaturesInput,
): ProjectFeatureOverrides {
  if (!raw || typeof raw !== 'object') {
    return {};
  }
  const rec = raw as Record<string, unknown>;
  const next: ProjectFeatureOverrides = {};
  for (const key of PROJECT_FEATURE_KEYS) {
    const val = rec[key];
    if (typeof val === 'boolean') {
      next[key] = val;
    }
  }
  return next;
}

export function computeEffectiveProjectFeatures(options?: {
  workspaceFeatures?: RawFeaturesInput;
  featureOverrides?: RawFeaturesInput;
  effectiveFeatures?: RawFeaturesInput;
  modulesEnabled?: boolean | null | undefined;
}): ProjectEffectiveFeatures {
  const ws = normalizeWorkspaceFeatures(options?.workspaceFeatures);
  const overrides = normalizeProjectOverrides(options?.featureOverrides);
  const rawEffective =
    options?.effectiveFeatures && typeof options.effectiveFeatures === 'object'
      ? (options.effectiveFeatures as Record<string, unknown>)
      : undefined;

  const result: Record<string, boolean> = { issues: true };
  for (const key of PROJECT_FEATURE_KEYS) {
    if (typeof overrides[key] === 'boolean') {
      result[key] = overrides[key];
    } else if (rawEffective && typeof rawEffective[key] === 'boolean') {
      result[key] = rawEffective[key];
    } else {
      result[key] = ws[key];
    }
  }

  // Honor explicit legacy modulesEnabled=false prop/mock when no explicit override/effective value was supplied
  if (
    options?.modulesEnabled === false &&
    overrides.modules === undefined &&
    (rawEffective?.modules === undefined)
  ) {
    result.modules = false;
  }

  return result as unknown as ProjectEffectiveFeatures;
}

export function getProjectFeatureTriState(
  overrides: ProjectFeatureOverrides | null | undefined,
  key: ProjectFeatureKey,
): ProjectFeatureTriState {
  const val = overrides?.[key];
  if (val === true) return 'enabled';
  if (val === false) return 'disabled';
  return 'inherit';
}

export function applyProjectFeatureTriState(
  overrides: ProjectFeatureOverrides,
  key: ProjectFeatureKey,
  nextState: ProjectFeatureTriState,
): ProjectFeatureOverrides {
  if (nextState === 'inherit') {
    return Object.fromEntries(
      Object.entries(overrides).filter(([k]) => k !== key),
    );
  }
  return {
    ...overrides,
    [key]: nextState === 'enabled',
  };
}

/**
 * Computes default landing route for a project card or `/projects/:key` index route:
 * navigates to `/projects/:key/board` when `board` is enabled, else `/projects/:key/issues`.
 */
export function getDefaultProjectRoute(
  projectKey: string,
  effectiveFeatures?: Partial<ProjectEffectiveFeatures> | null,
  workspaceSlug?: string | null,
): string {
  const cleanKey = encodeURIComponent(projectKey);
  const basePath = workspaceSlug
    ? `/w/${encodeURIComponent(workspaceSlug)}/p/${cleanKey}`
    : `/projects/${cleanKey}`;
  const boardEnabled = effectiveFeatures?.board !== false;
  return boardEnabled ? `${basePath}/board` : `${basePath}/issues`;
}

let fallbackFeaturesQueryClient: QueryClient | null = null;
function getFallbackQueryClient(): QueryClient {
  fallbackFeaturesQueryClient ??= new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return fallbackFeaturesQueryClient;
}

interface WorkspaceRecordWithFeatures {
  id?: string;
  slug?: string;
  is_current?: boolean;
  features?: Partial<Record<string, unknown>> | null;
}

async function fetchWorkspacesWithFeatures(
  signal?: AbortSignal,
): Promise<WorkspaceRecordWithFeatures[]> {
  try {
    const res = await fetch('/api/v1/workspaces', {
      method: 'GET',
      headers: { Accept: 'application/json' },
      credentials: 'same-origin',
      signal: signal ?? null,
    });
    if (!res.ok) return [];
    const data = (await res.json()) as
      | WorkspaceRecordWithFeatures[]
      | { items?: WorkspaceRecordWithFeatures[] };
    if (Array.isArray(data)) return data;
    return Array.isArray(data.items) ? data.items : [];
  } catch {
    return [];
  }
}

export function useCurrentWorkspaceFeatures(options?: {
  workspaceId?: string | null | undefined;
  enabled?: boolean | undefined;
}): { features: WorkspaceFeatures; isLoaded: boolean } {
  const workspaceId = options?.workspaceId ?? null;
  const contextClient = useContext(QueryClientContext);
  const queryClient = contextClient ?? getFallbackQueryClient();
  const isEnabled = (options?.enabled ?? true) && Boolean(contextClient);

  const query = useQuery<WorkspaceRecordWithFeatures[]>(
    {
      queryKey: qk.workspaces(),
      queryFn: ({ signal }) => fetchWorkspacesWithFeatures(signal),
      enabled: isEnabled,
      staleTime: 60000,
    },
    queryClient,
  );

  const features = useMemo<WorkspaceFeatures>(() => {
    const items = query.data ?? [];
    if (items.length === 0) {
      return DEFAULT_WORKSPACE_FEATURES;
    }
    const target = workspaceId
      ? items.find((w) => w.id === workspaceId)
      : undefined;
    const active = target ?? items.find((w) => w.is_current) ?? items[0];
    return normalizeWorkspaceFeatures(active?.features);
  }, [query.data, workspaceId]);

  return {
    features,
    isLoaded: !isEnabled || query.isFetched,
  };
}
