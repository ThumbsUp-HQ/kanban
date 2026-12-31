// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useState, useMemo, type JSX } from 'react';
import { Link, useParams, useSearchParams } from 'react-router';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { qk } from '../../api/queryKeys';
import { Callout } from '../../components/ui/Callout';
import { apiFetch, isAal2StepUpCancelled } from '../../api/client';
import { announce } from '../../api/RealtimeStatus';
import { NotFoundView } from '../../app/routes';
import { useAuth } from '../auth/AuthContext';
import { fetchAllBoardIssues } from '../board/boardApi';
import { ClearVetoLockModal } from '../gates/ClearVetoLockModal';
import { TransitionRuleCard } from './TransitionRuleCard';
import { AttachHookDialog } from './AttachHookDialog';
import { DryRunDrawer } from './DryRunDrawer';
import { GitRepoBindingsSection } from './GitRepoBindingsSection';
import {
  fetchWorkflowHooks,
  createWorkflowHook,
  updateWorkflowHook,
  enableWorkflowHook,
  disableWorkflowHook,
  deleteWorkflowHook,
  reorderWorkflowHooks,
  syncDefaultWorkflowHooks,
  fetchAgentDefinitions,
  fetchProjectStates,
  fetchApprovedWasmModules,
  type WorkflowHook,
  type CreateWorkflowHookPayload,
  type ReorderHooksPayload,
} from './api';
import { StudioDocLink } from '../../components/help/StudioDocLink';
import { FieldHelpHint } from '../../components/help/FieldHelpHint';
import { ErrorHelpHint } from '../../components/help/ErrorHelpHint';
import './workflows.css';

export interface WorkflowStudioPageProps {
  projectKeyOverride?: string;
  workspaceSlugOverride?: string;
  isAdmin?: boolean;
  embedded?: boolean | undefined;
}

