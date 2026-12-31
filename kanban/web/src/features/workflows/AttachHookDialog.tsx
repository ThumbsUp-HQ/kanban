// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import React, { useRef, useState, type JSX } from 'react';
import { Link } from 'react-router';
import './AttachHookDialog.css';
import { AdvancedSection } from '../../ui/AdvancedSection';
import { FieldHelpHint } from '../../components/help/FieldHelpHint';
import { useFocusTrap } from '../drawer/useFocusTrap';
import {
  isTopLevelOverlayOpen,
  useBackdropDismiss,
} from '../../hooks/useBackdropDismiss';
import {
  MUTABLE_FIELD_UNIVERSE,
  IMMUTABLE_FIELDS_NOTICE,
  DEFAULT_WASM_MODULES,
  type WorkflowHook,
  type HookKind,
  type FailurePolicy,
  type CreateWorkflowHookPayload,
  type AgentDefinitionSummary,
  type ProjectStateSummary,
  type WasmModuleSummary,
} from './api';

export interface AttachHookDialogProps {
  isOpen: boolean;
  projectKey: string;
  initialTransition?: { from_state: string | null; to_state: string } | undefined;
  editingHook?: WorkflowHook | null | undefined;
  states: ProjectStateSummary[];
  agentDefinitions?: AgentDefinitionSummary[] | undefined;
  wasmModules?: WasmModuleSummary[] | undefined;
  onSave: (payload: CreateWorkflowHookPayload) => Promise<void> | void;
  onClose: () => void;
}

