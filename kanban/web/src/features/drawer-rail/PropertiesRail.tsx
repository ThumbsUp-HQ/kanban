import React, { useEffect, useState, type JSX } from 'react';
import type { IssueDetail } from '../drawer/slots';
import {
  addAssignee,
  createProjectLabel,
  fetchAssigneeSuggestions,
  fetchProjectCycles,
  fetchProjectLabels,
  fetchProjectMetadata,
  fetchProjectModules,
  fetchProjectPriorities,
  fetchProjectWorkflowStates,
  overrideCreator,
  patchIssue,
  removeAssignee,
  updateIssueModules,
  type AssigneeItem,
  type ProjectCycle,
  type ProjectLabel,
  type ProjectMetadata,
  type ProjectModule,
  type ProjectPriority,
  type ProjectWorkflowState,
} from './railApi';
import { StatePriorityRows } from './StatePriorityRows';
import { AssigneesRow } from './AssigneesRow';
import { CreatedByRow } from './CreatedByRow';
import { DatesCycleModulesRows } from './DatesCycleModulesRows';
import { ParentLabelsRows } from './ParentLabelsRows';
import { CustomFieldsRailSection } from '../custom-fields/CustomFieldsRailSection';
import { EmojiHint } from '../../components/emoji/EmojiHint';
import type { EmojiKey } from '../../components/emoji/emojiRegistry';
import { GateStatusPill } from '../gates/GateStatusPill';
import { canModifyIssueField, hasIssuePermission } from '../drawer/permissions';
import { useProjectRouteContext } from '../../app/ProjectRouteContext';
import { AdvancedSection } from '../../ui/AdvancedSection';
import './PropertiesRail.css';

const READONLY_DEFAULT_STATES: ProjectWorkflowState[] = [
  { id: 'state-backlog', name: 'Backlog', group: 'backlog' },
  { id: 'state-todo', name: 'Todo', group: 'unstarted' },
  { id: 'state-in-progress', name: 'In Progress', group: 'started' },
  { id: 'state-in-review', name: 'In Review', group: 'started' },
  { id: 'state-done', name: 'Done', group: 'completed' },
  { id: 'state-canceled', name: 'Canceled', group: 'cancelled' },
];

const READONLY_STATE_GROUPS: { key: ProjectWorkflowState['group']; label: string }[] = [
  { key: 'backlog', label: 'Backlog' },
  { key: 'unstarted', label: 'Unstarted' },
  { key: 'started', label: 'Started' },
  { key: 'completed', label: 'Completed' },
  { key: 'cancelled', label: 'Cancelled' },
];

const PRIORITY_EMOJI_KIND: Record<string, EmojiKey> = {
  urgent: 'priorityUrgent',
  high: 'priorityHigh',
  medium: 'priorityMedium',
  low: 'priorityLow',
};

function formatStateLabel(
  state?: { id?: string | undefined; name: string; emoji?: string | null | undefined } | null,
): string {
  if (!state?.name) return 'Unset';
  const emoji = state.emoji?.trim();
  return emoji ? `${emoji} ${state.name}` : state.name;
}

function formatPriorityLabel(
  slug: string,
  priority?: { emoji?: string; icon?: string; label?: string; name?: string } | null,
): string {
  if (!priority) return 'None';
  const icon = priority.emoji ?? priority.icon ?? '';
  const name = priority.label ?? priority.name ?? slug;
  return `${icon} ${name}`.trim();
}

function formatModuleLabel(mod?: { name: string; emoji?: string | null }): string {
  return mod ? `${mod.emoji ?? '🧩'} ${mod.name}` : '';
}

function formatCycleLabel(cycle?: ProjectCycle | null): string {
  if (!cycle) return '';
  const status = cycle.status ? ` [${cycle.status}]` : '';
  const count =
    cycle.issue_count !== undefined
      ? ` (${String(cycle.completed_count ?? 0)}/${String(cycle.issue_count)})`
      : '';
  return `${cycle.name}${status}${count}`;
}

export function runIfAllowed<T>(
  allowed: boolean,
  fn: () => Promise<T>,
): Promise<T | undefined> {
  if (!allowed) return Promise.resolve(undefined);
  return fn();
}

