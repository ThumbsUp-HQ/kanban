/**
 * Project Settings Studio (KANBA-202, KANBA-214).
 *
 * Dedicated management page for Project Administrators (`PROJECT_ADMIN`).
 * Tabs:
 * 1. General: Project Name, Description Markdown, Enable Modules, Default Modules, Auto-Archive Days.
 * 2. Workflow States: Lifecycle stages, sort order, Soft/Hard WIP limits with hard >= soft validation.
 * 3. Priorities: Custom priorities with semantic emojis, colors, and ranking.
 * 4. Labels: Color-coded labels and mutual-exclusion groups.
 * 5. Members & Access: Searchable Principal Picker (Users/Groups/Agents by name/@handle), Role Bindings, Access Inspector trigger.
 * 6. Automation & Integrations: Navigation cards to Workflows, Custom Fields, and Project MCP Keys.
 * 7. Trash & Retention: Soft-deleted projects, issues, cycles, modules, stickies, and docs with remaining retention days and 1-click restore.
 * 8. Danger Zone: 2-stage Project deletion with blast radius computation, sending mode: 'trash' and SERVER_ADMIN-only permanent purge.
 */

import React, {
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type JSX,
  type ReactNode,
  type SyntheticEvent,
} from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router';
import { QueryClient, QueryClientContext, QueryClientProvider } from '@tanstack/react-query';
import { apiFetch, isAal2StepUpCancelled } from '../../api/client';
import { ApiProblem } from '../../api/problem';
import { qk } from '../../api/queryKeys';
import { EntityAvatar, type EntityIconType } from '../../components/entity/EntityAvatar';
import { UserAvatar } from '../../components/user/UserAvatar';
import {
  EntityIconPicker,
  type EntityIconPickerValue,
} from '../../components/entity/EntityIconPicker';
import { SingleEmojiPicker } from '../../components/emoji/SingleEmojiPicker';
import { STATE_EMOJI_MAP, StateBadge } from '../../components/state/StateBadge';
import { ensureSessionCsrfToken } from '../auth/useSessionGuard';
import { ColorPresetPicker, ColoredPill } from './ColorPresetPicker';
import { DeleteAuditModal } from './DeleteAuditModal';
import { FieldHelpHint } from '../../components/help/FieldHelpHint';
import { StudioDocLink } from '../../components/help/StudioDocLink';
import { Callout } from '../../components/ui/Callout';
import { AdvancedSection } from '../../ui/AdvancedSection';
import { RbacPolicyBuilder } from '../rbac/RbacPolicyBuilder';
import { RoleLabelPicker } from '../rbac/RoleLabelPicker';
import { AiStudioPage } from '../admin-ai/AiStudioPage';
import { AgentStudioPage } from '../admin-agents/AgentStudioPage';
import { AgentOnboardingPromptCard } from './AgentOnboardingPromptCard';
import { McpAccessStudio } from './McpAccessStudio';
import { WorkflowStudioPage } from '../workflows/WorkflowStudioPage';
import { CustomFieldDefinitionEditor } from '../custom-fields/CustomFieldDefinitionEditor';
import { ProjectPublicSharePanel } from './ProjectPublicSharePanel';
import {
  PUBLIC_SHARES_CHANGED_EVENT,
  type PublicShareAdminListResponse,
} from '../public-share/publicShareApi';
import {
  CORE_ISSUES_LOCKED_BADGE_TEXT,
  DEFAULT_WORKSPACE_FEATURES,
  NON_DESTRUCTIVE_TOGGLE_NOTE_TEXT,
  PROJECT_FEATURE_GROUPS,
  PROJECT_FEATURE_KEYS,
  applyProjectFeatureTriState,
  computeEffectiveProjectFeatures,
  getProjectFeatureTriState,
  normalizeProjectOverrides,
  normalizeWorkspaceFeatures,
  type ProjectEffectiveFeatures,
  type ProjectFeatureKey,
  type ProjectFeatureOverrides,
  type ProjectFeatureTriState,
  type WorkspaceFeatures,
} from '../feature-toggles/featureToggles';
import { handleRovingTablistKeyDown } from '../../utils/rovingTablist';
import '../feature-toggles/featureToggles.css';
import './ProjectSettingsPage.css';

export interface ProjectDetail {
  id: string;
  workspace_id?: string | null;
  identifier: string;
  name: string;
  description_markdown?: string | null;
  modules_enabled?: boolean;
  feature_overrides?: Record<string, boolean> | null;
  effective_features?: Partial<ProjectEffectiveFeatures> | null;
  skip_loaded_sequence_numbers?: boolean;
  is_benchmark_fixture?: boolean;
  default_module_ids?: string[];
  auto_archive_days?: number | null;
  default_gate_timeout_ms?: number | null;
  default_max_rework_attempts?: number | null;
  capabilities?: string[];
  is_project_admin?: boolean;
  project_role?: string | null;
  icon_type?: EntityIconType;
  icon_emoji?: string | null;
  icon_url?: string | null;
  deleted_at?: string | null;
  trashed_at?: string | null;
  status?: string | null;
}

export interface ProjectMember {
  id: string;
  principal_id: string;
  project_id: string;
  role: 'PROJECT_ADMIN' | 'MEMBER' | 'VIEWER';
  display_name?: string | null;
  handle?: string | null;
  principal?: string | null;
  email?: string | null;
  avatar_url?: string | null;
  created_at: string;
}

export interface ProjectModuleItem {
  id: string;
  name: string;
  summary?: string | null;
  status?: string | null;
}

export interface WorkflowStateItem {
  id: string;
  name: string;
  group: 'backlog' | 'unstarted' | 'started' | 'completed' | 'cancelled';
  emoji?: string | null;
  color_hex: string;
  sort_order: number;
  is_default: boolean;
  wip_soft_limit?: number | null;
  wip_hard_limit?: number | null;
  issue_count?: number;
}

const STATE_STAGE_LABELS: Readonly<Record<WorkflowStateItem['group'], string>> = Object.freeze({
  backlog: 'Backlog',
  unstarted: 'Unstarted',
  started: 'Started',
  completed: 'Completed',
  cancelled: 'Cancelled',
});

/**
 * Normalizes optional WIP limit inputs: blank or <= 0 ("0" = Unlimited) maps to null.
 */
export function parseOptionalWipLimit(raw: string): number | null {
  const trimmed = raw.trim();
  if (trimmed === '') return null;
  const parsed = parseInt(trimmed, 10);
  if (Number.isNaN(parsed) || parsed <= 0) return null;
  return parsed;
}

/**
 * Computes auto-incremented sort_order = max + 10 for newly created states and priorities.
 */
export function computeNextSortOrder(items: readonly { sort_order: number }[]): number {
  if (items.length === 0) return 10;
  let maxOrder = 0;
  for (const item of items) {
    if (Number.isFinite(item.sort_order) && item.sort_order > maxOrder) {
      maxOrder = item.sort_order;
    }
  }
  return maxOrder + 10;
}

export interface ProjectPriorityItem {
  id: string;
  slug: string;
  label: string;
  emoji?: string | null;
  color_hex: string;
  sort_order: number;
  is_default: boolean;
}

export interface ProjectLabelItem {
  id: string;
  name: string;
  color_hex: string;
  exclusive_group?: string | null;
}

export interface WorkspacePrincipalItem {
  id: string;
  principal_type: 'USER' | 'GROUP' | 'AGENT' | 'SERVICE_PRINCIPAL';
  display_name: string;
  handle?: string | null;
  principal?: string | null;
  email?: string | null;
  avatar_url?: string | null;
}

/**
 * Format and normalize principal handles (KB-P3-AUDIT-08).
 * Strips leading '@' before prepending a single '@', avoiding double '@@alice'.
 */
export function formatPrincipalHandle(
  handle?: string | null,
  principal?: string | null
): string | null {
  const normalized = (handle ?? principal ?? '').replace(/^@+/, '');
  return normalized ? `@${normalized}` : null;
}

export interface TrashedItem {
  id: string;
  key: string;
  kind: string;
  title: string;
  deleted_at: string;
  purge_after: string;
  remaining_days: number;
  capabilities?: string[];
}

export interface DestructiveRequestOut {
  stage: string;
  target: string;
  target_kind: string;
  target_id: string;
  mode: string;
  blast_summary:
    | string
    | {
        issues_count?: number;
        sub_issues_count?: number;
        pages_count?: number;
        stickies_count?: number;
        [key: string]: unknown;
      };
  blast_hash: string;
  confirm_phrase: string;
  confirmation_token: string;
  expires_in_sec: number;
}

export type SettingsGroup = 'standard' | 'security' | 'advanced';

export type SettingsTab =
  | 'general'
  | 'features'
  | 'states'
  | 'priorities'
  | 'labels'
  | 'members'
  | 'roles'
  | 'mcp'
  | 'public-share'
  | 'workflows'
  | 'custom-fields'
  | 'ai-agents'
  | 'trash'
  | 'danger';

export interface SettingsTabMeta {
  readonly id: SettingsTab;
  readonly label: string;
  readonly testId: string;
}

export interface SettingsGroupMeta {
  readonly id: SettingsGroup;
  readonly label: string;
  readonly testId: string;
  readonly defaultTab: SettingsTab;
  readonly tabs: readonly SettingsTabMeta[];
}

export const PROJECT_SETTINGS_GROUPS: readonly [
  SettingsGroupMeta,
  SettingsGroupMeta,
  SettingsGroupMeta,
] = [
  {
    id: 'standard',
    label: 'Standard',
    testId: 'group-standard',
    defaultTab: 'general',
    tabs: [
      { id: 'general', label: 'General', testId: 'tab-general' },
      { id: 'features', label: 'Features', testId: 'tab-features' },
      { id: 'states', label: 'States & WIP', testId: 'tab-states' },
      { id: 'priorities', label: 'Priorities', testId: 'tab-priorities' },
      { id: 'labels', label: 'Labels', testId: 'tab-labels' },
    ],
  },
  {
    id: 'security',
    label: 'Security',
    testId: 'group-security',
    defaultTab: 'members',
    tabs: [
      { id: 'members', label: 'Members & Access', testId: 'tab-members' },
      { id: 'roles', label: 'Roles & Permissions', testId: 'tab-roles' },
      { id: 'mcp', label: 'MCP Keys', testId: 'tab-mcp' },
      { id: 'public-share', label: 'Public Share', testId: 'tab-public-share' },
    ],
  },
  {
    id: 'advanced',
    label: 'Advanced',
    testId: 'group-advanced',
    defaultTab: 'workflows',
    tabs: [
      { id: 'workflows', label: 'Workflow Automation', testId: 'tab-workflows' },
      { id: 'custom-fields', label: 'Custom Fields', testId: 'tab-custom-fields' },
      { id: 'ai-agents', label: 'AI & Agents', testId: 'tab-ai-agents' },
      { id: 'trash', label: 'Trash & Retention', testId: 'tab-trash' },
      { id: 'danger', label: 'Danger Zone', testId: 'tab-danger' },
    ],
  },
] as const;

export function resolveSettingsTab(raw?: string | null): SettingsTab {
  if (!raw) return 'general';
  const clean = raw.trim().toLowerCase();
  if (clean === 'general') return 'general';
  if (clean === 'features' || clean === 'feature-toggles') return 'features';
  if (clean === 'states' || clean === 'states-wip') return 'states';
  if (clean === 'priorities') return 'priorities';
  if (clean === 'labels') return 'labels';
  if (clean === 'members' || clean === 'members-access') return 'members';
  if (clean === 'roles' || clean === 'roles-permissions') return 'roles';
  if (clean === 'mcp' || clean === 'mcp-keys') return 'mcp';
  if (clean === 'public-share' || clean === 'public-shares' || clean === 'sharing') {
    return 'public-share';
  }
  if (clean === 'workflows' || clean === 'workflow-automation' || clean === 'integrations') {
    return 'workflows';
  }
  if (clean === 'custom-fields') return 'custom-fields';
  if (clean === 'ai-agents' || clean === 'ai' || clean === 'agents') return 'ai-agents';
  if (clean === 'trash' || clean === 'trash-retention') return 'trash';
  if (clean === 'danger' || clean === 'danger-zone') return 'danger';
  return 'general';
}

export function getGroupForTab(tab: SettingsTab): SettingsGroup {
  if (tab === 'members' || tab === 'roles' || tab === 'mcp' || tab === 'public-share') {
    return 'security';
  }
  if (
    tab === 'workflows' ||
    tab === 'custom-fields' ||
    tab === 'ai-agents' ||
    tab === 'trash' ||
    tab === 'danger'
  ) {
    return 'advanced';
  }
  return 'standard';
}