function AttachHookDialogInner({
  initialTransition,
  editingHook,
  states,
  agentDefinitions = [],
  wasmModules = DEFAULT_WASM_MODULES,
  onSave,
  onClose,
}: Omit<AttachHookDialogProps, 'isOpen' | 'projectKey'>): JSX.Element {
  const [name, setName] = useState<string>(editingHook ? editingHook.name : '');
  const [fromState, setFromState] = useState<string | null>(
    editingHook ? editingHook.from_state : (initialTransition?.from_state ?? null),
  );
  const [toState, setToState] = useState<string>(
    editingHook
      ? editingHook.to_state
      : (initialTransition?.to_state ?? (states[1]?.name ?? states[0]?.name ?? 'Done')),
  );
  const [hookKind, setHookKind] = useState<HookKind>(
    editingHook ? editingHook.hook_kind : 'sync_validator',
  );
  const [failurePolicy, setFailurePolicy] = useState<FailurePolicy>(
    editingHook ? editingHook.failure_policy : 'fail_closed',
  );
  const [selectedWasmSha, setSelectedWasmSha] = useState<string>(
    editingHook?.wasm_module_sha256 ?? wasmModules[0]?.sha256 ?? '',
  );
  const [selectedAgentSlug, setSelectedAgentSlug] = useState<string>(
    editingHook?.agent_slug ?? (agentDefinitions[0]?.slug ?? ''),
  );
  const [allowedMutableFields, setAllowedMutableFields] = useState<string[]>(
    editingHook?.allowed_mutable_fields ?? [],
  );
  const [timeoutMs, setTimeoutMs] = useState<number | null>(editingHook?.timeout_ms ?? null);
  const [maxReworkAttempts, setMaxReworkAttempts] = useState<number | null>(
    editingHook?.max_rework_attempts ?? null,
  );

  const validSelectedSlug = agentDefinitions.some((a) => a.slug === selectedAgentSlug)
    ? selectedAgentSlug
    : '';
  const effectiveAgentSlug =
    validSelectedSlug || (agentDefinitions[0]?.slug ?? '');

  const [error, setError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  useFocusTrap(true, dialogRef, { autoFocus: true, onEscape: onClose });

  const handleToggleMutableField = (field: string) => {
    // Invariant: state and description_markdown are forbidden
    /* v8 ignore next */
    if (field === 'state' || field === 'description_markdown') return;

    setAllowedMutableFields((prev) =>
      prev.includes(field) ? prev.filter((f) => f !== field) : [...prev, field],
    );
  };

  const handleSelectAllMutableFields = () => {
    setAllowedMutableFields([...MUTABLE_FIELD_UNIVERSE]);
  };

  const handleClearAllMutableFields = () => {
    setAllowedMutableFields([]);
  };

  const selectedAgent = agentDefinitions.find((a) => a.slug === effectiveAgentSlug);

  const handleSubmit = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    setError(null);

    const trimmedName = name.trim();
    if (!trimmedName) {
      setError('Hook name is required.');
      return;
    }

    /* v8 ignore next 4 */
    if (!toState) {
      setError('Target state (to_state) is required.');
      return;
    }

    if (fromState !== null && fromState === toState) {
      setError('from_state and to_state cannot be identical.');
      return;
    }

    const payload: CreateWorkflowHookPayload = {
      name: trimmedName,
      from_state: fromState,
      to_state: toState,
      hook_kind: hookKind,
      failure_policy: failurePolicy,
      allowed_mutable_fields: hookKind === 'sync_validator' ? [] : allowedMutableFields,
    };

    if (hookKind === 'sync_validator' || hookKind === 'sync_mutator') {
      payload.wasm_module_sha256 = selectedWasmSha;
    } else {
      if (!effectiveAgentSlug) {
        setError('Agent definition is required.');
        return;
      }
      if (timeoutMs !== null && (Number.isNaN(timeoutMs) || timeoutMs < 1000 || timeoutMs > 3600000)) {
        setError('Hook timeout override must be between 1,000 and 3,600,000 ms (up to 60 minutes).');
        return;
      }
      if (
        maxReworkAttempts !== null &&
        (Number.isNaN(maxReworkAttempts) || maxReworkAttempts < 0 || maxReworkAttempts > 20)
      ) {
        setError('Max rework attempts override must be between 0 (Disabled) and 20.');
        return;
      }
      payload.agent = effectiveAgentSlug;
      payload.timeout_ms = timeoutMs;
      payload.max_rework_attempts = maxReworkAttempts;
    }

    try {
      setIsSubmitting(true);
      await onSave(payload);
      onClose();
    } catch (err: unknown) {
      if (err instanceof Error) {
        setError(err.message);
      } else {
        setError('Failed to attach workflow hook.');
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  // Group agents by harness
  const cliAgents = agentDefinitions.filter((a) => a.harness_kind === 'cli_pipe');
  const sdkAgents = agentDefinitions.filter((a) => a.harness_kind === 'in_app_sdk');
  const remoteAgents = agentDefinitions.filter((a) => a.harness_kind === 'remote_runner');

  const isSubmitDisabled =
    isSubmitting ||
    (hookKind === 'agent_interceptor' && (!effectiveAgentSlug || agentDefinitions.length === 0));

  const backdropDismissProps = useBackdropDismiss(onClose, {
    enabled: true,
    shouldDismiss: () => !isSubmitting && !isTopLevelOverlayOpen(),
  });

  return (
    <div className="workflow-modal-backdrop" role="presentation" {...backdropDismissProps}>
      <div
        ref={dialogRef}
        className="workflow-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="attach-hook-title"
      >
        <div className="workflow-dialog-header">
          <h2 id="attach-hook-title" className="workflow-dialog-title">
            {editingHook ? `Edit Hook: ${editingHook.name}` : 'Attach Workflow Helper Hook'}
          </h2>
          <button
            type="button"
            className="workflow-dialog-close-btn"
            onClick={onClose}
            disabled={isSubmitting}
            aria-label="Close dialog"
            data-testid="attach-hook-close-btn"
          >
            <svg
              viewBox="0 0 16 16"
              width="16"
              height="16"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
              focusable="false"
            >
              <line x1="3" y1="3" x2="13" y2="13" />
              <line x1="13" y1="3" x2="3" y2="13" />
            </svg>
          </button>
        </div>

        <form onSubmit={(e) => { void handleSubmit(e); }} className="workflow-dialog-form">
          <div className="workflow-dialog-body">
            {error && (
              <div className="workflow-alert workflow-alert-danger" role="alert">
                {error}
              </div>
            )}

            {/* Transition states */}
            <div className="workflow-form-group">
              <div className="workflow-form-label-row">
                <label htmlFor="from-state-select" className="workflow-form-label">
                  From State
                </label>
                <FieldHelpHint
                  title="From State"
                  summary="Origin state triggering this transition helper. Select '* Any State' to execute on transitions entering the target state from any column."
                  defaultValue="* Any State"
                  docHref="/docs/scripted-workflows-and-transition-helpers#step-by-step-guide-attaching-workflow-transition-hooks-with-dry-run"
                  testId="hook-from-state-help"
                />
              </div>
              <select
                id="from-state-select"
                className="workflow-form-control"
                value={fromState ?? '*'}
                onChange={(e) => { setFromState(e.target.value === '*' ? null : e.target.value); }}
              >
                <option key="any-state" value="*">* Any State</option>
                {states.map((s) => (
                  <option key={s.id} value={s.name}>
                    {s.name}
                  </option>
                ))}
              </select>
            </div>

            <div className="workflow-form-group">
              <div className="workflow-form-label-row">
                <label htmlFor="to-state-select" className="workflow-form-label">
                  To State (Required)
                </label>
                <FieldHelpHint
                  title="To State"
                  summary="Target destination state entered when the transition succeeds. The transition helper executes when entering this state."
                  docHref="/docs/scripted-workflows-and-transition-helpers#step-by-step-guide-attaching-workflow-transition-hooks-with-dry-run"
                  testId="hook-to-state-help"
                />
              </div>
              <select
                id="to-state-select"
                className="workflow-form-control"
                value={toState}
                onChange={(e) => { setToState(e.target.value); }}
                required
              >
                {states.map((s) => (
                  <option key={s.id} value={s.name}>
                    {s.name}
                  </option>
                ))}
              </select>
            </div>

            {/* Hook Name */}
            <div className="workflow-form-group">
              <div className="workflow-form-label-row">
                <label htmlFor="hook-name-input" className="workflow-form-label">
                  Hook Name
                </label>
                <FieldHelpHint
                  title="Hook Name"
                  summary="Unique identifier for this workflow transition helper hook. Use kebab-case naming (e.g. require-qa-proof-link)."
                  example="require-qa-proof-link"
                  docHref="/docs/scripted-workflows-and-transition-helpers#step-by-step-guide-attaching-workflow-transition-hooks-with-dry-run"
                  testId="hook-name-help"
                />
              </div>
              <input
                id="hook-name-input"
                type="text"
                className="workflow-form-control"
                placeholder="e.g. require-qa-proof-link"
                value={name}
                onChange={(e) => { setName(e.target.value); }}
                required
              />
            </div>

            {/* Hook Kind RadioGroup */}
            <div className="workflow-form-group">
              <div className="workflow-form-label-row">
                <span className="workflow-form-label">Hook Kind</span>
                <FieldHelpHint
                  title="Workflow Hook Kind"
                  summary="The execution tier for this transition helper rule."
                  validValues={[
                    { label: 'Sync Wasm Validator', description: 'Fast <25ms in-process WebAssembly validator that checks conditions and can veto.' },
                    { label: 'Sync Wasm Mutator', description: 'Synchronous WebAssembly mutator (< 25ms Tier A) that updates allowed issue fields during transition.' },
                    { label: 'Agent Transition Helper', description: 'Autonomous agent (CLI, SDK, or Runner) executing forensic QA gates.' },
                  ]}
                  docHref="/docs/scripted-workflows-and-transition-helpers#helper-architecture"
                  testId="hook-kind-help"
                />
              </div>
              <div className="workflow-radiogroup" role="radiogroup" aria-label="Hook Kind">
                <label className="workflow-radio-label">
                  <input
                    type="radio"
                    name="hook_kind"
                    aria-label="Sync Wasm Validator"
                    value="sync_validator"
                    checked={hookKind === 'sync_validator'}
                    onChange={() => { setHookKind('sync_validator'); }}
                  />
                  <span>
                    <strong>Sync Wasm Validator</strong>
                    <small className="workflow-radio-subtext">
                      Deterministic WebAssembly rule (&lt;25ms) that validates invariants and can block invalid transitions.
                    </small>
                  </span>
                </label>
                <label className="workflow-radio-label">
                  <input
                    type="radio"
                    name="hook_kind"
                    aria-label="Sync Wasm Mutator"
                    value="sync_mutator"
                    checked={hookKind === 'sync_mutator'}
                    onChange={() => { setHookKind('sync_mutator'); }}
                  />
                  <span>
                    <strong>Sync Wasm Mutator</strong>
                    <small className="workflow-radio-subtext">
                      Deterministic WebAssembly rule (&lt;25ms) permitted to update authorized mutable fields during transition.
                    </small>
                  </span>
                </label>
                <label className="workflow-radio-label">
                  <input
                    type="radio"
                    name="hook_kind"
                    aria-label="Agent Transition Helper"
                    value="agent_interceptor"
                    checked={hookKind === 'agent_interceptor'}
                    onChange={() => { setHookKind('agent_interceptor'); }}
                  />
                  <span>
                    <strong>Agent Transition Helper</strong>
                    <small className="workflow-radio-subtext">
                      Probabilistic autonomous AI Agent (CLI pipe or SDK) performing contextual evaluation and forensic QA gates.
                    </small>
                  </span>
                </label>
              </div>
            </div>

            {hookKind === 'agent_interceptor' && (
              <p className="workflow-gate-explainer" data-testid="clean-room-gate-explainer">
                Clean-room approval gate: Transition, then Clean-Room Agent, then Done. The agent reviews the ticket automatically, records its review comment on the ticket, and returns pass or fail directly to the calling agent.
              </p>
            )}
            {hookKind !== 'agent_interceptor' && toState === (states[states.length - 1]?.name ?? 'Done') && (
              <p className="workflow-gate-explainer" data-testid="no-gate-info-note">
                No transition gate is enabled for this terminal transition. Tickets move to {toState} without an automatic review. Choose Agent Transition Helper to add a clean-room approval gate.
              </p>
            )}

            {/* Top-Level Agent Definition Selector (Promoted out of Advanced Accordion for agent_interceptor) */}
            {hookKind === 'agent_interceptor' && (
              agentDefinitions.length === 0 ? (
                <div className="workflow-alert workflow-alert-warning" data-testid="no-agents-warning">
                  <strong>No Agent Definitions configured</strong>
                  <p className="no-agents-warning-text">
                    There are no active Agent Definitions registered in this workspace. Configure an Agent Definition before attaching an Agent Transition Helper hook.
                  </p>
                  <Link
                    to="/admin/agents"
                    className="workflow-btn workflow-btn-secondary workflow-btn-sm no-agents-configure-link"
                    data-testid="configure-agents-link"
                  >
                    Configure Agent Definitions &rarr;
                  </Link>
                </div>
              ) : (
                <>
                  <div className="workflow-form-group">
                    <label htmlFor="agent-def-select" className="workflow-form-label">
                      Agent Definition
                    </label>
                    <select
                      id="agent-def-select"
                      className="workflow-form-control"
                      value={effectiveAgentSlug}
                      onChange={(e) => { setSelectedAgentSlug(e.target.value); }}
                      required
                    >
                      {cliAgents.length > 0 && (
                        <optgroup key="cli" label="CLI Pipe Agents (agy, codex)">
                          {cliAgents.map((a) => (
                            <option key={a.id} value={a.slug}>
                              {a.display_name} ({a.cli_binary_allowlist_id ?? 'cli'})
                            </option>
                          ))}
                        </optgroup>
                      )}
                      {sdkAgents.length > 0 && (
                        <optgroup key="sdk" label="In-App SDK Agents (Ollama, Gemini, OpenAI)">
                          {sdkAgents.map((a) => (
                            <option key={a.id} value={a.slug}>
                              {a.display_name} ({a.model_id ?? a.provider_kind})
                            </option>
                          ))}
                        </optgroup>
                      )}
                      {remoteAgents.length > 0 && (
                        <optgroup key="remote" label="Remote Runner Pools">
                          {remoteAgents.map((a) => (
                            <option key={a.id} value={a.slug}>
                              {a.display_name}
                            </option>
                          ))}
                        </optgroup>
                      )}
                    </select>
                  </div>

                  {/* Agent read-only details summary */}
                  {selectedAgent && (
                    <div className="workflow-notice" data-testid="agent-details-summary">
                      <strong>Agent Config Summary:</strong>
                      <div>Harness: {selectedAgent.harness_kind}</div>
                      {selectedAgent.cli_args.length > 0 && (
                        <div>Validated CLI Args: <code>{selectedAgent.cli_args.join(' ')}</code></div>
                      )}
                      {Boolean(selectedAgent.repo_access_mode) && (
                        <div>Repo Access Mode: <code>{selectedAgent.repo_access_mode}</code></div>
                      )}
                      {typeof selectedAgent.timeout_ms === 'number' && (
                        <div>Timeout: {Math.round(selectedAgent.timeout_ms / 1000)}s</div>
                      )}
                    </div>
                  )}
                </>
              )
            )}

            {/* Advanced Hook Settings (KB-ADVANCED-DISCLOSURE-03, KAN-369) */}
            <AdvancedSection
              title="Advanced Hook Settings"
              summary="Execution failure policy, Wasm bytecode hashes, agent timeout, and mutable field permissions"
              testId="attach-hook-advanced-section"
              activeOverridesCount={
                (failurePolicy === 'fail_closed' ? 1 : 0) +
                ((hookKind === 'sync_validator' || hookKind === 'sync_mutator') && selectedWasmSha ? 1 : 0) +
                (allowedMutableFields.length > 0 ? 1 : 0) +
                (hookKind === 'agent_interceptor' && timeoutMs !== null ? 1 : 0) +
                (hookKind === 'agent_interceptor' && maxReworkAttempts !== null ? 1 : 0)
              }
              defaultOpen={false}
            >
              {/* Failure Policy */}
              <div className="workflow-form-group">
                <div className="workflow-form-label-row">
                  <label htmlFor="failure-policy-select" className="workflow-form-label">
                    Failure Policy
                  </label>
                  <FieldHelpHint
                    title="Failure Policy"
                    summary="Specifies behavior when helper times out, returns an error, or crashes."
                    validValues={[
                      { label: 'Fail-Closed', description: 'Blocks transition immediately, rejecting state change.' },
                      { label: 'Fail-Open (Warn)', description: 'Records audit warning and allows transition to proceed.' },
                    ]}
                    docHref="/docs/scripted-workflows-and-transition-helpers#failure-policies"
                    testId="failure-policy-help"
                  />
                </div>
                <select
                  id="failure-policy-select"
                  className="workflow-form-control"
                  value={failurePolicy}
                  onChange={(e) => { setFailurePolicy(e.target.value as FailurePolicy); }}
                >
                  <option value="fail_closed">Fail-Closed (Blocks transition on failure or veto)</option>
                  <option value="fail_open_warn">Fail-Open (Warn) (Logs warning but allows transition)</option>
                </select>
              </div>

              {/* Conditional: Wasm Module selector */}
              {(hookKind === 'sync_validator' || hookKind === 'sync_mutator') && (
                <div className="workflow-form-group">
                  <label htmlFor="wasm-module-select" className="workflow-form-label">
                    Approved WebAssembly Module (Built-in Formula Sandbox)
                  </label>
                  <select
                    id="wasm-module-select"
                    className="workflow-form-control"
                    value={selectedWasmSha}
                    onChange={(e) => { setSelectedWasmSha(e.target.value); }}
                  >
                    {wasmModules.map((m) => (
                      <option key={m.sha256} value={m.sha256}>
                        {m.name} ({m.sha256.slice(0, 8)}... - {m.target_latency_budget ?? '<25ms'})
                      </option>
                    ))}
                  </select>
                </div>
              )}

              {/* Per-Hook Timeout Override (ms) for agent_interceptor */}
              {hookKind === 'agent_interceptor' && (
                <div className="workflow-form-group" data-testid="hook-timeout-override-group">
                  <div className="workflow-form-label-row">
                    <label htmlFor="hook-timeout-override-input" className="workflow-form-label">
                      Per-Hook Timeout Override (ms)
                    </label>
                    <FieldHelpHint
                      title="Per-Hook Timeout Override"
                      summary="Optional execution deadline override in milliseconds (1000..3600000). Leave blank to inherit project or agent default."
                      defaultValue="Inherit (Project / Agent Default)"
                      validValues={['1000 to 3600000 ms (up to 60 minutes)']}
                      example="120000"
                      docHref="/docs/scripted-workflows-and-transition-helpers#failure-policies"
                      testId="hook-timeout-help"
                    />
                  </div>
                  <div className="workflow-timeout-input-row">
                    <input
                      id="hook-timeout-override-input"
                      type="number"
                      min="1000"
                      max="3600000"
                      step="1000"
                      className="workflow-form-control workflow-timeout-input-control"
                      placeholder="Inherit project/agent default"
                      value={timeoutMs ?? ''}
                      onChange={(e) => {
                        const val = e.target.value.trim();
                        if (val === '') {
                          setTimeoutMs(null);
                          setError(null);
                        } else {
                          const parsed = parseInt(val, 10);
                          setTimeoutMs(Number.isNaN(parsed) ? null : parsed);
                          if (!Number.isNaN(parsed) && (parsed < 1000 || parsed > 3600000)) {
                            setError('Hook timeout override must be between 1,000 and 3,600,000 ms (up to 60 minutes).');
                          } else {
                            setError(null);
                          }
                        }
                      }}
                      data-testid="hook-timeout-input"
                    />
                    <button
                      type="button"
                      className="workflow-btn workflow-btn-secondary workflow-btn-xs"
                      onClick={() => {
                        setTimeoutMs(null);
                        setError(null);
                      }}
                      data-testid="hook-timeout-preset-inherit"
                    >
                      Inherit
                    </button>
                  </div>
                  <div className="workflow-timeout-presets-row">
                    <button
                      type="button"
                      className="workflow-btn workflow-btn-secondary workflow-btn-xs"
                      onClick={() => {
                        setTimeoutMs(60000);
                        setError(null);
                      }}
                      data-testid="hook-timeout-preset-1m"
                    >
                      1m
                    </button>
                    <button
                      type="button"
                      className="workflow-btn workflow-btn-secondary workflow-btn-xs"
                      onClick={() => {
                        setTimeoutMs(300000);
                        setError(null);
                      }}
                      data-testid="hook-timeout-preset-5m"
                    >
                      5m
                    </button>
                    <button
                      type="button"
                      className="workflow-btn workflow-btn-secondary workflow-btn-xs"
                      onClick={() => {
                        setTimeoutMs(600000);
                        setError(null);
                      }}
                      data-testid="hook-timeout-preset-10m"
                    >
                      10m
                    </button>
                    <button
                      type="button"
                      className="workflow-btn workflow-btn-secondary workflow-btn-xs"
                      onClick={() => {
                        setTimeoutMs(1200000);
                        setError(null);
                      }}
                      data-testid="hook-timeout-preset-20m"
                    >
                      20m
                    </button>
                    <button
                      type="button"
                      className="workflow-btn workflow-btn-secondary workflow-btn-xs"
                      onClick={() => {
                        setTimeoutMs(1800000);
                        setError(null);
                      }}
                      data-testid="hook-timeout-preset-30m"
                    >
                      30m
                    </button>
                    <button
                      type="button"
                      className="workflow-btn workflow-btn-secondary workflow-btn-xs"
                      onClick={() => {
                        setTimeoutMs(3600000);
                        setError(null);
                      }}
                      data-testid="hook-timeout-preset-60m"
                    >
                      60m
                    </button>
                  </div>
                  <span className="workflow-form-hint">
                    Override transition gate execution deadline up to 60 minutes (3,600,000 ms).
                  </span>
                </div>
              )}

              {/* Per-Hook Max Consecutive Gate Rejections Override (0..20) for agent_interceptor */}
              {hookKind === 'agent_interceptor' && (
                <div className="workflow-form-group" data-testid="hook-max-rework-override-group">
                  <div className="workflow-form-label-row">
                    <label htmlFor="hook-max-rework-override-input" className="workflow-form-label">
                      Max Consecutive Gate Rejections (Veto Breaker Limit)
                    </label>
                    <FieldHelpHint
                      title="Max Consecutive Gate Rejections"
                      summary="Optional per-hook override for consecutive veto rejections before locking the ticket (0..20). Set to 0 to disable or leave blank to inherit project default."
                      defaultValue="Inherit (Project Default)"
                      validValues={['0 (Disabled) to 20 consecutive rejections']}
                      example="3"
                      docHref="/docs/how-agent-leases-and-secret-scanning-work#per-issue-rework-loop-circuit-breaker"
                      testId="hook-max-rework-help"
                    />
                  </div>
                  <div className="workflow-timeout-input-row">
                    <input
                      id="hook-max-rework-override-input"
                      type="number"
                      min="0"
                      max="20"
                      step="1"
                      className="workflow-form-control workflow-timeout-input-control"
                      placeholder="Inherit project default"
                      value={maxReworkAttempts ?? ''}
                      onChange={(e) => {
                        const val = e.target.value.trim();
                        if (val === '') {
                          setMaxReworkAttempts(null);
                          setError(null);
                        } else {
                          const parsed = parseInt(val, 10);
                          setMaxReworkAttempts(Number.isNaN(parsed) ? null : parsed);
                          if (!Number.isNaN(parsed) && (parsed < 0 || parsed > 20)) {
                            setError('Max rework attempts override must be between 0 (Disabled) and 20.');
                          } else {
                            setError(null);
                          }
                        }
                      }}
                      data-testid="hook-max-rework-input"
                    />
                    <button
                      type="button"
                      className="workflow-btn workflow-btn-secondary workflow-btn-xs"
                      onClick={() => {
                        setMaxReworkAttempts(null);
                        setError(null);
                      }}
                      data-testid="hook-max-rework-preset-inherit"
                    >
                      Inherit
                    </button>
                  </div>
                  <div className="workflow-timeout-presets-row">
                    <button
                      type="button"
                      className="workflow-btn workflow-btn-secondary workflow-btn-xs"
                      onClick={() => { setMaxReworkAttempts(0); setError(null); }}
                      data-testid="hook-max-rework-preset-0"
                    >
                      Disabled (0)
                    </button>
                    <button
                      type="button"
                      className="workflow-btn workflow-btn-secondary workflow-btn-xs"
                      onClick={() => { setMaxReworkAttempts(3); setError(null); }}
                      data-testid="hook-max-rework-preset-3"
                    >
                      3
                    </button>
                    <button
                      type="button"
                      className="workflow-btn workflow-btn-secondary workflow-btn-xs"
                      onClick={() => { setMaxReworkAttempts(5); setError(null); }}
                      data-testid="hook-max-rework-preset-5"
                    >
                      5
                    </button>
                    <button
                      type="button"
                      className="workflow-btn workflow-btn-secondary workflow-btn-xs"
                      onClick={() => { setMaxReworkAttempts(10); setError(null); }}
                      data-testid="hook-max-rework-preset-10"
                    >
                      10
                    </button>
                  </div>
                </div>
              )}

              {/* Allowed Mutable Fields */}
              <div className="workflow-form-group">
                <div className="workflow-mutable-fields-header">
                  <label className="workflow-form-label">
                    Allowed Mutable Fields
                    {hookKind === 'sync_validator' && ' (Disabled for Validators)'}
                  </label>
                  {hookKind !== 'sync_validator' && (
                    <div className="workflow-mutable-fields-actions">
                      <button
                        type="button"
                        data-testid="select-all-mutable-fields-btn"
                        className="workflow-btn workflow-btn-secondary workflow-btn-xs"
                        onClick={handleSelectAllMutableFields}
                      >
                        Select All
                      </button>
                      <button
                        type="button"
                        data-testid="clear-all-mutable-fields-btn"
                        className="workflow-btn workflow-btn-secondary workflow-btn-xs"
                        onClick={handleClearAllMutableFields}
                      >
                        Clear All
                      </button>
                    </div>
                  )}
                </div>
                <div className="mutable-fields-picker">
                  {MUTABLE_FIELD_UNIVERSE.map((field) => {
                    const isChecked = allowedMutableFields.includes(field);
                    const isDisabled = hookKind === 'sync_validator';
                    const labelClass = [
                      'workflow-radio-label',
                      isDisabled ? 'is-disabled' : '',
                    ]
                      .filter(Boolean)
                      .join(' ');
                    return (
                      <label key={field} className={labelClass}>
                        <input
                          type="checkbox"
                          checked={isChecked && !isDisabled}
                          disabled={isDisabled}
                          onChange={() => { handleToggleMutableField(field); }}
                        />
                        <code>{field}</code>
                      </label>
                    );
                  })}
                </div>
                <div className="workflow-notice">
                  {IMMUTABLE_FIELDS_NOTICE}
                </div>
              </div>

              {/* Raw Execution Logs / Prior Runs */}
              <div className="workflow-form-group" data-testid="hook-execution-logs-section">
                <label className="workflow-form-label">
                  Raw Execution Logs &amp; Diagnostics
                </label>
                {editingHook?.last_execution_log ? (
                  <pre className="workflow-code-block" data-testid="hook-execution-log-output">
                    {editingHook.last_execution_log}
                  </pre>
                ) : (
                  <div className="workflow-notice" data-testid="hook-execution-logs-empty">
                    No recent execution logs recorded for this transition helper hook.
                  </div>
                )}
              </div>
            </AdvancedSection>
          </div>

          {/* Actions - Sticky Footer */}
          <div className="workflow-dialog-actions">
            <button
              type="button"
              className="workflow-btn workflow-btn-secondary"
              onClick={onClose}
              disabled={isSubmitting}
            >
              Cancel
            </button>
            <button
              type="submit"
              className="workflow-btn workflow-btn-primary"
              disabled={isSubmitDisabled}
            >
              {isSubmitting ? 'Saving...' : editingHook ? 'Update Hook' : 'Attach Hook'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

export function AttachHookDialog({
  isOpen,
  ...innerProps
}: AttachHookDialogProps): JSX.Element | null {
  if (!isOpen) return null;
  return (
    <AttachHookDialogInner
      key={innerProps.editingHook?.id ?? 'new-hook'}
      {...innerProps}
    />
  );
}