export interface PropertiesRailProps {
  issue: IssueDetail;
  projectMetadata?: ProjectMetadata | undefined;
  onIssueUpdate?: ((updated: IssueDetail) => void) | undefined;
  defaultAdvancedOpen?: boolean | undefined;
}

export function PropertiesRail({
  issue: initialIssue,
  projectMetadata: initialMetadata,
  onIssueUpdate,
  defaultAdvancedOpen,
}: PropertiesRailProps): JSX.Element {
  const [currentIssue, setCurrentIssue] = useState<IssueDetail>(initialIssue);
  const [prevInitialIssue, setPrevInitialIssue] = useState<IssueDetail>(initialIssue);
  if (initialIssue !== prevInitialIssue) {
    setPrevInitialIssue(initialIssue);
    setCurrentIssue(initialIssue);
  }

  const [metadata, setMetadata] = useState<ProjectMetadata | undefined>(initialMetadata);
  const [workflowStates, setWorkflowStates] = useState<ProjectWorkflowState[]>(
    initialMetadata?.states ?? [],
  );
  const [priorities, setPriorities] = useState<ProjectPriority[]>(initialMetadata?.priorities ?? []);
  const [modules, setModules] = useState<ProjectModule[]>([]);
  const [cycles, setCycles] = useState<ProjectCycle[]>([]);
  const [labels, setLabels] = useState<ProjectLabel[]>(initialMetadata?.labels ?? []);

  const rawProject = currentIssue.project_key;
  const projectKey: string =
    rawProject && rawProject !== 'undefined'
      ? rawProject
      : (currentIssue.key.includes('-') ? (currentIssue.key.split('-')[0] ?? '') : '');
  const capabilities = Array.isArray(currentIssue.capabilities) ? currentIssue.capabilities : [];
  const normalizedIssue = { ...currentIssue, capabilities };
  const canTransition =
    hasIssuePermission(normalizedIssue, 'issue:transition') ||
    (!Array.isArray(normalizedIssue.issue_permissions) &&
      canModifyIssueField(normalizedIssue, 'state'));
  const isAdmin = capabilities.includes('ADMIN');
  const canEditPriority = canModifyIssueField(normalizedIssue, 'priority');
  const canEditAssignees = canModifyIssueField(normalizedIssue, 'assignees');
  const canEditDatesCycles =
    canModifyIssueField(normalizedIssue, 'dates') ||
    canModifyIssueField(normalizedIssue, 'cycle_id') ||
    canModifyIssueField(normalizedIssue, 'modules');
  const canEditParentLabels =
    canModifyIssueField(normalizedIssue, 'parent_id') ||
    canModifyIssueField(normalizedIssue, 'label_ids');
  const isIssueEditLocked =
    Boolean(currentIssue.archived_at) || Boolean(currentIssue.pending_gate);
  const canEditCustomFields =
    canModifyIssueField(normalizedIssue, 'custom_fields') && !isIssueEditLocked;

  const routeCtx = useProjectRouteContext();
  const modulesEnabled =
    (metadata?.effective_features?.modules ??
      metadata?.modules_enabled ??
      initialMetadata?.effective_features?.modules ??
      initialMetadata?.modules_enabled ??
      (routeCtx.projectKey === projectKey ? routeCtx.effectiveFeatures?.modules : undefined)) !==
    false;
  const cyclesEnabled =
    (metadata?.effective_features?.cycles ??
      initialMetadata?.effective_features?.cycles ??
      (routeCtx.projectKey === projectKey ? routeCtx.effectiveFeatures?.cycles : undefined)) !==
    false;

  const customFieldsObj = currentIssue.custom_fields as Record<string, unknown> | undefined;
  const customFieldsCount = customFieldsObj
    ? Object.keys(customFieldsObj).filter(
        (k) =>
          customFieldsObj[k] !== undefined &&
          customFieldsObj[k] !== null &&
          customFieldsObj[k] !== '',
      ).length
    : 0;
  const provenanceOverrideCount = currentIssue.provenance?.overridden ? 1 : 0;
  const rawLinks = Array.isArray(currentIssue.links) ? currentIssue.links : [];
  const devLinksCount = rawLinks.filter((l: unknown) => {
    if (!l || typeof l !== 'object') return false;
    const linkType = (l as { link_type?: unknown }).link_type;
    return linkType === 'branch' || linkType === 'pr' || linkType === 'development';
  }).length;
  const activeAdvancedCount = customFieldsCount + provenanceOverrideCount + devLinksCount;

  // Fetch project auxiliary configuration
  useEffect(() => {
    let isMounted = true;
    async function loadAux(): Promise<void> {
      if (!projectKey || projectKey === 'undefined') {
        return;
      }
      let resolvedMeta = initialMetadata;
      try {
        if (resolvedMeta?.modules_enabled === undefined) {
          const fetched = await fetchProjectMetadata(projectKey);
          resolvedMeta = resolvedMeta ? { ...resolvedMeta, ...fetched } : fetched;
          if (isMounted) {
            setMetadata(resolvedMeta);
            if (resolvedMeta.states && resolvedMeta.states.length > 0) {
              setWorkflowStates(resolvedMeta.states);
            }
          }
        }
      } catch {
        // Fallback gracefully
      }

      if (!resolvedMeta?.states || resolvedMeta.states.length === 0) {
        try {
          const sts = await fetchProjectWorkflowStates(projectKey);
          if (isMounted && Array.isArray(sts) && sts.length > 0) {
            setWorkflowStates(sts);
          }
        } catch {
          // Ignore in offline/mocked tests
        }
      }

      const shouldLoadCycles =
        (resolvedMeta?.effective_features?.cycles ??
          (routeCtx.projectKey === projectKey ? routeCtx.effectiveFeatures?.cycles : undefined)) !==
        false;
      try {
        const [prios, lbls, cycs] = await Promise.all([
          fetchProjectPriorities(projectKey).catch(() => []),
          fetchProjectLabels(projectKey).catch(() => []),
          shouldLoadCycles ? fetchProjectCycles(projectKey).catch(() => []) : Promise.resolve([]),
        ]);
        if (isMounted) {
          if (prios.length > 0) setPriorities(prios);
          if (lbls.length > 0) setLabels(lbls);
          if (cycs.length > 0) setCycles(cycs);
        }
      } catch {
        // Ignore in tests
      }

      const shouldLoadModules =
        (resolvedMeta?.effective_features?.modules ?? resolvedMeta?.modules_enabled) === true;
      if (shouldLoadModules) {
        try {
          const mods = await fetchProjectModules(projectKey);
          if (isMounted) setModules(mods);
        } catch {
          // Ignore
        }
      }
    }

    void loadAux();
    return () => {
      isMounted = false;
    };
  }, [projectKey, initialMetadata, routeCtx.projectKey, routeCtx.effectiveFeatures?.cycles]);

  const updateLocalIssue = (patch: Partial<IssueDetail>): void => {
    setCurrentIssue((prev) => {
      const updated: IssueDetail = { ...prev, ...patch };
      if (onIssueUpdate) {
        onIssueUpdate(updated);
      }
      return updated;
    });
  };

  const effectiveStates =
    workflowStates.length > 0 ? workflowStates : metadata?.states;
  const selectableStates =
    effectiveStates && effectiveStates.length > 0 ? effectiveStates : READONLY_DEFAULT_STATES;
  const currentStateObj =
    selectableStates.find((s) => s.id === currentIssue.state?.id) ??
    selectableStates.find((s) => s.name === currentIssue.state?.name);
  const stateDisplayText = formatStateLabel(currentStateObj ?? currentIssue.state);
  const currentPrioritySlug = currentIssue.priority?.slug ?? 'none';
  const currentPriorityObj = priorities.find((p) => p.slug === currentPrioritySlug);
  const priorityDisplayText = formatPriorityLabel(
    currentPrioritySlug,
    currentPriorityObj ?? currentIssue.priority,
  );
  const activePriorityEmojiKind = PRIORITY_EMOJI_KIND[currentPrioritySlug.toLowerCase()];
  const gateStatusField = (currentIssue as { gate_status?: string | null }).gate_status;
  const isReworkTripped = Boolean(currentIssue.rework_tripped_at);
  const showPendingGate =
    !isReworkTripped && (Boolean(currentIssue.pending_gate) || gateStatusField === 'pending');
  const showRejectedGate =
    !isReworkTripped &&
    !showPendingGate &&
    (currentIssue.latest_gate_verdict?.decision === 'reject' ||
      gateStatusField === 'rejected' ||
      gateStatusField === 'vetoed');
  const showApprovedGate =
    !isReworkTripped &&
    !showPendingGate &&
    (currentIssue.latest_gate_verdict?.decision === 'approve' ||
      gateStatusField === 'approved');
  const startDateValue = currentIssue.start_date ?? '';
  const dueDateValue = currentIssue.due_date ?? '';
  const stateGroup = currentIssue.state?.group ?? '';
  const isStateResolved = stateGroup === 'completed' || stateGroup === 'cancelled';
  const nowDate = new Date();
  const todayStr = `${String(nowDate.getFullYear())}-${String(nowDate.getMonth() + 1).padStart(2, '0')}-${String(nowDate.getDate()).padStart(2, '0')}`;
  const isOverdueReadonly = Boolean(dueDateValue && dueDateValue < todayStr && !isStateResolved);
  const rawModuleIds =
    currentIssue.module_ids ??
    currentIssue.modules?.map((m) => m.id) ??
    (typeof currentIssue.module_id === 'string' && currentIssue.module_id
      ? [currentIssue.module_id]
      : []);
  const matchedModule = modules.find((m) => rawModuleIds.includes(m.id)) ?? currentIssue.modules?.[0];
  const moduleDisplayText = formatModuleLabel(matchedModule);
  const rawCycleId = currentIssue.cycle_id ?? currentIssue.cycle?.id ?? '';
  const matchedCycle =
    cycles.find((c) => c.id === rawCycleId || c.name === rawCycleId) ?? currentIssue.cycle;
  const cycleDisplayText = formatCycleLabel(matchedCycle);
  const hasAssignees = Array.isArray(currentIssue.assignees) && currentIssue.assignees.length > 0;

  const handleStateChange = async (stateId: string): Promise<void> => {
    await runIfAllowed(canTransition, async () => {
      const selectedState = effectiveStates?.find((s) => s.id === stateId);
      updateLocalIssue({
        state: selectedState
          ? {
              id: selectedState.id,
              name: selectedState.name,
              group: selectedState.group,
              emoji: selectedState.emoji ?? null,
              color_hex: selectedState.color_hex ?? null,
            }
          : { id: stateId, name: stateId, group: 'started' },
      });
      try {
        await patchIssue(currentIssue.key, { state_id: stateId }, currentIssue.etag);
      } catch {
        // Keep optimistic
      }
    });
  };

  const handlePriorityChange = async (prioritySlug: string): Promise<void> => {
    await runIfAllowed(canEditPriority, async () => {
      const found = priorities.find((p) => p.slug === prioritySlug);
      updateLocalIssue({
        priority: {
          slug: prioritySlug,
          label: found?.label ?? found?.name ?? prioritySlug,
          emoji: found?.emoji ?? found?.icon ?? '',
          sort_order: found?.sort_order ?? 1,
        },
      });
      try {
        await patchIssue(currentIssue.key, { priority: prioritySlug }, currentIssue.etag);
      } catch {
        // Keep optimistic
      }
    });
  };

  const handleAddAssignee = async (payload: { principal?: string; free_text?: string }): Promise<void> => {
    await runIfAllowed(canEditAssignees, async () => {
      const res = await addAssignee(currentIssue.key, payload);
      const existing: AssigneeItem[] = currentIssue.assignees as AssigneeItem[];
      updateLocalIssue({ assignees: [...existing, res] });
    });
  };

  const handleRemoveAssignee = async (assigneeId: string): Promise<void> => {
    await runIfAllowed(canEditAssignees, async () => {
      await removeAssignee(currentIssue.key, assigneeId);
      const existing: AssigneeItem[] = currentIssue.assignees as AssigneeItem[];
      updateLocalIssue({ assignees: existing.filter((a) => a.id !== assigneeId) });
    });
  };

  const handleOverrideCreator = async (payload: { created_by: string; reason: string }): Promise<void> => {
    await runIfAllowed(isAdmin, async () => {
      const updated = await overrideCreator(currentIssue.key, payload);
      updateLocalIssue({
        provenance: updated.provenance ?? {
          created_by: { handle: payload.created_by },
          overridden: true,
          reason: payload.reason,
        },
      });
    });
  };

  const handleUpdateDates = async (dates: {
    start_date?: string | null | undefined;
    due_date?: string | null | undefined;
  }): Promise<void> => {
    await runIfAllowed(canEditDatesCycles, async () => {
      updateLocalIssue({
        start_date: dates.start_date ?? null,
        due_date: dates.due_date ?? null,
      });
      try {
        const updated = await patchIssue(currentIssue.key, dates, currentIssue.etag);
        if (updated.etag) {
          updateLocalIssue({ etag: updated.etag });
        }
      } catch {
        // Keep optimistic
      }
    });
  };

  const handleUpdateModules = async (moduleIds: string[]): Promise<void> => {
    await runIfAllowed(canEditDatesCycles, async () => {
      const selectedMods = modules.filter((m) => moduleIds.includes(m.id));
      updateLocalIssue({
        module_ids: moduleIds,
        modules: selectedMods.map((m) => ({ id: m.id, name: m.name })),
      });
      try {
        await updateIssueModules(currentIssue.key, moduleIds);
      } catch {
        // Keep optimistic
      }
    });
  };

  const handleUpdateCycle = async (cycleId: string | null): Promise<void> => {
    await runIfAllowed(canEditDatesCycles, async () => {
      const foundCycle = cycles.find((c) => c.id === cycleId);
      updateLocalIssue({
        cycle_id: cycleId,
        cycle: foundCycle ? { id: foundCycle.id, name: foundCycle.name } : null,
      });
      try {
        const updated = await patchIssue(currentIssue.key, { cycle_id: cycleId }, currentIssue.etag);
        if (updated.etag) {
          updateLocalIssue({ etag: updated.etag });
        }
      } catch {
        // Keep optimistic
      }
    });
  };

  const handleUpdateParent = async (parentKey: string | null): Promise<void> => {
    await runIfAllowed(canEditParentLabels, async () => {
      updateLocalIssue({
        parent: parentKey ? { key: parentKey, restricted: false } : null,
      });
      await patchIssue(currentIssue.key, { parent: parentKey }, currentIssue.etag);
    });
  };

  const handleUpdateLabels = async (labelIds: string[]): Promise<void> => {
    await runIfAllowed(canEditParentLabels, async () => {
      updateLocalIssue({ label_ids: labelIds });
      await patchIssue(currentIssue.key, { label_ids: labelIds }, currentIssue.etag);
    });
  };

  const handleCreateLabel = async (name: string, colorHex = '#3b82f6'): Promise<ProjectLabel> => {
    const created = await runIfAllowed(canEditParentLabels, () =>
      createProjectLabel(projectKey, { name, color_hex: colorHex }),
    );
    if (!created) {
      throw new Error('Forbidden: label creation requires edit permission.');
    }
    setLabels((prev) => [...prev, created]);
    return created;
  };

  return (
    <aside className="surface__rail" aria-label="Properties">
      {canTransition && canEditPriority ? (
        <StatePriorityRows
          issue={currentIssue}
          projectStates={effectiveStates}
          projectPriorities={priorities}
          canEdit={canEditPriority}
          canTransition={canTransition}
          onStateChange={handleStateChange}
          onPriorityChange={handlePriorityChange}
        />
      ) : (
        <>
          <div className="prop-row" data-prop="state">
            {canTransition ? (
              <label htmlFor="prop-state-select" className="prop-row__label">
                State
              </label>
            ) : (
              <span id="prop-state-label" className="prop-row__label">
                State
              </span>
            )}
            <div className="prop-row__value">
              {isReworkTripped && (
                <GateStatusPill
                  status="tripped"
                  issueKey={currentIssue.key}
                  reworkRejectionStreak={currentIssue.rework_rejection_streak}
                  reworkMaxAttempts={currentIssue.rework_max_attempts}
                  testId="drawer-gate-tripped"
                />
              )}
              {showPendingGate && (
                <GateStatusPill
                  status="pending"
                  pendingGate={currentIssue.pending_gate}
                  issueKey={currentIssue.key}
                  canCancel={canTransition}
                  testId="drawer-gate-pending"
                />
              )}
              {showRejectedGate && (
                <GateStatusPill
                  status="rejected"
                  latestVerdict={currentIssue.latest_gate_verdict}
                  issueKey={currentIssue.key}
                  testId="drawer-gate-vetoed"
                />
              )}
              {showApprovedGate && (
                <GateStatusPill
                  status="approved"
                  latestVerdict={currentIssue.latest_gate_verdict}
                  issueKey={currentIssue.key}
                  testId="drawer-gate-approved"
                />
              )}
              {canTransition ? (
                <select
                  id="prop-state-select"
                  aria-label="State"
                  className="prop-row__select"
                  value={currentIssue.state?.id ?? ''}
                  onChange={(e) => {
                    void handleStateChange(e.target.value);
                  }}
                >
                  {READONLY_STATE_GROUPS.map((group) => {
                    const groupStates = selectableStates.filter((s) => s.group === group.key);
                    if (groupStates.length === 0) return null;
                    return (
                      <optgroup key={group.key} label={group.label}>
                        {groupStates.map((s) => (
                          <option key={s.id} value={s.id}>
                            {formatStateLabel(s)}
                          </option>
                        ))}
                      </optgroup>
                    );
                  })}
                </select>
              ) : (
                <span
                  className="properties-rail__readonly-value properties-rail__readonly-value--chip"
                  aria-labelledby="prop-state-label"
                  data-testid="prop-state-readonly"
                >
                  {stateDisplayText}
                </span>
              )}
            </div>
          </div>

          <div className="prop-row" data-prop="priority">
            {canEditPriority ? (
              <label htmlFor="prop-priority-select" className="prop-row__label">
                Priority
              </label>
            ) : (
              <span id="prop-priority-label" className="prop-row__label">
                Priority
              </span>
            )}
            <div className="prop-row__value">
              {canEditPriority ? (
                <>
                  {activePriorityEmojiKind ? (
                    <EmojiHint
                      kind={activePriorityEmojiKind}
                      label={`Priority: ${currentPrioritySlug}`}
                    />
                  ) : null}
                  <select
                    id="prop-priority-select"
                    aria-label="Priority"
                    className="prop-row__select"
                    value={currentPrioritySlug}
                    onChange={(e) => {
                      void handlePriorityChange(e.target.value);
                    }}
                  >
                    {priorities.map((p) => (
                      <option key={p.slug} value={p.slug}>
                        {formatPriorityLabel(p.slug, p)}
                      </option>
                    ))}
                  </select>
                </>
              ) : (
                <span
                  className="properties-rail__readonly-value properties-rail__readonly-value--chip"
                  aria-labelledby="prop-priority-label"
                  data-testid="prop-priority-readonly"
                >
                  {priorityDisplayText}
                </span>
              )}
            </div>
          </div>
        </>
      )}

      {!canEditAssignees && !hasAssignees ? (
        <div className="prop-row" data-prop="assignees">
          <span id="prop-assignees-label" className="prop-row__label">
            Assignees
          </span>
          <div className="prop-row__value">
            <span
              className="properties-rail__readonly-value properties-rail__readonly-value--muted"
              aria-labelledby="prop-assignees-label"
              data-testid="prop-assignees-readonly"
            >
              Unassigned
            </span>
          </div>
        </div>
      ) : (
        <AssigneesRow
          issue={currentIssue}
          projectKey={projectKey}
          canEdit={canEditAssignees}
          onAddAssignee={handleAddAssignee}
          onRemoveAssignee={handleRemoveAssignee}
          fetchSuggestions={fetchAssigneeSuggestions}
        />
      )}

      {canEditDatesCycles ? (
        <DatesCycleModulesRows
          issue={currentIssue}
          modulesEnabled={modulesEnabled}
          cyclesEnabled={cyclesEnabled}
          projectModules={modules}
          projectCycles={cycles}
          canEdit={canEditDatesCycles}
          onUpdateDates={handleUpdateDates}
          onUpdateModules={handleUpdateModules}
          onUpdateCycle={handleUpdateCycle}
        />
      ) : (
        <>
          <div className="prop-row" data-prop="start-date">
            <span id="prop-start-date-label" className="prop-row__label">
              Start date
            </span>
            <div className="prop-row__value">
              <span
                className={`properties-rail__readonly-value${startDateValue ? '' : ' properties-rail__readonly-value--muted'}`}
                aria-labelledby="prop-start-date-label"
                data-testid="prop-start-date-readonly"
              >
                {startDateValue || 'None'}
              </span>
            </div>
          </div>

          <div className="prop-row" data-prop="due-date">
            <span id="prop-due-date-label" className="prop-row__label">
              Due date
            </span>
            <div className="prop-row__value">
              <span
                className={`properties-rail__readonly-value${dueDateValue ? '' : ' properties-rail__readonly-value--muted'}`}
                aria-labelledby="prop-due-date-label"
                data-testid="prop-due-date-readonly"
              >
                {dueDateValue || 'None'}
              </span>
              {isOverdueReadonly ? (
                <span className="overdue-badge" data-testid="overdue-badge">
                  Overdue
                </span>
              ) : null}
            </div>
          </div>

          {modulesEnabled ? (
            <div className="prop-row" data-prop="modules">
              <span id="prop-modules-label" className="prop-row__label">
                Modules
              </span>
              <div className="prop-row__value">
                <span
                  className={`properties-rail__readonly-value${moduleDisplayText ? '' : ' properties-rail__readonly-value--muted'}`}
                  aria-labelledby="prop-modules-label"
                  data-testid="prop-modules-readonly"
                >
                  {moduleDisplayText || 'None'}
                </span>
              </div>
            </div>
          ) : null}

          {cyclesEnabled ? (
            <div className="prop-row" data-prop="cycle">
              <span id="prop-cycle-label" className="prop-row__label">
                Cycle
              </span>
              <div className="prop-row__value">
                <span
                  className={`properties-rail__readonly-value${cycleDisplayText ? '' : ' properties-rail__readonly-value--muted'}`}
                  aria-labelledby="prop-cycle-label"
                  data-testid="prop-cycle-readonly"
                >
                  {cycleDisplayText || 'None'}
                </span>
              </div>
            </div>
          ) : null}
        </>
      )}

      <ParentLabelsRows
        issue={currentIssue}
        projectLabels={labels}
        canEdit={canEditParentLabels}
        onUpdateParent={handleUpdateParent}
        onUpdateLabels={handleUpdateLabels}
        onCreateLabel={handleCreateLabel}
      />

      {/* Editable Per-Issue Custom Fields (KAN-577) */}
      <CustomFieldsRailSection
        projectKey={projectKey}
        issueKey={currentIssue.key}
        canEdit={canEditCustomFields}
        mode="editable"
        initialValues={customFieldsObj}
        onEditableValueChange={(slug, val) => {
          updateLocalIssue({
            custom_fields: { ...(currentIssue.custom_fields ?? {}), [slug]: val },
          });
        }}
      />

      {/* Advanced Properties: Progressive disclosure for secondary audit and custom field metadata (KB-ADVANCED-DISCLOSURE-02, KAN-368) */}
      <AdvancedSection
        title="Advanced Properties"
        summary="Provenance audit and custom attributes"
        testId="properties-rail-advanced"
        defaultOpen={defaultAdvancedOpen ?? false}
        activeOverridesCount={activeAdvancedCount}
      >
        <CreatedByRow
          issue={currentIssue}
          isAdmin={isAdmin}
          onOverrideCreator={handleOverrideCreator}
        />

        {/* Admin-Defined Scripted Custom Fields section (KB-P5-15) */}
        <div data-slot="custom-fields-rail">
          <CustomFieldsRailSection
            projectKey={projectKey}
            issueKey={currentIssue.key}
            canEdit={canEditCustomFields}
            mode="scripted"
          />
        </div>
      </AdvancedSection>
    </aside>
  );
}