export function WorkflowStudioPage({
  projectKeyOverride,
  workspaceSlugOverride,
  isAdmin: propIsAdmin,
  embedded = false,
}: WorkflowStudioPageProps): JSX.Element {
  const params = useParams<{ projectKey?: string; workspaceSlug?: string }>();
  const [searchParams] = useSearchParams();
  const auth = useAuth();
  const projectKey = projectKeyOverride ?? params.projectKey ?? 'KAN';
  const queryClient = useQueryClient();

  const activeWorkspaceSlug =
    workspaceSlugOverride ??
    params.workspaceSlug ??
    (auth.session?.workspace_id ?? 'current');

  // Query parameter overrides for non-admin testing
  const queryNonAdmin =
    searchParams.get('non_admin') === 'true' ||
    searchParams.get('role') === 'member' ||
    searchParams.get('role') === 'viewer';

  // Check project details & capabilities
  const projectQuery = useQuery({
    queryKey: qk.project(projectKey),
    queryFn: async () => {
      try {
        const data: unknown = await apiFetch('GET', `/api/v1/projects/${encodeURIComponent(projectKey)}` as never);
        return data as {
          name?: string;
          capabilities?: string[];
          is_project_admin?: boolean;
          default_gate_timeout_ms?: number | null;
          default_max_rework_attempts?: number | null;
        };
      } catch {
        return null;
      }
    },
    enabled: propIsAdmin === undefined && !queryNonAdmin,
    staleTime: 60000,
  });

  const isUserAdmin = useMemo(() => {
    if (queryNonAdmin) return false;
    if (propIsAdmin !== undefined) return propIsAdmin;
    if (projectQuery.data?.is_project_admin === true) return true;
    const caps = projectQuery.data?.capabilities;
    if (caps && Array.isArray(caps)) {
      return (
        caps.includes('ADMIN') ||
        caps.includes('PROJECT_ADMIN') ||
        caps.includes('WORKSPACE_ADMIN') ||
        caps.includes('SERVER_ADMIN')
      );
    }
    return false;
  }, [queryNonAdmin, propIsAdmin, projectQuery.data]);

  const { data: cachedMe } = useQuery<{
    principal_type?: string | null;
    type?: string | null;
    is_agent?: boolean | null;
  } | null>({
    queryKey: qk.me(),
    queryFn: () => Promise.resolve(null),
    enabled: false,
  });
  const isHumanUser =
    cachedMe?.principal_type?.toUpperCase() !== 'AGENT' &&
    cachedMe?.type?.toUpperCase() !== 'AGENT' &&
    cachedMe?.is_agent !== true;

  const [isBulkUnlockOpen, setIsBulkUnlockOpen] = useState(false);

  const lockedIssuesQuery = useQuery({
    queryKey: ['project-locked-count', projectKey],
    queryFn: async (): Promise<number> => {
      try {
        const all = await fetchAllBoardIssues(projectKey, { lod: 'summary', maxPages: 10 });
        return all.filter(
          (i) => typeof i.rework_tripped_at === 'string' && i.rework_tripped_at.length > 0,
        ).length;
      } catch {
        return 0;
      }
    },
    enabled: isUserAdmin && isHumanUser && projectKey.length > 0,
    staleTime: 15_000,
  });
  const lockedCount = lockedIssuesQuery.data ?? 0;

  // Main rules query
  const rulesQuery = useQuery({
    queryKey: ['workflow-hooks', projectKey],
    queryFn: () => fetchWorkflowHooks(projectKey),
    enabled: isUserAdmin,
  });

  const rules = rulesQuery.data ?? [];
  const isLoading = rulesQuery.isLoading;
  const generalError =
    rulesQuery.error && !isAal2StepUpCancelled(rulesQuery.error)
      ? rulesQuery.error.message
      : null;

  // Dialog and drawer state
  const attachParam = searchParams.get('attach');
  const toStateParam = searchParams.get('to_state');
  const shouldAutoOpen = attachParam === '1' || attachParam === 'true';

  const [isAttachDialogOpen, setIsAttachDialogOpen] = useState(() => shouldAutoOpen);
  const [editingHook, setEditingHook] = useState<WorkflowHook | null>(null);
  const [activeTransition, setActiveTransition] = useState<{
    from_state: string | null;
    to_state: string;
  } | null>(() => (shouldAutoOpen && toStateParam ? { from_state: null, to_state: toStateParam } : null));

  const [dryRunTransition, setDryRunTransition] = useState<{
    from_state: string | null;
    to_state: string;
  } | null>(null);

  // Project default gate timeout state
  const [overrideTimeout, setOverrideTimeout] = useState<number | null | undefined>(undefined);
  const projectDefaultTimeout =
    overrideTimeout !== undefined
      ? overrideTimeout
      : (projectQuery.data?.default_gate_timeout_ms ?? null);
  const [isSavingTimeout, setIsSavingTimeout] = useState(false);
  const [timeoutSuccess, setTimeoutSuccess] = useState<string | null>(null);
  const [timeoutError, setTimeoutError] = useState<string | null>(null);

  // Project default max rework attempts (veto breaker limit) state
  const [overrideMaxRework, setOverrideMaxRework] = useState<number | undefined>(undefined);
  const projectMaxRework =
    overrideMaxRework ?? projectQuery.data?.default_max_rework_attempts ?? 3;
  const [isSavingRework, setIsSavingRework] = useState(false);
  const [reworkSuccess, setReworkSuccess] = useState<string | null>(null);
  const [reworkError, setReworkError] = useState<string | null>(null);

  const handleSaveProjectMaxRework = async (val: number) => {
    if (Number.isNaN(val) || val < 0 || val > 20) {
      setReworkError('Veto breaker limit must be between 0 (Disabled) and 20.');
      return;
    }
    try {
      setIsSavingRework(true);
      setReworkError(null);
      setReworkSuccess(null);
      await apiFetch('PATCH', `/api/v1/projects/${encodeURIComponent(projectKey)}` as never, {
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ default_max_rework_attempts: val }),
      });
      setOverrideMaxRework(val);
      setReworkSuccess(
        val === 0
          ? 'Veto breaker disabled for this project (0).'
          : `Veto breaker limit set to ${String(val)} consecutive rejections.`,
      );
      await queryClient.invalidateQueries({ queryKey: qk.project(projectKey) });
      await queryClient.invalidateQueries({ queryKey: ['workflow-hooks', projectKey] });
    } catch (err: unknown) {
      if (err instanceof Error) {
        setReworkError(err.message);
      } else {
        setReworkError('Failed to update veto breaker limit.');
      }
    } finally {
      setIsSavingRework(false);
    }
  };

  // Sync default workflow hooks state
  const [isSyncingDefaults, setIsSyncingDefaults] = useState(false);
  const [syncAlert, setSyncAlert] = useState<{ kind: 'info' | 'danger'; text: string } | null>(null);

  const handleSaveProjectTimeout = async (val: number | null) => {
    if (val !== null && (Number.isNaN(val) || val < 1000 || val > 3600000)) {
      setTimeoutError('Timeout must be between 1,000 and 3,600,000 ms (up to 60 minutes).');
      return;
    }
    try {
      setIsSavingTimeout(true);
      setTimeoutError(null);
      setTimeoutSuccess(null);
      await apiFetch('PATCH', `/api/v1/projects/${encodeURIComponent(projectKey)}` as never, {
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ default_gate_timeout_ms: val }),
      });
      setOverrideTimeout(val);
      setTimeoutSuccess(
        val !== null
          ? `Project default gate timeout set to ${String(val)} ms.`
          : 'Project default gate timeout reset to agent defaults.',
      );
      await queryClient.invalidateQueries({ queryKey: qk.project(projectKey) });
      await queryClient.invalidateQueries({ queryKey: ['workflow-hooks', projectKey] });
    } catch (err: unknown) {
      if (err instanceof Error) {
        setTimeoutError(err.message);
      } else {
        setTimeoutError('Failed to update project default gate timeout.');
      }
    } finally {
      setIsSavingTimeout(false);
    }
  };


  // Auxiliary data queries
  const statesQuery = useQuery({
    queryKey: ['project-states', projectKey],
    queryFn: () => fetchProjectStates(projectKey),
    enabled: isUserAdmin,
  });

  const agentsQuery = useQuery({
    queryKey: ['agent-definitions', activeWorkspaceSlug],
    queryFn: () => fetchAgentDefinitions(activeWorkspaceSlug),
    enabled: isUserAdmin,
  });

  const wasmModulesQuery = useQuery({
    queryKey: ['approved-wasm-modules', projectKey],
    queryFn: () => fetchApprovedWasmModules(projectKey),
    enabled: isUserAdmin,
  });

  // If checking project permissions, show loading
  if (projectQuery.isLoading && propIsAdmin === undefined && !queryNonAdmin) {
    return (
      <div
        className={`workflow-studio${embedded ? ' workflow-studio--embedded' : ''}`}
        data-testid="workflow-studio-page"
      >
        <div className="empty-hooks-cta">Loading project permissions...</div>
      </div>
    );
  }

  // If user lacks admin permissions, render uniform Not found or no access view (zero write requests)
  if (!isUserAdmin) {
    return <NotFoundView />;
  }

  // Reorder hooks handler
  const handleReorder = async (
    transition: { from_state: string | null; to_state: string },
    orderedHookIds: string[],
  ) => {
    const payload: ReorderHooksPayload = {
      transition,
      ordered_hook_ids: orderedHookIds,
    };

    const action = async () => {
      await reorderWorkflowHooks(projectKey, payload);
      await queryClient.invalidateQueries({ queryKey: ['workflow-hooks', projectKey] });
    };

    try {
      await action();
    } catch (err: unknown) {
      if (isAal2StepUpCancelled(err)) {
        return;
      }
      throw err;
    }
  };

  // Toggle hook enabled / disabled
  const handleToggle = async (hookId: string, isEnabled: boolean) => {
    const action = async () => {
      if (isEnabled) {
        await enableWorkflowHook(hookId);
      } else {
        await disableWorkflowHook(hookId);
      }
      await queryClient.invalidateQueries({ queryKey: ['workflow-hooks', projectKey] });
    };

    try {
      await action();
    } catch (err: unknown) {
      if (isAal2StepUpCancelled(err)) {
        return;
      }
    }
  };

  // Detach hook
  const handleDetach = async (hookId: string) => {
    const action = async () => {
      await deleteWorkflowHook(hookId);
      await queryClient.invalidateQueries({ queryKey: ['workflow-hooks', projectKey] });
    };

    try {
      await action();
    } catch (err: unknown) {
      if (isAal2StepUpCancelled(err)) {
        return;
      }
    }
  };

  // Save hook (create or update)
  const handleSaveHook = async (payload: CreateWorkflowHookPayload) => {
    const action = async () => {
      if (editingHook) {
        await updateWorkflowHook(editingHook.id, {
          name: payload.name,
          failure_policy: payload.failure_policy,
          allowed_mutable_fields: payload.allowed_mutable_fields,
          wasm_module_sha256: payload.wasm_module_sha256,
          agent: payload.agent,
          timeout_ms: payload.timeout_ms,
        });
      } else {
        await createWorkflowHook(projectKey, payload);
      }
      await queryClient.invalidateQueries({ queryKey: ['workflow-hooks', projectKey] });
    };

    try {
      await action();
    } catch (err: unknown) {
      if (isAal2StepUpCancelled(err)) {
        return;
      }
      throw err;
    }
  };

  // Handler to sync default workflow hooks onto this project
  const handleSyncDefaults = async () => {
    try {
      setIsSyncingDefaults(true);
      setSyncAlert(null);
      const synced = await syncDefaultWorkflowHooks(projectKey);
      await queryClient.invalidateQueries({ queryKey: ['workflow-hooks', projectKey] });
      setSyncAlert({
        kind: 'info',
        text:
          synced.length > 0
            ? `Successfully synced ${String(synced.length)} default hook template(s).`
            : 'All default hook templates are already present on this project.',
      });
    } catch (err: unknown) {
      if (!isAal2StepUpCancelled(err)) {
        setSyncAlert({
          kind: 'danger',
          text: err instanceof Error ? err.message : 'Failed to sync default workflow hook templates.',
        });
      }
    } finally {
      setIsSyncingDefaults(false);
    }
  };

  const backToSettingsHref = `/projects/${encodeURIComponent(projectKey)}/settings`;

  return (
    <div
      className={`workflow-studio${embedded ? ' workflow-studio--embedded' : ''}`}
      data-testid="workflow-studio-page"
    >
      {!embedded && (
        <div>
          <Link
            to={backToSettingsHref}
            className="workflow-back-link"
            data-testid="back-to-project-settings-link"
          >
            &larr; Back to Project Settings
          </Link>
        </div>
      )}

      {/* Studio Header */}
      <header className="workflow-studio-header">
        {embedded ? (
          <h2 className="workflow-studio-title">
            Scripted Workflows &amp; Transition Helpers
          </h2>
        ) : (
          <h1 className="workflow-studio-title">
            <span className="workflow-studio-title-prefix">
              <span>⚙️ Project</span>
              <span className="workflow-studio-title-badge">{projectKey}</span>
            </span>
            <span className="workflow-studio-title-suffix">&gt; Scripted Workflows &amp; Transition Helpers</span>
          </h1>
        )}
        <div className="workflow-studio-actions">
          <StudioDocLink
            href="/docs/scripted-workflows-and-transition-helpers#admin-workflow-transition-studio"
            title="Scripted Workflows & Transition Helpers Documentation"
            testId="workflow-studio-doc-link"
          />
          <button
            type="button"
            className="workflow-btn workflow-btn-secondary"
            data-testid="sync-default-hooks-btn"
            onClick={() => {
              void handleSyncDefaults();
            }}
            disabled={isSyncingDefaults}
            aria-label="Sync Default Hooks"
          >
            {isSyncingDefaults ? 'Syncing...' : '🔄 Sync Default Hooks'}
          </button>
          <button
            type="button"
            className="workflow-btn workflow-btn-primary"
            onClick={() => {
              setEditingHook(null);
              setActiveTransition(null);
              setIsAttachDialogOpen(true);
            }}
            aria-label="Add Transition Rule"
          >
            + Add Transition Rule
          </button>
        </div>
      </header>

      {/* Sync Status Banner */}
      {syncAlert && (
        <div
          className={`workflow-alert workflow-sync-alert ${syncAlert.kind === 'danger' ? 'workflow-alert-danger' : 'workflow-alert-info'}`}
          role={syncAlert.kind === 'danger' ? 'alert' : 'status'}
          data-testid="sync-defaults-status"
        >
          <span>{syncAlert.text}</span>
          <button
            type="button"
            className="workflow-btn workflow-btn-secondary workflow-btn-sm workflow-sync-dismiss-btn"
            onClick={() => { setSyncAlert(null); }}
          >
            Dismiss
          </button>
        </div>
      )}

      {/* General Alert */}
      {generalError && (
        <div className="workflow-alert workflow-alert-danger" role="alert">
          <span>{generalError}</span>
          <ErrorHelpHint error={generalError} />
        </div>
      )}

      {/* Project Default Gate Timeout Control */}
      <section
        className="workflow-project-timeout-panel"
        data-testid="project-gate-timeout-panel"
      >
        <div className="workflow-project-timeout-row">
          <div className="workflow-project-timeout-title-group">
            <div className="kb-settings-title-row">
              <h2 className="workflow-project-timeout-heading">
                <span>⏱️ Project Default Gate Timeout</span>
                <span className="workflow-studio-title-badge" data-testid="project-timeout-current-badge">
                  {projectDefaultTimeout !== null ? `${String(projectDefaultTimeout)} ms` : 'Agent Default'}
                </span>
              </h2>
              <FieldHelpHint
                title="Project Default Gate Timeout"
                summary="Default execution deadline in milliseconds (1,000 to 3,600,000 ms) inherited by all workflow interceptor gates in this project unless overridden per hook."
                defaultValue="Inherit agent default"
                docHref="/docs/scripted-workflows-and-transition-helpers#the-transition-helper-pipeline"
                tabbable={true}
                testId="workflow-timeout-overview-help"
              />
            </div>
            <Callout variant="info" compact testId="studio-gate-explainer">
              An attached transition agent acts as an automatic clean-room approval gate (Transition, then Clean-Room Agent, then completion). It records its review comment on the ticket and returns pass or fail to the calling agent. A terminal transition with no gate enabled simply completes without review.
            </Callout>
            <p className="workflow-project-timeout-description">
              Inherited timeout for all workflow interceptor gates in this project unless overridden by a hook. Max 60 minutes (3,600,000 ms).
            </p>
          </div>
          <div className="workflow-project-timeout-controls">
            <input
              type="number"
              min="1000"
              max="3600000"
              step="1000"
              className="workflow-form-control workflow-timeout-input"
              placeholder="Inherit agent"
              value={projectDefaultTimeout !== null ? String(projectDefaultTimeout) : ''}
              onChange={(e) => {
                const v = e.target.value.trim();
                if (v === '') {
                  setOverrideTimeout(null);
                  setTimeoutError(null);
                } else {
                  const parsed = parseInt(v, 10);
                  setOverrideTimeout(Number.isNaN(parsed) ? null : parsed);
                  if (!Number.isNaN(parsed) && (parsed < 1000 || parsed > 3600000)) {
                    setTimeoutError('Timeout must be between 1,000 and 3,600,000 ms (up to 60 minutes).');
                  } else {
                    setTimeoutError(null);
                  }
                }
              }}
              data-testid="project-default-gate-timeout-input"
            />
            <button
              type="button"
              className="workflow-btn workflow-btn-secondary workflow-btn-xs"
              onClick={() => {
                setOverrideTimeout(60000);
                setTimeoutError(null);
              }}
              data-testid="project-timeout-preset-1m"
            >
              1m
            </button>
            <button
              type="button"
              className="workflow-btn workflow-btn-secondary workflow-btn-xs"
              onClick={() => {
                setOverrideTimeout(300000);
                setTimeoutError(null);
              }}
              data-testid="project-timeout-preset-5m"
            >
              5m
            </button>
            <button
              type="button"
              className="workflow-btn workflow-btn-secondary workflow-btn-xs"
              onClick={() => {
                setOverrideTimeout(600000);
                setTimeoutError(null);
              }}
              data-testid="project-timeout-preset-10m"
            >
              10m
            </button>
            <button
              type="button"
              className="workflow-btn workflow-btn-secondary workflow-btn-xs"
              onClick={() => {
                setOverrideTimeout(1200000);
                setTimeoutError(null);
              }}
              data-testid="project-timeout-preset-20m"
            >
              20m
            </button>
            <button
              type="button"
              className="workflow-btn workflow-btn-secondary workflow-btn-xs"
              onClick={() => {
                setOverrideTimeout(1800000);
                setTimeoutError(null);
              }}
              data-testid="project-timeout-preset-30m"
            >
              30m
            </button>
            <button
              type="button"
              className="workflow-btn workflow-btn-secondary workflow-btn-xs"
              onClick={() => {
                setOverrideTimeout(3600000);
                setTimeoutError(null);
              }}
              data-testid="project-timeout-preset-60m"
            >
              60m
            </button>
            <button
              type="button"
              className="workflow-btn workflow-btn-secondary workflow-btn-xs"
              onClick={() => {
                setOverrideTimeout(null);
                setTimeoutError(null);
              }}
              data-testid="project-timeout-preset-clear"
            >
              Inherit
            </button>
            <button
              type="button"
              className="workflow-btn workflow-btn-primary workflow-btn-sm"
              onClick={() => void handleSaveProjectTimeout(projectDefaultTimeout)}
              disabled={isSavingTimeout}
              data-testid="save-project-gate-timeout-btn"
            >
              {isSavingTimeout ? 'Saving...' : 'Save'}
            </button>
          </div>
        </div>
        {timeoutSuccess && (
          <div className="workflow-project-timeout-success" role="status" data-testid="project-timeout-success">
            {timeoutSuccess}
          </div>
        )}
        {timeoutError && (
          <div className="workflow-project-timeout-error" role="alert" data-testid="project-timeout-error">
            {timeoutError}
          </div>
        )}
      </section>

      {/* Project Max Consecutive Gate Rejections (Veto Breaker Limit) Control */}
      <section
        className="workflow-project-timeout-panel"
        data-testid="project-rework-breaker-panel"
      >
        <div className="workflow-project-timeout-row">
          <div className="workflow-project-timeout-title-group">
            <div className="kb-settings-title-row">
              <h2 className="workflow-project-timeout-heading">
                <span>🛑🤖 Max Consecutive Gate Rejections (Veto Breaker Limit)</span>
                <span className="workflow-studio-title-badge" data-testid="project-rework-current-badge">
                  {projectMaxRework === 0 ? 'Disabled (0)' : `${String(projectMaxRework)} attempts`}
                </span>
              </h2>
              <FieldHelpHint
                title="Max Consecutive Gate Rejections (Veto Breaker Limit)"
                summary="Number of consecutive workflow gate rejections before locking a ticket for human intervention (0..20). Set to 0 to disable."
                defaultValue="3"
                validValues={['0 (Disabled) to 20 consecutive rejections']}
                docHref="/docs/how-agent-leases-and-secret-scanning-work#per-issue-rework-loop-circuit-breaker"
                tabbable={true}
                testId="workflow-rework-limit-help"
              />
            </div>
            <p className="workflow-project-timeout-description">
              Locks a ticket after consecutive failed gate attempts until a human clears it. Set to 0 to disable.
            </p>
          </div>
          <div className="workflow-project-timeout-controls">
            <input
              type="number"
              min="0"
              max="20"
              step="1"
              className="workflow-form-control workflow-timeout-input"
              value={String(projectMaxRework)}
              onChange={(e) => {
                const v = e.target.value.trim();
                const parsed = v === '' ? 0 : parseInt(v, 10);
                if (!Number.isNaN(parsed)) {
                  setOverrideMaxRework(parsed);
                  if (parsed < 0 || parsed > 20) {
                    setReworkError('Veto breaker limit must be between 0 (Disabled) and 20.');
                  } else {
                    setReworkError(null);
                  }
                }
              }}
              data-testid="project-max-rework-input"
            />
            <button
              type="button"
              className="workflow-btn workflow-btn-secondary workflow-btn-xs"
              onClick={() => { setOverrideMaxRework(0); setReworkError(null); }}
              data-testid="project-rework-preset-0"
            >
              Disabled (0)
            </button>
            <button
              type="button"
              className="workflow-btn workflow-btn-secondary workflow-btn-xs"
              onClick={() => { setOverrideMaxRework(3); setReworkError(null); }}
              data-testid="project-rework-preset-3"
            >
              3 (Default)
            </button>
            <button
              type="button"
              className="workflow-btn workflow-btn-secondary workflow-btn-xs"
              onClick={() => { setOverrideMaxRework(5); setReworkError(null); }}
              data-testid="project-rework-preset-5"
            >
              5
            </button>
            <button
              type="button"
              className="workflow-btn workflow-btn-secondary workflow-btn-xs"
              onClick={() => { setOverrideMaxRework(10); setReworkError(null); }}
              data-testid="project-rework-preset-10"
            >
              10
            </button>
            <button
              type="button"
              className="workflow-btn workflow-btn-primary workflow-btn-sm"
              onClick={() => void handleSaveProjectMaxRework(projectMaxRework)}
              disabled={isSavingRework}
              data-testid="save-project-max-rework-btn"
            >
              {isSavingRework ? 'Saving...' : 'Save'}
            </button>
            {isHumanUser && lockedCount >= 1 && (
              <button
                type="button"
                className="veto-bulk-unlock-btn"
                data-testid="workflow-unlock-all-vetos-btn"
                onClick={() => { setIsBulkUnlockOpen(true); }}
              >
                <span aria-hidden="true">🛑🤖</span> Unlock All Locked Tickets ({String(lockedCount)})
              </button>
            )}
          </div>
        </div>
        {reworkSuccess && (
          <div className="workflow-project-timeout-success" role="status" data-testid="project-rework-success">
            {reworkSuccess}
          </div>
        )}
        {reworkError && (
          <div className="workflow-project-timeout-error" role="alert" data-testid="project-rework-error">
            {reworkError}
          </div>
        )}
      </section>

      <div className="kb-settings-title-row">
        <h3 className="workflow-section-heading">Transition Rules</h3>
        <FieldHelpHint
          title="Transition Rules"
          summary="Ordered pre-transition Wasm validators, field mutators, and asynchronous clean-room agent gates evaluated before issues enter target workflow states."
          docHref="/docs/scripted-workflows-and-transition-helpers#the-transition-helper-pipeline"
          tabbable={true}
          testId="workflow-transition-rules-overview-help"
        />
      </div>

      {/* Loading State */}
      {isLoading ? (
        <div className="empty-hooks-cta">Loading workflow helper rules...</div>
      ) : rules.length === 0 ? (
        <div className="empty-hooks-cta" data-testid="empty-studio-state">
          No workflow transition rules configured for Project {projectKey}. Click &apos;+ Add Transition Rule&apos; to create one.
        </div>
      ) : (
        rules.map((rule) => (
          <TransitionRuleCard
            key={`${rule.from_state ?? 'any'}-${rule.to_state}`}
            rule={rule}
            projectKey={projectKey}
            projectDefaultTimeoutMs={projectDefaultTimeout}
            agents={agentsQuery.data ?? []}
            onReorder={handleReorder}
            onToggle={handleToggle}
            onEdit={(hook) => {
              setEditingHook(hook);
              setActiveTransition({ from_state: hook.from_state, to_state: hook.to_state });
              setIsAttachDialogOpen(true);
            }}
            onDetach={handleDetach}
            onAddHook={(transition) => {
              setEditingHook(null);
              setActiveTransition(transition);
              setIsAttachDialogOpen(true);
            }}
            onDryRun={(transition) => {
              setDryRunTransition(transition);
            }}
          />
        ))
      )}

      {/* Git Repository Bindings Section */}
      <div className="kb-settings-label-row">
        <span className="kb-label">Repository Mirror Governance</span>
        <FieldHelpHint
          title="Git Repository Bindings"
          summary="Read-only bare Git mirrors inspected by transition agents via ro_vfs_mount or bare_git_tools without write access to upstream remotes."
          docHref="/docs/scripted-workflows-and-transition-helpers#read-only-bare-git-repository-bindings"
          tabbable={true}
          testId="workflow-repo-bindings-overview-help"
        />
      </div>
      <GitRepoBindingsSection
        projectKey={projectKey}
        isUserAdmin={isUserAdmin}
      />

      {/* Attach / Edit Hook Dialog */}
      <AttachHookDialog
        isOpen={isAttachDialogOpen}
        projectKey={projectKey}
        initialTransition={activeTransition ?? undefined}
        editingHook={editingHook}
        states={statesQuery.data ?? []}
        agentDefinitions={agentsQuery.data ?? []}
        wasmModules={wasmModulesQuery.data ?? []}
        onSave={handleSaveHook}
        onClose={() => {
          setIsAttachDialogOpen(false);
          setEditingHook(null);
          setActiveTransition(null);
        }}
      />

      {/* Dry-Run Drawer */}
      {dryRunTransition && (
        <DryRunDrawer
          isOpen={Boolean(dryRunTransition)}
          projectKey={projectKey}
          transition={dryRunTransition}
          onClose={() => {
            setDryRunTransition(null);
          }}
        />
      )}

      <ClearVetoLockModal
        isOpen={isBulkUnlockOpen}
        mode="bulk"
        projectKey={projectKey}
        lockedCount={lockedCount}
        onBulkCleared={(res) => {
          setReworkSuccess(
            res.skipped_pending_keys.length > 0
              ? `Unlocked ${String(res.unlocked_count)} tickets (${String(res.skipped_pending_keys.length)} skipped with pending gates).`
              : `Unlocked ${String(res.unlocked_count)} tickets.`,
          );
          setReworkError(null);
          void queryClient.invalidateQueries({ queryKey: ['issues', projectKey] });
          void queryClient.invalidateQueries({ queryKey: ['project-locked-count', projectKey] });
          announce(`Unlocked ${String(res.unlocked_count)} tickets`);
        }}
        onClose={() => { setIsBulkUnlockOpen(false); }}
      />

    </div>
  );
}