export function ProjectSettingsPage(): JSX.Element {
  const { projectKey = 'KAN' } = useParams<{ projectKey: string }>();
  const navigate = useNavigate();
  const queryClient = useContext(QueryClientContext);
  const fallbackQueryClient = useMemo(
    () => (queryClient ? null : new QueryClient({ defaultOptions: { queries: { retry: false } } })),
    [queryClient],
  );

  const renderWithQueryClient = (node: ReactNode): JSX.Element => {
    if (!queryClient && fallbackQueryClient) {
      return <QueryClientProvider client={fallbackQueryClient}>{node}</QueryClientProvider>;
    }
    return <>{node}</>;
  };

  let searchParams: URLSearchParams | null = null;
  let setSearchParams: ((params: URLSearchParams, opts?: { replace?: boolean }) => void) | null = null;
  try {
    const [params, setParams] = useSearchParams();
    searchParams = params;
    setSearchParams = setParams;
  } catch {
    // Graceful fallback when rendered outside RouterProvider
  }

  const rawTab = searchParams?.get('tab');
  const initialTab: SettingsTab = resolveSettingsTab(rawTab);

  const [activeTab, setActiveTab] = useState<SettingsTab>(initialTab);
  const prevRawTabRef = useRef<string | null | undefined>(rawTab);

  useEffect(() => {
    if (rawTab !== prevRawTabRef.current) {
      prevRawTabRef.current = rawTab;
      setActiveTab(resolveSettingsTab(rawTab));
    }
  }, [rawTab]);

  const activeGroup: SettingsGroup = getGroupForTab(activeTab);
  const activeGroupMeta: SettingsGroupMeta =
    activeGroup === 'security'
      ? PROJECT_SETTINGS_GROUPS[1]
      : activeGroup === 'advanced'
        ? PROJECT_SETTINGS_GROUPS[2]
        : PROJECT_SETTINGS_GROUPS[0];
  const [project, setProject] = useState<ProjectDetail | null>(null);
  const [members, setMembers] = useState<ProjectMember[]>([]);
  const [states, setStates] = useState<WorkflowStateItem[]>([]);
  const [priorities, setPriorities] = useState<ProjectPriorityItem[]>([]);
  const [labels, setLabels] = useState<ProjectLabelItem[]>([]);
  const [availableModules, setAvailableModules] = useState<ProjectModuleItem[]>([]);
  const [trashedItems, setTrashedItems] = useState<TrashedItem[]>([]);
  const [principalsList, setPrincipalsList] = useState<WorkspacePrincipalItem[]>([]);
  const [isServerAdmin, setIsServerAdmin] = useState<boolean>(false);
  const [isWorkspaceAdmin, setIsWorkspaceAdmin] = useState<boolean>(false);
  const [activePublicShareCount, setActivePublicShareCount] = useState<number>(0);

  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  const alertRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (errorMessage && alertRef.current && typeof alertRef.current.scrollIntoView === 'function') {
      alertRef.current.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }, [errorMessage]);

  const handleTabSwitch = (tab: SettingsTab): void => {
    setErrorMessage(null);
    setSuccessMessage(null);
    setActiveTab(tab);
    if (searchParams && setSearchParams) {
      const next = new URLSearchParams(searchParams);
      next.set('tab', tab);
      prevRawTabRef.current = tab;
      setSearchParams(next, { replace: true });
    }
  };

  const handleGroupSwitch = (group: SettingsGroup): void => {
    const groupDef: SettingsGroupMeta =
      group === 'security'
        ? PROJECT_SETTINGS_GROUPS[1]
        : group === 'advanced'
          ? PROJECT_SETTINGS_GROUPS[2]
          : PROJECT_SETTINGS_GROUPS[0];
    if (activeGroup !== group) {
      handleTabSwitch(groupDef.defaultTab);
    }
  };

  useEffect(() => {
    if (activeTab === 'custom-fields') {
      void Promise.resolve(ensureSessionCsrfToken()).then((token) => {
        if (token && typeof document !== 'undefined' && !/(?:^|;\s*)(?:__Host-)?kb_csrf=/.test(document.cookie)) {
          document.cookie = `kb_csrf=${encodeURIComponent(token)}; Path=/; SameSite=Lax`;
        }
      });
    }
  }, [activeTab]);

  // General Tab State
  const [name, setName] = useState<string>('');
  const [description, setDescription] = useState<string>('');
  const [modulesEnabled, setModulesEnabled] = useState<boolean>(true);
  const [skipLoadedSeq, setSkipLoadedSeq] = useState<boolean>(false);
  const [isBenchmarkFixture, setIsBenchmarkFixture] = useState<boolean>(false);
  const [defaultModuleIds, setDefaultModuleIds] = useState<string[]>([]);
  const [autoArchiveDays, setAutoArchiveDays] = useState<string>('');
  const [defaultGateTimeoutMs, setDefaultGateTimeoutMs] = useState<string>('');
  const [defaultMaxReworkAttempts, setDefaultMaxReworkAttempts] = useState<string>('3');
  const [iconValue, setIconValue] = useState<EntityIconPickerValue>({
    iconType: 'letters',
    iconEmoji: null,
    previewUrl: null,
  });
  const iconValueRef = useRef<EntityIconPickerValue>(iconValue);
  const [isSaving, setIsSaving] = useState<boolean>(false);

  const updateIconValue = (next: EntityIconPickerValue): void => {
    iconValueRef.current = next;
    setIconValue(next);
  };

  // Workflow States Form State
  const [stateName, setStateName] = useState<string>('');
  const [stateGroup, setStateGroup] = useState<
    'backlog' | 'unstarted' | 'started' | 'completed' | 'cancelled'
  >('started');
  const [stateEmoji, setStateEmoji] = useState<string | null>(null);
  const [stateColor, setStateColor] = useState<string>('#4f46e5');
  const [stateSortOrder, setStateSortOrder] = useState<string>('');
  const [stateIsDefault, setStateIsDefault] = useState<boolean>(false);
  const [stateWipSoft, setStateWipSoft] = useState<string>('');
  const [stateWipHard, setStateWipHard] = useState<string>('');
  const [wipLimitError, setWipLimitError] = useState<string | null>(null);

  // Priorities Form State
  const [prioritySlug, setPrioritySlug] = useState<string>('');
  const [priorityLabel, setPriorityLabel] = useState<string>('');
  const [priorityEmoji, setPriorityEmoji] = useState<string>('🔥');
  const [priorityColor, setPriorityColor] = useState<string>('#dc2626');
  const [prioritySortOrder, setPrioritySortOrder] = useState<string>('');
  const [priorityIsDefault, setPriorityIsDefault] = useState<boolean>(false);

  // Labels Form State
  const [labelName, setLabelName] = useState<string>('');
  const [labelColor, setLabelColor] = useState<string>('#2563eb');
  const [labelExclusiveGroup, setLabelExclusiveGroup] = useState<string>('');

  // Pre-Delete Reverse Audit Modal State (KB-P3-AUDIT-23)
  const [auditModalKind, setAuditModalKind] = useState<'state' | 'label' | null>(null);
  const [auditModalItem, setAuditModalItem] = useState<{ id: string; name: string } | null>(null);

  const invalidateProjectCaches = () => {
    if (!queryClient) return;
    void queryClient.invalidateQueries({ queryKey: qk.project(projectKey) });
    void queryClient.invalidateQueries({ queryKey: ['project-states', projectKey] });
    void queryClient.invalidateQueries({ queryKey: qk.issues(projectKey, {}) });
  };

  // Inline Row Edit State (KB-P3-AUDIT-23)
  const [editingStateId, setEditingStateId] = useState<string | null>(null);
  const [editStateName, setEditStateName] = useState<string>('');
  const [editStateGroup, setEditStateGroup] = useState<
    'backlog' | 'unstarted' | 'started' | 'completed' | 'cancelled'
  >('started');
  const [editStateEmoji, setEditStateEmoji] = useState<string | null>(null);
  const [editStateEmojiTouched, setEditStateEmojiTouched] = useState<boolean>(false);
  const [editStateColor, setEditStateColor] = useState<string>('#4f46e5');
  const [editStateSortOrder, setEditStateSortOrder] = useState<string>('0');
  const [editStateWipSoft, setEditStateWipSoft] = useState<string>('');
  const [editStateWipHard, setEditStateWipHard] = useState<string>('');
  const [editStateIsDefault, setEditStateIsDefault] = useState<boolean>(false);

  const [editingPriorityId, setEditingPriorityId] = useState<string | null>(null);
  const [editPrioritySlug, setEditPrioritySlug] = useState<string>('');
  const [editPriorityLabel, setEditPriorityLabel] = useState<string>('');
  const [editPriorityEmoji, setEditPriorityEmoji] = useState<string>('🔥');
  const [editPriorityColor, setEditPriorityColor] = useState<string>('#dc2626');
  const [editPrioritySortOrder, setEditPrioritySortOrder] = useState<string>('0');
  const [editPriorityIsDefault, setEditPriorityIsDefault] = useState<boolean>(false);

  const [editingLabelId, setEditingLabelId] = useState<string | null>(null);
  const [editLabelName, setEditLabelName] = useState<string>('');
  const [editLabelColor, setEditLabelColor] = useState<string>('#2563eb');
  const [editLabelExclusiveGroup, setEditLabelExclusiveGroup] = useState<string>('');

  // Members Tab State (Principal Picker)
  const [newPrincipalId, setNewPrincipalId] = useState<string>('');
  const [newRole, setNewRole] = useState<'PROJECT_ADMIN' | 'MEMBER' | 'VIEWER'>('MEMBER');
  const [principalSearch, setPrincipalSearch] = useState<string>('');
  const [isPickerOpen, setIsPickerOpen] = useState<boolean>(false);
  const [isAddingMember, setIsAddingMember] = useState<boolean>(false);

  // Trash Tab State
  const [trashKindFilter, setTrashKindFilter] = useState<string>('all');

  // Features Tab State (KAN-602)
  const [workspaceFeatures, setWorkspaceFeatures] = useState<WorkspaceFeatures>(
    DEFAULT_WORKSPACE_FEATURES,
  );
  const [featureOverrides, setFeatureOverrides] = useState<ProjectFeatureOverrides>({});
  const featureOverridesRef = useRef<ProjectFeatureOverrides>({});
  const updateFeatureOverridesState = (next: ProjectFeatureOverrides): void => {
    featureOverridesRef.current = next;
    setFeatureOverrides(next);
  };

  // Danger Zone State
  const [dangerStage, setDangerStage] = useState<'idle' | 'requested' | 'executing'>('idle');
  const [destructiveToken, setDestructiveToken] = useState<DestructiveRequestOut | null>(null);
  const [enteredPhrase, setEnteredPhrase] = useState<string>('');
  const [dangerReason, setDangerReason] = useState<string>('');
  const [dangerError, setDangerError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    async function init(): Promise<void> {
      setIsLoading(true);
      setErrorMessage(null);
      try {
        const projRes = (await apiFetch(
          'GET',
          `/api/v1/projects/${encodeURIComponent(projectKey)}` as never,
        )) as ProjectDetail;
        if (active) {
          setProject(projRes);
          setName(projRes.name);
          setDescription(projRes.description_markdown ?? '');
          setModulesEnabled(projRes.modules_enabled ?? true);
          updateFeatureOverridesState(
            normalizeProjectOverrides(projRes.feature_overrides),
          );
          setSkipLoadedSeq(projRes.skip_loaded_sequence_numbers ?? false);
          setIsBenchmarkFixture(projRes.is_benchmark_fixture ?? false);
          setDefaultModuleIds(projRes.default_module_ids ?? []);
          setAutoArchiveDays(
            projRes.auto_archive_days !== null && projRes.auto_archive_days !== undefined
              ? String(projRes.auto_archive_days)
              : '',
          );
          setDefaultGateTimeoutMs(
            projRes.default_gate_timeout_ms !== null && projRes.default_gate_timeout_ms !== undefined
              ? String(projRes.default_gate_timeout_ms)
              : '',
          );
          setDefaultMaxReworkAttempts(
            projRes.default_max_rework_attempts !== null && projRes.default_max_rework_attempts !== undefined
              ? String(projRes.default_max_rework_attempts)
              : '3',
          );
          updateIconValue({
            iconType: projRes.icon_type ?? 'letters',
            iconEmoji: projRes.icon_emoji ?? null,
            previewUrl: projRes.icon_url ?? null,
          });
        }

        // Load workspace features so Standard -> Features displays exact Inherit (On/Off) defaults
        try {
          const wsRes: unknown = await apiFetch('GET', '/api/v1/workspaces' as never);
          if (active) {
            const rawList = Array.isArray(wsRes)
              ? wsRes
              : wsRes && typeof wsRes === 'object' && 'items' in wsRes && Array.isArray((wsRes as { items: unknown[] }).items)
                ? (wsRes as { items: unknown[] }).items
                : [];
            const typedList = rawList as {
              id?: string;
              is_current?: boolean;
              features?: Partial<Record<string, unknown>> | null;
            }[];
            const matchedWs =
              (projRes.workspace_id
                ? typedList.find((w) => w.id === projRes.workspace_id)
                : undefined) ??
              typedList.find((w) => w.is_current) ??
              typedList[0];
            if (matchedWs?.features) {
              setWorkspaceFeatures(normalizeWorkspaceFeatures(matchedWs.features));
            }
          }
        } catch {
          // Ignore in offline/unmocked tests
        }

        // Load project members
        try {
          const memRes: unknown = await apiFetch(
            'GET',
            `/api/v1/projects/${encodeURIComponent(projectKey)}/members` as never,
          );
          if (active) {
            if (Array.isArray(memRes)) {
              setMembers(memRes as ProjectMember[]);
            } else if (
              memRes &&
              typeof memRes === 'object' &&
              'items' in memRes &&
              Array.isArray((memRes as { items: unknown[] }).items)
            ) {
              setMembers((memRes as { items: ProjectMember[] }).items);
            }
          }
        } catch {
          // Ignore
        }

        // Load workflow states
        try {
          const statesRes: unknown = await apiFetch(
            'GET',
            `/api/v1/projects/${encodeURIComponent(projectKey)}/states` as never,
          );
          if (active && Array.isArray(statesRes)) {
            setStates(statesRes as WorkflowStateItem[]);
          }
        } catch {
          // Ignore
        }

        // Load priorities
        try {
          const prioRes: unknown = await apiFetch(
            'GET',
            `/api/v1/projects/${encodeURIComponent(projectKey)}/priorities` as never,
          );
          if (active && Array.isArray(prioRes)) {
            setPriorities(prioRes as ProjectPriorityItem[]);
          }
        } catch {
          // Ignore
        }

        // Load labels
        try {
          const labelRes: unknown = await apiFetch(
            'GET',
            `/api/v1/projects/${encodeURIComponent(projectKey)}/labels` as never,
          );
          if (active && Array.isArray(labelRes)) {
            setLabels(labelRes as ProjectLabelItem[]);
          }
        } catch {
          // Ignore
        }

        // Load modules
        if (projRes.modules_enabled !== false) {
          try {
            const modRes: unknown = await apiFetch(
              'GET',
              `/api/v1/projects/${encodeURIComponent(projectKey)}/modules` as never,
            );
            if (active && Array.isArray(modRes)) {
              setAvailableModules(modRes as ProjectModuleItem[]);
            }
          } catch {
            // Ignore
          }
        }

        // Load principals for picker
        try {
          const pRes: unknown = await apiFetch('GET', '/api/v1/admin/principals?limit=100' as never);
          if (active) {
            if (Array.isArray(pRes)) {
              setPrincipalsList(pRes as WorkspacePrincipalItem[]);
            } else if (
              pRes &&
              typeof pRes === 'object' &&
              'items' in pRes &&
              Array.isArray((pRes as { items: unknown[] }).items)
            ) {
              setPrincipalsList((pRes as { items: WorkspacePrincipalItem[] }).items);
            }
          }
        } catch {
          // Ignore
        }

        // Check if server or workspace admin
        try {
          const userRes = (await apiFetch('GET', '/api/v1/auth/me' as never)) as {
            is_server_admin?: boolean;
            is_workspace_admin?: boolean;
            workspace_role?: string | null;
          };
          if (active) {
            setIsServerAdmin(Boolean(userRes.is_server_admin));
            setIsWorkspaceAdmin(
              Boolean(userRes.is_workspace_admin) || userRes.workspace_role === 'WORKSPACE_ADMIN',
            );
          }
        } catch {
          // Ignore
        }

        // Load active public share count for live badge
        try {
          const sharesRes = (await apiFetch(
            'GET',
            `/api/v1/projects/${encodeURIComponent(projectKey)}/public-shares?include_revoked=false` as never,
          )) as Partial<PublicShareAdminListResponse> | null;
          if (active && sharesRes && typeof sharesRes.active_count === 'number') {
            setActivePublicShareCount(sharesRes.active_count);
          }
        } catch {
          // Ignore when unauthorized or unmocked in unit tests
        }

        // Load trash items
        try {
          const trashRes: unknown = await apiFetch(
            'GET',
            `/api/v1/projects/${encodeURIComponent(projectKey)}/trash-items` as never,
          );
          if (
            active &&
            trashRes &&
            typeof trashRes === 'object' &&
            'items' in trashRes &&
            Array.isArray((trashRes as { items: unknown[] }).items)
          ) {
            setTrashedItems((trashRes as { items: TrashedItem[] }).items);
          }
        } catch {
          // Fallback to /trash endpoint
          try {
            const fallbackTrash: unknown = await apiFetch(
              'GET',
              `/api/v1/projects/${encodeURIComponent(projectKey)}/trash` as never,
            );
            if (
              active &&
              fallbackTrash &&
              typeof fallbackTrash === 'object' &&
              'items' in fallbackTrash &&
              Array.isArray((fallbackTrash as { items: unknown[] }).items)
            ) {
              const mapped: TrashedItem[] = (
                fallbackTrash as {
                  items: {
                    id: string;
                    key: string;
                    summary?: string;
                    title?: string;
                    deleted_at: string;
                    purge_after: string;
                  }[];
                }
              ).items.map((i) => {
                const rem = Math.max(
                  0,
                  Math.ceil((new Date(i.purge_after).getTime() - Date.now()) / (1000 * 60 * 60 * 24)),
                );
                return {
                  id: i.id,
                  key: i.key,
                  kind: 'issue',
                  title: i.summary ?? i.title ?? i.key,
                  deleted_at: i.deleted_at,
                  purge_after: i.purge_after,
                  remaining_days: rem,
                };
              });
              setTrashedItems(mapped);
            }
          } catch {
            // Ignore
          }
        }
      } catch (err: unknown) {
        /* v8 ignore next */
        if (!active || isAal2StepUpCancelled(err)) return;
        const errObj = err as { message?: string };
        setErrorMessage(errObj.message ?? 'Failed to load project settings.');
      } finally {
        if (active) setIsLoading(false);
      }
    }
    void init();
    return () => {
      active = false;
    };
  }, [projectKey]);

  // General Tab Save
  const handleSaveGeneral = (e: SyntheticEvent) => {
    e.preventDefault();
    void (async () => {
      setIsSaving(true);
      setErrorMessage(null);
      setSuccessMessage(null);
      try {
        const csrf = await ensureSessionCsrfToken();
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (csrf) headers['X-CSRF-Token'] = csrf;

        let parsedTimeout: number | null = null;
        if (defaultGateTimeoutMs.trim()) {
          const parsed = parseInt(defaultGateTimeoutMs.trim(), 10);
          if (Number.isNaN(parsed) || parsed < 1000 || parsed > 3600000) {
            setErrorMessage('Default gate timeout must be between 1,000 and 3,600,000 ms (up to 60 minutes).');
            setIsSaving(false);
            return;
          }
          parsedTimeout = parsed;
        }

        let parsedMaxRework = 3;
        if (defaultMaxReworkAttempts.trim()) {
          const parsed = parseInt(defaultMaxReworkAttempts.trim(), 10);
          if (Number.isNaN(parsed) || parsed < 0 || parsed > 20) {
            setErrorMessage('Max consecutive gate rejections must be between 0 (Disabled) and 20.');
            setIsSaving(false);
            return;
          }
          parsedMaxRework = parsed;
        }

        const payload = {
          name: name.trim(),
          description_markdown: description,
          modules_enabled: modulesEnabled,
          skip_loaded_sequence_numbers: skipLoadedSeq,
          is_benchmark_fixture: isBenchmarkFixture,
          auto_archive_days: autoArchiveDays ? parseInt(autoArchiveDays, 10) : null,
          default_gate_timeout_ms: parsedTimeout,
          default_max_rework_attempts: parsedMaxRework,
        };

        const updated = (await apiFetch(
          'PATCH',
          `/api/v1/projects/${encodeURIComponent(projectKey)}` as never,
          {
            headers,
            body: JSON.stringify(payload),
          },
        )) as ProjectDetail;

        if (modulesEnabled && defaultModuleIds.length > 0) {
          try {
            await apiFetch(
              'PUT',
              `/api/v1/projects/${encodeURIComponent(projectKey)}/module-defaults` as never,
              {
                headers,
                body: JSON.stringify({ module_ids: defaultModuleIds }),
              },
            );
          } catch {
            // Optional/unmocked in some unit tests
          }
        }

        setProject(updated);
        if (updated.feature_overrides) {
          updateFeatureOverridesState(normalizeProjectOverrides(updated.feature_overrides));
        }
        if (queryClient) {
          queryClient.setQueryData(['project', projectKey], (prev: unknown) => {
            if (prev && typeof prev === 'object') {
              return { ...prev, ...updated };
            }
            return updated;
          });
          await queryClient.invalidateQueries({ queryKey: ['project', projectKey] });
          await queryClient.invalidateQueries({ queryKey: ['projects'] });
        }
        if (typeof window !== 'undefined') {
          window.dispatchEvent(new CustomEvent('kb:project-updated', { detail: updated }));
        }
        setSuccessMessage('Project settings saved successfully.');
      } catch (err: unknown) {
        /* v8 ignore next */
        if (isAal2StepUpCancelled(err)) return;
        const errObj = err as { message?: string };
        setErrorMessage(errObj.message ?? 'Failed to update project settings.');
      } finally {
        setIsSaving(false);
      }
    })();
  };

  const broadcastProjectUpdated = (updated: ProjectDetail): void => {
    if (queryClient) {
      queryClient.setQueryData(qk.project(projectKey), (prev: unknown) => {
        if (prev && typeof prev === 'object') {
          return { ...prev, ...updated };
        }
        return updated;
      });
      void queryClient.invalidateQueries({ queryKey: qk.project(projectKey) });
      void queryClient.invalidateQueries({ queryKey: qk.projects() });
    }
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('kb:project-updated', { detail: updated }));
    }
  };

  const persistProjectFeatureOverrides = async (
    nextOverrides: ProjectFeatureOverrides,
    prevOverrides?: ProjectFeatureOverrides,
  ): Promise<void> => {
    setIsSaving(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      const csrf = await ensureSessionCsrfToken();
      const headers: Record<string, string> = { 'Content-Type': 'application/json' };
      if (csrf) headers['X-CSRF-Token'] = csrf;

      const patchMap: Record<string, boolean | null> = {};
      for (const key of PROJECT_FEATURE_KEYS) {
        patchMap[key] = typeof nextOverrides[key] === 'boolean' ? nextOverrides[key] : null;
      }

      const updated = (await apiFetch(
        'PATCH',
        `/api/v1/projects/${encodeURIComponent(projectKey)}` as never,
        {
          headers,
          body: JSON.stringify({ feature_overrides: patchMap }),
        },
      )) as ProjectDetail;

      setProject(updated);
      if (typeof updated.modules_enabled === 'boolean') {
        setModulesEnabled(updated.modules_enabled);
      }
      if (updated.feature_overrides) {
        updateFeatureOverridesState(normalizeProjectOverrides(updated.feature_overrides));
      }
      broadcastProjectUpdated(updated);
      setSuccessMessage('Project feature overrides saved successfully.');
    } catch (err: unknown) {
      if (prevOverrides) {
        updateFeatureOverridesState(prevOverrides);
      }
      if (isAal2StepUpCancelled(err)) return;
      const errObj = err as { message?: string; detail?: string };
      setErrorMessage(errObj.detail ?? errObj.message ?? 'Failed to update project features.');
    } finally {
      setIsSaving(false);
    }
  };

  const handleSetProjectFeatureTriState = (
    key: ProjectFeatureKey,
    nextState: ProjectFeatureTriState,
  ): void => {
    const prev = featureOverridesRef.current;
    const next = applyProjectFeatureTriState(prev, key, nextState);
    updateFeatureOverridesState(next);
    void persistProjectFeatureOverrides(next, prev);
  };

  const handleProjectFeatureRadioKeyDown = (
    e: React.KeyboardEvent<HTMLButtonElement>,
    key: ProjectFeatureKey,
    currentState: ProjectFeatureTriState,
  ): void => {
    const orderedStates: readonly ProjectFeatureTriState[] = ['inherit', 'enabled', 'disabled'];
    let delta = 0;
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
      delta = 1;
    } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
      delta = 2;
    } else {
      return;
    }
    e.preventDefault();
    const nextIdx = (orderedStates.indexOf(currentState) + delta) % 3;
    const nextState = orderedStates[nextIdx] ?? 'inherit';
    handleSetProjectFeatureTriState(key, nextState);
    const nextBtn = e.currentTarget.parentElement?.querySelector<HTMLButtonElement>(
      `[data-testid="project-feature-${key}-${nextState}"]`,
    );
    nextBtn?.focus();
  };

  const handleSaveProjectFeatures = (e: SyntheticEvent): void => {
    e.preventDefault();
    void persistProjectFeatureOverrides(featureOverridesRef.current);
  };

  const canMutateProject = (): boolean =>
    project?.is_project_admin === true ||
    project?.capabilities?.includes('ADMIN') === true ||
    project?.capabilities?.includes('PROJECT_ADMIN') === true;

  const handleProjectIconChange = async (next: EntityIconPickerValue): Promise<void> => {
    if (!canMutateProject()) return;
    const prev = iconValueRef.current;

    if (next.iconType === 'image') {
      updateIconValue(next);
      return;
    }

    if (prev.iconType !== 'emoji' && next.iconType === 'letters') {
      updateIconValue(next);
      return;
    }

    if (next.iconType === 'emoji' && !next.iconEmoji) {
      return;
    }

    updateIconValue(next);
    setErrorMessage(null);
    setSuccessMessage(null);

    try {
      const csrf = await ensureSessionCsrfToken();
      const headers: Record<string, string> = { 'Content-Type': 'application/json' };
      if (csrf) {
        headers['X-CSRF-Token'] = csrf;
      }
      const updated = (await apiFetch(
        'PATCH',
        `/api/v1/projects/${encodeURIComponent(projectKey)}` as never,
        {
          headers,
          body: JSON.stringify({
            icon_type: next.iconType,
            icon_emoji: next.iconType === 'emoji' ? next.iconEmoji : null,
          }),
        },
      )) as ProjectDetail;

      setProject(updated);
      updateIconValue({
        iconType: updated.icon_type ?? next.iconType,
        iconEmoji: updated.icon_emoji ?? (next.iconType === 'emoji' ? next.iconEmoji : null),
        previewUrl: updated.icon_url ?? null,
      });
      setSuccessMessage('Project icon updated successfully.');
      broadcastProjectUpdated(updated);
    } catch (err: unknown) {
      updateIconValue(prev);
      if (isAal2StepUpCancelled(err)) return;
      const errObj = err as { message?: string; detail?: string };
      setErrorMessage(errObj.detail ?? errObj.message ?? 'Failed to update project icon.');
    }
  };

  const handleProjectIconUpload = async (
    file: Blob | File,
    filename: string,
  ): Promise<string | undefined> => {
    if (!canMutateProject()) return undefined;
    const prev = iconValueRef.current;
    setErrorMessage(null);
    setSuccessMessage(null);

    try {
      const csrf = await ensureSessionCsrfToken();
      const formData = new FormData();
      formData.append('file', file, filename);
      const updated = (await apiFetch(
        'PUT',
        `/api/v1/projects/${encodeURIComponent(projectKey)}/icon` as never,
        {
          headers: csrf ? { 'X-CSRF-Token': csrf } : undefined,
          body: formData,
        },
      )) as ProjectDetail;

      setProject(updated);
      updateIconValue({
        iconType: updated.icon_type ?? 'image',
        iconEmoji: null,
        previewUrl: updated.icon_url ?? null,
      });
      setSuccessMessage('Project icon uploaded successfully.');
      broadcastProjectUpdated(updated);
      return updated.icon_url ?? undefined;
    } catch (err: unknown) {
      updateIconValue(prev);
      if (isAal2StepUpCancelled(err)) return undefined;
      throw err;
    }
  };

  const handleProjectIconReset = async (): Promise<void> => {
    if (!canMutateProject()) return;
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      const csrf = await ensureSessionCsrfToken();
      const updated = (await apiFetch(
        'DELETE',
        `/api/v1/projects/${encodeURIComponent(projectKey)}/icon` as never,
        { headers: csrf ? { 'X-CSRF-Token': csrf } : undefined },
      )) as ProjectDetail;

      setProject(updated);
      updateIconValue({
        iconType: 'letters',
        iconEmoji: null,
        previewUrl: null,
      });
      setSuccessMessage('Project icon reset to letters.');
      broadcastProjectUpdated(updated);
    } catch (err: unknown) {
      if (isAal2StepUpCancelled(err)) return;
      throw err;
    }
  };

  // Workflow States Handlers
  const handleCreateState = (e: SyntheticEvent) => {
    e.preventDefault();
    if (!stateName.trim()) return;

    const parsedSoft = parseOptionalWipLimit(stateWipSoft);
    const parsedHard = parseOptionalWipLimit(stateWipHard);
    if (parsedSoft !== null && parsedHard !== null && parsedSoft > parsedHard) {
      setWipLimitError('Soft WIP limit cannot exceed Hard WIP limit');
      return;
    }
    setWipLimitError(null);

    void (async () => {
      setErrorMessage(null);
      setSuccessMessage(null);
      try {
        const csrf = await ensureSessionCsrfToken();
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (csrf) headers['X-CSRF-Token'] = csrf;

        const normalizedEmoji = stateEmoji && stateEmoji.trim().length > 0 ? stateEmoji.trim() : null;
        const resolvedSortOrder =
          stateSortOrder.trim() !== ''
            ? parseInt(stateSortOrder, 10) || 0
            : computeNextSortOrder(states);

        const payload = {
          name: stateName.trim(),
          group: stateGroup,
          ...(normalizedEmoji !== null ? { emoji: normalizedEmoji } : {}),
          color_hex: stateColor.trim(),
          sort_order: resolvedSortOrder,
          is_default: stateIsDefault,
          wip_soft_limit: parsedSoft,
          wip_hard_limit: parsedHard,
        };

        const created = (await apiFetch(
          'POST',
          `/api/v1/projects/${encodeURIComponent(projectKey)}/states` as never,
          {
            headers,
            body: JSON.stringify(payload),
          },
        )) as WorkflowStateItem;

        setStates((prev) => [...prev, created]);
        setStateName('');
        setStateEmoji(null);
        setStateSortOrder('');
        setStateWipSoft('');
        setStateWipHard('');
        setSuccessMessage(`Workflow state "${created.name}" created.`);
        invalidateProjectCaches();
      } catch (err: unknown) {
        /* v8 ignore next */
        if (isAal2StepUpCancelled(err)) return;
        const errObj = err as { message?: string; detail?: string; code?: string };
        const rawCode = err instanceof ApiProblem ? err.code : (errObj.code ?? '');
        const rawMsg =
          err instanceof ApiProblem
            ? (err.detail ?? err.message)
            : (errObj.detail ?? errObj.message ?? '');
        if (
          rawCode === 'STATE_NAME_TAKEN' ||
          rawCode.includes('STATE_NAME_TAKEN') ||
          rawMsg.includes('STATE_NAME_TAKEN') ||
          rawMsg.includes('already exists') ||
          rawMsg.includes('unique')
        ) {
          setErrorMessage('A workflow state with this name already exists in this project.');
        } else {
          setErrorMessage(rawMsg || 'Failed to create workflow state.');
        }
      }
    })();
  };

  const handleReorderState = (stateId: string, direction: 'up' | 'down') => {
    const idx = states.findIndex((s) => s.id === stateId);
    const targetIdx = direction === 'up' ? idx - 1 : idx + 1;
    /* v8 ignore next */
    if (idx < 0 || targetIdx < 0 || targetIdx >= states.length) return;

    const current = states[idx];
    const target = states[targetIdx];
    /* v8 ignore next */
    if (!current || !target) return;

    let newCurrentOrder = target.sort_order;
    const newTargetOrder = current.sort_order;
    if (newCurrentOrder === newTargetOrder) {
      if (direction === 'up') {
        newCurrentOrder = target.sort_order - 1;
      } else {
        newCurrentOrder = target.sort_order + 1;
      }
    }

    void (async () => {
      try {
        setErrorMessage(null);
        setSuccessMessage(null);
        const csrf = await ensureSessionCsrfToken();
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (csrf) headers['X-CSRF-Token'] = csrf;

        await Promise.all([
          apiFetch(
            'PATCH',
            `/api/v1/projects/${encodeURIComponent(projectKey)}/states/${encodeURIComponent(stateId)}` as never,
            {
              headers,
              body: JSON.stringify({ sort_order: newCurrentOrder }),
            },
          ),
          apiFetch(
            'PATCH',
            `/api/v1/projects/${encodeURIComponent(projectKey)}/states/${encodeURIComponent(target.id)}` as never,
            {
              headers,
              body: JSON.stringify({ sort_order: newTargetOrder }),
            },
          ),
        ]);

        setStates((prev) => {
          const next = [...prev];
          const c = next[idx];
          const t = next[targetIdx];
          if (c && t) {
            next[idx] = { ...c, sort_order: newCurrentOrder };
            next[targetIdx] = { ...t, sort_order: newTargetOrder };
          }
          return next.sort((a, b) => a.sort_order - b.sort_order);
        });

        invalidateProjectCaches();
      } catch (err: unknown) {
        /* v8 ignore next */
        if (isAal2StepUpCancelled(err)) return;
        const errObj = err as { message?: string; detail?: string; code?: string };
        const rawMsg =
          err instanceof ApiProblem
            ? (err.detail ?? err.message)
            : (errObj.detail ?? errObj.message);
        setErrorMessage(rawMsg ?? errObj.message ?? 'Failed to reorder state.');
      }
    })();
  };

  const handleDeleteState = (stateId: string) => {
    const st = states.find((s) => s.id === stateId);
    if (st) {
      setAuditModalKind('state');
      setAuditModalItem({ id: st.id, name: st.name });
    }
  };

  const handleStartEditState = (st: WorkflowStateItem) => {
    setEditingStateId(st.id);
    setEditStateName(st.name);
    setEditStateGroup(st.group);
    setEditStateEmoji(st.emoji ?? null);
    setEditStateEmojiTouched(false);
    setEditStateColor(st.color_hex || '#4f46e5');
    setEditStateSortOrder(String(st.sort_order));
    setEditStateWipSoft(st.wip_soft_limit != null ? String(st.wip_soft_limit) : '');
    setEditStateWipHard(st.wip_hard_limit != null ? String(st.wip_hard_limit) : '');
    setEditStateIsDefault(st.is_default);
  };

  const handleSaveStateEdit = (stateId: string) => {
    const trimmedName = editStateName.trim();
    if (!trimmedName) {
      setErrorMessage('Workflow state name is required.');
      return;
    }
    if (trimmedName.length > 64) {
      setErrorMessage('Workflow state name cannot exceed 64 characters.');
      return;
    }

    const parsedEditSoft = parseOptionalWipLimit(editStateWipSoft);
    const parsedEditHard = parseOptionalWipLimit(editStateWipHard);
    if (parsedEditSoft !== null && parsedEditHard !== null && parsedEditSoft > parsedEditHard) {
      setErrorMessage('Soft WIP limit cannot exceed Hard WIP limit');
      return;
    }

    void (async () => {
      setErrorMessage(null);
      setSuccessMessage(null);
      try {
        const csrf = await ensureSessionCsrfToken();
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (csrf) headers['X-CSRF-Token'] = csrf;

        const normalizedEditEmoji =
          editStateEmoji && editStateEmoji.trim().length > 0 ? editStateEmoji.trim() : null;

        const payload = {
          name: trimmedName,
          group: editStateGroup,
          ...(editStateEmojiTouched || normalizedEditEmoji !== null
            ? { emoji: normalizedEditEmoji }
            : {}),
          color_hex: editStateColor.trim(),
          sort_order: parseInt(editStateSortOrder, 10) || 0,
          wip_soft_limit: parsedEditSoft,
          wip_hard_limit: parsedEditHard,
          is_default: editStateIsDefault,
        };

        const updated = (await apiFetch(
          'PATCH',
          `/api/v1/projects/${encodeURIComponent(projectKey)}/states/${encodeURIComponent(stateId)}` as never,
          {
            headers,
            body: JSON.stringify(payload),
          },
        )) as WorkflowStateItem;

        setStates((prev) =>
          prev.map((s) => {
            if (s.id === stateId) {
              return { ...s, ...updated };
            }
            if (updated.is_default) {
              return { ...s, is_default: false };
            }
            return s;
          }),
        );
        setEditingStateId(null);
        setEditStateEmojiTouched(false);
        setSuccessMessage(`Workflow state "${updated.name}" updated.`);
        invalidateProjectCaches();
      } catch (err: unknown) {
        /* v8 ignore next */
        if (isAal2StepUpCancelled(err)) return;
        const errObj = err as { message?: string; detail?: string; code?: string };
        const rawCode = err instanceof ApiProblem ? err.code : (errObj.code ?? '');
        const rawMsg =
          err instanceof ApiProblem
            ? (err.detail ?? err.message)
            : (errObj.detail ?? errObj.message ?? '');
        if (
          rawCode === 'STATE_NAME_TAKEN' ||
          rawCode.includes('STATE_NAME_TAKEN') ||
          rawMsg.includes('STATE_NAME_TAKEN') ||
          rawMsg.includes('already exists') ||
          rawMsg.includes('unique')
        ) {
          setErrorMessage('A workflow state with this name already exists in this project.');
        } else if (
          rawCode === 'LAST_STATE_IN_GROUP' ||
          rawCode.includes('LAST_STATE_IN_GROUP') ||
          rawMsg.includes('LAST_STATE_IN_GROUP')
        ) {
          setErrorMessage('Cannot move the last remaining state out of this lifecycle group.');
        } else if (
          rawCode === 'DEFAULT_STATE_REQUIRED' ||
          rawCode.includes('DEFAULT_STATE_REQUIRED') ||
          rawMsg.includes('DEFAULT_STATE_REQUIRED')
        ) {
          setErrorMessage(
            'A default state is required. Designate another default state before removing this one.',
          );
        } else {
          setErrorMessage(rawMsg || 'Failed to update workflow state.');
        }
      }
    })();
  };

  // Priorities Handlers
  const handleCreatePriority = (e: SyntheticEvent) => {
    e.preventDefault();
    if (!prioritySlug.trim() || !priorityLabel.trim()) return;

    void (async () => {
      setErrorMessage(null);
      setSuccessMessage(null);
      try {
        const csrf = await ensureSessionCsrfToken();
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (csrf) headers['X-CSRF-Token'] = csrf;

        const resolvedPriorityOrder =
          prioritySortOrder.trim() !== ''
            ? parseInt(prioritySortOrder, 10) || 0
            : computeNextSortOrder(priorities);

        const payload = {
          slug: prioritySlug.trim(),
          label: priorityLabel.trim(),
          emoji: priorityEmoji.trim() || null,
          color_hex: priorityColor.trim(),
          sort_order: resolvedPriorityOrder,
          is_default: priorityIsDefault,
        };

        const created = (await apiFetch(
          'POST',
          `/api/v1/projects/${encodeURIComponent(projectKey)}/priorities` as never,
          {
            headers,
            body: JSON.stringify(payload),
          },
        )) as ProjectPriorityItem;

        setPriorities((prev) => [...prev, created]);
        setPrioritySlug('');
        setPriorityLabel('');
        setPrioritySortOrder('');
        setSuccessMessage(`Priority "${created.label}" created.`);
        invalidateProjectCaches();
      } catch (err: unknown) {
        /* v8 ignore next */
        if (isAal2StepUpCancelled(err)) return;
        const errObj = err as { message?: string };
        setErrorMessage(errObj.message ?? 'Failed to create priority.');
      }
    })();
  };

  const handleDeletePriority = (priorityId: string) => {
    void (async () => {
      setErrorMessage(null);
      try {
        const csrf = await ensureSessionCsrfToken();
        const headers: Record<string, string> = {};
        if (csrf) headers['X-CSRF-Token'] = csrf;

        await apiFetch(
          'DELETE',
          `/api/v1/projects/${encodeURIComponent(projectKey)}/priorities/${encodeURIComponent(priorityId)}` as never,
          { headers },
        );
        setPriorities((prev) => prev.filter((p) => p.id !== priorityId));
        setSuccessMessage('Priority deleted.');
        invalidateProjectCaches();
      } catch (err: unknown) {
        /* v8 ignore next */
        if (isAal2StepUpCancelled(err)) return;
        const errObj = err as { message?: string };
        setErrorMessage(errObj.message ?? 'Failed to delete priority.');
      }
    })();
  };

  const handleStartEditPriority = (p: ProjectPriorityItem) => {
    setEditingPriorityId(p.id);
    setEditPrioritySlug(p.slug);
    setEditPriorityLabel(p.label);
    setEditPriorityEmoji(p.emoji ?? '');
    setEditPriorityColor(p.color_hex || '#dc2626');
    setEditPrioritySortOrder(String(p.sort_order));
    setEditPriorityIsDefault(p.is_default);
  };

  const handleSavePriorityEdit = (priorityId: string) => {
    if (!editPriorityLabel.trim() || !editPrioritySlug.trim()) return;

    void (async () => {
      setErrorMessage(null);
      setSuccessMessage(null);
      try {
        const csrf = await ensureSessionCsrfToken();
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (csrf) headers['X-CSRF-Token'] = csrf;

        const payload = {
          slug: editPrioritySlug.trim(),
          label: editPriorityLabel.trim(),
          emoji: editPriorityEmoji.trim() || null,
          color_hex: editPriorityColor.trim(),
          sort_order: parseInt(editPrioritySortOrder, 10) || 0,
          is_default: editPriorityIsDefault,
        };

        const updated = (await apiFetch(
          'PATCH',
          `/api/v1/projects/${encodeURIComponent(projectKey)}/priorities/${encodeURIComponent(priorityId)}` as never,
          {
            headers,
            body: JSON.stringify(payload),
          },
        )) as ProjectPriorityItem;

        setPriorities((prev) =>
          prev.map((p) => {
            if (p.id === priorityId) {
              return { ...p, ...updated };
            }
            if (updated.is_default) {
              return { ...p, is_default: false };
            }
            return p;
          }),
        );
        setEditingPriorityId(null);
        setSuccessMessage(`Priority "${updated.label}" updated.`);
        invalidateProjectCaches();
      } catch (err: unknown) {
        /* v8 ignore next */
        if (isAal2StepUpCancelled(err)) return;
        const errObj = err as { message?: string };
        setErrorMessage(errObj.message ?? 'Failed to update priority.');
      }
    })();
  };

  // Labels Handlers
  const handleCreateLabel = (e: SyntheticEvent) => {
    e.preventDefault();
    if (!labelName.trim()) return;

    void (async () => {
      setErrorMessage(null);
      setSuccessMessage(null);
      try {
        const csrf = await ensureSessionCsrfToken();
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (csrf) headers['X-CSRF-Token'] = csrf;

        const payload = {
          name: labelName.trim(),
          color_hex: labelColor.trim(),
          exclusive_group: labelExclusiveGroup.trim() || null,
        };

        const created = (await apiFetch(
          'POST',
          `/api/v1/projects/${encodeURIComponent(projectKey)}/labels` as never,
          {
            headers,
            body: JSON.stringify(payload),
          },
        )) as ProjectLabelItem;

        setLabels((prev) => [...prev, created]);
        setLabelName('');
        setLabelExclusiveGroup('');
        setSuccessMessage(`Label "${created.name}" created.`);
        invalidateProjectCaches();
      } catch (err: unknown) {
        /* v8 ignore next */
        if (isAal2StepUpCancelled(err)) return;
        const errObj = err as { message?: string };
        setErrorMessage(errObj.message ?? 'Failed to create label.');
      }
    })();
  };

  const handleDeleteLabel = (labelId: string) => {
    const lbl = labels.find((l) => l.id === labelId);
    if (lbl) {
      setAuditModalKind('label');
      setAuditModalItem({ id: lbl.id, name: lbl.name });
    }
  };

  const handleStartEditLabel = (lbl: ProjectLabelItem) => {
    setEditingLabelId(lbl.id);
    setEditLabelName(lbl.name);
    setEditLabelColor(lbl.color_hex || '#2563eb');
    setEditLabelExclusiveGroup(lbl.exclusive_group ?? '');
  };

  const handleSaveLabelEdit = (labelId: string) => {
    if (!editLabelName.trim()) return;

    void (async () => {
      setErrorMessage(null);
      setSuccessMessage(null);
      try {
        const csrf = await ensureSessionCsrfToken();
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (csrf) headers['X-CSRF-Token'] = csrf;

        const payload = {
          name: editLabelName.trim(),
          color_hex: editLabelColor.trim(),
          exclusive_group: editLabelExclusiveGroup.trim() || null,
        };

        const updated = (await apiFetch(
          'PATCH',
          `/api/v1/projects/${encodeURIComponent(projectKey)}/labels/${encodeURIComponent(labelId)}` as never,
          {
            headers,
            body: JSON.stringify(payload),
          },
        )) as ProjectLabelItem;

        setLabels((prev) => prev.map((l) => (l.id === labelId ? { ...l, ...updated } : l)));
        setEditingLabelId(null);
        setSuccessMessage(`Label "${updated.name}" updated.`);
        invalidateProjectCaches();
      } catch (err: unknown) {
        /* v8 ignore next */
        if (isAal2StepUpCancelled(err)) return;
        const errObj = err as { message?: string };
        setErrorMessage(errObj.message ?? 'Failed to update label.');
      }
    })();
  };

  const handleConfirmedDelete = async (replacementId?: string, migrateHooks?: boolean) => {
    if (!auditModalItem || !auditModalKind) return;
    setErrorMessage(null);
    try {
      const csrf = await ensureSessionCsrfToken();
      const headers: Record<string, string> = {};
      if (csrf) headers['X-CSRF-Token'] = csrf;

      if (auditModalKind === 'state') {
        const params = new URLSearchParams();
        if (replacementId) {
          params.set('replacement_state_id', replacementId);
        }
        if (migrateHooks !== undefined) {
          params.set('migrate_hooks', String(migrateHooks));
        }
        const qs = params.toString() ? `?${params.toString()}` : '';
        await apiFetch(
          'DELETE',
          `/api/v1/projects/${encodeURIComponent(projectKey)}/states/${encodeURIComponent(auditModalItem.id)}${qs}` as never,
          { headers },
        );
        setStates((prev) => prev.filter((s) => s.id !== auditModalItem.id));
        setSuccessMessage('Workflow state deleted.');
        invalidateProjectCaches();
      } else {
        const params = new URLSearchParams();
        if (replacementId) {
          params.set('replacement_label_id', replacementId);
        }
        const qs = params.toString() ? `?${params.toString()}` : '';
        await apiFetch(
          'DELETE',
          `/api/v1/projects/${encodeURIComponent(projectKey)}/labels/${encodeURIComponent(auditModalItem.id)}${qs}` as never,
          { headers },
        );
        setLabels((prev) => prev.filter((l) => l.id !== auditModalItem.id));
        setSuccessMessage('Label deleted.');
        invalidateProjectCaches();
      }
    } catch (err: unknown) {
      /* v8 ignore next */
      if (isAal2StepUpCancelled(err)) return;
      const errObj = err as { message?: string };
      const fallbackMsg =
        auditModalKind === 'state'
          ? 'Failed to delete workflow state.'
          : 'Failed to delete label.';
      const msg = errObj.message ?? fallbackMsg;
      throw new Error(msg);
    }
  };

  // Members Handlers (Principal Picker)
  const handleAddMember = (e: SyntheticEvent) => {
    e.preventDefault();
    if (!newPrincipalId.trim()) return;
    void (async () => {
      setIsAddingMember(true);
      setErrorMessage(null);
      try {
        const csrf = await ensureSessionCsrfToken();
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (csrf) headers['X-CSRF-Token'] = csrf;

        await apiFetch(
          'POST',
          `/api/v1/projects/${encodeURIComponent(projectKey)}/members` as never,
          {
            headers,
            body: JSON.stringify({ principal_id: newPrincipalId.trim(), role: newRole }),
          },
        );

        setNewPrincipalId('');
        setPrincipalSearch('');
        setSuccessMessage('Project member added.');
        const memRes = (await apiFetch(
          'GET',
          `/api/v1/projects/${encodeURIComponent(projectKey)}/members` as never,
        )) as ProjectMember[] | { items: ProjectMember[] };
        if (Array.isArray(memRes)) {
          setMembers(memRes);
        } else {
          setMembers(memRes.items);
        }
      } catch (err: unknown) {
        /* v8 ignore next */
        if (isAal2StepUpCancelled(err)) return;
        const errObj = err as { message?: string };
        setErrorMessage(errObj.message ?? 'Failed to add project member.');
      } finally {
        setIsAddingMember(false);
      }
    })();
  };

  const handleRemoveMember = (principalId: string) => {
    setErrorMessage(null);
    void (async () => {
      try {
        const csrf = await ensureSessionCsrfToken();
        const headers: Record<string, string> = {};
        if (csrf) headers['X-CSRF-Token'] = csrf;

        await apiFetch(
          'DELETE',
          `/api/v1/projects/${encodeURIComponent(projectKey)}/members/${encodeURIComponent(principalId)}` as never,
          { headers },
        );

        setMembers((prev) => prev.filter((m) => m.principal_id !== principalId));
        setSuccessMessage('Member removed from project.');
      } catch (err: unknown) {
        /* v8 ignore next */
        if (isAal2StepUpCancelled(err)) return;
        const errObj = err as { message?: string };
        setErrorMessage(errObj.message ?? 'Failed to remove project member.');
      }
    })();
  };

  const handleTriggerAccessInspector = () => {
    /* v8 ignore next */
    if (!project) return;
    window.dispatchEvent(
      new CustomEvent('kb:open-access-inspector', {
        bubbles: true,
        detail: { objectId: project.id, title: project.name },
      }),
    );
  };

  // Trash & Restore Handlers
  const handleRestoreItem = (item: TrashedItem) => {
    setErrorMessage(null);
    setSuccessMessage(null);
    void (async () => {
      try {
        const csrf = await ensureSessionCsrfToken();
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (csrf) headers['X-CSRF-Token'] = csrf;

        if (item.kind === 'issue') {
          try {
            await apiFetch(
              'POST',
              `/api/v1/issues/${encodeURIComponent(item.key)}/restore` as never,
              { headers },
            );
          } catch {
            await apiFetch('POST', '/api/v1/admin/destructive:restore' as never, {
              headers,
              body: JSON.stringify({
                target_kind: 'issue',
                target: item.key,
                reason: 'Restored from project trash UI',
              }),
            });
          }
        } else {
          await apiFetch('POST', '/api/v1/admin/destructive:restore' as never, {
            headers,
            body: JSON.stringify({
              target_kind: item.kind,
              target: item.key,
              reason: 'Restored from project trash UI',
            }),
          });
        }

        setTrashedItems((prev) => prev.filter((t) => t.id !== item.id));
        setSuccessMessage(`Successfully restored ${item.title || item.key}.`);
      } catch (err: unknown) {
        /* v8 ignore next */
        if (isAal2StepUpCancelled(err)) return;
        const errObj = err as { message?: string };
        setErrorMessage(errObj.message ?? 'Failed to restore item.');
      }
    })();
  };

  // Danger Zone Handlers
  const isProjectTrashed =
    project?.deleted_at != null || project?.trashed_at != null || project?.status === 'trashed';

  const handleRequestDelete = (mode: 'trash' | 'permanent_purge' = 'trash') => {
    setDangerError(null);
    /* v8 ignore next 4 */
    if (mode === 'permanent_purge' && !isProjectTrashed) {
      setDangerError('Stage 1 (Move Project to Trash) must be completed before permanent purge.');
      return;
    }
    void (async () => {
      try {
        const csrf = await ensureSessionCsrfToken();
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (csrf) headers['X-CSRF-Token'] = csrf;

        const res = (await apiFetch('POST', '/api/v1/admin/destructive:request' as never, {
          headers,
          body: JSON.stringify({
            target_kind: 'project',
            target: projectKey,
            mode,
          }),
        })) as DestructiveRequestOut;

        setDestructiveToken(res);
        setDangerStage('requested');
      } catch (err: unknown) {
        /* v8 ignore next */
        if (isAal2StepUpCancelled(err)) return;
        const errObj = err as { message?: string };
        setDangerError(errObj.message ?? 'Failed to initiate project deletion.');
      }
    })();
  };

  const handleExecuteDelete = () => {
    setDangerError(null);
    setDangerStage('executing');
    void (async () => {
      try {
        const csrf = await ensureSessionCsrfToken();
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (csrf) headers['X-CSRF-Token'] = csrf;

        /* v8 ignore next */
        if (!destructiveToken) return;
        const token = destructiveToken;
        const mode = token.mode === 'permanent_purge' ? 'permanent_purge' : 'trash';
        const defaultReason =
          mode === 'permanent_purge'
            ? `Project ${projectKey} permanently purged via admin danger zone`
            : `Project ${projectKey} moved to trash via project settings`;

        await apiFetch('POST', '/api/v1/admin/destructive:execute' as never, {
          headers,
          body: JSON.stringify({
            target_kind: 'project',
            target: projectKey,
            mode,
            confirmation_token: token.confirmation_token,
            confirm_phrase: enteredPhrase.trim(),
            reason: (dangerReason.trim().length >= 10 ? dangerReason.trim() : defaultReason).slice(
              0,
              500,
            ),
          }),
        });

        void navigate('/');
      } catch (err: unknown) {
        /* v8 ignore next */
        if (isAal2StepUpCancelled(err)) return;
        const errObj = err as { message?: string };
        setDangerError(errObj.message ?? 'Failed to execute project deletion.');
        setDangerStage('requested');
      }
    })();
  };

  useEffect(() => {
    const handlePublicSharesChanged = (e: Event): void => {
      const detail = (e as CustomEvent<{ projectKey?: string; activeCount?: number } | undefined>).detail;
      if (detail?.projectKey === projectKey && typeof detail.activeCount === 'number') {
        setActivePublicShareCount(detail.activeCount);
      }
    };
    window.addEventListener(PUBLIC_SHARES_CHANGED_EVENT, handlePublicSharesChanged);
    return () => {
      window.removeEventListener(PUBLIC_SHARES_CHANGED_EVENT, handlePublicSharesChanged);
    };
  }, [projectKey]);

  const effectiveProjectFeatures = useMemo(
    () =>
      computeEffectiveProjectFeatures({
        workspaceFeatures,
        featureOverrides,
        effectiveFeatures: project?.effective_features,
        modulesEnabled,
      }),
    [workspaceFeatures, featureOverrides, project?.effective_features, modulesEnabled],
  );

  if (isLoading) {
    return (
      <div data-testid="project-settings-page" className="kb-settings-container">
        <div className="kb-settings-loading">Loading project settings...</div>
      </div>
    );
  }

  const isProjectAdmin =
    (project?.is_project_admin ?? false) ||
    (project?.capabilities?.includes('ADMIN') ?? false) ||
    (project?.capabilities?.includes('PROJECT_ADMIN') ?? false);

  const backToBoardHref = `/projects/${encodeURIComponent(projectKey)}/issues`;
  const boardDisplayKey =
    project?.identifier !== undefined && project.identifier.length > 0
      ? project.identifier
      : projectKey;

  if (!isProjectAdmin) {
    return (
      <div data-testid="project-settings-page" className="kb-settings-container">
        <Link
          to={backToBoardHref}
          className="kb-settings-back-link"
          data-testid="back-to-board-link"
        >
          &larr; Back to {boardDisplayKey} Board
        </Link>
        <div className="kb-settings-error" role="alert">
          <h2>Not found or no access</h2>
          <p>You do not have project administrator permissions for {projectKey}.</p>
        </div>
        {project && (
          <section
            className="kb-settings-readonly-card"
            data-testid="project-nonadmin-readonly-card"
            aria-label="Project identity (read-only)"
          >
            <EntityAvatar
              size="xl"
              name={project.name || projectKey}
              identifier={project.identifier || projectKey}
              iconType={project.icon_type ?? 'letters'}
              iconEmoji={project.icon_emoji}
              iconUrl={project.icon_url}
              decorative={false}
              testId="project-readonly-avatar"
            />
            <div className="kb-settings-readonly-meta">
              <h3 className="kb-settings-readonly-title">{project.name || projectKey}</h3>
              <p className="kb-settings-readonly-slug">Key: {project.identifier || projectKey}</p>
              <p className="kb-settings-readonly-note">
                Read-only view. Project administrator access is required to modify this icon or project settings.
              </p>
            </div>
          </section>
        )}
      </div>
    );
  }

  // Filter principals for autocomplete picker
  const filteredPrincipals = principalsList.filter((p) => {
    if (!principalSearch) return true;
    const q = principalSearch.toLowerCase();
    const name = p.display_name ? p.display_name.toLowerCase() : '';
    const handle = p.handle ? p.handle.toLowerCase() : '';
    return name.includes(q) || handle.includes(q) || p.id.toLowerCase().includes(q);
  });

  // Filter trashed items
  const filteredTrashed = trashedItems.filter((t) => {
    if (trashKindFilter === 'all') return true;
    return ((t.kind as string | null | undefined) ?? '').toLowerCase() === trashKindFilter.toLowerCase();
  });

  return (
    <div data-testid="project-settings-page" className="kb-settings-container">
      <Link
        to={backToBoardHref}
        className="kb-settings-back-link"
        data-testid="back-to-board-link"
      >
        &larr; Back to {boardDisplayKey} Board
      </Link>
      <header className="kb-settings-header">
        <div>
          <div className="kb-settings-title-row">
            <h1 className="kb-settings-title">
              Project Settings:{' '}
              {project?.name !== undefined && project.name.length > 0 ? project.name : projectKey}
            </h1>
            {activePublicShareCount > 0 && (
              <button
                type="button"
                className="kb-settings-public-share-badge"
                data-testid="project-settings-public-share-badge"
                onClick={() => {
                  handleTabSwitch('public-share');
                }}
              >
                🌐 {activePublicShareCount} Public{' '}
                {activePublicShareCount === 1 ? 'Link' : 'Links'} Active
              </button>
            )}
          </div>
          <p className="kb-settings-subtitle">
            Manage general metadata, workflow states, WIP limits, priorities, labels, access, trash,
            and lifecycle.
          </p>
        </div>
        <StudioDocLink
          href="/docs/enterprise-whitespace-and-kanban-board#project-settings-studio-3-groups-14-tabs-and-governance"
          title="Project Settings Documentation"
          testId="project-settings-doc-link"
        />
      </header>

      {/* Tier 1: 3-Group Category Switcher (Standard | Security | Advanced) */}
      <nav
        className="kb-settings-group-bar"
        role="tablist"
        aria-label="Project Settings Categories"
        data-testid="project-settings-groups"
        onKeyDown={handleRovingTablistKeyDown}
      >
        {PROJECT_SETTINGS_GROUPS.map((group) => {
          const isGroupActive = activeGroup === group.id;
          return (
            <button
              key={group.id}
              type="button"
              role="tab"
              tabIndex={isGroupActive ? 0 : -1}
              aria-selected={isGroupActive}
              data-testid={group.testId}
              className={`kb-settings-group-btn ${isGroupActive ? 'kb-settings-group-btn-active' : ''}`}
              onClick={() => {
                handleGroupSwitch(group.id);
              }}
            >
              {group.label}
            </button>
          );
        })}
      </nav>

      {/* Tier 2: Underline Sub-Tabs for Active Category */}
      <nav
        className="kb-settings-tabs"
        role="tablist"
        aria-label="Project Settings Tabs"
        data-testid="project-settings-subtabs"
        onKeyDown={handleRovingTablistKeyDown}
      >
        {activeGroupMeta.tabs.map((tab) => {
          const isTabActive = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              tabIndex={isTabActive ? 0 : -1}
              aria-selected={isTabActive}
              data-testid={tab.testId}
              className={`kb-settings-tab ${isTabActive ? 'kb-settings-tab-active' : ''}`}
              onClick={() => {
                handleTabSwitch(tab.id);
              }}
            >
              <span>{tab.label}</span>
              {tab.id === 'public-share' && activePublicShareCount > 0 && (
                <span
                  className="kb-settings-tab-count-pill"
                  data-testid="tab-public-share-count"
                >
                  {activePublicShareCount}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      <div className="kb-settings-panel">
        {errorMessage && (
          <div ref={alertRef} className="kb-settings-alert kb-settings-alert-error" role="alert">
            {errorMessage}
          </div>
        )}

        {successMessage && (
          <div className="kb-settings-alert kb-settings-alert-success" role="status">
            {successMessage}
          </div>
        )}
        {/* 1. General Tab */}
        {activeTab === 'general' && (
          <form className="kb-settings-form" data-testid="project-general-form" onSubmit={handleSaveGeneral}>
            <div className="kb-settings-header">
              <div>
                <div className="kb-settings-title-row">
                  <h3>General Settings</h3>
                  <FieldHelpHint
                    title="General Settings"
                    summary="Configure project identity, custom icon, Markdown description, module defaults, Agent-Safe sequence numbering, auto-archival, and default workflow gate timeout."
                    docHref="/docs/studio-configuration-reference#project-general-settings-and-icons"
                    tabbable={true}
                    testId="proj-general-overview-help"
                  />
                </div>
                <p className="kb-settings-subtitle">
                  Manage project display metadata, icon, module defaults, and advanced policies.
                </p>
              </div>
            </div>
            <div className="kb-settings-card kb-general-identity-card">
              <div className="kb-general-identity-grid">
                <div className="kb-settings-icon-section" data-testid="project-icon-section">
                  <div className="kb-settings-icon-help-anchor">
                    <FieldHelpHint
                      title="Project Icon"
                      summary="Choose a generated letter monogram, semantic emoji, or custom raster image displayed across project navigation and boards."
                      defaultValue="Letters monogram"
                      docHref="/docs/studio-configuration-reference#project-general-settings-and-icons"
                      tabbable={true}
                      testId="proj-icon-help"
                    />
                  </div>
                  <EntityIconPicker
                    entityKind="project"
                    name={name.trim().length > 0 ? name : (project?.name ?? projectKey)}
                    identifier={project?.identifier ?? projectKey}
                    value={iconValue}
                    onChange={(next) => {
                      void handleProjectIconChange(next);
                    }}
                    onUploadImage={handleProjectIconUpload}
                    onResetImage={handleProjectIconReset}
                    disabled={isSaving}
                    testId="project-icon-picker"
                  />
                </div>

                <div className="kb-general-fields-col">
                  <div className="kb-form-group">
                    <div className="kb-settings-label-row">
                      <label htmlFor="proj-name-input">
                        Project Name
                      </label>
                      <FieldHelpHint
                        title="Project Name"
                        summary="Human-readable project name displayed across project boards and navigation."
                        defaultValue="My Project"
                        docHref="/docs/studio-configuration-reference#project-studio-configuration-table"
                        forControlId="proj-name-input"
                        testId="proj-name-help"
                      />
                    </div>
                    <input
                      id="proj-name-input"
                      data-testid="project-name-input"
                      className="kb-input"
                      type="text"
                      value={name}
                      onChange={(e) => { setName(e.target.value); }}
                      required
                    />
                  </div>

                  <div className="kb-form-group">
                    <div className="kb-settings-label-row">
                      <label htmlFor="proj-desc-input">
                        Description (Markdown)
                      </label>
                      <FieldHelpHint
                        title="Description"
                        summary="Markdown-formatted project summary and scope guidelines."
                        defaultValue="None (blank)"
                        docHref="/docs/studio-configuration-reference#project-studio-configuration-table"
                        forControlId="proj-desc-input"
                        testId="proj-desc-help"
                      />
                    </div>
                    <textarea
                      id="proj-desc-input"
                      data-testid="project-desc-input"
                      className="kb-textarea"
                      rows={4}
                      value={description}
                      onChange={(e) => { setDescription(e.target.value); }}
                    />
                  </div>
                </div>
              </div>
            </div>

            <div className="kb-settings-card kb-general-modules-card">
              <div className="kb-form-group kb-form-group-checkbox">
                <div className="kb-settings-label-row">
                  <label className="kb-checkbox-label" htmlFor="enable-modules">
                    <input
                      type="checkbox"
                      id="enable-modules"
                      data-testid="project-modules-checkbox"
                      checked={modulesEnabled}
                      onChange={(e) => { setModulesEnabled(e.target.checked); }}
                    />
                    <span>Enable Modules for this project</span>
                  </label>
                  <FieldHelpHint
                    title="Project Modules"
                    summary="Enables multi-milestone and component bundling across project issues."
                    defaultValue="Enabled (true)"
                    docHref="/docs/ticket-screen-and-work-item-features#modules"
                    forControlId="enable-modules"
                    testId="proj-modules-help"
                  />
                </div>
              </div>

              {/* Default Modules Selector (when modulesEnabled is true) */}
              {modulesEnabled && (
                <div className="kb-default-modules-box" data-testid="default-modules-section">
                  <div className="kb-settings-label-row">
                    <label>Default Modules</label>
                    <FieldHelpHint
                      title="Default Modules"
                      summary="Select modules automatically attached to newly created work items in this project."
                      defaultValue="None selected"
                      docHref="/docs/studio-configuration-reference#project-general-settings-and-icons"
                      tabbable={true}
                      testId="proj-default-modules-help"
                    />
                  </div>
                  <p className="kb-settings-subtitle">
                    Select modules assigned by default to newly created work items.
                  </p>
                  {availableModules.length === 0 ? (
                    <p className="kb-settings-subtitle">No modules created yet in this project.</p>
                  ) : (
                    <div className="kb-modules-checklist" data-testid="default-modules-select">
                      {availableModules.map((mod) => (
                        <label key={mod.id} className="kb-checkbox-label" htmlFor={`default-module-${mod.id}`}>
                          <input
                            type="checkbox"
                            id={`default-module-${mod.id}`}
                            aria-label={`Default module ${mod.name}`}
                            data-testid={`default-module-${mod.id}`}
                            checked={defaultModuleIds.includes(mod.id)}
                            onChange={(e) => {
                              if (e.target.checked) {
                                setDefaultModuleIds((prev) => [...prev, mod.id]);
                              } else {
                                setDefaultModuleIds((prev) => prev.filter((id) => id !== mod.id));
                              }
                            }}
                          />
                          <span>🧩 {mod.name}</span>
                        </label>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className="kb-settings-card kb-general-fixture-card">
              <div className="kb-form-group kb-form-group-checkbox">
                <div className="kb-settings-label-row">
                  <label
                    className="kb-checkbox-label kb-fixture-checkbox-label"
                    htmlFor="project-benchmark-fixture"
                  >
                    <input
                      type="checkbox"
                      id="project-benchmark-fixture"
                      className="kb-fixture-checkbox"
                      data-testid="project-benchmark-fixture-checkbox"
                      aria-describedby="project-benchmark-fixture-desc"
                      checked={isBenchmarkFixture}
                      onChange={(e) => { setIsBenchmarkFixture(e.target.checked); }}
                    />
                    <span>Benchmark / Test Fixture Project</span>
                  </label>
                </div>
                <p
                  id="project-benchmark-fixture-desc"
                  className="kb-settings-subtitle kb-fixture-help-text"
                >
                  Exclude this project from unscoped agent search results by default unless include_fixtures is true or an exact issue key (e.g. KEY-1) is queried.
                </p>
              </div>
            </div>

            {/* Advanced Project Options (KB-ADVANCED-DISCLOSURE-03, KAN-369) */}
            <AdvancedSection
              title="Advanced Project Options"
              summary="Agent-Safe sequence numbering and work item auto-archival policies"
              testId="project-general-advanced-section"
              activeOverridesCount={
                (skipLoadedSeq ? 1 : 0) +
                (autoArchiveDays ? 1 : 0) +
                (defaultGateTimeoutMs ? 1 : 0) +
                (defaultMaxReworkAttempts !== '' && defaultMaxReworkAttempts !== '3' ? 1 : 0)
              }
              defaultOpen={false}
            >
              <div className="kb-form-group kb-form-group-checkbox">
                <div className="kb-settings-label-row">
                  <label className="kb-checkbox-label" htmlFor="project-skip-loaded-seq">
                    <input
                      type="checkbox"
                      id="project-skip-loaded-seq"
                      data-testid="project-skip-loaded-seq-checkbox"
                      checked={skipLoadedSeq}
                      onChange={(e) => { setSkipLoadedSeq(e.target.checked); }}
                    />
                    <span>Agent-Safe Sequence Numbering (skip 13, 69, 88, 404, 420, 666, 1337, 1488)</span>
                  </label>
                  <FieldHelpHint
                    title="Agent-Safe Sequence Numbering"
                    summary="Automatically skips culturally or technically ambiguous issue numbers (13, 69, 88, 404, 420, 666, 1337, 1488) in this project."
                    defaultValue="Inherits Workspace Default (Enabled)"
                    docHref="/docs/studio-configuration-reference#project-general-settings-and-icons"
                    forControlId="project-skip-loaded-seq"
                    testId="proj-skip-seq-help"
                  />
                </div>
              </div>

              <div className="kb-form-group">
                <div className="kb-settings-label-row">
                  <label htmlFor="proj-auto-archive-input">
                    Auto-Archive Days (optional, Default: Off)
                  </label>
                  <FieldHelpHint
                    title="Auto-Archive Days"
                    summary="Number of days after completion or cancellation before work items are automatically archived from active views."
                    defaultValue="Disabled (blank; e.g. 30 days)"
                    validValues={['1 to 365 days (Leave blank to disable auto-archival)']}
                    example="30"
                    docHref="/docs/ticket-screen-and-work-item-features#auto-archive"
                    forControlId="proj-auto-archive-input"
                    testId="proj-auto-archive-help"
                  />
                </div>
                <input
                  id="proj-auto-archive-input"
                  data-testid="project-auto-archive-input"
                  className="kb-input"
                  type="number"
                  min="1"
                  max="365"
                  value={autoArchiveDays}
                  onChange={(e) => { setAutoArchiveDays(e.target.value); }}
                  placeholder="e.g. 30"
                />
              </div>

              <div className="kb-form-group kb-form-group-spaced">
                <div className="kb-settings-label-row">
                  <label className="kb-form-label" htmlFor="project-gate-timeout-input">
                    Default Workflow Gate Timeout (ms)
                  </label>
                  <FieldHelpHint
                    title="Default Workflow Gate Timeout"
                    summary="Execution timeout in milliseconds for all workflow interceptor gates in this project (1000..3600000). Leave blank to inherit agent default."
                    defaultValue="Inherit (Agent Default)"
                    validValues={['1000 to 3600000 ms (up to 60 minutes)']}
                    example="60000"
                    docHref="/docs/scripted-workflows-and-transition-helpers#the-transition-helper-pipeline"
                    forControlId="project-gate-timeout-input"
                    testId="proj-default-gate-timeout-help"
                  />
                </div>
                <div className="kb-gate-timeout-input-row">
                  <input
                    id="project-gate-timeout-input"
                    data-testid="project-default-gate-timeout-input"
                    className="kb-input kb-gate-timeout-input"
                    type="number"
                    min="1000"
                    max="3600000"
                    step="1000"
                    value={defaultGateTimeoutMs}
                    onChange={(e) => {
                      const v = e.target.value;
                      setDefaultGateTimeoutMs(v);
                      if (v.trim()) {
                        const parsed = parseInt(v.trim(), 10);
                        if (!Number.isNaN(parsed) && (parsed < 1000 || parsed > 3600000)) {
                          setErrorMessage('Default gate timeout must be between 1,000 and 3,600,000 ms (up to 60 minutes).');
                        } else {
                          setErrorMessage(null);
                        }
                      } else {
                        setErrorMessage(null);
                      }
                    }}
                    placeholder="Inherit agent default"
                  />
                  <button
                    type="button"
                    className="kb-btn kb-btn-secondary kb-btn-xs"
                    onClick={() => { setDefaultGateTimeoutMs(''); }}
                    data-testid="project-gate-timeout-clear-btn"
                  >
                    Inherit
                  </button>
                </div>
                <div className="kb-gate-timeout-presets-row">
                  <button
                    type="button"
                    className="kb-btn kb-btn-secondary kb-btn-xs"
                    onClick={() => { setDefaultGateTimeoutMs('60000'); }}
                    data-testid="project-gate-timeout-preset-1m"
                  >
                    1m
                  </button>
                  <button
                    type="button"
                    className="kb-btn kb-btn-secondary kb-btn-xs"
                    onClick={() => { setDefaultGateTimeoutMs('300000'); }}
                    data-testid="project-gate-timeout-preset-5m"
                  >
                    5m
                  </button>
                  <button
                    type="button"
                    className="kb-btn kb-btn-secondary kb-btn-xs"
                    onClick={() => { setDefaultGateTimeoutMs('600000'); }}
                    data-testid="project-gate-timeout-preset-10m"
                  >
                    10m
                  </button>
                  <button
                    type="button"
                    className="kb-btn kb-btn-secondary kb-btn-xs"
                    onClick={() => { setDefaultGateTimeoutMs('1200000'); }}
                    data-testid="project-gate-timeout-preset-20m"
                  >
                    20m
                  </button>
                  <button
                    type="button"
                    className="kb-btn kb-btn-secondary kb-btn-xs"
                    onClick={() => { setDefaultGateTimeoutMs('1800000'); }}
                    data-testid="project-gate-timeout-preset-30m"
                  >
                    30m
                  </button>
                  <button
                    type="button"
                    className="kb-btn kb-btn-secondary kb-btn-xs"
                    onClick={() => { setDefaultGateTimeoutMs('3600000'); }}
                    data-testid="project-gate-timeout-preset-60m"
                  >
                    60m
                  </button>
                </div>
              </div>

              <div className="kb-form-group kb-form-group-spaced">
                <div className="kb-settings-label-row">
                  <label className="kb-form-label" htmlFor="project-max-rework-input">
                    Max Consecutive Gate Rejections (Veto Breaker Limit)
                  </label>
                  <FieldHelpHint
                    title="Max Consecutive Gate Rejections (Veto Breaker Limit)"
                    summary="Number of consecutive workflow gate rejections before locking a ticket for human intervention (0..20). Set to 0 to disable."
                    defaultValue="3"
                    validValues={['0 (Disabled) to 20 consecutive rejections']}
                    example="3"
                    docHref="/docs/how-agent-leases-and-secret-scanning-work#per-issue-rework-loop-circuit-breaker"
                    forControlId="project-max-rework-input"
                    testId="proj-max-rework-help"
                  />
                </div>
                <div className="kb-gate-timeout-input-row">
                  <input
                    id="project-max-rework-input"
                    data-testid="project-max-rework-input"
                    className="kb-input kb-gate-timeout-input"
                    type="number"
                    min="0"
                    max="20"
                    step="1"
                    value={defaultMaxReworkAttempts}
                    onChange={(e) => {
                      const v = e.target.value;
                      setDefaultMaxReworkAttempts(v);
                      if (v.trim()) {
                        const parsed = parseInt(v.trim(), 10);
                        if (!Number.isNaN(parsed) && (parsed < 0 || parsed > 20)) {
                          setErrorMessage('Max consecutive gate rejections must be between 0 (Disabled) and 20.');
                        } else {
                          setErrorMessage(null);
                        }
                      } else {
                        setErrorMessage(null);
                      }
                    }}
                    placeholder="3 (Default)"
                  />
                </div>
                <div className="kb-gate-timeout-presets-row">
                  <button
                    type="button"
                    className="kb-btn kb-btn-secondary kb-btn-xs"
                    onClick={() => { setDefaultMaxReworkAttempts('0'); }}
                    data-testid="project-max-rework-preset-0"
                  >
                    Disabled (0)
                  </button>
                  <button
                    type="button"
                    className="kb-btn kb-btn-secondary kb-btn-xs"
                    onClick={() => { setDefaultMaxReworkAttempts('3'); }}
                    data-testid="project-max-rework-preset-3"
                  >
                    3 (Default)
                  </button>
                  <button
                    type="button"
                    className="kb-btn kb-btn-secondary kb-btn-xs"
                    onClick={() => { setDefaultMaxReworkAttempts('5'); }}
                    data-testid="project-max-rework-preset-5"
                  >
                    5
                  </button>
                  <button
                    type="button"
                    className="kb-btn kb-btn-secondary kb-btn-xs"
                    onClick={() => { setDefaultMaxReworkAttempts('10'); }}
                    data-testid="project-max-rework-preset-10"
                  >
                    10
                  </button>
                </div>
              </div>
            </AdvancedSection>

            <div className="kb-settings-form-actions">
              <button
                type="submit"
                data-testid="save-general-btn"
                className="kb-btn kb-btn-primary"
                disabled={isSaving}
              >
                {isSaving ? 'Saving...' : 'Save Settings'}
              </button>
            </div>
          </form>
        )}

        {/* 1b. Features Sub-Tab (Standard -> Features, KAN-602) */}
        {activeTab === 'features' && (
          <form
            className="kb-features-settings-section"
            data-testid="project-features-section"
            onSubmit={handleSaveProjectFeatures}
          >
            <div className="kb-settings-header">
              <div>
                <div className="kb-settings-title-row">
                  <h3>Project Features</h3>
                  <FieldHelpHint
                    title="Project Feature Toggles"
                    summary="Configure non-destructive per-project feature overrides (Inherit, Enabled, or Disabled) across layouts and planning modules without deleting existing records."
                    defaultValue="Inherit workspace defaults"
                    docHref="/docs/studio-configuration-reference#project-feature-toggles"
                    tabbable={true}
                    testId="proj-features-overview-help"
                  />
                </div>
                <p className="kb-settings-subtitle">
                  Customize which layouts and planning tools appear in this project navigation.
                </p>
              </div>
            </div>

            <Callout variant="info" compact testId="project-features-note">
              {NON_DESTRUCTIVE_TOGGLE_NOTE_TEXT}
            </Callout>

            <div className="kb-features-core-card" data-testid="project-feature-issues-card">
              <div className="kb-features-core-meta">
                <div className="kb-settings-label-row">
                  <span className="kb-features-core-title">Work Items (Issues)</span>
                  <FieldHelpHint
                    title="Work Items (Issues)"
                    summary="Core issue tracking (list view, creation, detail drawer, search, and comments) is permanently active and cannot be toggled off."
                    defaultValue="Always Enabled (Locked)"
                    docHref="/docs/studio-configuration-reference#project-feature-toggles"
                    tabbable={true}
                    testId="proj-feature-issues-help"
                  />
                </div>
                <p className="kb-features-core-desc">
                  Work items list view, issue creation, detail drawer, search, and comments remain permanently active.
                </p>
              </div>
              <span
                className="kb-features-locked-badge"
                data-testid="project-feature-issues-locked"
              >
                🔒 {CORE_ISSUES_LOCKED_BADGE_TEXT}
              </span>
            </div>

            {PROJECT_FEATURE_GROUPS.map((group) => (
              <section
                key={group.id}
                className="kb-features-group-card"
                data-testid={`project-feature-group-${group.id}`}
                aria-labelledby={`proj-feature-group-heading-${group.id}`}
              >
                <div className="kb-features-group-header">
                  <div className="kb-settings-label-row">
                    <h3 id={`proj-feature-group-heading-${group.id}`} className="kb-features-group-title">
                      {group.title}
                    </h3>
                    <FieldHelpHint
                      title={group.title}
                      summary={group.subtitle}
                      defaultValue="Inherit workspace default"
                      docHref="/docs/studio-configuration-reference#project-feature-toggles"
                      tabbable={true}
                      testId={`proj-feature-group-${group.id}-help`}
                    />
                  </div>
                  <p className="kb-features-group-subtitle">{group.subtitle}</p>
                </div>
                <div className="kb-features-rows">
                  {group.items.map((item) => {
                    const triState = getProjectFeatureTriState(featureOverrides, item.key);
                    const wsDefaultOn = workspaceFeatures[item.key];
                    const inheritLabel = wsDefaultOn ? 'Inherit (On)' : 'Inherit (Off)';
                    const options: readonly { state: ProjectFeatureTriState; label: string }[] = [
                      { state: 'inherit', label: inheritLabel },
                      { state: 'enabled', label: 'Enabled' },
                      { state: 'disabled', label: 'Disabled' },
                    ];
                    return (
                      <div
                        key={item.key}
                        className="kb-feature-row"
                        data-testid={`project-feature-row-${item.key}`}
                      >
                        <div className="kb-feature-row-info">
                          <span
                            id={`proj-feature-label-${item.key}`}
                            className="kb-feature-row-label"
                          >
                            {item.label}
                          </span>
                          <p className="kb-feature-row-desc">{item.description}</p>
                        </div>
                        <div
                          className="kb-feature-segmented"
                          role="radiogroup"
                          aria-labelledby={`proj-feature-label-${item.key}`}
                          data-testid={`project-feature-segmented-${item.key}`}
                        >
                          {options.map((opt) => {
                            const isActive = triState === opt.state;
                            return (
                              <button
                                key={opt.state}
                                type="button"
                                role="radio"
                                aria-checked={isActive}
                                tabIndex={isActive ? 0 : -1}
                                data-testid={`project-feature-${item.key}-${opt.state}`}
                                className={`kb-feature-seg-btn ${isActive ? 'kb-feature-seg-btn-active' : ''}`}
                                onClick={() => {
                                  handleSetProjectFeatureTriState(item.key, opt.state);
                                }}
                                onKeyDown={(e) => {
                                  handleProjectFeatureRadioKeyDown(e, item.key, opt.state);
                                }}
                              >
                                {opt.label}
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </section>
            ))}

            <div className="kb-settings-form-actions">
              <button
                type="submit"
                data-testid="save-project-features-btn"
                className="kb-btn kb-btn-primary"
                disabled={isSaving}
              >
                {isSaving ? 'Saving...' : 'Save Feature Overrides'}
              </button>
            </div>
          </form>
        )}

        {/* 2. Workflow States Tab */}
        {activeTab === 'states' && (
          <div className="kb-members-section" data-testid="states-section">
            <div className="kb-settings-header">
              <div className="kb-settings-title-row">
                <h3>Workflow States</h3>
                <FieldHelpHint
                  title="Workflow States & WIP Limits"
                  summary="Configure project board columns, lifecycle group mappings (backlog, unstarted, started, completed, cancelled), custom emojis, sort order, and Soft/Hard WIP concurrency gates."
                  docHref="/docs/studio-configuration-reference#project-workflow-states-and-wip-limits"
                  tabbable={true}
                  testId="states-overview-help"
                />
                {states.filter((st) => st.wip_soft_limit != null || st.wip_hard_limit != null).length > 0 && (
                  <span className="kb-wip-pill" data-testid="wip-overrides-active-badge">
                    {states.filter((st) => st.wip_soft_limit != null || st.wip_hard_limit != null).length} custom WIP{' '}
                    {states.filter((st) => st.wip_soft_limit != null || st.wip_hard_limit != null).length === 1
                      ? 'limit'
                      : 'limits'}{' '}
                    active
                  </span>
                )}
              </div>
              <p className="kb-settings-subtitle">
                Configure lifecycle stages, sort order, and Soft/Hard WIP limits (with hard &gt;= soft
                validation).
              </p>
            </div>

            {/* Add State Form */}
            <form className="kb-add-member-form" onSubmit={handleCreateState}>
              <h3>Add Workflow State</h3>
              <div className="kb-state-create-preview-row">
                <span className="kb-state-create-preview-label">Preview:</span>
                <StateBadge
                  state={stateName.trim() || 'Preview'}
                  group={stateGroup}
                  emoji={stateEmoji}
                  colorHex={stateColor}
                  testId="state-create-preview"
                />
              </div>
              <div className="kb-form-row">
                <label htmlFor="state-name-input" className="kb-visually-hidden">
                  State name
                </label>
                <input
                  type="text"
                  id="state-name-input"
                  aria-label="State name"
                  data-testid="state-name-input"
                  className="kb-input"
                  placeholder="State name (e.g. In Review)"
                  value={stateName}
                  onChange={(e) => { setStateName(e.target.value); }}
                  required
                />
                <div className="kb-inline-control-help">
                  <label htmlFor="state-group-select" className="kb-visually-hidden">
                    State group
                  </label>
                  <select
                    id="state-group-select"
                    aria-label="State group"
                    data-testid="state-group-select"
                    className="kb-select"
                    value={stateGroup}
                    onChange={(e) => {
                      setStateGroup(
                        e.target.value as
                          | 'backlog'
                          | 'unstarted'
                          | 'started'
                          | 'completed'
                          | 'cancelled',
                      );
                    }}
                  >
                    <option value="backlog">Backlog</option>
                    <option value="unstarted">Unstarted</option>
                    <option value="started">Started</option>
                    <option value="completed">Completed</option>
                    <option value="cancelled">Cancelled</option>
                  </select>
                  <FieldHelpHint
                    title="State Group"
                    summary="Canonical lifecycle category (backlog, unstarted, started, completed, cancelled) used by cycle velocity, actionable board filters, and burn-downs."
                    validValues={['backlog', 'unstarted', 'started', 'completed', 'cancelled']}
                    defaultValue="Started"
                    docHref="/docs/studio-configuration-reference#project-workflow-states-and-wip-limits"
                    forControlId="state-group-select"
                    testId="state-group-help"
                  />
                </div>
                <SingleEmojiPicker
                  value={stateEmoji}
                  onChange={setStateEmoji}
                  defaultEmoji={STATE_EMOJI_MAP[stateGroup]}
                  resetLabel="Use group default"
                  label="Custom workflow state emoji"
                  testId="state-emoji-picker"
                />
                <ColorPresetPicker
                  testId="state-color-input"
                  value={stateColor}
                  onChange={setStateColor}
                />
                <div className="kb-settings-label-row">
                  <label className="kb-checkbox-label" htmlFor="state-default-checkbox">
                    <input
                      type="checkbox"
                      id="state-default-checkbox"
                      aria-label="Default state"
                      data-testid="state-default-checkbox"
                      checked={stateIsDefault}
                      onChange={(e) => { setStateIsDefault(e.target.checked); }}
                    />
                    <span>Default</span>
                  </label>
                  <FieldHelpHint
                    title="Default State"
                    summary="Assigns newly created issues to this state automatically when no explicit state is chosen. Only one state per project can be default."
                    defaultValue="Unchecked (false)"
                    docHref="/docs/studio-configuration-reference#project-workflow-states-and-wip-limits"
                    forControlId="state-default-checkbox"
                    testId="state-default-help"
                  />
                </div>
                <button type="submit" data-testid="create-state-btn" className="kb-btn kb-btn-primary">
                  Add State
                </button>
              </div>

              {/* Advanced State Options (WIP Limits, Sort Order) */}
              <AdvancedSection
                title="Advanced State Limits & Sorting"
                summary="Sort order and soft/hard work-in-progress (WIP) concurrency limits"
                testId="state-advanced-section"
                activeOverridesCount={(stateSortOrder ? 1 : 0) + (stateWipSoft ? 1 : 0) + (stateWipHard ? 1 : 0)}
                hasErrors={Boolean(wipLimitError)}
                defaultOpen={false}
              >
                <div className="kb-form-row kb-form-row-advanced">
                  <div className="kb-state-field-group">
                    <div className="kb-state-label-row">
                      <label htmlFor="state-sort-order-input">
                        Sort Order
                      </label>
                      <FieldHelpHint
                        title="Sort Order"
                        summary="Numeric sequence ordering determining column position on the Kanban board (lower numbers appear first)."
                        defaultValue="Auto (+10)"
                        docHref="/docs/studio-configuration-reference#step-by-step-guide-setting-project-wip-limits-and-workflow-states"
                        forControlId="state-sort-order-input"
                        testId="state-sort-order-help"
                      />
                    </div>
                    <input
                      type="number"
                      id="state-sort-order-input"
                      aria-label="Sort order"
                      data-testid="state-sort-order-input"
                      className="kb-input"
                      placeholder={`Auto (${String(computeNextSortOrder(states))})`}
                      value={stateSortOrder}
                      onChange={(e) => { setStateSortOrder(e.target.value); }}
                    />
                  </div>

                  <div className="kb-state-field-group">
                    <div className="kb-state-label-row">
                      <label htmlFor="state-wip-soft-input">
                        Soft WIP Limit
                      </label>
                      <FieldHelpHint
                        title="Soft WIP Limit"
                        summary="Soft WIP limit provides a visual warning indicator when card concurrency exceeds the threshold without blocking issue transitions."
                        defaultValue="0 (unconstrained / unlimited)"
                        validValues={['0 for unlimited, or positive integer (e.g. 5)']}
                        docHref="/docs/studio-configuration-reference#step-by-step-guide-setting-project-wip-limits-and-workflow-states"
                        forControlId="state-wip-soft-input"
                        testId="state-wip-soft-help"
                      />
                    </div>
                    <input
                      type="number"
                      id="state-wip-soft-input"
                      aria-label="Soft WIP limit"
                      aria-invalid={Boolean(wipLimitError)}
                      aria-describedby={wipLimitError ? 'wip-limit-error' : undefined}
                      data-testid="state-wip-soft-input"
                      className="kb-input"
                      placeholder="Soft WIP (0 = unlimited)"
                      value={stateWipSoft}
                      onChange={(e) => {
                        setStateWipSoft(e.target.value);
                        setWipLimitError(null);
                      }}
                    />
                  </div>

                  <div className="kb-state-field-group">
                    <div className="kb-state-label-row">
                      <label htmlFor="state-wip-hard-input">
                        Hard WIP Limit
                      </label>
                      <FieldHelpHint
                        title="Hard WIP Limit"
                        summary="Hard WIP limit enforces a strict concurrency gate that actively blocks transitions into this state once reached."
                        defaultValue="0 (unconstrained / unlimited)"
                        validValues={['0 for unlimited, or positive integer >= soft WIP limit']}
                        docHref="/docs/studio-configuration-reference#step-by-step-guide-setting-project-wip-limits-and-workflow-states"
                        forControlId="state-wip-hard-input"
                        testId="state-wip-hard-help"
                      />
                    </div>
                    <input
                      type="number"
                      id="state-wip-hard-input"
                      aria-label="Hard WIP limit"
                      aria-invalid={Boolean(wipLimitError)}
                      aria-describedby={wipLimitError ? 'wip-limit-error' : undefined}
                      data-testid="state-wip-hard-input"
                      className="kb-input"
                      placeholder="Hard WIP (0 = unlimited)"
                      value={stateWipHard}
                      onChange={(e) => {
                        setStateWipHard(e.target.value);
                        setWipLimitError(null);
                      }}
                    />
                  </div>
                </div>
                {wipLimitError && (
                  <div className="kb-error-text" role="alert" id="wip-limit-error" data-testid="wip-limit-error">
                    {wipLimitError}
                  </div>
                )}
              </AdvancedSection>
            </form>

            {/* States Table */}
            <div className="kb-table-scroll-container">
              <table className="kb-table" data-testid="states-table">
              <thead>
                <tr>
                  <th>Order</th>
                  <th>State</th>
                  <th>Lifecycle Stage</th>
                  <th>WIP Limits</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {states.map((st, idx) => {
                  const isEditing = editingStateId === st.id;
                  if (isEditing) {
                    return (
                      <tr key={st.id} data-testid={`state-row-${st.id}`} className="kb-state-editor-row">
                        <td colSpan={5} className="kb-state-editor-cell">
                          <div className="kb-state-inline-editor">
                            <div className="kb-state-inline-editor__header">
                              <h4 className="kb-state-inline-editor__title">Edit Workflow State</h4>
                              <StateBadge
                                state={editStateName || 'Preview'}
                                group={editStateGroup}
                                emoji={editStateEmoji}
                                colorHex={editStateColor}
                                testId={`state-edit-preview-${st.id}`}
                              />
                            </div>
                            <div className="kb-state-inline-editor__grid">
                              <div className="kb-state-inline-editor__field">
                                <label htmlFor={`state-edit-name-${st.id}`}>State Name</label>
                                <input
                                  id={`state-edit-name-${st.id}`}
                                  type="text"
                                  aria-label={`Edit name for state ${st.name}`}
                                  data-testid={`state-edit-name-${st.id}`}
                                  className="kb-input"
                                  maxLength={64}
                                  value={editStateName}
                                  onChange={(e) => { setEditStateName(e.target.value); }}
                                />
                              </div>

                              <div className="kb-state-inline-editor__field">
                                <span className="kb-state-inline-editor__field-label">Custom Emoji</span>
                                <SingleEmojiPicker
                                  value={editStateEmoji}
                                  onChange={(next) => {
                                    setEditStateEmoji(next);
                                    setEditStateEmojiTouched(true);
                                  }}
                                  defaultEmoji={STATE_EMOJI_MAP[editStateGroup]}
                                  resetLabel="Use group default"
                                  label={`Custom emoji for state ${st.name}`}
                                  testId={`state-edit-emoji-${st.id}`}
                                />
                              </div>

                              <div className="kb-state-inline-editor__field">
                                <label htmlFor={`state-edit-group-${st.id}`}>Lifecycle Stage</label>
                                <select
                                  id={`state-edit-group-${st.id}`}
                                  data-testid={`state-edit-group-${st.id}`}
                                  aria-label={`Edit group for state ${st.name}`}
                                  className="kb-select"
                                  value={editStateGroup}
                                  onChange={(e) => {
                                    setEditStateGroup(
                                      e.target.value as
                                        | 'backlog'
                                        | 'unstarted'
                                        | 'started'
                                        | 'completed'
                                        | 'cancelled',
                                    );
                                  }}
                                >
                                  <option value="backlog">Backlog</option>
                                  <option value="unstarted">Unstarted</option>
                                  <option value="started">Started</option>
                                  <option value="completed">Completed</option>
                                  <option value="cancelled">Cancelled</option>
                                </select>
                              </div>

                              <div className="kb-state-inline-editor__field">
                                <span className="kb-state-inline-editor__field-label">Badge Color</span>
                                <ColorPresetPicker
                                  testId={`state-edit-color-${st.id}-input`}
                                  value={editStateColor}
                                  onChange={setEditStateColor}
                                />
                              </div>

                              <div className="kb-state-inline-editor__field">
                                <label htmlFor={`state-edit-order-${st.id}`}>Sort Order</label>
                                <input
                                  id={`state-edit-order-${st.id}`}
                                  type="number"
                                  aria-label={`Edit order for state ${st.name}`}
                                  data-testid={`state-edit-order-${st.id}`}
                                  className="kb-input"
                                  value={editStateSortOrder}
                                  onChange={(e) => {
                                    setEditStateSortOrder(e.target.value);
                                  }}
                                />
                              </div>

                              <div className="kb-state-inline-editor__field">
                                <label htmlFor={`state-edit-wip-soft-${st.id}`}>
                                  Soft WIP (0 = Unlimited)
                                </label>
                                <input
                                  id={`state-edit-wip-soft-${st.id}`}
                                  type="number"
                                  aria-label={`Edit soft WIP limit for state ${st.name}`}
                                  data-testid={`state-edit-wip-soft-${st.id}`}
                                  className="kb-input"
                                  placeholder="Unlimited"
                                  value={editStateWipSoft}
                                  onChange={(e) => { setEditStateWipSoft(e.target.value); }}
                                />
                              </div>

                              <div className="kb-state-inline-editor__field">
                                <label htmlFor={`state-edit-wip-hard-${st.id}`}>
                                  Hard WIP (0 = Unlimited)
                                </label>
                                <input
                                  id={`state-edit-wip-hard-${st.id}`}
                                  type="number"
                                  aria-label={`Edit hard WIP limit for state ${st.name}`}
                                  data-testid={`state-edit-wip-hard-${st.id}`}
                                  className="kb-input"
                                  placeholder="Unlimited"
                                  value={editStateWipHard}
                                  onChange={(e) => { setEditStateWipHard(e.target.value); }}
                                />
                              </div>

                              <div className="kb-state-inline-editor__field">
                                <span className="kb-state-inline-editor__field-label">Default State</span>
                                <label className="kb-checkbox-label" htmlFor={`state-edit-default-${st.id}`}>
                                  <input
                                    type="checkbox"
                                    id={`state-edit-default-${st.id}`}
                                    aria-label={`Edit default for state ${st.name}`}
                                    data-testid={`state-edit-default-${st.id}`}
                                    checked={editStateIsDefault}
                                    onChange={(e) => { setEditStateIsDefault(e.target.checked); }}
                                  />
                                  <span>Default</span>
                                </label>
                              </div>
                            </div>
                            <div className="kb-state-inline-editor__actions">
                              <button
                                type="button"
                                data-testid={`save-state-btn-${st.id}`}
                                className="kb-btn kb-btn-primary"
                                onClick={() => { handleSaveStateEdit(st.id); }}
                              >
                                Save
                              </button>
                              <button
                                type="button"
                                data-testid={`cancel-state-btn-${st.id}`}
                                className="kb-btn kb-btn-secondary"
                                onClick={() => {
                                  setEditingStateId(null);
                                  setEditStateEmojiTouched(false);
                                }}
                              >
                                Cancel
                              </button>
                            </div>
                          </div>
                        </td>
                      </tr>
                    );
                  }

                  return (
                    <tr key={st.id} data-testid={`state-row-${st.id}`}>
                      <td data-label="Order">
                        <div className="kb-table-cell-content">
                          <span className="kb-state-order-badge" data-testid={`state-order-badge-${st.id}`}>
                            #{idx + 1}
                          </span>
                        </div>
                      </td>
                      <td data-label="State">
                        <div className="kb-table-cell-content">
                          <StateBadge
                            state={st}
                            group={st.group}
                            emoji={st.emoji}
                            colorHex={st.color_hex}
                            testId={`state-pill-${st.id}`}
                          />
                          {st.is_default && (
                            <span className="kb-state-default-pill" data-testid={`state-default-pill-${st.id}`}>
                              ⭐ Default
                            </span>
                          )}
                        </div>
                      </td>
                      <td data-label="Lifecycle Stage">
                        <div className="kb-table-cell-content">
                          <span
                            className={`kb-stage-pill kb-stage-pill--${st.group}`}
                            data-testid={`state-stage-pill-${st.id}`}
                          >
                            {STATE_STAGE_LABELS[st.group]}
                          </span>
                        </div>
                      </td>
                      <td data-label="WIP Limits">
                        <div className="kb-table-cell-content" data-testid={`state-wip-cell-${st.id}`}>
                          {st.wip_soft_limit == null && st.wip_hard_limit == null ? (
                            <span className="kb-cell-muted">WIP: Unlimited</span>
                          ) : (
                            <>
                              {st.wip_soft_limit != null && (
                                <span className="kb-wip-pill">Soft: {st.wip_soft_limit}</span>
                              )}
                              {st.wip_hard_limit != null && (
                                <span className="kb-wip-pill">Hard: {st.wip_hard_limit}</span>
                              )}
                            </>
                          )}
                        </div>
                      </td>
                      <td className="kb-state-cell-actions">
                        <div className="kb-state-actions-bar">
                          <div className="kb-state-reorder-group">
                            <button
                              type="button"
                              data-testid={`state-up-${st.id}`}
                              className="kb-btn kb-btn-secondary kb-state-move-btn"
                              disabled={idx === 0}
                              onClick={() => { handleReorderState(st.id, 'up'); }}
                              title="Move Up"
                              aria-label={`Move ${st.name} up`}
                            >
                              ▲
                            </button>
                            <button
                              type="button"
                              data-testid={`state-down-${st.id}`}
                              className="kb-btn kb-btn-secondary kb-state-move-btn"
                              disabled={idx === states.length - 1}
                              onClick={() => { handleReorderState(st.id, 'down'); }}
                              title="Move Down"
                              aria-label={`Move ${st.name} down`}
                            >
                              ▼
                            </button>
                          </div>
                          <div className="kb-state-crud-group">
                            <button
                              type="button"
                              data-testid={`edit-state-btn-${st.id}`}
                              className="kb-btn kb-btn-secondary kb-state-action-btn"
                              onClick={() => { handleStartEditState(st); }}
                            >
                              Edit
                            </button>
                            <button
                              type="button"
                              data-testid={`delete-state-btn-${st.id}`}
                              className="kb-btn-danger-sm kb-state-action-btn"
                              onClick={() => { handleDeleteState(st.id); }}
                            >
                              Delete
                            </button>
                          </div>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            </div>
          </div>
        )}

        {/* 3. Priorities Tab */}
        {activeTab === 'priorities' && (
          <div className="kb-members-section" data-testid="priorities-section">
            <div className="kb-settings-header">
              <div>
                <div className="kb-settings-title-row">
                  <h3>Project Priorities</h3>
                  <FieldHelpHint
                    title="Project Priorities"
                    summary="Define project priority levels with normalized lowercase slugs, semantic emojis, WCAG AA colors, sort ranking, and a default fallback tier."
                    docHref="/docs/studio-configuration-reference#project-priorities"
                    tabbable={true}
                    testId="priorities-overview-help"
                  />
                </div>
                <p className="kb-settings-subtitle">
                  Custom priorities with semantic emojis, colors, and ranking.
                </p>
              </div>
            </div>

            {/* Add Priority Form */}
            <form className="kb-add-member-form" onSubmit={handleCreatePriority}>
              <h3>Add Priority</h3>
              <div className="kb-form-row">
                <div className="kb-inline-control-help">
                  <label htmlFor="priority-slug-input" className="kb-visually-hidden">
                    Priority slug
                  </label>
                  <input
                    type="text"
                    id="priority-slug-input"
                    aria-label="Priority slug"
                    data-testid="priority-slug-input"
                    className="kb-input"
                    placeholder="Slug (e.g. urgent)"
                    value={prioritySlug}
                    onChange={(e) => { setPrioritySlug(e.target.value); }}
                    required
                  />
                  <FieldHelpHint
                    title="Priority Slug"
                    summary="Normalized lowercase identifier (a-z, 0-9, hyphens, underscores) used in search filters, formulas, and MCP queries."
                    example="urgent"
                    docHref="/docs/studio-configuration-reference#project-priorities"
                    forControlId="priority-slug-input"
                    testId="priority-slug-help"
                  />
                </div>
                <label htmlFor="priority-label-input" className="kb-visually-hidden">
                  Priority label
                </label>
                <input
                  type="text"
                  id="priority-label-input"
                  aria-label="Priority label"
                  data-testid="priority-label-input"
                  className="kb-input"
                  placeholder="Label (e.g. Urgent)"
                  value={priorityLabel}
                  onChange={(e) => { setPriorityLabel(e.target.value); }}
                  required
                />
                <label htmlFor="priority-emoji-input" className="kb-visually-hidden">
                  Priority emoji
                </label>
                <SingleEmojiPicker
                  value={priorityEmoji || null}
                  onChange={(next) => { setPriorityEmoji(next ?? ''); }}
                  defaultEmoji="🔥"
                  resetLabel="Clear emoji"
                  label="Priority emoji"
                  testId="priority-emoji-picker"
                  inputTestId="priority-emoji-input"
                  inputAriaLabel="Priority emoji"
                  paletteTestId="priority-emoji-palette"
                  quickEmojiBtnTestIdPrefix="priority-emoji-btn-"
                />
                <ColorPresetPicker
                  testId="priority-color-input"
                  value={priorityColor}
                  onChange={setPriorityColor}
                />
                <div className="kb-inline-control-help">
                  <label htmlFor="priority-sort-order-input" className="kb-visually-hidden">
                    Priority sort order
                  </label>
                  <input
                    type="number"
                    id="priority-sort-order-input"
                    aria-label="Priority sort order"
                    data-testid="priority-sort-order-input"
                    className="kb-input"
                    placeholder={`Auto (${String(computeNextSortOrder(priorities))})`}
                    value={prioritySortOrder}
                    onChange={(e) => { setPrioritySortOrder(e.target.value); }}
                  />
                  <FieldHelpHint
                    title="Priority Sort Order"
                    summary="Numeric ranking determining priority ordering in dropdowns and issue sorting (lower numbers appear first)."
                    defaultValue="Auto (+10)"
                    docHref="/docs/studio-configuration-reference#project-priorities"
                    forControlId="priority-sort-order-input"
                    testId="priority-sort-order-help"
                  />
                </div>
                <div className="kb-settings-label-row">
                  <label className="kb-checkbox-label" htmlFor="priority-default-checkbox">
                    <input
                      type="checkbox"
                      id="priority-default-checkbox"
                      aria-label="Default priority"
                      data-testid="priority-default-checkbox"
                      checked={priorityIsDefault}
                      onChange={(e) => { setPriorityIsDefault(e.target.checked); }}
                    />
                    <span>Default</span>
                  </label>
                  <FieldHelpHint
                    title="Default Priority"
                    summary="Automatically assigns this priority to newly created work items when no explicit priority is selected."
                    defaultValue="Unchecked (false)"
                    docHref="/docs/studio-configuration-reference#project-priorities"
                    forControlId="priority-default-checkbox"
                    testId="priority-default-help"
                  />
                </div>
                <button
                  type="submit"
                  data-testid="create-priority-btn"
                  className="kb-btn kb-btn-primary"
                >
                  Add Priority
                </button>
              </div>
            </form>

            {/* Priorities Table */}
            <div className="kb-table-scroll-container">
              <table className="kb-table" data-testid="priorities-table">
                <thead>
                  <tr>
                    <th>Order</th>
                    <th>Emoji</th>
                    <th>Label</th>
                    <th>Slug</th>
                    <th>Color</th>
                    <th>Default</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {priorities.map((p) => {
                    const isEditing = editingPriorityId === p.id;
                    if (isEditing) {
                      return (
                        <tr key={p.id} data-testid={`priority-row-${p.id}`} className="kb-state-editor-row">
                          <td colSpan={7} className="kb-state-editor-cell">
                            <div className="kb-state-inline-editor">
                              <div className="kb-state-inline-editor__header">
                                <h4 className="kb-state-inline-editor__title">Edit Priority</h4>
                                <ColoredPill
                                  colorHex={editPriorityColor}
                                  text={`${editPriorityEmoji ? `${editPriorityEmoji} ` : ''}${editPriorityLabel || p.label}`}
                                />
                              </div>
                              <div className="kb-state-inline-editor__grid">
                                <div className="kb-state-inline-editor__field">
                                  <label htmlFor={`priority-edit-sort-${p.id}`}>Sort Order</label>
                                  <input
                                    id={`priority-edit-sort-${p.id}`}
                                    type="number"
                                    aria-label={`Edit sort order for priority ${p.label}`}
                                    data-testid={`priority-edit-sort-${p.id}`}
                                    className="kb-input"
                                    value={editPrioritySortOrder}
                                    onChange={(e) => { setEditPrioritySortOrder(e.target.value); }}
                                  />
                                </div>
                                <div className="kb-state-inline-editor__field">
                                  <span className="kb-state-inline-editor__field-label">Emoji</span>
                                  <SingleEmojiPicker
                                    value={editPriorityEmoji || null}
                                    onChange={(next) => { setEditPriorityEmoji(next ?? ''); }}
                                    defaultEmoji="🔥"
                                    resetLabel="Clear emoji"
                                    label={`Edit emoji for priority ${p.label}`}
                                    testId={`priority-edit-emoji-picker-${p.id}`}
                                    inputTestId={`priority-edit-emoji-${p.id}`}
                                    inputAriaLabel={`Edit emoji for priority ${p.label}`}
                                  />
                                </div>
                                <div className="kb-state-inline-editor__field">
                                  <label htmlFor={`priority-edit-label-${p.id}`}>Label</label>
                                  <input
                                    id={`priority-edit-label-${p.id}`}
                                    type="text"
                                    aria-label={`Edit label for priority ${p.label}`}
                                    data-testid={`priority-edit-label-${p.id}`}
                                    className="kb-input"
                                    value={editPriorityLabel}
                                    onChange={(e) => { setEditPriorityLabel(e.target.value); }}
                                  />
                                </div>
                                <div className="kb-state-inline-editor__field">
                                  <label htmlFor={`priority-edit-slug-${p.id}`}>Slug</label>
                                  <input
                                    id={`priority-edit-slug-${p.id}`}
                                    type="text"
                                    aria-label={`Edit slug for priority ${p.label}`}
                                    data-testid={`priority-edit-slug-${p.id}`}
                                    className="kb-input"
                                    value={editPrioritySlug}
                                    onChange={(e) => { setEditPrioritySlug(e.target.value); }}
                                  />
                                </div>
                                <div className="kb-state-inline-editor__field">
                                  <span className="kb-state-inline-editor__field-label">Color</span>
                                  <ColorPresetPicker
                                    testId={`priority-edit-color-${p.id}-input`}
                                    value={editPriorityColor}
                                    onChange={setEditPriorityColor}
                                  />
                                </div>
                                <div className="kb-state-inline-editor__field">
                                  <span className="kb-state-inline-editor__field-label">Default</span>
                                  <label className="kb-checkbox-label" htmlFor={`priority-edit-default-${p.id}`}>
                                    <input
                                      type="checkbox"
                                      id={`priority-edit-default-${p.id}`}
                                      aria-label={`Edit default for priority ${p.label}`}
                                      data-testid={`priority-edit-default-${p.id}`}
                                      checked={editPriorityIsDefault}
                                      onChange={(e) => { setEditPriorityIsDefault(e.target.checked); }}
                                    />
                                    <span>Default</span>
                                  </label>
                                </div>
                              </div>
                              <div className="kb-state-inline-editor__actions">
                                <button
                                  type="button"
                                  data-testid={`save-priority-btn-${p.id}`}
                                  className="kb-btn kb-btn-primary"
                                  onClick={() => { handleSavePriorityEdit(p.id); }}
                                >
                                  Save
                                </button>
                                <button
                                  type="button"
                                  data-testid={`cancel-priority-btn-${p.id}`}
                                  className="kb-btn kb-btn-secondary"
                                  onClick={() => { setEditingPriorityId(null); }}
                                >
                                  Cancel
                                </button>
                              </div>
                            </div>
                          </td>
                        </tr>
                      );
                    }

                    return (
                      <tr key={p.id} data-testid={`priority-row-${p.id}`}>
                        <td data-label="Order">
                          <div className="kb-table-cell-content">
                            <span className="kb-state-order-badge">{p.sort_order}</span>
                          </div>
                        </td>
                        <td data-label="Emoji">
                          <div className="kb-table-cell-content">
                            {p.emoji ? <span>{p.emoji}</span> : <span className="kb-cell-muted">None</span>}
                          </div>
                        </td>
                        <td data-label="Label">
                          <div className="kb-table-cell-content">
                            <strong>{p.label}</strong>
                          </div>
                        </td>
                        <td data-label="Slug">
                          <div className="kb-table-cell-content">
                            <code>{p.slug}</code>
                          </div>
                        </td>
                        <td data-label="Color">
                          <div className="kb-table-cell-content">
                            <ColoredPill
                              colorHex={p.color_hex}
                              testId={`priority-pill-${p.id}`}
                            />
                          </div>
                        </td>
                        <td data-label="Default">
                          <div className="kb-table-cell-content">
                            {p.is_default ? (
                              <span className="kb-state-default-pill">⭐ Default</span>
                            ) : (
                              <span className="kb-cell-muted">None</span>
                            )}
                          </div>
                        </td>
                        <td data-label="Actions">
                          <div className="kb-table-cell-content kb-table-actions-group">
                            <button
                              type="button"
                              data-testid={`edit-priority-btn-${p.id}`}
                              className="kb-btn kb-btn-secondary"
                              onClick={() => { handleStartEditPriority(p); }}
                            >
                              Edit
                            </button>
                            <button
                              type="button"
                              data-testid={`delete-priority-btn-${p.id}`}
                              className="kb-btn-danger-sm"
                              onClick={() => { handleDeletePriority(p.id); }}
                            >
                              Delete
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* 4. Labels Tab */}
        {activeTab === 'labels' && (
          <div className="kb-members-section" data-testid="labels-section">
            <div className="kb-settings-header">
              <div>
                <div className="kb-settings-title-row">
                  <h3>Project Labels</h3>
                  <FieldHelpHint
                    title="Project Labels"
                    summary="Create color-coded tags and optional mutual-exclusion groups (exclusive_group) to categorize work items cleanly."
                    docHref="/docs/studio-configuration-reference#project-labels"
                    tabbable={true}
                    testId="labels-overview-help"
                  />
                </div>
                <p className="kb-settings-subtitle">
                  Organize work items with color-coded labels and mutual-exclusion groups.
                </p>
              </div>
            </div>

            {/* Add Label Form */}
            <form className="kb-add-member-form" onSubmit={handleCreateLabel}>
              <h3>Add Label</h3>
              <div className="kb-form-row">
                <label htmlFor="label-name-input" className="kb-visually-hidden">
                  Label name
                </label>
                <input
                  type="text"
                  id="label-name-input"
                  aria-label="Label name"
                  data-testid="label-name-input"
                  className="kb-input"
                  placeholder="Label name (e.g. bug, backend)"
                  value={labelName}
                  onChange={(e) => { setLabelName(e.target.value); }}
                  required
                />
                <ColorPresetPicker
                  testId="label-color-input"
                  value={labelColor}
                  onChange={setLabelColor}
                />
                <button type="submit" data-testid="create-label-btn" className="kb-btn kb-btn-primary">
                  Add Label
                </button>
              </div>

              {/* Advanced Label Grouping (KB-ADVANCED-DISCLOSURE-03, KAN-369) */}
              <AdvancedSection
                title="Advanced Label Grouping"
                summary="Exclusive mutual exclusion label groups"
                testId="label-advanced-section"
                activeOverridesCount={labelExclusiveGroup.trim() ? 1 : 0}
                defaultOpen={false}
              >
                <div className="kb-form-group">
                  <div className="kb-settings-label-row">
                    <label htmlFor="label-exclusive-group-input">
                      Exclusive Group (optional)
                    </label>
                    <FieldHelpHint
                      title="Exclusive Group"
                      summary="Mutual exclusion group tag ensuring only one label in the group can be attached to an issue."
                      defaultValue="None (unrestricted)"
                      docHref="/docs/ticket-screen-and-work-item-features#labels"
                      forControlId="label-exclusive-group-input"
                      testId="proj-exclusive-group-help"
                    />
                  </div>
                  <input
                    id="label-exclusive-group-input"
                    type="text"
                    data-testid="label-exclusive-group-input"
                    className="kb-input"
                    placeholder="Exclusive Group (optional)"
                    value={labelExclusiveGroup}
                    onChange={(e) => { setLabelExclusiveGroup(e.target.value); }}
                  />
                </div>
              </AdvancedSection>
            </form>

            {/* Labels Table */}
            <div className="kb-table-scroll-container">
              <table className="kb-table" data-testid="labels-table">
              <thead>
                <tr>
                  <th>Label Name</th>
                  <th>Color</th>
                  <th>Exclusive Group</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {labels.map((lbl) => {
                  const isEditing = editingLabelId === lbl.id;
                  if (isEditing) {
                    return (
                      <tr key={lbl.id} data-testid={`label-row-${lbl.id}`} className="kb-state-editor-row">
                        <td colSpan={4} className="kb-state-editor-cell">
                          <div className="kb-state-inline-editor">
                            <div className="kb-state-inline-editor__header">
                              <h4 className="kb-state-inline-editor__title">Edit Label</h4>
                              <ColoredPill
                                colorHex={editLabelColor}
                                text={editLabelName || lbl.name}
                              />
                            </div>
                            <div className="kb-state-inline-editor__grid">
                              <div className="kb-state-inline-editor__field">
                                <label htmlFor={`label-edit-name-${lbl.id}`}>Label Name</label>
                                <input
                                  id={`label-edit-name-${lbl.id}`}
                                  type="text"
                                  aria-label={`Edit name for label ${lbl.name}`}
                                  data-testid={`label-edit-name-${lbl.id}`}
                                  className="kb-input"
                                  value={editLabelName}
                                  onChange={(e) => { setEditLabelName(e.target.value); }}
                                />
                              </div>
                              <div className="kb-state-inline-editor__field">
                                <span className="kb-state-inline-editor__field-label">Color</span>
                                <ColorPresetPicker
                                  testId={`label-edit-color-${lbl.id}-input`}
                                  value={editLabelColor}
                                  onChange={setEditLabelColor}
                                />
                              </div>
                              <div className="kb-state-inline-editor__field">
                                <label htmlFor={`label-edit-group-${lbl.id}`}>
                                  Exclusive Group (optional)
                                </label>
                                <input
                                  id={`label-edit-group-${lbl.id}`}
                                  type="text"
                                  aria-label={`Edit exclusive group for label ${lbl.name}`}
                                  data-testid={`label-edit-group-${lbl.id}`}
                                  className="kb-input"
                                  placeholder="Exclusive Group (optional)"
                                  value={editLabelExclusiveGroup}
                                  onChange={(e) => { setEditLabelExclusiveGroup(e.target.value); }}
                                />
                              </div>
                            </div>
                            <div className="kb-state-inline-editor__actions">
                              <button
                                type="button"
                                data-testid={`save-label-btn-${lbl.id}`}
                                className="kb-btn kb-btn-primary"
                                onClick={() => { handleSaveLabelEdit(lbl.id); }}
                              >
                                Save
                              </button>
                              <button
                                type="button"
                                data-testid={`cancel-label-btn-${lbl.id}`}
                                className="kb-btn kb-btn-secondary"
                                onClick={() => { setEditingLabelId(null); }}
                              >
                                Cancel
                              </button>
                            </div>
                          </div>
                        </td>
                      </tr>
                    );
                  }

                  return (
                    <tr key={lbl.id} data-testid={`label-row-${lbl.id}`}>
                      <td data-label="Label Name">
                        <div className="kb-table-cell-content">
                          <ColoredPill
                            colorHex={lbl.color_hex}
                            text={lbl.name}
                            testId={`label-pill-${lbl.id}`}
                          />
                        </div>
                      </td>
                      <td data-label="Color">
                        <div className="kb-table-cell-content">
                          <ColoredPill
                            colorHex={lbl.color_hex}
                            testId={`label-color-pill-${lbl.id}`}
                          />
                        </div>
                      </td>
                      <td data-label="Exclusive Group">
                        <div className="kb-table-cell-content">
                          {lbl.exclusive_group ? (
                            <span className="kb-exclusive-pill">{lbl.exclusive_group}</span>
                          ) : (
                            <span className="kb-cell-muted">None</span>
                          )}
                        </div>
                      </td>
                      <td data-label="Actions">
                        <div className="kb-table-cell-content kb-table-actions-group">
                          <button
                            type="button"
                            data-testid={`edit-label-btn-${lbl.id}`}
                            className="kb-btn kb-btn-secondary"
                            onClick={() => { handleStartEditLabel(lbl); }}
                          >
                            Edit
                          </button>
                          <button
                            type="button"
                            data-testid={`delete-label-btn-${lbl.id}`}
                            className="kb-btn-danger-sm"
                            onClick={() => { handleDeleteLabel(lbl.id); }}
                          >
                            Delete
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            </div>
          </div>
        )}

        {/* 5. Members & Access Tab */}
        {activeTab === 'members' && (
          <div className="kb-members-section" data-testid="members-section">
            <div className="kb-settings-header">
              <div>
                <div className="kb-settings-title-row">
                  <h3>Members &amp; Access</h3>
                  <FieldHelpHint
                    title="Members & Access"
                    summary="Grant Users, Groups, and Agent principals project access with explicit roles, inspect inherited permissions, and assign custom RBAC role labels."
                    docHref="/docs/studio-configuration-reference#project-members-and-access"
                    tabbable={true}
                    testId="members-overview-help"
                  />
                </div>
                <p className="kb-settings-subtitle">
                  Manage project collaborators across users, groups, and service agents.
                </p>
              </div>
            </div>

            <div className="kb-members-actions-bar">
              <button
                type="button"
                data-testid="inspect-access-btn"
                className="kb-btn kb-btn-secondary"
                onClick={handleTriggerAccessInspector}
              >
                🔍 Inspect Effective Access
              </button>
              <FieldHelpHint
                title="Inspect Effective Access"
                summary="Opens the transparent Access Manifest showing every User, Group, and Agent with direct or inherited access and their effective capability mask."
                docHref="/docs/studio-configuration-reference#project-members-and-access"
                tabbable={true}
                testId="members-inspect-access-help"
              />
            </div>

            {/* Searchable Principal Picker */}
            <form className="kb-add-member-form" onSubmit={handleAddMember}>
              <h3>Add Project Member</h3>
              <div className="kb-form-row">
                <div className="kb-principal-picker">
                  <label htmlFor="member-principal-id-input" className="kb-visually-hidden">
                    Member principal
                  </label>
                  <input
                    type="text"
                    id="member-principal-id-input"
                    aria-label="Search by name, @handle, or enter UUID"
                    data-testid="member-principal-id-input"
                    className="kb-input"
                    placeholder="Search by name, @handle, or enter UUID..."
                    value={principalSearch || newPrincipalId}
                    onChange={(e) => {
                      const val = e.target.value;
                      setPrincipalSearch(val);
                      setNewPrincipalId(val);
                      setIsPickerOpen(true);
                    }}
                    onFocus={() => { setIsPickerOpen(true); }}
                    required
                  />
                  {isPickerOpen && principalsList.length > 0 && (
                    <div
                      className="kb-principal-dropdown"
                      role="listbox"
                      aria-label="Matching principals"
                      data-testid="principal-picker-dropdown"
                      onMouseDown={(e) => { e.preventDefault(); }}
                    >
                      {filteredPrincipals.slice(0, 10).map((p) => (
                        <div
                          key={p.id}
                          role="option"
                          aria-selected={newPrincipalId === p.id}
                          tabIndex={0}
                          className="kb-principal-item"
                          data-testid={`principal-option-${p.id}`}
                          onClick={() => {
                            setNewPrincipalId(p.id);
                            setPrincipalSearch(p.display_name);
                            setIsPickerOpen(false);
                          }}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault();
                              setNewPrincipalId(p.id);
                              setPrincipalSearch(p.display_name);
                              setIsPickerOpen(false);
                            } else if (e.key === 'Escape') {
                              e.preventDefault();
                              setIsPickerOpen(false);
                            }
                          }}
                        >
                          {p.principal_type === 'AGENT' || p.principal_type === 'GROUP' ? (
                            <span>
                              {p.principal_type === 'AGENT' ? '🤖' : '👥'}
                            </span>
                          ) : (
                            <UserAvatar
                              size="sm"
                              avatarUrl={p.avatar_url}
                              displayName={p.display_name}
                              handle={p.handle ?? p.principal}
                              email={p.email}
                              principalId={p.id}
                            />
                          )}
                          <span className="kb-principal-name">{p.display_name}</span>
                          {formatPrincipalHandle(p.handle, p.principal) && (
                            <span className="kb-principal-handle">
                              {formatPrincipalHandle(p.handle, p.principal)}
                            </span>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="kb-inline-control-help">
                  <label htmlFor="member-role-select" className="kb-visually-hidden">
                    Member role
                  </label>
                  <select
                    id="member-role-select"
                    aria-label="Member role"
                    data-testid="member-role-select"
                    className="kb-select"
                    value={newRole}
                    onChange={(e) => {
                      setNewRole(e.target.value as 'PROJECT_ADMIN' | 'MEMBER' | 'VIEWER');
                    }}
                  >
                    <option value="MEMBER">Member (Read &amp; Write)</option>
                    <option value="PROJECT_ADMIN">Project Admin (Full Control)</option>
                    <option value="VIEWER">Viewer (Read-Only)</option>
                  </select>
                  <FieldHelpHint
                    title="Member Role"
                    summary="Determines baseline project permissions: Viewer (read-only), Member (create and edit work items), or Project Admin (full project governance)."
                    validValues={['MEMBER', 'PROJECT_ADMIN', 'VIEWER']}
                    defaultValue="Member (Read & Write)"
                    docHref="/docs/studio-configuration-reference#project-members-and-access"
                    forControlId="member-role-select"
                    testId="member-role-help"
                  />
                </div>

                <button
                  type="submit"
                  data-testid="add-member-submit-btn"
                  className="kb-btn kb-btn-primary"
                  disabled={isAddingMember}
                >
                  {isAddingMember ? 'Adding...' : 'Add Member'}
                </button>
              </div>
            </form>

            <div className="kb-table-scroll-container">
              <table className="kb-table" data-testid="members-table">
              <thead>
                <tr>
                  <th>Principal</th>
                  <th>Role</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {members.map((m) => (
                  <tr key={m.id || m.principal_id}>
                    <td data-label="Principal">
                      <div className="kb-table-cell-content">
                        {(!('principal_type' in m) ||
                          (m as { principal_type?: string }).principal_type === 'USER' ||
                          !(m as { principal_type?: string }).principal_type) && (
                          <UserAvatar
                            size="md"
                            avatarUrl={(m as { avatar_url?: string | null }).avatar_url}
                            displayName={m.display_name}
                            handle={m.handle ?? m.principal}
                            principalId={m.principal_id}
                          />
                        )}
                        <strong>{m.display_name ?? m.principal_id}</strong>
                        {formatPrincipalHandle(m.handle, m.principal) && (
                          <span className="kb-principal-handle">
                            {' '}({formatPrincipalHandle(m.handle, m.principal)})
                          </span>
                        )}
                      </div>
                    </td>
                    <td data-label="Role">
                      <div className="kb-table-cell-content">
                        <span
                          data-testid="member-role-badge"
                          className={`kb-role-badge kb-role-${((m.role as string | null | undefined) ?? '').toLowerCase()}`}
                        >
                          {(m.role as string | null | undefined) ?? 'None'}
                        </span>
                        <RoleLabelPicker principalId={m.principal_id} />
                      </div>
                    </td>
                    <td data-label="Actions">
                      <div className="kb-table-cell-content kb-table-actions-group">
                        <button
                          type="button"
                          data-testid={`remove-member-${m.principal_id}`}
                          className="kb-btn-danger-sm"
                          onClick={() => { handleRemoveMember(m.principal_id); }}
                        >
                          Remove
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            </div>
          </div>
        )}

        {/* 6. Roles & Permissions, MCP Keys, Workflow Automation, and Custom Fields Tabs */}
        {activeTab === 'roles' && (
          <div className="kb-settings-section" data-testid="project-roles-section">
            <div className="kb-settings-header">
              <div>
                <div className="kb-settings-title-row">
                  <h3>Roles &amp; Permissions</h3>
                  <FieldHelpHint
                    title="Project Roles & Permissions"
                    summary="Customize role capability masks for this project using the Narrative RBAC Policy Builder. Assign users, groups, and agents on the Members & Access tab."
                    docHref="/docs/role-and-permission-matrix#granular-rbac-policy-builder"
                    tabbable={true}
                    testId="project-roles-overview-help"
                  />
                </div>
                <p className="kb-settings-subtitle kb-roles-section-subtitle" data-testid="project-roles-subtitle">
                  Configure which capabilities each role tier grants in this project; assign specific users, groups, and agents on the Members &amp; Access tab.
                </p>
              </div>
            </div>
            <RbacPolicyBuilder
              projectId={project?.id}
              isServerAdmin={isServerAdmin}
              initialRoleTier="project admin"
            />
          </div>
        )}

        {activeTab === 'mcp' && (
          <div className="kb-settings-section" data-testid="project-mcp-section">
            {renderWithQueryClient(
              <McpAccessStudio
                tier="project"
                embedded
                projectKeyOverride={projectKey}
              />,
            )}
          </div>
        )}

        {activeTab === 'public-share' && (
          <div className="kb-settings-section" data-testid="project-public-share-section">
            <ProjectPublicSharePanel
              projectKey={projectKey}
              isWorkspaceAdmin={isServerAdmin || isWorkspaceAdmin}
              effectiveFeatures={effectiveProjectFeatures}
              onActiveCountChange={setActivePublicShareCount}
            />
          </div>
        )}

        {activeTab === 'workflows' && (
          <div className="kb-settings-section" data-testid="project-workflows-section">
            {renderWithQueryClient(
              <WorkflowStudioPage
                projectKeyOverride={projectKey}
                isAdmin={true}
                embedded
              />,
            )}
          </div>
        )}

        {activeTab === 'custom-fields' && (
          <div className="kb-settings-section" data-testid="project-custom-fields-section">
            {renderWithQueryClient(
              <CustomFieldDefinitionEditor
                projectKey={projectKey}
                isAdmin={true}
                embedded
              />,
            )}
          </div>
        )}

        {/* 7. Trash & Retention Tab */}
        {activeTab === 'trash' && (
          <div className="kb-members-section" data-testid="trash-section">
            <div className="kb-settings-header">
              <div>
                <div className="kb-settings-title-row">
                  <h3>Project Trash &amp; Retention</h3>
                  <FieldHelpHint
                    title="Project Trash & Retention"
                    summary="Inspect soft-deleted issues, cycles, modules, stickies, and docs with remaining retention days and 1-click restoration before automated purge."
                    docHref="/docs/studio-configuration-reference#project-trash-and-retention"
                    tabbable={true}
                    testId="trash-overview-help"
                  />
                </div>
                <p className="kb-settings-subtitle">
                  Soft-deleted work items, cycles, modules, stickies, and docs. Restorable before
                  retention period expires.
                </p>
              </div>
            </div>

            {/* Filter Pills */}
            <div className="kb-trash-filters">
              {['all', 'issue', 'cycle', 'module', 'sticky', 'doc'].map((kind) => (
                <button
                  key={kind}
                  type="button"
                  data-testid={`trash-filter-${kind}`}
                  className={`kb-trash-filter-btn ${trashKindFilter === kind ? 'kb-trash-filter-btn-active' : ''}`}
                  onClick={() => { setTrashKindFilter(kind); }}
                >
                  {kind === 'all'
                    ? 'All'
                    : kind.charAt(0).toUpperCase() + kind.slice(1) + 's'}
                </button>
              ))}
            </div>

            {filteredTrashed.length === 0 ? (
              <div className="kb-trash-empty" data-testid="trash-empty-state">
                No trashed items in this project.
              </div>
            ) : (
              <div className="kb-table-scroll-container">
                <table className="kb-table" data-testid="trash-items-table">
                <thead>
                  <tr>
                    <th>Type</th>
                    <th>Key / Identifier</th>
                    <th>Title / Summary</th>
                    <th>Retention Remaining</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredTrashed.map((item) => (
                    <tr key={item.id} data-testid={`trash-row-${item.id}`}>
                      <td data-label="Type">
                        <div className="kb-table-cell-content">
                          <span className="kb-role-badge kb-role-member">
                            {item.kind === 'issue'
                              ? '📋 Issue'
                              : item.kind === 'cycle'
                                ? '🔄 Cycle'
                                : item.kind === 'module'
                                  ? '🧩 Module'
                                  : item.kind === 'sticky'
                                    ? '🟨 Sticky'
                                    : item.kind === 'doc' || item.kind === 'page'
                                      ? '📄 Doc'
                                      : `📁 ${item.kind}`}
                          </span>
                        </div>
                      </td>
                      <td data-label="Key / Identifier">
                        <div className="kb-table-cell-content">
                          <strong data-testid="trash-item-key">{item.key}</strong>
                        </div>
                      </td>
                      <td data-label="Title / Summary">
                        <div className="kb-table-cell-content">
                          <span data-testid="trash-item-title">{item.title}</span>
                        </div>
                      </td>
                      <td data-label="Retention Remaining">
                        <div className="kb-table-cell-content">
                          <span
                            data-testid="trash-remaining-days"
                            className={`kb-retention-pill ${item.remaining_days <= 3 ? 'kb-retention-pill-expired' : ''}`}
                          >
                            {item.remaining_days > 0
                              ? `${String(item.remaining_days)} days remaining`
                              : 'Expires today'}
                          </span>
                        </div>
                      </td>
                      <td data-label="Actions">
                        <div className="kb-table-cell-content kb-table-actions-group">
                          <button
                            type="button"
                            data-testid={`restore-btn-${item.id}`}
                            className="kb-btn kb-btn-secondary"
                            onClick={() => { handleRestoreItem(item); }}
                          >
                            ↩️ Restore
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
            )}
          </div>
        )}

        {activeTab === 'ai-agents' && (
          <div className="kb-project-ai-agents-section" data-testid="project-ai-agents-section">
            <div className="kb-settings-header">
              <div className="kb-settings-title-row">
                <h3>AI &amp; Agents</h3>
                <FieldHelpHint
                  title="Project AI & Agents"
                  summary="Configure project-scoped AI provider overrides, autonomous agent definitions, and the local-folder /llms.txt agent onboarding prompt."
                  docHref="/docs/multi-provider-ai-engine-and-runners#agent-definitions-studio"
                  tabbable={true}
                  testId="project-ai-agents-overview-help"
                />
              </div>
            </div>
            <AgentOnboardingPromptCard projectKey={projectKey} />
            <div className="kb-project-agents-container">
              <AiStudioPage projectId={project?.id} showSubnav={false} />
            </div>
            <div className="kb-project-agents-container">
              <AgentStudioPage projectId={project?.id} />
            </div>
          </div>
        )}

        {/* 8. Danger Zone Tab */}
        {activeTab === 'danger' && (
          <div className="kb-danger-zone" data-testid="danger-section">
            <Callout variant="danger" title="Move Project to Trash" testId="danger-header-callout">
              Deleting this project moves all associated work items, cycles, modules, and docs to
              trash according to retention policies.
            </Callout>

            {dangerError && (
              <div className="kb-settings-alert kb-settings-alert-error" role="alert">
                {dangerError}
              </div>
            )}

            {dangerStage === 'idle' && (
              <div className="kb-danger-buttons-row">
                <div className="kb-danger-card kb-danger-card-trash" data-testid="danger-card-trash">
                  <div className="kb-settings-label-row kb-danger-card-header">
                    <span className="kb-label">Stage 1: Soft Delete to Trash</span>
                    <FieldHelpHint
                      title="Move Project to Trash"
                      summary="Two-stage soft deletion that moves the project and all child items into Trash according to workspace retention days."
                      caution="Requires typing the exact confirmation phrase."
                      docHref="/docs/studio-configuration-reference#project-danger-zone-and-deletion"
                      tabbable={true}
                      testId="danger-trash-overview-help"
                    />
                  </div>
                  <button
                    type="button"
                    data-testid="request-delete-btn"
                    className="kb-btn kb-btn-danger"
                    onClick={() => { handleRequestDelete('trash'); }}
                  >
                    🗑️ Move Project to Trash...
                  </button>
                </div>

                {isServerAdmin && (
                  <div className="kb-danger-purge-container kb-danger-card kb-danger-card-purge" data-testid="danger-card-purge">
                    <div className="kb-settings-label-row kb-danger-card-header">
                      <span className="kb-label">Stage 2: Permanent Purge</span>
                      <FieldHelpHint
                        title="Permanent Purge"
                        summary="Irreversibly destroys a trashed project and all associated records. Requires SERVER_ADMIN privileges, fresh AAL2 step-up, and prior Stage 1 trash placement."
                        caution="Cannot be undone once executed."
                        docHref="/docs/studio-configuration-reference#project-danger-zone-and-deletion"
                        tabbable={true}
                        testId="danger-purge-overview-help"
                      />
                    </div>
                    <button
                      type="button"
                      data-testid="request-purge-btn"
                      className="kb-btn kb-btn-danger kb-btn-purge"
                      disabled={!isProjectTrashed}
                      aria-disabled={!isProjectTrashed}
                      onClick={() => {
                        handleRequestDelete('permanent_purge');
                      }}
                    >
                      💥 Permanently Purge Project (Irreversible)...
                    </button>
                    {!isProjectTrashed && (
                      <p className="kb-danger-purge-hint" data-testid="purge-disabled-hint">
                        Stage 1 (Move Project to Trash) must be completed before permanent purge.
                      </p>
                    )}
                  </div>
                )}
              </div>
            )}

            {dangerStage === 'requested' && destructiveToken && (
              <div
                className={`kb-danger-confirm-card ${destructiveToken.mode === 'permanent_purge' ? 'kb-danger-card-purge' : 'kb-danger-card-trash'}`}
                data-testid="danger-confirm-card"
              >
                <h4>
                  {destructiveToken.mode === 'permanent_purge'
                    ? 'Stage 2: Confirm PERMANENT Project Purge (IRREVERSIBLE)'
                    : 'Stage 2: Confirm Project Deletion'}
                </h4>
                <div className="kb-blast-radius-box">
                  <p>
                    <strong>Impacted Objects:</strong>
                  </p>
                  {typeof destructiveToken.blast_summary === 'string' ? (
                    <p data-testid="blast-summary-text">{destructiveToken.blast_summary}</p>
                  ) : (
                    <div className="kb-blast-radius-counters" data-testid="blast-radius-counters">
                      <span className="kb-blast-pill" data-testid="blast-count-issues">
                        Work Items: {typeof destructiveToken.blast_summary.issues_count === 'number' ? destructiveToken.blast_summary.issues_count : 0}
                      </span>
                      <span className="kb-blast-pill" data-testid="blast-count-docs">
                        Docs / Pages: {typeof destructiveToken.blast_summary.docs_count === 'number'
                          ? destructiveToken.blast_summary.docs_count
                          : typeof destructiveToken.blast_summary.pages_count === 'number'
                          ? destructiveToken.blast_summary.pages_count
                          : 0}
                      </span>
                      <span className="kb-blast-pill" data-testid="blast-count-stickies">
                        Stickies: {typeof destructiveToken.blast_summary.stickies_count === 'number' ? destructiveToken.blast_summary.stickies_count : 0}
                      </span>
                      <span className="kb-blast-pill" data-testid="blast-count-modules">
                        Modules: {typeof destructiveToken.blast_summary.modules_count === 'number' ? destructiveToken.blast_summary.modules_count : 0}
                      </span>
                    </div>
                  )}
                </div>

                <p className="kb-confirm-prompt">
                  To confirm, please type exact phrase: <code>{destructiveToken.confirm_phrase}</code>
                </p>

                <label htmlFor="confirm-phrase-input" className="kb-visually-hidden">
                  Confirmation phrase
                </label>
                <input
                  type="text"
                  id="confirm-phrase-input"
                  aria-label="Confirmation phrase"
                  data-testid="confirm-phrase-input"
                  className="kb-input"
                  placeholder="Type confirmation phrase exactly"
                  value={enteredPhrase}
                  onChange={(e) => { setEnteredPhrase(e.target.value); }}
                />

                <label htmlFor="danger-reason-input" className="kb-visually-hidden">
                  Reason for deletion
                </label>
                <input
                  type="text"
                  id="danger-reason-input"
                  aria-label="Reason for deletion"
                  data-testid="danger-reason-input"
                  className="kb-input kb-danger-reason-input"
                  placeholder="Reason for deletion (optional, min 10 chars)"
                  value={dangerReason}
                  onChange={(e) => { setDangerReason(e.target.value); }}
                />

                <div className="kb-danger-actions">
                  <button
                    type="button"
                    data-testid="execute-delete-btn"
                    className="kb-btn kb-btn-danger"
                    disabled={enteredPhrase.trim() !== destructiveToken.confirm_phrase}
                    onClick={handleExecuteDelete}
                  >
                    {destructiveToken.mode === 'permanent_purge'
                      ? 'Confirm Permanent Purge'
                      : 'Confirm Permanent Deletion'}
                  </button>
                  <button
                    type="button"
                    data-testid="cancel-delete-btn"
                    className="kb-btn kb-btn-secondary"
                    onClick={() => {
                      setDangerStage('idle');
                      setDestructiveToken(null);
                      setEnteredPhrase('');
                      setDangerReason('');
                    }}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      <DeleteAuditModal
        isOpen={Boolean(auditModalKind && auditModalItem)}
        onClose={() => {
          setAuditModalKind(null);
          setAuditModalItem(null);
        }}
        onConfirmedDelete={handleConfirmedDelete}
        kind={auditModalKind ?? 'state'}
        item={auditModalItem}
        projectKey={projectKey}
      />
    </div>
  );
}

export default ProjectSettingsPage;
